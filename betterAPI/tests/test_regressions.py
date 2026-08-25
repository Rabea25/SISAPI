"""
One test per defect from the original audit.

These are the tests that would have caught each bug, written after the fact.
Their job is to make sure none of them can come back quietly -- and, for the
handful still open, to pin the current behaviour so the fix has to be
deliberate.
"""

import pytest
from django.db import IntegrityError, models, transaction

from ..models import Course, Department, Educator, Enrollment, Student, TimeSlot
from .conftest import register_body
from .factories import EnrollmentFactory, StudentFactory, TimeSlotFactory

pytestmark = pytest.mark.django_db


def test_defect_1_current_user_works_for_an_educator(api, educator_user, educator):
    """`GetCurrentUser` referenced an undefined `student` in the educator branch."""
    body = api(educator_user).get("/auth/me/").json()
    assert body["role"] == "educator"
    assert body["id"] == educator.educator_id
    assert body["name"] == educator.name_en


def test_defect_2_educator_info_reads_the_right_department_attribute(
    api, educator_user, department
):
    """`educator.department.nameEn` -- Department has `name`. 500 for everyone."""
    response = api(educator_user).get("/educator/info/")
    assert response.status_code == 200
    assert response.json()["department"] == department.name


def test_defect_3_enrollments_can_actually_be_created(api, admin_user, student, offering):
    """
    `EnrollmentSerializer.validate` compared `data['semester']` against
    `registration.semester`, a field removed two migrations earlier, so it
    raised on every write and the endpoint could not be used at all.
    """
    registration, patterns = offering
    response = api(admin_user).post(
        "/enrollments/",
        {"student": student.pk, "registration": registration.id,
         "selectedPatterns": [patterns[0].id]},
    )
    assert response.status_code == 201, response.content[:300]
    assert Enrollment.objects.filter(student=student).exists()


def test_defect_4_a_failed_batch_does_not_report_success(
    api, educator_user, educator, term, make_offering, student
):
    """Returned 200 listing writes a rollback had already discarded."""
    registration, patterns = make_offering(term, educator=educator)
    enrollment = EnrollmentFactory(
        student=student, registration=registration, selected_patterns=patterns
    )

    response = api(educator_user).put(
        f"/educator/course/{registration.id}/grades/",
        [{"enrollmentId": enrollment.id, "coursework": 20},
         {"enrollmentId": 999999, "coursework": 20}],
    )

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "batch_rejected"
    enrollment.refresh_from_db()
    assert enrollment.coursework is None


def test_defect_6_a_rejected_registration_leaves_nothing_behind(
    api, student_user, term, make_offering
):
    """
    `get_or_create` ran before validation and outside a transaction, leaving
    enrollments with no patterns attached.
    """
    registration, patterns = make_offering(term, level=4)  # student is level 2

    response = api(student_user).post(
        "/student/register/", register_body(registration, patterns)
    )

    assert response.status_code == 400
    assert not Enrollment.objects.exists()


def test_defect_7_a_percentage_grade_fits_in_the_column(student, offering):
    """
    `numericGrade` was numeric(3,2) but stores a percentage. SQLite accepted
    it; Postgres rejected 85.50 as an overflow the moment the project met a
    real database.
    """
    registration, _ = offering
    enrollment = EnrollmentFactory(
        student=student, registration=registration,
        coursework=50, exam=50, numeric_grade=100.00,
    )
    enrollment.refresh_from_db()
    assert float(enrollment.numeric_grade) == 100.00


def test_defect_8_grade_calculation_happens_before_the_row_is_written(student, offering):
    """
    `save()` called `clean()` *after* `super().save()`, and `clean()` began with
    `if not self.pk: return` -- so on create it saved first and then validated
    an object that by now had a pk. It never validated on create at all.
    Calculation is explicit now, and the value is correct on the first read.
    """
    registration, _ = offering
    enrollment = Enrollment(student=student, registration=registration,
                            coursework=45, exam=45)
    enrollment.calculate_total_and_grade()
    enrollment.save()

    from_db = Enrollment.objects.get(pk=enrollment.pk)
    assert from_db.total == 90
    assert from_db.letter_grade == "A"


def test_defect_10_both_endpoints_agree_that_d_minus_passes(
    api, student_user, student, term, past_term, make_offering
):
    """
    /student/info/ omitted D- from the passing set while /student/grades/
    included it, so the same transcript reported two different credit totals
    depending on which endpoint you asked.
    """
    registration, _ = make_offering(past_term, credits=3)
    EnrollmentFactory(student=student, registration=registration, letter_grade="D-")
    client = api(student_user)

    profile = client.get("/student/info/").json()
    transcript = client.get("/student/grades/").json()

    assert profile["passedCreditHours"] == 3
    assert transcript["overallStats"]["passedCreditHours"] == 3
    assert transcript["academicHistory"][0]["enrollments"][0]["isPassed"] is True


def test_defect_11_views_spell_throttle_classes_correctly():
    """`throttle_classe` -- one missing letter, and DRF silently ignores it."""
    from ..views import admin, auth, educator, student

    for module in (admin, auth, educator, student):
        for name in dir(module):
            view = getattr(module, name)
            if isinstance(view, type) and hasattr(view, "as_view"):
                assert not hasattr(view, "throttle_classe"), f"{module.__name__}.{name}"


def test_defect_13_the_national_id_is_not_a_password(api, admin_user, student):
    api(admin_user).post("/user/create/", {"id": student.student_id, "type": "student"})

    from django.contrib.auth import get_user_model

    user = get_user_model().objects.get(username=student.student_id)
    assert not user.check_password(student.national_id)
    assert user.must_change_password is True


def test_defect_14_no_secret_is_baked_into_the_shared_settings():
    """SECRET_KEY was committed, DEBUG was True, ALLOWED_HOSTS was empty."""
    from API.settings import base

    assert not hasattr(base, "SECRET_KEY")
    assert not hasattr(base, "DEBUG")
    assert not hasattr(base, "ALLOWED_HOSTS")


def test_defect_15_deleting_a_department_does_not_delete_its_students(department):
    """CASCADE here meant an accidental admin action erased thousands of rows."""
    StudentFactory(department=department)

    with pytest.raises(models.ProtectedError):
        with transaction.atomic():
            department.delete()

    assert Student.objects.filter(department=department).exists()


def test_defect_15_deleting_a_department_does_not_delete_its_educators(department):
    Educator.objects.all().delete()
    from .factories import EducatorFactory

    EducatorFactory(department=department)
    with pytest.raises(models.ProtectedError):
        with transaction.atomic():
            department.delete()


def test_defect_15_deleting_an_educator_leaves_the_class_standing(term, make_offering, department):
    """
    CASCADE on TimeSlot.educator deleted the class itself, silently removing it
    from every enrolled student's timetable. The class still meets when a
    lecturer leaves; it just has no assignee.
    """
    from .factories import EducatorFactory

    leaving = EducatorFactory(department=department)
    registration, patterns = make_offering(term, educator=leaving)
    slot_ids = list(TimeSlot.objects.filter(pattern__in=patterns).values_list("id", flat=True))

    leaving.delete()

    slots = TimeSlot.objects.filter(id__in=slot_ids)
    assert slots.count() == len(slot_ids)
    assert all(slot.educator_id is None for slot in slots)


def test_defect_18_a_multi_department_course_is_not_duplicated(
    api, student_user, student, term, make_offering
):
    from .factories import DepartmentFactory

    other = DepartmentFactory(code="GP", name="General Program")
    make_offering(term, code="CS0009", departments=[student.department, other])

    payload = api(student_user).get("/student/available-registrations/").json()
    listed = [
        option
        for options in payload["registrationsByLevel"].values()
        for option in options
        if option["courseCode"] == "CS0009"
    ]
    assert len(listed) == 1


def test_defect_19_availability_reports_remaining_seats(
    api, student_user, term, make_offering
):
    from ..models import SchedulePattern

    registration, patterns = make_offering(term, capacity=10)
    SchedulePattern.objects.filter(pk=patterns[0].pk).update(seats_taken=10)

    payload = api(student_user).get("/student/available-registrations/").json()
    option = next(iter(payload["registrationsByLevel"].values()))[0]

    assert option["seatsRemaining"] == 0
    assert option["isFull"] is True
    assert option["schedulePatterns"][0]["capacity"] == 10


def test_defect_22_every_model_is_registered_in_the_admin():
    """Django admin was unusable: not a single model registered."""
    from django.apps import apps
    from django.contrib import admin as django_admin

    import betterAPI.admin  # noqa: F401  (registers on import)

    registered = {model for model in django_admin.site._registry}
    for model in apps.get_app_config("betterAPI").get_models():
        assert model in registered, f"{model.__name__} is not registered"

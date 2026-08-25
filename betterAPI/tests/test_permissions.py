"""
Authorization, at the HTTP boundary.

Before this, every student and educator view was guarded by `IsAuthenticated`
alone -- which answers "are you logged in", never "are you allowed" -- and then
trusted `request.user.username` as a foreign key.
"""

import pytest

from ..models import Enrollment
from .factories import (
    EducatorFactory,
    EducatorUserFactory,
    EnrollmentFactory,
    StudentFactory,
    StudentUserFactory,
)

pytestmark = pytest.mark.django_db

STUDENT_URLS = [
    "/student/info/",
    "/student/grades/",
    "/student/current-semester/",
    "/student/available-registrations/",
    "/student/timetable/",
]

EDUCATOR_URLS = [
    "/educator/info/",
    "/educator/current-courses/",
    "/educator/timetable/",
]

ADMIN_URLS = [
    "/students/",
    "/educators/",
    "/courses/",
    "/departments/",
    "/terms/",
    "/enrollments/",
    "/registrations/",
    "/schedule-patterns/",
    "/time-slots/",
    "/term-records/",
    "/settings/",
]


@pytest.mark.parametrize("url", EDUCATOR_URLS)
def test_a_student_cannot_reach_educator_endpoints(api, student_user, term, url):
    assert api(student_user).get(url).status_code == 403


@pytest.mark.parametrize("url", STUDENT_URLS)
def test_an_educator_cannot_reach_student_endpoints(api, educator_user, term, url):
    assert api(educator_user).get(url).status_code == 403


@pytest.mark.parametrize("url", ADMIN_URLS)
def test_a_student_cannot_reach_admin_endpoints(api, student_user, term, url):
    assert api(student_user).get(url).status_code == 403


@pytest.mark.parametrize("url", ADMIN_URLS)
def test_an_educator_cannot_reach_admin_endpoints(api, educator_user, term, url):
    assert api(educator_user).get(url).status_code == 403


@pytest.mark.parametrize("url", ADMIN_URLS)
def test_an_admin_can(api, admin_user, term, url):
    assert api(admin_user).get(url).status_code == 200


@pytest.mark.parametrize("url", STUDENT_URLS + EDUCATOR_URLS + ADMIN_URLS)
def test_anonymous_callers_are_refused(api, term, url):
    assert api().get(url).status_code == 401


def test_the_public_term_endpoint_stays_public(api, term):
    assert api().get("/current-semester/").status_code == 200


# ---------------------------------------------------------------------------
# The escalation this design closes
# ---------------------------------------------------------------------------


def test_an_id_shared_between_a_student_and_an_educator_grants_nothing(
    api, term, make_offering, department
):
    """
    studentId and educatorId are separate five-character key spaces, and the old
    code looked a caller up by `request.user.username` in whichever table the
    endpoint happened to want. A student whose id collided with an educator's
    therefore resolved successfully as that educator and could read and grade
    their courses.

    The account points at its profile through a real one-to-one now, so the
    collision resolves to nothing at all.
    """
    shared_id = "77777"
    mallory = StudentFactory(student_id=shared_id, department=department)
    victim = EducatorFactory(educator_id=shared_id, department=department)
    registration, _ = make_offering(term, educator=victim)

    # Same string, two different people. The old lookup could not tell them
    # apart; the database now can.
    assert mallory.pk == victim.pk

    client = api(StudentUserFactory(student=mallory))
    for url in (
        "/educator/info/",
        "/educator/current-courses/",
        "/educator/timetable/",
        f"/educator/course/{registration.id}/",
    ):
        assert client.get(url).status_code == 403, url
    assert client.put(f"/educator/course/{registration.id}/grades/", []).status_code == 403


def test_an_educator_cannot_open_another_educators_course(
    api, term, make_offering, department
):
    theirs = EducatorFactory(department=department)
    registration, _ = make_offering(term, educator=theirs)
    intruder = EducatorUserFactory(educator=EducatorFactory(department=department))

    response = api(intruder).get(f"/educator/course/{registration.id}/")

    assert response.status_code == 403
    assert response.json()["error"]["message"] == "You do not teach this course."


def test_an_educator_cannot_grade_another_educators_course(
    api, term, make_offering, department, student
):
    theirs = EducatorFactory(department=department)
    registration, patterns = make_offering(term, educator=theirs)
    enrollment = EnrollmentFactory(
        student=student, registration=registration, selected_patterns=patterns
    )
    intruder = EducatorUserFactory(educator=EducatorFactory(department=department))

    response = api(intruder).put(
        f"/educator/course/{registration.id}/grades/",
        [{"enrollmentId": enrollment.id, "coursework": 50}],
    )

    assert response.status_code == 403
    enrollment.refresh_from_db()
    assert enrollment.coursework is None


# ---------------------------------------------------------------------------
# Teaching assistants
# ---------------------------------------------------------------------------


@pytest.fixture
def ta_course(term, make_offering, department, student):
    assistant = EducatorFactory(department=department, type="Teaching Assistant")
    registration, patterns = make_offering(term, educator=assistant)
    enrollment = EnrollmentFactory(
        student=student, registration=registration, selected_patterns=patterns
    )
    return EducatorUserFactory(educator=assistant), registration, enrollment


def test_a_teaching_assistant_may_record_coursework(api, ta_course):
    user, registration, enrollment = ta_course

    response = api(user).put(
        f"/educator/course/{registration.id}/grades/",
        [{"enrollmentId": enrollment.id, "coursework": 30}],
    )

    assert response.status_code == 200
    enrollment.refresh_from_db()
    assert enrollment.coursework == 30


def test_a_teaching_assistant_may_not_record_exam_marks(api, ta_course):
    user, registration, enrollment = ta_course

    response = api(user).put(
        f"/educator/course/{registration.id}/grades/",
        [{"enrollmentId": enrollment.id, "exam": 30}],
    )

    assert response.status_code == 403
    assert "Teaching Assistants" in response.json()["error"]["message"]
    enrollment.refresh_from_db()
    assert enrollment.exam is None


def test_a_teaching_assistant_cannot_smuggle_an_exam_mark_into_a_batch(api, ta_course):
    user, registration, enrollment = ta_course

    response = api(user).put(
        f"/educator/course/{registration.id}/grades/",
        [
            {"enrollmentId": enrollment.id, "coursework": 30},
            {"enrollmentId": enrollment.id, "exam": 30},
        ],
    )

    assert response.status_code == 403
    enrollment.refresh_from_db()
    assert enrollment.coursework is None


def test_a_lecturer_may_record_exam_marks(api, term, make_offering, department, student):
    lecturer = EducatorFactory(department=department, type="Lecturer")
    registration, patterns = make_offering(term, educator=lecturer)
    enrollment = EnrollmentFactory(
        student=student, registration=registration, selected_patterns=patterns
    )

    response = api(EducatorUserFactory(educator=lecturer)).put(
        f"/educator/course/{registration.id}/grades/",
        [{"enrollmentId": enrollment.id, "exam": 30}],
    )

    assert response.status_code == 200

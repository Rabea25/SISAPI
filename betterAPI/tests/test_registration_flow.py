"""
Multi-step registration journeys: retakes, all-or-nothing batches, and the
availability endpoint agreeing with the write path.
"""

import pytest

from ..exceptions import RegistrationError
from ..models import Enrollment, SchedulePattern, StudentTermRecord
from ..services.registration import apply_registrations, available_offerings
from .conftest import service_items
from .factories import EnrollmentFactory, RegistrationFactory, SchedulePatternFactory

pytestmark = pytest.mark.django_db


def seats(pattern):
    return SchedulePattern.objects.get(pk=pattern.pk).seats_taken


def test_retaking_a_failed_course_in_a_later_term(
    student, term, past_term, make_offering
):
    """
    Impossible in the old schema. `Registration` had no term, so an offering was
    eternal, and unique(student, registration) meant a second attempt collided
    with the first.
    """
    failed, _ = make_offering(past_term, code="CS0001")
    first_attempt = EnrollmentFactory(
        student=student, registration=failed, letter_grade="F"
    )

    # The same course, offered again this term: a different Registration row.
    retake_offering = RegistrationFactory(course=failed.course, term=term)
    pattern = SchedulePatternFactory(registration=retake_offering)

    receipt = apply_registrations(
        student, term, service_items(retake_offering, [pattern])
    )

    assert [r.action for r in receipt.results] == ["created"]
    second = Enrollment.objects.get(student=student, registration=retake_offering)
    assert second.attempt_number == 2
    assert second.counts_toward_gpa is True

    # REPLACE policy: the first attempt survives on the transcript but stops
    # counting.
    first_attempt.refresh_from_db()
    assert first_attempt.counts_toward_gpa is False
    assert Enrollment.objects.filter(student=student).count() == 2


def test_a_batch_is_all_or_nothing(student, term, make_offering):
    """
    The second item fails, so the first item's seat must come back too. The old
    code let the transaction roll back and then returned 200 listing the writes
    it had just discarded.
    """
    good, good_patterns = make_offering(term, code="CS0001", day=0)
    full, full_patterns = make_offering(term, code="CS0002", day=1, capacity=1)
    SchedulePattern.objects.filter(pk=full_patterns[0].pk).update(seats_taken=1)

    with pytest.raises(RegistrationError) as exc:
        apply_registrations(
            student,
            term,
            service_items(good, good_patterns) + service_items(full, full_patterns),
        )

    assert exc.value.code == "full"
    assert not Enrollment.objects.filter(student=student).exists()
    assert seats(good_patterns[0]) == 0


def test_registering_syncs_the_term_record(student, term, make_offering):
    first, first_patterns = make_offering(term, code="CS0001", credits=3, day=0)
    second, second_patterns = make_offering(term, code="CS0002", credits=4, day=1)

    apply_registrations(
        student,
        term,
        service_items(first, first_patterns) + service_items(second, second_patterns),
    )

    record = StudentTermRecord.objects.get(student=student, term=term)
    assert record.registered_hours == 7

    apply_registrations(
        student, term, [{"registration_id": second.id, "schedule_patterns": []}]
    )
    record.refresh_from_db()
    assert record.registered_hours == 3


# ---------------------------------------------------------------------------
# The read path has to agree with the write path
# ---------------------------------------------------------------------------


def codes(report):
    return {
        option.course_code
        for options in report.registrations_by_level.values()
        for option in options
    }


def test_availability_hides_courses_the_student_cannot_take(
    student, term, past_term, make_offering
):
    open_course, _ = make_offering(term, code="CS0001", level=1)
    too_high, _ = make_offering(term, code="CS0002", level=4)
    locked, _ = make_offering(term, code="CS0003", level=1, prerequisites=[open_course.course])

    passed, _ = make_offering(past_term, code="CS0004")
    EnrollmentFactory(student=student, registration=passed, letter_grade="A")
    RegistrationFactory(course=passed.course, term=term)

    report = available_offerings(student, term)
    listed = codes(report)

    assert "CS0001" in listed
    assert "CS0002" not in listed, "above the student's level"
    assert "CS0003" not in listed, "prerequisite not met"
    assert "CS0004" not in listed, "already passed"
    assert report.total_eligible_courses == 1


def test_availability_reports_remaining_seats_not_capacity(
    student, term, make_offering
):
    registration, patterns = make_offering(term, capacity=10)
    SchedulePattern.objects.filter(pk=patterns[0].pk).update(seats_taken=7)

    option = next(iter(available_offerings(student, term).registrations_by_level.values()))[0]

    assert option.schedule_patterns[0].capacity == 10
    assert option.schedule_patterns[0].seats_remaining == 3
    assert option.seats_remaining == 3
    assert option.is_full is False


def test_a_course_with_one_full_lab_and_one_open_lab_is_not_full(
    student, term, make_offering
):
    """
    A student takes one section of each type, so the course is bookable while
    every type still has an opening. Taking the minimum across all patterns
    reported the course as full whenever any single lab filled up.
    """
    registration, patterns = make_offering(term, types=("LEC", "LAB", "LAB"), capacity=5)
    lecture, full_lab, open_lab = patterns
    SchedulePattern.objects.filter(pk=full_lab.pk).update(seats_taken=5)

    option = next(iter(available_offerings(student, term).registrations_by_level.values()))[0]

    assert option.is_full is False
    assert option.seats_remaining == 5


def test_a_course_is_full_when_a_whole_type_is_full(student, term, make_offering):
    registration, patterns = make_offering(term, types=("LEC", "LAB"), capacity=5)
    SchedulePattern.objects.filter(pk=patterns[1].pk).update(seats_taken=5)

    option = next(iter(available_offerings(student, term).registrations_by_level.values()))[0]

    assert option.is_full is True
    assert option.seats_remaining == 0


def test_availability_marks_what_the_student_is_already_in(
    student, term, make_offering
):
    registration, patterns = make_offering(term)
    apply_registrations(student, term, service_items(registration, patterns))

    option = next(iter(available_offerings(student, term).registrations_by_level.values()))[0]
    assert option.is_enrolled is True


def test_availability_exposes_the_registration_window(student, term, make_offering):
    make_offering(term)
    assert available_offerings(student, term).registration_open is True

    term.registration_open = False
    term.save()
    assert available_offerings(student, term).registration_open is False


def test_a_course_reachable_through_two_departments_is_listed_once(
    student, term, make_offering
):
    """
    Filtering across a many-to-many joins one row per match, so a course the
    student could reach two ways came back twice.
    """
    from .factories import DepartmentFactory

    second_department = DepartmentFactory(code="GP", name="General Program")
    student.department.courses.all()
    registration, _ = make_offering(
        term, code="CS0009", departments=[student.department, second_department]
    )
    # The student's own department plus GP, which every levelled student gets.
    report = available_offerings(student, term)

    listed = [
        option
        for options in report.registrations_by_level.values()
        for option in options
        if option.course_code == "CS0009"
    ]
    assert len(listed) == 1

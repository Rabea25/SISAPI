"""
Registration rules, driven straight through the service.

No HTTP here on purpose: these are the rules, and they should be provable
without a request object. Every one of them was either absent from the old code
or enforced on only one of the two paths that needed it.
"""

import pytest

from ..exceptions import RegistrationError
from ..models import Enrollment, SchedulePattern
from ..services.registration import apply_registrations
from .conftest import service_items
from .factories import EnrollmentFactory, RegistrationFactory, TermFactory

pytestmark = pytest.mark.django_db


def apply(student, term, registration, patterns):
    return apply_registrations(student, term, service_items(registration, patterns))


def seats(pattern):
    return SchedulePattern.objects.get(pk=pattern.pk).seats_taken


# ---------------------------------------------------------------------------
# The happy path
# ---------------------------------------------------------------------------


def test_registering_creates_an_enrollment_and_claims_a_seat(student, term, offering):
    registration, patterns = offering

    receipt = apply(student, term, registration, patterns)

    assert [r.action for r in receipt.results] == ["created"]
    assert seats(patterns[0]) == 1
    enrollment = Enrollment.objects.get(student=student, registration=registration)
    assert set(enrollment.selected_patterns.values_list("id", flat=True)) == {
        patterns[0].id
    }


def test_replaying_the_same_request_does_not_take_a_second_seat(student, term, offering):
    """A client retrying after a timeout must not double-enroll."""
    registration, patterns = offering
    apply(student, term, registration, patterns)

    receipt = apply(student, term, registration, patterns)

    assert [r.action for r in receipt.results] == ["no_change"]
    assert seats(patterns[0]) == 1
    assert Enrollment.objects.filter(student=student).count() == 1


def test_dropping_releases_the_seat(student, term, offering):
    registration, patterns = offering
    apply(student, term, registration, patterns)

    receipt = apply_registrations(
        student, term, [{"registration_id": registration.id, "schedule_patterns": []}]
    )

    assert [r.action for r in receipt.results] == ["dropped"]
    assert seats(patterns[0]) == 0
    assert not Enrollment.objects.filter(student=student).exists()


def test_switching_section_moves_the_seat(student, term, make_offering):
    registration, patterns = make_offering(term, types=("LEC", "LEC"), capacity=5)
    first, second = patterns

    apply(student, term, registration, [first])
    assert (seats(first), seats(second)) == (1, 0)

    apply(student, term, registration, [second])
    assert (seats(first), seats(second)) == (0, 1)


def test_dropping_twice_cannot_drive_the_counter_negative(student, term, offering):
    registration, patterns = offering
    drop = [{"registration_id": registration.id, "schedule_patterns": []}]

    apply_registrations(student, term, drop)
    apply_registrations(student, term, drop)

    assert seats(patterns[0]) == 0


# ---------------------------------------------------------------------------
# Capacity
# ---------------------------------------------------------------------------


def test_a_full_section_is_refused(student, term, make_offering):
    registration, patterns = make_offering(term, capacity=1)
    SchedulePattern.objects.filter(pk=patterns[0].pk).update(seats_taken=1)

    with pytest.raises(RegistrationError) as exc:
        apply(student, term, registration, patterns)

    assert exc.value.code == "full"
    assert not Enrollment.objects.filter(student=student).exists()


# ---------------------------------------------------------------------------
# Eligibility
# ---------------------------------------------------------------------------


def test_prerequisites_are_rechecked_server_side(student, term, make_offering):
    """
    The client sends a list of what it thinks is available. That list is a
    suggestion, never an authorisation.
    """
    prereq, _ = make_offering(term, code="CS0001")
    registration, patterns = make_offering(
        term, code="CS0002", prerequisites=[prereq.course]
    )

    with pytest.raises(RegistrationError) as exc:
        apply(student, term, registration, patterns)
    assert exc.value.code == "prerequisites"
    assert "CS0001" in exc.value.message


def test_a_met_prerequisite_lets_the_course_through(student, term, past_term, make_offering):
    prereq, _ = make_offering(past_term, code="CS0001")
    EnrollmentFactory(student=student, registration=prereq, letter_grade="D-")
    registration, patterns = make_offering(
        term, code="CS0002", prerequisites=[prereq.course]
    )

    receipt = apply(student, term, registration, patterns)
    assert [r.action for r in receipt.results] == ["created"]


def test_a_failed_prerequisite_does_not_count(student, term, past_term, make_offering):
    prereq, _ = make_offering(past_term, code="CS0001")
    EnrollmentFactory(student=student, registration=prereq, letter_grade="F")
    registration, patterns = make_offering(
        term, code="CS0002", prerequisites=[prereq.course]
    )

    with pytest.raises(RegistrationError) as exc:
        apply(student, term, registration, patterns)
    assert exc.value.code == "prerequisites"


def test_a_course_above_the_students_level_is_refused(student, term, make_offering):
    registration, patterns = make_offering(term, level=4)  # student is level 2

    with pytest.raises(RegistrationError) as exc:
        apply(student, term, registration, patterns)
    assert exc.value.code == "level"


def test_level_zero_courses_are_open_to_everyone(student, term, make_offering):
    student.level = 0
    student.save()
    registration, patterns = make_offering(term, level=0)

    assert apply(student, term, registration, patterns).results[0].action == "created"


def test_a_passed_course_cannot_be_taken_again(student, term, past_term, make_offering):
    old, _ = make_offering(past_term, code="CS0001")
    EnrollmentFactory(student=student, registration=old, letter_grade="B")
    # Same course, offered again this term.
    registration = RegistrationFactory(course=old.course, term=term)
    pattern = SchedulePattern.objects.create(
        registration=registration, pattern_name="LEC 1", pattern_type="LEC", capacity=30
    )

    with pytest.raises(RegistrationError) as exc:
        apply(student, term, registration, [pattern])
    assert exc.value.code == "already_passed"


# ---------------------------------------------------------------------------
# Section selection
# ---------------------------------------------------------------------------


def test_sections_from_another_offering_are_refused(student, term, make_offering):
    mine, my_patterns = make_offering(term, code="CS0001")
    theirs, their_patterns = make_offering(term, code="CS0002")

    with pytest.raises(RegistrationError) as exc:
        apply(student, term, mine, their_patterns)
    assert exc.value.code == "bad_pattern"


def test_two_sections_of_the_same_type_are_refused(student, term, make_offering):
    registration, patterns = make_offering(term, types=("LAB", "LAB"))

    with pytest.raises(RegistrationError) as exc:
        apply(student, term, registration, patterns)
    assert exc.value.code == "duplicate_type"


def test_every_offered_type_must_be_chosen(student, term, make_offering):
    registration, patterns = make_offering(term, types=("LEC", "LAB"))

    with pytest.raises(RegistrationError) as exc:
        apply(student, term, registration, [patterns[0]])
    assert exc.value.code == "incomplete"
    assert "LAB" in exc.value.message


def test_choosing_one_of_each_type_succeeds(student, term, make_offering):
    registration, patterns = make_offering(term, types=("LEC", "LAB"))
    assert apply(student, term, registration, patterns).results[0].action == "created"
    assert seats(patterns[0]) == 1 and seats(patterns[1]) == 1


# ---------------------------------------------------------------------------
# Whole-schedule invariants
# ---------------------------------------------------------------------------


def test_credit_limit_is_enforced_across_the_whole_batch(student, term, make_offering):
    """
    Two courses that each fit under the cap but not together. Checking per item
    would let this through; the cap is checked once, after the batch applies.
    """
    term.max_credit_hours = 4
    term.save()
    first, first_patterns = make_offering(term, code="CS0001", credits=3, day=0)
    second, second_patterns = make_offering(term, code="CS0002", credits=3, day=1)

    with pytest.raises(RegistrationError) as exc:
        apply_registrations(
            student,
            term,
            service_items(first, first_patterns) + service_items(second, second_patterns),
        )

    assert exc.value.code == "credit_limit"
    assert not Enrollment.objects.filter(student=student).exists()


def test_two_courses_that_only_clash_with_each_other_are_refused(
    student, term, make_offering
):
    first, first_patterns = make_offering(term, code="CS0001", day=0, first_period=1)
    second, second_patterns = make_offering(term, code="CS0002", day=0, first_period=2)

    with pytest.raises(RegistrationError) as exc:
        apply_registrations(
            student,
            term,
            service_items(first, first_patterns) + service_items(second, second_patterns),
        )

    assert exc.value.code == "conflict"
    assert not Enrollment.objects.filter(student=student).exists()


def test_a_clash_with_an_existing_enrollment_is_refused(student, term, make_offering):
    first, first_patterns = make_offering(term, code="CS0001", day=2, first_period=3)
    apply(student, term, first, first_patterns)

    second, second_patterns = make_offering(term, code="CS0002", day=2, first_period=4)
    with pytest.raises(RegistrationError) as exc:
        apply(student, term, second, second_patterns)
    assert exc.value.code == "conflict"


def test_same_period_on_different_days_is_not_a_clash(student, term, make_offering):
    first, first_patterns = make_offering(term, code="CS0001", day=0, first_period=1)
    second, second_patterns = make_offering(term, code="CS0002", day=1, first_period=1)

    receipt = apply_registrations(
        student,
        term,
        service_items(first, first_patterns) + service_items(second, second_patterns),
    )
    assert [r.action for r in receipt.results] == ["created", "created"]


# ---------------------------------------------------------------------------
# The registration window and the offering itself
# ---------------------------------------------------------------------------


def test_a_closed_registration_window_refuses_everything(student, term, offering):
    term.registration_open = False
    term.save()
    registration, patterns = offering

    with pytest.raises(RegistrationError) as exc:
        apply(student, term, registration, patterns)
    assert exc.value.code == "closed"


def test_an_inactive_offering_is_not_registrable(student, term, make_offering):
    registration, patterns = make_offering(term, is_active=False)

    with pytest.raises(RegistrationError) as exc:
        apply(student, term, registration, patterns)
    assert exc.value.code == "not_found"


def test_an_offering_from_another_term_is_not_registrable(
    student, term, past_term, make_offering
):
    registration, patterns = make_offering(past_term)

    with pytest.raises(RegistrationError) as exc:
        apply(student, term, registration, patterns)
    assert exc.value.code == "not_found"


def test_an_unknown_offering_is_refused(student, term):
    with pytest.raises(RegistrationError) as exc:
        apply_registrations(
            student,
            term,
            [{"registration_id": 999999, "schedule_patterns": [{"pattern_id": 1}]}],
        )
    assert exc.value.code == "not_found"

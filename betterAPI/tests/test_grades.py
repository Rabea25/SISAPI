"""
Grade entry: validation, atomicity, the audit trail, and what a mark does to
the GPA.
"""

import pytest

from ..exceptions import GradeBatchRejected
from ..models import Enrollment, GradeAuditLog, StudentTermRecord
from ..services.grades import apply_grade_updates, build_roster
from .factories import EnrollmentFactory, StudentFactory

pytestmark = pytest.mark.django_db


@pytest.fixture
def taught(term, educator, make_offering, student):
    """One offering taught by `educator`, with `student` enrolled in it."""
    registration, patterns = make_offering(term, educator=educator)
    enrollment = EnrollmentFactory(
        student=student, registration=registration, selected_patterns=patterns
    )
    return registration, patterns, enrollment


def update(registration, educator, rows, changed_by=None):
    return apply_grade_updates(registration, educator, rows, changed_by)


# ---------------------------------------------------------------------------
# Marks in, grade out
# ---------------------------------------------------------------------------


def test_a_complete_mark_produces_a_letter_grade(taught, educator):
    registration, _, enrollment = taught

    applied = update(
        registration, educator, [{"enrollment_id": enrollment.id, "coursework": 40, "exam": 45}]
    )

    assert applied[0].letter_grade == "A-"      # 85/100
    assert applied[0].total == 85
    enrollment.refresh_from_db()
    assert enrollment.letter_grade == "A-"
    assert float(enrollment.numeric_grade) == 85.0


def test_a_partial_mark_gets_a_running_total_but_no_grade(taught, educator):
    """
    Awarding a grade while the exam is unsat would be scoring an exam nobody
    has taken -- and that grade would then count toward the GPA. With the marks
    defaulting to 0 this produced a failing letter mid-term that later
    disappeared.
    """
    registration, _, enrollment = taught

    update(registration, educator, [{"enrollment_id": enrollment.id, "coursework": 45}])

    enrollment.refresh_from_db()
    assert enrollment.coursework == 45
    assert enrollment.total == 45
    assert enrollment.letter_grade is None
    assert enrollment.numeric_grade is None
    assert enrollment.is_graded is False


def test_completing_the_second_component_finalises_the_grade(taught, educator):
    registration, _, enrollment = taught

    update(registration, educator, [{"enrollment_id": enrollment.id, "coursework": 20}])
    update(registration, educator, [{"enrollment_id": enrollment.id, "exam": 19}])

    enrollment.refresh_from_db()
    assert enrollment.total == 39
    assert enrollment.letter_grade == "F"       # 39% is below the 40 pass mark


def test_clearing_a_component_withdraws_the_grade(taught, educator):
    registration, _, enrollment = taught
    update(registration, educator, [{"enrollment_id": enrollment.id, "coursework": 40, "exam": 45}])

    update(registration, educator, [{"enrollment_id": enrollment.id, "exam": None}])

    enrollment.refresh_from_db()
    assert enrollment.exam is None
    assert enrollment.letter_grade is None


def test_a_mark_recalculates_the_term_record(taught, educator, student, term):
    registration, _, enrollment = taught

    update(registration, educator, [{"enrollment_id": enrollment.id, "coursework": 50, "exam": 50}])

    record = StudentTermRecord.objects.get(student=student, term=term)
    assert float(record.gpa) == 4.0
    assert record.earned_hours == 3


# ---------------------------------------------------------------------------
# Validation and atomicity
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("field,value", [("coursework", 51), ("exam", -1)])
def test_marks_outside_the_component_maximum_are_refused(taught, educator, field, value):
    registration, _, enrollment = taught

    with pytest.raises(GradeBatchRejected) as exc:
        update(registration, educator, [{"enrollment_id": enrollment.id, field: value}])

    assert exc.value.details["failed"][0]["error"].endswith("between 0 and 50.")


def test_an_unknown_enrollment_is_refused(taught, educator):
    registration, _, _ = taught

    with pytest.raises(GradeBatchRejected) as exc:
        update(registration, educator, [{"enrollment_id": 999999}])

    assert "not found" in exc.value.details["failed"][0]["error"].lower()


def test_an_educator_cannot_mark_a_student_they_do_not_teach(
    taught, educator, term, make_offering
):
    """
    The enrollment belongs to this offering but the student picked a section
    somebody else teaches.
    """
    registration, patterns, _ = taught
    from .factories import SchedulePatternFactory, TimeSlotFactory

    other_section = SchedulePatternFactory(registration=registration, pattern_name="LEC 9")
    TimeSlotFactory(pattern=other_section, day=3, start_period=1, end_period=2)
    stranger = EnrollmentFactory(
        student=StudentFactory(), registration=registration,
        selected_patterns=[other_section],
    )

    with pytest.raises(GradeBatchRejected) as exc:
        update(registration, educator, [{"enrollment_id": stranger.id}])

    assert "do not teach" in exc.value.details["failed"][0]["error"]


def test_one_bad_row_discards_the_whole_batch(taught, educator, term, make_offering):
    """
    The old endpoint rolled the transaction back, swallowed its own exception
    with a bare `pass`, and returned 200 listing the updates it had discarded.
    """
    registration, patterns, first = taught
    second = EnrollmentFactory(
        student=StudentFactory(), registration=registration, selected_patterns=patterns
    )

    with pytest.raises(GradeBatchRejected):
        update(
            registration,
            educator,
            [
                {"enrollment_id": first.id, "coursework": 30, "exam": 30},
                {"enrollment_id": second.id, "coursework": 999},
            ],
        )

    first.refresh_from_db()
    assert first.coursework is None, "the valid row in the batch must not survive"
    assert first.letter_grade is None
    assert GradeAuditLog.objects.count() == 0


def test_a_rejected_batch_reports_every_failure_not_just_the_first(taught, educator):
    registration, _, enrollment = taught

    with pytest.raises(GradeBatchRejected) as exc:
        update(
            registration,
            educator,
            [{"enrollment_id": 111111}, {"enrollment_id": 222222}],
        )

    assert len(exc.value.details["failed"]) == 2


# ---------------------------------------------------------------------------
# Audit trail
# ---------------------------------------------------------------------------


def test_every_change_writes_an_audit_row(taught, educator, educator_user):
    registration, _, enrollment = taught

    update(registration, educator, [{"enrollment_id": enrollment.id, "coursework": 30, "exam": 30}],
           changed_by=educator_user)
    update(registration, educator, [{"enrollment_id": enrollment.id, "exam": 45}],
           changed_by=educator_user)

    log = list(GradeAuditLog.objects.filter(enrollment=enrollment).order_by("changed_at"))
    assert len(log) == 2
    assert (log[0].old_coursework, log[0].new_coursework) == (None, 30)
    assert (log[1].old_exam, log[1].new_exam) == (30, 45)
    assert (log[1].old_letter, log[1].new_letter) == ("C", "B")
    assert log[1].changed_by == educator_user


# ---------------------------------------------------------------------------
# Roster
# ---------------------------------------------------------------------------


def test_the_roster_lists_only_the_educators_own_students(taught, educator, term):
    from .factories import SchedulePatternFactory, TimeSlotFactory

    registration, patterns, mine = taught
    other_section = SchedulePatternFactory(registration=registration, pattern_name="LEC 9")
    TimeSlotFactory(pattern=other_section, day=3, start_period=5, end_period=6)
    EnrollmentFactory(
        student=StudentFactory(), registration=registration,
        selected_patterns=[other_section],
    )

    roster = build_roster(registration, educator)

    assert [row.enrollment_id for row in roster.students] == [mine.id]
    assert roster.course_info.total_enrolled == 1


def test_the_roster_counts_marked_and_unmarked(taught, educator):
    registration, patterns, first = taught
    EnrollmentFactory(
        student=StudentFactory(), registration=registration,
        selected_patterns=patterns, letter_grade="B",
    )

    roster = build_roster(registration, educator)

    assert roster.course_info.total_enrolled == 2
    assert roster.course_info.students_with_grades == 1
    assert roster.course_info.students_without_grades == 1

"""
GPA / CGPA arithmetic, and the retake policy it implements.

This used to live on the Semester model as `calculate_gpa(self, student)` -- a
method on a row that was already per-student and still had to be told which
student it was about.
"""

import pytest

from ..models import Enrollment
from ..services import gpa as gpa_service
from .factories import EnrollmentFactory, RegistrationFactory, TermFactory

pytestmark = pytest.mark.django_db


def graded(student, term, letter, credits=3, counts=True):
    registration = RegistrationFactory(term=term, course__credits=credits)
    return EnrollmentFactory(
        student=student,
        registration=registration,
        letter_grade=letter,
        counts_toward_gpa=counts,
    )


def test_term_gpa_is_credit_weighted(student, term):
    graded(student, term, "A", credits=3)   # 4.0 * 3 = 12
    graded(student, term, "C", credits=1)   # 2.0 * 1 =  2
    # 14 points over 4 credits, not the unweighted mean of 3.0
    assert gpa_service.term_gpa(student, term) == 3.5


def test_term_gpa_of_a_term_with_nothing_graded_is_zero(student, term):
    EnrollmentFactory(student=student, registration=RegistrationFactory(term=term))
    assert gpa_service.term_gpa(student, term) == 0.0


def test_ungraded_courses_do_not_drag_the_average_down(student, term):
    """
    A partially graded term reports the GPA of what is marked so far.

    The old code returned 0.0 unless *every* course in the term had a grade, so
    a student's GPA read as zero for most of the term and then jumped at the
    end. Counting an unmarked course as a zero would be worse still.
    """
    graded(student, term, "A")
    EnrollmentFactory(student=student, registration=RegistrationFactory(term=term))
    assert gpa_service.term_gpa(student, term) == 4.0


def test_failed_courses_count_toward_the_gpa(student, term):
    graded(student, term, "A", credits=3)
    graded(student, term, "F", credits=3)
    assert gpa_service.term_gpa(student, term) == 2.0


def test_earned_hours_counts_passes_only(student, term):
    graded(student, term, "D-", credits=3)
    graded(student, term, "F", credits=4)
    assert gpa_service.earned_hours(student, term) == 3


def test_cumulative_gpa_spans_terms(student):
    first = TermFactory(year_start=2023, season="fall")
    second = TermFactory(year_start=2024, season="fall")
    graded(student, first, "A", credits=3)
    graded(student, second, "C", credits=3)
    assert gpa_service.term_gpa(student, first) == 4.0
    assert gpa_service.term_gpa(student, second) == 2.0
    assert gpa_service.cumulative_gpa(student) == 3.0


def test_cumulative_gpa_can_be_truncated_at_a_term(student):
    first = TermFactory(year_start=2023, season="fall")
    second = TermFactory(year_start=2024, season="fall")
    graded(student, first, "A")
    graded(student, second, "F")
    # As of the first term the student had a 4.0; later terms must not leak
    # backwards into a historical row.
    assert gpa_service.cumulative_gpa(student, up_to_term=first) == 4.0


def test_retake_replaces_rather_than_averages(student):
    """
    Policy is REPLACE: the superseded attempt stays on the transcript for the
    record and is excluded from the GPA by counts_toward_gpa.
    """
    first = TermFactory(year_start=2023, season="fall")
    second = TermFactory(year_start=2024, season="fall")
    graded(student, first, "F", credits=3, counts=False)
    graded(student, second, "A", credits=3, counts=True)

    assert gpa_service.cumulative_gpa(student) == 4.0
    assert gpa_service.earned_hours(student) == 3
    # ...and the failed attempt is still there to be read.
    assert Enrollment.objects.filter(student=student).count() == 2


def test_recalculate_term_record_persists_everything(student, term):
    graded(student, term, "A", credits=3)
    graded(student, term, "F", credits=3)

    record = gpa_service.recalculate_term_record(student, term)

    assert float(record.gpa) == 2.0
    assert float(record.cgpa) == 2.0
    assert record.registered_hours == 6
    assert record.earned_hours == 3


def test_recalculate_is_idempotent(student, term):
    graded(student, term, "B")
    first = gpa_service.recalculate_term_record(student, term)
    second = gpa_service.recalculate_term_record(student, term)
    assert first.pk == second.pk
    assert first.gpa == second.gpa


def test_an_unrecognised_letter_is_ignored_rather_than_crashing(student, term):
    """
    `letter_grade` is a CharField with choices, and choices are not enforced by
    the database. A row carrying something the scale does not know contributes
    nothing instead of raising in the middle of a GPA calculation.
    """
    graded(student, term, "A", credits=3)
    stray = graded(student, term, "B", credits=3)
    Enrollment.objects.filter(pk=stray.pk).update(letter_grade="ZZ")

    assert gpa_service.term_gpa(student, term) == 4.0

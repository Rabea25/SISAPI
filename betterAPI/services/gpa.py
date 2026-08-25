"""
GPA / CGPA calculation.

This used to live on the Semester model as `calculate_gpa(self, student)` -- a
method on a row that was *already* per-student, which still had to be told
which student it was about. That signature was the schema confusion leaking
upward; with StudentTermRecord the student is implied by the row.

Behaviour change worth stating: the old code set the term GPA to 0.0 unless
every course in the term had a grade, so a student's GPA read as zero for most
of the term and then jumped. Here a term GPA is computed over whatever is
graded so far, and ungraded courses simply do not contribute. A partial GPA is
useful; a fake 0.0 is not.
"""

from decimal import Decimal

from ..models import Enrollment, StudentTermRecord, grade_points, is_passing


def _weighted(enrollments):
    """Return (total grade points, total credits) over graded enrollments."""
    points = 0.0
    credits = 0
    for enrollment in enrollments:
        pts = grade_points(enrollment.letter_grade)
        if pts is None:
            continue
        course_credits = enrollment.registration.course.credits
        points += pts * course_credits
        credits += course_credits
    return points, credits


def _graded(student, **filters):
    return (
        Enrollment.objects.filter(
            student=student, counts_toward_gpa=True, **filters
        )
        .exclude(letter_grade__isnull=True)
        .exclude(letter_grade="")
        .select_related("registration__course")
    )


def term_gpa(student, term):
    points, credits = _weighted(_graded(student, registration__term=term))
    return round(points / credits, 2) if credits else 0.0


def cumulative_gpa(student, up_to_term=None):
    """
    CGPA across every term, optionally truncated at `up_to_term`.

    Only enrollments with counts_toward_gpa survive the filter, which is how
    the REPLACE retake policy is applied: a superseded first attempt stays on
    the transcript but is excluded from this sum.
    """
    filters = {}
    if up_to_term is not None:
        filters["registration__term__year_start__lte"] = up_to_term.year_start
    points, credits = _weighted(_graded(student, **filters))
    return round(points / credits, 2) if credits else 0.0


def earned_hours(student, term=None):
    filters = {"registration__term": term} if term is not None else {}
    return sum(
        e.registration.course.credits
        for e in _graded(student, **filters)
        if is_passing(e.letter_grade)
    )


def recalculate_term_record(student, term):
    """Recompute and persist one student's standing in one term."""
    record, _ = StudentTermRecord.objects.get_or_create(student=student, term=term)
    record.gpa = Decimal(str(term_gpa(student, term)))
    record.cgpa = Decimal(str(cumulative_gpa(student, up_to_term=term)))
    record.earned_hours = earned_hours(student, term)
    record.registered_hours = sum(
        e.registration.course.credits
        for e in Enrollment.objects.filter(
            student=student, registration__term=term
        ).select_related("registration__course")
    )
    record.save()
    return record

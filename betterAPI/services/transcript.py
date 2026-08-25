"""
Reading a student's academic record.

Everything here takes domain objects and returns plain data. No `request`, no
`Response`, no status codes -- which is what makes it directly testable, and
what stopped the same "what counts as passed" question being answered
differently in two endpoints.
"""

from dataclasses import dataclass, field

from ..models import Enrollment, StudentTermRecord, Term, is_passing
from . import gpa as gpa_service


@dataclass
class CourseResult:
    course_code: str
    course_name: str
    credits: int
    letter_grade: str | None
    numeric_grade: float | None
    coursework: int | None
    coursework_max: int
    exam: int | None
    exam_max: int
    total: int | None
    attempt_number: int
    counts_toward_gpa: bool
    has_grade: bool
    is_passed: bool | None
    is_in_progress: bool


@dataclass
class TermResult:
    term_id: int
    year_name: str
    semester_name: str
    gpa: float
    cgpa: float
    registered_hours: int
    earned_hours: int
    enrollments: list[CourseResult] = field(default_factory=list)

    @property
    def total_registered_hours(self):
        return sum(c.credits for c in self.enrollments)

    @property
    def completed_courses(self):
        return sum(1 for c in self.enrollments if c.has_grade)

    @property
    def in_progress_courses(self):
        return sum(1 for c in self.enrollments if not c.has_grade)


@dataclass
class Transcript:
    student_id: str
    student_name: str
    academic_history: list[TermResult]
    total_credit_hours: int
    passed_credit_hours: int
    overall_cgpa: float
    total_terms: int


@dataclass
class CurrentTermReport:
    student_id: str
    student_name: str
    current_semester: TermResult | None


def _course_result(enrollment):
    course = enrollment.registration.course
    has_grade = bool(enrollment.letter_grade)
    return CourseResult(
        course_code=course.course_code,
        course_name=course.course_name,
        credits=course.credits,
        letter_grade=enrollment.letter_grade,
        numeric_grade=(
            float(enrollment.numeric_grade) if enrollment.numeric_grade is not None else None
        ),
        coursework=enrollment.coursework,
        coursework_max=enrollment.coursework_max or 50,
        exam=enrollment.exam,
        exam_max=enrollment.exam_max or 50,
        total=enrollment.total,
        attempt_number=enrollment.attempt_number,
        counts_toward_gpa=enrollment.counts_toward_gpa,
        has_grade=has_grade,
        # is_passing() is the one definition of pass/fail in the project. The
        # old code inlined the set of passing letters at each call site and the
        # copies disagreed about D-, so /student/info/ and /student/grades/
        # reported different credit totals for the same transcript.
        is_passed=is_passing(enrollment.letter_grade) if has_grade else None,
        is_in_progress=not has_grade,
    )


def _term_result(term, record, enrollments):
    return TermResult(
        term_id=term.id,
        year_name=term.year_name,
        semester_name=term.get_season_display(),
        gpa=float(record.gpa) if record and record.gpa else 0.0,
        cgpa=float(record.cgpa) if record and record.cgpa else 0.0,
        registered_hours=record.registered_hours if record else 0,
        earned_hours=record.earned_hours if record else 0,
        enrollments=[_course_result(e) for e in enrollments],
    )


def build_transcript(student):
    """The full academic history, newest term first."""
    enrollments = Enrollment.objects.filter(student=student).select_related(
        "registration__course", "registration__term"
    )
    records = {
        r.term_id: r
        for r in StudentTermRecord.objects.filter(student=student).select_related("term")
    }

    by_term = {}
    for enrollment in enrollments:
        term = enrollment.registration.term
        by_term.setdefault(term.id, (term, []))[1].append(enrollment)

    history = [
        _term_result(term, records.get(term.id), rows)
        for term, rows in sorted(
            by_term.values(), key=lambda pair: pair[0].sort_key, reverse=True
        )
    ]

    total_credits = sum(c.credits for t in history for c in t.enrollments)
    passed_credits = sum(
        c.credits for t in history for c in t.enrollments if c.is_passed
    )

    return Transcript(
        student_id=student.student_id,
        student_name=student.name_en,
        academic_history=history,
        total_credit_hours=total_credits,
        passed_credit_hours=passed_credits,
        overall_cgpa=history[0].cgpa if history else 0.0,
        total_terms=len(history),
    )


def build_current_term(student, term):
    """The in-progress term on its own, for the dashboard."""
    enrollments = Enrollment.objects.filter(
        student=student, registration__term=term
    ).select_related("registration__course")
    record = StudentTermRecord.objects.filter(student=student, term=term).first()

    return CurrentTermReport(
        student_id=student.student_id,
        student_name=student.name_en,
        current_semester=_term_result(term, record, enrollments),
    )


def annotate_profile(student, term=None):
    """
    Attach the computed numbers a profile screen shows to the Student instance.

    Set as attributes rather than returned separately so the serializer can
    stay a plain ModelSerializer -- the same thing `.annotate()` would do, just
    calculated in Python because the values come from the GPA service.
    """
    if term is None:
        term = Term.current()
    record = (
        StudentTermRecord.objects.filter(student=student, term=term).first()
        if term
        else None
    )

    student.passed_credit_hours = gpa_service.earned_hours(student)
    student.cgpa = float(record.cgpa) if record and record.cgpa else 0.0
    student.current_term = str(term) if term else None
    student.current_semester = term.get_season_display() if term else None
    student.current_academic_year = term.year_name if term else None
    return student

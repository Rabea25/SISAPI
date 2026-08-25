"""
The gradebook: reading a roster, and writing marks to it.

The write path is all-or-nothing. That was the intent before too, but the old
implementation wrapped the loop in `transaction.atomic()`, raised to trigger a
rollback, then caught its own exception with a bare `pass` and returned HTTP
200 listing the updates it had just thrown away. A client had no way to learn
that nothing had been saved.
"""

from dataclasses import dataclass, field

from django.db import transaction
from django.db.models import Prefetch

from ..exceptions import GradeBatchRejected, GradeEntryError
from ..models import Enrollment, GradeAuditLog, SchedulePattern
from . import gpa as gpa_service


# ---------------------------------------------------------------------------
# Roster
# ---------------------------------------------------------------------------


@dataclass
class RosterPattern:
    pattern_name: str
    pattern_type: str


@dataclass
class RosterEntry:
    enrollment_id: int
    student_id: str
    student_name: str
    student_name_ar: str
    level: int
    department: str
    patterns: list[RosterPattern]
    attempt_number: int
    letter_grade: str | None
    numeric_grade: float | None
    coursework: int | None
    coursework_max: int | None
    exam: int | None
    exam_max: int | None
    total: int | None
    has_grade: bool


@dataclass
class RosterCourse:
    registration_id: int
    course_code: str
    course_name: str
    credits: int
    group_number: int
    level: int
    total_enrolled: int
    students_with_grades: int
    students_without_grades: int


@dataclass
class Roster:
    educator_id: str
    educator_name: str
    academic_year: str
    semester: str
    course_info: RosterCourse
    students: list[RosterEntry] = field(default_factory=list)


def build_roster(registration, educator):
    """
    The educator's view of one offering: who is in it and what they scored.

    This used to cost two queries per enrolled student -- one `.exists()` to
    decide whether the educator taught them, and one to fetch the sections they
    were in. On a 51-student roster that was 102 round trips.

    Both questions are answered by the same set of rows: the sections of this
    offering that this educator teaches. Resolve that once, use it to filter the
    enrollments, and hand it to `Prefetch` so each enrollment arrives with its
    own slice already attached.
    """
    taught_sections = SchedulePattern.objects.filter(
        registration=registration, time_slots__educator=educator
    ).distinct()

    enrollments = (
        Enrollment.objects.filter(
            registration=registration, selected_patterns__in=taught_sections
        )
        .distinct()
        .select_related("student", "student__department")
        .prefetch_related(
            Prefetch(
                "selected_patterns",
                queryset=taught_sections,
                to_attr="sections_taught_by_educator",
            )
        )
    )

    rows = []
    for enrollment in enrollments:
        taught = enrollment.sections_taught_by_educator

        rows.append(
            RosterEntry(
                enrollment_id=enrollment.id,
                student_id=enrollment.student.student_id,
                student_name=enrollment.student.name_en,
                student_name_ar=enrollment.student.name_ar,
                level=enrollment.student.level,
                department=enrollment.student.department_id,
                patterns=[
                    RosterPattern(p.pattern_name, p.pattern_type) for p in taught
                ],
                attempt_number=enrollment.attempt_number,
                letter_grade=enrollment.letter_grade,
                numeric_grade=(
                    float(enrollment.numeric_grade)
                    if enrollment.numeric_grade is not None
                    else None
                ),
                coursework=enrollment.coursework,
                coursework_max=enrollment.coursework_max,
                exam=enrollment.exam,
                exam_max=enrollment.exam_max,
                total=enrollment.total,
                has_grade=bool(enrollment.letter_grade),
            )
        )

    rows.sort(key=lambda row: row.student_name)
    graded = sum(1 for r in rows if r.has_grade)

    return Roster(
        educator_id=educator.educator_id,
        educator_name=educator.name_en,
        academic_year=registration.term.year_name,
        semester=registration.term.get_season_display(),
        course_info=RosterCourse(
            registration_id=registration.id,
            course_code=registration.course.course_code,
            course_name=registration.course.course_name,
            credits=registration.course.credits,
            group_number=registration.group_number,
            level=registration.course.level,
            total_enrolled=len(rows),
            students_with_grades=graded,
            students_without_grades=len(rows) - graded,
        ),
        students=rows,
    )


# ---------------------------------------------------------------------------
# Grade entry
# ---------------------------------------------------------------------------


@dataclass
class GradeChange:
    enrollment_id: int
    student_id: str
    student_name: str
    coursework: int | None
    exam: int | None
    total: int | None
    letter_grade: str | None
    numeric_grade: float | None


def apply_grade_updates(registration, educator, updates, changed_by):
    """
    Write a batch of marks. Every update lands, or none of them do.

    `updates` is a list of validated dicts: enrollment_id, and optionally
    coursework and/or exam. A key that is absent is left alone; a key present
    with a null value clears that component.
    """
    failures = []
    applied = []
    students = set()

    with transaction.atomic():
        for update in updates:
            try:
                change, student = _apply_one(registration, educator, update, changed_by)
            except GradeEntryError as exc:
                failures.append(
                    {"enrollmentId": update.get("enrollment_id"), "error": exc.message}
                )
                continue
            applied.append(change)
            students.add(student)

        if failures:
            # Raising inside the atomic block is what rolls the batch back.
            raise GradeBatchRejected(failures)

    # Outside the transaction: the marks are committed, so recomputing from
    # them cannot see a half-written state.
    for student in students:
        gpa_service.recalculate_term_record(student, registration.term)

    return applied


def _apply_one(registration, educator, update, changed_by):
    enrollment = (
        Enrollment.objects.filter(
            id=update["enrollment_id"], registration=registration
        )
        .select_related("student")
        .first()
    )
    if enrollment is None:
        raise GradeEntryError("Enrollment not found.", code="enrollment_not_found")

    if not enrollment.selected_patterns.filter(time_slots__educator=educator).exists():
        raise GradeEntryError("You do not teach this student.", code="not_your_student")

    before = (enrollment.coursework, enrollment.exam, enrollment.letter_grade)

    if "coursework" in update:
        enrollment.coursework = _checked(
            update["coursework"], enrollment.coursework_max or 50, "Coursework"
        )
    if "exam" in update:
        enrollment.exam = _checked(
            update["exam"], enrollment.exam_max or 50, "Exam"
        )

    enrollment.calculate_total_and_grade()
    enrollment.save()

    GradeAuditLog.objects.create(
        enrollment=enrollment,
        changed_by=changed_by if changed_by and changed_by.is_authenticated else None,
        old_coursework=before[0], new_coursework=enrollment.coursework,
        old_exam=before[1], new_exam=enrollment.exam,
        old_letter=before[2], new_letter=enrollment.letter_grade,
    )

    change = GradeChange(
        enrollment_id=enrollment.id,
        student_id=enrollment.student.student_id,
        student_name=enrollment.student.name_en,
        coursework=enrollment.coursework,
        exam=enrollment.exam,
        total=enrollment.total,
        letter_grade=enrollment.letter_grade,
        numeric_grade=(
            float(enrollment.numeric_grade)
            if enrollment.numeric_grade is not None
            else None
        ),
    )
    return change, enrollment.student


def _checked(value, maximum, label):
    if value is None:
        return None
    if not 0 <= value <= maximum:
        raise GradeEntryError(
            f"{label} must be between 0 and {maximum}.", code="out_of_range"
        )
    return value

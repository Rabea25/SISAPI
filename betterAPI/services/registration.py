"""
Course registration: what a student may take, and seating them in it.

This module owns the one operation the whole system exists for. It is
deliberately free of `request` and `Response` so it can be driven directly
from a test with N threads.

The concurrency story
---------------------
The original implementation asked "is there room?" with a COUNT(*) over
enrollments, then wrote if the answer was yes:

    if pattern.enrollments.count() >= pattern.capacity:   # read
        raise ...
    enrollment.selected_patterns.set(patterns)            # write

Between those two statements sat an unbounded window. Under SQLite the global
write lock happened to serialise requests so the window rarely opened -- at the
cost of an 87% error rate. Under Postgres, which runs transactions genuinely in
parallel, every concurrent request read the same snapshot, every one of them
concluded there was room, and every one of them took a seat. Eight students
took the last three seats of a section.

The fix is not a lock. It is to stop reading and then writing, and instead make
the decision *be* the write:

    UPDATE schedulepattern SET seats_taken = seats_taken + 1
     WHERE id = %s AND seats_taken < capacity

A single statement. The database evaluates the condition and applies the
increment atomically, and reports how many rows it touched: 1 means the seat is
yours, 0 means the section filled up. There is no window because there is no
gap between the read and the write -- they are the same operation. Concurrent
callers serialise on the row itself, for the duration of one increment.

A CheckConstraint (seats_taken <= capacity) backs it up, so even a future bug
that writes the counter some other way cannot oversell: the write is rejected.
"""

from dataclasses import dataclass, field

from django.core.cache import cache
from django.db import transaction
from django.db.models import F, Sum

from ..caching import CATALOGUE_TTL, catalogue_key
from ..exceptions import RegistrationError
from ..models import (
    PASSING_GRADES,
    Enrollment,
    Registration,
    SchedulePattern,
    StudentTermRecord,
    TimeSlot,
    is_passing,
)

__all__ = [
    "RegistrationError",
    "RegistrationOutcome",
    "RegistrationReceipt",
    "apply_registrations",
    "available_offerings",
    "course_catalogue",
]


@dataclass
class RegistrationOutcome:
    registration_id: int
    course_code: str
    action: str
    enrollment_id: int | None = None


@dataclass
class RegistrationReceipt:
    term: str
    results: list[RegistrationOutcome]
    registered_hours: int
    credit_limit: int


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


@transaction.atomic
def apply_registrations(student, term, items):
    """
    Apply a batch of registration changes as one all-or-nothing operation.

    `items` are validated dicts: {"registration_id": int,
    "schedule_patterns": [{"pattern_id": int}]}. An empty pattern list means
    "drop this course".

    Either every item succeeds or the transaction rolls back and nothing
    changed -- including any seats already claimed earlier in the batch, which
    the rollback returns automatically. The old code caught exceptions per item
    and returned HTTP 200 listing "successful" writes that had already been
    discarded by a rollback.
    """
    if not term.registration_open:
        raise RegistrationError("Registration period is closed.", code="closed")

    results = [_apply_one(student, term, item) for item in items]

    # Invariants checked once, after every change in the batch has been
    # applied. Doing it here rather than per item catches combinations that are
    # individually fine but collectively illegal -- two courses that each fit
    # under the credit cap but not together, or two sections that only clash
    # with each other.
    _enforce_credit_limit(student, term)
    _enforce_no_timetable_conflict(student, term)
    record = _sync_term_record(student, term)

    return RegistrationReceipt(
        term=str(term),
        results=results,
        registered_hours=record.registered_hours,
        credit_limit=term.max_credit_hours,
    )


# ---------------------------------------------------------------------------
# One course
# ---------------------------------------------------------------------------


def _apply_one(student, term, item):
    reg_id = item["registration_id"]
    registration = (
        Registration.objects.select_related("course")
        .filter(id=reg_id, is_active=True, term=term)
        .first()
    )
    if registration is None:
        raise RegistrationError(
            "Offering not found, inactive, or not offered this term.",
            reg_id,
            code="not_found",
        )

    pattern_ids = {p["pattern_id"] for p in item.get("schedule_patterns") or []}

    enrollment = (
        Enrollment.objects.filter(student=student, registration=registration)
        .prefetch_related("selected_patterns")
        .first()
    )

    # No patterns => drop.
    if not pattern_ids:
        if enrollment is None:
            return _outcome(reg_id, registration, "no_change")
        _release_seats(set(enrollment.selected_patterns.values_list("id", flat=True)))
        enrollment.delete()
        return _outcome(reg_id, registration, "dropped")

    _check_eligibility(student, registration, reg_id)
    patterns = _resolve_patterns(registration, pattern_ids, reg_id)

    held = (
        set(enrollment.selected_patterns.values_list("id", flat=True))
        if enrollment
        else set()
    )
    wanted = {p.id for p in patterns}

    if enrollment is not None and held == wanted:
        # Idempotent: re-submitting the same choice is not a second seat.
        # A client retrying after a timeout must not double-enroll.
        return _outcome(reg_id, registration, "no_change", enrollment.id)

    _release_seats(held - wanted)
    _claim_seats(wanted - held, patterns, reg_id)

    created = enrollment is None
    if created:
        attempt = _next_attempt_number(student, registration)
        enrollment = Enrollment.objects.create(
            student=student, registration=registration, attempt_number=attempt
        )
        if attempt > 1:
            _supersede_earlier_attempts(student, registration, enrollment)

    enrollment.selected_patterns.set(patterns)
    return _outcome(
        reg_id, registration, "created" if created else "updated", enrollment.id
    )


def _outcome(reg_id, registration, action, enrollment_id=None):
    return RegistrationOutcome(
        registration_id=reg_id,
        course_code=registration.course.course_code,
        action=action,
        enrollment_id=enrollment_id,
    )


# ---------------------------------------------------------------------------
# Seat allocation
# ---------------------------------------------------------------------------


def _claim_seats(pattern_ids, patterns, reg_id):
    by_id = {p.id: p for p in patterns}
    # Sorted so concurrent callers touch rows in the same order and cannot
    # deadlock against each other when a request claims more than one pattern.
    for pattern_id in sorted(pattern_ids):
        claimed = SchedulePattern.objects.filter(
            pk=pattern_id, seats_taken__lt=F("capacity")
        ).update(seats_taken=F("seats_taken") + 1)

        if not claimed:
            pattern = by_id[pattern_id]
            raise RegistrationError(
                f"Section '{pattern.pattern_name}' is full "
                f"({pattern.capacity}/{pattern.capacity}).",
                reg_id,
                code="full",
            )


def _release_seats(pattern_ids):
    if not pattern_ids:
        return
    # seats_taken__gt=0 guards the PositiveIntegerField floor, so a double drop
    # can never drive the counter negative.
    SchedulePattern.objects.filter(id__in=pattern_ids, seats_taken__gt=0).update(
        seats_taken=F("seats_taken") - 1
    )


# ---------------------------------------------------------------------------
# Eligibility
# ---------------------------------------------------------------------------


def _passed_course_codes(student):
    return set(
        Enrollment.objects.filter(
            student=student, letter_grade__in=PASSING_GRADES
        ).values_list("registration__course_id", flat=True)
    )


def _check_eligibility(student, registration, reg_id):
    course = registration.course
    passed = _passed_course_codes(student)

    if course.course_code in passed:
        raise RegistrationError(
            f"{course.course_code} has already been passed.",
            reg_id,
            code="already_passed",
        )

    # Level 0 courses are open to everyone; otherwise the student must have
    # reached the course's level.
    if course.level and course.level > student.level:
        raise RegistrationError(
            f"{course.course_code} is a level {course.level} course; "
            f"you are level {student.level}.",
            reg_id,
            code="level",
        )

    # Prerequisites are re-checked here, server side, against the transcript.
    # The client sends a list of what it thinks is available; that list is a
    # suggestion, never an authorisation.
    required = set(course.prerequisites.values_list("course_code", flat=True))
    missing = required - passed
    if missing:
        raise RegistrationError(
            f"{course.course_code} requires: {', '.join(sorted(missing))}.",
            reg_id,
            code="prerequisites",
        )


def _resolve_patterns(registration, pattern_ids, reg_id):
    patterns = list(
        SchedulePattern.objects.filter(id__in=pattern_ids, registration=registration)
    )
    if len(patterns) != len(pattern_ids):
        raise RegistrationError(
            "Some sections do not belong to this offering.", reg_id, code="bad_pattern"
        )

    chosen_types = [p.pattern_type for p in patterns]
    if len(chosen_types) != len(set(chosen_types)):
        raise RegistrationError(
            "Cannot select two sections of the same type.", reg_id, code="duplicate_type"
        )

    offered_types = set(registration.patterns.values_list("pattern_type", flat=True))
    missing = offered_types - set(chosen_types)
    if missing:
        raise RegistrationError(
            f"You must select one section of each type; missing: "
            f"{', '.join(sorted(missing))}.",
            reg_id,
            code="incomplete",
        )
    return patterns


def _next_attempt_number(student, registration):
    prior = (
        Enrollment.objects.filter(
            student=student, registration__course=registration.course
        )
        .exclude(registration=registration)
        .count()
    )
    return prior + 1


def _supersede_earlier_attempts(student, registration, enrollment):
    """Retake policy is REPLACE: only the newest attempt counts toward the GPA."""
    Enrollment.objects.filter(
        student=student, registration__course=registration.course
    ).exclude(pk=enrollment.pk).update(counts_toward_gpa=False)


# ---------------------------------------------------------------------------
# Whole-schedule invariants
# ---------------------------------------------------------------------------


def _enforce_credit_limit(student, term):
    total = (
        Enrollment.objects.filter(student=student, registration__term=term).aggregate(
            total=Sum("registration__course__credits")
        )["total"]
        or 0
    )
    if total > term.max_credit_hours:
        raise RegistrationError(
            f"Credit limit exceeded: {total} hours registered, "
            f"maximum is {term.max_credit_hours}.",
            code="credit_limit",
        )


def _enforce_no_timetable_conflict(student, term):
    slots = list(
        TimeSlot.objects.filter(
            pattern__enrollments__student=student,
            pattern__enrollments__registration__term=term,
        )
        .select_related("pattern__registration__course")
        .distinct()
    )

    by_day = {}
    for slot in slots:
        by_day.setdefault(slot.day, []).append(slot)

    for day_slots in by_day.values():
        day_slots.sort(key=lambda s: s.start_period)
        for earlier, later in zip(day_slots, day_slots[1:]):
            if later.start_period <= earlier.end_period:
                raise RegistrationError(
                    f"Timetable clash on {earlier.get_day_display()}: "
                    f"{earlier.pattern.registration.course.course_code} "
                    f"(P{earlier.start_period}-{earlier.end_period}) overlaps "
                    f"{later.pattern.registration.course.course_code} "
                    f"(P{later.start_period}-{later.end_period}).",
                    code="conflict",
                )


def _sync_term_record(student, term):
    record, _ = StudentTermRecord.objects.get_or_create(student=student, term=term)
    record.registered_hours = (
        Enrollment.objects.filter(student=student, registration__term=term).aggregate(
            total=Sum("registration__course__credits")
        )["total"]
        or 0
    )
    record.save(update_fields=["registered_hours"])
    return record


# ---------------------------------------------------------------------------
# Availability -- the read side of the same rules
# ---------------------------------------------------------------------------


@dataclass
class SlotOption:
    day: int
    day_name: str
    start_period: int
    end_period: int
    location: str | None
    educator_id: str | None
    educator_name: str | None


@dataclass
class PatternOption:
    pattern_id: int
    pattern_name: str
    pattern_type: str
    capacity: int
    seats_taken: int
    # The old response advertised total capacity and never mentioned how much
    # of it was gone, so the client had no way to show a section as full.
    seats_remaining: int
    is_full: bool
    time_slots: list[SlotOption] = field(default_factory=list)


@dataclass
class CourseOption:
    registration_id: int
    course_code: str
    course_name: str
    credits: int
    level: int
    group_number: int
    is_enrolled: bool
    seats_remaining: int
    is_full: bool
    schedule_patterns: list[PatternOption] = field(default_factory=list)


@dataclass
class Availability:
    student_id: str
    student_name: str
    term: str
    registration_open: bool
    registered_hours: int
    credit_limit: int
    accessible_departments: list[str]
    registrations_by_level: dict
    total_eligible_courses: int


# --- the cached half ------------------------------------------------------
#
# Everything below the line is identical for every student in a cohort and
# changes only when an administrator edits the timetable. Deliberately absent:
# seat counts, and anything about a particular student.


@dataclass
class CataloguePattern:
    pattern_id: int
    pattern_name: str
    pattern_type: str
    capacity: int
    time_slots: list[SlotOption] = field(default_factory=list)


@dataclass
class CatalogueCourse:
    registration_id: int
    course_code: str
    course_name: str
    credits: int
    level: int
    group_number: int
    prerequisites: frozenset
    patterns: list[CataloguePattern] = field(default_factory=list)


def course_catalogue(term, departments):
    """
    The term's offerings as visible to one set of departments.

    Cached, because assembling it is the expensive part of the endpoint -- five
    joins across offerings, sections, meeting times, educators and prerequisite
    chains -- and the answer is the same for every student in the cohort. A
    department of 400 students used to build it 400 times.
    """
    key = catalogue_key(term.id, departments)
    catalogue = cache.get(key)
    if catalogue is None:
        catalogue = _build_catalogue(term, departments)
        cache.set(key, catalogue, CATALOGUE_TTL)
    return catalogue


def _build_catalogue(term, departments):
    offerings = (
        Registration.objects.filter(
            is_active=True, term=term, course__departments__code__in=departments
        )
        # A course reachable through two of the student's departments used to
        # come back twice, because filtering across a many-to-many joins one
        # row per match.
        .distinct()
        .select_related("course")
        .prefetch_related("course__prerequisites", "patterns__time_slots__educator")
    )

    return [
        CatalogueCourse(
            registration_id=offering.id,
            course_code=offering.course.course_code,
            course_name=offering.course.course_name,
            credits=offering.course.credits,
            level=offering.course.level,
            group_number=offering.group_number,
            # .all() reads the prefetch cache; .values_list() does not -- it
            # goes back to the database once per offering, and the prefetch
            # above was loading rows nothing ever looked at.
            prerequisites=frozenset(
                p.course_code for p in offering.course.prerequisites.all()
            ),
            patterns=[
                CataloguePattern(
                    pattern_id=pattern.id,
                    pattern_name=pattern.pattern_name,
                    pattern_type=pattern.pattern_type,
                    capacity=pattern.capacity,
                    time_slots=[
                        SlotOption(
                            day=slot.day,
                            day_name=slot.get_day_display(),
                            start_period=slot.start_period,
                            end_period=slot.end_period,
                            location=slot.location,
                            educator_id=slot.educator.educator_id if slot.educator else None,
                            educator_name=slot.educator.name_en if slot.educator else None,
                        )
                        for slot in pattern.time_slots.all()
                    ],
                )
                for pattern in offering.patterns.all()
            ],
        )
        for offering in offerings
    ]


# --- the live half --------------------------------------------------------


def available_offerings(student, term):
    """
    Everything this student could register for right now.

    Every rule the write path enforces is applied here too. The old version
    applied none of them -- it did not check whether registration was even
    open, ignored level and prerequisites, and reported total capacity rather
    than free seats, so the UI could invite a student to register for a full
    course they were not eligible for during a closed registration window.

    The catalogue comes from cache; seat counts never do. A cached seat count
    is a student told to take a section that filled up thirty seconds ago, and
    the whole point of the write path is that the answer to "is there room" is
    only true at the instant it is written.
    """
    departments = [student.department_id]
    if student.level > 0:
        departments.append("GP")

    catalogue = course_catalogue(term, departments)
    seats_taken = _live_seat_counts(term)

    # One pass over the student's record answers all three questions the
    # filters below need -- what they have passed, what they are already in
    # this term, and how many hours that comes to. They used to be three
    # separate scans of the same rows.
    history = Enrollment.objects.filter(student=student).values_list(
        "registration__course_id",
        "letter_grade",
        "registration__term_id",
        "registration__course__credits",
    )
    passed = {code for code, grade, _, _ in history if is_passing(grade)}
    enrolled_now = {code for code, _, term_id, _ in history if term_id == term.id}
    registered_hours = sum(
        credits for _, _, term_id, credits in history if term_id == term.id
    )

    by_level = {}
    eligible = 0
    for course in catalogue:
        if course.course_code in passed:
            continue
        if course.level and course.level > student.level:
            continue
        if course.prerequisites - passed:
            continue

        eligible += 1
        patterns = [_pattern_option(p, seats_taken.get(p.pattern_id, 0)) for p in course.patterns]
        seats = _bookable_seats(patterns)

        by_level.setdefault(course.level, []).append(
            CourseOption(
                registration_id=course.registration_id,
                course_code=course.course_code,
                course_name=course.course_name,
                credits=course.credits,
                level=course.level,
                group_number=course.group_number,
                is_enrolled=course.course_code in enrolled_now,
                seats_remaining=seats,
                is_full=seats == 0,
                schedule_patterns=patterns,
            )
        )

    return Availability(
        student_id=student.student_id,
        student_name=student.name_en,
        term=str(term),
        # Availability is gated on the same flag the write path checks, so the
        # UI cannot invite a student to register while it is closed.
        registration_open=term.registration_open,
        registered_hours=registered_hours,
        credit_limit=term.max_credit_hours,
        accessible_departments=departments,
        registrations_by_level=by_level,
        total_eligible_courses=eligible,
    )


def _live_seat_counts(term):
    """One query for the whole term. Never cached -- see available_offerings."""
    return dict(
        SchedulePattern.objects.filter(registration__term=term).values_list(
            "id", "seats_taken"
        )
    )


def _pattern_option(pattern, seats_taken):
    remaining = max(pattern.capacity - seats_taken, 0)
    return PatternOption(
        pattern_id=pattern.pattern_id,
        pattern_name=pattern.pattern_name,
        pattern_type=pattern.pattern_type,
        capacity=pattern.capacity,
        seats_taken=seats_taken,
        seats_remaining=remaining,
        is_full=remaining == 0,
        time_slots=pattern.time_slots,
    )


def _bookable_seats(patterns):
    """
    How many students could still take this course.

    A student takes ONE section of each type, so the course is bookable while
    every type still has at least one open section. Taking the minimum across
    all patterns instead reported a course as full whenever any single lab
    filled up, even with a sibling lab sitting empty.
    """
    best_per_type = {}
    for pattern in patterns:
        best_per_type[pattern.pattern_type] = max(
            best_per_type.get(pattern.pattern_type, 0), pattern.seats_remaining
        )
    return min(best_per_type.values()) if best_per_type else 0

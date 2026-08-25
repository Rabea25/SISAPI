"""
Course registration.

This module owns the one operation the whole system exists for: seating a
student in a section. It is deliberately free of `request` and `Response` so it
can be driven directly from a test with N threads.

The concurrency story
---------------------
The original implementation asked "is there room?" with a COUNT(*) over
enrollments, then wrote if the answer was yes:

    if pattern.enrollments.count() >= pattern.capacity:   # read
        raise ...
    enrollment.selected_patterns.set(patterns)            # write

Between those two statements sat an unbounded window. Under SQLite the global
write lock happened to serialise requests so the window rarely opened -- at the
cost of a 87% error rate. Under Postgres, which runs transactions genuinely in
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

from django.db import transaction
from django.db.models import F, Sum

from ..models import (
    PASSING_GRADES,
    Enrollment,
    Registration,
    SchedulePattern,
    StudentTermRecord,
    Term,
    TimeSlot,
)


class RegistrationError(Exception):
    """A registration was rejected for a stated business reason."""

    def __init__(self, message, registration_id=None, code="invalid"):
        super().__init__(message)
        self.message = message
        self.registration_id = registration_id
        self.code = code

    def as_dict(self):
        payload = {"error": self.message, "code": self.code}
        if self.registration_id is not None:
            payload["registrationId"] = self.registration_id
        return payload


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


@transaction.atomic
def apply_registrations(student, items):
    """
    Apply a batch of registration changes as one all-or-nothing operation.

    `items` is a list of {"registrationId": int, "schedulePatterns": [{"patternId": int}]}.
    An empty pattern list means "drop this course".

    Either every item succeeds or the transaction rolls back and nothing
    changed -- including any seats already claimed earlier in the batch, which
    the rollback returns automatically. The old code caught exceptions per item
    and returned HTTP 200 listing "successful" writes that had already been
    discarded by a rollback.
    """
    term = Term.current()
    if term is None:
        raise RegistrationError("No current term is configured.", code="no_term")
    if not term.registration_open:
        raise RegistrationError("Registration period is closed.", code="closed")

    if not isinstance(items, list) or not items:
        raise RegistrationError(
            "Expected a non-empty list of registrations.", code="bad_request"
        )

    results = [_apply_one(student, term, item) for item in items]

    # Invariants checked once, after every change in the batch has been
    # applied. Doing it here rather than per item catches combinations that are
    # individually fine but collectively illegal -- two courses that each fit
    # under the credit cap but not together, or two sections that only clash
    # with each other.
    _enforce_credit_limit(student, term)
    _enforce_no_timetable_conflict(student, term)
    record = _sync_term_record(student, term)

    return {
        "term": str(term),
        "results": results,
        "registeredHours": record.registered_hours,
        "creditLimit": term.max_credit_hours,
    }


# ---------------------------------------------------------------------------
# One course
# ---------------------------------------------------------------------------


def _apply_one(student, term, item):
    if not isinstance(item, dict):
        raise RegistrationError("Each entry must be an object.", code="bad_request")

    reg_id = item.get("registrationId")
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

    raw_patterns = item.get("schedulePatterns") or []
    pattern_ids = {
        p.get("patternId") for p in raw_patterns if isinstance(p, dict)
    } - {None}

    enrollment = (
        Enrollment.objects.filter(student=student, registration=registration)
        .prefetch_related("selected_patterns")
        .first()
    )

    # No patterns => drop.
    if not pattern_ids:
        if enrollment is None:
            return _result(reg_id, registration, "no_change")
        _release_seats(set(enrollment.selected_patterns.values_list("id", flat=True)))
        enrollment.delete()
        return _result(reg_id, registration, "dropped")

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
        return _result(reg_id, registration, "no_change", enrollment.id)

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
    return _result(
        reg_id, registration, "created" if created else "updated", enrollment.id
    )


def _result(reg_id, registration, action, enrollment_id=None):
    payload = {
        "registrationId": reg_id,
        "courseCode": registration.course.courseCode,
        "action": action,
    }
    if enrollment_id is not None:
        payload["enrollmentId"] = enrollment_id
    return payload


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
            student=student, letterGrade__in=PASSING_GRADES
        ).values_list("registration__course_id", flat=True)
    )


def _check_eligibility(student, registration, reg_id):
    course = registration.course
    passed = _passed_course_codes(student)

    if course.courseCode in passed:
        raise RegistrationError(
            f"{course.courseCode} has already been passed.", reg_id, code="already_passed"
        )

    # Level 0 courses are open to everyone; otherwise the student must have
    # reached the course's level.
    if course.level and course.level > student.level:
        raise RegistrationError(
            f"{course.courseCode} is a level {course.level} course; "
            f"you are level {student.level}.",
            reg_id,
            code="level",
        )

    # Prerequisites are re-checked here, server side, against the transcript.
    # The client sends a list of what it thinks is available; that list is a
    # suggestion, never an authorisation.
    required = set(course.prerequisites.values_list("courseCode", flat=True))
    missing = required - passed
    if missing:
        raise RegistrationError(
            f"{course.courseCode} requires: {', '.join(sorted(missing))}.",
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

    offered_types = set(
        registration.patterns.values_list("pattern_type", flat=True)
    )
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
                    f"{earlier.pattern.registration.course.courseCode} "
                    f"(P{earlier.start_period}-{earlier.end_period}) overlaps "
                    f"{later.pattern.registration.course.courseCode} "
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

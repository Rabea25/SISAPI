"""
Weekly timetables, for students and for educators.

Both sides produce the same row shape, so one serializer renders either. The
student version used to match two free-text strings (year name and season
label) against per-student AcademicYear/Semester rows to work out which
enrollments were "current"; it is a foreign key comparison now.
"""

from dataclasses import dataclass

from ..models import Enrollment, TimeSlot


@dataclass
class TimetableEntry:
    course_code: str
    course_name: str
    pattern_name: str
    pattern_type: str
    day: int
    day_name: str
    start: int
    end: int
    location: str | None
    educator: str | None
    group_number: int


def _entry(slot, pattern, registration):
    return TimetableEntry(
        course_code=registration.course.course_code,
        course_name=registration.course.course_name,
        pattern_name=pattern.pattern_name,
        pattern_type=pattern.pattern_type,
        day=slot.day,
        day_name=slot.get_day_display(),
        start=slot.start_period,
        end=slot.end_period,
        location=slot.location,
        educator=slot.educator.name_en if slot.educator else None,
        group_number=registration.group_number,
    )


def student_timetable(student, term):
    enrollments = (
        Enrollment.objects.filter(student=student, registration__term=term)
        .select_related("registration__course")
        .prefetch_related("selected_patterns__time_slots__educator")
    )

    entries = [
        _entry(slot, pattern, enrollment.registration)
        for enrollment in enrollments
        for pattern in enrollment.selected_patterns.all()
        for slot in pattern.time_slots.all()
    ]
    entries.sort(key=lambda e: (e.day, e.start))
    return entries


def educator_timetable(educator, term):
    slots = (
        TimeSlot.objects.filter(educator=educator, pattern__registration__term=term)
        .select_related("pattern__registration__course")
        .distinct()
    )
    return [_entry(s, s.pattern, s.pattern.registration) for s in slots]

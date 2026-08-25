"""What an educator is teaching this term."""

from dataclasses import dataclass

from django.db.models import Count, Q

from ..models import Registration


@dataclass
class TeachingCourse:
    registration_id: int
    course_code: str
    course_name: str
    credits: int
    group_number: int
    enrolled_students: int
    capacity: int


def educator_courses(educator, term):
    """
    The offerings this educator teaches, with headcounts.

    The headcount used to be a separate COUNT(*) per offering. It is an
    annotation now, so the whole list costs one query however many courses
    somebody teaches.

    `distinct=True` is doing real work: the row set is already multiplied by the
    join to patterns -> time_slots that selects the educator's offerings, and
    the count crosses a second multi-valued path of its own. Without it the
    same enrollment would be counted once per matching time slot.
    """
    registrations = (
        Registration.objects.filter(
            term=term, patterns__time_slots__educator=educator
        )
        .select_related("course")
        .prefetch_related("patterns")
        .annotate(
            taught_students=Count(
                "enrollments",
                distinct=True,
                filter=Q(
                    enrollments__selected_patterns__time_slots__educator=educator
                ),
            )
        )
        .distinct()
    )

    return [
        TeachingCourse(
            registration_id=registration.id,
            course_code=registration.course.course_code,
            course_name=registration.course.course_name,
            credits=registration.course.credits,
            group_number=registration.group_number,
            enrolled_students=registration.taught_students,
            # Prefetched, so this is one query for the whole list rather than
            # one per offering.
            capacity=sum(p.capacity for p in registration.patterns.all()),
        )
        for registration in registrations
    ]

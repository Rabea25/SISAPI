"""What an educator is teaching this term."""

from dataclasses import dataclass

from ..models import Enrollment, Registration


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
    registrations = (
        Registration.objects.filter(
            term=term, patterns__time_slots__educator=educator
        )
        .select_related("course")
        .prefetch_related("patterns")
        .distinct()
    )

    courses = []
    for registration in registrations:
        # One COUNT per offering (defect #17). Left in place on purpose: the
        # performance pass rewrites it as a single annotated query, and it
        # needs a measurable starting point to rewrite against.
        student_count = (
            Enrollment.objects.filter(
                registration=registration,
                selected_patterns__time_slots__educator=educator,
            )
            .distinct()
            .count()
        )

        courses.append(
            TeachingCourse(
                registration_id=registration.id,
                course_code=registration.course.course_code,
                course_name=registration.course.course_name,
                credits=registration.course.credits,
                group_number=registration.group_number,
                enrolled_students=student_count,
                capacity=sum(p.capacity for p in registration.patterns.all()),
            )
        )
    return courses

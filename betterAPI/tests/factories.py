"""
Object factories for the test suite.

Every factory produces a *valid* row on its own, so a test only has to state
the part it cares about. `StudentFactory()` is a whole student; a test about
level eligibility writes `StudentFactory(level=1)` and says nothing about
national IDs or addresses.

Note what these do NOT replace: `manage.py seed`. The seed command is
deterministic on purpose -- the benchmark numbers from v0 onward were all taken
against byte-identical data, and regenerating that fixture through factories
would silently invalidate the comparison. Factories are for tests; the seed is
a fixture with a different job.
"""

import factory
from django.contrib.auth import get_user_model

from ..models import (
    Course,
    Department,
    Educator,
    Enrollment,
    GradeAuditLog,
    Registration,
    SchedulePattern,
    Student,
    StudentTermRecord,
    Term,
    TimeSlot,
)

User = get_user_model()

TEST_PASSWORD = "test-password-123"

_ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def short_code(n, width):
    """
    Base-36 identifier that fits a narrow column.

    Department.code is three characters and Course.course_code is six. A
    decimal sequence overflows the first after 99 objects -- and because
    factory sequences are global to a pytest session, that is reached partway
    through a suite this size and only when the modules happen to run in the
    wrong order. Base-36 gives 46,656 codes in three characters instead of 100.
    """
    digits = ""
    while n:
        n, remainder = divmod(n, 36)
        digits = _ALPHABET[remainder] + digits
    return (digits or "0").rjust(width, "0")[-width:]


class DepartmentFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = Department
        django_get_or_create = ("code",)

    code = factory.Sequence(lambda n: short_code(n, 3))
    name = factory.Sequence(lambda n: f"Department {n:02d}")
    desc = "A department."


class TermFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = Term
        django_get_or_create = ("year_start", "season")

    year_start = 2024
    season = "fall"
    # Never current by default: `only_one_current_term` is a partial unique
    # index, so two factories both defaulting to True would collide.
    is_current = False
    registration_open = True
    max_credit_hours = 21


class StudentFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = Student

    student_id = factory.Sequence(lambda n: f"{10000 + n}")
    name_en = factory.Sequence(lambda n: f"Student {n:04d}")
    name_ar = factory.Sequence(lambda n: f"طالب {n:04d}")
    national_id = factory.Sequence(lambda n: f"30{n:012d}")
    department = factory.SubFactory(DepartmentFactory)
    level = 2
    earned_hours = 60
    date_of_birth = "2003-01-01"
    address = "1 University Road"
    email = factory.Sequence(lambda n: f"student{n:04d}@university.edu")
    status = "active"


class EducatorFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = Educator

    educator_id = factory.Sequence(lambda n: f"{50000 + n}")
    name_en = factory.Sequence(lambda n: f"Educator {n:03d}")
    name_ar = factory.Sequence(lambda n: f"مدرس {n:03d}")
    national_id = factory.Sequence(lambda n: f"29{n:012d}")
    department = factory.SubFactory(DepartmentFactory)
    type = "Lecturer"
    email = factory.Sequence(lambda n: f"educator{n:03d}@university.edu")


class CourseFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = Course

    course_code = factory.Sequence(lambda n: f"C{short_code(n, 5)}")
    course_name = factory.Sequence(lambda n: f"Course {n:04d}")
    credits = 3
    level = 1
    type = "core"

    @factory.post_generation
    def departments(self, create, extracted, **kwargs):
        if not create:
            return
        self.departments.set(extracted or [])

    @factory.post_generation
    def prerequisites(self, create, extracted, **kwargs):
        if not create:
            return
        self.prerequisites.set(extracted or [])


class RegistrationFactory(factory.django.DjangoModelFactory):
    """A course offering in a term."""

    class Meta:
        model = Registration

    course = factory.SubFactory(CourseFactory)
    term = factory.SubFactory(TermFactory)
    group_number = 1
    is_active = True


class SchedulePatternFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = SchedulePattern

    registration = factory.SubFactory(RegistrationFactory)
    pattern_name = factory.Sequence(lambda n: f"Section {n}")
    pattern_type = "LEC"
    capacity = 30
    seats_taken = 0


class TimeSlotFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = TimeSlot

    pattern = factory.SubFactory(SchedulePatternFactory)
    educator = factory.SubFactory(EducatorFactory)
    day = 0
    start_period = 1
    end_period = 2
    location = "Hall 1"


class EnrollmentFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = Enrollment

    student = factory.SubFactory(StudentFactory)
    registration = factory.SubFactory(RegistrationFactory)

    @factory.post_generation
    def selected_patterns(self, create, extracted, **kwargs):
        if not create:
            return
        self.selected_patterns.set(extracted or [])


class StudentTermRecordFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = StudentTermRecord

    student = factory.SubFactory(StudentFactory)
    term = factory.SubFactory(TermFactory)


class GradeAuditLogFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = GradeAuditLog

    enrollment = factory.SubFactory(EnrollmentFactory)


class StudentUserFactory(factory.django.DjangoModelFactory):
    """
    An account attached to a Student profile.

    role and profile have to agree -- `user_role_matches_profile` is a database
    CheckConstraint, not a convention -- so the two are set together here and
    cannot drift apart in a test.
    """

    class Meta:
        model = User
        skip_postgeneration_save = True

    student = factory.SubFactory(StudentFactory)
    username = factory.LazyAttribute(lambda o: o.student.student_id)
    role = User.Role.STUDENT
    must_change_password = False

    @factory.post_generation
    def password(self, create, extracted, **kwargs):
        if not create:
            return
        self.set_password(extracted or TEST_PASSWORD)
        self.save()


class EducatorUserFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = User
        skip_postgeneration_save = True

    educator = factory.SubFactory(EducatorFactory)
    username = factory.LazyAttribute(lambda o: o.educator.educator_id)
    role = User.Role.EDUCATOR
    must_change_password = False

    @factory.post_generation
    def password(self, create, extracted, **kwargs):
        if not create:
            return
        self.set_password(extracted or TEST_PASSWORD)
        self.save()


class AdminUserFactory(factory.django.DjangoModelFactory):
    class Meta:
        model = User
        skip_postgeneration_save = True

    username = factory.Sequence(lambda n: f"admin{n}")
    role = User.Role.ADMIN
    is_staff = True
    is_superuser = True
    must_change_password = False

    @factory.post_generation
    def password(self, create, extracted, **kwargs):
        if not create:
            return
        self.set_password(extracted or TEST_PASSWORD)
        self.save()

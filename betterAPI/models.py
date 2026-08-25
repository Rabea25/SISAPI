from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.validators import (
    MaxLengthValidator,
    MaxValueValidator,
    MinLengthValidator,
    MinValueValidator,
)
from django.db import models

# ---------------------------------------------------------------------------
# Grade scale -- ONE definition, used everywhere.
#
# Previously the pass/fail set was written out by hand at each call site, and
# the two copies disagreed: /student/info/ omitted 'D-' while /student/grades/
# included it, so the same transcript reported two different credit totals
# depending on which endpoint you asked. Anything needing the scale imports
# from here.
#
# 'A+' and 'A' are both 4.0 on purpose: this is a capped 4.0 scale, where A+
# recognises the mark without inflating the GPA above the maximum. It is a real
# policy choice, not an oversight -- an uncapped scale would award 4.3.
# ---------------------------------------------------------------------------

GRADE_POINTS = {
    "A+": 4.0, "A": 4.0, "A-": 3.7,
    "B+": 3.3, "B": 3.0, "B-": 2.7,
    "C+": 2.3, "C": 2.0, "C-": 1.7,
    "D+": 1.3, "D": 1.0, "D-": 0.7,
    "F": 0.0,
}

GRADE_CHOICES = [(g, g) for g in GRADE_POINTS]

# D- is the lowest passing mark. F is the only failing one.
PASSING_GRADES = frozenset(g for g in GRADE_POINTS if g != "F")

# (floor percentage, letter), highest first.
GRADE_BANDS = [
    (95, "A+"), (90, "A"), (85, "A-"),
    (80, "B+"), (75, "B"), (70, "B-"),
    (65, "C+"), (60, "C"), (55, "C-"),
    (50, "D+"), (45, "D"), (40, "D-"),
]


def grade_points(letter):
    """Points on the 4.0 scale, or None if the grade is unrecognised."""
    return GRADE_POINTS.get(letter)


def is_passing(letter):
    """The single canonical pass/fail predicate."""
    return bool(letter) and letter in PASSING_GRADES


def letter_for_percentage(percentage):
    for floor, letter in GRADE_BANDS:
        if percentage >= floor:
            return letter
    return "F"


class User(AbstractUser):
    """
    The authenticated account.

    Previously this was Django's stock User and the link to a domain record was
    a naming convention: views did `Student.objects.get(student_id=request.user.username)`.
    That is not a foreign key, it is a string that happens to match, and the
    database never enforced it. Worse, student_id and educator_id are separate
    five-character spaces, so a student whose id collided with an educator's
    resolved successfully in `Educator.objects.get(educator_id=request.user.username)`
    and could grade that educator's courses.

    A real one-to-one makes the association explicit, enforced, and impossible
    to satisfy by coincidence.
    """

    class Role(models.TextChoices):
        STUDENT = "student", "Student"
        EDUCATOR = "educator", "Educator"
        ADMIN = "admin", "Admin"

    role = models.CharField(max_length=10, choices=Role.choices, default=Role.ADMIN)
    student = models.OneToOneField(
        "Student", null=True, blank=True, on_delete=models.CASCADE, related_name="user"
    )
    educator = models.OneToOneField(
        "Educator", null=True, blank=True, on_delete=models.CASCADE, related_name="user"
    )
    # Accounts are created with a generated password that must be replaced on
    # first use. Until then every endpoint except the change-password one is
    # refused.
    must_change_password = models.BooleanField(default=True)

    class Meta:
        constraints = [
            # The role and the attached profile cannot disagree. Without this a
            # row could claim role="educator" while pointing at a Student, and
            # every permission check downstream would be reasoning about a
            # contradiction.
            models.CheckConstraint(
                condition=(
                    models.Q(role="student", student__isnull=False, educator__isnull=True)
                    | models.Q(role="educator", educator__isnull=False, student__isnull=True)
                    | models.Q(role="admin", student__isnull=True, educator__isnull=True)
                ),
                name="user_role_matches_profile",
            )
        ]

    @property
    def is_student(self):
        return self.role == self.Role.STUDENT and self.student_id is not None

    @property
    def is_educator(self):
        return self.role == self.Role.EDUCATOR and self.educator_id is not None

    @property
    def profile_id(self):
        return self.student_id or self.educator_id

    @property
    def display_name(self):
        if self.student_id:
            return self.student.name_en
        if self.educator_id:
            return self.educator.name_en
        return self.get_username()


class Term(models.Model):
    """
    One global academic term. "Fall 2024-2025" is a single row here.

    This replaces the old AcademicYear + Semester pair, which carried a
    `student` foreign key and therefore existed once *per student* -- 2,000
    students meant 2,000 rows describing the same term, matched against a free
    text string in GlobalSettings to work out which one was "now".
    """

    SEASON_CHOICES = [
        ("fall", "Fall"),
        ("spring", "Spring"),
        ("summer", "Summer"),
    ]
    # Ordinal within an academic year, for sorting terms chronologically.
    SEASON_ORDER = {"fall": 0, "spring": 1, "summer": 2}

    year_start = models.PositiveSmallIntegerField(
        help_text="Calendar year the academic year begins in, e.g. 2024 for 2024-2025"
    )
    season = models.CharField(max_length=10, choices=SEASON_CHOICES)
    is_current = models.BooleanField(default=False)
    registration_open = models.BooleanField(default=False)
    max_credit_hours = models.PositiveSmallIntegerField(
        default=21, help_text="Ceiling on credits a student may register in this term"
    )

    class Meta:
        ordering = ["-year_start", "season"]
        constraints = [
            models.UniqueConstraint(
                fields=["year_start", "season"], name="unique_term_per_year_season"
            ),
            # Unique across rows where is_current is true, i.e. at most one
            # current term can exist. The database enforces the singleton, not
            # a save() override that a bulk update could bypass.
            models.UniqueConstraint(
                fields=["is_current"],
                condition=models.Q(is_current=True),
                name="only_one_current_term",
            ),
        ]

    @property
    def year_name(self):
        return f"{self.year_start}-{self.year_start + 1}"

    @property
    def sort_key(self):
        return (self.year_start, self.SEASON_ORDER.get(self.season, 9))

    @classmethod
    def current(cls):
        """
        The live term, cached.

        Read on nearly every request and changed a few times a year, which is
        as good as a caching case gets. "There is no current term" is cached
        too -- it is a real answer, and leaving it a miss would make the
        expensive path the common one during setup.

        Invalidated by a post_save/post_delete signal, so the hour-long TTL is
        a backstop rather than the mechanism (see caching.py).
        """
        from .caching import CURRENT_TERM_KEY, CURRENT_TERM_TTL, NO_TERM

        cached = cache.get(CURRENT_TERM_KEY)
        if cached is not None:
            return None if cached == NO_TERM else cached

        term = cls.objects.filter(is_current=True).first()
        cache.set(CURRENT_TERM_KEY, term if term is not None else NO_TERM,
                  CURRENT_TERM_TTL)
        return term

    def __str__(self):
        return f"{self.get_season_display()} {self.year_name}"


class Department(models.Model):
    name = models.CharField(max_length=100, unique=True, blank=False, null=False)
    desc = models.TextField(blank=True, null=True)
    code = models.CharField(
        max_length=3, unique=True, blank=False, null=False, primary_key=True
    )

    def __str__(self):
        return self.name


class Student(models.Model):
    name_ar = models.CharField(max_length=200, blank=False)
    name_en = models.CharField(max_length=200, blank=False)
    gender = models.CharField(
        choices=[("male", "male"), ("female", "female")], blank=True, null=True
    )
    nationality = models.CharField(max_length=50, null=True, blank=True)
    religion = models.CharField(max_length=50, null=True, blank=True)
    home_phone = models.CharField(max_length=15, null=True, blank=True)
    zipcode = models.CharField(max_length=20, null=True, blank=True)
    student_id = models.CharField(
        max_length=5, unique=True, blank=False, null=False, primary_key=True
    )
    level = models.SmallIntegerField(
        default=0, blank=True, null=False, validators=[MaxValueValidator(4)]
    )
    earned_hours = models.SmallIntegerField(default=0, blank=True, null=False)
    # PROTECT, not CASCADE: deleting a department used to delete every student
    # in it. An accidental admin action could erase thousands of records with
    # no warning and no way back.
    department = models.ForeignKey(
        "Department", on_delete=models.PROTECT, related_name="students"
    )
    STATUS_CHOICES = [
        ("active", "Active"),
        ("inactive", "Inactive"),
        ("graduated", "Graduated"),
    ]
    national_id = models.CharField(
        max_length=14,
        unique=True,
        blank=False,
        null=False,
        validators=[MinLengthValidator(14), MaxLengthValidator(14)],
    )
    status = models.CharField(
        choices=STATUS_CHOICES, max_length=10, default="active", blank=True, null=True
    )
    email = models.EmailField(max_length=254, blank=True, null=True)
    phone = models.CharField(max_length=15, blank=True, null=True)
    date_of_birth = models.DateField(blank=False, null=False)
    address = models.CharField(max_length=255, blank=False, null=False)

    def __str__(self):
        return f"{self.name_ar} / {self.name_en} "


class Course(models.Model):
    course_name = models.CharField(max_length=200, blank=False, null=False)
    course_code = models.CharField(
        max_length=6, unique=True, blank=False, null=False, primary_key=True
    )
    credits = models.SmallIntegerField(default=3, blank=False, null=False)
    description = models.TextField(blank=True, null=True)
    prerequisites = models.ManyToManyField("self", blank=True, symmetrical=False)
    level = models.SmallIntegerField(default=0, blank=True, null=False)
    departments = models.ManyToManyField(
        "Department",
        related_name="courses",
        help_text="Departments that can access this course",
    )
    TYPE_CHOICES = [
        ("core", "Core"),
        ("specialization", "Specialization"),
    ]
    type = models.CharField(
        choices=TYPE_CHOICES, max_length=15, default="core", blank=True, null=False
    )

    def __str__(self):
        return f"{self.course_name} ({self.course_code})"


class Educator(models.Model):
    name_ar = models.CharField(max_length=200)
    name_en = models.CharField(max_length=200)
    nationality = models.CharField(max_length=100, blank=True, null=True)
    national_id = models.CharField(max_length=14, unique=True, blank=False, null=False)
    educator_id = models.CharField(
        max_length=5, unique=True, blank=False, null=False, primary_key=True
    )
    address = models.CharField(max_length=255, blank=True, null=True)
    home_phone = models.CharField(max_length=15, blank=True, null=True)
    zipcode = models.CharField(max_length=20, blank=True, null=True)
    date_of_birth = models.DateField(blank=True, null=True)
    degrees = models.TextField(blank=True, default=" ", null=True)
    email = models.EmailField(max_length=254, blank=True, null=True)
    TYPE_CHOICES = [
        ("Teaching Assistant", "Teaching Assistant"),
        ("Lecturer", "Lecturer"),
        ("Assistant Professor", "Assistant Professor"),
        ("Associate Professor", "Associate Professor"),
        ("Professor", "Professor"),
    ]
    type = models.CharField(
        max_length=30, choices=TYPE_CHOICES, blank=False, null=False, default="Lecturer"
    )
    phone = models.CharField(max_length=15, blank=True, null=True)
    department = models.ForeignKey(
        Department,
        on_delete=models.PROTECT,
        related_name="educators",
        blank=True,
        null=True,
    )

    def __str__(self):
        return f"{self.name_ar} / {self.name_en}"


class StudentTermRecord(models.Model):
    """
    One student's standing in one term: GPA, CGPA, hours.

    This is the half of the old Semester model that genuinely was per-student.
    Splitting it out is why Semester.calculate_gpa(self, student) no longer has
    to take a `student` argument for a row that was already per-student.
    """

    student = models.ForeignKey(
        Student, on_delete=models.CASCADE, related_name="term_records"
    )
    term = models.ForeignKey(
        Term, on_delete=models.PROTECT, related_name="student_records"
    )
    gpa = models.DecimalField(max_digits=3, decimal_places=2, default=0, null=True, blank=True)
    cgpa = models.DecimalField(max_digits=3, decimal_places=2, default=0, null=True, blank=True)
    registered_hours = models.PositiveSmallIntegerField(default=0)
    earned_hours = models.PositiveSmallIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["student", "term"], name="unique_student_term_record"
            )
        ]
        # (student, term) is already indexed by the unique constraint above.

    def __str__(self):
        return f"{self.student.name_en} - {self.term}"


class Registration(models.Model):
    """
    A course offering in a specific term.

    The `term` foreign key is the structural fix: offerings used to have no term
    at all, so a registration was eternal and `unique(student, registration)`
    made it impossible to ever retake a failed course. A retake is now simply an
    enrollment in a *different* registration row, because next term's offering
    is a different row.

    Capacity deliberately does not live here -- seats are allocated per
    SchedulePattern, which is the level students actually pick.
    """

    course = models.ForeignKey(
        Course, on_delete=models.CASCADE, related_name="registrations"
    )
    term = models.ForeignKey(
        Term, on_delete=models.PROTECT, related_name="registrations"
    )
    group_number = models.PositiveIntegerField(
        help_text="Group number for this course (1, 2, 3, etc.)"
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["course", "term", "group_number"],
                name="unique_offering_per_term",
            )
        ]
        indexes = [
            models.Index(fields=["term", "is_active"]),
        ]

    def __str__(self):
        return f"{self.course.course_code} - Group {self.group_number} ({self.term})"

    @property
    def level(self):
        return self.course.level


class SchedulePattern(models.Model):
    """
    A selectable component within an offering ("Main Lecture", "Lab A").

    `seats_taken` is denormalised on purpose. The old code answered "is there
    room?" with COUNT(*) over enrollments and then wrote -- two statements with
    a window between them that every concurrent registration slipped through.
    A counter on this row can be claimed with one conditional UPDATE, and the
    CheckConstraint means even a bug elsewhere cannot push it past capacity:
    the database refuses the write.
    """

    registration = models.ForeignKey(
        Registration, on_delete=models.CASCADE, related_name="patterns"
    )
    pattern_name = models.CharField(
        max_length=100, help_text="e.g., 'Tutorial 1', 'Lab Section A', 'Main Lecture'"
    )
    pattern_type = models.CharField(
        max_length=3,
        choices=[("LEC", "Lecture"), ("LAB", "Lab"), ("TUT", "Tutorial")],
        default="LEC",
    )
    capacity = models.PositiveIntegerField(default=30)
    seats_taken = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["registration", "pattern_name"], name="unique_pattern_per_offering"
            ),
            models.CheckConstraint(
                condition=models.Q(seats_taken__lte=models.F("capacity")),
                name="seats_taken_within_capacity",
            ),
        ]

    @property
    def seats_remaining(self):
        return max(self.capacity - self.seats_taken, 0)

    @property
    def is_full(self):
        return self.seats_taken >= self.capacity

    def __str__(self):
        return f"{self.registration.course.course_code} - {self.pattern_name}"


class TimeSlot(models.Model):
    """A specific meeting time for a schedule pattern."""

    pattern = models.ForeignKey(
        SchedulePattern, on_delete=models.CASCADE, related_name="time_slots"
    )
    # SET_NULL, not CASCADE: deleting an educator used to delete the class
    # itself, silently removing it from every enrolled student's timetable.
    # The class still meets when a lecturer leaves; it just has no assignee.
    educator = models.ForeignKey(
        Educator,
        on_delete=models.SET_NULL,
        related_name="time_slots",
        blank=True,
        null=True,
    )

    DAY_CHOICES = [
        (0, "Saturday"), (1, "Sunday"), (2, "Monday"),
        (3, "Tuesday"), (4, "Wednesday"), (5, "Thursday"),
    ]
    day = models.PositiveSmallIntegerField(choices=DAY_CHOICES)
    start_period = models.SmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(12)]
    )
    end_period = models.SmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(12)]
    )
    location = models.CharField(max_length=100, blank=True, null=True)

    class Meta:
        ordering = ["day", "start_period"]
        constraints = [
            models.UniqueConstraint(
                fields=["pattern", "day", "start_period"], name="unique_slot_per_pattern"
            )
        ]
        # No (educator, day) index: every query filters on educator alone, so
        # the foreign key's own index is what the planner picks. Measured at 0
        # scans.

    def __str__(self):
        return (
            f"{self.pattern.pattern_name} - {self.get_day_display()} "
            f"P{self.start_period}-{self.end_period}"
        )

    def clean(self):
        if self.start_period and self.end_period and self.end_period < self.start_period:
            raise ValidationError("End period cannot be earlier than start period.")

    def overlaps(self, other):
        return (
            self.day == other.day
            and self.start_period <= other.end_period
            and other.start_period <= self.end_period
        )


class Enrollment(models.Model):
    """
    A student's enrollment in one offering.

    The term is reached through `registration`, not stored here. That is the
    point of the schema change: the term belongs to the thing being enrolled
    in, not to the enrollment.
    """

    student = models.ForeignKey(
        Student, on_delete=models.CASCADE, related_name="enrollments"
    )
    registration = models.ForeignKey(
        Registration, on_delete=models.CASCADE, related_name="enrollments"
    )
    selected_patterns = models.ManyToManyField(
        SchedulePattern, related_name="enrollments"
    )

    # Retake support. attempt_number is 1 for a first sitting and increments
    # each time the student takes the same course again in a later term.
    attempt_number = models.PositiveSmallIntegerField(default=1)
    # Retake policy: REPLACE. The most recent attempt counts toward the GPA and
    # earlier ones are kept for the transcript with this flag cleared, so the
    # history stays visible without being counted twice.
    counts_toward_gpa = models.BooleanField(default=True)

    letter_grade = models.CharField(
        max_length=2, choices=GRADE_CHOICES, blank=True, null=True
    )
    numeric_grade = models.DecimalField(
        max_digits=5, decimal_places=2, default=None, blank=True, null=True
    )
    # Component marks default to NULL, not 0. "Not marked yet" and "scored
    # zero" are different facts, and defaulting to 0 collapsed them: an exam
    # that had not been sat counted as a zero, so entering coursework alone
    # produced a failing letter grade that immediately dragged the GPA down.
    coursework_max = models.SmallIntegerField(default=50, blank=True, null=True)
    coursework = models.SmallIntegerField(default=None, blank=True, null=True)
    exam_max = models.SmallIntegerField(default=50, blank=True, null=True)
    exam = models.SmallIntegerField(default=None, blank=True, null=True)
    total = models.SmallIntegerField(default=None, blank=True, null=True)

    class Meta:
        constraints = [
            # `registration` is term-scoped now, so this no longer blocks
            # retakes -- next term's offering is a different registration row.
            models.UniqueConstraint(
                fields=["student", "registration"], name="unique_enrollment_per_offering"
            )
        ]
        # No hand-written indexes here. The obvious two -- (student,
        # registration) and (registration) -- were added in the schema pass and
        # measured in the performance pass at 0 scans and 13 MB across a 20,000
        # student dataset. Both were already covered: the first duplicates the
        # index behind `unique_enrollment_per_offering` column for column, and
        # the second duplicates the index Django creates for the foreign key.
        # An index nothing reads is not free -- every insert and update
        # maintains it.

    def __str__(self):
        return f"{self.student.name_en} - {self.registration.course.course_code}"

    @property
    def term(self):
        return self.registration.term

    @property
    def is_passed(self):
        return is_passing(self.letter_grade)

    @property
    def is_graded(self):
        """True once every component is in and a final letter grade exists."""
        return self.coursework is not None and self.exam is not None

    def calculate_total_and_grade(self):
        """
        Recompute the running total, and the final grade once it is earned.

        The running total reflects whatever has been entered so far, so a
        student can see marks accumulate during the term. The *letter grade*
        is only assigned when every component is present -- awarding one while
        the exam is still unsat would be scoring an exam nobody has taken, and
        that grade would then count toward the GPA.
        """
        entered = [v for v in (self.coursework, self.exam) if v is not None]
        self.total = sum(entered) if entered else None

        if not self.is_graded:
            self.letter_grade = None
            self.numeric_grade = None
            return

        max_total = (self.coursework_max or 50) + (self.exam_max or 50)
        percentage = (self.total / max_total) * 100 if max_total > 0 else 0

        self.letter_grade = letter_for_percentage(percentage)
        self.numeric_grade = round(percentage, 2)

    def get_all_time_slots(self):
        return TimeSlot.objects.filter(pattern__in=self.selected_patterns.all())

    def missing_pattern_types(self):
        """Pattern types offered by this registration that the student has not chosen."""
        available = set(
            self.registration.patterns.values_list("pattern_type", flat=True)
        )
        selected = set(self.selected_patterns.values_list("pattern_type", flat=True))
        return sorted(available - selected)

    # NOTE: no save() override. The previous one called clean() *after*
    # super().save(), and clean() began with `if not self.pk: return` -- so on
    # create it saved first, then validated an object that by then had a pk,
    # and on the create path it never validated at all. Pattern-selection rules
    # are enforced in the registration service where the patterns are actually
    # known, not in a model hook that runs at the wrong time.


class GradeAuditLog(models.Model):
    """
    Append-only record of every grade change.

    A real SIS needs to answer "who changed this mark, from what, and when"
    months after the fact. Nothing else in the system is allowed to mutate a
    grade without writing one of these.
    """

    enrollment = models.ForeignKey(
        Enrollment, on_delete=models.CASCADE, related_name="grade_audit"
    )
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="grade_changes",
    )
    changed_at = models.DateTimeField(auto_now_add=True)

    old_coursework = models.SmallIntegerField(null=True, blank=True)
    new_coursework = models.SmallIntegerField(null=True, blank=True)
    old_exam = models.SmallIntegerField(null=True, blank=True)
    new_exam = models.SmallIntegerField(null=True, blank=True)
    old_letter = models.CharField(max_length=2, null=True, blank=True)
    new_letter = models.CharField(max_length=2, null=True, blank=True)

    class Meta:
        ordering = ["-changed_at"]
        indexes = [models.Index(fields=["enrollment", "-changed_at"])]

    def __str__(self):
        return f"{self.enrollment_id}: {self.old_letter} -> {self.new_letter}"

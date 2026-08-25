"""Model serializers for the administrative CRUD endpoints."""

from rest_framework import serializers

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
from .base import CamelCaseModelSerializer


class DepartmentSerializer(CamelCaseModelSerializer):
    class Meta:
        model = Department
        fields = ["code", "name", "desc"]


class DepartmentBriefSerializer(CamelCaseModelSerializer):
    """The nested form: what a department looks like inside someone's profile."""

    description = serializers.CharField(source="desc", read_only=True)

    class Meta:
        model = Department
        fields = ["code", "name", "description"]


class StudentSerializer(CamelCaseModelSerializer):
    class Meta:
        model = Student
        fields = [
            "student_id", "name_ar", "name_en", "gender", "nationality",
            "religion", "home_phone", "zipcode", "level", "earned_hours",
            "department", "national_id", "status", "email", "phone",
            "date_of_birth", "address",
        ]

    def validate(self, data):
        # Blank names passed the model's `blank=False` only on full_clean(),
        # which a DRF write never calls.
        if self.instance is None and not (data.get("name_en") and data.get("name_ar")):
            raise serializers.ValidationError(
                {"nameEn": "Both English and Arabic names are required."}
            )
        return data


class CourseSerializer(CamelCaseModelSerializer):
    class Meta:
        model = Course
        fields = [
            "course_code", "course_name", "credits", "description",
            "prerequisites", "level", "departments", "type",
        ]


class EducatorSerializer(CamelCaseModelSerializer):
    class Meta:
        model = Educator
        fields = [
            "educator_id", "name_ar", "name_en", "nationality", "national_id",
            "address", "home_phone", "zipcode", "date_of_birth", "degrees",
            "email", "type", "phone", "department",
        ]

    def validate(self, data):
        if self.instance is None and not (data.get("name_en") and data.get("name_ar")):
            raise serializers.ValidationError(
                {"nameEn": "Both English and Arabic names are required."}
            )
        return data


class TermSerializer(CamelCaseModelSerializer):
    """
    Replaces the old AcademicYear/Semester/GlobalSettings trio. `is_current`
    and `registration_open` live on the term itself, so there is no settings
    row holding strings to be matched against year names.
    """

    year_name = serializers.CharField(read_only=True)
    season_display = serializers.CharField(source="get_season_display", read_only=True)

    class Meta:
        model = Term
        fields = [
            "id", "year_start", "year_name", "season", "season_display",
            "is_current", "registration_open", "max_credit_hours",
        ]


class StudentTermRecordSerializer(CamelCaseModelSerializer):
    student_name = serializers.CharField(source="student.name_en", read_only=True)
    term_display = serializers.CharField(source="term.__str__", read_only=True)

    class Meta:
        model = StudentTermRecord
        fields = [
            "id", "student", "student_name", "term", "term_display",
            "gpa", "cgpa", "registered_hours", "earned_hours",
        ]


class RegistrationSerializer(CamelCaseModelSerializer):
    """A course offering, now scoped to a term."""

    course_name = serializers.CharField(source="course.course_name", read_only=True)
    course_code = serializers.CharField(source="course.course_code", read_only=True)
    level = serializers.IntegerField(source="course.level", read_only=True)
    term_display = serializers.CharField(source="term.__str__", read_only=True)

    class Meta:
        model = Registration
        fields = [
            "id", "course", "course_code", "course_name", "level",
            "term", "term_display", "group_number", "is_active",
        ]

    def validate(self, data):
        course = data.get("course")
        term = data.get("term")
        group_number = data.get("group_number")

        if Registration.objects.filter(
            course=course, term=term, group_number=group_number
        ).exclude(pk=self.instance.pk if self.instance else None).exists():
            raise serializers.ValidationError(
                f"{course.course_code} group {group_number} already exists for {term}."
            )
        return data


class EnrollmentSerializer(CamelCaseModelSerializer):
    student_name = serializers.CharField(source="student.name_en", read_only=True)
    course_code = serializers.CharField(
        source="registration.course.course_code", read_only=True
    )
    course_name = serializers.CharField(
        source="registration.course.course_name", read_only=True
    )
    # The term is reached through the offering. The old serializer compared
    # `data['semester']` against `registration.semester`, a field that had been
    # removed from Registration -- so validate() raised on every write and the
    # endpoint could not be used at all.
    term = serializers.IntegerField(source="registration.term_id", read_only=True)
    term_display = serializers.CharField(
        source="registration.term.__str__", read_only=True
    )

    class Meta:
        model = Enrollment
        fields = [
            "id", "student", "student_name", "registration",
            "course_code", "course_name", "term", "term_display",
            "selected_patterns", "attempt_number", "counts_toward_gpa",
            "letter_grade", "numeric_grade", "coursework_max",
            "coursework", "exam_max", "exam", "total",
        ]

    def validate(self, data):
        student = data.get("student")
        registration = data.get("registration")

        if Enrollment.objects.filter(
            student=student, registration=registration
        ).exclude(pk=self.instance.pk if self.instance else None).exists():
            raise serializers.ValidationError(
                f"Student {student.student_id} is already enrolled in "
                f"{registration.course.course_code} for {registration.term}."
            )
        return data


class SchedulePatternSerializer(CamelCaseModelSerializer):
    registration_info = serializers.CharField(
        source="registration.__str__", read_only=True
    )
    seats_remaining = serializers.IntegerField(read_only=True)

    class Meta:
        model = SchedulePattern
        fields = [
            "id", "registration", "registration_info", "pattern_name",
            "pattern_type", "capacity", "seats_taken", "seats_remaining",
        ]
        # seats_taken is owned by the registration service's conditional
        # UPDATE. Letting it be written here would walk straight past the
        # capacity check that update performs.
        read_only_fields = ["seats_taken"]

    def validate(self, data):
        registration = data.get("registration")
        pattern_name = data.get("pattern_name")

        if SchedulePattern.objects.filter(
            registration=registration, pattern_name=pattern_name
        ).exclude(pk=self.instance.pk if self.instance else None).exists():
            raise serializers.ValidationError(
                f"Pattern '{pattern_name}' already exists for this offering."
            )
        return data


class TimeSlotSerializer(CamelCaseModelSerializer):
    pattern_info = serializers.CharField(source="pattern.__str__", read_only=True)
    educator_name = serializers.CharField(source="educator.name_en", read_only=True)
    day_name = serializers.CharField(source="get_day_display", read_only=True)

    class Meta:
        model = TimeSlot
        fields = [
            "id", "pattern", "pattern_info", "day", "day_name", "start_period",
            "end_period", "location", "educator", "educator_name",
        ]


class GradeAuditLogSerializer(CamelCaseModelSerializer):
    changed_by_username = serializers.CharField(
        source="changed_by.username", read_only=True
    )

    class Meta:
        model = GradeAuditLog
        fields = [
            "id", "enrollment", "changed_by", "changed_by_username", "changed_at",
            "old_coursework", "new_coursework", "old_exam", "new_exam",
            "old_letter", "new_letter",
        ]

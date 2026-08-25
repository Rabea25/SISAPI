from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from rest_framework import serializers
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer

from .models import (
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


class StudentSerializer(serializers.ModelSerializer):
    class Meta:
        model = Student
        fields = '__all__'

    def validate(self, data):
        if not data.get('nameEn') or not data.get('nameAr'):
            raise ValidationError("Both English and Arabic names are required.")
        return data


class CourseSerializer(serializers.ModelSerializer):
    class Meta:
        model = Course
        fields = '__all__'


class DepartmentSerializer(serializers.ModelSerializer):
    class Meta:
        model = Department
        fields = '__all__'


class EducatorSerializer(serializers.ModelSerializer):
    class Meta:
        model = Educator
        fields = '__all__'

    def validate(self, data):
        if not data.get('nameEn') or not data.get('nameAr'):
            raise ValidationError("Both English and Arabic names are required.")
        return data


class TermSerializer(serializers.ModelSerializer):
    """
    Replaces the old AcademicYear/Semester/GlobalSettings trio. `is_current`
    and `registration_open` live on the term itself, so there is no separate
    settings row holding strings that have to be matched against year names.
    """
    year_name = serializers.CharField(read_only=True)
    season_display = serializers.CharField(source='get_season_display', read_only=True)

    class Meta:
        model = Term
        fields = [
            'id', 'year_start', 'year_name', 'season', 'season_display',
            'is_current', 'registration_open', 'max_credit_hours',
        ]


class StudentTermRecordSerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(source='student.nameEn', read_only=True)
    term_display = serializers.CharField(source='term.__str__', read_only=True)

    class Meta:
        model = StudentTermRecord
        fields = [
            'id', 'student', 'student_name', 'term', 'term_display',
            'gpa', 'cgpa', 'registered_hours', 'earned_hours',
        ]


class RegistrationSerializer(serializers.ModelSerializer):
    """A course offering, now scoped to a term."""
    course_name = serializers.CharField(source='course.courseName', read_only=True)
    course_code = serializers.CharField(source='course.courseCode', read_only=True)
    level = serializers.IntegerField(source='course.level', read_only=True)
    term_display = serializers.CharField(source='term.__str__', read_only=True)

    class Meta:
        model = Registration
        fields = [
            'id', 'course', 'course_code', 'course_name', 'level',
            'term', 'term_display', 'group_number', 'is_active',
        ]

    def validate(self, data):
        course = data.get('course')
        term = data.get('term')
        group_number = data.get('group_number')

        if Registration.objects.filter(
            course=course, term=term, group_number=group_number
        ).exclude(pk=self.instance.pk if self.instance else None).exists():
            raise ValidationError(
                f"{course.courseCode} group {group_number} already exists for {term}."
            )
        return data


class EnrollmentSerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(source='student.nameEn', read_only=True)
    student_id = serializers.CharField(source='student.studentId', read_only=True)
    course_code = serializers.CharField(source='registration.course.courseCode', read_only=True)
    course_name = serializers.CharField(source='registration.course.courseName', read_only=True)
    # The term is reached through the offering. The old serializer compared
    # `data['semester']` against `registration.semester`, a field that had been
    # removed from Registration -- so validate() raised on every single write
    # and the endpoint was unusable (defect #3).
    term = serializers.IntegerField(source='registration.term_id', read_only=True)
    term_display = serializers.CharField(source='registration.term.__str__', read_only=True)

    class Meta:
        model = Enrollment
        fields = [
            'id', 'student', 'student_id', 'student_name', 'registration',
            'course_code', 'course_name', 'term', 'term_display',
            'selected_patterns', 'attempt_number', 'counts_toward_gpa',
            'letterGrade', 'numericGrade', 'courseworkMax',
            'coursework', 'examMax', 'exam', 'total',
        ]

    def validate(self, data):
        student = data.get('student')
        registration = data.get('registration')

        if Enrollment.objects.filter(
            student=student, registration=registration
        ).exclude(pk=self.instance.pk if self.instance else None).exists():
            raise ValidationError(
                f"Student {student.studentId} is already enrolled in "
                f"{registration.course.courseCode} for {registration.term}."
            )
        return data


class SchedulePatternSerializer(serializers.ModelSerializer):
    registration_info = serializers.CharField(source='registration.__str__', read_only=True)
    seats_remaining = serializers.IntegerField(read_only=True)

    class Meta:
        model = SchedulePattern
        fields = [
            'id', 'registration', 'registration_info', 'pattern_name',
            'pattern_type', 'capacity', 'seats_taken', 'seats_remaining',
        ]
        read_only_fields = ['seats_taken']

    def validate(self, data):
        registration = data.get('registration')
        pattern_name = data.get('pattern_name')

        if SchedulePattern.objects.filter(
            registration=registration, pattern_name=pattern_name
        ).exclude(pk=self.instance.pk if self.instance else None).exists():
            raise ValidationError(
                f"Pattern '{pattern_name}' already exists for this offering."
            )
        return data


class TimeSlotSerializer(serializers.ModelSerializer):
    pattern_info = serializers.CharField(source='pattern.__str__', read_only=True)
    educator_name = serializers.CharField(source='educator.nameEn', read_only=True)
    day_name = serializers.CharField(source='get_day_display', read_only=True)

    class Meta:
        model = TimeSlot
        fields = [
            'id', 'pattern', 'pattern_info', 'day', 'day_name', 'start_period',
            'end_period', 'location', 'educator', 'educator_name',
        ]


class GradeAuditLogSerializer(serializers.ModelSerializer):
    changed_by_username = serializers.CharField(source='changed_by.username', read_only=True)

    class Meta:
        model = GradeAuditLog
        fields = [
            'id', 'enrollment', 'changed_by', 'changed_by_username', 'changed_at',
            'old_coursework', 'new_coursework', 'old_exam', 'new_exam',
            'old_letter', 'new_letter',
        ]


class UserCreationSerializer(serializers.Serializer):
    """Create a User account for an existing Student or Educator record."""
    id = serializers.CharField(max_length=10)
    type = serializers.ChoiceField(choices=['student', 'educator'])

    def validate(self, data):
        user_id = data.get('id')
        user_type = data.get('type')
        source_model = Student if user_type == 'student' else Educator

        try:
            data['source_object'] = source_model.objects.get(pk=user_id)
        except source_model.DoesNotExist:
            raise serializers.ValidationError(f"No {user_type} found with the ID '{user_id}'.")

        if User.objects.filter(username=user_id).exists():
            raise serializers.ValidationError(f"A user with the username '{user_id}' already exists.")

        # The one-to-one is the real guard: a profile can hold exactly one
        # account, enforced by the database rather than by this check.
        if hasattr(data['source_object'], 'user'):
            raise serializers.ValidationError(f"That {user_type} already has an account.")

        return data


class LoginSerializer(TokenObtainPairSerializer):
    """
    Adds identity to the token response.

    The client previously had to call /auth/me/ immediately after logging in
    just to discover who it was talking to and what it was allowed to render.
    The role is also embedded in the token itself, so the API can read it
    without a database round trip on every request.
    """

    @classmethod
    def get_token(cls, user):
        token = super().get_token(user)
        token["role"] = user.role
        token["pid"] = user.profile_id
        return token

    def validate(self, attrs):
        data = super().validate(attrs)
        user = self.user
        data["role"] = user.role
        data["id"] = user.profile_id
        data["name"] = user.display_name
        # The client needs to know to route straight to a change-password
        # screen; every other endpoint will refuse it until that happens.
        data["mustChangePassword"] = user.must_change_password
        return data


class ChangePasswordSerializer(serializers.Serializer):
    current_password = serializers.CharField(write_only=True)
    new_password = serializers.CharField(write_only=True)

    def validate_current_password(self, value):
        if not self.context["request"].user.check_password(value):
            raise serializers.ValidationError("Current password is incorrect.")
        return value

    def validate_new_password(self, value):
        user = self.context["request"].user
        if user.check_password(value):
            raise serializers.ValidationError(
                "New password must be different from the current one."
            )
        # Runs AUTH_PASSWORD_VALIDATORS -- length, common passwords, all-numeric.
        validate_password(value, user)
        return value

    def save(self, **kwargs):
        user = self.context["request"].user
        user.set_password(self.validated_data["new_password"])
        user.must_change_password = False
        user.save(update_fields=["password", "must_change_password"])
        return user


class LogoutSerializer(serializers.Serializer):
    refresh = serializers.CharField()

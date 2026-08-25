"""Response shapes for the educator-facing endpoints."""

from rest_framework import serializers

from ..models import Educator
from .base import CamelCaseModelSerializer, CamelCaseSerializer
from .student import TimetableEntrySerializer


class EducatorInfoSerializer(CamelCaseModelSerializer):
    # Department has `name`, not `nameEn`. Reaching for the wrong attribute
    # made /educator/info/ return 500 for every educator in the system; a
    # declared field would not have compiled past the first request.
    department = serializers.CharField(
        source="department.name", read_only=True, default=""
    )

    class Meta:
        model = Educator
        fields = [
            "educator_id", "name_ar", "name_en", "email", "phone",
            "date_of_birth", "address", "degrees", "type", "department",
        ]


class TeachingCourseSerializer(CamelCaseSerializer):
    registration_id = serializers.IntegerField()
    course_code = serializers.CharField()
    course_name = serializers.CharField()
    credits = serializers.IntegerField()
    group_number = serializers.IntegerField()
    enrolled_students = serializers.IntegerField()
    capacity = serializers.IntegerField()


class EducatorCoursesSerializer(CamelCaseSerializer):
    educator_id = serializers.CharField()
    educator_name = serializers.CharField()
    academic_year = serializers.CharField()
    semester = serializers.CharField()
    courses = TeachingCourseSerializer(many=True)


class RosterPatternSerializer(CamelCaseSerializer):
    pattern_name = serializers.CharField()
    pattern_type = serializers.CharField()


class RosterEntrySerializer(CamelCaseSerializer):
    enrollment_id = serializers.IntegerField()
    student_id = serializers.CharField()
    student_name = serializers.CharField()
    student_name_ar = serializers.CharField()
    level = serializers.IntegerField()
    department = serializers.CharField()
    patterns = RosterPatternSerializer(many=True)
    attempt_number = serializers.IntegerField()
    letter_grade = serializers.CharField(allow_null=True)
    numeric_grade = serializers.FloatField(allow_null=True)
    coursework = serializers.IntegerField(allow_null=True)
    coursework_max = serializers.IntegerField(allow_null=True)
    exam = serializers.IntegerField(allow_null=True)
    exam_max = serializers.IntegerField(allow_null=True)
    total = serializers.IntegerField(allow_null=True)
    has_grade = serializers.BooleanField()


class RosterCourseSerializer(CamelCaseSerializer):
    registration_id = serializers.IntegerField()
    course_code = serializers.CharField()
    course_name = serializers.CharField()
    credits = serializers.IntegerField()
    group_number = serializers.IntegerField()
    level = serializers.IntegerField()
    total_enrolled = serializers.IntegerField()
    students_with_grades = serializers.IntegerField()
    students_without_grades = serializers.IntegerField()


class RosterSerializer(CamelCaseSerializer):
    educator_id = serializers.CharField()
    educator_name = serializers.CharField()
    academic_year = serializers.CharField()
    semester = serializers.CharField()
    course_info = RosterCourseSerializer()
    students = RosterEntrySerializer(many=True)


class GradeUpdateSerializer(CamelCaseSerializer):
    """
    One entry in a batch of marks.

    `coursework` and `exam` are optional, and the distinction between "absent"
    and "present but null" is load-bearing: absent leaves the component alone,
    null clears it. A cleared component means "not marked yet", which is why
    those columns are nullable -- defaulting them to 0 made an unsat exam look
    like a zero and produced a failing grade that counted toward the GPA.
    """

    enrollment_id = serializers.IntegerField()
    coursework = serializers.IntegerField(allow_null=True, required=False)
    exam = serializers.IntegerField(allow_null=True, required=False)

    def validate(self, data):
        if "coursework" not in data and "exam" not in data:
            raise serializers.ValidationError(
                "Provide at least one of coursework or exam."
            )
        return data


class GradeChangeSerializer(CamelCaseSerializer):
    enrollment_id = serializers.IntegerField()
    student_id = serializers.CharField()
    student_name = serializers.CharField()
    coursework = serializers.IntegerField(allow_null=True)
    exam = serializers.IntegerField(allow_null=True)
    total = serializers.IntegerField(allow_null=True)
    letter_grade = serializers.CharField(allow_null=True)
    numeric_grade = serializers.FloatField(allow_null=True)


class GradeBatchResultSerializer(CamelCaseSerializer):
    """
    What a successful batch returns.

    There is no `failed` key. Failures are a 400 carrying the rejected entries,
    because the batch is all-or-nothing -- an always-empty list in a 200 was a
    leftover from when this endpoint reported success for discarded writes.
    """

    successful = GradeChangeSerializer(many=True)
    message = serializers.CharField()


class EducatorTimetableSerializer(CamelCaseSerializer):
    educator_id = serializers.CharField()
    educator_name = serializers.CharField()
    academic_year = serializers.CharField()
    semester = serializers.CharField()
    timetable = TimetableEntrySerializer(many=True)

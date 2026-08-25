"""Response shapes for the student-facing endpoints."""

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from ..models import Student
from .base import CamelCaseModelSerializer, CamelCaseSerializer
from .crud import DepartmentBriefSerializer


class StudentInfoSerializer(CamelCaseModelSerializer):
    """
    The student's own profile.

    Note what is absent: nationalId. It is government identity data that no
    screen in this API needs, and it was being handed to the client on every
    profile load. It stays on the model, and stays out of the response.
    """

    status = serializers.CharField(source="get_status_display", read_only=True)
    department = DepartmentBriefSerializer(read_only=True)
    # Computed by services.transcript.annotate_profile and attached to the
    # instance, the same way an .annotate() value would arrive.
    passed_credit_hours = serializers.IntegerField(read_only=True)
    cgpa = serializers.FloatField(read_only=True)
    current_term = serializers.CharField(read_only=True, allow_null=True)
    current_semester = serializers.CharField(read_only=True, allow_null=True)
    current_academic_year = serializers.CharField(read_only=True, allow_null=True)

    class Meta:
        model = Student
        fields = [
            "student_id", "name_ar", "name_en", "email", "phone",
            "date_of_birth", "address", "gender", "nationality", "religion",
            "home_phone", "zipcode", "status", "level", "earned_hours",
            "passed_credit_hours", "cgpa", "department",
            "current_term", "current_semester", "current_academic_year",
        ]


class CourseResultSerializer(CamelCaseSerializer):
    course_code = serializers.CharField()
    course_name = serializers.CharField()
    credits = serializers.IntegerField()
    letter_grade = serializers.CharField(allow_null=True)
    numeric_grade = serializers.FloatField(allow_null=True)
    coursework = serializers.IntegerField(allow_null=True)
    coursework_max = serializers.IntegerField()
    exam = serializers.IntegerField(allow_null=True)
    exam_max = serializers.IntegerField()
    total = serializers.IntegerField(allow_null=True)
    attempt_number = serializers.IntegerField()
    counts_toward_gpa = serializers.BooleanField()
    has_grade = serializers.BooleanField()
    is_passed = serializers.BooleanField(allow_null=True)
    is_in_progress = serializers.BooleanField()


class TermResultSerializer(CamelCaseSerializer):
    term_id = serializers.IntegerField()
    year_name = serializers.CharField()
    semester_name = serializers.CharField()
    gpa = serializers.FloatField()
    cgpa = serializers.FloatField()
    registered_hours = serializers.IntegerField()
    earned_hours = serializers.IntegerField()
    enrollments = CourseResultSerializer(many=True)


class CurrentTermSummarySerializer(TermResultSerializer):
    """The current term carries a few extra counts the dashboard shows."""

    academic_year = serializers.CharField(source="year_name")
    total_registered_hours = serializers.IntegerField()
    completed_courses = serializers.IntegerField()
    in_progress_courses = serializers.IntegerField()


class OverallStatsSerializer(CamelCaseSerializer):
    """
    Transcript totals.

    `source="*"` reads them off the Transcript itself, so this is a nested
    shape in the JSON without being a nested object in Python -- and unlike the
    hand-built dict it replaces, the schema generator can describe it.
    """

    total_credit_hours = serializers.IntegerField()
    passed_credit_hours = serializers.IntegerField()
    overall_cgpa = serializers.FloatField()
    total_terms = serializers.IntegerField()


class TranscriptSerializer(CamelCaseSerializer):
    student_id = serializers.CharField()
    student_name = serializers.CharField()
    academic_history = TermResultSerializer(many=True)
    overall_stats = OverallStatsSerializer(source="*")


class CurrentTermReportSerializer(CamelCaseSerializer):
    student_id = serializers.CharField()
    student_name = serializers.CharField()
    current_semester = CurrentTermSummarySerializer(allow_null=True)


# ---------------------------------------------------------------------------
# Availability
# ---------------------------------------------------------------------------


class EducatorRefSerializer(CamelCaseSerializer):
    """Just enough of an educator to label a slot on a timetable."""

    id = serializers.CharField()
    name = serializers.CharField()


class SlotOptionSerializer(CamelCaseSerializer):
    day = serializers.IntegerField()
    day_name = serializers.CharField()
    start_period = serializers.IntegerField()
    end_period = serializers.IntegerField()
    location = serializers.CharField(allow_null=True)
    educator = serializers.SerializerMethodField()

    @extend_schema_field(EducatorRefSerializer(allow_null=True))
    def get_educator(self, obj):
        # Null rather than an object with null fields: TimeSlot.educator is
        # SET_NULL, so a class whose lecturer has left still meets -- it just
        # has no assignee.
        if obj.educator_id is None:
            return None
        return {"id": obj.educator_id, "name": obj.educator_name}


class PatternOptionSerializer(CamelCaseSerializer):
    pattern_id = serializers.IntegerField()
    pattern_name = serializers.CharField()
    pattern_type = serializers.CharField()
    capacity = serializers.IntegerField()
    seats_taken = serializers.IntegerField()
    seats_remaining = serializers.IntegerField()
    is_full = serializers.BooleanField()
    time_slots = SlotOptionSerializer(many=True)


class CourseOptionSerializer(CamelCaseSerializer):
    registration_id = serializers.IntegerField()
    course_code = serializers.CharField()
    course_name = serializers.CharField()
    credits = serializers.IntegerField()
    level = serializers.IntegerField()
    group_number = serializers.IntegerField()
    is_enrolled = serializers.BooleanField()
    seats_remaining = serializers.IntegerField()
    is_full = serializers.BooleanField()
    schedule_patterns = PatternOptionSerializer(many=True)


class AvailabilitySerializer(CamelCaseSerializer):
    student_id = serializers.CharField()
    student_name = serializers.CharField()
    term = serializers.CharField()
    registration_open = serializers.BooleanField()
    registered_hours = serializers.IntegerField()
    credit_limit = serializers.IntegerField()
    accessible_departments = serializers.ListField(child=serializers.CharField())
    registrations_by_level = serializers.SerializerMethodField()
    total_eligible_courses = serializers.IntegerField()

    @extend_schema_field(
        serializers.DictField(
            child=CourseOptionSerializer(many=True),
            help_text="Keyed by course level.",
        )
    )
    def get_registrations_by_level(self, obj):
        # Keys are course levels, i.e. data rather than field names, so they
        # are left exactly as they are.
        return {
            level: CourseOptionSerializer(options, many=True).data
            for level, options in sorted(obj.registrations_by_level.items())
        }


# ---------------------------------------------------------------------------
# Registration request / response
# ---------------------------------------------------------------------------


class PatternChoiceSerializer(CamelCaseSerializer):
    pattern_id = serializers.IntegerField()


class RegistrationSubmissionSerializer(CamelCaseSerializer):
    """
    What the client sends to /student/register/.

    Named for the act, not the noun: `Registration` is already the model for a
    course offering, and two schema components cannot share a name.

    Shape validation lives here so the service can assume well-formed input and
    concern itself only with rules. The old handler interleaved `isinstance`
    checks with business logic in the same loop.
    """

    registration_id = serializers.IntegerField()
    schedule_patterns = PatternChoiceSerializer(many=True, required=False)


class RegistrationOutcomeSerializer(CamelCaseSerializer):
    registration_id = serializers.IntegerField()
    course_code = serializers.CharField()
    action = serializers.CharField()
    enrollment_id = serializers.IntegerField(allow_null=True)


class RegistrationReceiptSerializer(CamelCaseSerializer):
    term = serializers.CharField()
    results = RegistrationOutcomeSerializer(many=True)
    registered_hours = serializers.IntegerField()
    credit_limit = serializers.IntegerField()


# ---------------------------------------------------------------------------
# Timetable
# ---------------------------------------------------------------------------


class TimetableEntrySerializer(CamelCaseSerializer):
    course_code = serializers.CharField()
    course_name = serializers.CharField()
    pattern_name = serializers.CharField()
    pattern_type = serializers.CharField()
    day = serializers.IntegerField()
    day_name = serializers.CharField()
    start = serializers.IntegerField()
    end = serializers.IntegerField()
    location = serializers.CharField(allow_null=True)
    educator = serializers.CharField(allow_null=True)
    group_number = serializers.IntegerField()


class StudentTimetableSerializer(CamelCaseSerializer):
    student_id = serializers.CharField()
    student_name = serializers.CharField()
    academic_year = serializers.CharField()
    semester = serializers.CharField()
    timetable = TimetableEntrySerializer(many=True)

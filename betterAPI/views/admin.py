"""
Administrative CRUD.

Nothing but wiring: a queryset, a serializer, and IsAdmin. Every one of these
was reachable by any authenticated user before -- a student could list every
student in the university, national IDs included.
"""

from drf_spectacular.utils import extend_schema
from rest_framework import generics

from .. import serializers
from ..models import (
    Course,
    Department,
    Educator,
    Enrollment,
    Registration,
    SchedulePattern,
    Student,
    StudentTermRecord,
    Term,
    TimeSlot,
)
from ..permissions import IsAdmin
from .common import THROTTLES, current_term


class AdminEndpoint:
    """
    Shared configuration for the CRUD views below.

    Every queryset here carries an explicit `order_by`. Paginating an unordered
    queryset is undefined: the database may return rows in any order it likes,
    so "page 2" can repeat rows from page 1 or skip them entirely. Django warns
    about it (UnorderedObjectListWarning) and it is a warning worth listening
    to. Where the model has no natural sort, the primary key is the tiebreaker.
    """

    throttle_classes = THROTTLES
    permission_classes = [IsAdmin]


@extend_schema(tags=["admin"])
class StudentListCreateView(AdminEndpoint, generics.ListCreateAPIView):
    queryset = Student.objects.select_related("department").order_by("student_id")
    serializer_class = serializers.StudentSerializer


@extend_schema(tags=["admin"])
class StudentDetailView(AdminEndpoint, generics.RetrieveUpdateDestroyAPIView):
    queryset = Student.objects.select_related("department").order_by("student_id")
    serializer_class = serializers.StudentSerializer


@extend_schema(tags=["admin"])
class CourseListCreateView(AdminEndpoint, generics.ListCreateAPIView):
    queryset = Course.objects.prefetch_related("prerequisites", "departments").order_by("course_code")
    serializer_class = serializers.CourseSerializer


@extend_schema(tags=["admin"])
class CourseDetailView(AdminEndpoint, generics.RetrieveUpdateDestroyAPIView):
    queryset = Course.objects.prefetch_related("prerequisites", "departments").order_by("course_code")
    serializer_class = serializers.CourseSerializer


@extend_schema(tags=["admin"])
class EducatorListCreateView(AdminEndpoint, generics.ListCreateAPIView):
    queryset = Educator.objects.select_related("department").order_by("educator_id")
    serializer_class = serializers.EducatorSerializer


@extend_schema(tags=["admin"])
class EducatorDetailView(AdminEndpoint, generics.RetrieveUpdateDestroyAPIView):
    queryset = Educator.objects.select_related("department").order_by("educator_id")
    serializer_class = serializers.EducatorSerializer


@extend_schema(tags=["admin"])
class DepartmentListCreateView(AdminEndpoint, generics.ListCreateAPIView):
    queryset = Department.objects.order_by("code")
    serializer_class = serializers.DepartmentSerializer


@extend_schema(tags=["admin"])
class DepartmentDetailView(AdminEndpoint, generics.RetrieveUpdateDestroyAPIView):
    queryset = Department.objects.order_by("code")
    serializer_class = serializers.DepartmentSerializer


@extend_schema(tags=["admin"])
class TermListCreateView(AdminEndpoint, generics.ListCreateAPIView):
    queryset = Term.objects.order_by("-year_start", "season")
    serializer_class = serializers.TermSerializer


@extend_schema(tags=["admin"])
class TermDetailView(AdminEndpoint, generics.RetrieveUpdateDestroyAPIView):
    queryset = Term.objects.order_by("-year_start", "season")
    serializer_class = serializers.TermSerializer


@extend_schema(tags=["admin"])
class StudentTermRecordListCreateView(AdminEndpoint, generics.ListCreateAPIView):
    queryset = StudentTermRecord.objects.select_related("student", "term").order_by("pk")
    serializer_class = serializers.StudentTermRecordSerializer


@extend_schema(tags=["admin"])
class StudentTermRecordDetailView(AdminEndpoint, generics.RetrieveUpdateDestroyAPIView):
    queryset = StudentTermRecord.objects.select_related("student", "term").order_by("pk")
    serializer_class = serializers.StudentTermRecordSerializer


@extend_schema(tags=["admin"])
class RegistrationListCreateView(AdminEndpoint, generics.ListCreateAPIView):
    queryset = Registration.objects.select_related("course", "term").prefetch_related(
        "patterns"
    ).order_by("pk")
    serializer_class = serializers.RegistrationSerializer


@extend_schema(tags=["admin"])
class RegistrationDetailView(AdminEndpoint, generics.RetrieveUpdateDestroyAPIView):
    queryset = Registration.objects.select_related("course", "term").prefetch_related(
        "patterns"
    ).order_by("pk")
    serializer_class = serializers.RegistrationSerializer


@extend_schema(tags=["admin"])
class EnrollmentListCreateView(AdminEndpoint, generics.ListCreateAPIView):
    queryset = Enrollment.objects.select_related(
        "student", "registration__course", "registration__term"
    ).prefetch_related("selected_patterns").order_by("pk")
    serializer_class = serializers.EnrollmentSerializer


@extend_schema(tags=["admin"])
class EnrollmentDetailView(AdminEndpoint, generics.RetrieveUpdateDestroyAPIView):
    queryset = Enrollment.objects.select_related(
        "student", "registration__course", "registration__term"
    ).prefetch_related("selected_patterns").order_by("pk")
    serializer_class = serializers.EnrollmentSerializer


@extend_schema(tags=["admin"])
class SchedulePatternListCreateView(AdminEndpoint, generics.ListCreateAPIView):
    queryset = SchedulePattern.objects.select_related(
        "registration__course"
    ).prefetch_related("time_slots").order_by("pk")
    serializer_class = serializers.SchedulePatternSerializer


@extend_schema(tags=["admin"])
class SchedulePatternDetailView(AdminEndpoint, generics.RetrieveUpdateDestroyAPIView):
    queryset = SchedulePattern.objects.select_related(
        "registration__course"
    ).prefetch_related("time_slots").order_by("pk")
    serializer_class = serializers.SchedulePatternSerializer


@extend_schema(tags=["admin"])
class TimeSlotListCreateView(AdminEndpoint, generics.ListCreateAPIView):
    queryset = TimeSlot.objects.select_related(
        "pattern__registration__course", "educator"
    ).order_by("pk")
    serializer_class = serializers.TimeSlotSerializer


@extend_schema(tags=["admin"])
class TimeSlotDetailView(AdminEndpoint, generics.RetrieveUpdateDestroyAPIView):
    queryset = TimeSlot.objects.select_related(
        "pattern__registration__course", "educator"
    ).order_by("pk")
    serializer_class = serializers.TimeSlotSerializer


@extend_schema(tags=["admin"])
class CurrentTermView(AdminEndpoint, generics.RetrieveUpdateAPIView):
    """
    The current term, and whether registration is open.

    Replaces the old GlobalSettings singleton, which stored the current year
    and season as free text that had to be string-matched against per-student
    AcademicYear rows to work out which term a student was in.
    """

    serializer_class = serializers.TermSerializer

    def get_object(self):
        return current_term()


@extend_schema(tags=["admin"])
class CurrentTermPublicView(generics.RetrieveAPIView):
    throttle_classes = THROTTLES
    permission_classes = []
    serializer_class = serializers.TermSerializer

    def get_object(self):
        return current_term()

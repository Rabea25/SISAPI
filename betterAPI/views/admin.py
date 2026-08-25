"""
Administrative CRUD.

Nothing but wiring: a queryset, a serializer, and IsAdmin. Every one of these
was reachable by any authenticated user before -- a student could list every
student in the university, national IDs included.
"""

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
    """Shared configuration for the CRUD views below."""

    throttle_classes = THROTTLES
    permission_classes = [IsAdmin]


class StudentListCreateView(AdminEndpoint, generics.ListCreateAPIView):
    queryset = Student.objects.select_related("department")
    serializer_class = serializers.StudentSerializer


class StudentDetailView(AdminEndpoint, generics.RetrieveUpdateDestroyAPIView):
    queryset = Student.objects.select_related("department")
    serializer_class = serializers.StudentSerializer


class CourseListCreateView(AdminEndpoint, generics.ListCreateAPIView):
    queryset = Course.objects.prefetch_related("prerequisites", "departments")
    serializer_class = serializers.CourseSerializer


class CourseDetailView(AdminEndpoint, generics.RetrieveUpdateDestroyAPIView):
    queryset = Course.objects.prefetch_related("prerequisites", "departments")
    serializer_class = serializers.CourseSerializer


class EducatorListCreateView(AdminEndpoint, generics.ListCreateAPIView):
    queryset = Educator.objects.select_related("department")
    serializer_class = serializers.EducatorSerializer


class EducatorDetailView(AdminEndpoint, generics.RetrieveUpdateDestroyAPIView):
    queryset = Educator.objects.select_related("department")
    serializer_class = serializers.EducatorSerializer


class DepartmentListCreateView(AdminEndpoint, generics.ListCreateAPIView):
    queryset = Department.objects.all()
    serializer_class = serializers.DepartmentSerializer


class DepartmentDetailView(AdminEndpoint, generics.RetrieveUpdateDestroyAPIView):
    queryset = Department.objects.all()
    serializer_class = serializers.DepartmentSerializer


class TermListCreateView(AdminEndpoint, generics.ListCreateAPIView):
    queryset = Term.objects.all()
    serializer_class = serializers.TermSerializer


class TermDetailView(AdminEndpoint, generics.RetrieveUpdateDestroyAPIView):
    queryset = Term.objects.all()
    serializer_class = serializers.TermSerializer


class StudentTermRecordListCreateView(AdminEndpoint, generics.ListCreateAPIView):
    queryset = StudentTermRecord.objects.select_related("student", "term")
    serializer_class = serializers.StudentTermRecordSerializer


class StudentTermRecordDetailView(AdminEndpoint, generics.RetrieveUpdateDestroyAPIView):
    queryset = StudentTermRecord.objects.select_related("student", "term")
    serializer_class = serializers.StudentTermRecordSerializer


class RegistrationListCreateView(AdminEndpoint, generics.ListCreateAPIView):
    queryset = Registration.objects.select_related("course", "term").prefetch_related(
        "patterns"
    )
    serializer_class = serializers.RegistrationSerializer


class RegistrationDetailView(AdminEndpoint, generics.RetrieveUpdateDestroyAPIView):
    queryset = Registration.objects.select_related("course", "term").prefetch_related(
        "patterns"
    )
    serializer_class = serializers.RegistrationSerializer


class EnrollmentListCreateView(AdminEndpoint, generics.ListCreateAPIView):
    queryset = Enrollment.objects.select_related(
        "student", "registration__course", "registration__term"
    ).prefetch_related("selected_patterns")
    serializer_class = serializers.EnrollmentSerializer


class EnrollmentDetailView(AdminEndpoint, generics.RetrieveUpdateDestroyAPIView):
    queryset = Enrollment.objects.select_related(
        "student", "registration__course", "registration__term"
    ).prefetch_related("selected_patterns")
    serializer_class = serializers.EnrollmentSerializer


class SchedulePatternListCreateView(AdminEndpoint, generics.ListCreateAPIView):
    queryset = SchedulePattern.objects.select_related(
        "registration__course"
    ).prefetch_related("time_slots")
    serializer_class = serializers.SchedulePatternSerializer


class SchedulePatternDetailView(AdminEndpoint, generics.RetrieveUpdateDestroyAPIView):
    queryset = SchedulePattern.objects.select_related(
        "registration__course"
    ).prefetch_related("time_slots")
    serializer_class = serializers.SchedulePatternSerializer


class TimeSlotListCreateView(AdminEndpoint, generics.ListCreateAPIView):
    queryset = TimeSlot.objects.select_related(
        "pattern__registration__course", "educator"
    )
    serializer_class = serializers.TimeSlotSerializer


class TimeSlotDetailView(AdminEndpoint, generics.RetrieveUpdateDestroyAPIView):
    queryset = TimeSlot.objects.select_related(
        "pattern__registration__course", "educator"
    )
    serializer_class = serializers.TimeSlotSerializer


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


class CurrentTermPublicView(generics.RetrieveAPIView):
    throttle_classes = THROTTLES
    permission_classes = []
    serializer_class = serializers.TermSerializer

    def get_object(self):
        return current_term()

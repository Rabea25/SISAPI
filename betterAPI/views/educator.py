"""Educator-facing endpoints."""

from rest_framework import generics, status
from rest_framework.response import Response

from .. import serializers
from ..exceptions import ValidationFailed
from ..permissions import CanEnterExamMarks, IsEducator, TeachesRegistration
from ..services import grades as grades_service
from ..services import teaching as teaching_service
from ..services import timetable as timetable_service
from .common import THROTTLES, current_term, educator_of, offering_or_404


class EducatorInfo(generics.RetrieveAPIView):
    throttle_classes = THROTTLES
    permission_classes = [IsEducator]
    serializer_class = serializers.EducatorInfoSerializer

    def get_object(self):
        return educator_of(self.request)


class EducatorCoursesView(generics.RetrieveAPIView):
    throttle_classes = THROTTLES
    permission_classes = [IsEducator]
    serializer_class = serializers.EducatorCoursesSerializer

    def get_object(self):
        educator = educator_of(self.request)
        term = current_term()
        return {
            "educator_id": educator.educator_id,
            "educator_name": educator.name_en,
            "academic_year": term.year_name,
            "semester": term.get_season_display(),
            "courses": teaching_service.educator_courses(educator, term),
        }


class EducatorCourseInfo(generics.RetrieveAPIView):
    throttle_classes = THROTTLES
    # Ownership is one rule with one definition (TeachesRegistration), applied
    # through DRF's object-permission hook, rather than an ad-hoc .exists()
    # re-implemented inside each handler.
    permission_classes = [IsEducator, TeachesRegistration]
    serializer_class = serializers.RosterSerializer

    def get_object(self):
        registration = offering_or_404(self.kwargs["registration_id"])
        self.check_object_permissions(self.request, registration)
        return grades_service.build_roster(registration, self.request.user.educator)


class EducatorUpdateGrades(generics.GenericAPIView):
    """Batch grade entry. All updates land, or none do."""

    throttle_classes = THROTTLES
    permission_classes = [IsEducator, TeachesRegistration, CanEnterExamMarks]
    serializer_class = serializers.GradeUpdateSerializer

    def put(self, request, registration_id, *args, **kwargs):
        registration = offering_or_404(registration_id)
        self.check_object_permissions(request, registration)

        updates = self.get_serializer(data=request.data, many=True)
        updates.is_valid(raise_exception=True)
        if not updates.validated_data:
            raise ValidationFailed("Expected a non-empty list of grade updates.")

        # A rejected entry raises GradeBatchRejected out of the service, which
        # the exception handler renders as a 400 carrying the per-entry
        # failures -- after the whole batch has been rolled back.
        applied = grades_service.apply_grade_updates(
            registration, request.user.educator, updates.validated_data, request.user
        )

        return Response(
            {
                "successful": serializers.GradeChangeSerializer(applied, many=True).data,
                "message": f"Updated {len(applied)} students successfully",
            },
            status=status.HTTP_200_OK,
        )


class EducatorTimetableView(generics.RetrieveAPIView):
    throttle_classes = THROTTLES
    permission_classes = [IsEducator]
    serializer_class = serializers.EducatorTimetableSerializer

    def get_object(self):
        educator = educator_of(self.request)
        term = current_term()
        return {
            "educator_id": educator.educator_id,
            "educator_name": educator.name_en,
            "academic_year": term.year_name,
            "semester": term.get_season_display(),
            "timetable": timetable_service.educator_timetable(educator, term),
        }

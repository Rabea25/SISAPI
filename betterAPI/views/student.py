"""
Student-facing endpoints.

Each one is now three lines of work: fetch the caller, ask a service, hand the
result to a serializer. Everything that used to make these handlers long --
the aggregation, the grade arithmetic, the eligibility rules -- lives in
`services/`, where it can be tested without an HTTP request.
"""

from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework import generics, status
from rest_framework.response import Response

from .. import serializers
from ..exceptions import ValidationFailed
from ..permissions import IsStudent
from ..throttling import RegistrationRateThrottle
from ..services import registration as registration_service
from ..services import timetable as timetable_service
from ..services import transcript as transcript_service
from .common import THROTTLES, current_term, student_of


@extend_schema(tags=["student"], summary="The caller's own profile and standing")
class StudentInfo(generics.RetrieveAPIView):
    throttle_classes = THROTTLES
    permission_classes = [IsStudent]
    serializer_class = serializers.StudentInfoSerializer

    def get_object(self):
        return transcript_service.annotate_profile(student_of(self.request))


@extend_schema(tags=["student"], summary="Full transcript, grouped by term")
class StudentGrades(generics.RetrieveAPIView):
    """Full transcript, grouped by term."""

    throttle_classes = THROTTLES
    permission_classes = [IsStudent]
    serializer_class = serializers.TranscriptSerializer

    def get_object(self):
        return transcript_service.build_transcript(self.request.user.student)


@extend_schema(tags=["student"], summary="The in-progress term")
class StudentCurrentSemester(generics.RetrieveAPIView):
    throttle_classes = THROTTLES
    permission_classes = [IsStudent]
    serializer_class = serializers.CurrentTermReportSerializer

    def get_object(self):
        return transcript_service.build_current_term(
            self.request.user.student, current_term()
        )


@extend_schema(
    tags=["student"],
    summary="What this student may register for right now",
    description=(
        "Applies every rule the write path applies -- the registration window, "
        "level, prerequisites and remaining seats -- so the client cannot be "
        "offered something the submit will reject.\n\n"
        "`seatsRemaining` on a course is the number who could still take it: "
        "a student takes one section of each type, so a course with one full "
        "lab and one empty lab is not full."
    ),
)
class AvailableRegistration(generics.RetrieveAPIView):
    throttle_classes = THROTTLES
    permission_classes = [IsStudent]
    serializer_class = serializers.AvailabilitySerializer

    def get_object(self):
        return registration_service.available_offerings(
            student_of(self.request), current_term()
        )


@extend_schema(
    tags=["student"],
    summary="Register for, change or drop courses",
    description=(
        "One all-or-nothing batch. Either every item applies or the "
        "transaction rolls back and nothing changed, seats included.\n\n"
        "An empty `schedulePatterns` list drops that course. Re-submitting an "
        "unchanged selection is a no-op, so a client retrying after a timeout "
        "cannot take a second seat."
    ),
    request=serializers.RegistrationSubmissionSerializer(many=True),
    responses={
        200: serializers.RegistrationReceiptSerializer,
        400: serializers.ErrorSerializer,
        403: serializers.ErrorSerializer,
        409: serializers.ErrorSerializer,
    },
)
class StudentRegistrationView(generics.GenericAPIView):
    # Its own scope: the most expensive write in the system, and the one under
    # real contention.
    throttle_classes = [RegistrationRateThrottle]
    permission_classes = [IsStudent]
    serializer_class = serializers.RegistrationSubmissionSerializer

    def post(self, request, *args, **kwargs):
        request_serializer = self.get_serializer(data=request.data, many=True)
        request_serializer.is_valid(raise_exception=True)
        if not request_serializer.validated_data:
            raise ValidationFailed("Expected a non-empty list of registrations.")

        # A RegistrationError from here becomes a 400 with its own code via the
        # project exception handler; the transaction has already rolled back
        # every change in the batch, seats included.
        receipt = registration_service.apply_registrations(
            student_of(request), current_term(), request_serializer.validated_data
        )
        return Response(
            serializers.RegistrationReceiptSerializer(receipt).data,
            status=status.HTTP_200_OK,
        )


@extend_schema(tags=["student"], summary="Weekly class schedule")
class StudentTimetableView(generics.RetrieveAPIView):
    throttle_classes = THROTTLES
    permission_classes = [IsStudent]
    serializer_class = serializers.StudentTimetableSerializer

    def get_object(self):
        student = self.request.user.student
        term = current_term()
        return {
            "student_id": student.student_id,
            "student_name": student.name_en,
            "academic_year": term.year_name,
            "semester": term.season,
            "timetable": timetable_service.student_timetable(student, term),
        }

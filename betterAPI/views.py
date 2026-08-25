import secrets

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Q, Sum
from rest_framework import generics, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle, UserRateThrottle

from . import serializers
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
    is_passing,
)
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.tokens import RefreshToken

from .permissions import (
    CanEnterExamMarks,
    IsAdmin,
    IsEducator,
    IsStudent,
    TeachesRegistration,
)
from .services import gpa as gpa_service
from .services.registration import RegistrationError, apply_registrations

User = get_user_model()

THROTTLES = [UserRateThrottle, AnonRateThrottle]


# ===========================================================================
# Admin CRUD
# ===========================================================================

class StudentListCreateView(generics.ListCreateAPIView):
    throttle_classes = THROTTLES
    queryset = Student.objects.all()
    serializer_class = serializers.StudentSerializer
    permission_classes = [IsAdmin]


class StudentDetailView(generics.RetrieveUpdateDestroyAPIView):
    throttle_classes = THROTTLES
    queryset = Student.objects.all()
    serializer_class = serializers.StudentSerializer
    permission_classes = [IsAdmin]


class CourseListCreateView(generics.ListCreateAPIView):
    throttle_classes = THROTTLES
    queryset = Course.objects.all()
    serializer_class = serializers.CourseSerializer
    permission_classes = [IsAdmin]


class CourseDetailView(generics.RetrieveUpdateDestroyAPIView):
    throttle_classes = THROTTLES
    queryset = Course.objects.all()
    serializer_class = serializers.CourseSerializer
    permission_classes = [IsAdmin]


class EducatorListCreateView(generics.ListCreateAPIView):
    throttle_classes = THROTTLES
    queryset = Educator.objects.all()
    serializer_class = serializers.EducatorSerializer
    permission_classes = [IsAdmin]


class EducatorDetailView(generics.RetrieveUpdateDestroyAPIView):
    throttle_classes = THROTTLES
    queryset = Educator.objects.all()
    serializer_class = serializers.EducatorSerializer
    permission_classes = [IsAdmin]


class DepartmentListCreateView(generics.ListCreateAPIView):
    throttle_classes = THROTTLES
    queryset = Department.objects.all()
    serializer_class = serializers.DepartmentSerializer
    permission_classes = [IsAdmin]


class DepartmentDetailView(generics.RetrieveUpdateDestroyAPIView):
    throttle_classes = THROTTLES
    queryset = Department.objects.all()
    serializer_class = serializers.DepartmentSerializer
    permission_classes = [IsAdmin]


class TermListCreateView(generics.ListCreateAPIView):
    throttle_classes = THROTTLES
    queryset = Term.objects.all()
    serializer_class = serializers.TermSerializer
    permission_classes = [IsAdmin]


class TermDetailView(generics.RetrieveUpdateDestroyAPIView):
    throttle_classes = THROTTLES
    queryset = Term.objects.all()
    serializer_class = serializers.TermSerializer
    permission_classes = [IsAdmin]


class StudentTermRecordListCreateView(generics.ListCreateAPIView):
    throttle_classes = THROTTLES
    serializer_class = serializers.StudentTermRecordSerializer
    permission_classes = [IsAdmin]

    def get_queryset(self):
        return StudentTermRecord.objects.select_related("student", "term")


class StudentTermRecordDetailView(generics.RetrieveUpdateDestroyAPIView):
    throttle_classes = THROTTLES
    serializer_class = serializers.StudentTermRecordSerializer
    permission_classes = [IsAdmin]

    def get_queryset(self):
        return StudentTermRecord.objects.select_related("student", "term")


class CurrentTermView(generics.RetrieveUpdateAPIView):
    """
    The current term, and whether registration is open.

    Replaces the old GlobalSettings singleton, which stored the current year
    and season as free text that had to be string-matched against per-student
    AcademicYear rows to work out which term a student was in.
    """
    throttle_classes = THROTTLES
    serializer_class = serializers.TermSerializer
    permission_classes = [IsAdmin]

    def get_object(self):
        return Term.current()


class CurrentTermPublicView(generics.RetrieveAPIView):
    throttle_classes = THROTTLES
    serializer_class = serializers.TermSerializer
    permission_classes = []

    def get_object(self):
        return Term.current()


class RegistrationListCreateView(generics.ListCreateAPIView):
    throttle_classes = THROTTLES
    serializer_class = serializers.RegistrationSerializer
    permission_classes = [IsAdmin]

    def get_queryset(self):
        return Registration.objects.select_related("course", "term").prefetch_related("patterns")


class RegistrationDetailView(generics.RetrieveUpdateDestroyAPIView):
    throttle_classes = THROTTLES
    serializer_class = serializers.RegistrationSerializer
    permission_classes = [IsAdmin]

    def get_queryset(self):
        return Registration.objects.select_related("course", "term").prefetch_related("patterns")


class EnrollmentListCreateView(generics.ListCreateAPIView):
    throttle_classes = THROTTLES
    serializer_class = serializers.EnrollmentSerializer
    permission_classes = [IsAdmin]

    def get_queryset(self):
        return Enrollment.objects.select_related(
            "student", "registration__course", "registration__term"
        ).prefetch_related("selected_patterns")


class EnrollmentDetailView(generics.RetrieveUpdateDestroyAPIView):
    throttle_classes = THROTTLES
    serializer_class = serializers.EnrollmentSerializer
    permission_classes = [IsAdmin]

    def get_queryset(self):
        return Enrollment.objects.select_related(
            "student", "registration__course", "registration__term"
        ).prefetch_related("selected_patterns")


class SchedulePatternListCreateView(generics.ListCreateAPIView):
    throttle_classes = THROTTLES
    serializer_class = serializers.SchedulePatternSerializer
    permission_classes = [IsAdmin]

    def get_queryset(self):
        return SchedulePattern.objects.select_related(
            "registration__course"
        ).prefetch_related("time_slots")


class SchedulePatternDetailView(generics.RetrieveUpdateDestroyAPIView):
    throttle_classes = THROTTLES
    serializer_class = serializers.SchedulePatternSerializer
    permission_classes = [IsAdmin]

    def get_queryset(self):
        return SchedulePattern.objects.select_related(
            "registration__course"
        ).prefetch_related("time_slots")


class TimeSlotListCreateView(generics.ListCreateAPIView):
    throttle_classes = THROTTLES
    serializer_class = serializers.TimeSlotSerializer
    permission_classes = [IsAdmin]

    def get_queryset(self):
        return TimeSlot.objects.select_related("pattern__registration__course", "educator")


class TimeSlotDetailView(generics.RetrieveUpdateDestroyAPIView):
    throttle_classes = THROTTLES
    serializer_class = serializers.TimeSlotSerializer
    permission_classes = [IsAdmin]

    def get_queryset(self):
        return TimeSlot.objects.select_related("pattern__registration__course", "educator")


# ===========================================================================
# Auth
# ===========================================================================

class UserCreateView(generics.CreateAPIView):
    serializer_class = serializers.UserCreationSerializer
    permission_classes = [IsAdmin]

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        user_id = serializer.validated_data["id"]
        user_type = serializer.validated_data["type"]
        profile = serializer.validated_data["source_object"]

        # The initial password is random and single-use, not the national ID.
        # A national ID is a public-ish identifier printed on documents, it is
        # stored in this same database in plain text, and it never changes --
        # every property that disqualifies something from being a credential.
        initial_password = secrets.token_urlsafe(12)

        user = User(username=user_id, must_change_password=True)
        if user_type == "student":
            user.role = User.Role.STUDENT
            user.student = profile
        else:
            user.role = User.Role.EDUCATOR
            user.educator = profile
        user.set_password(initial_password)
        user.save()

        return Response(
            {
                "message": f"Created account for {user_type} '{user_id}'.",
                # Shown once, to the administrator, for out-of-band delivery.
                # It is never stored in readable form and cannot be retrieved
                # again; the holder must replace it before using the API.
                "initialPassword": initial_password,
                "mustChangePassword": True,
            },
            status=status.HTTP_201_CREATED,
        )


class ChangePasswordView(generics.GenericAPIView):
    serializer_class = serializers.ChangePasswordSerializer
    # Opts out of PasswordChangeNotPending: this is the one endpoint an account
    # with a pending change must still be able to reach.
    permission_classes = [IsAuthenticated]

    def post(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response({"message": "Password updated."}, status=status.HTTP_200_OK)


class LogoutView(generics.GenericAPIView):
    serializer_class = serializers.LogoutSerializer
    permission_classes = [IsAuthenticated]

    def post(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            RefreshToken(serializer.validated_data["refresh"]).blacklist()
        except TokenError:
            return Response({"error": "Invalid or already-revoked token."},
                            status=status.HTTP_400_BAD_REQUEST)
        # Only the refresh token is revocable. The access token stays valid
        # until it expires -- 15 minutes -- which is precisely why that
        # lifetime is short.
        return Response({"message": "Refresh token revoked."}, status=status.HTTP_200_OK)


class GetCurrentUser(generics.RetrieveAPIView):
    """
    Who am I.

    Two group lookups and two string-keyed queries became four attribute reads,
    because the account now points at its profile. /auth/login/ returns the same
    fields, so a client does not normally need this call at all.
    """
    throttle_classes = THROTTLES
    permission_classes = [IsAuthenticated]

    def get(self, request, *args, **kwargs):
        user = request.user
        return Response({
            "id": user.profile_id,
            "username": user.get_username(),
            "name": user.display_name,
            "role": user.role,
            "isStaff": user.is_staff,
            "mustChangePassword": user.must_change_password,
        }, status=status.HTTP_200_OK)


# ===========================================================================
# Student
# ===========================================================================

def _get_student(request):
    """
    The Student attached to the authenticated account.

    Was `Student.objects.get(studentId=request.user.username)`: a string lookup
    the database never enforced. Because studentId and educatorId are separate
    five-character key spaces, an educator whose id happened to match a
    student's resolved here successfully. It is now a foreign key, and IsStudent
    has already guaranteed it is set.
    """
    return Student.objects.select_related("department").get(pk=request.user.student_id)


def _get_educator(request):
    """The Educator attached to the authenticated account. See _get_student."""
    return Educator.objects.select_related("department").get(pk=request.user.educator_id)


class StudentInfo(generics.GenericAPIView):
    throttle_classes = THROTTLES
    permission_classes = [IsStudent]

    def get(self, request, *args, **kwargs):
        student = _get_student(request)

        passed = student.enrollments.filter(
            letterGrade__isnull=False
        ).select_related("registration__course")
        total_credits = sum(
            e.registration.course.credits for e in passed if is_passing(e.letterGrade)
        )

        term = Term.current()
        record = (
            StudentTermRecord.objects.filter(student=student, term=term).first()
            if term
            else None
        )

        data = {
            "studentId": student.studentId,
            "nameAr": student.nameAr,
            "nameEn": student.nameEn,
            "email": student.email,
            "phone": student.phone,
            "dateOfBirth": student.dateOfBirth,
            "address": student.address,
            "gender": student.Gender,
            "nationality": student.nationality,
            "religion": student.religion,
            "homePhone": student.homePhone,
            "zipcode": student.zipcode,
            # nationalId deliberately omitted. It is government identity data
            # that no screen in this API needs, and it was being handed to the
            # client on every profile load.
            "status": student.get_status_display(),
            "level": student.level,
            "earnedHours": student.earnedHours,
            "passedCreditHours": total_credits,
            "cgpa": float(record.cgpa) if record and record.cgpa else 0.0,
            "department": {
                "code": student.department.code,
                "name": student.department.name,
                "description": student.department.desc,
            },
            "currentTerm": str(term) if term else None,
            "currentSemester": term.get_season_display() if term else None,
            "currentAcademicYear": term.year_name if term else None,
        }
        return Response(data, status=status.HTTP_200_OK)


class StudentGrades(generics.GenericAPIView):
    """Full transcript, grouped by term."""
    throttle_classes = THROTTLES
    permission_classes = [IsStudent]

    def get(self, request, *args, **kwargs):
        student = request.user.student

        enrollments = Enrollment.objects.filter(student=student).select_related(
            "registration__course", "registration__term"
        )
        records = {
            r.term_id: r
            for r in StudentTermRecord.objects.filter(student=student).select_related("term")
        }

        by_term = {}
        overall = {
            "totalCreditHours": 0,
            "passedCreditHours": 0,
            "overallCGPA": 0.0,
            "totalTerms": 0,
        }

        for enrollment in enrollments:
            term = enrollment.registration.term
            course = enrollment.registration.course
            bucket = by_term.setdefault(term.id, {"term": term, "enrollments": []})
            passed = is_passing(enrollment.letterGrade)
            bucket["enrollments"].append({
                "courseCode": course.courseCode,
                "courseName": course.courseName,
                "credits": course.credits,
                "letterGrade": enrollment.letterGrade,
                "numericGrade": float(enrollment.numericGrade) if enrollment.numericGrade else 0.0,
                "coursework": enrollment.coursework or 0,
                "courseworkMax": enrollment.courseworkMax or 50,
                "exam": enrollment.exam or 0,
                "examMax": enrollment.examMax or 50,
                "total": enrollment.total or 0,
                "attemptNumber": enrollment.attempt_number,
                "countsTowardGpa": enrollment.counts_toward_gpa,
                "isPassed": passed,
            })
            overall["totalCreditHours"] += course.credits
            if passed:
                overall["passedCreditHours"] += course.credits

        history = []
        for bucket in sorted(
            by_term.values(), key=lambda b: b["term"].sort_key, reverse=True
        ):
            term = bucket["term"]
            record = records.get(term.id)
            history.append({
                "termId": term.id,
                "yearName": term.year_name,
                "semesterName": term.get_season_display(),
                "gpa": float(record.gpa) if record and record.gpa else 0.0,
                "cgpa": float(record.cgpa) if record and record.cgpa else 0.0,
                "registeredHours": record.registered_hours if record else 0,
                "earnedHours": record.earned_hours if record else 0,
                "enrollments": bucket["enrollments"],
            })

        overall["totalTerms"] = len(history)
        if history:
            overall["overallCGPA"] = history[0]["cgpa"]

        return Response({
            "studentId": student.studentId,
            "studentName": student.nameEn,
            "academicHistory": history,
            "overallStats": overall,
        }, status=status.HTTP_200_OK)


class StudentCurrentSemester(generics.GenericAPIView):
    throttle_classes = THROTTLES
    permission_classes = [IsStudent]

    def get(self, request, *args, **kwargs):
        student = request.user.student

        term = Term.current()
        if term is None:
            return Response(
                {"message": "No current term is configured", "currentSemester": None},
                status=status.HTTP_200_OK,
            )

        enrollments = Enrollment.objects.filter(
            student=student, registration__term=term
        ).select_related("registration__course")
        record = StudentTermRecord.objects.filter(student=student, term=term).first()

        rows = []
        total_registered_hours = 0
        completed = 0
        for enrollment in enrollments:
            course = enrollment.registration.course
            has_grade = bool(enrollment.letterGrade)
            rows.append({
                "courseCode": course.courseCode,
                "courseName": course.courseName,
                "credits": course.credits,
                "letterGrade": enrollment.letterGrade,
                "numericGrade": float(enrollment.numericGrade) if enrollment.numericGrade else 0.0,
                "coursework": enrollment.coursework or 0,
                "courseworkMax": enrollment.courseworkMax or 50,
                "exam": enrollment.exam or 0,
                "examMax": enrollment.examMax or 50,
                "total": enrollment.total or 0,
                "hasGrade": has_grade,
                "isPassed": is_passing(enrollment.letterGrade) if has_grade else None,
                "isInProgress": not has_grade,
            })
            total_registered_hours += course.credits
            if has_grade:
                completed += 1

        return Response({
            "studentId": student.studentId,
            "studentName": student.nameEn,
            "currentSemester": {
                "termId": term.id,
                "semesterName": term.get_season_display(),
                "academicYear": term.year_name,
                "gpa": float(record.gpa) if record and record.gpa else 0.0,
                "cgpa": float(record.cgpa) if record and record.cgpa else 0.0,
                "registeredHours": record.registered_hours if record else 0,
                "earnedHours": record.earned_hours if record else 0,
                "enrollments": rows,
                "totalRegisteredHours": total_registered_hours,
                "completedCourses": completed,
                "inProgressCourses": len(rows) - completed,
            },
        }, status=status.HTTP_200_OK)


class AvailableRegistration(generics.GenericAPIView):
    throttle_classes = THROTTLES
    permission_classes = [IsStudent]

    def get(self, request, *args, **kwargs):
        student = _get_student(request)

        term = Term.current()
        if term is None:
            return Response(
                {"error": "No current term is configured."},
                status=status.HTTP_409_CONFLICT,
            )

        completed = set(
            e.registration.course_id
            for e in student.enrollments.filter(letterGrade__isnull=False)
            .select_related("registration")
            if is_passing(e.letterGrade)
        )
        enrolled_now = set(
            Enrollment.objects.filter(
                student=student, registration__term=term
            ).values_list("registration__course_id", flat=True)
        )

        departments = [student.department.code]
        if student.level > 0:
            departments.append("GP")

        offerings = (
            Registration.objects.filter(
                is_active=True,
                term=term,
                course__departments__code__in=departments,
            )
            .exclude(course__courseCode__in=completed)
            # A course reachable through two of the student's departments used
            # to come back twice, because filtering across a many-to-many joins
            # one row per match.
            .distinct()
            .select_related("course")
            .prefetch_related(
                "course__prerequisites",
                "patterns__time_slots__educator",
            )
        )

        registered_hours = (
            Enrollment.objects.filter(
                student=student, registration__term=term
            ).aggregate(total=Sum("registration__course__credits"))["total"]
            or 0
        )

        by_level = {}
        eligible_count = 0
        for offering in offerings:
            course = offering.course

            if course.level and course.level > student.level:
                continue
            prerequisites = set(course.prerequisites.values_list("courseCode", flat=True))
            if prerequisites - completed:
                continue

            eligible_count += 1
            patterns_data = []
            for pattern in offering.patterns.all():
                patterns_data.append({
                    "patternId": pattern.id,
                    "patternName": pattern.pattern_name,
                    "patternType": pattern.pattern_type,
                    "capacity": pattern.capacity,
                    "seatsTaken": pattern.seats_taken,
                    # The old response advertised total capacity and never
                    # mentioned how much of it was gone, so the client had no
                    # way to show a section as full.
                    "seatsRemaining": pattern.seats_remaining,
                    "isFull": pattern.is_full,
                    "timeSlots": [{
                        "day": slot.day,
                        "dayName": slot.get_day_display(),
                        "startPeriod": slot.start_period,
                        "endPeriod": slot.end_period,
                        "location": slot.location,
                        "educator": {
                            "id": slot.educator.educatorId,
                            "name": slot.educator.nameEn,
                        } if slot.educator else None,
                    } for slot in pattern.time_slots.all()],
                })

            # A student takes ONE section of each type, so the course is
            # bookable while every type still has at least one open section.
            # Taking the minimum across all patterns instead reported a course
            # as full whenever any single lab filled up, even with a sibling
            # lab sitting empty.
            best_per_type = {}
            for pattern in patterns_data:
                kind = pattern["patternType"]
                best_per_type[kind] = max(
                    best_per_type.get(kind, 0), pattern["seatsRemaining"]
                )
            course_seats = min(best_per_type.values()) if best_per_type else 0

            by_level.setdefault(course.level, []).append({
                "registrationId": offering.id,
                "courseCode": course.courseCode,
                "courseName": course.courseName,
                "credits": course.credits,
                "level": course.level,
                "groupNumber": offering.group_number,
                "isEnrolled": course.courseCode in enrolled_now,
                "seatsRemaining": course_seats,
                "isFull": course_seats == 0,
                "schedulePatterns": patterns_data,
            })

        return Response({
            "studentId": student.studentId,
            "studentName": student.nameEn,
            "term": str(term),
            # Availability is gated on the same flag the write path checks, so
            # the UI cannot invite a student to register while it is closed.
            "registrationOpen": term.registration_open,
            "registeredHours": registered_hours,
            "creditLimit": term.max_credit_hours,
            "accessibleDepartments": departments,
            "registrationsByLevel": by_level,
            "totalEligibleCourses": eligible_count,
        }, status=status.HTTP_200_OK)


class StudentRegistrationView(generics.CreateAPIView):
    permission_classes = [IsStudent]

    def post(self, request):
        student = _get_student(request)

        try:
            payload = apply_registrations(student, request.data)
        except RegistrationError as exc:
            # One rejection fails the whole batch, and the transaction has
            # already rolled back every change including any seats claimed
            # earlier in it. The old handler collected per-item errors, let the
            # transaction roll back, and still returned 200 with a "successful"
            # list describing writes that no longer existed.
            return Response(exc.as_dict(), status=status.HTTP_400_BAD_REQUEST)

        return Response(payload, status=status.HTTP_200_OK)


class StudentTimetableView(generics.RetrieveAPIView):
    permission_classes = [IsStudent]

    def get(self, request, *args, **kwargs):
        student = request.user.student

        term = Term.current()
        if term is None:
            return Response({"detail": "No current term is configured."},
                            status=status.HTTP_409_CONFLICT)

        # A foreign key comparison, where this used to match two free-text
        # strings against per-student AcademicYear/Semester rows.
        enrollments = Enrollment.objects.filter(
            student=student, registration__term=term
        ).select_related("registration__course").prefetch_related(
            "selected_patterns__time_slots__educator"
        )

        timetable = []
        for enrollment in enrollments:
            for pattern in enrollment.selected_patterns.all():
                for slot in pattern.time_slots.all():
                    timetable.append({
                        "courseCode": enrollment.registration.course.courseCode,
                        "patternName": pattern.pattern_name,
                        "day": slot.day,
                        "dayName": slot.get_day_display(),
                        "start": slot.start_period,
                        "end": slot.end_period,
                        "educator": slot.educator.nameEn if slot.educator else None,
                        "location": slot.location,
                    })

        return Response({
            "studentId": student.studentId,
            "studentName": student.nameEn,
            "academicYear": term.year_name,
            "semester": term.season,
            "timetable": timetable,
        }, status=status.HTTP_200_OK)


# ===========================================================================
# Educator
# ===========================================================================

class EducatorInfo(generics.GenericAPIView):
    throttle_classes = THROTTLES
    permission_classes = [IsEducator]

    def get(self, request, *args, **kwargs):
        educator = _get_educator(request)

        return Response({
            "educatorId": educator.educatorId,
            "nameAr": educator.nameAr,
            "nameEn": educator.nameEn,
            "email": educator.email,
            "phone": educator.phone,
            "dateOfBirth": educator.dateOfBirth,
            "address": educator.address,
            "degrees": educator.degrees,
            "type": educator.type,
            # Department has `name`, not `nameEn`. This attribute error made
            # /educator/info/ return 500 for every educator in the system.
            "department": educator.department.name if educator.department else "",
        }, status=status.HTTP_200_OK)


class EducatorCoursesView(generics.GenericAPIView):
    throttle_classes = THROTTLES
    permission_classes = [IsEducator]

    def get(self, request, *args, **kwargs):
        educator = _get_educator(request)

        term = Term.current()
        if term is None:
            return Response({"error": "No current term is configured."},
                            status=status.HTTP_409_CONFLICT)

        registrations = Registration.objects.filter(
            term=term, patterns__time_slots__educator=educator
        ).select_related("course").distinct()

        courses_data = []
        for registration in registrations:
            # Still one COUNT per offering (defect #17). Left in place on
            # purpose so the performance pass has a measurable starting point.
            student_count = Enrollment.objects.filter(
                registration=registration,
                selected_patterns__time_slots__educator=educator,
            ).distinct().count()

            capacity = sum(p.capacity for p in registration.patterns.all())
            courses_data.append({
                "registrationId": registration.id,
                "courseCode": registration.course.courseCode,
                "courseName": registration.course.courseName,
                "credits": registration.course.credits,
                "groupNumber": registration.group_number,
                "enrolledStudents": student_count,
                "capacity": capacity,
            })

        return Response({
            "educatorId": educator.educatorId,
            "educatorName": educator.nameEn,
            "academicYear": term.year_name,
            "semester": term.get_season_display(),
            "courses": courses_data,
        }, status=status.HTTP_200_OK)


class EducatorCourseInfo(generics.GenericAPIView):
    throttle_classes = THROTTLES
    permission_classes = [IsEducator, TeachesRegistration]

    def get(self, request, registration_id, *args, **kwargs):
        educator = request.user.educator

        try:
            registration = Registration.objects.select_related("course", "term").get(
                id=registration_id
            )
        except Registration.DoesNotExist:
            return Response({"error": "Registration not found"}, status=status.HTTP_404_NOT_FOUND)

        # Ownership is one rule with one definition (TeachesRegistration),
        # applied through DRF's object-permission hook, rather than an ad-hoc
        # .exists() re-implemented in each handler.
        self.check_object_permissions(request, registration)

        enrollments = Enrollment.objects.filter(
            registration=registration
        ).select_related("student", "student__department").prefetch_related(
            "selected_patterns__time_slots"
        )

        students_data = []
        for enrollment in enrollments:
            # Two queries per enrolled student (defect #16). Deliberately
            # unchanged here; the performance pass rewrites it as one
            # annotated query and measures the difference.
            if not enrollment.selected_patterns.filter(time_slots__educator=educator).exists():
                continue
            educator_patterns = enrollment.selected_patterns.filter(
                time_slots__educator=educator
            ).distinct()

            students_data.append({
                "enrollmentId": enrollment.id,
                "studentId": enrollment.student.studentId,
                "studentName": enrollment.student.nameEn,
                "studentNameAr": enrollment.student.nameAr,
                "level": enrollment.student.level,
                "department": enrollment.student.department_id,
                "patterns": [{
                    "patternName": p.pattern_name,
                    "patternType": p.pattern_type,
                } for p in educator_patterns],
                "attemptNumber": enrollment.attempt_number,
                "letterGrade": enrollment.letterGrade,
                "numericGrade": float(enrollment.numericGrade) if enrollment.numericGrade else None,
                "coursework": enrollment.coursework,
                "courseworkMax": enrollment.courseworkMax,
                "exam": enrollment.exam,
                "examMax": enrollment.examMax,
                "total": enrollment.total,
                "hasGrade": bool(enrollment.letterGrade),
            })

        students_data.sort(key=lambda row: row["studentName"])

        return Response({
            "educatorId": educator.educatorId,
            "educatorName": educator.nameEn,
            "academicYear": registration.term.year_name,
            "semester": registration.term.get_season_display(),
            "courseInfo": {
                "registrationId": registration.id,
                "courseCode": registration.course.courseCode,
                "courseName": registration.course.courseName,
                "credits": registration.course.credits,
                "groupNumber": registration.group_number,
                "level": registration.course.level,
                "totalEnrolled": len(students_data),
                "studentsWithGrades": sum(1 for s in students_data if s["hasGrade"]),
                "studentsWithoutGrades": sum(1 for s in students_data if not s["hasGrade"]),
            },
            "students": students_data,
        }, status=status.HTTP_200_OK)


class EducatorUpdateGrades(generics.GenericAPIView):
    """Batch grade entry. All updates land, or none do."""
    throttle_classes = THROTTLES
    permission_classes = [IsEducator, TeachesRegistration, CanEnterExamMarks]

    def put(self, request, registration_id, *args, **kwargs):
        educator = request.user.educator

        try:
            registration = Registration.objects.select_related("term").get(id=registration_id)
        except Registration.DoesNotExist:
            return Response({"error": "Registration not found"}, status=status.HTTP_404_NOT_FOUND)

        self.check_object_permissions(request, registration)

        updates = request.data
        if not isinstance(updates, list) or not updates:
            return Response({"error": "Expected a non-empty list of grade updates."},
                            status=status.HTTP_400_BAD_REQUEST)

        failures = []
        applied = []
        try:
            with transaction.atomic():
                for update in updates:
                    try:
                        applied.append(
                            self.process_grade_update(request.user, educator, registration, update)
                        )
                    except ValueError as exc:
                        failures.append({
                            "enrollmentId": update.get("enrollmentId") if isinstance(update, dict) else None,
                            "error": str(exc),
                        })
                if failures:
                    # Roll the batch back, then report it as a failure. The old
                    # code raised here too, but swallowed the exception with a
                    # bare `pass` and returned 200 listing the updates it had
                    # just discarded.
                    raise _BatchFailed()
        except _BatchFailed:
            return Response(
                {"error": "No grades were saved; the batch was rejected.",
                 "failed": failures},
                status=status.HTTP_400_BAD_REQUEST,
            )

        for student in {row["_student"] for row in applied}:
            gpa_service.recalculate_term_record(student, registration.term)

        for row in applied:
            row.pop("_student")

        return Response({
            "successful": applied,
            "failed": [],
            "message": f"Updated {len(applied)} students successfully",
        }, status=status.HTTP_200_OK)

    def process_grade_update(self, user, educator, registration, update_data):
        if not isinstance(update_data, dict):
            raise ValueError("Each entry must be an object.")

        enrollment_id = update_data.get("enrollmentId")
        try:
            enrollment = Enrollment.objects.select_related(
                "student", "registration__term"
            ).get(id=enrollment_id, registration=registration)
        except Enrollment.DoesNotExist:
            raise ValueError("Enrollment not found")

        if not enrollment.selected_patterns.filter(time_slots__educator=educator).exists():
            raise ValueError("You don't teach this student")

        before = {
            "coursework": enrollment.coursework,
            "exam": enrollment.exam,
            "letter": enrollment.letterGrade,
        }

        if "coursework" in update_data:
            coursework = update_data["coursework"]
            if coursework is not None and not (0 <= coursework <= (enrollment.courseworkMax or 50)):
                raise ValueError(f"Coursework must be between 0 and {enrollment.courseworkMax}")
            enrollment.coursework = coursework

        if "exam" in update_data:
            exam = update_data["exam"]
            if exam is not None and not (0 <= exam <= (enrollment.examMax or 50)):
                raise ValueError(f"Exam must be between 0 and {enrollment.examMax}")
            enrollment.exam = exam

        enrollment.calculate_total_and_grade()
        enrollment.save()

        GradeAuditLog.objects.create(
            enrollment=enrollment,
            changed_by=user if user and user.is_authenticated else None,
            old_coursework=before["coursework"], new_coursework=enrollment.coursework,
            old_exam=before["exam"], new_exam=enrollment.exam,
            old_letter=before["letter"], new_letter=enrollment.letterGrade,
        )

        return {
            "_student": enrollment.student,
            "enrollmentId": enrollment.id,
            "studentId": enrollment.student.studentId,
            "studentName": enrollment.student.nameEn,
            "coursework": enrollment.coursework,
            "exam": enrollment.exam,
            "total": enrollment.total,
            "letterGrade": enrollment.letterGrade,
            "numericGrade": float(enrollment.numericGrade) if enrollment.numericGrade else 0.0,
        }


class _BatchFailed(Exception):
    """Internal signal used to roll back a partially-failed grade batch."""


class EducatorTimetableView(generics.GenericAPIView):
    throttle_classes = THROTTLES
    permission_classes = [IsEducator]

    def get(self, request, *args, **kwargs):
        educator = request.user.educator

        term = Term.current()
        if term is None:
            return Response({"error": "No current term is configured."},
                            status=status.HTTP_409_CONFLICT)

        time_slots = TimeSlot.objects.filter(
            educator=educator, pattern__registration__term=term
        ).select_related("pattern__registration__course").distinct()

        return Response({
            "educatorId": educator.educatorId,
            "educatorName": educator.nameEn,
            "academicYear": term.year_name,
            "semester": term.get_season_display(),
            "timetable": [{
                "courseCode": slot.pattern.registration.course.courseCode,
                "courseName": slot.pattern.registration.course.courseName,
                "patternName": slot.pattern.pattern_name,
                "patternType": slot.pattern.pattern_type,
                "day": slot.day,
                "dayName": slot.get_day_display(),
                "start": slot.start_period,
                "end": slot.end_period,
                "location": slot.location,
                "groupNumber": slot.pattern.registration.group_number,
            } for slot in time_slots],
        }, status=status.HTTP_200_OK)

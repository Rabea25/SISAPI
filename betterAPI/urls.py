from django.urls import path
from rest_framework_simplejwt.views import TokenRefreshView

from .views import admin as admin_views
from .views import auth as auth_views
from .views import educator as educator_views
from .views import ops as ops_views
from .views import student as student_views

urlpatterns = [
    # Liveness and readiness are separate questions -- see views/ops.py.
    path('health/', ops_views.HealthView.as_view(), name='health'),
    path('health/ready/', ops_views.ReadinessView.as_view(), name='readiness'),

    # Current term (replaces the old GlobalSettings singleton)
    path('settings/', admin_views.CurrentTermView.as_view(), name='current-term'),
    path('current-semester/', admin_views.CurrentTermPublicView.as_view(), name='current-term-public'),

    path('courses/', admin_views.CourseListCreateView.as_view(), name='course-list-create'),
    path('course/<str:pk>/', admin_views.CourseDetailView.as_view(), name='course-detail'),

    path('departments/', admin_views.DepartmentListCreateView.as_view(), name='department-list-create'),
    path('department/<str:pk>/', admin_views.DepartmentDetailView.as_view(), name='department-detail'),

    # Terms replace the per-student academic-years / semesters endpoints
    path('terms/', admin_views.TermListCreateView.as_view(), name='term-list-create'),
    path('term/<int:pk>/', admin_views.TermDetailView.as_view(), name='term-detail'),

    path('term-records/', admin_views.StudentTermRecordListCreateView.as_view(), name='term-record-list-create'),
    path('term-record/<int:pk>/', admin_views.StudentTermRecordDetailView.as_view(), name='term-record-detail'),

    path('registrations/', admin_views.RegistrationListCreateView.as_view(), name='registration-list-create'),
    path('registration/<int:pk>/', admin_views.RegistrationDetailView.as_view(), name='registration-detail'),

    path('enrollments/', admin_views.EnrollmentListCreateView.as_view(), name='enrollment-list-create'),
    path('enrollment/<int:pk>/', admin_views.EnrollmentDetailView.as_view(), name='enrollment-detail'),

    path('schedule-patterns/', admin_views.SchedulePatternListCreateView.as_view(), name='schedule-pattern-list-create'),
    path('schedule-pattern/<int:pk>/', admin_views.SchedulePatternDetailView.as_view(), name='schedule-pattern-detail'),

    path('time-slots/', admin_views.TimeSlotListCreateView.as_view(), name='timeslot-list-create'),
    path('time-slot/<int:pk>/', admin_views.TimeSlotDetailView.as_view(), name='timeslot-detail'),

    path('user/create/', auth_views.UserCreateView.as_view(), name='user-create'),
    path('auth/me/', auth_views.GetCurrentUser.as_view(), name='current-user'),
    path('auth/login/', auth_views.LoginView.as_view(), name='token_obtain_pair'),
    path('auth/refresh/', TokenRefreshView.as_view(), name='token_refresh'),
    path('auth/change-password/', auth_views.ChangePasswordView.as_view(), name='change-password'),
    path('auth/logout/', auth_views.LogoutView.as_view(), name='logout'),

    path('students/', admin_views.StudentListCreateView.as_view(), name='student-list-create'),
    path('student/info/', student_views.StudentInfo.as_view(), name='student-info'),
    path('student/grades/', student_views.StudentGrades.as_view(), name='student-grades'),
    path('student/current-semester/', student_views.StudentCurrentSemester.as_view(), name='student-current-semester'),
    path('student/available-registrations/', student_views.AvailableRegistration.as_view(), name='available-registrations'),
    path('student/register/', student_views.StudentRegistrationView.as_view(), name='student-registration'),
    path('student/timetable/', student_views.StudentTimetableView.as_view(), name='student-timetable'),
    path('student/<str:pk>/', admin_views.StudentDetailView.as_view(), name='student-detail'),

    path('educators/', admin_views.EducatorListCreateView.as_view(), name='educator-list-create'),
    path('educator/info/', educator_views.EducatorInfo.as_view(), name='educator-info'),
    path('educator/current-courses/', educator_views.EducatorCoursesView.as_view(), name='educator-current-courses'),
    path('educator/course/<int:registration_id>/', educator_views.EducatorCourseInfo.as_view(), name='educator-course-info'),
    path('educator/course/<int:registration_id>/grades/', educator_views.EducatorUpdateGrades.as_view(), name='educator-update-grades'),
    path('educator/timetable/', educator_views.EducatorTimetableView.as_view(), name='educator-timetable'),
    path('educator/<str:pk>/', admin_views.EducatorDetailView.as_view(), name='educator-detail'),
]

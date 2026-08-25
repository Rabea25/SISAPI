"""
Serializers own the JSON contract.

Split by audience: `crud` for the administrative model endpoints, `auth` for
accounts and tokens, and `student` / `educator` for the shapes their services
produce. Every one of them publishes camelCase keys over snake_case Python --
see `base.py`.
"""

from .auth import (  # noqa: F401
    ChangePasswordSerializer,
    ErrorSerializer,
    LivenessSerializer,
    CurrentUserSerializer,
    LoginSerializer,
    LogoutSerializer,
    MessageSerializer,
    ReadinessSerializer,
    UserCreatedSerializer,
    UserCreationSerializer,
)
from .base import CamelCaseModelSerializer, CamelCaseSerializer  # noqa: F401
from .crud import (  # noqa: F401
    CourseSerializer,
    DepartmentBriefSerializer,
    DepartmentSerializer,
    EducatorSerializer,
    EnrollmentSerializer,
    GradeAuditLogSerializer,
    RegistrationSerializer,
    SchedulePatternSerializer,
    StudentSerializer,
    StudentTermRecordSerializer,
    TermSerializer,
    TimeSlotSerializer,
)
from .educator import (  # noqa: F401
    EducatorCoursesSerializer,
    GradeBatchResultSerializer,
    EducatorInfoSerializer,
    EducatorTimetableSerializer,
    GradeChangeSerializer,
    GradeUpdateSerializer,
    RosterSerializer,
)
from .student import (  # noqa: F401
    AvailabilitySerializer,
    CurrentTermReportSerializer,
    RegistrationReceiptSerializer,
    RegistrationSubmissionSerializer,
    StudentInfoSerializer,
    StudentTimetableSerializer,
    TranscriptSerializer,
)

"""Small pieces every view module needs."""

from rest_framework.throttling import AnonRateThrottle, UserRateThrottle

from ..exceptions import NoCurrentTerm, NotFound
from ..models import Educator, Registration, Student, Term

THROTTLES = [UserRateThrottle, AnonRateThrottle]


def current_term():
    """
    The term everything academic is relative to.

    Raising rather than returning None means one answer to "there is no
    current term" across the whole API instead of the four different ones the
    old handlers gave -- including a 500 from reading an attribute off None.
    """
    term = Term.current()
    if term is None:
        raise NoCurrentTerm()
    return term


def student_of(request):
    """
    The Student attached to the authenticated account.

    Was `Student.objects.get(studentId=request.user.username)`: a string lookup
    the database never enforced. Because studentId and educatorId were separate
    five-character key spaces, an educator whose id happened to match a
    student's resolved here successfully. It is a foreign key now, and
    IsStudent has already guaranteed it is set.
    """
    return Student.objects.select_related("department").get(pk=request.user.student_id)


def educator_of(request):
    """The Educator attached to the authenticated account. See student_of."""
    return Educator.objects.select_related("department").get(
        pk=request.user.educator_id
    )


def offering_or_404(registration_id):
    registration = (
        Registration.objects.select_related("course", "term")
        .filter(id=registration_id)
        .first()
    )
    if registration is None:
        raise NotFound("Offering not found.", code="offering_not_found")
    return registration

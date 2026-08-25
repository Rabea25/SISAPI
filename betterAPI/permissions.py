"""
Authorization.

The previous versions of `IsStudent` / `IsEducator` tested
`request.user.role` against Django's stock User, which has no `role`
attribute -- so they raised on every call and were never applied to a view
anyway. Every student and educator endpoint was guarded by `IsAuthenticated`
alone, which answers "are you logged in", never "are you allowed".
"""

from rest_framework.permissions import SAFE_METHODS, BasePermission


PASSWORD_CHANGE_REQUIRED = (
    "You must change your initial password before using the API."
)


class ActiveAccount(BasePermission):
    """
    Authenticated, and not parked behind a pending first-password change.

    Every role permission below inherits this. That is deliberate and it is the
    only way it actually holds: DRF's `permission_classes` on a view REPLACES
    DEFAULT_PERMISSION_CLASSES rather than adding to it, so listing the gate in
    settings only protects views that declare no permissions of their own --
    which is none of the interesting ones. Putting the check in the base class
    means a view cannot opt out of it by accident, only by naming a permission
    that does not inherit from here.
    """

    def has_permission(self, request, view):
        user = request.user
        if not (user and user.is_authenticated):
            return False
        if user.must_change_password:
            self.message = PASSWORD_CHANGE_REQUIRED
            return False
        return True


# Kept for DEFAULT_PERMISSION_CLASSES, which covers any view that does not
# declare its own permissions.
class PasswordChangeNotPending(ActiveAccount):
    pass


class IsStudent(ActiveAccount):
    def has_permission(self, request, view):
        if not super().has_permission(request, view):
            return False
        if not request.user.is_student:
            self.message = "This endpoint is for students."
            return False
        return True


class IsEducator(ActiveAccount):
    def has_permission(self, request, view):
        if not super().has_permission(request, view):
            return False
        if not request.user.is_educator:
            self.message = "This endpoint is for educators."
            return False
        return True


class IsAdmin(ActiveAccount):
    def has_permission(self, request, view):
        if not super().has_permission(request, view):
            return False
        if not request.user.is_staff:
            self.message = "Administrators only."
            return False
        return True


class TeachesRegistration(BasePermission):
    """
    Object-level: does this educator actually teach this offering?

    Checked with `view.check_object_permissions(request, registration)` rather
    than an ad-hoc `.exists()` inside each handler, so the rule has one
    definition and cannot be forgotten in a new view.
    """

    message = "You do not teach this course."

    def has_object_permission(self, request, view, obj):
        user = request.user
        if not (user and user.is_authenticated):
            return False
        if user.is_staff:
            return True
        if not user.is_educator:
            return False
        return obj.patterns.filter(time_slots__educator_id=user.educator_id).exists()


class CanEnterExamMarks(BasePermission):
    """
    Teaching Assistants may record coursework but not final exam marks.

    This lived inline in the grading view. It is a rule about who a user is,
    which makes it a permission, not a branch in a request handler.
    """

    message = "Teaching Assistants cannot enter final exam marks."

    def has_permission(self, request, view):
        user = request.user
        if request.method in SAFE_METHODS:
            return True
        if not (user and user.is_authenticated and user.is_educator):
            return True  # a different permission will reject this
        if user.educator.type != "Teaching Assistant":
            return True
        payload = request.data if isinstance(request.data, list) else []
        return not any(
            isinstance(row, dict) and row.get("exam") is not None for row in payload
        )

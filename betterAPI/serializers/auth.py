"""Account creation, login, password change, logout."""

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from rest_framework import serializers
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer

from ..models import Educator, Student
from .base import CamelCaseSerializer

User = get_user_model()


class UserCreationSerializer(CamelCaseSerializer):
    """Create a User account for an existing Student or Educator record."""

    id = serializers.CharField(max_length=10)
    type = serializers.ChoiceField(choices=["student", "educator"])

    def validate(self, data):
        user_id = data["id"]
        user_type = data["type"]
        source_model = Student if user_type == "student" else Educator

        try:
            data["source_object"] = source_model.objects.get(pk=user_id)
        except source_model.DoesNotExist:
            raise serializers.ValidationError(
                {"id": f"No {user_type} found with the ID '{user_id}'."}
            )

        if User.objects.filter(username=user_id).exists():
            raise serializers.ValidationError(
                {"id": f"A user with the username '{user_id}' already exists."}
            )

        # The one-to-one is the real guard: a profile can hold exactly one
        # account, enforced by the database rather than by this check.
        if hasattr(data["source_object"], "user"):
            raise serializers.ValidationError(
                {"id": f"That {user_type} already has an account."}
            )

        return data


class UserCreatedSerializer(CamelCaseSerializer):
    message = serializers.CharField()
    # Shown once, to the administrator, for out-of-band delivery. It is never
    # stored in readable form and cannot be retrieved again; the holder must
    # replace it before using the API.
    initial_password = serializers.CharField()
    must_change_password = serializers.BooleanField()


class CurrentUserSerializer(CamelCaseSerializer):
    """
    Who am I.

    Two group lookups and two string-keyed queries became four attribute
    reads, because the account now points at its profile. /auth/login/ returns
    the same fields, so a client does not normally need this call at all.
    """

    id = serializers.CharField(source="profile_id", allow_null=True)
    username = serializers.CharField(source="get_username")
    name = serializers.CharField(source="display_name")
    role = serializers.CharField()
    is_staff = serializers.BooleanField()
    must_change_password = serializers.BooleanField()


class LoginSerializer(TokenObtainPairSerializer):
    """
    Adds identity to the token response.

    The client previously had to call /auth/me/ immediately after logging in
    just to discover who it was talking to and what it was allowed to render.
    The role is also embedded in the token itself, so the API can read it
    without a database round trip on every request.
    """

    @classmethod
    def get_token(cls, user):
        token = super().get_token(user)
        token["role"] = user.role
        token["pid"] = user.profile_id
        return token

    def validate(self, attrs):
        data = super().validate(attrs)
        user = self.user
        data["role"] = user.role
        data["id"] = user.profile_id
        data["name"] = user.display_name
        # The client needs to know to route straight to a change-password
        # screen; every other endpoint will refuse it until that happens.
        data["mustChangePassword"] = user.must_change_password
        return data


class ChangePasswordSerializer(CamelCaseSerializer):
    current_password = serializers.CharField(write_only=True)
    new_password = serializers.CharField(write_only=True)

    def validate(self, data):
        # One validate() rather than per-field hooks: DRF resolves those by the
        # *published* field name, which is camelCase here.
        user = self.context["request"].user
        errors = {}

        if not user.check_password(data["current_password"]):
            errors["currentPassword"] = "Current password is incorrect."

        if user.check_password(data["new_password"]):
            errors["newPassword"] = "New password must be different from the current one."
        else:
            try:
                # Runs AUTH_PASSWORD_VALIDATORS: length, common passwords,
                # all-numeric, similarity to the username.
                validate_password(data["new_password"], user)
            except serializers.DjangoValidationError as exc:
                errors["newPassword"] = list(exc.messages)

        if errors:
            raise serializers.ValidationError(errors)
        return data

    def save(self, **kwargs):
        user = self.context["request"].user
        user.set_password(self.validated_data["new_password"])
        user.must_change_password = False
        user.save(update_fields=["password", "must_change_password"])
        return user


class LogoutSerializer(CamelCaseSerializer):
    refresh = serializers.CharField()


class MessageSerializer(CamelCaseSerializer):
    """A bare acknowledgement, so even trivial responses go through a schema."""

    message = serializers.CharField()


class ErrorDetailSerializer(CamelCaseSerializer):
    code = serializers.CharField(
        help_text="Stable, machine-readable. Branch on this, not on the message."
    )
    message = serializers.CharField(help_text="Human-readable. May change.")
    details = serializers.DictField(
        required=False,
        help_text="Present only when there is more to say -- per-field "
                  "validation errors, or the rejected items in a batch.",
    )


class ErrorSerializer(CamelCaseSerializer):
    """
    The one error shape, returned by every endpoint.

    Before this, a failure could be `{"error": "..."}`, `{"detail": "..."}`,
    `{"failed": [...]}`, or a 200 describing writes that had been rolled back.
    """

    error = ErrorDetailSerializer()


class LivenessSerializer(CamelCaseSerializer):
    status = serializers.CharField()


class DependencyCheckSerializer(CamelCaseSerializer):
    ok = serializers.BooleanField()
    latency_ms = serializers.FloatField()
    error = serializers.CharField(
        required=False,
        help_text="Exception class name only -- never the message, which can "
                  "quote SQL and connection strings.",
    )


class ReadinessSerializer(CamelCaseSerializer):
    status = serializers.ChoiceField(choices=["ok", "degraded"])
    checks = serializers.DictField(child=DependencyCheckSerializer())

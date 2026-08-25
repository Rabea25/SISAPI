"""Accounts and tokens."""

import secrets

from django.contrib.auth import get_user_model
from drf_spectacular.utils import extend_schema
from rest_framework import generics, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.views import TokenObtainPairView

from .. import serializers
from ..exceptions import ValidationFailed
from ..permissions import IsAdmin
from ..throttling import LoginRateThrottle
from .common import THROTTLES

User = get_user_model()


@extend_schema(
    tags=["auth"],
    summary="Exchange credentials for tokens",
    description=(
        "Returns identity alongside the tokens -- role, profile id, display "
        "name -- so a client does not have to call /auth/me/ immediately "
        "afterwards just to find out who it is talking to.\n\n"
        "`mustChangePassword` means every other endpoint will refuse this "
        "account until /auth/change-password/ succeeds.\n\n"
        "Rate limited per account, not per address."
    ),
)
class LoginView(TokenObtainPairView):
    """
    Token issue, rate limited per account.

    urls.py pointed straight at DRF-simplejwt's view, which has no throttling
    at all -- so the one endpoint in the API that accepts a password was the
    one endpoint you could call as fast as you liked.
    """

    throttle_classes = [LoginRateThrottle]


@extend_schema(
    tags=["auth"],
    summary="Create an account for an existing student or educator",
    description=(
        "The generated password is returned **once** and never stored in "
        "readable form. Deliver it out of band; the holder must replace it "
        "before the API will answer anything else."
    ),
    responses={
        201: serializers.UserCreatedSerializer,
        400: serializers.ErrorSerializer,
        403: serializers.ErrorSerializer,
    },
)
class UserCreateView(generics.CreateAPIView):
    serializer_class = serializers.UserCreationSerializer
    permission_classes = [IsAdmin]
    throttle_classes = THROTTLES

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

        payload = serializers.UserCreatedSerializer({
            "message": f"Created account for {user_type} '{user_id}'.",
            "initial_password": initial_password,
            "must_change_password": True,
        }).data
        return Response(payload, status=status.HTTP_201_CREATED)


@extend_schema(
    tags=["auth"],
    summary="Replace the caller's password",
    description=(
        "The only endpoint an account with a pending first-password change "
        "can reach."
    ),
    responses={200: serializers.MessageSerializer, 400: serializers.ErrorSerializer},
)
class ChangePasswordView(generics.GenericAPIView):
    serializer_class = serializers.ChangePasswordSerializer
    # Opts out of PasswordChangeNotPending: this is the one endpoint an account
    # with a pending change must still be able to reach.
    permission_classes = [IsAuthenticated]
    throttle_classes = THROTTLES

    def post(self, request, *args, **kwargs):
        serializer = self.get_serializer(
            data=request.data, context={"request": request}
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(
            serializers.MessageSerializer({"message": "Password updated."}).data,
            status=status.HTTP_200_OK,
        )


@extend_schema(
    tags=["auth"],
    summary="Revoke a refresh token",
    description=(
        "Blacklists the refresh token. The access token stays valid until it "
        "expires -- fifteen minutes -- because an access token cannot be "
        "revoked, which is exactly why that lifetime is short."
    ),
    responses={200: serializers.MessageSerializer, 400: serializers.ErrorSerializer},
)
class LogoutView(generics.GenericAPIView):
    serializer_class = serializers.LogoutSerializer
    permission_classes = [IsAuthenticated]
    throttle_classes = THROTTLES

    def post(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            RefreshToken(serializer.validated_data["refresh"]).blacklist()
        except TokenError:
            raise ValidationFailed(
                "Invalid or already-revoked token.", code="invalid_token"
            )
        # Only the refresh token is revocable. The access token stays valid
        # until it expires -- 15 minutes -- which is precisely why that
        # lifetime is short.
        return Response(
            serializers.MessageSerializer({"message": "Refresh token revoked."}).data,
            status=status.HTTP_200_OK,
        )


@extend_schema(tags=["auth"], summary="Who am I")
class GetCurrentUser(generics.RetrieveAPIView):
    throttle_classes = THROTTLES
    permission_classes = [IsAuthenticated]
    serializer_class = serializers.CurrentUserSerializer

    def get_object(self):
        return self.request.user

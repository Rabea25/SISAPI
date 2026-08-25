"""Accounts and tokens."""

import secrets

from django.contrib.auth import get_user_model
from rest_framework import generics, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.tokens import RefreshToken

from .. import serializers
from ..exceptions import ValidationFailed
from ..permissions import IsAdmin
from .common import THROTTLES

User = get_user_model()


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

        payload = serializers.UserCreatedSerializer({
            "message": f"Created account for {user_type} '{user_id}'.",
            "initial_password": initial_password,
            "must_change_password": True,
        }).data
        return Response(payload, status=status.HTTP_201_CREATED)


class ChangePasswordView(generics.GenericAPIView):
    serializer_class = serializers.ChangePasswordSerializer
    # Opts out of PasswordChangeNotPending: this is the one endpoint an account
    # with a pending change must still be able to reach.
    permission_classes = [IsAuthenticated]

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


class LogoutView(generics.GenericAPIView):
    serializer_class = serializers.LogoutSerializer
    permission_classes = [IsAuthenticated]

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


class GetCurrentUser(generics.RetrieveAPIView):
    throttle_classes = THROTTLES
    permission_classes = [IsAuthenticated]
    serializer_class = serializers.CurrentUserSerializer

    def get_object(self):
        return self.request.user

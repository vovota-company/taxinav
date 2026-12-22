from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.http import Http404
from drf_spectacular.utils import OpenApiExample, extend_schema
from rest_framework import generics
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.serializers import TokenRefreshSerializer
from rest_framework_simplejwt.tokens import RefreshToken

from apps.common.exceptions import DomainError
from apps.common.permissions import IsClient

from .models import Role, User
from .serializers import (
    ClientProfileSerializer,
    DevLoginSerializer,
    GoogleLoginSerializer,
    PasswordLoginSerializer,
    RefreshSerializer,
    SessionSerializer,
    TokenPairSerializer,
    UserSerializer,
)
from .services import ensure_profile, issue_tokens, sign_in_with_google

DUMMY_HASH = make_password("not-a-real-password")


def session_response(user, created=False):
    return Response(SessionSerializer({**issue_tokens(user), "created": created, "user": user}).data)


class PublicAuthView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_scope = "auth"


@extend_schema(tags=["Authentication"])
class GoogleLoginView(PublicAuthView):
    @extend_schema(
        summary="Sign in or register with Google",
        description="Checks the ID token's signature, audience and expiry. A new account needs `role`; without it the "
        "answer is 422 `ROLE_REQUIRED`, so the app can ask and call again.",
        request=GoogleLoginSerializer,
        responses=SessionSerializer,
        examples=[
            OpenApiExample("New driver", value={"idToken": "eyJhbGciOi...", "role": "DRIVER"}, request_only=True)
        ],
    )
    def post(self, request, version):
        s = GoogleLoginSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        user, created = sign_in_with_google(s.validated_data["id_token"], s.validated_data.get("role"))
        return session_response(user, created)


@extend_schema(tags=["Authentication"])
class OwnerLoginView(PublicAuthView):
    throttle_scope = "owner_login"

    @extend_schema(
        summary="Owner sign-in with a password",
        description="Off unless the server sets `OWNER_PASSWORD_LOGIN`. For the dashboard until Google is set up.",
        request=PasswordLoginSerializer,
        responses=SessionSerializer,
    )
    def post(self, request, version):
        if not settings.OWNER_PASSWORD_LOGIN:
            raise Http404
        s = PasswordLoginSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        user = User.objects.filter(email=s.validated_data["email"].lower(), role=Role.OWNER, is_active=True).first()
        # Always hash, so the response time does not tell which addresses exist.
        valid = check_password(s.validated_data["password"], user.password if user else DUMMY_HASH)
        if not (user and valid):
            raise DomainError("INVALID_CREDENTIALS", "The email or password is wrong.", 401)
        return session_response(user)


@extend_schema(exclude=True)
class DevLoginView(PublicAuthView):
    """Sign in as a seeded user. Needs DEBUG and DEV_LOGIN, so it cannot run in production."""

    def post(self, request, version):
        if not settings.DEV_LOGIN:
            raise Http404
        s = DevLoginSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        user = generics.get_object_or_404(User, email=s.validated_data["email"].lower(), is_active=True)
        ensure_profile(user)
        return session_response(user)


@extend_schema(tags=["Authentication"])
class RefreshView(PublicAuthView):
    @extend_schema(
        summary="Get new tokens",
        description="The refresh token you send stops working.",
        request=RefreshSerializer,
        responses=TokenPairSerializer,
    )
    def post(self, request, version):
        s = TokenRefreshSerializer(data=request.data)
        try:
            s.is_valid(raise_exception=True)
        except (TokenError, User.DoesNotExist) as exc:
            raise DomainError("INVALID_REFRESH_TOKEN", "Please sign in again.", 401) from exc
        return Response(s.validated_data)


@extend_schema(tags=["Authentication"])
class LogoutView(PublicAuthView):
    @extend_schema(summary="Sign out", request=RefreshSerializer, responses={204: None})
    def post(self, request, version):
        try:
            RefreshToken(request.data.get("refresh", "")).blacklist()
        except TokenError:
            pass
        return Response(status=204)


@extend_schema(tags=["Users"], summary="My account")
class MeView(generics.RetrieveUpdateAPIView):
    serializer_class = UserSerializer
    http_method_names = ["get", "patch"]

    def get_object(self):
        return self.request.user


@extend_schema(tags=["Clients"], summary="My client profile")
class ClientMeView(generics.RetrieveAPIView):
    serializer_class = ClientProfileSerializer
    permission_classes = [IsClient]

    def get_object(self):
        ensure_profile(self.request.user)
        return self.request.user

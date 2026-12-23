from django.conf import settings
from django.core.cache import cache
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import status
from rest_framework.exceptions import AuthenticationFailed, NotFound, Throttled
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from tenancy.permissions import IsTenantMember
from tenancy.serializers import MembershipTenantSerializer

from . import emails
from .serializers import (
    LoginResponseSerializer,
    LoginSerializer,
    LogoutSerializer,
    MeResponseSerializer,
    MeSerializer,
    PasswordResetConfirmSerializer,
    PasswordResetRequestSerializer,
    SessionResponseSerializer,
    SignupSerializer,
    TenantRefreshSerializer,
    VerifyEmailSerializer,
)
from .throttles import AuthIPThrottle, AuthRefreshThrottle, FailedLoginLimit
from .tokens import active_memberships

RESEND_INTERVAL = 60  # seconds between verification mails


class PublicAuthView(APIView):
    """Token endpoints: no authentication, but failed credentials still answer 401."""

    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [AuthRefreshThrottle]

    def get_authenticate_header(self, request):
        return 'Bearer realm="api"'


class LoginView(PublicAuthView):
    """Username/password -> SSO refresh token + access token for one tenant."""

    throttle_classes = [AuthIPThrottle]

    @extend_schema(
        tags=["auth"],
        request=LoginSerializer,
        responses={
            200: LoginResponseSerializer,
            401: OpenApiResponse(description="Wrong username or password."),
            403: OpenApiResponse(description="Not a member of the requested tenant."),
            429: OpenApiResponse(description="Too many attempts; see Retry-After."),
        },
    )
    def post(self, request):
        username = request.data.get("username") if hasattr(request.data, "get") else None
        limit = FailedLoginLimit(username)
        if not limit.reserve():
            raise Throttled(wait=limit.wait())
        serializer = LoginSerializer(data=request.data, context={"request": request})
        try:
            serializer.is_valid(raise_exception=True)
        except AuthenticationFailed:
            raise  # Wrong credentials: the reserved attempt stays counted.
        except BaseException:
            limit.release()  # Anything else (403, 400, a crash) isn't a password guess.
            raise
        limit.release()
        return Response(serializer.validated_data)


class SignupView(PublicAuthView):
    """Self-service sign-up: a new user plus their first tenant, already signed in."""

    throttle_classes = [AuthIPThrottle]

    @extend_schema(
        tags=["auth"],
        request=SignupSerializer,
        responses={
            201: LoginResponseSerializer,
            400: OpenApiResponse(description="Validation errors, by field."),
            404: OpenApiResponse(description="Sign-up is disabled (SIGNUP_ENABLED=0)."),
        },
    )
    def post(self, request):
        if not settings.SIGNUP_ENABLED:
            raise NotFound("Sign-up is disabled.")
        serializer = SignupSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return Response(serializer.save(), status=status.HTTP_201_CREATED)


class RefreshView(PublicAuthView):
    """Refresh token (+ optional tenant) -> access token. Also how the SPA switches tenant."""

    @extend_schema(
        tags=["auth"],
        request=TenantRefreshSerializer,
        responses={
            200: SessionResponseSerializer,
            401: OpenApiResponse(description="Refresh token invalid, expired or revoked."),
            403: OpenApiResponse(description="Not a member of the requested tenant."),
        },
    )
    def post(self, request):
        serializer = TenantRefreshSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        return Response(serializer.validated_data)


class LogoutView(PublicAuthView):
    """Revoke the refresh token; ``everywhere: true`` signs out every session of the user."""

    @extend_schema(tags=["auth"], request=LogoutSerializer, responses={204: None})
    def post(self, request):
        serializer = LogoutSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(status=status.HTTP_204_NO_CONTENT)


class PasswordResetRequestView(PublicAuthView):
    """Email a password-reset link. The answer is the same whether or not an account matches."""

    throttle_classes = [AuthIPThrottle]

    @extend_schema(tags=["auth"], request=PasswordResetRequestSerializer, responses={202: None})
    def post(self, request):
        serializer = PasswordResetRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        emails.request_password_reset(serializer.validated_data["user"])
        return Response(status=status.HTTP_202_ACCEPTED)


class PasswordResetConfirmView(PublicAuthView):
    """Set a new password from a reset link. Signs the user out on every device."""

    throttle_classes = [AuthIPThrottle]

    @extend_schema(
        tags=["auth"],
        request=PasswordResetConfirmSerializer,
        responses={
            204: None,
            400: OpenApiResponse(description="Bad or expired link, or a weak password."),
        },
    )
    def post(self, request):
        serializer = PasswordResetConfirmSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        emails.reset_password(**serializer.validated_data)
        return Response(status=status.HTTP_204_NO_CONTENT)


class VerifyEmailView(PublicAuthView):
    """Confirm an email address from the link in the verification mail."""

    throttle_classes = [AuthIPThrottle]

    @extend_schema(
        tags=["auth"],
        request=VerifyEmailSerializer,
        responses={
            204: None,
            400: OpenApiResponse(description="Bad or expired link."),
        },
    )
    def post(self, request):
        serializer = VerifyEmailSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        emails.verify(serializer.validated_data["token"])
        return Response(status=status.HTTP_204_NO_CONTENT)


class ResendVerificationView(APIView):
    """Send the verification mail again (at most once a minute)."""

    permission_classes = [IsAuthenticated]
    allow_without_tenant = True

    @extend_schema(
        tags=["auth"],
        request=None,
        responses={
            202: None,
            204: OpenApiResponse(description="Already verified, or no address on file."),
            429: OpenApiResponse(description="Sent less than a minute ago."),
        },
    )
    def post(self, request):
        if not request.user.email or emails.is_verified(request.user):
            return Response(status=status.HTTP_204_NO_CONTENT)
        if not cache.add(f"verify_resend_{request.user.pk}", 1, RESEND_INTERVAL):
            raise Throttled(wait=RESEND_INTERVAL)
        emails.send_verification(request.user)
        return Response(status=status.HTTP_202_ACCEPTED)


class MeView(APIView):
    permission_classes = [IsTenantMember]

    @extend_schema(tags=["auth"], responses=MeResponseSerializer)
    def get(self, request):
        return Response(
            {
                "user": MeSerializer(request.user).data,
                "tenant": MembershipTenantSerializer(request.membership).data,
                "tenants": MembershipTenantSerializer(
                    active_memberships(request.user), many=True
                ).data,
            }
        )

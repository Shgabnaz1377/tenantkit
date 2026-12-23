from django.conf import settings
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import status
from rest_framework.exceptions import AuthenticationFailed, NotFound
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from tenancy.permissions import IsTenantMember
from tenancy.serializers import MembershipTenantSerializer

from .serializers import (
    LoginResponseSerializer,
    LoginSerializer,
    LogoutSerializer,
    MeResponseSerializer,
    MeSerializer,
    SessionResponseSerializer,
    SignupSerializer,
    TenantRefreshSerializer,
)
from .throttles import AuthIPThrottle, AuthRefreshThrottle, LoginFailureThrottle
from .tokens import active_memberships


class PublicAuthView(APIView):
    """Token endpoints: no authentication, but failed credentials still answer 401."""

    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [AuthRefreshThrottle]

    def get_authenticate_header(self, request):
        return 'Bearer realm="api"'


class LoginView(PublicAuthView):
    """Username/password -> SSO refresh token + access token for one tenant."""

    throttle_classes = [AuthIPThrottle, LoginFailureThrottle]

    def get_throttles(self):
        # DRF builds new instances on every call; keep the ones that checked this
        # request, so the failure is recorded on the same key.
        if not hasattr(self, "_throttles"):
            self._throttles = super().get_throttles()
        return self._throttles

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
        serializer = LoginSerializer(data=request.data, context={"request": request})
        try:
            serializer.is_valid(raise_exception=True)
        except AuthenticationFailed:
            raise  # Wrong credentials: the attempt reserved by the throttle stays counted.
        except Exception:
            self._release_attempt()  # Anything else (403, 400) isn't a password guess.
            raise
        self._release_attempt()
        return Response(serializer.validated_data)

    def _release_attempt(self) -> None:
        for throttle in self.get_throttles():
            if isinstance(throttle, LoginFailureThrottle):
                throttle.release()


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

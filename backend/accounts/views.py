from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import status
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
    TenantRefreshSerializer,
)
from .throttles import AuthIPThrottle, AuthUsernameThrottle
from .tokens import active_memberships


class PublicAuthView(APIView):
    """Token endpoints: no authentication, but failed credentials still answer 401."""

    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [AuthIPThrottle]

    def get_authenticate_header(self, request):
        return 'Bearer realm="api"'


class LoginView(PublicAuthView):
    """Username/password -> SSO refresh token + access token for one tenant."""

    throttle_classes = [AuthIPThrottle, AuthUsernameThrottle]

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
        serializer.is_valid(raise_exception=True)
        return Response(serializer.validated_data)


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

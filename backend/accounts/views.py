from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from tenancy.permissions import IsTenantMember
from tenancy.serializers import MembershipTenantSerializer

from .serializers import LoginSerializer, MeSerializer, TenantRefreshSerializer
from .tokens import active_memberships


class PublicAuthView(APIView):
    """Token endpoints: no authentication, but failed credentials still answer 401."""

    authentication_classes = []
    permission_classes = [AllowAny]

    def get_authenticate_header(self, request):
        return 'Bearer realm="api"'


class LoginView(PublicAuthView):
    """Username/password -> SSO refresh token + access token for one tenant."""

    def post(self, request):
        serializer = LoginSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        return Response(serializer.validated_data)


class RefreshView(PublicAuthView):
    """Refresh token (+ optional tenant) -> access token. Also how the SPA switches tenant."""

    def post(self, request):
        serializer = TenantRefreshSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        return Response(serializer.validated_data)


class MeView(APIView):
    permission_classes = [IsTenantMember]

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

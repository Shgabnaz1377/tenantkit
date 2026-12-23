from django.db import transaction
from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework import generics, mixins, status, viewsets
from rest_framework.exceptions import NotFound
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from . import members
from .mixins import TenantScopedViewMixin
from .models import Membership, TenantTheme
from .permissions import ReadOnlyOrTenantAdmin
from .serializers import (
    MemberAddSerializer,
    MemberRoleSerializer,
    MemberSerializer,
    MembershipTenantSerializer,
    TenantCreateSerializer,
    TenantThemeSerializer,
)
from .tasks import onboard_tenant


class TenantListCreateView(generics.ListCreateAPIView):
    """GET: tenants the user belongs to. POST: create a tenant and become its owner."""

    permission_classes = [IsAuthenticated]
    pagination_class = None

    def get_serializer_class(self):
        if self.request.method == "POST":
            return TenantCreateSerializer
        return MembershipTenantSerializer

    def get_queryset(self):
        return (
            Membership.objects.filter(user=self.request.user, tenant__is_active=True)
            .select_related("tenant")
            .order_by("tenant__name")
        )

    @extend_schema(request=TenantCreateSerializer, responses={201: MembershipTenantSerializer})
    def create(self, request, *args, **kwargs):
        serializer = TenantCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        with transaction.atomic():
            tenant = serializer.save()
            membership = Membership.objects.create(
                user=request.user, tenant=tenant, role=Membership.Role.OWNER
            )
            # Only enqueue once the rows are committed, or the worker may not see them.
            transaction.on_commit(lambda: onboard_tenant.delay(tenant.pk))
        data = MembershipTenantSerializer(membership).data
        return Response(data, status=status.HTTP_201_CREATED)


class TenantThemeView(generics.RetrieveUpdateAPIView):
    """Theme of the tenant this request resolves to.

    Reading is public (the login page is branded before sign-in); writing needs
    an owner/admin membership in that tenant.
    """

    serializer_class = TenantThemeSerializer
    permission_classes = [ReadOnlyOrTenantAdmin]

    def get_object(self):
        tenant = getattr(self.request, "tenant", None)
        if tenant is None:
            raise NotFound("No tenant in this request. Use a tenant subdomain or X-Tenant.")
        theme, _ = TenantTheme.objects.select_related("tenant").get_or_create(tenant=tenant)
        return theme


@extend_schema_view(
    create=extend_schema(request=MemberAddSerializer, responses={201: MemberSerializer}),
    partial_update=extend_schema(request=MemberRoleSerializer, responses=MemberSerializer),
)
class MemberViewSet(
    TenantScopedViewMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    viewsets.GenericViewSet,
):
    """Members of the current tenant.

    Every member can list them. Owners and admins add, re-role and remove
    members; anyone can remove themselves (leave). The rules are in
    ``tenancy.members``.
    """

    serializer_class = MemberSerializer
    pagination_class = None
    lookup_value_converter = "int"

    def get_queryset(self):
        # Membership is not a TenantScopedModel (it *defines* tenancy), so the
        # tenant filter is explicit here.
        return (
            Membership.objects.filter(tenant=self.request.tenant)
            .select_related("user", "tenant")
            .order_by("created_at", "id")
        )

    def create(self, request, *args, **kwargs):
        payload = MemberAddSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        membership = members.add_member(
            request.membership, payload.validated_data["user"], payload.validated_data["role"]
        )
        return Response(MemberSerializer(membership).data, status=status.HTTP_201_CREATED)

    def partial_update(self, request, *args, **kwargs):
        payload = MemberRoleSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        membership = members.change_role(
            request.membership, self.get_object(), payload.validated_data["role"]
        )
        return Response(MemberSerializer(membership).data)

    def destroy(self, request, *args, **kwargs):
        members.remove_member(request.membership, self.get_object())
        return Response(status=status.HTTP_204_NO_CONTENT)

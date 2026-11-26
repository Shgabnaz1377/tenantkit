from django.db import transaction
from rest_framework import generics, status
from rest_framework.exceptions import NotFound
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from .models import Membership, TenantTheme
from .permissions import ReadOnlyOrTenantAdmin
from .serializers import MembershipTenantSerializer, TenantCreateSerializer, TenantThemeSerializer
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

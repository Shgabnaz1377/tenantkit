from drf_spectacular.utils import OpenApiParameter, extend_schema, extend_schema_view
from rest_framework import mixins, viewsets

from tenancy.mixins import TenantScopedViewMixin
from tenancy.permissions import IsTenantAdmin

from .models import AuditEvent
from .serializers import AuditEventSerializer


@extend_schema_view(
    list=extend_schema(
        parameters=[
            OpenApiParameter(
                "action", enum=AuditEvent.Action.values, description="Only this action."
            )
        ]
    )
)
class AuditEventViewSet(TenantScopedViewMixin, mixins.ListModelMixin, viewsets.GenericViewSet):
    """The current tenant's audit log, newest first. Owners and admins only."""

    serializer_class = AuditEventSerializer
    permission_classes = [*TenantScopedViewMixin.permission_classes, IsTenantAdmin]
    allow_api_keys = True  # For shipping the log to a SIEM; still owners and admins only.

    def get_queryset(self):
        queryset = AuditEvent.objects.all()
        action = self.request.query_params.get("action")
        if action in AuditEvent.Action.values:
            queryset = queryset.filter(action=action)
        return queryset

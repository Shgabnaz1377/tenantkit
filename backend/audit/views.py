from django.conf import settings
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiResponse, extend_schema, extend_schema_view
from rest_framework import mixins, serializers, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle

from apikeys.throttles import API_KEY_THROTTLES
from config.pagination import NewestFirstCursorPagination
from tenancy.mixins import TenantScopedViewMixin
from tenancy.permissions import IsTenantAdmin

from . import csv_export
from .filters import AuditFilterSerializer, filter_events
from .log import Action, record
from .models import AuditEvent
from .serializers import AuditEventSerializer


class ActionSerializer(serializers.Serializer):
    value = serializers.CharField()
    label = serializers.CharField()


class _ExportThrottle(ScopedRateThrottle):
    def allow_request(self, request, view):
        if view.action != "export":
            return True
        return super().allow_request(request, view)


@extend_schema_view(list=extend_schema(parameters=[AuditFilterSerializer]))
class AuditEventViewSet(TenantScopedViewMixin, mixins.ListModelMixin, viewsets.GenericViewSet):
    """The current tenant's audit log, newest first. Owners and admins only.

    Pages follow a cursor: read ``next`` until it is null. (No ``count``.)"""

    serializer_class = AuditEventSerializer
    pagination_class = NewestFirstCursorPagination
    permission_classes = [*TenantScopedViewMixin.permission_classes, IsTenantAdmin]
    allow_api_keys = True  # For shipping the log to a SIEM; still owners and admins only.
    throttle_classes = [*API_KEY_THROTTLES, _ExportThrottle]
    throttle_scope = "export"

    def get_queryset(self):
        return filter_events(AuditEvent.objects.all(), self.request.query_params)

    @extend_schema(responses={200: ActionSerializer(many=True)})
    @action(detail=False, methods=["get"], pagination_class=None)
    def actions(self, request):
        """Every action the log records, for filter menus."""
        return Response([{"value": v, "label": label} for v, label in AuditEvent.Action.choices])

    @extend_schema(
        parameters=[AuditFilterSerializer],
        responses={
            (200, "text/csv"): OpenApiResponse(
                OpenApiTypes.STR,
                description=f"Matching events, newest first, at most "
                f"{settings.AUDIT_EXPORT_MAX_ROWS} rows.",
            )
        },
    )
    @action(detail=False, methods=["get"])
    def export(self, request):
        """Download the matching events as CSV (UTF-8 with a byte-order mark)."""
        queryset = self.get_queryset()  # Validates the filters before anything is logged.
        logged = record(
            request.tenant, Action.AUDIT_EXPORTED, actor=request.user, data=_filters(request)
        )
        # Rows are read while streaming, after the event above exists: leave it out.
        events = queryset.exclude(pk=logged.pk)[: settings.AUDIT_EXPORT_MAX_ROWS]
        stamp = timezone.now().strftime("%Y-%m-%d")
        name = f"{request.tenant.slug}-activity-{stamp}.csv"
        return csv_export.response(events, request.tenant, name)


def _filters(request) -> dict:
    return {k: v for k, v in request.query_params.items() if k in AuditFilterSerializer().fields}

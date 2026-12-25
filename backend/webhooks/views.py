from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound
from rest_framework.response import Response

from audit.log import Action, record
from audit.models import AuditEvent
from config.pagination import NewestFirstCursorPagination
from tenancy import plans
from tenancy.mixins import TenantScopedViewMixin
from tenancy.permissions import IsTenantAdmin

from . import dispatch, signing
from .models import Delivery, Endpoint
from .serializers import (
    CreatedEndpointSerializer,
    DeliverySerializer,
    EndpointSerializer,
    EventTypeSerializer,
    SecretSerializer,
)

PING = "ping"


def _locked(pk):
    """The endpoint, locked as it is now (NO KEY UPDATE: deliveries may still be
    added for it), or a 404 if it was deleted meanwhile."""
    endpoint = Endpoint.objects.select_for_update(no_key=True).filter(pk=pk).first()
    if endpoint is None:
        raise NotFound("This webhook was deleted.")
    return endpoint


class EndpointViewSet(TenantScopedViewMixin, viewsets.ModelViewSet):
    """Webhook endpoints for the current tenant. Owners and admins only.

    Each audited event (see ``GET /api/webhooks/events/``) is POSTed as JSON
    to every active endpoint that wants it, signed with the endpoint's secret.
    """

    serializer_class = EndpointSerializer
    permission_classes = [*TenantScopedViewMixin.permission_classes, IsTenantAdmin]
    lookup_value_converter = "int"
    pagination_class = None
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]
    # A key that could add an endpoint could copy every future event out.
    allow_api_keys = False

    def get_queryset(self):
        return Endpoint.objects.all()

    @extend_schema(
        responses={
            201: CreatedEndpointSerializer,
            400: OpenApiResponse(description="Invalid input."),
            403: OpenApiResponse(description="The plan's webhook limit is reached."),
        }
    )
    @transaction.atomic
    def create(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        plans.enforce(request.tenant, "webhooks")
        endpoint = serializer.save(created_by=request.user, secret=signing.new_secret())
        record(
            request.tenant,
            Action.WEBHOOK_CREATED,
            actor=request.user,
            target=endpoint,
            data={"url": endpoint.url, "events": endpoint.events},
        )
        body = CreatedEndpointSerializer(endpoint, context=self.get_serializer_context()).data
        return Response(body, status=status.HTTP_201_CREATED)

    def _locked(self):
        """The endpoint, locked as it is now: a turn-off committing meanwhile (by an
        admin, or the dispatcher) is seen, never raced into a pending delivery on an
        endpoint that is off. Locked before any of its deliveries, as everywhere."""
        return _locked(self.get_object().pk)

    @transaction.atomic
    def perform_update(self, serializer):
        # Saved from the row as it is now, locked: a worker that switched it off (or
        # counted a failure) since it was read must not be undone by a stale copy.
        # NO KEY UPDATE, as in dispatch.record_result: deliveries may still be added.
        serializer.instance = _locked(serializer.instance.pk)
        before = {f: getattr(serializer.instance, f) for f in ("url", "events", "is_active")}
        extra = {}
        if serializer.validated_data.get("is_active") and not serializer.instance.is_active:
            extra = {"failure_streak": 0, "disabled_at": None}  # Turned back on: fresh start.
            # Nothing may be pending while it is off; an event queued just as it was
            # turned off can be, though (its turn-off had already failed the rest).
            # Turning it on must not send it, or other old ones.
            dispatch.stop_pending(serializer.instance, "Queued while the webhook was off.")
        endpoint = serializer.save(**extra)
        if before["is_active"] and not endpoint.is_active:
            dispatch.stop_pending(endpoint, "The webhook was turned off.")
        changed = {f: getattr(endpoint, f) for f in before if getattr(endpoint, f) != before[f]}
        if changed:
            record(
                self.request.tenant,
                Action.WEBHOOK_UPDATED,
                actor=self.request.user,
                target=endpoint,
                data=changed,
            )

    @transaction.atomic
    def perform_destroy(self, instance):
        # The endpoint locked before its deliveries go (the cascade deletes those
        # first): the order a worker recording a result takes, so the two can't
        # wait on each other. Read afresh: deleted meanwhile, it's a 404, logged once.
        instance = _locked(instance.pk)
        record(
            self.request.tenant,
            Action.WEBHOOK_DELETED,
            actor=self.request.user,
            data={"url": instance.url},
        )
        instance.delete()

    @extend_schema(request=None, responses={200: SecretSerializer})
    @action(detail=True, methods=["post"], url_path="rotate-secret")
    @transaction.atomic
    def rotate_secret(self, request, pk=None):
        """Replace the secret at once. Requests still being retried use the new one."""
        endpoint = _locked(self.get_object().pk)  # A 404 if deleted meanwhile.
        endpoint.secret = signing.new_secret()
        endpoint.save(update_fields=["secret"])
        record(request.tenant, Action.WEBHOOK_SECRET_ROTATED, actor=request.user, target=endpoint)
        return Response({"secret": endpoint.secret})

    @extend_schema(
        request=None,
        responses={
            202: DeliverySerializer,
            409: OpenApiResponse(description="The endpoint is turned off."),
        },
    )
    @action(detail=True, methods=["post"])
    @transaction.atomic
    def ping(self, request, pk=None):
        """Send a ``ping`` event now, to check the endpoint and your signature check."""
        endpoint = self._locked()
        if not endpoint.is_active:
            return Response(
                {"detail": "Turn the webhook on first.", "code": "webhook_inactive"},
                status=status.HTTP_409_CONFLICT,
            )
        delivery = dispatch.create(
            endpoint,
            PING,
            {
                "type": PING,
                "created_at": timezone.now().isoformat(),
                "tenant": request.tenant.slug,
                "actor": request.user.get_username(),
                "target": None,
                "data": {},
            },
        )
        return Response(DeliverySerializer(delivery).data, status=status.HTTP_202_ACCEPTED)

    @extend_schema(responses={200: DeliverySerializer(many=True)})
    @action(detail=True, methods=["get"])
    def deliveries(self, request, pk=None):
        """Deliveries to this endpoint, newest first. Pages follow a cursor: read
        ``next`` until it is null. (No ``count``.)"""
        endpoint = self.get_object()
        queryset = Delivery.objects.filter(endpoint=endpoint)
        wanted = request.query_params.get("status")
        if wanted in Delivery.Status.values:
            queryset = queryset.filter(status=wanted)
        paginator = NewestFirstCursorPagination()
        page = paginator.paginate_queryset(queryset, request, view=self)
        return paginator.get_paginated_response(DeliverySerializer(page, many=True).data)

    @extend_schema(
        request=None,
        responses={
            202: DeliverySerializer,
            409: OpenApiResponse(description="Still being sent, or the endpoint is off."),
        },
    )
    @action(
        detail=True,
        methods=["post"],
        url_path="deliveries/<int:delivery_id>/redeliver",
        url_name="redeliver",
    )
    @transaction.atomic
    def redeliver(self, request, pk=None, delivery_id=None):
        """Send a finished delivery again, with the same id, as a fresh set of attempts."""
        endpoint = self._locked()
        delivery = get_object_or_404(
            Delivery.objects.select_for_update(), pk=delivery_id, endpoint=endpoint
        )
        if not endpoint.is_active:
            return Response(
                {"detail": "Turn the webhook on first.", "code": "webhook_inactive"},
                status=status.HTTP_409_CONFLICT,
            )
        if delivery.status == Delivery.Status.PENDING:
            return Response(
                {"detail": "This delivery is still being sent.", "code": "delivery_pending"},
                status=status.HTTP_409_CONFLICT,
            )
        delivery.status = Delivery.Status.PENDING
        delivery.attempts = 0
        delivery.next_attempt_at = timezone.now()
        delivery.save(update_fields=["status", "attempts", "next_attempt_at"])
        dispatch.queue(delivery.pk)
        return Response(DeliverySerializer(delivery).data, status=status.HTTP_202_ACCEPTED)

    @extend_schema(responses={200: EventTypeSerializer(many=True)})
    @action(detail=False, methods=["get"])
    def events(self, request):
        """The event types an endpoint can ask for (the audit actions)."""
        return Response(
            [{"value": value, "label": label} for value, label in AuditEvent.Action.choices]
        )

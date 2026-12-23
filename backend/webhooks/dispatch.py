"""Turning audit events into deliveries, and making one delivery attempt."""

from __future__ import annotations

import json
import logging
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from . import net, signing
from .models import Delivery, Endpoint

logger = logging.getLogger(__name__)

# Seconds to wait after each failed attempt: 1 min, 5 min, 30 min, 2 h, 8 h.
# Six attempts in all, over about ten and a half hours.
BACKOFF = [60, 300, 1800, 7200, 28800]
MAX_ATTEMPTS = len(BACKOFF) + 1
# How long an attempt holds a delivery before the retry sweep may take it.
LEASE = timedelta(minutes=2)
USER_AGENT = "tenantkit-webhooks/1"


def payload(event) -> dict:
    return {
        "type": event.action,
        "created_at": event.created_at.isoformat(),
        "tenant": event.tenant.slug,
        "actor": event.actor_username or None,
        "target": {
            "type": event.target_type,
            "id": event.target_id,
            "name": event.target_repr,
        }
        if event.target_type
        else None,
        "data": event.data,
    }


def on_event(sender, event, **kwargs) -> None:
    endpoints = [
        e
        for e in Endpoint.all_tenants.filter(tenant_id=event.tenant_id, is_active=True)
        if e.wants(event.action)
    ]
    if endpoints:
        body = payload(event)
        for endpoint in endpoints:
            create(endpoint, event.action, body)


def create(endpoint: Endpoint, event_type: str, body: dict) -> Delivery:
    """Store a delivery and send it once the transaction commits."""
    delivery = Delivery.all_tenants.create(
        tenant_id=endpoint.tenant_id,
        endpoint=endpoint,
        event_type=event_type,
        payload=body,
        next_attempt_at=timezone.now(),
    )
    queue(delivery.pk)
    return delivery


def queue(delivery_id: int) -> None:
    from accounts.emails import queue as queue_task

    from .tasks import deliver_webhook

    queue_task(deliver_webhook, delivery_id)


def attempt(delivery_id: int) -> Delivery | None:
    """Make one attempt, if the delivery is due and no other attempt holds it."""
    now = timezone.now()
    claimed = Delivery.all_tenants.filter(
        pk=delivery_id,
        status=Delivery.Status.PENDING,
        next_attempt_at__lte=now,
        endpoint__is_active=True,
    ).update(next_attempt_at=now + LEASE, attempts=F("attempts") + 1)
    if not claimed:
        return None
    delivery = Delivery.all_tenants.select_related("endpoint").get(pk=delivery_id)
    endpoint = delivery.endpoint
    body = json.dumps(
        {"id": str(delivery.event_id), **delivery.payload}, separators=(",", ":")
    ).encode()
    headers = {
        "Content-Type": "application/json",
        "User-Agent": USER_AGENT,
        "Tenantkit-Event": delivery.event_type,
        "Tenantkit-Delivery": str(delivery.event_id),
        "Tenantkit-Signature": signing.sign(endpoint.secret, body),
    }
    result = net.post(endpoint.url, body, headers)
    record_result(delivery, result)
    return delivery


@transaction.atomic
def record_result(delivery: Delivery, result: net.Result) -> None:
    now = timezone.now()
    fields = {
        "last_attempt_at": now,
        "response_status": result.status,
        "response_body": result.body,
        "error": result.error or ("" if result.ok else f"HTTP {result.status}"),
        "duration_ms": result.duration_ms,
    }
    if result.ok:
        fields.update(status=Delivery.Status.SUCCEEDED, next_attempt_at=None)
    elif delivery.attempts >= MAX_ATTEMPTS:
        fields.update(status=Delivery.Status.FAILED, next_attempt_at=None)
    else:
        fields["next_attempt_at"] = now + timedelta(seconds=BACKOFF[delivery.attempts - 1])
    for name, value in fields.items():
        setattr(delivery, name, value)
    # update(), not save(): the endpoint may have been deleted meanwhile, taking
    # the delivery with it, and save() would then try to insert it again.
    if not Delivery.all_tenants.filter(pk=delivery.pk).update(**fields):
        return

    endpoint = Endpoint.all_tenants.select_for_update().filter(pk=delivery.endpoint_id).first()
    if endpoint is None:
        return
    if result.ok:
        if endpoint.failure_streak:
            endpoint.failure_streak = 0
            endpoint.save(update_fields=["failure_streak"])
        return
    endpoint.failure_streak += 1
    endpoint.save(update_fields=["failure_streak"])
    if endpoint.is_active and endpoint.failure_streak >= settings.WEBHOOK_DISABLE_AFTER_FAILURES:
        disable(endpoint)


def disable(endpoint: Endpoint) -> None:
    from audit.log import Action, record

    endpoint.is_active = False
    endpoint.disabled_at = timezone.now()
    endpoint.save(update_fields=["is_active", "disabled_at"])
    stopped = Delivery.all_tenants.filter(endpoint=endpoint, status=Delivery.Status.PENDING)
    stopped.update(status=Delivery.Status.FAILED, next_attempt_at=None)
    logger.warning("Webhook %s turned off after %d failures", endpoint.pk, endpoint.failure_streak)
    record(
        endpoint.tenant,
        Action.WEBHOOK_DISABLED,
        target=endpoint,
        data={"url": endpoint.url, "failures": endpoint.failure_streak},
    )


def due_deliveries(limit: int = 500) -> list[int]:
    return list(
        Delivery.all_tenants.filter(
            status=Delivery.Status.PENDING,
            next_attempt_at__lte=timezone.now(),
            endpoint__is_active=True,
        )
        .order_by("next_attempt_at")
        .values_list("pk", flat=True)[:limit]
    )

"""Turning audit events into deliveries, and making one delivery attempt."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone

from . import net, signing
from .models import Delivery, Endpoint

logger = logging.getLogger(__name__)

# Seconds to wait after each failed attempt: 1 min, 5 min, 30 min, 2 h, 8 h.
# Six attempts in all, over about ten and a half hours.
BACKOFF = [60, 300, 1800, 7200, 28800]
MAX_ATTEMPTS = len(BACKOFF) + 1
# How long an attempt holds a delivery before the retry sweep may take it.
# Well over the longest attempt (net.total_timeout(), plus DNS).
LEASE = timedelta(minutes=5)
# How long the sweep holds a delivery it queued, so the next sweeps don't queue it
# again while it waits in the broker (a lost message frees it after this).
QUEUED = timedelta(minutes=10)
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
    """Queue the event for the tenant's endpoints.

    Runs inside the audited change's transaction, so it must never undo it:
    trouble here is logged and the event goes unsent.
    """
    try:
        with transaction.atomic():
            endpoints = [
                e
                for e in Endpoint.all_tenants.filter(
                    tenant_id=event.tenant_id, is_active=True, tenant__is_active=True
                )
                if e.wants(event.action)
            ]
            if endpoints:
                body = payload(event)
                for endpoint in endpoints:
                    create(endpoint, event.action, body)
    except Exception:
        logger.exception("Could not queue webhooks for audit event %s", event.pk)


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


def attempt(delivery_id: int, queued_until: str | None = None) -> Delivery | None:
    """Make one attempt, if the delivery is due and no other attempt holds it.

    ``queued_until`` is the hold the sweep put on it when queueing this attempt
    (``due_deliveries``): it may go while that hold is still on.
    """
    now = timezone.now()
    due = Q(next_attempt_at__lte=now)
    if queued_until:
        due |= Q(next_attempt_at=datetime.fromisoformat(queued_until))
    claimed = (
        _sendable()
        .filter(due, pk=delivery_id)
        .update(next_attempt_at=now + LEASE, attempts=F("attempts") + 1)
    )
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


def _sendable():
    """Pending deliveries that may be attempted: attempts left, endpoint and tenant on.
    The tenant's own ``tenant.closed`` goes out although the tenant is off by then:
    it is recorded in the transaction that closes it."""
    return Delivery.all_tenants.filter(
        Q(endpoint__tenant__is_active=True) | Q(event_type="tenant.closed"),
        status=Delivery.Status.PENDING,
        attempts__lt=MAX_ATTEMPTS,
        endpoint__is_active=True,
    )


@transaction.atomic
def record_result(delivery: Delivery, result: net.Result) -> None:
    """Store an attempt's result, unless the delivery moved on meanwhile (turned
    off, or sent again by hand): then this attempt's answer is stale."""
    lease = delivery.next_attempt_at  # As this attempt claimed it.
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
    # The endpoint first, then the delivery: the order every path takes (turning an
    # endpoint off locks it, then fails its pending deliveries), so two can't wait
    # on each other.
    # NO KEY UPDATE: it changes the endpoint's counters, never its key, so other
    # transactions may still add deliveries for it (a foreign key takes KEY SHARE),
    # as an event logged while two endpoints are each locked does.
    endpoint = (
        Endpoint.all_tenants.select_for_update(no_key=True).filter(pk=delivery.endpoint_id).first()
    )
    if endpoint is None:
        return  # Deleted meanwhile, and its deliveries with it.
    # update(), not save(): the endpoint may have been deleted meanwhile, taking
    # the delivery with it, and save() would then try to insert it again.
    # Matching the lease also skips a stale attempt's result.
    mine = Delivery.all_tenants.filter(
        pk=delivery.pk, status=Delivery.Status.PENDING, next_attempt_at=lease
    )
    if not mine.update(**fields):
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
    stop_pending(endpoint, "The webhook turned off after repeated failures.")
    logger.warning("Webhook %s turned off after %d failures", endpoint.pk, endpoint.failure_streak)
    record(
        endpoint.tenant,
        Action.WEBHOOK_DISABLED,
        target=endpoint,
        data={"url": endpoint.url, "failures": endpoint.failure_streak},
    )


def stop_pending(endpoint: Endpoint, reason: str) -> None:
    """Fail the endpoint's pending deliveries, so turning it on later doesn't flood it."""
    Delivery.all_tenants.filter(endpoint=endpoint, status=Delivery.Status.PENDING).update(
        status=Delivery.Status.FAILED, next_attempt_at=None, error=reason
    )


@transaction.atomic
def due_deliveries(limit: int = 500) -> tuple[list[int], str]:
    """Deliveries to queue now, held (``QUEUED``) so the next sweep skips them;
    and the hold, which the attempt passes back (``attempt``)."""
    now = timezone.now()
    # An attempt that died before recording its result (a crashed worker) used
    # up its try; once none are left, the delivery has failed.
    Delivery.all_tenants.filter(
        status=Delivery.Status.PENDING, attempts__gte=MAX_ATTEMPTS, next_attempt_at__lte=now
    ).update(status=Delivery.Status.FAILED, next_attempt_at=None, error="Gave up.")
    ids = list(
        _sendable()
        .filter(next_attempt_at__lte=now)
        .order_by("next_attempt_at")
        # Only the deliveries: a lock on their endpoint or tenant (an import holds
        # the tenant's) must not hide them from the sweep, nor the sweep block those.
        .select_for_update(skip_locked=True, of=("self",))
        .values_list("pk", flat=True)[:limit]
    )
    hold = now + QUEUED
    Delivery.all_tenants.filter(pk__in=ids).update(next_attempt_at=hold)
    return ids, hold.isoformat()

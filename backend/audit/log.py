"""Write audit events. Call ``record()`` from the place that made the change."""

from __future__ import annotations

from django.db import models

from tenancy.context import tenant_context
from tenancy.models import Tenant

from .models import AuditEvent
from .signals import event_recorded

Action = AuditEvent.Action


def record(
    tenant: Tenant,
    action: str,
    *,
    actor=None,
    target: models.Model | None = None,
    data: dict | None = None,
) -> AuditEvent:
    """Store one event in ``tenant``'s log.

    The tenant is passed explicitly (not read from the context), so callers
    that run outside a tenant-scoped view, such as the public theme endpoint,
    can log too. ``data`` should hold small JSON values: the fields that
    changed, never secrets.
    """
    with tenant_context(tenant):
        event = AuditEvent.objects.create(
            actor=actor if actor is not None and actor.is_authenticated else None,
            actor_username=getattr(actor, "username", "") or "",
            action=action,
            target_type=target._meta.model_name if target is not None else "",
            target_id=str(target.pk) if target is not None else "",
            target_repr=str(target)[:200] if target is not None else "",
            data=data or {},
        )
        event_recorded.send(sender=AuditEvent, event=event)
    return event

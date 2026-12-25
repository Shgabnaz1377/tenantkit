"""Plans: what each tenant may have, and how much of it they use.

A plan is a name and a set of limits, defined in ``settings.PLANS``:

    PLANS = {"free": {"label": "Free", "limits": {"members": 5, "projects": 100}}}

A limit that is missing (or ``None``) is unlimited. ``Tenant.plan`` names the
tenant's plan; operators change it in the Django admin or with
``manage.py set_plan``, and a billing integration would do the same from its
webhook, listening for ``plan_changed`` if it needs to react. There is no
payment code here on purpose: plans work the same whoever charges for them.

Limits are checked when something is added (``enforce``), with the tenant row
locked, so two requests can't both take the last seat. Lowering a plan never
deletes anything: the tenant keeps what it has, over the limit, and can't add
more until it is back under.

Members count pending invitations too, so a tenant can't invite past its
seats and have everyone accept. A declined one counts until it expires, as it
shows as pending: the tenant isn't told who declined (or that they exist).
"""

from __future__ import annotations

from collections.abc import Callable

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import APIException

from .models import Tenant

LABELS = {"members": "members", "projects": "projects", "webhooks": "webhooks"}


class LimitReached(APIException):
    status_code = status.HTTP_403_FORBIDDEN
    default_code = "plan_limit"

    def __init__(self, resource: str, limit: int, plan: str):
        self.resource = resource
        noun = LABELS.get(resource, resource)
        message = f"The {plan} plan allows {limit} {noun}. Remove some, or ask for a bigger plan."
        super().__init__(message)
        # Kept as plain values (APIException would turn the number into a string).
        self.detail = {
            "detail": message,
            "code": "plan_limit",
            "resource": resource,
            "limit": limit,
        }


def plan_of(tenant: Tenant) -> dict:
    plans = settings.PLANS
    return plans.get(tenant.plan) or plans[settings.DEFAULT_PLAN]


def label(tenant: Tenant) -> str:
    return plan_of(tenant).get("label", tenant.plan)


def limit(tenant: Tenant, resource: str) -> int | None:
    return plan_of(tenant).get("limits", {}).get(resource)


def _members(tenant: Tenant) -> int:
    from .models import Invitation, Membership

    pending = Invitation.all_tenants.filter(tenant=tenant, expires_at__gt=timezone.now()).count()
    return Membership.objects.filter(tenant=tenant).count() + pending


def _projects(tenant: Tenant) -> int:
    from projects.models import Project

    return Project.all_tenants.filter(tenant=tenant, deleted_at__isnull=True).count()


def _webhooks(tenant: Tenant) -> int:
    from webhooks.models import Endpoint

    return Endpoint.all_tenants.filter(tenant=tenant).count()


COUNTERS: dict[str, Callable[[Tenant], int]] = {
    "members": _members,
    "projects": _projects,
    "webhooks": _webhooks,
}


def usage(tenant: Tenant) -> dict[str, dict]:
    return {
        resource: {"used": count(tenant), "limit": limit(tenant, resource)}
        for resource, count in COUNTERS.items()
    }


def enforce(
    tenant: Tenant, resource: str, *, adding: int = 1, used: Callable[[], int] | None = None
) -> None:
    """Raise ``LimitReached`` unless ``adding`` more fit. Call inside the transaction
    that adds them: the tenant row stays locked until it ends.

    ``used`` replaces the usual count, for callers that know better (accepting
    an invitation counts members only). It is called after the lock is taken,
    so it sees every change committed before.
    """
    cap = limit(tenant, resource)
    if cap is None:
        return
    Tenant.objects.select_for_update(no_key=True).filter(pk=tenant.pk).first()
    current = COUNTERS[resource](tenant) if used is None else used()
    if current + adding > cap:
        raise LimitReached(resource, cap, label(tenant))


@transaction.atomic
def change_plan(tenant: Tenant, plan: str, *, actor=None) -> bool:
    """Move ``tenant`` to ``plan``; audit it and send ``plan_changed``. False if unchanged."""
    from audit.log import Action, record

    from .signals import plan_changed

    if plan not in settings.PLANS:
        raise ValueError(f"Unknown plan {plan!r}. Plans: {', '.join(settings.PLANS)}.")
    old = (
        Tenant.objects.select_for_update(no_key=True)
        .values_list("plan", flat=True)
        .get(pk=tenant.pk)
    )
    if old == plan:
        return False
    tenant.plan = plan
    tenant.save(update_fields=["plan"])
    record(tenant, Action.PLAN_CHANGED, actor=actor, data={"from": old, "to": plan})
    plan_changed.send(sender=Tenant, tenant=tenant, old=old, new=plan)
    return True

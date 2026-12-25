"""Data export: everything a tenant holds, or everything held about one person.

Both are plain JSON documents with a ``format`` and ``version`` so that a later
import (or a script) can tell what it is reading. Apps add their own sections
through the ``tenant_export`` and ``account_export`` signals, so tenancy never
imports them; see ``projects/export.py`` and ``audit/export.py``.

Exports are built in the request. For a starter's data sizes this is fine; a
very large tenant would move it to a Celery task that mails a link.
"""

from __future__ import annotations

from django.utils import timezone

from .context import no_tenant, tenant_context
from .models import Invitation, Membership, Tenant, TenantTheme
from .signals import account_export, tenant_export

FORMAT_VERSION = 1


def attachment(document: dict, name: str):
    """A DRF response that browsers save as ``<name>-<date>.json``."""
    from rest_framework.response import Response

    response = Response(document)
    stamp = timezone.now().strftime("%Y-%m-%d")
    response["Content-Disposition"] = f'attachment; filename="{name}-{stamp}.json"'
    response["Cache-Control"] = "no-store"
    return response


def _when(value):
    return value.isoformat() if value else None


def _sections(signal, **kwargs) -> dict:
    sections = {}
    for _receiver, response in signal.send(**kwargs):
        name, data = response
        if name in sections:
            raise RuntimeError(f"Two receivers returned the export section {name!r}.")
        sections[name] = data
    return sections


def export_tenant(tenant: Tenant) -> dict:
    with tenant_context(tenant):
        theme = TenantTheme.objects.filter(tenant=tenant).first()
        document = {
            "format": "tenantkit.tenant-export",
            "version": FORMAT_VERSION,
            "exported_at": _when(timezone.now()),
            "tenant": {
                "slug": tenant.slug,
                "name": tenant.name,
                "plan": tenant.plan,
                "created_at": _when(tenant.created_at),
            },
            "theme": None
            if theme is None
            else {
                field: getattr(theme, field)
                for field in (
                    "primary_color",
                    "secondary_color",
                    "background_color",
                    "text_color",
                    "logo_url",
                    "font_family",
                )
            },
            "members": [
                {
                    "username": m.user.get_username(),
                    "email": m.user.email,
                    "role": m.role,
                    "joined_at": _when(m.created_at),
                }
                for m in Membership.objects.filter(tenant=tenant)
                .select_related("user")
                .order_by("created_at", "pk")
            ],
            "invitations": [
                {
                    "identifier": i.identifier,
                    "role": i.role,
                    "invited_by": i.invited_by.get_username() if i.invited_by else None,
                    "created_at": _when(i.created_at),
                    "expires_at": _when(i.expires_at),
                    # No declined_at: a declined invitation stays "pending" for the
                    # tenant so it can't learn the identifier belongs to an account.
                }
                for i in Invitation.objects.select_related("invited_by").order_by("created_at")
            ],
        }
        document.update(_sections(tenant_export, sender=Tenant, tenant=tenant))
    return document


def export_account(user) -> dict:
    """What the app holds about ``user``, limited to tenants they still belong to:
    their rows in a tenant they left (a project they owned, which others may have
    edited since) are that tenant's data now, not theirs to take."""
    with no_tenant():
        from accounts.two_factor import is_enabled

        # Not a closed or suspended tenant either: its data is shut to everyone.
        open_to_them = Membership.objects.filter(user=user, tenant__is_active=True)
        # Not a tenant that asks for two-factor they lack: its data is shut to them.
        if not is_enabled(user):
            open_to_them = open_to_them.filter(tenant__require_two_factor=False)
        tenant_ids = list(open_to_them.values_list("tenant_id", flat=True))
        document = {
            "format": "tenantkit.account-export",
            "version": FORMAT_VERSION,
            "exported_at": _when(timezone.now()),
            "user": {
                "username": user.get_username(),
                "email": user.email,
                "date_joined": _when(user.date_joined),
                "last_login": _when(user.last_login),
            },
            "memberships": [
                {
                    "tenant": m.tenant.slug,
                    "tenant_name": m.tenant.name,
                    "role": m.role,
                    "joined_at": _when(m.created_at),
                    "tenant_active": m.tenant.is_active,
                }
                for m in Membership.objects.filter(user=user)
                .select_related("tenant")
                .order_by("created_at", "pk")
            ],
            "invitations_sent": [
                {
                    "tenant": i.tenant.slug,
                    "identifier": i.identifier,
                    "role": i.role,
                    "created_at": _when(i.created_at),
                }
                for i in Invitation.all_tenants.filter(invited_by=user, tenant_id__in=tenant_ids)
                .select_related("tenant")
                .order_by("created_at")
            ],
        }
        document.update(
            _sections(account_export, sender=type(user), user=user, tenant_ids=tenant_ids)
        )
    return document

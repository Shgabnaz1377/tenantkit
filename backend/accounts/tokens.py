"""Token issuing for the SSO-style flow.

* The **refresh token** is the single sign-on credential. It names the user
  only, so one login covers every tenant the user belongs to.
* Each **access token** is minted for exactly one tenant and carries it in the
  ``tenant`` claim (plus the user's ``role`` there). Switching tenants means
  exchanging the refresh token for a new access token; no password needed.

Membership is checked every time an access token is minted and on every
request, so removing a user from a tenant takes effect immediately.
"""

from __future__ import annotations

from django.contrib.auth.models import AbstractBaseUser
from rest_framework_simplejwt.tokens import AccessToken, RefreshToken

from tenancy.models import Membership

TENANT_CLAIM = "tenant"
ROLE_CLAIM = "role"


def active_memberships(user: AbstractBaseUser):
    return (
        Membership.objects.filter(user=user, tenant__is_active=True)
        .select_related("tenant")
        .order_by("created_at", "id")
    )


def find_membership(user: AbstractBaseUser, tenant_slug: str | None) -> Membership | None:
    """Membership in ``tenant_slug``, or the user's oldest membership when no slug is given."""
    memberships = active_memberships(user)
    if tenant_slug:
        return memberships.filter(tenant__slug=tenant_slug).first()
    return memberships.first()


def access_token_for(refresh: RefreshToken, membership: Membership | None) -> AccessToken:
    """Access token for ``membership``'s tenant, or a tenantless one when it is None.

    A tenantless token only opens the views that set ``allow_without_tenant``.
    """
    access = refresh.access_token
    if membership is not None:
        access[TENANT_CLAIM] = membership.tenant.slug
        access[ROLE_CLAIM] = membership.role
    return access


def issue_token_pair(user: AbstractBaseUser, membership: Membership | None) -> dict:
    refresh = RefreshToken.for_user(user)
    access = access_token_for(refresh, membership)
    return {"refresh": str(refresh), "access": str(access)}

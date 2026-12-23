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
from rest_framework.exceptions import PermissionDenied
from rest_framework_simplejwt.settings import api_settings
from rest_framework_simplejwt.tokens import AccessToken, RefreshToken

from tenancy.models import Membership

TENANT_CLAIM = "tenant"
ROLE_CLAIM = "role"
SESSION_CLAIM = "sid"


def active_memberships(user: AbstractBaseUser):
    return (
        Membership.objects.filter(user=user, tenant__is_active=True)
        .select_related("tenant")
        .order_by("created_at", "id")
    )


class TwoFactorRequiredByTenant(PermissionDenied):
    """The tenant asks every member for two-factor sign-in and this one hasn't turned it on."""

    def __init__(self, tenant):
        super().__init__(
            {
                "detail": f"{tenant.name} asks every member to use two-factor sign-in. "
                "Turn it on on your Account page to open it.",
                "code": "two_factor_required",
                "tenant": tenant.slug,
            }
        )
        self.tenant = tenant


def blocked_by_two_factor(user: AbstractBaseUser, membership: Membership | None) -> bool:
    """The tenant asks every member for two-factor sign-in, and this one hasn't turned it on.

    No query unless the tenant asks: the membership comes with its tenant.
    """
    if membership is None or not membership.tenant.require_two_factor:
        return False
    from .two_factor import is_enabled

    return not is_enabled(user)


def find_membership(user: AbstractBaseUser, tenant_slug: str | None) -> Membership | None:
    """Membership in ``tenant_slug``, or, when no slug is given, the user's oldest
    membership that they can open (skipping tenants that ask for two-factor they lack)."""
    memberships = active_memberships(user)
    if tenant_slug:
        return memberships.filter(tenant__slug=tenant_slug).first()
    for membership in memberships:
        if not blocked_by_two_factor(user, membership):
            return membership
    return None


def access_token_for(refresh: RefreshToken, membership: Membership | None) -> AccessToken:
    """Access token for ``membership``'s tenant, or a tenantless one when it is None.

    A tenantless token only opens the views that set ``allow_without_tenant``.
    """
    access = refresh.access_token
    if membership is not None:
        access[TENANT_CLAIM] = membership.tenant.slug
        access[ROLE_CLAIM] = membership.role
    # Which session (refresh token) this access token came from, so the
    # sessions list can mark "this device".
    access[SESSION_CLAIM] = refresh[api_settings.JTI_CLAIM]
    return access


def issue_token_pair(user: AbstractBaseUser, membership: Membership | None) -> dict:
    from .sessions import describe_session

    refresh = RefreshToken.for_user(user)
    describe_session(refresh)
    access = access_token_for(refresh, membership)
    return {"refresh": str(refresh), "access": str(access)}

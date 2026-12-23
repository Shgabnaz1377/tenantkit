from rest_framework.exceptions import AuthenticationFailed
from rest_framework_simplejwt.authentication import JWTAuthentication

from .tokens import (
    TENANT_CLAIM,
    TwoFactorRequiredByTenant,
    blocked_by_two_factor,
    find_membership,
)


def _fail(message: str, code: str) -> AuthenticationFailed:
    # A dict detail keeps the machine-readable code in the response body.
    return AuthenticationFailed({"detail": message, "code": code}, code=code)


class TenantJWTAuthentication(JWTAuthentication):
    """JWT authentication that also pins the request to the token's tenant.

    * The access token must carry a ``tenant`` claim, except on the few views
      that set ``allow_without_tenant = True`` (accepting an invitation,
      creating a tenant): a user who belongs to no tenant yet gets a token
      without the claim, and those are the only places it works.
    * If the request already names a tenant (subdomain or X-Tenant), it must be
      the same one: a token for tenant A is useless against tenant B.
    * The user must still be a member of that tenant.

    On success ``request.tenant`` and ``request.membership`` are set.
    """

    def authenticate(self, request):
        result = super().authenticate(request)
        if result is None:
            return None
        user, token = result

        slug = token.get(TENANT_CLAIM)
        if not slug:
            view = (getattr(request, "parser_context", None) or {}).get("view")
            if getattr(view, "allow_without_tenant", False):
                return user, token
            raise _fail("Token has no tenant claim.", "no_tenant_claim")

        requested = getattr(request._request, "tenant", None)
        if requested is not None and requested.slug != slug:
            raise _fail("Token was issued for a different tenant.", "tenant_mismatch")

        membership = find_membership(user, slug)
        if membership is None:
            raise _fail("You are no longer a member of this tenant.", "membership_revoked")
        if blocked_by_two_factor(user, membership):
            # The tenant started asking for two-factor after this token was issued.
            # The account pages still work, so the member can turn it on.
            view = (getattr(request, "parser_context", None) or {}).get("view")
            if getattr(view, "allow_without_tenant", False):
                return user, token
            raise TwoFactorRequiredByTenant(membership.tenant)

        # Set on the underlying HttpRequest; DRF's Request proxies attribute reads to it.
        request._request.tenant = membership.tenant
        request._request.membership = membership
        return user, token

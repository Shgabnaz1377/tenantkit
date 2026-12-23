from rest_framework import exceptions
from rest_framework.authentication import BaseAuthentication, get_authorization_header
from rest_framework.permissions import SAFE_METHODS

from accounts.tokens import TwoFactorRequiredByTenant, blocked_by_two_factor, find_membership

from . import keys
from .models import ApiKey

KEYWORD = b"api-key"


def _fail(message: str, code: str = "api_key_invalid") -> exceptions.AuthenticationFailed:
    return exceptions.AuthenticationFailed({"detail": message, "code": code}, code=code)


class ApiKeyAuthentication(BaseAuthentication):
    """``Authorization: Api-Key tk_...``: the key's user, in the key's tenant.

    Sets ``request.tenant`` and ``request.membership`` like the JWT class.
    Opt-in: a key only works on views that set ``allow_api_keys = True``
    (tenant data such as projects and the audit log). Everything else, from
    the account to members, invitations, exports and keys themselves, refuses
    it, so a leaked key can read or change data but never take over the
    account or the tenant. Writes with a read-only key are refused too.
    """

    def authenticate(self, request):
        header = get_authorization_header(request).split()
        if not header or header[0].lower() != KEYWORD:
            return None
        if len(header) != 2:
            raise _fail("Send the key as: Authorization: Api-Key <key>.")
        try:
            key = header[1].decode()
        except UnicodeError as exc:
            raise _fail("Invalid API key.") from exc

        prefix = keys.parse_prefix(key)
        api_key = (
            ApiKey.all_tenants.filter(prefix=prefix).select_related("user", "tenant").first()
            if prefix
            else None
        )
        if api_key is None or not keys.matches(api_key, key):
            raise _fail("Invalid API key.")
        if keys.is_expired(api_key):
            raise _fail("This API key has expired.", "api_key_expired")
        if not api_key.user.is_active or not api_key.tenant.is_active:
            raise _fail("Invalid API key.")

        view = (getattr(request, "parser_context", None) or {}).get("view")
        if not getattr(view, "allow_api_keys", False):
            raise exceptions.PermissionDenied(
                {"detail": "API keys can't be used here.", "code": "api_key_not_allowed"}
            )
        requested = getattr(request._request, "tenant", None)
        if requested is not None and requested.pk != api_key.tenant_id:
            raise _fail("This API key is for a different tenant.", "tenant_mismatch")
        membership = find_membership(api_key.user, api_key.tenant.slug)
        if membership is None:
            raise _fail(
                "The key's owner is no longer a member of this tenant.", "membership_revoked"
            )
        if blocked_by_two_factor(api_key.user, membership):
            raise TwoFactorRequiredByTenant(membership.tenant)
        if api_key.read_only and request.method not in SAFE_METHODS:
            raise exceptions.PermissionDenied(
                {"detail": "This API key is read-only.", "code": "api_key_read_only"}
            )

        keys.touch(api_key)
        request._request.tenant = membership.tenant
        request._request.membership = membership
        request._request.api_key = api_key
        return api_key.user, api_key

    def authenticate_header(self, request):
        return 'Api-Key realm="api"'

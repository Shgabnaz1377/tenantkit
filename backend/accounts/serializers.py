from django.contrib.auth import authenticate, get_user_model
from django.contrib.auth.models import update_last_login
from rest_framework import exceptions, serializers
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.settings import api_settings
from rest_framework_simplejwt.tokens import RefreshToken

from tenancy.serializers import MembershipTenantSerializer

from .tokens import access_token_for, active_memberships, find_membership, issue_token_pair


def _requested_slug(attrs, request) -> str | None:
    """Tenant asked for in the body, else the one the request resolved to, else None."""
    if attrs.get("tenant"):
        return attrs["tenant"].strip().lower()
    tenant = getattr(request, "tenant", None) if request else None
    return tenant.slug if tenant else None


def _membership_or_403(user, slug):
    membership = find_membership(user, slug)
    if membership is None:
        if slug:
            raise exceptions.PermissionDenied(f"You are not a member of tenant '{slug}'.")
        raise exceptions.PermissionDenied("You do not belong to any tenant yet.")
    return membership


def _session_payload(user, membership) -> dict:
    return {
        "tenant": MembershipTenantSerializer(membership).data,
        "tenants": MembershipTenantSerializer(active_memberships(user), many=True).data,
    }


class LoginSerializer(serializers.Serializer):
    username = serializers.CharField()
    password = serializers.CharField(write_only=True, trim_whitespace=False)
    tenant = serializers.CharField(required=False, allow_blank=True)

    def validate(self, attrs):
        request = self.context.get("request")
        user = authenticate(request, username=attrs["username"], password=attrs["password"])
        if user is None or not user.is_active:
            raise exceptions.AuthenticationFailed("Invalid username or password.")
        membership = _membership_or_403(user, _requested_slug(attrs, request))
        update_last_login(None, user)
        return {**issue_token_pair(user, membership), **_session_payload(user, membership)}


class TenantRefreshSerializer(serializers.Serializer):
    """Exchange the SSO refresh token for an access token scoped to one tenant."""

    refresh = serializers.CharField()
    tenant = serializers.CharField(required=False, allow_blank=True)

    def validate(self, attrs):
        request = self.context.get("request")
        try:
            refresh = RefreshToken(attrs["refresh"])
        except TokenError as exc:
            raise exceptions.AuthenticationFailed(str(exc), code="token_not_valid") from exc

        user_id = refresh.get(api_settings.USER_ID_CLAIM)
        user = get_user_model().objects.filter(pk=user_id, is_active=True).first()
        if user is None:
            raise exceptions.AuthenticationFailed("User not found or inactive.")

        membership = _membership_or_403(user, _requested_slug(attrs, request))
        return {
            "access": str(access_token_for(refresh, membership)),
            **_session_payload(user, membership),
        }


class MeSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    username = serializers.CharField()
    email = serializers.EmailField()

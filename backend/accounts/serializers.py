from django.contrib.auth import authenticate, get_user_model, password_validation
from django.contrib.auth.models import update_last_login
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from rest_framework import exceptions, serializers
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.settings import api_settings
from rest_framework_simplejwt.tokens import RefreshToken

from tenancy.models import Tenant
from tenancy.serializers import MembershipTenantSerializer
from tenancy.services import create_tenant
from tenancy.validators import validate_tenant_slug

from . import emails, locks, two_factor
from .emails import encodable, send_verification, verification_status
from .models import SessionCutoff
from .sessions import end_all_sessions, touch_session
from .tokens import (
    TwoFactorRequiredByTenant,
    access_token_for,
    active_memberships,
    blocked_by_two_factor,
    find_membership,
    issue_token_pair,
)


def issued_before_cutoff(user, token) -> bool:
    """True if "sign out everywhere" happened after ``token`` was issued.

    ``iat`` has whole-second precision, so a token from the same second as the
    cutoff is let through here; the blacklist (filled at the same moment)
    catches those that existed then.
    """
    try:
        cutoff = user.session_cutoff.not_before
    except SessionCutoff.DoesNotExist:
        return False
    issued_at = token.get("iat")
    return issued_at is None or issued_at < int(cutoff.timestamp())


def _requested_slug(attrs, request) -> str | None:
    """Tenant asked for in the body, else the one the request resolved to, else None."""
    if attrs.get("tenant"):
        return attrs["tenant"].strip().lower()
    tenant = getattr(request, "tenant", None) if request else None
    return tenant.slug if tenant else None


def _membership_or_403(user, slug):
    """The membership to issue an access token for.

    None (a tenantless session) when no tenant was asked for and the user
    belongs to none yet: they can still accept an invitation or create a
    tenant. Asking for a tenant you're not in is always 403.
    """
    membership = find_membership(user, slug)
    if membership is None and slug:
        raise exceptions.PermissionDenied(f"You are not a member of tenant '{slug}'.")
    if blocked_by_two_factor(user, membership):
        raise TwoFactorRequiredByTenant(membership.tenant)
    return membership


def _sign_in_membership(user, slug):
    """Like ``_membership_or_403``, but a tenant that asks for two-factor the user lacks
    gives a tenantless session instead of no session: they can still reach the Account
    page and turn it on (the SPA sees why from ``requires_two_factor`` in ``tenants``)."""
    try:
        return _membership_or_403(user, slug)
    except TwoFactorRequiredByTenant:
        return None


def _session_payload(user, membership) -> dict:
    return {
        "user": {
            "id": user.pk,
            "username": user.username,
            "email": user.email,
            "email_verified": verification_status(user),
            "two_factor": two_factor.is_enabled(user),
        },
        "tenant": MembershipTenantSerializer(membership).data if membership else None,
        "tenants": MembershipTenantSerializer(active_memberships(user), many=True).data,
    }


def new_session(user, membership) -> dict:
    """Fresh tokens plus the session payload, as login returns them."""
    return {**issue_token_pair(user, membership), **_session_payload(user, membership)}


def _warn_if_new_device(user, kind: str = "password_on_new_device") -> None:
    """The password (or an emailed link) was right but the code is still to come. From
    a new device that means someone has it: tell the owner now (at most once an hour)."""
    from .emails import first_in_cooldown
    from .notices import notify
    from .sessions import current_agent, is_new_device

    agent = current_agent()
    if is_new_device(user, agent) and first_in_cooldown(kind, user.pk, 3600):
        notify(user, kind, user_agent=agent)


def stored_username(typed: str) -> str:
    """The username as stored, for one typed in any case.

    Usernames are unique regardless of case (signup refuses "alice" next to
    "Alice"), and invitations, resets and mentions match them that way; signing
    in does too. Accounts from before that rule may differ only in case: then the
    name must match exactly, as typed. Folded as sign-up stored it first (NFKC:
    fullwidth letters to plain ones), which the database's UPPER doesn't do.
    """
    typed = get_user_model().normalize_username(typed)
    matches = list(
        get_user_model()
        .objects.filter(username__iexact=typed)
        .values_list("username", flat=True)[:2]
    )
    return matches[0] if len(matches) == 1 else typed


class LoginSerializer(serializers.Serializer):
    username = serializers.CharField()
    password = serializers.CharField(write_only=True, trim_whitespace=False)
    tenant = serializers.CharField(required=False, allow_blank=True)

    def validate_username(self, value: str) -> str:
        if not encodable(value):
            raise serializers.ValidationError("Enter a valid username.")
        return value

    def validate_tenant(self, value: str) -> str:
        if not encodable(value):
            raise serializers.ValidationError("Enter a valid tenant.")
        return value

    def validate(self, attrs):
        request = self.context.get("request")
        username = stored_username(attrs["username"])
        user = authenticate(request, username=username, password=attrs["password"])
        if user is None or not user.is_active:
            raise exceptions.AuthenticationFailed("Invalid username or password.")
        membership = _sign_in_membership(user, _requested_slug(attrs, request))
        if two_factor.is_enabled(user):
            # The password was right; the session waits for a code.
            slug = membership.tenant.slug if membership else None
            _warn_if_new_device(user)
            return {
                "two_factor_required": True,
                "challenge": two_factor.login_challenge(user, slug),
            }
        update_last_login(None, user)
        return {**issue_token_pair(user, membership), **_session_payload(user, membership)}


class SignInLinkRequestSerializer(serializers.Serializer):
    user = serializers.CharField(max_length=254, help_text="Username or email address.")
    tenant = serializers.CharField(
        max_length=63,
        required=False,
        allow_blank=True,
        help_text="Tenant to sign in to when the link is used; defaults to the first.",
    )


class SignInLinkLoginSerializer(serializers.Serializer):
    token = serializers.CharField(max_length=1024, help_text="From the emailed link.")
    tenant = serializers.CharField(required=False, allow_blank=True)

    def validate(self, attrs):
        request = self.context.get("request")
        with transaction.atomic():  # Holds the user row's lock until last_login changes.
            user, link_tenant = emails.read_sign_in_link(attrs["token"])
            # The link's tenant is whatever its requester typed: one this user isn't
            # in would make the link useless (403), so it then falls back to the default.
            if not attrs.get("tenant") and link_tenant and find_membership(user, link_tenant):
                attrs["tenant"] = link_tenant
            membership = _sign_in_membership(user, _requested_slug(attrs, request))
            if two_factor.is_enabled(user):
                # The link proves the inbox, not the second factor: a code is still
                # needed, and the link stays usable until that sign-in finishes. From
                # a new device that means someone has the inbox: tell the owner.
                slug = membership.tenant.slug if membership else None
                _warn_if_new_device(user, "sign_in_link_on_new_device")
                return {
                    "two_factor_required": True,
                    "challenge": two_factor.login_challenge(user, slug),
                }
            update_last_login(None, user)
            return {**issue_token_pair(user, membership), **_session_payload(user, membership)}


class TwoFactorLoginSerializer(serializers.Serializer):
    challenge = serializers.CharField(max_length=1024)
    code = serializers.CharField(
        max_length=32, help_text="From the authenticator app, or a recovery code."
    )

    def validate(self, attrs):
        user, slug = two_factor.read_challenge(attrs["challenge"])
        # The tenant first: a refusal there mustn't use up the code (a recovery
        # code is gone for good once used).
        membership = _membership_or_403(user, slug)
        kind = two_factor.check_code(user, attrs["code"])
        update_last_login(None, user)
        session = {**issue_token_pair(user, membership), **_session_payload(user, membership)}
        if kind == "recovery":
            session["recovery_codes_left"] = two_factor.recovery_codes_left(user)
        return session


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
        user = (
            get_user_model()
            .objects.filter(pk=user_id, is_active=True)
            .select_related("session_cutoff")
            .first()
        )
        if user is None:
            raise exceptions.AuthenticationFailed("User not found or inactive.")
        if issued_before_cutoff(user, refresh):
            raise exceptions.AuthenticationFailed(
                "This session was signed out. Sign in again.", code="token_not_valid"
            )

        slug = _requested_slug(attrs, request)
        # Naming a tenant that asks for two-factor is refused (switching in); a refresh
        # that names none, on that tenant's subdomain say, carries on without a tenant,
        # so the Account page keeps working.
        if attrs.get("tenant"):
            membership = _membership_or_403(user, slug)
        else:
            membership = _sign_in_membership(user, slug)
        touch_session(refresh[api_settings.JTI_CLAIM])
        return {
            "access": str(access_token_for(refresh, membership)),
            **_session_payload(user, membership),
        }


class SignupSerializer(serializers.Serializer):
    """Create a user and their first tenant in one step; the user becomes its owner.

    With ``invite_token`` (someone arriving from an invite link) no tenant is made:
    the account starts tenantless and joins on the Join page, where the link's
    rules (email domain, seats) are checked against the new account."""

    username = serializers.CharField(max_length=150)
    email = serializers.EmailField(max_length=254)  # The column's length.
    password = serializers.CharField(write_only=True, trim_whitespace=False)
    tenant_slug = serializers.CharField(
        max_length=50, validators=[validate_tenant_slug], required=False
    )
    tenant_name = serializers.CharField(max_length=120, required=False)
    invite_token = serializers.CharField(max_length=64, required=False, write_only=True)

    def validate_username(self, value: str) -> str:
        user_model = get_user_model()
        # As create_user() will store it (NFKC): fullwidth "\uff22\uff2f\uff22" is "BOB", so
        # the check below must see "BOB" to find "bob".
        value = user_model.normalize_username(value)
        longest = user_model._meta.get_field(user_model.USERNAME_FIELD).max_length
        if len(value) > longest:  # NFKC can lengthen it ("\ufb03" is "ffi").
            raise serializers.ValidationError(f"Usernames can be at most {longest} characters.")
        user_model.username_validator(value)
        if "@" in value:
            # Invitations treat "@" as "this is an email address"; a username that
            # looks like someone else's address could otherwise catch their invites.
            raise serializers.ValidationError("Usernames can't contain '@'.")
        if user_model.objects.filter(username__iexact=value).exists():
            raise serializers.ValidationError("This username is taken.")
        return value

    def validate_email(self, value: str) -> str:
        value = get_user_model().objects.normalize_email(value)
        if get_user_model().objects.filter(email__iexact=value).exists():
            raise serializers.ValidationError("An account with this email already exists.")
        return value

    def validate_tenant_slug(self, value: str) -> str:
        if Tenant.objects.filter(slug=value).exists():
            raise serializers.ValidationError("This tenant slug is taken.")
        return value

    def validate_invite_token(self, value: str) -> str:
        from tenancy import invite_links

        try:
            invite_links.find(value)
        except exceptions.NotFound as exc:
            raise serializers.ValidationError(invite_links.GONE) from exc
        return value

    def validate(self, attrs):
        if "invite_token" not in attrs:
            missing = {
                field: ["This field is required."]
                for field in ("tenant_slug", "tenant_name")
                if not attrs.get(field)
            }
            if missing:
                raise serializers.ValidationError(missing)
        user = get_user_model()(username=attrs["username"], email=attrs["email"])
        try:
            password_validation.validate_password(attrs["password"], user)
        except DjangoValidationError as exc:
            raise serializers.ValidationError({"password": list(exc.messages)}) from exc
        return attrs

    def save(self) -> dict:
        data = self.validated_data
        try:
            with transaction.atomic():
                # Checked again under the names' locks: a sign-up at the same time
                # with the same email, or the same username in another case,
                # passed the checks above too.
                users = get_user_model().objects
                locks.hold("username", data["username"])
                locks.hold("email", data["email"])
                if users.filter(username__iexact=data["username"]).exists():
                    raise serializers.ValidationError({"username": ["This username is taken."]})
                if users.filter(email__iexact=data["email"]).exists():
                    raise serializers.ValidationError(
                        {"email": ["An account with this email already exists."]}
                    )
                user = get_user_model().objects.create_user(
                    username=data["username"], email=data["email"], password=data["password"]
                )
                membership = (
                    None
                    if "invite_token" in data
                    else create_tenant(user, slug=data["tenant_slug"], name=data["tenant_name"])
                )
                send_verification(user)
        except IntegrityError as exc:
            # Lost a race with a concurrent sign-up for the same username or slug.
            raise serializers.ValidationError(
                {"detail": "That username or tenant was just taken. Try another."}
            ) from exc
        update_last_login(None, user)
        return {**issue_token_pair(user, membership), **_session_payload(user, membership)}


class PasswordSerializer(serializers.Serializer):
    password = serializers.CharField(write_only=True, trim_whitespace=False)


class SessionSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    created_at = serializers.DateTimeField()
    expires_at = serializers.DateTimeField()
    last_used_at = serializers.DateTimeField(allow_null=True)
    user_agent = serializers.CharField(allow_blank=True)
    ip_address = serializers.CharField(allow_null=True)
    current = serializers.BooleanField(help_text="The session this request comes from.")

    @staticmethod
    def row(token, current_jti):
        detail = getattr(token, "detail", None)
        return {
            "id": token.pk,
            "created_at": token.created_at,
            "expires_at": token.expires_at,
            "last_used_at": detail.last_used_at if detail else None,
            "user_agent": detail.user_agent if detail else "",
            "ip_address": detail.ip_address if detail else None,
            "current": token.jti == current_jti,
        }


class EndSessionsResponseSerializer(serializers.Serializer):
    ended = serializers.IntegerField()


class LogoutSerializer(serializers.Serializer):
    """Revoke the SSO refresh token (and, optionally, every other one of the user's).

    Follows RFC 7009: a token that is already invalid, expired or revoked is not
    an error, because the client's goal (that token no longer works) holds.
    Access tokens are not revoked; they expire on their own within minutes.
    """

    refresh = serializers.CharField()
    everywhere = serializers.BooleanField(default=False)

    def save(self) -> int:
        try:
            refresh = RefreshToken(self.validated_data["refresh"])
        except TokenError:
            return 0
        if not self.validated_data["everywhere"]:
            refresh.blacklist()
            return 1
        user_id = refresh.get(api_settings.USER_ID_CLAIM)
        user = get_user_model().objects.filter(pk=user_id).select_related("session_cutoff").first()
        if user is None:
            return 0  # Deleted user: nothing left to sign out (RFC 7009: still a success).
        if issued_before_cutoff(user, refresh):
            # Already cut off by an earlier "sign out everywhere": it may not end
            # the sessions opened since (nor revoke the API keys that goes with).
            return 0
        return end_all_sessions(user_id)


class MeSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    username = serializers.CharField()
    email = serializers.EmailField()
    email_verified = serializers.SerializerMethodField()
    two_factor = serializers.SerializerMethodField()

    def get_email_verified(self, user) -> bool | None:
        return verification_status(user)

    def get_two_factor(self, user) -> bool:
        return two_factor.is_enabled(user)


class PasswordResetRequestSerializer(serializers.Serializer):
    user = serializers.CharField(max_length=254, help_text="Username or email address.")


class PasswordResetConfirmSerializer(serializers.Serializer):
    uid = serializers.CharField(max_length=64)
    token = serializers.CharField(max_length=128)
    password = serializers.CharField(write_only=True, trim_whitespace=False)


class VerifyEmailSerializer(serializers.Serializer):
    token = serializers.CharField(max_length=512)


class UnsubscribeSerializer(serializers.Serializer):
    token = serializers.CharField(
        max_length=512,
        required=False,
        help_text="From the link in the mail. A mail app's one-click POST puts it in the URL.",
    )


class UnsubscribedSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(
        choices=["mentions", "due_reminders"], help_text="The kind turned off."
    )


class ChangePasswordSerializer(serializers.Serializer):
    current_password = serializers.CharField(write_only=True, trim_whitespace=False)
    new_password = serializers.CharField(write_only=True, trim_whitespace=False)
    code = serializers.CharField(
        max_length=32, required=False, allow_blank=True, help_text="Needed when two-factor is on."
    )


def _code_field():
    return serializers.CharField(
        max_length=32, required=False, allow_blank=True, help_text="Needed when two-factor is on."
    )


class ChangeEmailSerializer(serializers.Serializer):
    password = serializers.CharField(write_only=True, trim_whitespace=False)
    email = serializers.EmailField(max_length=254)
    code = _code_field()


class DeleteAccountSerializer(serializers.Serializer):
    password = serializers.CharField(write_only=True, trim_whitespace=False)
    code = _code_field()


class DeleteAccountResponseSerializer(serializers.Serializer):
    closed_tenants = serializers.ListField(
        child=serializers.CharField(), help_text="Tenants closed because you were alone in them."
    )


class ConfirmEmailChangeSerializer(serializers.Serializer):
    # Carries both addresses, so it is longer than a verification token.
    token = serializers.CharField(max_length=2048)


class ResendVerificationResponseSerializer(serializers.Serializer):
    sent = serializers.BooleanField()
    email_verified = serializers.BooleanField(allow_null=True)


# --- Response shapes (used for the OpenAPI schema) ---------------------------


class SessionUserSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    username = serializers.CharField()
    email = serializers.CharField(allow_blank=True)
    email_verified = serializers.BooleanField(
        allow_null=True, help_text="null when the account has no email address."
    )
    two_factor = serializers.BooleanField(help_text="Two-factor sign-in is on.")


class SessionResponseSerializer(serializers.Serializer):
    access = serializers.CharField(help_text="Access token for `tenant` (short-lived).")
    user = SessionUserSerializer()
    tenant = MembershipTenantSerializer(
        allow_null=True,
        help_text="The tenant this access token is for; null if the user is in none yet.",
    )
    tenants = MembershipTenantSerializer(many=True, help_text="Every tenant the user is in.")


class LoginResponseSerializer(SessionResponseSerializer):
    refresh = serializers.CharField(help_text="SSO refresh token, valid for every tenant.")


class TwoFactorChallengeSerializer(serializers.Serializer):
    two_factor_required = serializers.BooleanField()
    challenge = serializers.CharField(
        help_text="Send it to /auth/login/2fa/ with a code, within 5 minutes."
    )


class TwoFactorLoginResponseSerializer(LoginResponseSerializer):
    recovery_codes_left = serializers.IntegerField(
        required=False, help_text="Only when a recovery code was used."
    )


class TwoFactorSetupSerializer(serializers.Serializer):
    password = serializers.CharField(write_only=True, trim_whitespace=False)


class TwoFactorSetupResponseSerializer(serializers.Serializer):
    secret = serializers.CharField(help_text="Base32 key to type into the authenticator app.")
    otpauth_uri = serializers.CharField(help_text="The same key as an otpauth:// URI (QR code).")


class TwoFactorCodeSerializer(serializers.Serializer):
    code = serializers.CharField(max_length=32)


class TwoFactorConfirmSerializer(TwoFactorCodeSerializer):
    pass


class TwoFactorDisableSerializer(serializers.Serializer):
    password = serializers.CharField(write_only=True, trim_whitespace=False)
    code = serializers.CharField(max_length=32)


class RecoveryCodesResponseSerializer(serializers.Serializer):
    recovery_codes = serializers.ListField(child=serializers.CharField())


class TwoFactorStatusSerializer(serializers.Serializer):
    enabled = serializers.BooleanField()
    recovery_codes_left = serializers.IntegerField()


class MeResponseSerializer(serializers.Serializer):
    user = MeSerializer()
    tenant = MembershipTenantSerializer()
    tenants = MembershipTenantSerializer(many=True)


class EmailPreferencesSerializer(serializers.Serializer):
    mentions = serializers.BooleanField(help_text="Mail me when someone @mentions me in a comment.")
    due_reminders = serializers.BooleanField(
        help_text="Mail me in the morning about my projects due today or tomorrow."
    )

from collections.abc import Mapping

from django.conf import settings
from django.contrib.auth import password_validation
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from drf_spectacular.utils import (
    OpenApiParameter,
    OpenApiResponse,
    PolymorphicProxySerializer,
    extend_schema,
)
from rest_framework import status
from rest_framework.exceptions import (
    APIException,
    AuthenticationFailed,
    NotFound,
    Throttled,
    ValidationError,
)
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from tenancy.export import attachment, export_account
from tenancy.lifecycle import delete_account
from tenancy.permissions import IsTenantMember
from tenancy.serializers import MembershipTenantSerializer

from . import emails, sessions, two_factor
from .notices import notify
from .serializers import (
    ChangeEmailSerializer,
    ChangePasswordSerializer,
    ConfirmEmailChangeSerializer,
    DeleteAccountResponseSerializer,
    DeleteAccountSerializer,
    EmailPreferencesSerializer,
    EndSessionsResponseSerializer,
    LoginResponseSerializer,
    LoginSerializer,
    LogoutSerializer,
    MeResponseSerializer,
    MeSerializer,
    PasswordResetConfirmSerializer,
    PasswordResetRequestSerializer,
    PasswordSerializer,
    RecoveryCodesResponseSerializer,
    ResendVerificationResponseSerializer,
    SessionResponseSerializer,
    SessionSerializer,
    SignInLinkLoginSerializer,
    SignInLinkRequestSerializer,
    SignupSerializer,
    TenantRefreshSerializer,
    TwoFactorChallengeSerializer,
    TwoFactorConfirmSerializer,
    TwoFactorDisableSerializer,
    TwoFactorLoginResponseSerializer,
    TwoFactorLoginSerializer,
    TwoFactorSetupResponseSerializer,
    TwoFactorSetupSerializer,
    TwoFactorStatusSerializer,
    UnsubscribedSerializer,
    UnsubscribeSerializer,
    VerifyEmailSerializer,
    new_session,
)
from .sessions import end_all_sessions
from .throttles import (
    AuthIPThrottle,
    AuthRefreshThrottle,
    FailedLoginLimit,
    UnsubscribeIPThrottle,
    confirm_password,
)
from .tokens import SESSION_CLAIM, active_memberships


class Conflict(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_code = "conflict"


class PublicAuthView(APIView):
    """Token endpoints: no authentication, but failed credentials still answer 401."""

    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [AuthRefreshThrottle]

    def get_authenticate_header(self, request):
        return 'Bearer realm="api"'


class LoginView(PublicAuthView):
    """Username/password -> SSO refresh token + access token for one tenant."""

    throttle_classes = [AuthIPThrottle]

    @extend_schema(
        tags=["auth"],
        request=LoginSerializer,
        responses={
            200: PolymorphicProxySerializer(
                component_name="LoginResult",
                serializers=[LoginResponseSerializer, TwoFactorChallengeSerializer],
                resource_type_field_name=None,
            ),
            401: OpenApiResponse(description="Wrong username or password."),
            403: OpenApiResponse(description="Not a member of the requested tenant."),
            429: OpenApiResponse(description="Too many attempts; see Retry-After."),
        },
    )
    def post(self, request):
        username = request.data.get("username") if hasattr(request.data, "get") else None
        from .serializers import encodable, stored_username

        if (
            isinstance(username, str)
            and username.strip()
            and "\x00" not in username
            and encodable(username)
        ):
            # One budget per account, however its name is spelt (sign-in ignores
            # case), trimmed as the serializer trims it. A NUL is refused there (400);
            # the database would refuse to compare it, as it would a lone surrogate.
            username = stored_username(username.strip())
        limit = FailedLoginLimit(username)
        if not limit.reserve():
            raise Throttled(wait=limit.wait())
        serializer = LoginSerializer(data=request.data, context={"request": request})
        try:
            serializer.is_valid(raise_exception=True)
        except AuthenticationFailed:
            raise  # Wrong credentials: the reserved attempt stays counted.
        except BaseException:
            limit.release()  # Anything else (403, 400, a crash) isn't a password guess.
            raise
        limit.release()
        return Response(serializer.validated_data)


class TwoFactorLoginView(PublicAuthView):
    """Second step of signing in with two-factor on: the challenge plus a code."""

    throttle_classes = [AuthIPThrottle]

    @extend_schema(
        tags=["auth"],
        request=TwoFactorLoginSerializer,
        responses={
            200: TwoFactorLoginResponseSerializer,
            400: OpenApiResponse(description="Wrong code."),
            401: OpenApiResponse(description="The challenge expired or the password changed."),
            429: OpenApiResponse(description="Too many wrong codes; see Retry-After."),
        },
    )
    def post(self, request):
        serializer = TwoFactorLoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return Response(serializer.validated_data)


class SignInLinkRequestView(PublicAuthView):
    """Email a one-time sign-in link. The answer is the same whether or not an account matches."""

    throttle_classes = [AuthIPThrottle]

    @extend_schema(
        tags=["auth"],
        request=SignInLinkRequestSerializer,
        responses={
            202: None,
            429: OpenApiResponse(description="Too many requests; see Retry-After."),
        },
    )
    def post(self, request):
        serializer = SignInLinkRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        emails.request_sign_in_link(data["user"], data.get("tenant", "").strip().lower() or None)
        return Response(status=status.HTTP_202_ACCEPTED)


class SignInLinkLoginView(PublicAuthView):
    """Sign in with the token from an emailed link. Two-factor still asks for a code."""

    throttle_classes = [AuthIPThrottle]

    @extend_schema(
        tags=["auth"],
        request=SignInLinkLoginSerializer,
        responses={
            200: PolymorphicProxySerializer(
                component_name="SignInLinkResult",
                serializers=[LoginResponseSerializer, TwoFactorChallengeSerializer],
                resource_type_field_name=None,
            ),
            401: OpenApiResponse(description="The link is invalid, used or expired."),
            403: OpenApiResponse(description="Not a member of the requested tenant."),
            429: OpenApiResponse(description="Too many attempts; see Retry-After."),
        },
    )
    def post(self, request):
        serializer = SignInLinkLoginSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        return Response(serializer.validated_data)


class SignupView(PublicAuthView):
    """Self-service sign-up: a new user plus their first tenant, already signed in."""

    throttle_classes = [AuthIPThrottle]

    @extend_schema(
        tags=["auth"],
        request=SignupSerializer,
        responses={
            201: LoginResponseSerializer,
            400: OpenApiResponse(description="Validation errors, by field."),
            404: OpenApiResponse(description="Sign-up is disabled (SIGNUP_ENABLED=0)."),
        },
    )
    def post(self, request):
        if not settings.SIGNUP_ENABLED:
            raise NotFound("Sign-up is disabled.")
        serializer = SignupSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        return Response(serializer.save(), status=status.HTTP_201_CREATED)


class RefreshView(PublicAuthView):
    """Refresh token (+ optional tenant) -> access token. Also how the SPA switches tenant."""

    @extend_schema(
        tags=["auth"],
        request=TenantRefreshSerializer,
        responses={
            200: SessionResponseSerializer,
            401: OpenApiResponse(description="Refresh token invalid, expired or revoked."),
            403: OpenApiResponse(description="Not a member of the requested tenant."),
        },
    )
    def post(self, request):
        serializer = TenantRefreshSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        return Response(serializer.validated_data)


class LogoutView(PublicAuthView):
    """Revoke the refresh token; ``everywhere: true`` signs out every session of the user."""

    @extend_schema(tags=["auth"], request=LogoutSerializer, responses={204: None})
    def post(self, request):
        serializer = LogoutSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(status=status.HTTP_204_NO_CONTENT)


class PasswordResetRequestView(PublicAuthView):
    """Email a password-reset link. The answer is the same whether or not an account matches."""

    throttle_classes = [AuthIPThrottle]

    @extend_schema(tags=["auth"], request=PasswordResetRequestSerializer, responses={202: None})
    def post(self, request):
        serializer = PasswordResetRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        emails.request_password_reset(serializer.validated_data["user"])
        return Response(status=status.HTTP_202_ACCEPTED)


class PasswordResetConfirmView(PublicAuthView):
    """Set a new password from a reset link. Signs the user out on every device."""

    throttle_classes = [AuthIPThrottle]

    @extend_schema(
        tags=["auth"],
        request=PasswordResetConfirmSerializer,
        responses={
            204: None,
            400: OpenApiResponse(description="Bad or expired link, or a weak password."),
        },
    )
    def post(self, request):
        serializer = PasswordResetConfirmSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        emails.reset_password(**serializer.validated_data)
        return Response(status=status.HTTP_204_NO_CONTENT)


class VerifyEmailView(PublicAuthView):
    """Confirm an email address from the link in the verification mail."""

    throttle_classes = [AuthIPThrottle]

    @extend_schema(
        tags=["auth"],
        request=VerifyEmailSerializer,
        responses={
            204: None,
            400: OpenApiResponse(description="Bad or expired link."),
        },
    )
    def post(self, request):
        serializer = VerifyEmailSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        emails.verify(serializer.validated_data["token"])
        return Response(status=status.HTTP_204_NO_CONTENT)


class UnsubscribeView(PublicAuthView):
    """Turn off one kind of optional mail from the link in it, without signing in.

    The token comes in the JSON body (the SPA's unsubscribe page) or in the URL:
    mail apps send RFC 8058's one-click POST, a form body
    ``List-Unsubscribe=One-Click``, to the List-Unsubscribe address. A GET does
    nothing, so link scanners can't unsubscribe anyone.
    """

    throttle_classes = [UnsubscribeIPThrottle]
    # RFC 8058 lets the one-click POST be multipart too (its own example is).
    parser_classes = [JSONParser, FormParser, MultiPartParser]

    @extend_schema(
        tags=["auth"],
        request=UnsubscribeSerializer,
        parameters=[OpenApiParameter("token", str, description="Instead of the body (one-click).")],
        responses={
            200: UnsubscribedSerializer,
            400: OpenApiResponse(description="Bad link."),
        },
    )
    def post(self, request):
        body = request.data if isinstance(request.data, Mapping) else {}
        data = body if "token" in body else request.query_params
        serializer = UnsubscribeSerializer(data={"token": data.get("token", "")})
        serializer.is_valid(raise_exception=True)
        if not serializer.validated_data.get("token"):
            raise ValidationError({"token": "This unsubscribe link is not valid."})
        kind = emails.unsubscribe(serializer.validated_data["token"])
        return Response(UnsubscribedSerializer({"kind": kind}).data)


class ResendVerificationView(APIView):
    """Send the verification mail again (at most once a minute)."""

    permission_classes = [IsAuthenticated]
    allow_without_tenant = True
    allow_api_keys = False  # A key is for data in one tenant, never the account.

    @extend_schema(
        tags=["auth"],
        request=None,
        responses={
            200: ResendVerificationResponseSerializer,
            429: OpenApiResponse(description="Sent less than a minute ago."),
        },
    )
    def post(self, request):
        user = request.user
        if not user.email or emails.is_verified(user):
            return Response({"sent": False, "email_verified": emails.verification_status(user)})
        try:
            emails.send_verification(user)
        except emails.Cooldown as exc:
            raise Throttled(wait=emails.MAIL_COOLDOWN) from exc
        return Response({"sent": True, "email_verified": False})


class AccountView(APIView):
    """Base for "my account" endpoints: any signed-in user, with or without a tenant."""

    permission_classes = [IsAuthenticated]
    allow_without_tenant = True

    def check_password(self, user, password: str, field: str) -> None:
        confirm_password(user, password, field)


class EmailPreferencesView(AccountView):
    """Which optional mails I get. Security notices and links I ask for always come."""

    allow_api_keys = False

    def _prefs(self, user):
        from .models import EmailPreferences

        return EmailPreferences.objects.filter(user=user).first() or EmailPreferences(user=user)

    @extend_schema(tags=["account"], responses=EmailPreferencesSerializer)
    def get(self, request):
        return Response(EmailPreferencesSerializer(self._prefs(request.user)).data)

    @extend_schema(
        tags=["account"], request=EmailPreferencesSerializer, responses=EmailPreferencesSerializer
    )
    def patch(self, request):
        serializer = EmailPreferencesSerializer(data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        from .models import EmailPreferences

        # Only the fields sent are written: the page saves each box on its own, and
        # two at once must not write back each other's old value (or both insert).
        with transaction.atomic():
            EmailPreferences.objects.get_or_create(user=request.user)
            if serializer.validated_data:
                EmailPreferences.objects.filter(user=request.user).update(
                    **serializer.validated_data
                )
        return Response(EmailPreferencesSerializer(self._prefs(request.user)).data)


class ChangePasswordView(AccountView):
    """Change the password. Every other device is signed out; this one gets new tokens."""

    @extend_schema(
        tags=["account"],
        request=ChangePasswordSerializer,
        responses={
            200: LoginResponseSerializer,
            400: OpenApiResponse(description="Wrong current password, or a weak new one."),
            429: OpenApiResponse(description="Too many wrong passwords; see Retry-After."),
        },
    )
    def post(self, request):
        serializer = ChangePasswordSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = request.user
        self.check_password(user, serializer.validated_data["current_password"], "current_password")
        new_password = serializer.validated_data["new_password"]
        try:
            password_validation.validate_password(new_password, user)
        except DjangoValidationError as exc:
            raise ValidationError({"new_password": list(exc.messages)}) from exc
        with transaction.atomic():
            # A stolen session plus the password must not lock the owner out of both.
            # In the transaction: a code (a recovery code above all) is only used up
            # if the change goes through.
            two_factor.require_code_if_enabled(user, serializer.validated_data.get("code"))
            user.set_password(new_password)
            user.save(update_fields=["password"])
            end_all_sessions(user.pk)
            notify(user, "password_changed")
        return Response(new_session(user, getattr(request, "membership", None)))


class ChangeEmailView(AccountView):
    """Ask to change the email address. It changes when the new address confirms."""

    @extend_schema(
        tags=["account"],
        request=ChangeEmailSerializer,
        responses={
            202: None,
            400: OpenApiResponse(description="Wrong password, or the same address."),
            429: OpenApiResponse(description="Asked less than a minute ago."),
        },
    )
    def post(self, request):
        serializer = ChangeEmailSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        self.check_password(request.user, serializer.validated_data["password"], "password")
        try:
            # One transaction: a refused change (same address, taken, too soon)
            # doesn't use up the code.
            with transaction.atomic():
                two_factor.require_code_if_enabled(
                    request.user, serializer.validated_data.get("code")
                )
                emails.request_email_change(request.user, serializer.validated_data["email"])
        except emails.Cooldown as exc:
            raise Throttled(wait=emails.MAIL_COOLDOWN) from exc
        return Response(status=status.HTTP_202_ACCEPTED)


class ConfirmEmailChangeView(PublicAuthView):
    """Switch to the new address, from the link sent to it."""

    throttle_classes = [AuthIPThrottle]

    @extend_schema(
        tags=["account"],
        request=ConfirmEmailChangeSerializer,
        responses={204: None, 400: OpenApiResponse(description="Bad or expired link.")},
    )
    def post(self, request):
        serializer = ConfirmEmailChangeSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        emails.confirm_email_change(serializer.validated_data["token"])
        return Response(status=status.HTTP_204_NO_CONTENT)


class DeleteAccountView(AccountView):
    """Delete the account. Tenants where the user is the only member are closed too."""

    @extend_schema(
        tags=["account"],
        request=DeleteAccountSerializer,
        responses={
            200: DeleteAccountResponseSerializer,
            400: OpenApiResponse(
                description="Wrong password, or the only owner of a tenant with other "
                "members (code: sole_owner)."
            ),
        },
    )
    def post(self, request):
        serializer = DeleteAccountSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        self.check_password(request.user, serializer.validated_data["password"], "password")
        with transaction.atomic():  # Refused (sole owner, say): the code isn't used up.
            two_factor.require_code_if_enabled(request.user, serializer.validated_data.get("code"))
            closed = delete_account(request.user)
        return Response({"closed_tenants": closed})


class ExportAccountView(AccountView):
    """Download what the app holds about you, across every tenant, as JSON."""

    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "export"

    @extend_schema(
        tags=["account"],
        responses={
            200: OpenApiResponse(
                description="A `tenantkit.account-export` JSON document: profile, "
                "memberships, invitations sent, projects owned and your activity."
            )
        },
    )
    def get(self, request):
        return attachment(export_account(request.user), f"{request.user.get_username()}-data")


class TwoFactorStatusView(AccountView):
    @extend_schema(tags=["account"], responses={200: TwoFactorStatusSerializer})
    def get(self, request):
        return Response(
            {
                "enabled": two_factor.is_enabled(request.user),
                "recovery_codes_left": two_factor.recovery_codes_left(request.user),
            }
        )


class TwoFactorSetupView(AccountView):
    """Start setting up an authenticator app. Nothing changes until it is confirmed."""

    @extend_schema(
        tags=["account"],
        request=TwoFactorSetupSerializer,
        responses={
            200: TwoFactorSetupResponseSerializer,
            400: OpenApiResponse(description="Wrong password, or two-factor is already on."),
        },
    )
    def post(self, request):
        serializer = TwoFactorSetupSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        self.check_password(request.user, serializer.validated_data["password"], "password")
        return Response(two_factor.begin_setup(request.user))


class TwoFactorConfirmView(AccountView):
    """Turn two-factor on with a first code. Other devices are signed out."""

    @extend_schema(
        tags=["account"],
        request=TwoFactorConfirmSerializer,
        responses={
            200: OpenApiResponse(
                description="`recovery_codes` (shown once) plus a new session for this device."
            ),
            400: OpenApiResponse(description="Wrong code, or no setup started."),
        },
    )
    def post(self, request):
        serializer = TwoFactorConfirmSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = request.user
        limit = two_factor.TwoFactorFailureLimit(user.get_username())
        if not limit.reserve():
            raise Throttled(wait=limit.wait())
        try:
            with transaction.atomic():
                codes = two_factor.confirm_setup(user, serializer.validated_data["code"])
                # A session someone else opened before must not outlive the switch.
                end_all_sessions(user.pk)
                notify(user, "two_factor_enabled")
        except ValidationError as exc:
            if "code" not in exc.detail:
                limit.release()  # Not a guess (no setup started).
            raise
        limit.release()
        session = new_session(user, getattr(request, "membership", None))
        return Response({"recovery_codes": codes, **session})


class TwoFactorDisableView(AccountView):
    """Turn two-factor off. Needs the password and a code (or a recovery code)."""

    @extend_schema(
        tags=["account"],
        request=TwoFactorDisableSerializer,
        responses={204: None, 400: OpenApiResponse(description="Wrong password or code.")},
    )
    def post(self, request):
        serializer = TwoFactorDisableSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = request.user
        self.check_password(user, serializer.validated_data["password"], "password")
        # Together: a recovery code is used up only if two-factor really goes off.
        with transaction.atomic():
            two_factor.check_code(user, serializer.validated_data["code"])
            two_factor.disable(user)
        notify(user, "two_factor_disabled")
        return Response(status=status.HTTP_204_NO_CONTENT)


class RecoveryCodesView(AccountView):
    """Replace the recovery codes (the old ones stop working)."""

    @extend_schema(
        tags=["account"],
        request=TwoFactorDisableSerializer,
        responses={
            200: RecoveryCodesResponseSerializer,
            400: OpenApiResponse(description="Wrong password or code, or two-factor is off."),
        },
    )
    def post(self, request):
        serializer = TwoFactorDisableSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = request.user
        self.check_password(user, serializer.validated_data["password"], "password")
        if not two_factor.is_enabled(user):
            raise ValidationError({"detail": "Two-factor sign-in is off."})
        # Together: a recovery code is used up only if the new ones are made.
        with transaction.atomic():
            two_factor.check_code(user, serializer.validated_data["code"])
            codes = two_factor.new_recovery_codes(user)
        notify(user, "recovery_codes")
        return Response({"recovery_codes": codes})


def _current_jti(request):
    token = getattr(request, "auth", None)
    return token.get(SESSION_CLAIM) if token is not None else None


class SessionListView(AccountView):
    """Where you are signed in: one row per session (refresh token)."""

    @extend_schema(tags=["account"], responses={200: SessionSerializer(many=True)})
    def get(self, request):
        current = _current_jti(request)
        rows = [SessionSerializer.row(t, current) for t in sessions.live_sessions(request.user)]
        return Response(SessionSerializer(rows, many=True).data)


class SessionDetailView(AccountView):
    @extend_schema(
        tags=["account"],
        request=PasswordSerializer,
        responses={
            204: None,
            400: OpenApiResponse(description="Wrong password."),
            404: OpenApiResponse(description="No such session of yours."),
        },
    )
    def delete(self, request, session_id: int):
        """Sign that session out (needs the password). Its access tokens expire within
        minutes."""
        self._confirm(request)
        if not sessions.end_session(request.user, session_id):
            raise NotFound("No such session.")
        return Response(status=status.HTTP_204_NO_CONTENT)

    def _confirm(self, request):
        # A leaked access token alone must not be able to sign the owner out.
        serializer = PasswordSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        self.check_password(request.user, serializer.validated_data["password"], "password")


class EndOtherSessionsView(SessionDetailView):
    # Only POST: the DELETE it would inherit wants a session id this URL lacks.
    http_method_names = ["post", "options"]

    @extend_schema(
        tags=["account"],
        request=PasswordSerializer,
        responses={
            200: EndSessionsResponseSerializer,
            400: OpenApiResponse(description="Wrong password."),
            409: OpenApiResponse(description="This token names no session; refresh first."),
        },
    )
    def post(self, request):
        """Sign out every session except this one (needs the password)."""
        self._confirm(request)
        current = _current_jti(request)
        if not current:
            # An access token from before sessions were tracked: we can't tell which
            # session to keep, and ending all of them would sign this device out too.
            raise Conflict("Reload the page and try again.")
        return Response({"ended": sessions.end_other_sessions(request.user, current)})


class MeView(APIView):
    permission_classes = [IsTenantMember]

    @extend_schema(tags=["auth"], responses=MeResponseSerializer)
    def get(self, request):
        return Response(
            {
                "user": MeSerializer(request.user).data,
                "tenant": MembershipTenantSerializer(request.membership).data,
                "tenants": MembershipTenantSerializer(
                    active_memberships(request.user), many=True
                ).data,
            }
        )

from django.conf import settings
from django.db import models
from rest_framework_simplejwt.token_blacklist.models import OutstandingToken


class SessionCutoff(models.Model):
    """Refresh tokens issued before ``not_before`` are refused ("sign out everywhere").

    The token blacklist only knows tokens it has a row for. This cutoff also
    covers tokens minted before the blacklist existed, or whose rows were lost,
    because it is checked against the token's own ``iat`` claim.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        primary_key=True,
        related_name="session_cutoff",
    )
    not_before = models.DateTimeField()

    def __str__(self) -> str:
        return f"{self.user} sessions before {self.not_before:%Y-%m-%d %H:%M:%S}"


class VerifiedEmail(models.Model):
    """The address a user has proved they can read mail at.

    Kept apart from ``User.email`` so the standard user model stays as it is.
    It records which address was verified: if ``User.email`` changes, the user
    is unverified again until they confirm the new one. Anything that trusts
    an email address (invitations by email) must use this, never ``User.email``.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        primary_key=True,
        related_name="verified_email",
    )
    email = models.EmailField()
    verified_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return f"{self.user} verified {self.email}"


class TwoFactor(models.Model):
    """A user's authenticator app (TOTP, RFC 6238).

    The row exists from setup; two-factor sign-in is on once ``confirmed_at``
    is set, which needs a code from the app, so a mistyped key can't lock the
    user out. ``last_step`` is the newest 30-second step a code was accepted
    for: a code is never accepted twice, so one seen over a shoulder or in a
    log is useless.

    The secret is stored as is, because checking a code needs it. Anyone who
    can read this table can mint codes; keep database backups as private as
    the password hashes (which an attacker would need as well).
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        primary_key=True,
        related_name="two_factor",
    )
    secret = models.CharField(max_length=64)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    last_step = models.BigIntegerField(default=0)

    def __str__(self) -> str:
        state = "on" if self.confirmed_at else "being set up"
        return f"Two-factor sign-in for {self.user}: {state}"


class RecoveryCode(models.Model):
    """A one-time code for signing in without the authenticator app. Only a
    hash is kept; the user sees the codes once, when they are made."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="recovery_codes"
    )
    code_hash = models.CharField(max_length=64)
    used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "code_hash"], name="unique_recovery_code")
        ]

    def __str__(self) -> str:
        return f"Recovery code for {self.user}{' (used)' if self.used_at else ''}"


class SessionDetail(models.Model):
    """Where a sign-in came from, so the user can tell their sessions apart.

    One per refresh token (refresh tokens don't rotate, so a token is a
    session). Deleted with the token when ``flushexpiredtokens`` clears it.
    """

    token = models.OneToOneField(
        OutstandingToken, on_delete=models.CASCADE, primary_key=True, related_name="detail"
    )
    user_agent = models.CharField(max_length=300, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    last_used_at = models.DateTimeField()

    def __str__(self) -> str:
        return f"Session {self.token_id} from {self.ip_address or 'unknown address'}"


class KnownDevice(models.Model):
    """Browser families (e.g. "Firefox on macOS") a user has signed in from.

    Kept apart from sessions, which are flushed when their tokens expire, so a
    sign-in after a long break is still compared with the user's devices.
    Only the family is stored: browser updates change the full User-Agent
    every few weeks and must not look like a new device.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="known_devices"
    )
    key = models.CharField(max_length=60)
    first_seen = models.DateTimeField(auto_now_add=True)
    last_seen = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["user", "key"], name="unique_known_device")]

    def __str__(self) -> str:
        return f"{self.user} on {self.key}"


class EmailPreferences(models.Model):
    """Which optional mails a user wants. No row means the defaults (all on).

    Security notices and links the user asked for (reset, verification) are not
    optional and don't look here.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        primary_key=True,
        related_name="email_preferences",
    )
    mentions = models.BooleanField(
        default=True, help_text="Mail me when someone @mentions me in a comment."
    )
    due_reminders = models.BooleanField(
        default=True, help_text="Mail me in the morning about my projects due today or tomorrow."
    )
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return f"Email preferences of {self.user_id}"


def wants_mail(user, kind: str) -> bool:
    """``kind`` is a field of EmailPreferences."""
    prefs = EmailPreferences.objects.filter(user=user).first()
    return True if prefs is None else bool(getattr(prefs, kind))

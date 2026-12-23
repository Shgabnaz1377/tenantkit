"""A user's sessions: what they are, and ending them.

A session is one refresh token (they don't rotate). ``describe_session``
notes the device and address it was opened from; ``touch_session`` keeps its
"last used" time roughly current (at most one write every few minutes).
Ending a session blacklists its refresh token; access tokens already issued
from it still work until they expire (``JWT_ACCESS_MINUTES``, 15 by default).
"""

from datetime import timedelta

from django.core.exceptions import ValidationError
from django.core.validators import validate_ipv46_address
from django.db import transaction
from django.utils import timezone
from rest_framework.throttling import BaseThrottle
from rest_framework_simplejwt.settings import api_settings
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken

from config.observability import get_current_request

from .models import KnownDevice, SessionCutoff, SessionDetail
from .signals import all_sessions_ended

TOUCH_EVERY = timedelta(minutes=5)


def _client(request) -> tuple[str, str | None]:
    if request is None:
        return "", None
    agent = request.META.get("HTTP_USER_AGENT", "")[:300]
    # Same rule as the rate limits: X-Forwarded-For only behind DJANGO_NUM_PROXIES.
    address = BaseThrottle().get_ident(request) or None
    try:
        validate_ipv46_address(address)
    except ValidationError:
        address = None  # A spoofed or garbled header is just "unknown".
    return agent, address


def describe_session(refresh) -> None:
    """Record where the session behind ``refresh`` (just issued) was opened."""
    token = OutstandingToken.objects.filter(jti=refresh[api_settings.JTI_CLAIM]).first()
    if token is None:
        return
    agent, address = _client(get_current_request())
    SessionDetail.objects.update_or_create(
        token=token,
        defaults={"user_agent": agent, "ip_address": address, "last_used_at": timezone.now()},
    )
    if token.user is not None and note_device(token.user, agent):
        from .notices import notify

        notify(token.user, "new_sign_in", user_agent=agent, ip_address=address)


def device_key(agent: str) -> str:
    from .notices import describe_agent

    return describe_agent(agent)


def is_new_device(user, agent: str) -> bool:
    """True if the user has signed in before, but never from this browser family.

    Best effort: the User-Agent is whatever the client sends, so someone who
    copies the owner's browser family isn't caught.
    """
    devices = KnownDevice.objects.filter(user=user)
    return devices.exists() and not devices.filter(key=device_key(agent)).exists()


def note_device(user, agent: str) -> bool:
    """Record a sign-in from ``agent``; True if it is a new device (see above).
    The first device ever (sign-up) is never "new": there is nothing to compare."""
    is_new = is_new_device(user, agent)
    device, created = KnownDevice.objects.get_or_create(user=user, key=device_key(agent))
    if not created:
        device.save(update_fields=["last_seen"])
    return is_new


def current_agent() -> str:
    return _client(get_current_request())[0]


def touch_session(jti: str) -> None:
    now = timezone.now()
    SessionDetail.objects.filter(token__jti=jti, last_used_at__lt=now - TOUCH_EVERY).update(
        last_used_at=now
    )


def live_sessions(user):
    """The user's sessions that can still be used: not revoked, not expired, and
    not older than their last "sign out everywhere"."""
    tokens = OutstandingToken.objects.filter(
        user=user, blacklistedtoken__isnull=True, expires_at__gt=timezone.now()
    ).select_related("detail")
    cutoff = SessionCutoff.objects.filter(user=user).values_list("not_before", flat=True).first()
    if cutoff is not None:
        # The cutoff compares whole seconds (the token's iat), like the refresh check.
        tokens = tokens.filter(created_at__gte=cutoff.replace(microsecond=0))
    return tokens.order_by("-created_at")


def end_session(user, session_id: int) -> bool:
    token = live_sessions(user).filter(pk=session_id).first()
    if token is None:
        return False
    BlacklistedToken.objects.get_or_create(token=token)
    return True


def end_other_sessions(user, keep_jti: str) -> int:
    others = live_sessions(user).exclude(jti=keep_jti)
    revoked = [BlacklistedToken(token=token) for token in others]
    BlacklistedToken.objects.bulk_create(revoked, ignore_conflicts=True)
    return len(revoked)


def end_all_sessions(user_id) -> int:
    """Refuse every refresh token the user holds; returns how many were blacklisted.

    The cutoff covers every refresh token, even ones with no blacklist row;
    blacklisting the known ones as well keeps the token tables truthful.
    """
    with transaction.atomic():
        SessionCutoff.objects.update_or_create(
            user_id=user_id, defaults={"not_before": timezone.now()}
        )
        outstanding = OutstandingToken.objects.filter(
            user_id=user_id, blacklistedtoken__isnull=True
        )
        revoked = [BlacklistedToken(token=token) for token in outstanding]
        BlacklistedToken.objects.bulk_create(revoked, ignore_conflicts=True)
        # Recovering an account (new password, sign out everywhere) must also
        # cut off anything that works without signing in, such as API keys.
        all_sessions_ended.send(sender=None, user_id=user_id)
    return len(revoked)


def export_section(sender, user, **kwargs):
    """``account_export`` receiver: the browser families the user signed in from."""
    devices = KnownDevice.objects.filter(user=user).order_by("first_seen")
    return "known_devices", [
        {
            "device": d.key,
            "first_seen": d.first_seen.isoformat(),
            "last_seen": d.last_seen.isoformat(),
        }
        for d in devices
    ]

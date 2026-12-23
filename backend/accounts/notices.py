"""Security notices: a short email whenever something about the account's
security changes, so the owner hears about it even if it wasn't them.

Sent only to a *confirmed* address: an unconfirmed one may belong to someone
else. Each notice is queued after the transaction commits (``emails.queue``).
"""

from __future__ import annotations

import re

from django.conf import settings
from django.utils import timezone

KINDS = {
    "new_sign_in": (
        "New sign-in to your tenantkit account",
        "Your account was just signed in to from a device it hasn't used recently.",
    ),
    "password_on_new_device": (
        "Your tenantkit password was used on a new device",
        "Your password was just entered correctly on a device your account hasn't used. "
        "Signing in there still needs your two-factor code, so nobody is in, but whoever "
        "it was knows your password.",
    ),
    "sign_in_link_on_new_device": (
        "Your tenantkit sign-in link was used on a new device",
        "A sign-in link sent to your email was just opened on a device your account hasn't "
        "used. Signing in there still needs your two-factor code, so nobody is in, but "
        "whoever it was can read your email.",
    ),
    "api_key_created": (
        "A new tenantkit API key was made",
        "A new API key was made for your account. It can use your account's data in one "
        "tenant without signing in.",
    ),
    "password_changed": (
        "Your tenantkit password was changed",
        "Your password was changed. Every other device was signed out, and your API "
        "keys were revoked.",
    ),
    "password_reset": (
        "Your tenantkit password was reset",
        "Your password was reset with a link sent to this address. Every device was "
        "signed out, and your API keys were revoked.",
    ),
    "two_factor_enabled": (
        "Two-factor sign-in is on for your tenantkit account",
        "Two-factor sign-in was turned on. Signing in now needs a code from your "
        "authenticator app.",
    ),
    "two_factor_disabled": (
        "Two-factor sign-in was turned off for your tenantkit account",
        "Two-factor sign-in was turned off. Your password alone is enough to sign in now.",
    ),
    "recovery_codes": (
        "New recovery codes for your tenantkit account",
        "New two-factor recovery codes were made. The old ones no longer work.",
    ),
}

_BROWSERS = [
    ("Edge", r"Edg(e|A|iOS)?/"),
    ("Opera", r"OPR/"),
    ("Firefox", r"Firefox/|FxiOS/"),
    ("Chrome", r"Chrome/|CriOS/"),
    ("Safari", r"Safari/"),
]
_SYSTEMS = [
    ("iOS", r"iPhone|iPad|iPod"),
    ("Android", r"Android"),
    ("Windows", r"Windows"),
    ("macOS", r"Macintosh|Mac OS X"),
    ("ChromeOS", r"CrOS"),
    ("Linux", r"Linux"),
]


# Notices that always name the device, even an unknown one.
DEVICE_KINDS = ("new_sign_in", "password_on_new_device", "sign_in_link_on_new_device")


def describe_agent(agent: str) -> str:
    """ "Firefox on macOS"; the same rules as the Account page's list."""
    if not agent:
        return "an unknown device"
    browser = next((name for name, p in _BROWSERS if re.search(p, agent)), None)
    system = next((name for name, p in _SYSTEMS if re.search(p, agent)), None)
    if browser and system:
        return f"{browser} on {system}"
    # Never echo the raw header: it is whatever the client sent, and this text
    # goes into an email from us.
    return browser or system or "an unknown device"


def notify(user, kind: str, *, user_agent: str = "", ip_address: str | None = None) -> None:
    """Queue the ``kind`` notice for ``user``, if they have a confirmed address."""
    from .emails import is_verified, queue
    from .tasks import send_security_notice

    if kind not in KINDS:
        raise ValueError(f"Unknown security notice {kind!r}")
    if not settings.SECURITY_NOTICES or not user.email or not is_verified(user):
        return
    details = {
        "when": timezone.now().strftime("%Y-%m-%d %H:%M UTC"),
        "device": describe_agent(user_agent) if user_agent or kind in DEVICE_KINDS else "",
        "ip_address": ip_address or "",
    }
    queue(send_security_notice, user.pk, kind, details)

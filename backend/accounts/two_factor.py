"""Two-factor sign-in with an authenticator app (TOTP), plus recovery codes.

Written against RFC 6238 / RFC 4226 with the standard library only, so any
authenticator app works (SHA-1, 6 digits, 30-second steps: the defaults every
app assumes).

Flow:

1. ``begin_setup`` makes a secret and returns it with an ``otpauth://`` URI,
   which the user types (or scans) into their app.
2. ``confirm_setup`` checks one code from the app, turns two-factor sign-in on
   and returns ten recovery codes, shown once.
3. From then on, a correct password at login returns a short-lived signed
   ``challenge`` instead of tokens (``login_challenge``), and the session is
   only issued once ``complete_login`` accepts a code for it.

A code is accepted for the current step or one step either side (clock
drift), and never twice. Wrong codes count against their own per-user limit
(``THROTTLE_TWO_FACTOR_FAILURES``), separate from the password one.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote, urlencode

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core import signing
from django.db import transaction
from django.utils import timezone
from django.utils.crypto import salted_hmac
from rest_framework import exceptions

from .models import RecoveryCode, TwoFactor
from .throttles import FailedLoginLimit

STEP = 30
DIGITS = 6
DRIFT_STEPS = 1
RECOVERY_CODES = 10
CHALLENGE_SALT = "tenantkit.two-factor-login"
CHALLENGE_MAX_AGE = 300  # Seconds to type the code after the password.


class TwoFactorFailureLimit(FailedLoginLimit):
    scope = "two_factor_failures"


# --- TOTP ---------------------------------------------------------------------


def new_secret() -> str:
    """160 random bits, base32 without padding (what authenticator apps expect)."""
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def _key(secret: str) -> bytes:
    return base64.b32decode(secret + "=" * (-len(secret) % 8), casefold=True)


def code_at(secret: str, step: int) -> str:
    digest = hmac.new(_key(secret), struct.pack(">Q", step), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    number = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(number % 10**DIGITS).zfill(DIGITS)


def current_step(now: float | None = None) -> int:
    return int((time.time() if now is None else now) // STEP)


def matching_step(secret: str, code: str, after: int, now: float | None = None) -> int | None:
    """The step ``code`` is valid for, if it is close to now and newer than ``after``."""
    code = "".join(code.split())
    if len(code) != DIGITS or not code.isdigit():
        return None
    step = current_step(now)
    for candidate in range(step - DRIFT_STEPS, step + DRIFT_STEPS + 1):
        if candidate > after and hmac.compare_digest(code_at(secret, candidate), code):
            return candidate
    return None


def provisioning_uri(secret: str, account: str) -> str:
    issuer = settings.TWO_FACTOR_ISSUER
    label = quote(f"{issuer}:{account}")
    query = urlencode({"secret": secret, "issuer": issuer, "digits": DIGITS, "period": STEP})
    return f"otpauth://totp/{label}?{query}"


# --- Setup ----------------------------------------------------------------------


def is_enabled(user) -> bool:
    return TwoFactor.objects.filter(user=user, confirmed_at__isnull=False).exists()


def begin_setup(user) -> dict:
    """Start (or restart) setup with a new secret. Refused while two-factor is on:
    turning it off first needs a code, so a stolen session can't swap the app."""
    if is_enabled(user):
        raise exceptions.ValidationError(
            {"detail": "Two-factor sign-in is already on.", "code": "already_enabled"}
        )
    secret = new_secret()
    TwoFactor.objects.update_or_create(
        user=user, defaults={"secret": secret, "confirmed_at": None, "last_step": 0}
    )
    return {"secret": secret, "otpauth_uri": provisioning_uri(secret, user.get_username())}


def confirm_setup(user, code: str) -> list[str]:
    with transaction.atomic():
        device = TwoFactor.objects.select_for_update().filter(user=user).first()
        if device is None or device.confirmed_at is not None:
            raise exceptions.ValidationError({"detail": "Start the setup first."})
        step = matching_step(device.secret, code, device.last_step)
        if step is None:
            raise exceptions.ValidationError(
                {"code": ["That code doesn't match. Try the next one."]}
            )
        device.confirmed_at = timezone.now()
        device.last_step = step
        device.save(update_fields=["confirmed_at", "last_step"])
        return new_recovery_codes(user)


def disable(user) -> None:
    TwoFactor.objects.filter(user=user).delete()
    RecoveryCode.objects.filter(user=user).delete()


# --- Recovery codes -----------------------------------------------------------------


def _hash_recovery(code: str) -> str:
    normal = "".join(code.split()).replace("-", "").lower()
    return salted_hmac("tenantkit.recovery-code", normal, algorithm="sha256").hexdigest()


def new_recovery_codes(user) -> list[str]:
    """Replace the user's recovery codes with ten new ones and return them."""
    codes = []
    for _ in range(RECOVERY_CODES):
        raw = secrets.token_hex(5)  # 40 bits each, written as xxxxx-xxxxx.
        codes.append(f"{raw[:5]}-{raw[5:]}")
    with transaction.atomic():
        RecoveryCode.objects.filter(user=user).delete()
        RecoveryCode.objects.bulk_create(
            RecoveryCode(user=user, code_hash=_hash_recovery(c)) for c in codes
        )
    return codes


def recovery_codes_left(user) -> int:
    return RecoveryCode.objects.filter(user=user, used_at__isnull=True).count()


# --- Checking a code ---------------------------------------------------------------


def verify(user, code: str) -> str | None:
    """Accept an app code or an unused recovery code, once. Returns "totp" or
    "recovery", or None if the code is wrong. Locks the user's row so two
    requests can't both use the same code."""
    code = (code or "").strip()
    with transaction.atomic():
        device = (
            TwoFactor.objects.select_for_update()
            .filter(user=user, confirmed_at__isnull=False)
            .first()
        )
        if device is None:
            return None
        step = matching_step(device.secret, code, device.last_step)
        if step is not None:
            device.last_step = step
            device.save(update_fields=["last_step"])
            return "totp"
        updated = RecoveryCode.objects.filter(
            user=user, code_hash=_hash_recovery(code), used_at__isnull=True
        ).update(used_at=timezone.now())
        return "recovery" if updated else None


def check_code(user, code: str, field: str = "code") -> str:
    """``verify`` under the two-factor failure limit; raises on a wrong code."""
    limit = TwoFactorFailureLimit(user.get_username())
    if not limit.reserve():
        raise exceptions.Throttled(wait=limit.wait())
    kind = verify(user, code)
    if kind is None:
        raise exceptions.ValidationError({field: ["That code doesn't match."]})
    limit.release()
    return kind


# --- Login challenge ---------------------------------------------------------------


def _password_stamp(user) -> str:
    # A challenge dies when the password changes (or 2FA is reset): it stands
    # for "this password was right a moment ago".
    return salted_hmac(CHALLENGE_SALT, user.password, algorithm="sha256").hexdigest()[:16]


def login_challenge(user, tenant: str | None) -> str:
    return signing.dumps(
        {"u": user.pk, "t": tenant or "", "pw": _password_stamp(user)}, salt=CHALLENGE_SALT
    )


def read_challenge(challenge: str):
    """Return ``(user, tenant_slug)`` for a valid challenge, else raise 401."""
    failed = exceptions.AuthenticationFailed("This sign-in has expired. Enter your password again.")
    try:
        data = signing.loads(challenge, salt=CHALLENGE_SALT, max_age=CHALLENGE_MAX_AGE)
    except signing.BadSignature as exc:
        raise failed from exc
    user = get_user_model().objects.filter(pk=data.get("u"), is_active=True).first()
    if user is None or not hmac.compare_digest(data.get("pw", ""), _password_stamp(user)):
        raise failed
    return user, data.get("t") or None

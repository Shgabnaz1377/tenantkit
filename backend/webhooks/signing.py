"""Webhook secrets and signatures.

Each request carries ``Tenantkit-Signature: t=<unix time>,v1=<hex>``, where
the hex is HMAC-SHA256 of ``"<t>.<body>"`` with the endpoint's secret.
Receivers recompute it, compare in constant time, and refuse old ``t``
values (say, over five minutes) so a captured request can't be replayed.
"""

import hashlib
import hmac
import secrets
import time

PREFIX = "whsec_"


def new_secret() -> str:
    return PREFIX + secrets.token_urlsafe(32)


def sign(secret: str, body: bytes, timestamp: int | None = None) -> str:
    timestamp = int(time.time()) if timestamp is None else timestamp
    digest = hmac.new(secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256)
    return f"t={timestamp},v1={digest.hexdigest()}"


def verify(secret: str, body: bytes, header: str, tolerance: int = 300) -> bool:
    """What a receiver does; used by the tests, and a reference for integrators."""
    try:
        fields = dict(part.split("=", 1) for part in header.split(","))
        timestamp = int(fields["t"])
    except (KeyError, ValueError):
        return False
    if abs(time.time() - timestamp) > tolerance:
        return False
    expected = sign(secret, body, timestamp)
    return hmac.compare_digest(expected, header)

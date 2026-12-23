"""Making and checking API keys."""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import timedelta

from django.utils import timezone

PREFIX_BYTES = 6  # 12 hex characters: enough to find the row, not to guess it.
TOUCH_EVERY = timedelta(minutes=5)


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def generate() -> tuple[str, str, str]:
    """Returns ``(key, prefix, key_hash)``."""
    prefix = secrets.token_hex(PREFIX_BYTES)
    key = f"tk_{prefix}_{secrets.token_urlsafe(32)}"
    return key, prefix, _hash(key)


def parse_prefix(key: str) -> str | None:
    parts = key.split("_", 2)
    if len(parts) != 3 or parts[0] != "tk" or len(parts[1]) != PREFIX_BYTES * 2:
        return None
    return parts[1]


def matches(api_key, key: str) -> bool:
    return hmac.compare_digest(api_key.key_hash, _hash(key))


def is_expired(api_key) -> bool:
    return api_key.expires_at is not None and api_key.expires_at <= timezone.now()


def touch(api_key) -> None:
    now = timezone.now()
    if api_key.last_used_at is None or api_key.last_used_at < now - TOUCH_EVERY:
        type(api_key).all_tenants.filter(pk=api_key.pk).update(last_used_at=now)

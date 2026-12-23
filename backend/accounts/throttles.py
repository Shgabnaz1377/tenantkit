"""Rate limits for the unauthenticated token endpoints.

* ``auth_ip``: every sign-in and sign-up attempt, per client IP. Slows down
  one machine trying many accounts.
* ``auth_user_failures``: failed sign-ins, per username. Slows down many
  machines guessing one account's password, which a per-IP limit can't stop.
  An attempt is counted the moment it starts and handed back if it succeeds,
  so attempts running in parallel all count (no race between "check" and
  "count"), while the user's own successful sign-ins never use up the
  budget. Someone who keeps failing can still delay the real owner by one
  window: that is the price of any per-account limit; it is a delay, not a
  lockout.
* ``auth_refresh``: refresh and logout, per client IP, with a much higher
  limit. Those calls already need a valid signed token, and an office of
  users behind one NAT address refreshes often.

Counters live in Django's cache, so production needs a shared cache (Redis,
see ``CACHE_URL``).
"""

import contextlib

from rest_framework.throttling import BaseThrottle, SimpleRateThrottle


class _PerIPThrottle(SimpleRateThrottle):
    def get_cache_key(self, request, view):
        return self.cache_format % {"scope": self.scope, "ident": self.get_ident(request)}


class AuthIPThrottle(_PerIPThrottle):
    scope = "auth_ip"


class AuthRefreshThrottle(_PerIPThrottle):
    scope = "auth_refresh"


class LoginFailureThrottle(BaseThrottle):
    """Per-username budget of failed sign-ins, in fixed windows.

    ``allow_request`` reserves one attempt with an atomic ``incr``; the view
    calls ``release()`` when the credentials were right. Rates come from the
    same ``DEFAULT_THROTTLE_RATES`` setting as DRF's throttles.
    """

    scope = "auth_user_failures"

    def __init__(self):
        from django.core.cache import cache

        self.cache = cache
        rate = SimpleRateThrottle.THROTTLE_RATES.get(self.scope)
        self.num_requests, self.duration = SimpleRateThrottle.parse_rate(None, rate)
        self.key = None
        self.window_end = 0.0

    def _key(self, request) -> str | None:
        username = request.data.get("username") if hasattr(request.data, "get") else None
        if not isinstance(username, str) or not username.strip():
            return None  # Nothing to key on; the IP limit still applies.
        import time

        now = time.time()
        window = int(now // self.duration)
        self.window_end = (window + 1) * self.duration
        return f"throttle_{self.scope}_{username.strip().lower()}_{window}"

    def allow_request(self, request, view) -> bool:
        if self.num_requests is None:
            return True
        self.key = self._key(request)
        if self.key is None:
            return True
        self.cache.add(self.key, 0, self.duration)
        try:
            attempts = self.cache.incr(self.key)
        except ValueError:  # Expired between add() and incr(): start a new count.
            self.cache.add(self.key, 1, self.duration)
            attempts = 1
        if attempts > self.num_requests:
            self.release()  # A refused attempt never ran, so it isn't a failure.
            return False
        return True

    def release(self) -> None:
        """Give the reserved attempt back (the sign-in succeeded or was refused)."""
        if self.key is None:
            return
        with contextlib.suppress(ValueError):
            self.cache.decr(self.key)
        self.key = None

    def wait(self) -> float:
        import time

        return max(1.0, self.window_end - time.time())

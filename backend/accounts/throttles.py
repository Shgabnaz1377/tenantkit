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
* ``join_ip``: invite-link preview and join, per client IP. Separate from
  ``auth_ip`` so a team joining from one address keeps its sign-ins.

Counters live in Django's cache, so production needs a shared cache (Redis,
see ``CACHE_URL``).
"""

import contextlib
import hashlib
import time

from django.core.exceptions import ImproperlyConfigured
from rest_framework.exceptions import Throttled, ValidationError
from rest_framework.throttling import SimpleRateThrottle


class _PerIPThrottle(SimpleRateThrottle):
    def get_cache_key(self, request, view):
        return self.cache_format % {"scope": self.scope, "ident": self.get_ident(request)}


class AuthIPThrottle(_PerIPThrottle):
    scope = "auth_ip"


class UnsubscribeIPThrottle(_PerIPThrottle):
    """Unsubscribe links. Mail apps send one-click unsubscribes from a few shared
    servers, so this has a large budget of its own; the tokens are signed."""

    scope = "unsubscribe_ip"


class JoinIPThrottle(_PerIPThrottle):
    """Invite-link preview and join. Its own budget: a team joining from one office
    address shouldn't use up everyone's sign-ins, and the tokens are too long to
    guess anyway."""

    scope = "join_ip"


class AuthRefreshThrottle(_PerIPThrottle):
    scope = "auth_refresh"


class FailedLoginLimit:
    """Per-username budget of failed sign-ins, in fixed windows.

    Not a DRF throttle on purpose: DRF runs every throttle before the view, so
    a slot reserved there would stay used when another throttle refuses the
    request (429) or the method isn't allowed (405). ``LoginView.post`` calls
    ``reserve()`` once it is really about to check a password, and
    ``release()`` unless the password was wrong.

    Fixed windows are cheap and atomic (one ``incr``), at the cost that up to
    twice the rate can get through around a window boundary. At the default
    10/min that is still far too slow to guess a password.
    """

    scope = "auth_user_failures"

    def __init__(self, username):
        from django.core.cache import cache

        self.cache = cache
        try:
            rate = SimpleRateThrottle.THROTTLE_RATES[self.scope]
        except KeyError as exc:
            # Failing open here would silently remove brute-force protection.
            raise ImproperlyConfigured(f"No rate set for the '{self.scope}' throttle.") from exc
        self.num_requests, self.duration = SimpleRateThrottle.parse_rate(None, rate)
        self.key = None
        self.window_end = 0.0
        if isinstance(username, int | float) and not isinstance(username, bool):
            username = str(username)  # JSON 12345: the serializer reads it as "12345".
        if isinstance(username, str) and username.strip():
            now = time.time()
            window = int(now // self.duration) if self.duration else 0
            self.window_end = (window + 1) * (self.duration or 0)
            # Hashed: a name can hold anything (spaces, control characters), and a
            # cache key must not.
            folded = username.strip().lower()
            name = hashlib.sha256(folded.encode(errors="surrogatepass")).hexdigest()
            self.username_key = f"throttle_{self.scope}_{name}_{window}"
        else:
            self.username_key = None  # Nothing to key on; the IP limit still applies.

    def reserve(self) -> bool:
        """Count this attempt now; False if the budget for this window is spent."""
        if self.num_requests is None or self.username_key is None:
            return True
        key = self.username_key
        self.cache.add(key, 0, self.duration)
        try:
            attempts = self.cache.incr(key)
        except ValueError:  # Expired between add() and incr(): start a new count.
            self.cache.add(key, 1, self.duration)
            attempts = 1
        self.key = key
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
        return max(1.0, self.window_end - time.time())


def confirm_password(user, password: str, field: str = "password") -> None:
    """Confirm it is really the account holder, under the failed-sign-in limit:
    a stolen access token must not become a way to guess the password."""
    limit = FailedLoginLimit(user.get_username())
    if not limit.reserve():
        raise Throttled(wait=limit.wait())
    if not user.check_password(password):
        raise ValidationError({field: ["That is not your current password."]})
    limit.release()

"""Rate limits for the unauthenticated token endpoints.

* ``auth_ip``: every sign-in and sign-up attempt, per client IP. Slows down
  one machine trying many accounts.
* ``auth_user_failures``: *failed* sign-ins, per username. Slows down many
  machines guessing one account's password, which a per-IP limit can't stop.
  Only failures count, so a stranger can't use up a user's budget with
  successful-looking traffic, and the real user's correct password is never
  what locks them out. (Someone who keeps failing for an account can still
  delay its real owner by one window; that is the price of any per-account
  limit, and it is a delay, not a lockout.)
* ``auth_refresh``: refresh and logout, per client IP, with a much higher
  limit. Those calls already need a valid signed token, and an office of
  users behind one NAT address refreshes often.

Counters live in Django's cache, so production needs a shared cache (Redis,
see ``CACHE_URL``).
"""

from rest_framework.throttling import SimpleRateThrottle


class _PerIPThrottle(SimpleRateThrottle):
    def get_cache_key(self, request, view):
        return self.cache_format % {"scope": self.scope, "ident": self.get_ident(request)}


class AuthIPThrottle(_PerIPThrottle):
    scope = "auth_ip"


class AuthRefreshThrottle(_PerIPThrottle):
    scope = "auth_refresh"


class LoginFailureThrottle(SimpleRateThrottle):
    """Refuses sign-in for a username that has failed too often recently.

    Unlike DRF's throttles, a request is not counted when it is let through;
    the view calls ``record_failure()`` when the credentials turn out wrong.
    """

    scope = "auth_user_failures"

    def get_cache_key(self, request, view):
        username = request.data.get("username") if hasattr(request.data, "get") else None
        if not isinstance(username, str) or not username.strip():
            return None  # Nothing to key on; the IP limit still applies.
        return self.cache_format % {"scope": self.scope, "ident": username.strip().lower()}

    def allow_request(self, request, view):
        if self.rate is None:
            return True
        self.key = self.get_cache_key(request, view)
        if self.key is None:
            return True
        self.history = self.cache.get(self.key, [])
        self.now = self.timer()
        while self.history and self.history[-1] <= self.now - self.duration:
            self.history.pop()
        return len(self.history) < self.num_requests

    def record_failure(self) -> None:
        if getattr(self, "key", None) is None:
            return
        self.history.insert(0, self.now)
        self.cache.set(self.key, self.history, self.duration)

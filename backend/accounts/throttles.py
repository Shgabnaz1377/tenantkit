"""Rate limits for the unauthenticated token endpoints.

Two limits apply to every attempt:

* per client IP (``auth_ip``) slows down one machine trying many accounts;
* per username (``auth_user``) slows down many machines trying one account,
  which a per-IP limit alone cannot stop.

Counters live in Django's cache, so production needs a shared cache (Redis,
see ``CACHE_URL``).
"""

from rest_framework.throttling import SimpleRateThrottle


class AuthIPThrottle(SimpleRateThrottle):
    scope = "auth_ip"

    def get_cache_key(self, request, view):
        return self.cache_format % {"scope": self.scope, "ident": self.get_ident(request)}


class AuthUsernameThrottle(SimpleRateThrottle):
    scope = "auth_user"

    def get_cache_key(self, request, view):
        username = request.data.get("username") if hasattr(request.data, "get") else None
        if not isinstance(username, str) or not username.strip():
            return None  # Nothing to key on; the IP limit still applies.
        return self.cache_format % {"scope": self.scope, "ident": username.strip().lower()}

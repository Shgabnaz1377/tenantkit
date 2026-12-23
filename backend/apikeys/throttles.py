"""Rate limits for requests made with API keys.

Scripts run in loops, so API-key traffic gets limits that browser sessions
don't need:

* ``api_key``: per key (``THROTTLE_API_KEY``, default 600/min).
* ``api_tenant``: all of a tenant's keys together (``THROTTLE_API_TENANT``,
  default 3000/min), so making more keys doesn't buy more requests.

Requests signed in with a token aren't counted. Every API-key response says
where it stands in ``RateLimit-Limit``, ``RateLimit-Remaining`` and
``RateLimit-Reset`` (seconds) headers, after the IETF draft, for the tighter
of the two limits; a 429 also has ``Retry-After``. Counters live in the cache,
so production needs a shared one (Redis, see ``CACHE_URL``).
"""

from rest_framework.throttling import SimpleRateThrottle

from .models import ApiKey


class _ApiKeyTrafficThrottle(SimpleRateThrottle):
    def ident_for(self, api_key: ApiKey) -> str:
        raise NotImplementedError

    def get_cache_key(self, request, view):
        api_key = request.auth if isinstance(request.auth, ApiKey) else None
        if api_key is None:
            return None  # Not an API-key request: no limit here.
        return self.cache_format % {"scope": self.scope, "ident": self.ident_for(api_key)}

    def allow_request(self, request, view):
        allowed = super().allow_request(request, view)
        if self.key is not None and getattr(self, "history", None) is not None:
            _note(request, self, allowed)
        return allowed


class ApiKeyThrottle(_ApiKeyTrafficThrottle):
    scope = "api_key"

    def ident_for(self, api_key):
        return api_key.pk


class TenantApiThrottle(_ApiKeyTrafficThrottle):
    scope = "api_tenant"

    def ident_for(self, api_key):
        return api_key.tenant_id


def _note(request, throttle, allowed: bool) -> None:
    """Keep the tighter limit's numbers for the response headers."""
    used = len(throttle.history)  # Includes this request when it was allowed.
    remaining = max(throttle.num_requests - used, 0) if allowed else 0
    oldest = throttle.history[-1] if throttle.history else throttle.now
    reset = max(int(throttle.duration - (throttle.now - oldest)), 0) or 1
    current = getattr(request._request, "rate_limit", None)
    if current is None or remaining < current["remaining"]:
        request._request.rate_limit = {
            "limit": throttle.num_requests,
            "remaining": remaining,
            "reset": reset,
        }


class RateLimitHeadersMiddleware:
    """Copy the numbers noted above onto the response."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        numbers = getattr(request, "rate_limit", None)
        if numbers:
            response["RateLimit-Limit"] = str(numbers["limit"])
            response["RateLimit-Remaining"] = str(numbers["remaining"])
            response["RateLimit-Reset"] = str(numbers["reset"])
        return response


API_KEY_THROTTLES = [ApiKeyThrottle, TenantApiThrottle]

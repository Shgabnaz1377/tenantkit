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
so production needs a shared one (Redis, see ``CACHE_URL``). Missing rates
raise KeyError rather than letting keys through unlimited.
"""

import contextlib
import time

from django.core.cache import cache
from rest_framework.throttling import BaseThrottle, SimpleRateThrottle

from .models import ApiKey

SCOPES = ("api_key", "api_tenant")


class _Window:
    """One fixed-window counter: atomic (a single ``incr``), and small in the cache.

    Fixed windows let up to twice the rate through around a boundary; for API
    traffic that is an acceptable price for never losing a count when many
    workers serve the same tenant at once.
    """

    def __init__(self, scope: str, ident, rate: str, now: float):
        self.limit, self.duration = SimpleRateThrottle.parse_rate(None, rate)
        window = int(now // self.duration)
        self.key = f"throttle_{scope}_{ident}_{window}"
        self.ends = (window + 1) * self.duration
        self.used = 0

    def take(self) -> bool:
        cache.add(self.key, 0, self.duration)
        try:
            self.used = cache.incr(self.key)
        except ValueError:  # Expired between add() and incr(): start a new count.
            cache.add(self.key, 1, self.duration)
            self.used = 1
        return self.used <= self.limit

    def give_back(self) -> None:
        with contextlib.suppress(ValueError):
            cache.decr(self.key)
        self.used -= 1


class ApiKeyRateLimit(BaseThrottle):
    """Both API-key limits, as one throttle so a refused request is counted once.

    The key's own budget is taken first. Only if that allows the request is
    the tenant's taken, and if the tenant's is spent the key's slot is handed
    back: one runaway key can exhaust only itself, never its neighbours.
    """

    def allow_request(self, request, view):
        api_key = request.auth if isinstance(request.auth, ApiKey) else None
        if api_key is None:
            return True  # Token sessions aren't counted here.
        rates = SimpleRateThrottle.THROTTLE_RATES
        now = time.time()
        own = _Window("api_key", api_key.pk, rates["api_key"], now)
        tenant = _Window("api_tenant", api_key.tenant_id, rates["api_tenant"], now)
        self.refused_by = None
        if not own.take():
            self.refused_by = own
        elif not tenant.take():
            own.give_back()
            self.refused_by = tenant
        _note(request, self.refused_by, own, tenant, now)
        return self.refused_by is None

    def wait(self):
        if self.refused_by is None:
            return None
        return max(1.0, self.refused_by.ends - time.time())


def _note(request, refused, own, tenant, now) -> None:
    """The tighter limit's numbers, for the response headers."""
    if refused is not None:
        tightest, remaining = refused, 0
    else:
        tightest = min((own, tenant), key=lambda w: w.limit - w.used)
        remaining = max(tightest.limit - tightest.used, 0)
    request._request.rate_limit = {
        "limit": tightest.limit,
        "remaining": remaining,
        "reset": max(int(tightest.ends - now), 1),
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


API_KEY_THROTTLES = [ApiKeyRateLimit]

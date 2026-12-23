"""Request ids and tenant-aware log lines.

``RequestIdMiddleware`` gives every request an id: the incoming
``X-Request-ID`` header when it looks safe (so ids from a load balancer or the
SPA carry through), otherwise a fresh one. The id is echoed in the response
header. ``RequestContextFilter`` adds ``request_id`` and ``tenant`` to every
log record, so one grep finds everything a request did, and in which tenant.
"""

from __future__ import annotations

import logging
import re
import uuid
from contextvars import ContextVar

from tenancy.context import get_current_tenant

HEADER = "X-Request-ID"
_SAFE_ID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")
_request_id: ContextVar[str | None] = ContextVar("tenantkit_request_id", default=None)


def get_request_id() -> str | None:
    return _request_id.get()


class RequestIdMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        incoming = request.headers.get(HEADER, "")
        request_id = incoming if _SAFE_ID.match(incoming) else uuid.uuid4().hex
        request.request_id = request_id
        token = _request_id.set(request_id)
        try:
            response = self.get_response(request)
        finally:
            _request_id.reset(token)
        response[HEADER] = request_id
        return response


class RequestContextFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = get_request_id() or "-"
        tenant = get_current_tenant()
        record.tenant = tenant.slug if tenant is not None else "-"
        return True

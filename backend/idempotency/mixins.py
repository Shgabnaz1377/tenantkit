"""``Idempotency-Key`` for creates: a retried request gets the first answer.

A client that times out on ``POST /api/projects/`` can't tell whether the
project was made. With the same ``Idempotency-Key`` header on both tries, the
second gets the first one's answer (with ``Idempotent-Replayed: true``) and
nothing is made twice.

* Keys are per sender (user or API key) and tenant, and kept for
  ``IDEMPOTENCY_KEY_TTL_HOURS``.
* The same key with another method, path or body: 422 ``idempotency_key_reused``.
* While the first request is still running: 409 ``idempotency_key_in_use``.
  A claim with no answer after ``IDEMPOTENCY_LEASE_SECONDS`` counts as
  abandoned (its worker died), and the next retry runs.
* Answers 2xx and 4xx are kept. 5xx and 429 aren't: a retry runs again.
* Only views that list actions in ``idempotent_actions`` take the header, and
  never answers that show a secret once (new API keys, webhook secrets, invite
  links): keeping one would store the secret.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import APIException, ValidationError
from rest_framework.response import Response

from .models import IdempotencyKey

HEADER = "Idempotency-Key"
KEY_RE = re.compile(r"^[\x21-\x7e]{1,255}$")  # Printable ASCII, no spaces.


class _Replay(Exception):
    def __init__(self, record: IdempotencyKey):
        self.record = record


class KeyInUse(APIException):
    status_code = status.HTTP_409_CONFLICT
    default_detail = "A request with this Idempotency-Key is still running. Retry shortly."
    default_code = "idempotency_key_in_use"

    def __init__(self):
        super().__init__()
        self.detail = {"detail": self.default_detail, "code": self.default_code}


class KeyReused(APIException):
    status_code = status.HTTP_422_UNPROCESSABLE_ENTITY
    default_detail = (
        "This Idempotency-Key was used for a different request. Use a new key for each request."
    )
    default_code = "idempotency_key_reused"

    def __init__(self):
        super().__init__()
        self.detail = {"detail": self.default_detail, "code": self.default_code}


def principal_of(request) -> str:
    api_key = getattr(request._request, "api_key", None)
    return f"api_key:{api_key.pk}" if api_key is not None else f"user:{request.user.pk}"


def request_hash(request) -> str:
    body = json.dumps(request.data, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(body.encode()).hexdigest()


def _ttl() -> timedelta:
    return timedelta(hours=settings.IDEMPOTENCY_KEY_TTL_HOURS)


def _lease() -> timedelta:
    return timedelta(seconds=settings.IDEMPOTENCY_LEASE_SECONDS)


def expired(queryset, now=None):
    """Keys to forget: answered ones past the TTL, and claims that never got an
    answer within the lease (their worker was killed, or the connection dropped
    before cleanup could run). A claim still inside its lease is never touched,
    whatever the TTL, so a short TTL can't let a retry run the work twice."""
    now = now or timezone.now()
    return queryset.filter(
        Q(status_code__isnull=False, created_at__lt=now - _ttl())
        | Q(status_code__isnull=True, created_at__lt=now - _lease())
    )


class IdempotentMixin:
    """Put before ``TenantScopedViewMixin``, so the tenant is active around it."""

    idempotent_actions: frozenset[str] = frozenset()

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        self._idempotency_record = None
        key = request.headers.get(HEADER)
        if key is None or self.action not in self.idempotent_actions:
            return
        if not KEY_RE.match(key):
            raise ValidationError(
                {HEADER: ["Use 1 to 255 printable ASCII characters, without spaces."]}
            )
        fingerprint = {
            "method": request.method,
            "path": request.path[:500],
            "request_hash": request_hash(request),
        }
        scope = {"tenant": request.tenant, "principal": principal_of(request), "key": key}
        # Its own transaction: other tries must see the claim at once.
        with transaction.atomic():
            expired(IdempotencyKey.objects.filter(**scope)).delete()
            try:
                with transaction.atomic():
                    self._idempotency_record = IdempotencyKey.objects.create(**scope, **fingerprint)
                    return
            except IntegrityError:
                pass
            existing = IdempotencyKey.objects.filter(**scope).first()
        if existing is None:  # Gone in between: rare; let the client try again.
            raise KeyInUse()
        if any(getattr(existing, field) != value for field, value in fingerprint.items()):
            raise KeyReused()
        if existing.status_code is None:
            raise KeyInUse()
        raise _Replay(existing)

    def dispatch(self, request, *args, **kwargs):
        try:
            return super().dispatch(request, *args, **kwargs)
        except BaseException:
            # A crash skips finalize_response: free the key, or retries get 409 until it expires.
            record = getattr(self, "_idempotency_record", None)
            if record is not None:
                self._idempotency_record = None
                IdempotencyKey.all_tenants.filter(pk=record.pk).delete()
            raise

    def handle_exception(self, exc):
        if isinstance(exc, _Replay):
            response = Response(exc.record.response_body, status=exc.record.status_code)
            response["Idempotent-Replayed"] = "true"
            return response
        return super().handle_exception(exc)

    def finalize_response(self, request, response, *args, **kwargs):
        record = getattr(self, "_idempotency_record", None)
        if record is not None:
            self._idempotency_record = None
            code = response.status_code
            if code >= 500 or code == status.HTTP_429_TOO_MANY_REQUESTS:
                record.delete()  # Not an answer worth repeating: let a retry run.
            else:
                # update(), not save(): a request that outlived its lease may find its
                # claim already gone (a retry or the prune took it), and save() would
                # then fail an answer whose work is done.
                IdempotencyKey.all_tenants.filter(pk=record.pk).update(
                    status_code=code, response_body=getattr(response, "data", None)
                )
        return super().finalize_response(request, response, *args, **kwargs)

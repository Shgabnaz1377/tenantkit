import uuid

from django.conf import settings
from django.db import models

from tenancy.models import TenantScopedModel


class Endpoint(TenantScopedModel):
    """A URL that gets a signed POST for each audited event in the tenant.

    ``events`` lists the audit actions to send (``project.created``...); an
    empty list means every action. ``secret`` signs the requests, so it is
    stored as is (the server needs it to sign) and shown only when made or
    rotated. After ``WEBHOOK_DISABLE_AFTER_FAILURES`` failed attempts in a
    row the endpoint turns itself off; turning it back on resets the count.
    """

    url = models.URLField(max_length=500)
    description = models.CharField(max_length=200, blank=True)
    events = models.JSONField(default=list, blank=True)
    secret = models.CharField(max_length=64)
    is_active = models.BooleanField(default=True)
    failure_streak = models.PositiveIntegerField(default=0)
    disabled_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta(TenantScopedModel.Meta):
        ordering = ["-created_at", "-id"]

    def __str__(self) -> str:
        return self.url

    def wants(self, action: str) -> bool:
        return not self.events or action in self.events


class Delivery(TenantScopedModel):
    """One event sent (or being sent) to one endpoint.

    ``event_id`` goes out in the ``Tenantkit-Delivery`` header and stays the
    same when it is retried or redelivered, so receivers can drop repeats.
    The row keeps only the latest attempt's result.
    """

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        SUCCEEDED = "succeeded", "Succeeded"
        FAILED = "failed", "Failed"

    endpoint = models.ForeignKey(Endpoint, on_delete=models.CASCADE, related_name="deliveries")
    event_id = models.UUIDField(default=uuid.uuid4, editable=False)
    event_type = models.CharField(max_length=40)
    payload = models.JSONField()
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    attempts = models.PositiveSmallIntegerField(default=0)
    response_status = models.PositiveSmallIntegerField(null=True, blank=True)
    response_body = models.CharField(max_length=500, blank=True)
    error = models.CharField(max_length=200, blank=True)
    duration_ms = models.PositiveIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    last_attempt_at = models.DateTimeField(null=True, blank=True)
    # When the next attempt may start. While an attempt runs it is pushed out
    # (a lease), so the retry sweep can't send the same delivery twice.
    next_attempt_at = models.DateTimeField(null=True, blank=True, db_index=True)

    class Meta(TenantScopedModel.Meta):
        ordering = ["-created_at", "-id"]
        verbose_name_plural = "deliveries"
        # The deliveries list pages by id within an endpoint (config.pagination).
        indexes = [models.Index(fields=["endpoint", "-id"], name="delivery_endpoint_id_idx")]

    def __str__(self) -> str:
        return f"{self.event_type} → {self.endpoint.url} ({self.status})"

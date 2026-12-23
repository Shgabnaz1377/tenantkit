from django.db import models

from tenancy.models import TenantScopedModel


class IdempotencyKey(TenantScopedModel):
    """A client's ``Idempotency-Key`` and the answer it got, so a retry gets the
    same answer instead of doing the work twice (``idempotency.mixins``)."""

    key = models.CharField(max_length=255)
    # Who sent it: "user:<id>" or "api_key:<id>". Keys are per sender, so two
    # clients that pick the same key don't see each other's answers.
    principal = models.CharField(max_length=64)
    method = models.CharField(max_length=10)
    path = models.CharField(max_length=500)
    request_hash = models.CharField(max_length=64)
    # Empty while the first request is still running.
    status_code = models.PositiveSmallIntegerField(null=True)
    response_body = models.JSONField(null=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta(TenantScopedModel.Meta):
        constraints = [
            models.UniqueConstraint(
                fields=["tenant", "principal", "key"], name="unique_idempotency_key"
            )
        ]

    def __str__(self) -> str:
        return f"{self.principal} {self.key}"

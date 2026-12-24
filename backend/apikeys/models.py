from django.conf import settings
from django.db import models

from tenancy.models import TenantScopedModel


class ApiKey(TenantScopedModel):
    """A key for scripts and integrations: acts as its user, in one tenant.

    The key reads ``tk_<prefix>_<secret>``. Only the prefix (to find the row)
    and a SHA-256 of the whole key are stored; the key itself is shown once.
    A plain hash is enough because the secret is 256 random bits: there is
    nothing to brute-force, unlike a password.

    It can do at most what its user can do in the tenant right now: if their
    role drops, so does the key's. It belongs to the membership, so leaving or
    being removed deletes it for good (rejoining later doesn't bring it back).
    ``read_only`` keys can only make safe (GET/HEAD/OPTIONS) requests.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="api_keys"
    )
    membership = models.ForeignKey(
        "tenancy.Membership", on_delete=models.CASCADE, related_name="api_keys"
    )
    name = models.CharField(max_length=100)
    prefix = models.CharField(max_length=16, unique=True)
    key_hash = models.CharField(max_length=64)
    read_only = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    # When its owner was told it expires soon (``apikeys.tasks``): once per key.
    expiry_warned_at = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta(TenantScopedModel.Meta):
        ordering = ["-created_at", "-id"]

    def __str__(self) -> str:
        return f"{self.name} (tk_{self.prefix}…)"

"""A person's in-app inbox: things that happened to them, across their tenants.

Not a tenant-scoped model: one person's inbox spans every tenant they are in, and
only they read it (the API filters by the signed-in user, always).
"""

from django.conf import settings
from django.db import models

from tenancy.models import Tenant


class Notification(models.Model):
    class Kind(models.TextChoices):
        MENTION = "mention", "Mentioned in a comment"
        INVITATION = "invitation", "Invited to a tenant"
        ROLE_CHANGED = "role_changed", "Role changed"
        PROJECT_DUE = "project_due", "A project of theirs is due"
        PROJECT_ASSIGNED = "project_assigned", "Given a project to own"
        API_KEY_EXPIRING = "api_key_expiring", "An API key of theirs expires soon"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications"
    )
    # Gone with the tenant (closed and purged).
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, null=True, related_name="+")
    kind = models.CharField(max_length=20, choices=Kind.choices)
    # What the line is about, when that can go away: the line goes with it, and
    # shows it as it is now (a renamed project, an edited comment).
    comment = models.ForeignKey(
        "projects.Comment", on_delete=models.CASCADE, null=True, blank=True, related_name="+"
    )
    invitation = models.ForeignKey(
        "tenancy.Invitation", on_delete=models.CASCADE, null=True, blank=True, related_name="+"
    )
    project = models.ForeignKey(
        "projects.Project", on_delete=models.CASCADE, null=True, blank=True, related_name="+"
    )
    api_key = models.ForeignKey(
        "apikeys.ApiKey", on_delete=models.CASCADE, null=True, blank=True, related_name="+"
    )
    actor_username = models.CharField(max_length=150, blank=True)
    data = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=["user", "-id"], name="notification_user_id_idx"),
            models.Index(
                fields=["user"],
                condition=models.Q(read_at__isnull=True),
                name="notification_unread_idx",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.kind} for {self.user_id}"

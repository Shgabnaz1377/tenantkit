from django.conf import settings
from django.db import models
from django.db.models.functions import Lower

from tenancy.models import TenantScopedModel


class Project(TenantScopedModel):
    class Status(models.TextChoices):
        ACTIVE = "active", "Active"
        DONE = "done", "Done"
        ARCHIVED = "archived", "Archived"

    name = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ACTIVE)
    due_on = models.DateField(null=True, blank=True, help_text="When it should be done by.")
    # The due date the owner was last reminded of (projects.tasks.remind_due_projects):
    # once per date, and again if the date moves.
    reminded_for = models.DateField(null=True, blank=True, editable=False)
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    # Goes up by one on every save; the API's ETag. A client that sends it back in
    # If-Match can't overwrite a change it hasn't seen (projects.preconditions).
    version = models.PositiveIntegerField(default=1, editable=False)
    # Set when the project is moved to the trash; it is deleted for good
    # PROJECT_TRASH_DAYS later (projects.tasks.purge_trashed_projects).
    deleted_at = models.DateTimeField(null=True, blank=True, db_index=True)
    deleted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )

    class Meta(TenantScopedModel.Meta):
        ordering = ["-created_at", "-id"]
        constraints = [
            # Names are unique among live projects, in any case (as the API
            # checks); the trash may hold an old one.
            models.UniqueConstraint(
                "tenant",
                Lower("name"),
                condition=models.Q(deleted_at__isnull=True),
                name="unique_live_project_name_per_tenant",
            ),
        ]
        indexes = [models.Index(fields=["tenant", "status"])]

    @property
    def is_overdue(self) -> bool:
        from django.utils import timezone

        return (
            self.due_on is not None
            and self.status == self.Status.ACTIVE
            and self.due_on < timezone.localdate()
        )

    def __str__(self) -> str:
        return self.name

    def save(self, *args, **kwargs):
        if not self._state.adding:
            # In the database, so two saves that race both count.
            self.version = models.F("version") + 1
            if kwargs.get("update_fields") is not None:
                kwargs["update_fields"] = {*kwargs["update_fields"], "version"}
        super().save(*args, **kwargs)
        if not isinstance(self.version, int):
            self.refresh_from_db(fields=["version"])


class Comment(TenantScopedModel):
    """A note on a project, by a member. Deleted with the project (or the tenant)."""

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name="comments")
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    # Kept as text so the comment still says who wrote it after the account is deleted.
    author_username = models.CharField(max_length=150)
    body = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)
    edited_at = models.DateTimeField(null=True, blank=True)
    # How many people its mentions have told, over all its edits (MAX_MENTIONS at most).
    mentions_sent = models.PositiveSmallIntegerField(default=0, editable=False)

    class Meta:
        indexes = [models.Index(fields=["project", "id"], name="comment_project_id_idx")]

    def __str__(self) -> str:
        return f"Comment {self.pk} on {self.project_id} by {self.author_username}"

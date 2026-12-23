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
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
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

    def __str__(self) -> str:
        return self.name

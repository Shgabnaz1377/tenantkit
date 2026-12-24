from django.conf import settings
from django.db import models

from tenancy.models import TenantScopedModel


class AuditEvent(TenantScopedModel):
    """Who did what in a tenant, and when. Append-only from the app's point of view."""

    class Action(models.TextChoices):
        MEMBER_INVITED = "member.invited", "Member invited"
        INVITATION_REVOKED = "invitation.revoked", "Invitation withdrawn"
        MEMBER_JOINED = "member.joined", "Member joined"
        INVITE_LINK_CREATED = "invite_link.created", "Invite link made"
        INVITE_LINK_REVOKED = "invite_link.revoked", "Invite link revoked"
        MEMBER_ROLE_CHANGED = "member.role_changed", "Member role changed"
        MEMBER_REMOVED = "member.removed", "Member removed"
        MEMBER_LEFT = "member.left", "Member left"
        THEME_UPDATED = "theme.updated", "Theme updated"
        PROJECT_CREATED = "project.created", "Project created"
        PROJECT_UPDATED = "project.updated", "Project changed"
        PROJECT_TRASHED = "project.trashed", "Project moved to the trash"
        PROJECT_RESTORED = "project.restored", "Project restored"
        PROJECT_DELETED = "project.deleted", "Project deleted for good"
        PROJECT_OWNER_CHANGED = "project.owner_changed", "Project handed to someone else"
        PROJECTS_EXPORTED = "project.exported", "Projects downloaded as CSV"
        MEMBERS_EXPORTED = "member.exported", "Member list downloaded as CSV"
        COMMENT_DELETED = "comment.deleted", "Comment removed by an admin"
        TENANT_CLOSED = "tenant.closed", "Tenant closed"
        TENANT_EXPORTED = "tenant.exported", "Tenant data exported"
        PLAN_CHANGED = "tenant.plan_changed", "Plan changed"
        TWO_FACTOR_REQUIRED = "tenant.two_factor_required", "Two-factor made required"
        TWO_FACTOR_OPTIONAL = "tenant.two_factor_optional", "Two-factor made optional"
        AUDIT_EXPORTED = "audit.exported", "Activity log downloaded"
        API_KEY_CREATED = "api_key.created", "API key created"
        API_KEY_REVOKED = "api_key.revoked", "API key revoked"
        API_KEY_RENAMED = "api_key.renamed", "API key renamed"
        WEBHOOK_CREATED = "webhook.created", "Webhook added"
        WEBHOOK_UPDATED = "webhook.updated", "Webhook changed"
        WEBHOOK_DELETED = "webhook.deleted", "Webhook removed"
        WEBHOOK_SECRET_ROTATED = "webhook.secret_rotated", "Webhook secret rotated"
        WEBHOOK_DISABLED = "webhook.disabled", "Webhook turned off after failures"

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    # Kept as text so the log still reads correctly after the user is deleted.
    actor_username = models.CharField(max_length=150, blank=True)
    action = models.CharField(max_length=40, choices=Action.choices)
    target_type = models.CharField(max_length=40, blank=True)
    target_id = models.CharField(max_length=64, blank=True)
    target_repr = models.CharField(max_length=200, blank=True)
    data = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta(TenantScopedModel.Meta):
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["tenant", "-created_at"], name="audit_tenant_recent_idx"),
            # The API pages by id (config.pagination).
            models.Index(fields=["tenant", "-id"], name="audit_tenant_id_idx"),
            # One thing's history (a project's, say), newest first.
            models.Index(
                fields=["tenant", "target_type", "target_id", "-id"], name="audit_target_idx"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.actor_username or 'system'} {self.action} {self.target_repr}".strip()

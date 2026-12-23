from django.contrib import admin

from .models import AuditEvent


@admin.register(AuditEvent)
class AuditEventAdmin(admin.ModelAdmin):
    """Read-only, cross-tenant view for operators."""

    list_display = ["created_at", "tenant", "actor_username", "action", "target_repr"]
    list_filter = ["action", "tenant"]
    search_fields = ["actor_username", "target_repr"]

    def get_queryset(self, request):
        return AuditEvent.all_tenants.select_related("tenant")

    def has_add_permission(self, request) -> bool:
        return False

    def has_change_permission(self, request, obj=None) -> bool:
        return False

    def has_delete_permission(self, request, obj=None) -> bool:
        # Retention is the prune_audit_log task's job; nobody edits history by hand.
        return False

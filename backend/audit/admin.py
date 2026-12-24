from django.contrib import admin
from django.contrib.admin import ActionLocation
from django.core.exceptions import PermissionDenied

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

    def get_actions(self, request, action_location=ActionLocation.CHANGE_LIST):
        # Retention is the prune_audit_log task's job; nobody edits history by hand.
        actions = super().get_actions(request, action_location)
        actions.pop("delete_selected", None)
        return actions

    def has_delete_permission(self, request, obj=None) -> bool:
        # Django's admin asks this when a superuser deletes a tenant (the events
        # cascade with it); refusing would make tenants undeletable from the admin.
        # Deleting events on their own is blocked in delete_view and get_actions.
        return request.user.is_superuser

    def delete_view(self, request, object_id, extra_context=None):
        raise PermissionDenied("Audit events are removed by retention, not by hand.")

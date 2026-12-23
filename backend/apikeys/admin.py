from django.contrib import admin

from .models import ApiKey


@admin.register(ApiKey)
class ApiKeyAdmin(admin.ModelAdmin):
    list_display = ["name", "prefix", "user", "tenant", "read_only", "last_used_at", "expires_at"]
    list_filter = ["read_only", "tenant"]
    search_fields = ["name", "prefix", "user__username"]
    fields = [
        "name",
        "prefix",
        "user",
        "tenant",
        "read_only",
        "created_at",
        "last_used_at",
        "expires_at",
    ]
    readonly_fields = fields  # Never shows the hash; revoke by deleting.

    def get_queryset(self, request):
        return ApiKey.all_tenants.select_related("user", "tenant")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

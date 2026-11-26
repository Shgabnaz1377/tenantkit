from django.contrib import admin

from .models import Project


@admin.register(Project)
class ProjectAdmin(admin.ModelAdmin):
    """Cross-tenant view for operators. Projects are created through the API."""

    list_display = ["name", "tenant", "status", "owner", "updated_at"]
    list_filter = ["tenant", "status"]
    search_fields = ["name"]
    readonly_fields = ["tenant", "owner", "created_at", "updated_at"]

    def get_queryset(self, request):
        return Project.all_tenants.select_related("tenant", "owner")

    def has_add_permission(self, request) -> bool:
        return False

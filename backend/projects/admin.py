from django import forms
from django.contrib import admin

from .models import Project
from .names import live_named


class ProjectAdminForm(forms.ModelForm):
    class Meta:
        model = Project
        fields = ["name", "description", "status", "due_on", "deleted_at"]

    def validate_constraints(self):
        # Django checks the model's constraints with its default manager, which
        # needs a tenant: without one, every save in the admin was a server error.
        from tenancy.context import tenant_context

        with tenant_context(self.instance.tenant):
            super().validate_constraints()

    def clean(self):
        # ``tenant`` is read-only here, so Django leaves out the per-tenant name
        # constraint, and the database would answer a clash with a server error.
        data = super().clean()
        name = data.get("name", self.instance.name)
        deleted_at = data.get("deleted_at", self.instance.deleted_at)
        if name and deleted_at is None:
            clash = live_named(
                Project.all_tenants.filter(tenant_id=self.instance.tenant_id), name
            ).exclude(pk=self.instance.pk)
            if clash.exists():
                self.add_error("name", "Another live project in this tenant has this name.")
        return data


@admin.register(Project)
class ProjectAdmin(admin.ModelAdmin):
    """Cross-tenant view for operators. Projects are created through the API."""

    form = ProjectAdminForm

    list_display = ["name", "tenant", "status", "owner", "updated_at"]
    list_filter = ["tenant", "status"]
    search_fields = ["name"]
    readonly_fields = ["tenant", "owner", "created_at", "updated_at"]

    def get_queryset(self, request):
        return Project.all_tenants.select_related("tenant", "owner")

    def has_add_permission(self, request) -> bool:
        return False

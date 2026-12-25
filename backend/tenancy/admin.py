from django import forms
from django.conf import settings
from django.contrib import admin

from . import plans
from .models import Membership, Tenant, TenantTheme


class TenantForm(forms.ModelForm):
    plan = forms.ChoiceField(choices=())

    class Meta:
        model = Tenant
        fields = "__all__"  # noqa: DJ007

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        choices = [(name, p.get("label", name)) for name, p in settings.PLANS.items()]
        current = self.instance.plan if self.instance.pk else None
        if current and current not in settings.PLANS:
            choices.append((current, f"{current} (no longer defined)"))
        self.fields["plan"].choices = choices
        self.fields["plan"].initial = current or settings.DEFAULT_PLAN


def _withdraw(request, membership, **why):
    """Withdraw the invitations ``membership``'s user may no longer send, now that an
    operator changed or removed it here. The API's role changes and removals do the
    same, or those would hold seats and show as pending though nobody could accept
    them."""
    from .context import no_tenant
    from .members import withdraw_unbacked_invitations

    with no_tenant():
        withdraw_unbacked_invitations(
            membership.tenant, membership.user, actor=request.user, by_operator=True, **why
        )


class MembershipInline(admin.TabularInline):
    model = Membership
    extra = 0
    autocomplete_fields = ["user"]


class TenantThemeInline(admin.StackedInline):
    model = TenantTheme
    can_delete = False


@admin.register(Tenant)
class TenantAdmin(admin.ModelAdmin):
    form = TenantForm
    list_display = ["slug", "name", "plan", "is_active", "closed_at", "created_at", "onboarded_at"]
    list_filter = ["is_active", "plan"]
    search_fields = ["slug", "name"]
    readonly_fields = ["created_at", "onboarded_at", "closed_at"]
    inlines = [TenantThemeInline, MembershipInline]

    def save_model(self, request, obj, form, change):
        new_plan = obj.plan
        if change and "plan" in form.changed_data:
            obj.plan = form.initial["plan"]  # Saved as before; change_plan moves it.
            super().save_model(request, obj, form, change)
            plans.change_plan(obj, new_plan, actor=request.user)
        else:
            super().save_model(request, obj, form, change)

    def save_formset(self, request, form, formset, change):
        super().save_formset(request, form, formset, change)
        if formset.model is Membership:
            for membership, _ in formset.changed_objects:
                _withdraw(request, membership, role_changed=True)
            for membership in formset.deleted_objects:
                _withdraw(request, membership, member_left=True)


@admin.register(Membership)
class MembershipAdmin(admin.ModelAdmin):
    list_display = ["user", "tenant", "role", "created_at"]
    list_filter = ["role", "tenant"]
    search_fields = ["user__username", "tenant__slug"]

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        if change:
            _withdraw(request, obj, role_changed=True)

    def delete_model(self, request, obj):
        super().delete_model(request, obj)
        _withdraw(request, obj, member_left=True)

    def delete_queryset(self, request, queryset):
        removed = list(queryset.select_related("tenant", "user"))
        super().delete_queryset(request, queryset)
        for membership in removed:
            _withdraw(request, membership, member_left=True)

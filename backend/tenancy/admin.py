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


@admin.register(Membership)
class MembershipAdmin(admin.ModelAdmin):
    list_display = ["user", "tenant", "role", "created_at"]
    list_filter = ["role", "tenant"]
    search_fields = ["user__username", "tenant__slug"]

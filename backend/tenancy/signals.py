from django.dispatch import Signal

# Sent once per tenant by the onboarding task, with the tenant active, so other
# apps can seed their own defaults without tenancy importing them.
# Receivers get: sender=Tenant, tenant=<Tenant>.
tenant_onboarding = Signal()

# Sent by the seed_demo command once per demo tenant, with the tenant active,
# so other apps can add example data. Receivers must be safe to run again.
# Receivers get: sender=Tenant, tenant=<Tenant>, users={username: User}.
demo_seeding = Signal()

# Sent when an owner exports the tenant's data, with the tenant active. Each
# receiver returns ``(section_name, json_ready_data)``; the export puts every
# section under its name. Receivers get: sender=Tenant, tenant=<Tenant>.
tenant_export = Signal()

# Sent when a user downloads their own data, with no tenant active (the
# receiver reaches every tenant through ``all_tenants``). Each receiver returns
# ``(section_name, json_ready_data)``. Receivers get: sender=User, user=<User>,
# tenant_ids=<ids of the tenants the user still belongs to>; rows in any other
# tenant must stay out.
account_export = Signal()

# Sent by ``tenancy.plans.change_plan`` (used by the Django admin and
# ``manage.py set_plan``; call it from billing code too) after a plan changes.
# Receivers get: sender=Tenant, tenant=<Tenant>, old=<plan name>, new=<plan name>.
plan_changed = Signal()

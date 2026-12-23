from django.dispatch import Signal

# Sent once per tenant by the onboarding task, with the tenant active, so other
# apps can seed their own defaults without tenancy importing them.
# Receivers get: sender=Tenant, tenant=<Tenant>.
tenant_onboarding = Signal()

# Sent by the seed_demo command once per demo tenant, with the tenant active,
# so other apps can add example data. Receivers must be safe to run again.
# Receivers get: sender=Tenant, tenant=<Tenant>, users={username: User}.
demo_seeding = Signal()

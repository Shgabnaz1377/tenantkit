from django.dispatch import Signal

# Sent once per tenant by the onboarding task, with the tenant active, so other
# apps can seed their own defaults without tenancy importing them.
# Receivers get: sender=Tenant, tenant=<Tenant>.
tenant_onboarding = Signal()

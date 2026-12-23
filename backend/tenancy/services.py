from django.db import transaction

from .models import Membership, Tenant
from .tasks import onboard_tenant


def create_tenant(owner, *, slug: str, name: str) -> Membership:
    """Create a tenant with ``owner`` as its first owner and queue onboarding.

    Must run inside a transaction: onboarding is only enqueued once the rows
    are committed, or the worker might look for a tenant that isn't there yet.
    """
    tenant = Tenant.objects.create(slug=slug, name=name)
    membership = Membership.objects.create(user=owner, tenant=tenant, role=Membership.Role.OWNER)
    transaction.on_commit(lambda: onboard_tenant.delay(tenant.pk))
    return membership

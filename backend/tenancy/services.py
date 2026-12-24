from .models import Membership, Tenant
from .tasks import onboard_tenant


def create_tenant(owner, *, slug: str, name: str) -> Membership:
    """Create a tenant with ``owner`` as its first owner and queue onboarding.

    Must run inside a transaction: onboarding is only enqueued once the rows
    are committed, or the worker might look for a tenant that isn't there yet.
    """
    tenant = Tenant.objects.create(slug=slug, name=name)
    membership = Membership.objects.create(user=owner, tenant=tenant, role=Membership.Role.OWNER)
    from accounts.emails import queue

    # Through queue(): a broker that is down is logged, not a 500 for a tenant
    # that was made (and it would drop the other commit hooks, the verification
    # mail among them).
    queue(onboard_tenant, tenant.pk)
    return membership

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction

from tenancy.models import Membership, Tenant, TenantTheme
from tenancy.tasks import onboard_tenant

DEMO_TENANTS = [
    {
        "slug": "acme",
        "name": "Acme Robotics",
        "theme": {
            "primary_color": "#E11D48",
            "secondary_color": "#F59E0B",
            "background_color": "#FFF7ED",
            "text_color": "#1C1917",
            "font_family": "Georgia, 'Times New Roman', serif",
        },
    },
    {
        "slug": "globex",
        "name": "Globex Logistics",
        "theme": {
            "primary_color": "#059669",
            "secondary_color": "#2563EB",
            "background_color": "#F0FDF4",
            "text_color": "#052E16",
            "font_family": "Verdana, Geneva, sans-serif",
        },
    },
]

# username -> {tenant slug: role}
DEMO_USERS = {
    "alice": {"acme": Membership.Role.OWNER, "globex": Membership.Role.MEMBER},
    "bob": {"globex": Membership.Role.OWNER},
}


class Command(BaseCommand):
    help = "Create demo tenants (acme, globex) and users (alice, bob). Safe to re-run."

    def add_arguments(self, parser):
        parser.add_argument("--password", default="tenantkit-demo")

    @transaction.atomic
    def handle(self, *args, password: str, **options):
        user_model = get_user_model()
        tenants = {}
        for spec in DEMO_TENANTS:
            tenant, _ = Tenant.objects.update_or_create(
                slug=spec["slug"], defaults={"name": spec["name"]}
            )
            TenantTheme.objects.update_or_create(tenant=tenant, defaults=spec["theme"])
            tenants[tenant.slug] = tenant

        for username, roles in DEMO_USERS.items():
            user, created = user_model.objects.get_or_create(
                username=username, defaults={"email": f"{username}@example.com"}
            )
            if created or not user.has_usable_password():
                user.set_password(password)
                user.save()
            for slug, role in roles.items():
                Membership.objects.update_or_create(
                    user=user, tenant=tenants[slug], defaults={"role": role}
                )

        for tenant in tenants.values():
            # Run inline: the demo should work without a worker running.
            onboard_tenant.apply(args=[tenant.pk])

        self.stdout.write(
            self.style.SUCCESS(
                f"Demo ready. Log in as alice or bob with password '{password}'. "
                "alice belongs to acme and globex, bob only to globex."
            )
        )

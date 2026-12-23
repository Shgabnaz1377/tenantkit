from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction

from accounts.emails import mark_verified
from tenancy import members
from tenancy.context import tenant_context
from tenancy.models import Invitation, Membership, Tenant, TenantTheme
from tenancy.signals import demo_seeding
from tenancy.tasks import onboard_tenant

DEMO_TENANTS = [
    {
        "slug": "acme",
        "name": "Acme Robotics",
        "plan": "team",
        "theme": {
            "primary_color": "#E11D48",
            "secondary_color": "#F59E0B",
            "background_color": "#FFF7ED",
            "text_color": "#1C1917",
            "font_family": "Georgia, 'Times New Roman', serif",
        },
    },
    {
        "slug": "initech",
        "name": "Initech",
        "theme": {
            "primary_color": "#7C3AED",
            "secondary_color": "#DB2777",
            "background_color": "#FAF5FF",
            "text_color": "#1E1B4B",
            "font_family": "'Trebuchet MS', Helvetica, sans-serif",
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
    "carol": {"initech": Membership.Role.OWNER},
}


class Command(BaseCommand):
    help = (
        "Create demo tenants (acme, globex, initech), users (alice, bob, carol), example "
        "projects and a pending invitation. Safe to re-run."
    )

    def add_arguments(self, parser):
        parser.add_argument("--password", default="tenantkit-demo")

    @transaction.atomic
    def handle(self, *args, password: str, **options):
        user_model = get_user_model()
        tenants = {}
        for spec in DEMO_TENANTS:
            defaults = {"name": spec["name"]}
            if "plan" in spec:
                defaults["plan"] = spec["plan"]
            tenant, _ = Tenant.objects.update_or_create(slug=spec["slug"], defaults=defaults)
            TenantTheme.objects.update_or_create(tenant=tenant, defaults=spec["theme"])
            tenants[tenant.slug] = tenant

        for username, roles in DEMO_USERS.items():
            user, created = user_model.objects.get_or_create(
                username=username, defaults={"email": f"{username}@example.com"}
            )
            if created or not user.has_usable_password():
                user.set_password(password)
                user.save()
            mark_verified(user)  # Demo addresses are example.com; nobody can confirm them.
            for slug, role in roles.items():
                Membership.objects.update_or_create(
                    user=user, tenant=tenants[slug], defaults={"role": role}
                )

        for tenant in tenants.values():
            # Run inline: the demo should work without a worker running.
            onboard_tenant.apply(args=[tenant.pk])
        users = {u.username: u for u in user_model.objects.filter(username__in=DEMO_USERS)}
        for tenant in tenants.values():
            with tenant_context(tenant):
                demo_seeding.send(sender=Tenant, tenant=tenant, users=users)

        # A pending invitation, so the invitation flow can be tried at once:
        # sign in as carol and accept it on the Tenants page.
        alice_in_acme = Membership.objects.get(user=users["alice"], tenant=tenants["acme"])
        with tenant_context(tenants["acme"]):
            if not Invitation.objects.filter(identifier="carol").exists() and not (
                Membership.objects.filter(user=users["carol"], tenant=tenants["acme"]).exists()
            ):
                members.invite(alice_in_acme, "carol", Membership.Role.ADMIN)

        self.stdout.write(
            self.style.SUCCESS(
                f"Demo ready. Password for everyone: '{password}'. alice: owner of acme, "
                "member of globex. bob: owner of globex. carol: owner of initech, with a "
                "pending invitation to acme."
            )
        )

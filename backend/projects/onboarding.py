from .models import Project

WELCOME_PROJECT = "Welcome to tenantkit"
WELCOME_DESCRIPTION = (
    "This project was created by the onboarding task. Everything you see on this "
    "page belongs to the current tenant only: switch tenant to see different data."
)


def seed_welcome_project(sender, tenant, **kwargs) -> None:
    """``tenant_onboarding`` receiver. Runs with ``tenant`` active."""
    Project.objects.get_or_create(
        name=WELCOME_PROJECT, deleted_at__isnull=True, defaults={"description": WELCOME_DESCRIPTION}
    )


# name, status, description, owner (a demo username or None), per tenant slug
DEMO_PROJECTS = {
    "acme": [
        ("Rocket skates v2", Project.Status.ACTIVE, "Lighter frame, same top speed.", "alice"),
        ("Giant magnet", Project.Status.ACTIVE, "Works on anvils. Mostly.", "alice"),
        ("Portable hole", Project.Status.DONE, "Shipped to one very happy customer.", "alice"),
        ("Earthquake pills", Project.Status.ARCHIVED, "Recalled. Do not ask.", None),
    ],
    "globex": [
        ("Route planner", Project.Status.ACTIVE, "Fewer empty return trips.", "bob"),
        ("Cold-chain sensors", Project.Status.ACTIVE, "Alert when a reefer warms up.", "bob"),
        ("Depot in Lisbon", Project.Status.DONE, "Opened in March.", "alice"),
    ],
}


def seed_demo_projects(sender, tenant, users, **kwargs) -> None:
    """``demo_seeding`` receiver: a few projects in every status. Runs with ``tenant`` active."""
    from audit.log import Action, record

    for name, status, description, owner in DEMO_PROJECTS.get(tenant.slug, []):
        project, created = Project.objects.get_or_create(
            name=name,
            deleted_at__isnull=True,  # A trashed copy doesn't count as there.
            defaults={"status": status, "description": description, "owner": users.get(owner)},
        )
        if created:
            record(tenant, Action.PROJECT_CREATED, actor=users.get(owner), target=project)

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from tenancy import plans
from tenancy.models import Tenant


class Command(BaseCommand):
    help = "Move a tenant to another plan (see PLANS in the settings)."

    def add_arguments(self, parser):
        parser.add_argument("tenant", help="The tenant's slug.")
        parser.add_argument("plan", choices=list(settings.PLANS))

    def handle(self, *args, tenant, plan, **options):
        try:
            target = Tenant.objects.get(slug=tenant)
        except Tenant.DoesNotExist:
            raise CommandError(f"No tenant {tenant!r}.") from None
        if plans.change_plan(target, plan):
            self.stdout.write(f"{target.slug} is now on {plans.label(target)}.")
        else:
            self.stdout.write(f"{target.slug} was already on {plans.label(target)}.")
        for resource, numbers in plans.usage(target).items():
            if numbers["limit"] is not None and numbers["used"] > numbers["limit"]:
                self.stdout.write(
                    self.style.WARNING(
                        f"Over the limit: {numbers['used']} {resource} of {numbers['limit']}. "
                        "Nothing was removed; no more can be added."
                    )
                )

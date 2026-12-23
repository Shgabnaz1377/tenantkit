import tenancy.models
from django.db import migrations, models


class Migration(migrations.Migration):
    """Tenants that exist already go on "unlimited", so upgrading tightens no one's
    limits; new tenants get DEFAULT_PLAN. Use ``set_plan`` to move them after."""

    dependencies = [
        ("tenancy", "0004_tenant_closed"),
    ]

    operations = [
        migrations.AddField(
            model_name="tenant",
            name="plan",
            field=models.CharField(default="unlimited", max_length=30),
        ),
        migrations.AlterField(
            model_name="tenant",
            name="plan",
            field=models.CharField(default=tenancy.models.default_plan, max_length=30),
        ),
    ]

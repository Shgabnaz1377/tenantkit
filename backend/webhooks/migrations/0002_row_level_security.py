from django.db import migrations

from tenancy.rls import EnableRowLevelSecurity


class Migration(migrations.Migration):
    dependencies = [("webhooks", "0001_initial")]

    operations = [
        EnableRowLevelSecurity("webhooks_endpoint"),
        EnableRowLevelSecurity("webhooks_delivery"),
    ]

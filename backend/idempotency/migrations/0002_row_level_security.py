from django.db import migrations

from tenancy.rls import EnableRowLevelSecurity


class Migration(migrations.Migration):
    dependencies = [("idempotency", "0001_initial")]

    operations = [EnableRowLevelSecurity("idempotency_idempotencykey")]

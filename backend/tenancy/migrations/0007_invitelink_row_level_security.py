from django.db import migrations

from tenancy.rls import EnableRowLevelSecurity


class Migration(migrations.Migration):
    dependencies = [("tenancy", "0006_invitelink")]

    operations = [EnableRowLevelSecurity("tenancy_invitelink")]

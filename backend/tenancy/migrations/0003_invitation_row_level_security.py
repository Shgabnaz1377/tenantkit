from django.db import migrations

from tenancy.rls import EnableRowLevelSecurity


class Migration(migrations.Migration):
    dependencies = [("tenancy", "0002_invitation")]

    operations = [EnableRowLevelSecurity("tenancy_invitation")]

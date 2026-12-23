from django.db import migrations

from tenancy.rls import EnableRowLevelSecurity


class Migration(migrations.Migration):
    dependencies = [("projects", "0001_initial")]

    operations = [EnableRowLevelSecurity("projects_project")]

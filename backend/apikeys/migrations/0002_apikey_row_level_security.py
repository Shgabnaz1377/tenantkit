from django.db import migrations

from tenancy.rls import EnableRowLevelSecurity


class Migration(migrations.Migration):
    dependencies = [("apikeys", "0001_initial")]

    operations = [EnableRowLevelSecurity("apikeys_apikey")]

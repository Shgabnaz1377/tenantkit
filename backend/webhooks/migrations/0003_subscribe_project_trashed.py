from django.db import migrations


def add_trashed(apps, schema_editor):
    """Deleting a project now records project.trashed; project.deleted comes only
    when it is purged. Endpoints that asked for project.deleted get the new event
    too, so they still hear about a delete when it happens."""
    Endpoint = apps.get_model("webhooks", "Endpoint")
    for endpoint in Endpoint._base_manager.all():  # Every tenant: no scoping here.
        if "project.deleted" in endpoint.events and "project.trashed" not in endpoint.events:
            endpoint.events = sorted({*endpoint.events, "project.trashed", "project.restored"})
            endpoint.save(update_fields=["events"])


class Migration(migrations.Migration):
    dependencies = [("webhooks", "0002_row_level_security")]

    operations = [migrations.RunPython(add_trashed, migrations.RunPython.noop)]

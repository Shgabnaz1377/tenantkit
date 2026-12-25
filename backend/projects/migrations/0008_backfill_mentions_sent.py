"""Count what each existing comment's mentions have told, so the cap on how many
people one comment can tell (projects.mentions.MAX_MENTIONS) holds for comments
made before ``mentions_sent`` was added. Runs with no tenant active, so
row-level security steps aside."""

from django.db import migrations
from django.db.models import Count

MAX_MENTIONS = 20  # projects.mentions.MAX_MENTIONS when this was written.


def backfill(apps, schema_editor):
    comment = apps.get_model("projects", "Comment")
    notification = apps.get_model("notifications", "Notification")
    told = (
        notification._base_manager.filter(kind="mention", comment__isnull=False)
        .values("comment_id")
        .annotate(n=Count("id"))
    )
    for row in told.iterator():
        comment._base_manager.filter(pk=row["comment_id"]).update(
            mentions_sent=min(row["n"], MAX_MENTIONS)
        )


class Migration(migrations.Migration):
    dependencies = [
        ("projects", "0007_comment_mentions_sent"),
        ("notifications", "0005_expiry_warning"),
    ]

    operations = [migrations.RunPython(backfill, migrations.RunPython.noop)]

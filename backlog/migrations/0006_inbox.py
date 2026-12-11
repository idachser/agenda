from django.db import migrations

INBOX_SLUG = "inbox"
INBOX_PREFIX = "INBOX"


def create_inbox(apps, schema_editor):
    Project = apps.get_model("backlog", "Project")
    # The exact slug first: renaming "Inbox" next to an existing "inbox" would clash.
    existing = (
        Project.objects.filter(slug=INBOX_SLUG).first()
        or Project.objects.filter(slug__iexact=INBOX_SLUG).first()
    )
    if existing is not None:
        existing.slug = INBOX_SLUG
        existing.archived = False
        existing.save(update_fields=["slug", "archived"])
        return
    holder = Project.objects.filter(key_prefix=INBOX_PREFIX).first()
    if holder is not None:
        raise RuntimeError(
            f"Project {holder.slug!r} uses the key prefix {INBOX_PREFIX}, which the Inbox "
            "needs. Give that project the slug 'inbox' to make it the Inbox, or another key "
            "prefix if it has no items yet, and migrate again."
        )
    # The historical model has no custom save(), so the prefix is set here.
    Project.objects.create(
        name="Inbox",
        slug=INBOX_SLUG,
        key_prefix=INBOX_PREFIX,
        color="#0891b2",
        description=(
            "Items that belong to no project yet. Move one to its project with update_item "
            "once it does."
        ),
    )


class Migration(migrations.Migration):
    dependencies = [
        ("backlog", "0005_itemkeyalias"),
    ]

    operations = [
        migrations.RunPython(create_inbox, migrations.RunPython.noop),
    ]

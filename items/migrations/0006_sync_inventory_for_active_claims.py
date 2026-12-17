from django.db import migrations


def mark_items_under_review(apps, schema_editor):
    database = schema_editor.connection.alias
    ClaimRequest = apps.get_model("items", "ClaimRequest")
    FoundItemInventory = apps.get_model("items", "FoundItemInventory")
    active_item_ids = ClaimRequest.objects.using(database).filter(
        status__in=("Beklemede", "Onaylandı")
    ).values("item_id")
    FoundItemInventory.objects.using(database).filter(
        pk__in=active_item_ids,
        status="Beklemede",
    ).update(status="İnceleniyor")


class Migration(migrations.Migration):

    dependencies = [
        ("items", "0005_claimrequest_decision_fields"),
    ]

    operations = [
        migrations.RunPython(mark_items_under_review, migrations.RunPython.noop),
    ]

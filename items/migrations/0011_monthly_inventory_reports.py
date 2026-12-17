from collections import defaultdict

from django.db import migrations, models
from django.utils import timezone


def backfill_monthly_reports(apps, schema_editor):
    FoundItemInventory = apps.get_model("items", "FoundItemInventory")
    ClaimRequest = apps.get_model("items", "ClaimRequest")
    MonthlyInventoryReport = apps.get_model("items", "MonthlyInventoryReport")
    database = schema_editor.connection.alias
    counts = defaultdict(
        lambda: {
            "inventory_created_count": 0,
            "approved_count": 0,
            "delivered_count": 0,
        }
    )

    def month_for(value):
        if value is None:
            return None
        if timezone.is_aware(value):
            value = timezone.localtime(value)
        return value.date().replace(day=1)

    for created_at in FoundItemInventory.objects.using(database).values_list(
        "created_at", flat=True
    ):
        month = month_for(created_at)
        if month:
            counts[month]["inventory_created_count"] += 1

    for decided_at in ClaimRequest.objects.using(database).filter(
        status="Onaylandı", decided_at__isnull=False
    ).values_list("decided_at", flat=True):
        month = month_for(decided_at)
        if month:
            counts[month]["approved_count"] += 1

    for delivered_at in FoundItemInventory.objects.using(database).filter(
        delivered_at__isnull=False
    ).values_list("delivered_at", flat=True):
        month = month_for(delivered_at)
        if month:
            counts[month]["delivered_count"] += 1

    MonthlyInventoryReport.objects.using(database).bulk_create(
        [
            MonthlyInventoryReport(month=month, **values)
            for month, values in counts.items()
        ]
    )


class Migration(migrations.Migration):
    dependencies = [("items", "0010_status_display_labels")]

    operations = [
        migrations.CreateModel(
            name="MonthlyInventoryReport",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("month", models.DateField(unique=True, verbose_name="Rapor Ayı")),
                (
                    "inventory_created_count",
                    models.PositiveIntegerField(default=0, verbose_name="Envantere Eklenen"),
                ),
                (
                    "approved_count",
                    models.PositiveIntegerField(default=0, verbose_name="Onaylanan Talepler"),
                ),
                (
                    "delivered_count",
                    models.PositiveIntegerField(default=0, verbose_name="Teslim Edilen Eşyalar"),
                ),
                (
                    "created_at",
                    models.DateTimeField(auto_now_add=True, verbose_name="Oluşturulma Tarihi"),
                ),
                (
                    "updated_at",
                    models.DateTimeField(auto_now=True, verbose_name="Güncellenme Tarihi"),
                ),
            ],
            options={
                "verbose_name": "Aylık Envanter Raporu",
                "verbose_name_plural": "Aylık Envanter Raporları",
                "ordering": ["-month"],
            },
        ),
        migrations.RunPython(backfill_monthly_reports, migrations.RunPython.noop),
    ]

from django.db import migrations, models
from django.db.models import F


def backfill_found_at(apps, schema_editor):
    LostItemListing = apps.get_model("items", "LostItemListing")
    FoundItemInventory = apps.get_model("items", "FoundItemInventory")
    LostItemListing.objects.filter(status="Bulundu", found_at__isnull=True).update(
        found_at=F("updated_at")
    )
    FoundItemInventory.objects.filter(status="Bulundu", found_at__isnull=True).update(
        found_at=F("updated_at")
    )


class Migration(migrations.Migration):
    dependencies = [("items", "0008_index_monthly_statistics_timestamps")]

    operations = [
        migrations.AddField(
            model_name="lostitemlisting",
            name="found_at",
            field=models.DateTimeField(
                blank=True,
                db_index=True,
                help_text="Bulundu ilanlarının beş saat sonra kalıcı silinmesi için kullanılır.",
                null=True,
                verbose_name="Bulundu Olarak İşaretlenme Tarihi",
            ),
        ),
        migrations.AddField(
            model_name="founditeminventory",
            name="found_at",
            field=models.DateTimeField(
                blank=True,
                db_index=True,
                help_text="Bulundu ilanlarının beş saat sonra akıştan kaldırılması için kullanılır.",
                null=True,
                verbose_name="Bulundu Olarak İşaretlenme Tarihi",
            ),
        ),
        migrations.AlterField(
            model_name="founditeminventory",
            name="status",
            field=models.CharField(
                choices=[
                    ("Beklemede", "Beklemede"),
                    ("İnceleniyor", "İnceleniyor"),
                    ("Bulundu", "Bulundu"),
                    ("Teslim Edildi", "Teslim Edildi"),
                ],
                db_index=True,
                default="Beklemede",
                max_length=30,
                verbose_name="Eşya Durumu",
            ),
        ),
        migrations.RunPython(backfill_found_at, migrations.RunPython.noop),
    ]

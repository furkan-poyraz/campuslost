from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("items", "0009_found_listing_expiry")]

    operations = [
        migrations.AlterField(
            model_name="lostitemlisting",
            name="status",
            field=models.CharField(
                choices=[
                    ("Aktif İlan", "Aktif İlan"),
                    ("İnceleniyor", "İnceleniyor"),
                    ("Bulundu", "Sahibine Teslim Edildi"),
                ],
                db_index=True,
                default="Aktif İlan",
                max_length=30,
                verbose_name="Durum",
            ),
        ),
        migrations.AlterField(
            model_name="founditeminventory",
            name="status",
            field=models.CharField(
                choices=[
                    ("Beklemede", "Beklemede"),
                    ("İnceleniyor", "İnceleniyor"),
                    ("Bulundu", "Sahibine Teslim Edildi"),
                    ("Teslim Edildi", "Teslim Edildi"),
                ],
                db_index=True,
                default="Beklemede",
                max_length=30,
                verbose_name="Eşya Durumu",
            ),
        ),
    ]

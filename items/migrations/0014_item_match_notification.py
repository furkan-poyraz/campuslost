from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("items", "0013_claim_reason_exact_auto_rejection"),
    ]

    operations = [
        migrations.CreateModel(
            name="ItemMatchNotification",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True, verbose_name="Oluşturulma Tarihi")),
                ("read_at", models.DateTimeField(blank=True, db_index=True, null=True, verbose_name="Okunma Tarihi")),
                ("found_item", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="match_notifications", to="items.founditeminventory")),
                ("lost_listing", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="match_notifications", to="items.lostitemlisting")),
                ("recipient", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="item_match_notifications", to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "verbose_name": "Eşya Benzerlik Bildirimi",
                "verbose_name_plural": "Eşya Benzerlik Bildirimleri",
                "ordering": ["-created_at", "-id"],
            },
        ),
        migrations.AddConstraint(
            model_name="itemmatchnotification",
            constraint=models.UniqueConstraint(fields=("lost_listing", "found_item"), name="uniq_notification_per_item_match"),
        ),
        migrations.AddIndex(
            model_name="itemmatchnotification",
            index=models.Index(fields=["recipient", "read_at", "-created_at"], name="itmnot_rec_read_created_idx"),
        ),
    ]

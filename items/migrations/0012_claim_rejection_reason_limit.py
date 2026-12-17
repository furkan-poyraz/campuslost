from django.db import migrations, models
from django.db.models.functions import Length
from django.db.models.lookups import LessThanOrEqual


class Migration(migrations.Migration):
    dependencies = [("items", "0011_monthly_inventory_reports")]

    operations = [
        migrations.RemoveConstraint(
            model_name="claimrequest",
            name="claim_reason_lte_140",
        ),
        migrations.AlterField(
            model_name="claimrequest",
            name="rejection_reason",
            field=models.TextField(
                blank=True,
                default="",
                max_length=256,
                verbose_name="Ret Gerekçesi",
            ),
        ),
        migrations.AddConstraint(
            model_name="claimrequest",
            constraint=models.CheckConstraint(
                condition=LessThanOrEqual(Length("rejection_reason"), 256),
                name="claim_reason_lte_256",
            ),
        ),
    ]

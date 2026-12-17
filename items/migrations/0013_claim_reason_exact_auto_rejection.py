from django.db import migrations, models
from django.db.models.functions import Length
from django.db.models.lookups import LessThanOrEqual


AUTO_REJECTION_REASON = (
    "Bu eşya için başka bir kullanıcının sahiplik talebi güvenlik görevlisi "
    "tarafından onaylanmıştır. Aynı eşya için birden fazla sahiplik talebi "
    "kabul edilemediğinden talebiniz reddedilmiştir."
)


class Migration(migrations.Migration):
    dependencies = [("items", "0012_claim_rejection_reason_limit")]

    operations = [
        migrations.RemoveConstraint(
            model_name="claimrequest",
            name="claim_reason_lte_256",
        ),
        migrations.AddConstraint(
            model_name="claimrequest",
            constraint=models.CheckConstraint(
                condition=(
                    models.Q(rejection_reason=AUTO_REJECTION_REASON)
                    | LessThanOrEqual(Length("rejection_reason"), 140)
                ),
                name="claim_reason_valid_length",
            ),
        ),
    ]

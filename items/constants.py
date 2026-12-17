"""Ortak kategori ve durum sabitleri (Tablo 1)."""

from datetime import timedelta

from django.db import models


FOUND_LISTING_RETENTION = timedelta(hours=5)
MAX_CLAIM_REJECTION_REASON_LENGTH = 256
AUTO_REJECT_OTHER_CLAIM_REASON = (
    "Bu eşya için başka bir kullanıcının sahiplik talebi güvenlik görevlisi tarafından "
    "onaylanmıştır. Aynı eşya için birden fazla sahiplik talebi kabul edilemediğinden "
    "talebiniz reddedilmiştir."
)


class ItemCategory(models.TextChoices):
    ELEKTRONIK = "Elektronik", "Elektronik (Telefon, Kulaklık, Bilgisayar vb.)"
    CUZDAN_KART = "Cüzdan ve Kart", "Cüzdan / Kimlik / Kart"
    ANAHTAR = "Anahtar", "Anahtar"
    CANTA_GIYIM = "Çanta ve Giyim", "Çanta / Giyim / Aksesuar"
    KITAP_KIRTASIYE = "Kitap ve Kırtasiye", "Kitap / Defter / Kırtasiye"
    GOZLUK_SAAT = "Gözlük ve Saat", "Gözlük / Saat"
    DIGER = "Diğer", "Diğer"


class LostListingStatus(models.TextChoices):
    ACTIVE = "Aktif İlan", "Aktif İlan"
    UNDER_REVIEW = "İnceleniyor", "İnceleniyor"
    LOCATED = "Eşya Bulundu", "Bulundu"
    FOUND = "Bulundu", "Sahibine Teslim Edildi"


class InventoryStatus(models.TextChoices):
    PENDING = "Beklemede", "Beklemede"
    ACTIVE = "Aktif İlan", "Aktif İlan"
    UNDER_REVIEW = "İnceleniyor", "İnceleniyor"
    FOUND = "Bulundu", "Sahibine Teslim Edildi"
    DELIVERED = "Teslim Edildi", "Teslim Edildi"


class ClaimStatus(models.TextChoices):
    PENDING = "Beklemede", "Beklemede"
    APPROVED = "Onaylandı", "Onaylandı"
    REJECTED = "Reddedildi", "Reddedildi"


class FoundItemReportStatus(models.TextChoices):
    PENDING = "Beklemede", "Beklemede"
    APPROVED = "Onaylandı", "Onaylandı"


class NotificationType(models.TextChoices):
    ITEM_MATCH = "item_match", "Eşya Benzerliği"
    KH09_DELIVERY = "kh09_delivery", "Teslim Bildirimi"
    FOUND_REPORT_APPROVED = "found_report_approved", "Bulunan Eşya Onayı"


ACTIVE_INVENTORY_STATUSES = (
    InventoryStatus.PENDING,
    InventoryStatus.ACTIVE,
    InventoryStatus.UNDER_REVIEW,
    InventoryStatus.FOUND,
)

ACTIVE_INVENTORY_STATUS_CHOICES = [
    (InventoryStatus.PENDING, InventoryStatus.PENDING.label),
    (InventoryStatus.ACTIVE, InventoryStatus.ACTIVE.label),
    (InventoryStatus.UNDER_REVIEW, InventoryStatus.UNDER_REVIEW.label),
    (InventoryStatus.FOUND, InventoryStatus.FOUND.label),
]


def normalize_choice_value(value, choices):
    """Kullanıcının gönderdiği görünen etiketi, varsa saklanan seçeneğe çevirir."""
    keys = {key for key, _ in choices}
    if value in keys:
        return value
    return {str(label): key for key, label in choices}.get(value, value)

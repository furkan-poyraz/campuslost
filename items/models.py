"""Kayıp eşya ilanı (KH-02) ve bulunan eşya envanter (KH-03, KH-04) modelleri."""

import uuid

from django.conf import settings
from django.db import models
from django.db.models.functions import Length
from django.db.models.lookups import LessThanOrEqual

from campuslost.text_limits import MAX_FREE_TEXT_LENGTH
from items.constants import (
    AUTO_REJECT_OTHER_CLAIM_REASON,
    ClaimStatus,
    FOUND_LISTING_RETENTION,
    FoundItemReportStatus,
    InventoryStatus,
    ItemCategory,
    LostListingStatus,
    MAX_CLAIM_REJECTION_REASON_LENGTH,
    NotificationType,
)


def generate_inventory_code() -> str:
    """Her envanter kaydı için benzersiz kimlik kodu üretir."""
    return f"CL-{uuid.uuid4().hex[:8].upper()}"


class LostItemListing(models.Model):
    """Öğrenci/Personel tarafından oluşturulan kayıp eşya ilanı (KH-02)."""

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="lost_listings",
        verbose_name="İlan Sahibi",
    )
    item_name = models.CharField("Eşya Adı", max_length=MAX_FREE_TEXT_LENGTH)
    category = models.CharField(
        "Kategori",
        max_length=50,
        choices=ItemCategory.choices,
        db_index=True,
    )
    lost_date = models.DateField("Kaybolma Tarihi", db_index=True)
    estimated_location = models.CharField("Tahmini Konum", max_length=MAX_FREE_TEXT_LENGTH)
    description = models.TextField("Açıklama", max_length=MAX_FREE_TEXT_LENGTH)
    status = models.CharField(
        "Durum",
        max_length=30,
        choices=LostListingStatus.choices,
        default=LostListingStatus.ACTIVE,
        db_index=True,
    )
    found_at = models.DateTimeField(
        "Bulundu Olarak İşaretlenme Tarihi",
        blank=True,
        null=True,
        db_index=True,
        help_text="Bulundu ilanlarının beş saat sonra kalıcı silinmesi için kullanılır.",
    )
    created_at = models.DateTimeField("Oluşturulma Tarihi", auto_now_add=True)
    updated_at = models.DateTimeField("Güncellenme Tarihi", auto_now=True)

    class Meta:
        verbose_name = "Kayıp Eşya İlanı"
        verbose_name_plural = "Kayıp Eşya İlanları"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["owner", "-created_at"]),
            models.Index(fields=["status", "category"]),
        ]
        constraints = [
            models.CheckConstraint(
                condition=LessThanOrEqual(
                    Length("item_name"), MAX_FREE_TEXT_LENGTH
                ),
                name="lost_name_lte_140",
            ),
            models.CheckConstraint(
                condition=LessThanOrEqual(
                    Length("estimated_location"), MAX_FREE_TEXT_LENGTH
                ),
                name="lost_location_lte_140",
            ),
            models.CheckConstraint(
                condition=LessThanOrEqual(
                    Length("description"), MAX_FREE_TEXT_LENGTH
                ),
                name="lost_description_lte_140",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.item_name} ({self.status})"

    @property
    def auto_delete_at(self):
        if self.found_at is None:
            return None
        return self.found_at + FOUND_LISTING_RETENTION


class FoundItemInventory(models.Model):
    """Güvenlik Görevlisi tarafından kaydedilen bulunan eşya envanteri (KH-03, KH-04).

    Not: dolap/raf kodu (storage_code) yalnızca fiziksel saklama konumudur;
    unique değildir. Aynı koda birden fazla eşya kaydedilebilir ve her kayıt
    kendi benzersiz `id` ve `inventory_code` değerini taşır.
    """

    inventory_code = models.CharField(
        "Envanter Kimliği",
        max_length=24,
        unique=True,
        editable=False,
        default=generate_inventory_code,
    )
    item_name = models.CharField(
        "Eşya Adı", max_length=MAX_FREE_TEXT_LENGTH, db_index=True
    )
    category = models.CharField(
        "Kategori",
        max_length=50,
        choices=ItemCategory.choices,
        db_index=True,
    )
    found_location = models.CharField(
        "Bulunma Yeri", max_length=MAX_FREE_TEXT_LENGTH, db_index=True
    )
    found_date = models.DateField("Bulunma Tarihi", db_index=True)
    storage_code = models.CharField("Dolap/Raf Kodu", max_length=50, db_index=True)
    description = models.TextField("Genel Açıklama", max_length=MAX_FREE_TEXT_LENGTH)
    secret_details = models.TextField(
        "Ayırt Edici / Gizli Detaylar",
        blank=True,
        default="",
        max_length=MAX_FREE_TEXT_LENGTH,
        help_text="Yalnızca Güvenlik Görevlisi görebilir; herkese açık katalogda gizlenir.",
    )
    photo = models.ImageField(
        "Eşya Fotoğrafı",
        upload_to="found_items/%Y/%m/",
        blank=True,
        null=True,
    )
    status = models.CharField(
        "Eşya Durumu",
        max_length=30,
        choices=InventoryStatus.choices,
        default=InventoryStatus.PENDING,
        db_index=True,
    )
    found_at = models.DateTimeField(
        "Bulundu Olarak İşaretlenme Tarihi",
        blank=True,
        null=True,
        db_index=True,
        help_text="Bulundu ilanlarının beş saat sonra akıştan kaldırılması için kullanılır.",
    )
    delivered_at = models.DateTimeField(
        "Teslim Tarihi", blank=True, null=True, db_index=True
    )
    hidden_from_archive = models.BooleanField("Arşivden Gizlendi", default=False)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="recorded_inventory_items",
        verbose_name="Kaydeden Görevli",
    )
    created_at = models.DateTimeField("Kayıt Tarihi", auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField("Güncellenme Tarihi", auto_now=True)

    class Meta:
        verbose_name = "Envanter Kaydı"
        verbose_name_plural = "Envanter Kayıtları"
        ordering = ["-found_date", "-created_at"]
        indexes = [
            models.Index(fields=["status", "category", "found_date"]),
            models.Index(fields=["status", "-found_date", "-created_at"]),
        ]
        constraints = [
            models.CheckConstraint(
                condition=LessThanOrEqual(
                    Length("item_name"), MAX_FREE_TEXT_LENGTH
                ),
                name="inventory_name_lte_140",
            ),
            models.CheckConstraint(
                condition=LessThanOrEqual(
                    Length("found_location"), MAX_FREE_TEXT_LENGTH
                ),
                name="inventory_location_lte_140",
            ),
            models.CheckConstraint(
                condition=LessThanOrEqual(Length("storage_code"), 50),
                name="inventory_storage_lte_50",
            ),
            models.CheckConstraint(
                condition=LessThanOrEqual(
                    Length("description"), MAX_FREE_TEXT_LENGTH
                ),
                name="inventory_description_lte_140",
            ),
            models.CheckConstraint(
                condition=LessThanOrEqual(
                    Length("secret_details"), MAX_FREE_TEXT_LENGTH
                ),
                name="inventory_secret_lte_140",
            ),
        ]

    def save(self, *args, **kwargs):
        if not self.inventory_code:
            self.inventory_code = generate_inventory_code()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"[{self.inventory_code}] {self.item_name} ({self.status})"

    @property
    def auto_delete_at(self):
        if self.found_at is None:
            return None
        return self.found_at + FOUND_LISTING_RETENTION


class MonthlyInventoryReport(models.Model):
    """Kalıcı aylık sayaçlar; ilan ve talep kayıtlarından bağımsızdır."""

    month = models.DateField("Rapor Ayı", unique=True)
    inventory_created_count = models.PositiveIntegerField(
        "Envantere Eklenen", default=0
    )
    approved_count = models.PositiveIntegerField("Onaylanan Talepler", default=0)
    delivered_count = models.PositiveIntegerField("Teslim Edilen Eşyalar", default=0)
    created_at = models.DateTimeField("Oluşturulma Tarihi", auto_now_add=True)
    updated_at = models.DateTimeField("Güncellenme Tarihi", auto_now=True)

    class Meta:
        verbose_name = "Aylık Envanter Raporu"
        verbose_name_plural = "Aylık Envanter Raporları"
        ordering = ["-month"]

    def __str__(self) -> str:
        return f"{self.month:%Y-%m} envanter raporu"


class FoundItemReport(models.Model):
    """Öğrencinin bulduğu eşyayı güvenliğe bildirmesi; envantere alınana kadar gizlidir."""

    reporter = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="found_item_reports",
        verbose_name="Bildiren Kullanıcı",
    )
    item_name = models.CharField("Eşya Adı", max_length=MAX_FREE_TEXT_LENGTH)
    category = models.CharField(
        "Kategori",
        max_length=50,
        choices=ItemCategory.choices,
        db_index=True,
    )
    found_location = models.CharField(
        "Bulunma Yeri", max_length=MAX_FREE_TEXT_LENGTH
    )
    found_date = models.DateField("Bulunma Tarihi", db_index=True)
    description = models.TextField("Açıklama", max_length=MAX_FREE_TEXT_LENGTH)
    status = models.CharField(
        "Bildirim Durumu",
        max_length=30,
        choices=FoundItemReportStatus.choices,
        default=FoundItemReportStatus.PENDING,
        db_index=True,
    )
    approved_inventory = models.OneToOneField(
        FoundItemInventory,
        on_delete=models.SET_NULL,
        related_name="source_report",
        blank=True,
        null=True,
        verbose_name="Envanter Kaydı",
    )
    hidden_by_reporter = models.BooleanField("Bildiren Tarafından Gizlendi", default=False)
    hidden_by_security = models.BooleanField("Güvenlik Tarafından Gizlendi", default=False)
    created_at = models.DateTimeField("Bildirim Tarihi", auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = "Bulunan Eşya Bildirimi"
        verbose_name_plural = "Bulunan Eşya Bildirimleri"
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(
                condition=LessThanOrEqual(
                    Length("item_name"), MAX_FREE_TEXT_LENGTH
                ),
                name="report_name_lte_140",
            ),
            models.CheckConstraint(
                condition=LessThanOrEqual(
                    Length("found_location"), MAX_FREE_TEXT_LENGTH
                ),
                name="report_location_lte_140",
            ),
            models.CheckConstraint(
                condition=LessThanOrEqual(
                    Length("description"), MAX_FREE_TEXT_LENGTH
                ),
                name="report_description_lte_140",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.item_name} ({self.status})"


class ClaimRequest(models.Model):
    """Kullanıcının bulunan bir eşya için açtığı sahiplik talebi (kullanıcı+eşya başına tek)."""

    item = models.ForeignKey(
        FoundItemInventory,
        on_delete=models.CASCADE,
        related_name="claim_requests",
        verbose_name="Eşya",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="claim_requests",
        verbose_name="Talep Eden",
    )
    proof_text = models.TextField("Sahiplik Kanıtı", max_length=MAX_FREE_TEXT_LENGTH)
    status = models.CharField(
        "Talep Durumu",
        max_length=30,
        choices=ClaimStatus.choices,
        default=ClaimStatus.PENDING,
        db_index=True,
    )
    rejection_reason = models.TextField(
        "Ret Gerekçesi", blank=True, default="", max_length=MAX_CLAIM_REJECTION_REASON_LENGTH
    )
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="decided_claims",
        blank=True,
        null=True,
        verbose_name="Kararı Veren Görevli",
    )
    decided_at = models.DateTimeField(
        "Karar Tarihi", blank=True, null=True, db_index=True
    )
    hidden_by_user = models.BooleanField("Kullanıcı Tarafından Gizlendi", default=False)
    hidden_by_security = models.BooleanField("Güvenlik Tarafından Gizlendi", default=False)
    created_at = models.DateTimeField("Talep Tarihi", auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField("Güncellenme Tarihi", auto_now=True)

    class Meta:
        verbose_name = "Sahiplik Talebi"
        verbose_name_plural = "Sahiplik Talepleri"
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["item", "user"], name="uniq_claim_per_user_item"
            ),
            models.CheckConstraint(
                condition=LessThanOrEqual(
                    Length("proof_text"), MAX_FREE_TEXT_LENGTH
                ),
                name="claim_proof_lte_140",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(rejection_reason=AUTO_REJECT_OTHER_CLAIM_REASON)
                    | LessThanOrEqual(
                        Length("rejection_reason"), MAX_FREE_TEXT_LENGTH
                    )
                ),
                name="claim_reason_valid_length",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.user} -> {self.item.inventory_code} ({self.status})"


class LostItemFinder(models.Model):
    """Bir kayıp ilanı için "Bulundu" bildiren kullanıcı (ilan+bulan başına tek)."""

    listing = models.ForeignKey(
        LostItemListing,
        on_delete=models.CASCADE,
        related_name="finder_reports",
        verbose_name="Kayıp İlanı",
    )
    finder = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="found_reports",
        verbose_name="Bulan Kullanıcı",
    )
    created_at = models.DateTimeField("Bildirim Tarihi", auto_now_add=True)

    class Meta:
        verbose_name = "Bulundu Bildirimi"
        verbose_name_plural = "Bulundu Bildirimleri"
        ordering = ["created_at", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["listing", "finder"], name="uniq_finder_per_listing"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.finder} -> {self.listing.item_name}"


class LostItemImage(models.Model):
    """Kayıp eşya ilanına eklenen fotoğraf."""

    listing = models.ForeignKey(
        LostItemListing,
        on_delete=models.CASCADE,
        related_name="images",
        verbose_name="Kayıp İlanı",
    )
    image = models.ImageField("Fotoğraf", upload_to="lost_items/%Y/%m/")
    created_at = models.DateTimeField("Yüklenme Tarihi", auto_now_add=True)

    class Meta:
        verbose_name = "Kayıp İlanı Fotoğrafı"
        verbose_name_plural = "Kayıp İlanı Fotoğrafları"
        ordering = ["id"]

    def __str__(self) -> str:
        return f"{self.listing.item_name} - {self.image.name}"


class ItemMatchNotification(models.Model):
    """Persistent, deduplicated in-app notifications for item matches and KH-09 delivery."""

    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="item_match_notifications",
    )
    lost_listing = models.ForeignKey(
        LostItemListing,
        on_delete=models.CASCADE,
        related_name="match_notifications",
        blank=True,
        null=True,
    )
    found_item = models.ForeignKey(
        FoundItemInventory,
        on_delete=models.CASCADE,
        related_name="match_notifications",
        blank=True,
        null=True,
    )
    found_report = models.ForeignKey(
        FoundItemReport,
        on_delete=models.SET_NULL,
        related_name="delivery_notifications",
        blank=True,
        null=True,
    )
    notification_type = models.CharField(
        "Bildirim Türü",
        max_length=32,
        choices=NotificationType.choices,
        default=NotificationType.ITEM_MATCH,
    )
    title = models.CharField(
        "Bildirim Başlığı",
        max_length=MAX_FREE_TEXT_LENGTH,
        blank=True,
        default="",
    )
    message = models.TextField(
        "Bildirim Mesajı",
        blank=True,
        default="",
    )
    created_at = models.DateTimeField("Oluşturulma Tarihi", auto_now_add=True)
    read_at = models.DateTimeField("Okunma Tarihi", blank=True, null=True, db_index=True)
    hidden_by_recipient = models.BooleanField("Alıcı Tarafından Gizlendi", default=False)

    class Meta:
        verbose_name = "Eşya Benzerlik Bildirimi"
        verbose_name_plural = "Eşya Benzerlik Bildirimleri"
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["lost_listing", "found_item"],
                name="uniq_notification_per_item_match",
            ),
            models.UniqueConstraint(
                fields=["found_report", "notification_type"],
                condition=models.Q(found_report__isnull=False),
                name="uniq_notification_per_found_report_type",
            ),
        ]
        indexes = [
            models.Index(
                fields=["recipient", "read_at", "-created_at"],
                name="itmnot_rec_read_created_idx",
            ),
        ]

    def __str__(self) -> str:
        if self.found_report_id:
            return f"{self.recipient_id}: report #{self.found_report_id}"
        return f"{self.recipient_id}: {self.lost_listing_id} ↔ {self.found_item_id}"

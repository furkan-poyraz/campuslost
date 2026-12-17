"""Çekirdek iş mantığı servis katmanı (KH-02..KH-09; sahiplik talebi kurallarının tek kaynağı)."""

from datetime import date
from pathlib import Path

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import F, Q, QuerySet
from django.utils import timezone
from PIL import Image, UnidentifiedImageError

from campuslost.text_limits import MAX_FREE_TEXT_LENGTH
from items.constants import (
    ACTIVE_INVENTORY_STATUSES,
    ClaimStatus,
    FOUND_LISTING_RETENTION,
    FoundItemReportStatus,
    InventoryStatus,
    ItemCategory,
    LostListingStatus,
    NotificationType,
    AUTO_REJECT_OTHER_CLAIM_REASON,
    normalize_choice_value,
)
from items.models import (
    ClaimRequest,
    FoundItemInventory,
    FoundItemReport,
    ItemMatchNotification,
    LostItemListing,
    MonthlyInventoryReport,
)

CLAIM_PROOF_MIN_LENGTH = 20
CLAIM_PROOF_MAX_LENGTH = MAX_FREE_TEXT_LENGTH
CLAIM_REJECTION_REASON_MAX_LENGTH = MAX_FREE_TEXT_LENGTH


def validate_photo_file(uploaded_file) -> None:
    """KH-03: Yüklenen isteğe bağlı fotoğrafın formatını ve boyutunu sunucu tarafında doğrular."""
    if uploaded_file is None:
        return

    file_name = getattr(uploaded_file, "name", "") or ""
    ext = Path(file_name).suffix.lower()
    allowed_exts = getattr(
        settings, "ALLOWED_PHOTO_EXTENSIONS", {".jpg", ".jpeg", ".png", ".webp"}
    )
    if ext not in allowed_exts:
        raise ValidationError(
            "Desteklenmeyen dosya formatı. Yalnızca JPG, JPEG, PNG veya WEBP fotoğraf yükleyebilirsiniz."
        )

    max_size = getattr(settings, "MAX_PHOTO_UPLOAD_SIZE_BYTES", 5 * 1024 * 1024)
    file_size = getattr(uploaded_file, "size", 0) or 0
    if file_size > max_size:
        raise ValidationError("Fotoğraf boyutu en fazla 5 MB olabilir.")

    try:
        if hasattr(uploaded_file, "seek"):
            uploaded_file.seek(0)
        with Image.open(uploaded_file) as img:
            img_format = (img.format or "").upper()
            allowed_formats = getattr(
                settings, "ALLOWED_PHOTO_FORMATS", {"JPEG", "PNG", "WEBP"}
            )
            if img_format not in allowed_formats:
                raise ValidationError(
                    "Yüklenen dosya geçerli bir JPG, PNG veya WEBP görseli değildir."
                )
            img.verify()
    except ValidationError:
        raise
    except (UnidentifiedImageError, OSError):
        raise ValidationError(
            "Dosya içeriği geçerli bir görsel olarak doğrulanamadı. Lütfen bozuk olmayan bir fotoğraf yükleyin."
        )
    finally:
        if hasattr(uploaded_file, "seek"):
            uploaded_file.seek(0)


def validate_not_future_date(value: date, field_label: str) -> None:
    """Tarihin bugünden ileri olmamasını doğrular."""
    if value and value > timezone.localdate():
        raise ValidationError(f"{field_label} bugünden ileri bir tarih olamaz.")


_MONTHLY_INVENTORY_COUNTERS = {
    "inventory_created": "inventory_created_count",
    "claim_approved": "approved_count",
    "item_delivered": "delivered_count",
}


def record_monthly_inventory_event(event: str, *, occurred_at=None) -> None:
    """Bir envanter olayı için silinmeyen aylık sayacı atomik olarak artırır."""
    try:
        counter_field = _MONTHLY_INVENTORY_COUNTERS[event]
    except KeyError:
        raise ValueError(f"Bilinmeyen envanter olayı: {event}") from None

    happened_at = occurred_at or timezone.now()
    if timezone.is_naive(happened_at):
        happened_at = timezone.make_aware(
            happened_at, timezone.get_current_timezone()
        )
    month_start = timezone.localtime(happened_at).date().replace(day=1)

    with transaction.atomic():
        report, _ = MonthlyInventoryReport.objects.get_or_create(month=month_start)
        MonthlyInventoryReport.objects.filter(pk=report.pk).update(
            **{counter_field: F(counter_field) + 1, "updated_at": timezone.now()}
        )


def _monthly_report_dict(report, month_start: date) -> dict:
    inventory_created = report.inventory_created_count if report else 0
    return {
        "month": month_start.strftime("%Y-%m"),
        "inventory_created_count": inventory_created,
        # Retain the former API key while exposing the durable event count.
        "pending_count": inventory_created,
        "approved_count": report.approved_count if report else 0,
        "delivered_count": report.delivered_count if report else 0,
    }


def monthly_inventory_statistics(*, on_date: date | None = None) -> dict:
    """Kalıcı aylık olay sayaçlarını döndürür; kaynak kayıtlar silinse de değişmez."""
    today = on_date or timezone.localdate()
    month_start = today.replace(day=1)
    report = MonthlyInventoryReport.objects.filter(month=month_start).first()
    return _monthly_report_dict(report, month_start)


def monthly_inventory_report_history(*, limit=24) -> list[dict]:
    """Son ayların kalıcı istatistik raporlarını en yeniden eskiye döndürür."""
    reports = MonthlyInventoryReport.objects.order_by("-month")[:limit]
    return [_monthly_report_dict(report, report.month) for report in reports]


def create_lost_listing(
    *,
    owner,
    item_name: str,
    category: str,
    lost_date: date,
    estimated_location: str,
    description: str,
) -> LostItemListing:
    """KH-02: Sunucu tarafı doğrulamayla kayıp eşya ilanı oluşturur."""
    if not getattr(owner, "is_student_staff", False):
        raise PermissionDenied("Kayıp eşya ilanını yalnızca Öğrenci/Personel oluşturabilir.")

    cleaned_name = (item_name or "").strip()
    cleaned_location = (estimated_location or "").strip()
    cleaned_description = (description or "").strip()

    if not cleaned_name:
        raise ValidationError("Eşya adı zorunludur.")
    if len(cleaned_name) > MAX_FREE_TEXT_LENGTH:
        raise ValidationError(f"Eşya adı en fazla {MAX_FREE_TEXT_LENGTH} karakter olabilir.")
    if category not in ItemCategory.values:
        raise ValidationError("Geçerli bir kategori seçiniz.")
    if not lost_date:
        raise ValidationError("Kaybolma tarihi zorunludur.")
    validate_not_future_date(lost_date, "Kaybolma tarihi")
    if not cleaned_location:
        raise ValidationError("Tahmini konum zorunludur.")
    if len(cleaned_location) > MAX_FREE_TEXT_LENGTH:
        raise ValidationError(
            f"Tahmini konum en fazla {MAX_FREE_TEXT_LENGTH} karakter olabilir."
        )
    if not cleaned_description:
        raise ValidationError("Açıklama alanı zorunludur.")
    if len(cleaned_description) > MAX_FREE_TEXT_LENGTH:
        raise ValidationError(
            f"Açıklama en fazla {MAX_FREE_TEXT_LENGTH} karakter olabilir."
        )

    listing = LostItemListing.objects.create(
        owner=owner,
        item_name=cleaned_name,
        category=category,
        lost_date=lost_date,
        estimated_location=cleaned_location,
        description=cleaned_description,
        status=LostListingStatus.ACTIVE,
    )
    from items.matching import match_new_lost_listing

    match_new_lost_listing(listing)
    return listing


def create_found_item_report(
    *,
    reporter,
    item_name: str,
    category: str,
    found_location: str,
    found_date: date,
    description: str,
) -> FoundItemReport:
    """KH-09: Store a student report privately until security records the item."""
    if not getattr(reporter, "is_student_staff", False):
        raise PermissionDenied("Bulunan eşya bildirimi yalnızca Öğrenci/Personel içindir.")
    cleaned_name = (item_name or "").strip()
    cleaned_location = (found_location or "").strip()
    cleaned_description = (description or "").strip()
    if not cleaned_name:
        raise ValidationError("Eşya adı zorunludur.")
    if len(cleaned_name) > MAX_FREE_TEXT_LENGTH:
        raise ValidationError(f"Eşya adı en fazla {MAX_FREE_TEXT_LENGTH} karakter olabilir.")
    if category not in ItemCategory.values:
        raise ValidationError("Geçerli bir kategori seçiniz.")
    if not cleaned_location:
        raise ValidationError("Bulunma yeri zorunludur.")
    if len(cleaned_location) > MAX_FREE_TEXT_LENGTH:
        raise ValidationError(
            f"Bulunma yeri en fazla {MAX_FREE_TEXT_LENGTH} karakter olabilir."
        )
    if not found_date:
        raise ValidationError("Bulunma tarihi zorunludur.")
    validate_not_future_date(found_date, "Bulunma tarihi")
    if not cleaned_description:
        raise ValidationError("Açıklama alanı zorunludur.")
    if len(cleaned_description) > MAX_FREE_TEXT_LENGTH:
        raise ValidationError(
            f"Açıklama en fazla {MAX_FREE_TEXT_LENGTH} karakter olabilir."
        )
    return FoundItemReport.objects.create(
        reporter=reporter,
        item_name=cleaned_name,
        category=category,
        found_location=cleaned_location,
        found_date=found_date,
        description=cleaned_description,
    )


def send_found_report_delivery_notification(
    *, report: FoundItemReport, actor
) -> tuple[ItemMatchNotification, bool]:
    """KH-09: Bildirimi oluşturan öğrenci/personele fiziksel teslim bildirimi gönderir.

    - Yalnızca Güvenlik Görevlisi çağırabilir.
    - Bildirim mevcut uygulama içi bildirim altyapısına (ItemMatchNotification) okunmamış kaydedilir.
    - Aynı bildirim için mükerrer teslim bildirimi oluşturulmaz.
    - FoundItemReport durumunu değiştirmez, onaylamaz ve eşyayı herkese açık listeye çıkarmaz.
    """
    if not getattr(actor, "is_security_officer", False):
        raise PermissionDenied("Teslim bildirimi yalnızca Güvenlik Görevlisi tarafından gönderilebilir.")

    from items.matching import (
        KH09_DELIVERY_NOTIFICATION_BODY,
        KH09_DELIVERY_NOTIFICATION_TITLE,
    )

    with transaction.atomic():
        locked_report = (
            FoundItemReport.objects.select_for_update()
            .select_related("reporter")
            .filter(pk=report.pk)
            .first()
        )
        if locked_report is None:
            raise ValidationError("Bulunan eşya bildirimi bulunamadı.")
        if locked_report.status != FoundItemReportStatus.PENDING:
            raise ValidationError("Onaylanmış bildirim için teslim bildirimi gönderilemez.")
        if locked_report.approved_inventory_id is not None:
            raise ValidationError(
                "Bu eşya zaten fiziksel olarak teslim alınıp envantere kaydedilmiş."
            )

        existing = ItemMatchNotification.objects.filter(
            found_report=locked_report,
            notification_type=NotificationType.KH09_DELIVERY,
        ).first()
        if existing is not None:
            return existing, False

        try:
            notification = ItemMatchNotification.objects.create(
                recipient=locked_report.reporter,
                found_report=locked_report,
                notification_type=NotificationType.KH09_DELIVERY,
                title=KH09_DELIVERY_NOTIFICATION_TITLE,
                message=KH09_DELIVERY_NOTIFICATION_BODY,
            )
        except IntegrityError:
            existing = ItemMatchNotification.objects.filter(
                found_report=locked_report,
                notification_type=NotificationType.KH09_DELIVERY,
            ).first()
            return existing, False

        return notification, True


def record_inventory_for_found_report(
    *,
    report: FoundItemReport,
    recorded_by,
    item_name: str,
    category: str,
    found_location: str,
    found_date: date,
    storage_code: str,
    description: str,
    secret_details: str = "",
    photo=None,
) -> tuple[FoundItemReport, FoundItemInventory]:
    """KH-09 + KH-03: Fiziksel teslim alınan eşyayı KH-03 kurallarıyla envantere kaydeder.

    Bildirimi onaylamaz; onay aşamasına kadar eşya herkese açık listede gösterilmez.
    """
    if not getattr(recorded_by, "is_security_officer", False):
        raise PermissionDenied("Envanter kaydını yalnızca Güvenlik Görevlisi oluşturabilir.")

    with transaction.atomic():
        locked_report = (
            FoundItemReport.objects.select_for_update()
            .filter(pk=report.pk)
            .first()
        )
        if locked_report is None:
            raise ValidationError("Bulunan eşya bildirimi bulunamadı.")
        if locked_report.status != FoundItemReportStatus.PENDING:
            raise ValidationError("Bu bildirim zaten onaylanmış.")
        if locked_report.approved_inventory_id is not None:
            raise ValidationError("Bu bildirim için envanter kaydı zaten oluşturulmuş.")

        item = create_inventory_item(
            recorded_by=recorded_by,
            item_name=item_name,
            category=category,
            found_location=found_location,
            found_date=found_date,
            storage_code=storage_code,
            description=description,
            secret_details=secret_details,
            photo=photo,
            run_matching=False,
        )
        locked_report.approved_inventory = item
        locked_report.save(update_fields=["approved_inventory"])
    return locked_report, item


def approve_found_item_report(
    *, report: FoundItemReport, approved_by
) -> FoundItemReport:
    """KH-09: Fiziksel teslim ve KH-03 envanter kaydı tamamlanmış bildirimi onaylar.

    Onay sonrası bağlı envanter kaydı ana bulunan eşyalar listesinde görünür hâle gelir.
    """
    if not getattr(approved_by, "is_security_officer", False):
        raise PermissionDenied("Bulunan eşya bildirimini yalnızca Güvenlik Görevlisi onaylayabilir.")

    with transaction.atomic():
        locked_report = (
            FoundItemReport.objects.select_for_update()
            .select_related("approved_inventory")
            .filter(pk=report.pk)
            .first()
        )
        if locked_report is None:
            raise ValidationError("Bulunan eşya bildirimi bulunamadı.")
        if locked_report.status != FoundItemReportStatus.PENDING:
            raise ValidationError("Bu bildirim zaten onaylanmış.")

        inventory_item = locked_report.approved_inventory
        if inventory_item is None:
            raise ValidationError(
                "Fiziksel teslim alınıp envanter kaydı tamamlanmadan bildirim onaylanamaz."
            )
        if not (
            (inventory_item.item_name or "").strip()
            and inventory_item.category in ItemCategory.values
            and (inventory_item.found_location or "").strip()
            and inventory_item.found_date
            and (inventory_item.storage_code or "").strip()
            and (inventory_item.description or "").strip()
        ):
            raise ValidationError(
                "Bağlı envanter kaydındaki zorunlu bilgiler tamamlanmadan bildirim onaylanamaz."
            )

        locked_report.status = FoundItemReportStatus.APPROVED
        locked_report.save(update_fields=["status"])

        from items.matching import (
            FOUND_REPORT_APPROVED_NOTIFICATION_TITLE,
            match_new_found_item,
        )

        match_new_found_item(inventory_item)
        ItemMatchNotification.objects.get_or_create(
            found_report=locked_report,
            notification_type=NotificationType.FOUND_REPORT_APPROVED,
            defaults={
                "recipient_id": locked_report.reporter_id,
                "title": FOUND_REPORT_APPROVED_NOTIFICATION_TITLE,
                "message": (
                    f"Bildirdiğiniz '{locked_report.item_name}' eşyası güvenlik birimi "
                    "tarafından onaylandı ve bulunan eşyalar listesinde yayınlandı."
                ),
            },
        )

    return locked_report


def visible_found_inventory(queryset=None):
    """Akışta gösterilebilen, beş saatlik süresi dolmamış bulunan eşyalar."""
    if queryset is None:
        queryset = FoundItemInventory.objects.all()
    return queryset.exclude(
        found_at__lte=timezone.now() - FOUND_LISTING_RETENTION
    )


def update_lost_listing_status(*, listing, updated_by, status: str) -> LostItemListing:
    """Güvenlik Görevlisinin kayıp ilanı durumunu değiştirmesini sağlar."""
    if not getattr(updated_by, "is_security_officer", False):
        raise PermissionDenied("Kayıp ilanı durumunu yalnızca Güvenlik Görevlisi değiştirebilir.")
    status = normalize_choice_value(status, LostListingStatus.choices)
    if status not in LostListingStatus.values:
        raise ValidationError("Geçerli bir kayıp ilanı durumu seçiniz.")

    with transaction.atomic():
        locked_listing = (
            LostItemListing.objects.select_for_update()
            .filter(pk=listing.pk)
            .first()
        )
        if locked_listing is None:
            raise ValidationError("Kayıp ilanı bulunamadı.")
        if locked_listing.status == LostListingStatus.FOUND:
            raise ValidationError("Sahibine teslim edilen ilanlar güncellenemez.")
        if status == LostListingStatus.FOUND:
            locked_listing.found_at = timezone.now()
        else:
            locked_listing.found_at = None
        locked_listing.status = status
        locked_listing.save(update_fields=["status", "found_at", "updated_at"])
    return locked_listing


def create_inventory_item(
    *,
    recorded_by,
    item_name: str,
    category: str,
    found_location: str,
    found_date: date,
    storage_code: str,
    description: str,
    secret_details: str = "",
    photo=None,
    run_matching: bool = True,
) -> FoundItemInventory:
    """KH-03: Güvenlik Görevlisi için 'Beklemede' durumunda yeni envanter kaydı oluşturur."""
    if not getattr(recorded_by, "is_security_officer", False):
        raise PermissionDenied("Envanter kaydını yalnızca Güvenlik Görevlisi oluşturabilir.")

    cleaned_name = (item_name or "").strip()
    cleaned_location = (found_location or "").strip()
    cleaned_storage = (storage_code or "").strip()
    cleaned_description = (description or "").strip()
    cleaned_secret = (secret_details or "").strip()

    if not cleaned_name:
        raise ValidationError("Eşya adı zorunludur.")
    if len(cleaned_name) > MAX_FREE_TEXT_LENGTH:
        raise ValidationError(f"Eşya adı en fazla {MAX_FREE_TEXT_LENGTH} karakter olabilir.")
    if category not in ItemCategory.values:
        raise ValidationError("Geçerli bir kategori seçiniz.")
    if not cleaned_location:
        raise ValidationError("Bulunma yeri zorunludur.")
    if len(cleaned_location) > MAX_FREE_TEXT_LENGTH:
        raise ValidationError(
            f"Bulunma yeri en fazla {MAX_FREE_TEXT_LENGTH} karakter olabilir."
        )
    if not found_date:
        raise ValidationError("Bulunma tarihi zorunludur.")
    validate_not_future_date(found_date, "Bulunma tarihi")
    if not cleaned_storage:
        raise ValidationError("Dolap/raf kodu zorunludur.")
    if len(cleaned_storage) > 50:
        raise ValidationError("Dolap/raf kodu en fazla 50 karakter olabilir.")
    if not cleaned_description:
        raise ValidationError("Açıklama alanı zorunludur.")
    if len(cleaned_description) > MAX_FREE_TEXT_LENGTH:
        raise ValidationError(
            f"Açıklama en fazla {MAX_FREE_TEXT_LENGTH} karakter olabilir."
        )
    if len(cleaned_secret) > MAX_FREE_TEXT_LENGTH:
        raise ValidationError(
            f"Gizli detay en fazla {MAX_FREE_TEXT_LENGTH} karakter olabilir."
        )

    if photo is not None:
        validate_photo_file(photo)

    with transaction.atomic():
        item = FoundItemInventory.objects.create(
            recorded_by=recorded_by,
            item_name=cleaned_name,
            category=category,
            found_location=cleaned_location,
            found_date=found_date,
            storage_code=cleaned_storage,
            description=cleaned_description,
            secret_details=cleaned_secret,
            photo=photo,
            status=InventoryStatus.PENDING,
        )
        record_monthly_inventory_event(
            "inventory_created", occurred_at=item.created_at
        )
        if run_matching:
            from items.matching import match_new_found_item

            match_new_found_item(item)
    return item


def filter_public_found_items(
    queryset: QuerySet[FoundItemInventory] | None = None,
    *,
    category: str = "",
    exact_date: date | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    location: str = "",
    status: str = "",
    keyword: str = "",
) -> QuerySet[FoundItemInventory]:
    """KH-04: Herkese açık katalog için aktif (teslim edilmemiş) eşyaları ORM ile filtreler.

    - 'Teslim Edildi' kayıtları asla döndürülmez.
    - 'secret_details' ve 'storage_code' alanları sorgudan hariç tutulur ve aranmaz.
    - Tüm sorgular Django ORM parametreli sorgularıdır (NFR-05).
    """
    qs = visible_found_inventory(queryset)
    qs = (
        qs.exclude(status=InventoryStatus.DELIVERED)
        .exclude(source_report__status=FoundItemReportStatus.PENDING)
        .defer("secret_details", "storage_code")
    )

    if status:
        status = normalize_choice_value(status, InventoryStatus.choices)
        if status in ACTIVE_INVENTORY_STATUSES:
            qs = qs.filter(status=status)
        else:
            return qs.none()

    if category:
        qs = qs.filter(category=category)

    if exact_date:
        qs = qs.filter(found_date=exact_date)
    if date_from:
        qs = qs.filter(found_date__gte=date_from)
    if date_to:
        qs = qs.filter(found_date__lte=date_to)

    cleaned_location = (location or "").strip()
    if cleaned_location:
        qs = qs.filter(found_location__icontains=cleaned_location)

    cleaned_keyword = (keyword or "").strip()
    if cleaned_keyword:
        qs = qs.filter(
            Q(item_name__icontains=cleaned_keyword)
            | Q(description__icontains=cleaned_keyword)
            | Q(found_location__icontains=cleaned_keyword)
            | Q(category__icontains=cleaned_keyword)
        )

    return qs.order_by("-found_date", "-created_at")


def serialize_public_item(item: FoundItemInventory) -> dict:
    """KH-04: Herkese açık katalog/detay için gizli alanları dışarıda bırakan görünüm sözlüğü."""
    return {
        "id": item.id,
        "inventory_code": item.inventory_code,
        "item_name": item.item_name,
        "category": item.category,
        "category_label": item.get_category_display(),
        "found_location": item.found_location,
        "found_date": item.found_date,
        "description": item.description,
        "status": item.get_status_display(),
        "found_at": item.found_at.isoformat() if item.found_at else None,
        "auto_delete_at": (
            item.auto_delete_at.isoformat() if item.auto_delete_at else None
        ),
        "photo": item.photo if item.photo else None,
        "created_at": item.created_at,
    }


def validate_claim_proof_text(proof_text) -> str:
    """KH-05: Sahiplik talebi ayırt edici bilgi metnini tek noktada doğrular."""
    cleaned_proof = proof_text.strip() if isinstance(proof_text, str) else ""
    if len(cleaned_proof) < CLAIM_PROOF_MIN_LENGTH:
        raise ValidationError(
            f"Ayırt edici bilgi en az {CLAIM_PROOF_MIN_LENGTH} karakter olmalıdır."
        )
    if len(cleaned_proof) > CLAIM_PROOF_MAX_LENGTH:
        raise ValidationError(
            f"Ayırt edici bilgi en fazla {CLAIM_PROOF_MAX_LENGTH} karakter olabilir."
        )
    return cleaned_proof


def validate_claim_rejection_reason(
    rejection_reason,
    *,
    required: bool = True,
) -> str:
    """KH-06: Sahiplik talebi ret gerekçesini tek noktada doğrular."""
    cleaned_reason = (
        rejection_reason.strip() if isinstance(rejection_reason, str) else ""
    )
    if required and not cleaned_reason:
        raise ValidationError("Ret gerekçesi zorunludur.")
    if len(cleaned_reason) > CLAIM_REJECTION_REASON_MAX_LENGTH:
        raise ValidationError(
            f"Ret gerekçesi en fazla {CLAIM_REJECTION_REASON_MAX_LENGTH} karakter olabilir."
        )
    return cleaned_reason


def create_claim_request(
    *,
    item: FoundItemInventory | None = None,
    item_id: int | None = None,
    user,
    proof_text: str,
) -> ClaimRequest:
    """KH-05: Ayırt edici bilgiyle sahiplik talebi oluşturur (tek kural kaynağı).

    - Yalnızca Öğrenci/Personel talep açabilir.
    - Ayırt edici bilgi en az 20, en fazla MAX_FREE_TEXT_LENGTH karakter olmalıdır.
    - Aynı kullanıcı aynı eşya için birden fazla talep açamaz.
    - Talep 'Beklemede' durumuyla kaydedilir ve eşya durumu 'İnceleniyor' olur.
    """
    if getattr(user, "is_security_officer", False):
        raise PermissionDenied("Güvenlik Görevlisi sahiplik talebi açamaz.")
    if not getattr(user, "is_student_staff", False):
        raise PermissionDenied(
            "Sahiplik talebini yalnızca Öğrenci/Personel oluşturabilir."
        )

    cleaned_proof = validate_claim_proof_text(proof_text)
    target_item_id = item.pk if item is not None else item_id
    if target_item_id is None:
        raise ValidationError("Eşya bulunamadı.")

    try:
        with transaction.atomic():
            locked_item = (
                FoundItemInventory.objects.filter(pk=target_item_id)
                .select_for_update()
                .first()
            )
            if locked_item is None:
                raise ValidationError("Eşya bulunamadı.")
            if FoundItemReport.objects.filter(
                approved_inventory=locked_item,
                status=FoundItemReportStatus.PENDING,
            ).exists():
                raise ValidationError(
                    "Bu eşya henüz herkese açık listede yayınlanmamıştır."
                )
            if (
                locked_item.status in (InventoryStatus.FOUND, InventoryStatus.DELIVERED)
                or locked_item.delivered_at is not None
            ):
                raise ValidationError(
                    "Bu eşya zaten teslim edildi; sahiplik talebi açılamaz."
                )
            if (
                locked_item.found_at is not None
                and locked_item.found_at <= timezone.now() - FOUND_LISTING_RETENTION
            ):
                raise ValidationError("Bu ilan için talep süresi dolmuştur.")
            if ClaimRequest.objects.filter(
                item=locked_item, status=ClaimStatus.APPROVED
            ).exists():
                raise ValidationError(
                    "Bu eşya için sahiplik talebi zaten onaylandı."
                )
            if ClaimRequest.objects.filter(item=locked_item, user=user).exists():
                raise ValidationError(
                    "Bu eşya için zaten bir sahiplik talebiniz var."
                )

            claim = ClaimRequest.objects.create(
                item=locked_item,
                user=user,
                proof_text=cleaned_proof,
                status=ClaimStatus.PENDING,
            )

            if locked_item.status in (
                InventoryStatus.PENDING,
                InventoryStatus.ACTIVE,
                InventoryStatus.FOUND,
            ):
                locked_item.status = InventoryStatus.UNDER_REVIEW
                locked_item.save(update_fields=["status", "updated_at"])
    except IntegrityError as exc:
        if not FoundItemInventory.objects.filter(pk=target_item_id).exists():
            raise ValidationError("Eşya bulunamadı.") from exc
        raise ValidationError(
            "Bu eşya için zaten bir sahiplik talebiniz var."
        ) from exc

    claim.item = locked_item
    return claim


def approve_claim_request(
    *,
    claim: ClaimRequest | None = None,
    claim_id: int | None = None,
    decided_by,
) -> ClaimRequest:
    """KH-06: Güvenlik Görevlisi sahiplik talebini onaylar (tek kural kaynağı).

    - Yalnızca Güvenlik Görevlisi karar verebilir.
    - Yalnızca 'Beklemede' durumundaki talep onaylanabilir; fiziksel teslimat ayrı kaydedilir.
    - Aynı eşyaya ait diğer bekleyen talepler otomatik olarak 'Reddedildi' yapılır.
    """
    if not getattr(decided_by, "is_security_officer", False):
        raise PermissionDenied("Bu işlemi yalnızca Güvenlik Görevlisi yapabilir.")

    target_claim_id = claim.pk if claim is not None else claim_id
    if target_claim_id is None:
        raise ValidationError("Talep bulunamadı.")

    with transaction.atomic():
        locked_claim = (
            ClaimRequest.objects.select_for_update()
            .select_related("item", "user")
            .filter(pk=target_claim_id)
            .first()
        )
        if locked_claim is None:
            raise ValidationError("Talep bulunamadı.")
        if locked_claim.status != ClaimStatus.PENDING:
            raise ValidationError("Yalnızca beklemedeki talepler onaylanabilir.")

        locked_item = (
            FoundItemInventory.objects.select_for_update()
            .filter(pk=locked_claim.item_id)
            .first()
        )
        if locked_item is None:
            raise ValidationError("Eşya bulunamadı.")
        if (
            locked_item.status == InventoryStatus.DELIVERED
            or locked_item.delivered_at is not None
        ):
            raise ValidationError("Bu eşya zaten teslim edildi; talep onaylanamaz.")
        if (
            ClaimRequest.objects.filter(item=locked_item, status=ClaimStatus.APPROVED)
            .exclude(pk=locked_claim.pk)
            .exists()
        ):
            raise ValidationError("Bu eşya için başka bir sahiplik talebi zaten onaylanmış.")

        now = timezone.now()
        updated = ClaimRequest.objects.filter(
            pk=locked_claim.pk, status=ClaimStatus.PENDING
        ).update(
            status=ClaimStatus.APPROVED,
            rejection_reason="",
            decided_by=decided_by,
            decided_at=now,
            updated_at=now,
        )
        if not updated:
            raise ValidationError("Yalnızca beklemedeki talepler onaylanabilir.")
        record_monthly_inventory_event("claim_approved", occurred_at=now)

        ClaimRequest.objects.filter(
            item=locked_item, status=ClaimStatus.PENDING
        ).exclude(pk=locked_claim.pk).update(
            status=ClaimStatus.REJECTED,
            rejection_reason=AUTO_REJECT_OTHER_CLAIM_REASON,
            decided_by=decided_by,
            decided_at=now,
            updated_at=now,
        )

        if locked_item.status in (
            InventoryStatus.PENDING,
            InventoryStatus.ACTIVE,
            InventoryStatus.FOUND,
        ):
            locked_item.status = InventoryStatus.UNDER_REVIEW
            locked_item.save(update_fields=["status", "updated_at"])

    locked_claim.status = ClaimStatus.APPROVED
    locked_claim.rejection_reason = ""
    locked_claim.decided_by = decided_by
    locked_claim.decided_at = now
    locked_claim.updated_at = now
    locked_claim.item = locked_item
    return locked_claim


def deliver_claim_request(
    *,
    claim: ClaimRequest | None = None,
    claim_id: int | None = None,
    delivered_by,
) -> ClaimRequest:
    """KH-07: Onaylanmış talebin fiziksel teslimatını ve envanter kapanış zamanını kaydeder."""
    if not getattr(delivered_by, "is_security_officer", False):
        raise PermissionDenied("Bu işlemi yalnızca Güvenlik Görevlisi yapabilir.")

    target_claim_id = claim.pk if claim is not None else claim_id
    if target_claim_id is None:
        raise ValidationError("Talep bulunamadı.")

    with transaction.atomic():
        locked_claim = (
            ClaimRequest.objects.select_for_update()
            .select_related("item", "user")
            .filter(pk=target_claim_id)
            .first()
        )
        if locked_claim is None:
            raise ValidationError("Talep bulunamadı.")
        if locked_claim.status != ClaimStatus.APPROVED:
            raise ValidationError("Yalnızca onaylanmış talepler teslim edilebilir.")

        locked_item = (
            FoundItemInventory.objects.select_for_update()
            .filter(pk=locked_claim.item_id)
            .first()
        )
        if locked_item is None:
            raise ValidationError("Eşya bulunamadı.")
        if (
            locked_item.status == InventoryStatus.DELIVERED
            or locked_item.delivered_at is not None
        ):
            raise ValidationError("Bu eşya için teslimat zaten kaydedildi.")

        now = timezone.now()
        locked_item.status = InventoryStatus.DELIVERED
        locked_item.delivered_at = now
        locked_item.save(update_fields=["status", "delivered_at", "updated_at"])
        record_monthly_inventory_event("item_delivered", occurred_at=now)

    locked_claim.item = locked_item
    return locked_claim


def reject_claim_request(
    *,
    claim: ClaimRequest | None = None,
    claim_id: int | None = None,
    decided_by,
    rejection_reason: str = "",
    require_reason: bool = True,
) -> ClaimRequest:
    """KH-06: Güvenlik Görevlisi sahiplik talebini reddeder (tek kural kaynağı).

    - Yalnızca Güvenlik Görevlisi karar verebilir.
    - Ret gerekçesi uzunluğu doğrulanır (`require_reason=True` iken zorunludur).
    - Yalnızca 'Beklemede' durumundaki talep reddedilebilir.
    - Eşyada başka aktif (Beklemede/Onaylandı) talep kalmadıysa incelemedeki eşya önceki durumuna döner.
    """
    if not getattr(decided_by, "is_security_officer", False):
        raise PermissionDenied("Bu işlemi yalnızca Güvenlik Görevlisi yapabilir.")

    cleaned_reason = validate_claim_rejection_reason(
        rejection_reason, required=require_reason
    )
    target_claim_id = claim.pk if claim is not None else claim_id
    if target_claim_id is None:
        raise ValidationError("Talep bulunamadı.")

    with transaction.atomic():
        locked_claim = (
            ClaimRequest.objects.select_for_update()
            .select_related("item", "user")
            .filter(pk=target_claim_id)
            .first()
        )
        if locked_claim is None:
            raise ValidationError("Talep bulunamadı.")
        if locked_claim.status != ClaimStatus.PENDING:
            raise ValidationError("Yalnızca beklemedeki talepler reddedilebilir.")

        locked_item = (
            FoundItemInventory.objects.select_for_update()
            .filter(pk=locked_claim.item_id)
            .first()
        )
        now = timezone.now()
        locked_claim.status = ClaimStatus.REJECTED
        locked_claim.rejection_reason = cleaned_reason
        locked_claim.decided_by = decided_by
        locked_claim.decided_at = now
        locked_claim.save(
            update_fields=[
                "status",
                "rejection_reason",
                "decided_by",
                "decided_at",
                "updated_at",
            ]
        )

        if locked_item is not None and locked_item.status == InventoryStatus.UNDER_REVIEW:
            has_active_claims = ClaimRequest.objects.filter(
                item=locked_item,
                status__in=(ClaimStatus.PENDING, ClaimStatus.APPROVED),
            ).exists()
            if not has_active_claims:
                locked_item.status = (
                    InventoryStatus.FOUND
                    if locked_item.found_at is not None
                    else InventoryStatus.PENDING
                )
                locked_item.save(update_fields=["status", "updated_at"])

    if locked_item is not None:
        locked_claim.item = locked_item
    return locked_claim

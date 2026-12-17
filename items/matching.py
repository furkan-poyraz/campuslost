"""Automatic lost/found suggestions and private student notifications."""

import re
import unicodedata
from datetime import timedelta
from difflib import SequenceMatcher

from django.db import IntegrityError, transaction
from django.utils import timezone

from items.constants import (
    FoundItemReportStatus,
    InventoryStatus,
    LostListingStatus,
    NotificationType,
)
from items.models import (
    FoundItemInventory,
    FoundItemReport,
    ItemMatchNotification,
    LostItemListing,
)

NOTIFICATION_TITLE = "Bu eşya sizin olabilir mi?"
NOTIFICATION_BODY = (
    "Kayıp eşyanızla benzer özelliklere sahip bir eşya bulundu. "
    "Bulunan eşya ilanını inceleyebilirsiniz."
)
KH09_DELIVERY_NOTIFICATION_TITLE = "Bulduğunuz Eşyayı Güvenliğe Teslim Edin"
KH09_DELIVERY_NOTIFICATION_BODY = (
    "Bildirdiğiniz eşyanın envantere alınabilmesi için lütfen fiziksel olarak "
    "güvenlik birimine teslim ediniz. Eşyanız teslim alındıktan sonra güvenlik "
    "görevlisi tarafından sisteme kaydedilecektir."
)
FOUND_REPORT_APPROVED_NOTIFICATION_TITLE = "Bulunan Eşya Bildiriminiz Onaylandı"
FOUND_REPORT_APPROVED_NOTIFICATION_BODY = (
    "Bildirdiğiniz eşya güvenlik birimi tarafından onaylandı ve bulunan eşyalar "
    "listesinde yayınlandı."
)
TOKEN_RE = re.compile(r"[^a-z0-9]+")
TURKISH_TRANSLATION = str.maketrans({"ı": "i", "İ": "i", "ğ": "g", "ü": "u", "ş": "s", "ö": "o", "ç": "c"})


def _normalize(value):
    value = (value or "").translate(TURKISH_TRANSLATION).lower()
    value = "".join(
        char for char in unicodedata.normalize("NFKD", value)
        if not unicodedata.combining(char)
    )
    return " ".join(TOKEN_RE.sub(" ", value).split())


def _token_similarity(first, second):
    a, b = set(_normalize(first).split()), set(_normalize(second).split())
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _name_similarity(first, second):
    a, b = _normalize(first), _normalize(second)
    if not a or not b:
        return 0.0
    return max(SequenceMatcher(None, a, b).ratio(), _token_similarity(a, b))


def similarity_score(lost_listing, found_item):
    """Return a 0..1 score combining name, category, description, place, and date."""
    if lost_listing.category != found_item.category:
        return 0.0
    name = _name_similarity(lost_listing.item_name, found_item.item_name)
    description = _token_similarity(lost_listing.description, found_item.description)
    location = _token_similarity(lost_listing.estimated_location, found_item.found_location)
    date_distance = abs((lost_listing.lost_date - found_item.found_date).days)
    date_score = max(0.0, 1.0 - date_distance / 31.0)
    return 0.5 * name + 0.2 * description + 0.2 * location + 0.1 * date_score


def is_valid_lost_listing(listing):
    return listing.status in (LostListingStatus.ACTIVE, LostListingStatus.UNDER_REVIEW) and listing.found_at is None


def is_valid_found_item(item, *, now=None):
    now = now or timezone.now()
    if item.status not in (
        InventoryStatus.PENDING,
        InventoryStatus.ACTIVE,
        InventoryStatus.UNDER_REVIEW,
    ):
        return False
    if FoundItemReport.objects.filter(
        approved_inventory_id=item.pk,
        status=FoundItemReportStatus.PENDING,
    ).exists():
        return False
    return not item.found_at or item.found_at > now - timedelta(hours=5)


def _create_notification(lost_listing, found_item, *, threshold=0.52):
    try:
        with transaction.atomic():
            lost = LostItemListing.objects.select_for_update().filter(
                pk=lost_listing.pk,
                status__in=(LostListingStatus.ACTIVE, LostListingStatus.UNDER_REVIEW),
                found_at__isnull=True,
            ).select_related("owner").first()
            found = FoundItemInventory.objects.select_for_update().filter(
                pk=found_item.pk,
                status__in=(
                    InventoryStatus.PENDING,
                    InventoryStatus.ACTIVE,
                    InventoryStatus.UNDER_REVIEW,
                ),
            ).first()
            if lost is None or found is None or not is_valid_found_item(found):
                return False
            if similarity_score(lost, found) < threshold:
                return False
            _, created = ItemMatchNotification.objects.get_or_create(
                lost_listing=lost,
                found_item=found,
                defaults={
                    "recipient_id": lost.owner_id,
                    "title": NOTIFICATION_TITLE,
                    "message": NOTIFICATION_BODY,
                },
            )
            return created
    except IntegrityError:
        # The unique pair constraint also makes simultaneous backfill runs safe.
        return False


def match_new_lost_listing(listing):
    if not is_valid_lost_listing(listing):
        return 0
    found_items = FoundItemInventory.objects.filter(
        status__in=(
            InventoryStatus.PENDING,
            InventoryStatus.ACTIVE,
            InventoryStatus.UNDER_REVIEW,
        )
    ).exclude(source_report__status=FoundItemReportStatus.PENDING)
    return sum(_create_notification(listing, item) for item in found_items.iterator())


def match_new_found_item(item):
    if not is_valid_found_item(item):
        return 0
    lost_listings = LostItemListing.objects.filter(
        status__in=(LostListingStatus.ACTIVE, LostListingStatus.UNDER_REVIEW),
        found_at__isnull=True,
    )
    return sum(_create_notification(listing, item) for listing in lost_listings.iterator())


def backfill_item_matches(*, threshold=0.52):
    """Idempotently match all valid pairs; intended for a one-off management command."""
    found_items = FoundItemInventory.objects.filter(
        status__in=(
            InventoryStatus.PENDING,
            InventoryStatus.ACTIVE,
            InventoryStatus.UNDER_REVIEW,
        )
    ).exclude(source_report__status=FoundItemReportStatus.PENDING)
    lost_listings = LostItemListing.objects.filter(
        status__in=(LostListingStatus.ACTIVE, LostListingStatus.UNDER_REVIEW),
        found_at__isnull=True,
    )
    created = 0
    for item in found_items.iterator():
        if not is_valid_found_item(item):
            continue
        for listing in lost_listings.iterator():
            created += int(_create_notification(listing, item, threshold=threshold))
    return created


def notification_payload(notification):
    item = notification.found_item
    if item is not None:
        return {
            "id": notification.pk,
            "notification_type": "item_match",
            "title": notification.title or NOTIFICATION_TITLE,
            "message": notification.message or NOTIFICATION_BODY,
            "read": notification.read_at is not None,
            "created_at": notification.created_at.isoformat(),
            "found_item": {
                "id": item.pk,
                "item_name": item.item_name,
                "found_location": item.found_location,
                "found_date": item.found_date.isoformat(),
                "photo": item.photo.url if item.photo else None,
                "detail_url": f"/api/catalog/{item.pk}/",
            },
            "found_report": None,
        }

    report = notification.found_report
    notification_type = notification.notification_type
    if not notification_type or notification_type == NotificationType.ITEM_MATCH:
        notification_type = NotificationType.KH09_DELIVERY
    if notification_type == NotificationType.FOUND_REPORT_APPROVED:
        default_title = FOUND_REPORT_APPROVED_NOTIFICATION_TITLE
        default_body = FOUND_REPORT_APPROVED_NOTIFICATION_BODY
    else:
        default_title = KH09_DELIVERY_NOTIFICATION_TITLE
        default_body = KH09_DELIVERY_NOTIFICATION_BODY
    return {
        "id": notification.pk,
        "notification_type": notification_type,
        "title": notification.title or default_title,
        "message": notification.message or default_body,
        "read": notification.read_at is not None,
        "created_at": notification.created_at.isoformat(),
        "found_item": None,
        "found_report": (
            {
                "id": report.pk,
                "item_name": report.item_name,
                "found_location": report.found_location,
                "found_date": report.found_date.isoformat(),
                "status": report.status,
            }
            if report is not None
            else None
        ),
    }

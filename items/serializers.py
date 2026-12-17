"""JSON representation and validation for item API payloads."""

from django.core.exceptions import ValidationError
from django.utils import timezone

from campuslost.api import (
    ApiValidationError,
    add_error,
    raise_if_errors,
    required_date,
    required_text,
)
from campuslost.text_limits import MAX_FREE_TEXT_LENGTH
from items.constants import ClaimStatus, InventoryStatus, ItemCategory, NotificationType
from items.services import (
    validate_claim_proof_text,
    validate_claim_rejection_reason,
)


def _validate_item_fields(data: dict, fields: dict, date_field: str) -> dict:
    errors = {}
    values = {}
    for field, (label, max_length) in fields.items():
        if field == date_field:
            continue
        try:
            values[field] = required_text(
                data,
                field,
                label,
                max_length=max_length,
                trim=True,
            )
        except ApiValidationError as error:
            errors.update(error.errors)

    try:
        values[date_field] = required_date(data, date_field, fields[date_field][0])
    except ApiValidationError as error:
        errors.update(error.errors)

    category = data.get("category")
    if category not in ItemCategory.values:
        add_error(errors, "category", "Geçerli bir kategori seçiniz.")
    else:
        values["category"] = category

    if date_field in values and values[date_field] > timezone.localdate():
        add_error(errors, date_field, f"{fields[date_field][0]} bugünden ileri olamaz.")

    raise_if_errors(errors)
    return values


def validate_lost_listing(data: dict) -> dict:
    return _validate_item_fields(
        data,
        {
            "item_name": ("Eşya adı", MAX_FREE_TEXT_LENGTH),
            "estimated_location": ("Tahmini konum", MAX_FREE_TEXT_LENGTH),
            "description": ("Açıklama", MAX_FREE_TEXT_LENGTH),
            "lost_date": ("Kaybolma tarihi", None),
        },
        "lost_date",
    )


def validate_lost_listing_update(data: dict, listing) -> dict:
    allowed_fields = {"item_name", "category", "estimated_location", "description"}
    unknown_fields = set(data) - allowed_fields
    if unknown_fields:
        raise ApiValidationError(
            {"non_field_errors": ["Yalnızca ilan bilgileri güncellenebilir."]}
        )

    merged = {
        "item_name": listing.item_name,
        "category": listing.category,
        "estimated_location": listing.estimated_location,
        "description": listing.description,
        **data,
        "lost_date": listing.lost_date,
    }
    values = _validate_item_fields(
        merged,
        {
            "item_name": ("Eşya adı", MAX_FREE_TEXT_LENGTH),
            "estimated_location": ("Tahmini konum", MAX_FREE_TEXT_LENGTH),
            "description": ("Açıklama", MAX_FREE_TEXT_LENGTH),
            "lost_date": ("Kaybolma tarihi", None),
        },
        "lost_date",
    )
    return {field: values[field] for field in allowed_fields}


def validate_inventory(data: dict) -> dict:
    values = _validate_item_fields(
        data,
        {
            "item_name": ("Eşya adı", MAX_FREE_TEXT_LENGTH),
            "found_location": ("Bulunma yeri", MAX_FREE_TEXT_LENGTH),
            "storage_code": ("Dolap/raf kodu", 50),
            "description": ("Açıklama", MAX_FREE_TEXT_LENGTH),
            "found_date": ("Bulunma tarihi", None),
        },
        "found_date",
    )
    secret_details = data.get("secret_details", "")
    if secret_details is None:
        raise ApiValidationError(
            {"secret_details": ["Bu alan boş bırakılabilir ancak null olamaz."]}
        )
    secret_details = str(secret_details).strip()
    if len(secret_details) > MAX_FREE_TEXT_LENGTH:
        raise ApiValidationError(
            {"secret_details": [f"Bu alan en fazla {MAX_FREE_TEXT_LENGTH} karakter olabilir."]}
        )
    values["secret_details"] = secret_details
    return values


def validate_found_item_report(data: dict) -> dict:
    return _validate_item_fields(
        data,
        {
            "item_name": ("Eşya adı", MAX_FREE_TEXT_LENGTH),
            "found_location": ("Bulunma yeri", MAX_FREE_TEXT_LENGTH),
            "description": ("Açıklama", MAX_FREE_TEXT_LENGTH),
            "found_date": ("Bulunma tarihi", None),
        },
        "found_date",
    )


def serialize_lost_listing(listing) -> dict:
    return {
        "id": listing.id,
        "owner": listing.owner_id,
        "item_name": listing.item_name,
        "category": listing.category,
        "lost_date": listing.lost_date.isoformat(),
        "estimated_location": listing.estimated_location,
        "description": listing.description,
        "status": listing.get_status_display(),
        "found_at": listing.found_at.isoformat() if listing.found_at else None,
        "auto_delete_at": (
            listing.auto_delete_at.isoformat() if listing.auto_delete_at else None
        ),
        "created_at": listing.created_at.isoformat(),
        "updated_at": listing.updated_at.isoformat(),
    }


def serialize_found_item_report(report) -> dict:
    return {
        "id": report.id,
        "reporter": report.reporter_id,
        "item_name": report.item_name,
        "category": report.category,
        "found_location": report.found_location,
        "found_date": report.found_date.isoformat(),
        "description": report.description,
        "status": report.status,
        "inventory_id": report.approved_inventory_id,
        "inventory_recorded": report.approved_inventory_id is not None,
        "delivery_notification_sent": report.delivery_notifications.filter(
            notification_type=NotificationType.KH09_DELIVERY
        ).exists(),
        "created_at": report.created_at.isoformat(),
    }


def serialize_public_item(item) -> dict:
    return {
        "id": item.id,
        "inventory_code": item.inventory_code,
        "item_name": item.item_name,
        "category": item.category,
        "category_label": item.get_category_display(),
        "found_location": item.found_location,
        "found_date": item.found_date.isoformat(),
        "description": item.description,
        "photo": item.photo.url if item.photo else None,
        "status": item.get_status_display(),
        "created_at": item.created_at.isoformat(),
    }


def serialize_security_item(item) -> dict:
    return {
        "id": item.id,
        "inventory_code": item.inventory_code,
        "item_name": item.item_name,
        "category": item.category,
        "found_location": item.found_location,
        "found_date": item.found_date.isoformat(),
        "storage_code": item.storage_code,
        "description": item.description,
        "secret_details": item.secret_details,
        "photo": item.photo.url if item.photo else None,
        "status": item.status,
        "found_at": item.found_at.isoformat() if item.found_at else None,
        "auto_delete_at": (
            item.auto_delete_at.isoformat() if item.auto_delete_at else None
        ),
        "recorded_by": item.recorded_by_id,
        "recorded_by_name": item.recorded_by.full_name,
        "created_at": item.created_at.isoformat(),
        "updated_at": item.updated_at.isoformat(),
    }


def validate_claim_create(data: dict) -> dict:
    try:
        proof_text = validate_claim_proof_text(data.get("proof_text"))
    except ValidationError as error:
        raise ApiValidationError({"proof_text": list(error.messages)}) from None
    return {"proof_text": proof_text}


def validate_claim_rejection(data: dict) -> dict:
    try:
        reason = validate_claim_rejection_reason(
            data.get("rejection_reason"), required=True
        )
    except ValidationError as error:
        raise ApiValidationError({"rejection_reason": list(error.messages)}) from None
    return {"rejection_reason": reason}


def validate_claim_decision(data: dict) -> dict:
    decision = data.get("decision")
    if not isinstance(decision, str) or decision.strip() not in (
        ClaimStatus.APPROVED,
        ClaimStatus.REJECTED,
    ):
        raise ApiValidationError(
            {
                "decision": [
                    "Geçerli bir karar seçiniz ('Onaylandı' veya 'Reddedildi')."
                ]
            }
        )
    cleaned_decision = decision.strip()
    if cleaned_decision == ClaimStatus.REJECTED:
        reason = validate_claim_rejection(data)["rejection_reason"]
        return {"decision": cleaned_decision, "rejection_reason": reason}
    return {"decision": cleaned_decision, "rejection_reason": ""}


def serialize_claim_for_owner(claim) -> dict:
    delivery_notice = (
        "Güvenlikten teslim alabilirsiniz."
        if claim.status == ClaimStatus.APPROVED
        and claim.item.status != InventoryStatus.DELIVERED
        else None
    )
    return {
        "id": claim.id,
        "item_id": claim.item_id,
        "inventory_code": claim.item.inventory_code,
        "item_name": claim.item.item_name,
        "category": claim.item.category,
        "found_location": claim.item.found_location,
        "found_date": claim.item.found_date.isoformat(),
        "inventory_status": claim.item.get_status_display(),
        "user_id": claim.user_id,
        "proof_text": claim.proof_text,
        "status": claim.status,
        "rejection_reason": claim.rejection_reason,
        "delivery_notice": delivery_notice,
        "decided_at": claim.decided_at.isoformat() if claim.decided_at else None,
        "created_at": claim.created_at.isoformat(),
        "updated_at": claim.updated_at.isoformat(),
    }


def serialize_claim_for_security(claim) -> dict:
    return {
        "id": claim.id,
        "status": claim.status,
        "proof_text": claim.proof_text,
        "rejection_reason": claim.rejection_reason,
        "decided_by": claim.decided_by_id,
        "decided_by_name": claim.decided_by.full_name if claim.decided_by_id else None,
        "decided_at": claim.decided_at.isoformat() if claim.decided_at else None,
        "created_at": claim.created_at.isoformat(),
        "updated_at": claim.updated_at.isoformat(),
        "claimant": {
            "id": claim.user_id,
            "email": claim.user.email,
            "full_name": claim.user.full_name,
        },
        "item": serialize_security_item(claim.item),
    }

"""Flask blueprint for lost-item, catalog, and security API endpoints."""

from datetime import date

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from flask import Blueprint, Response, g, jsonify, request

from campuslost import web_store
from campuslost.api import (
    ApiValidationError,
    authenticated,
    optional_date_query,
    request_data,
    role_required,
)
from campuslost.store_errors import IslemHatasi
from campuslost.store_lost import visible_lost_listings
from campuslost.text_limits import MAX_FREE_TEXT_LENGTH
from items.constants import (
    ClaimStatus,
    FoundItemReportStatus,
    InventoryStatus,
    LostListingStatus,
    normalize_choice_value,
)
from items.models import (
    ClaimRequest,
    FoundItemInventory,
    FoundItemReport,
    ItemMatchNotification,
    LostItemListing,
)
from items.archive_excel import build_monthly_archive_xlsx
from items.matching import notification_payload
from items.report_pdf import build_monthly_report_pdf
from items.serializers import (
    serialize_claim_for_owner,
    serialize_claim_for_security,
    serialize_found_item_report,
    serialize_lost_listing,
    serialize_public_item,
    serialize_security_item,
    validate_claim_create,
    validate_claim_decision,
    validate_claim_rejection,
    validate_found_item_report,
    validate_inventory,
    validate_lost_listing,
    validate_lost_listing_update,
)
from items.services import (
    approve_claim_request,
    approve_found_item_report,
    create_claim_request,
    create_inventory_item,
    create_found_item_report,
    create_lost_listing,
    deliver_claim_request,
    filter_public_found_items,
    monthly_inventory_statistics,
    monthly_inventory_report_history,
    record_inventory_for_found_report,
    reject_claim_request,
    send_found_report_delivery_notification,
    update_lost_listing_status,
    visible_found_inventory,
)


items_api = Blueprint("items_api", __name__)


@items_api.get("/api/notifications/")
@role_required("is_student_staff", "Bildirimlere yalnızca öğrenci/personel erişebilir.")
def notifications_list_view():
    notifications = ItemMatchNotification.objects.filter(
        recipient=g.current_user,
        hidden_by_recipient=False,
    ).select_related("found_item", "found_report")
    return jsonify({
        "unread_count": notifications.filter(read_at__isnull=True).count(),
        "count": notifications.count(),
        "results": [notification_payload(n) for n in notifications],
    })


@items_api.get("/api/notifications/unread-count/")
@role_required("is_student_staff", "Bildirimlere yalnızca öğrenci/personel erişebilir.")
def notifications_unread_count_view():
    return jsonify({
        "unread_count": ItemMatchNotification.objects.filter(
            recipient=g.current_user,
            hidden_by_recipient=False,
            read_at__isnull=True,
        ).count()
    })


@items_api.patch("/api/notifications/<int:pk>/read/")
@role_required("is_student_staff", "Bildirimlere yalnızca öğrenci/personel erişebilir.")
def notification_mark_read_view(pk):
    notification = get_object_or_404(
        ItemMatchNotification, pk=pk, recipient=g.current_user
    )
    if notification.read_at is None:
        notification.read_at = timezone.now()
        notification.save(update_fields=["read_at"])
    return jsonify(notification_payload(notification))


@items_api.get("/api/")
@authenticated
def api_overview_view():
    return jsonify(
        {
            "service": "CampusLost",
            "status": "active",
            "authenticated_user": {
                "id": g.current_user.id,
                "role": g.current_user.role,
            },
        }
    )


@items_api.route("/api/lost-listings/", methods=["GET", "POST"])
@role_required(
    "is_student_staff", "Bu işlem yalnızca Öğrenci/Personel içindir."
)
def lost_listings_view():
    if request.method == "GET":
        listings = visible_lost_listings(
            LostItemListing.objects.select_related("owner")
        ).order_by("-created_at")
        page = Paginator(listings, 24).get_page(request.args.get("page"))
        return jsonify(
            {
                "count": page.paginator.count,
                "results": [
                    serialize_lost_listing(listing) for listing in page.object_list
                ],
            }
        )

    values = validate_lost_listing(request_data())
    listing = create_lost_listing(
        owner=g.current_user,
        item_name=values["item_name"],
        category=values["category"],
        lost_date=values["lost_date"],
        estimated_location=values["estimated_location"],
        description=values["description"],
    )
    return jsonify(serialize_lost_listing(listing)), 201


@items_api.patch("/api/lost-listings/<int:pk>/")
@role_required("is_student_staff", "Bu işlem yalnızca Öğrenci/Personel içindir.")
def lost_listing_update_view(pk):
    listing = get_object_or_404(LostItemListing, pk=pk, owner=g.current_user)
    if listing.status == LostListingStatus.FOUND:
        return jsonify({"detail": "Sahibine teslim edilen ilanlar güncellenemez."}), 400
    values = validate_lost_listing_update(request_data(), listing)
    try:
        web_store.edit_user_item(
            pk,
            user=g.current_user,
            fields=values,
            new_images=[],
        )
    except IslemHatasi as error:
        return jsonify({"detail": str(error)}), 400
    listing.refresh_from_db()
    return jsonify(serialize_lost_listing(listing))


@items_api.post("/api/lost-listings/<int:pk>/close/")
@role_required("is_student_staff", "Bu işlem yalnızca Öğrenci/Personel içindir.")
def lost_listing_close_view(pk):
    listing = get_object_or_404(LostItemListing, pk=pk, owner=g.current_user)
    try:
        web_store.close_user_listing(pk, user=g.current_user)
    except IslemHatasi as error:
        return jsonify({"detail": str(error)}), 400
    listing.refresh_from_db()
    return jsonify(serialize_lost_listing(listing))


@items_api.route("/api/found-reports/", methods=["GET", "POST"])
@role_required("is_student_staff", "Bu işlem yalnızca Öğrenci/Personel içindir.")
def found_item_reports_view():
    if request.method == "POST":
        values = validate_found_item_report(request_data())
        report = create_found_item_report(reporter=g.current_user, **values)
        return jsonify(serialize_found_item_report(report)), 201

    reports = FoundItemReport.objects.filter(reporter=g.current_user).select_related(
        "reporter", "approved_inventory"
    )
    return jsonify(
        {
            "count": reports.count(),
            "results": [serialize_found_item_report(report) for report in reports],
        }
    )


@items_api.get("/api/found-reports/<int:pk>/")
@role_required("is_student_staff", "Bu işlem yalnızca Öğrenci/Personel içindir.")
def found_item_report_detail_view(pk):
    report = get_object_or_404(
        FoundItemReport.objects.select_related("reporter", "approved_inventory"),
        pk=pk,
        reporter=g.current_user,
    )
    return jsonify(serialize_found_item_report(report))


@items_api.get("/api/security/found-reports/")
@role_required("is_security_officer", "Bu işlem yalnızca Güvenlik Görevlisi içindir.")
def security_found_item_reports_view():
    reports = FoundItemReport.objects.select_related(
        "reporter", "approved_inventory"
    )
    return jsonify(
        {
            "count": reports.count(),
            "results": [serialize_found_item_report(report) for report in reports],
        }
    )


@items_api.post("/api/security/found-reports/<int:pk>/notify/")
@role_required("is_security_officer", "Bu işlem yalnızca Güvenlik Görevlisi içindir.")
def security_found_report_notify_view(pk):
    report = get_object_or_404(
        FoundItemReport.objects.select_related("reporter"),
        pk=pk,
    )
    notification, created = send_found_report_delivery_notification(
        report=report, actor=g.current_user
    )
    payload = notification_payload(notification)
    if not created:
        return (
            jsonify(
                {
                    "detail": "Bu bildirim için teslim bildirimi zaten gönderildi.",
                    "already_sent": True,
                    "notification": payload,
                }
            ),
            409,
        )
    return (
        jsonify(
            {
                "detail": "Kullanıcıya teslim bildirimi gönderildi.",
                "already_sent": False,
                "notification": payload,
            }
        ),
        201,
    )


@items_api.post("/api/security/found-reports/<int:pk>/approve/")
@role_required("is_security_officer", "Bu işlem yalnızca Güvenlik Görevlisi içindir.")
def security_found_report_approve_view(pk):
    report = get_object_or_404(
        FoundItemReport.objects.select_related("reporter", "approved_inventory"),
        pk=pk,
    )
    approved = approve_found_item_report(report=report, approved_by=g.current_user)
    return jsonify(serialize_found_item_report(approved))


@items_api.get("/api/catalog/")
@authenticated
def catalog_list_view():
    if request.args:
        keyword = request.args.get("q", "").strip()
        location = request.args.get("location", "").strip()
        if len(keyword) > MAX_FREE_TEXT_LENGTH:
            raise ApiValidationError(
                {"q": [f"Arama en fazla {MAX_FREE_TEXT_LENGTH} karakter olabilir."]}
            )
        if len(location) > MAX_FREE_TEXT_LENGTH:
            raise ApiValidationError(
                {
                    "location": [
                        f"Konum araması en fazla {MAX_FREE_TEXT_LENGTH} karakter olabilir."
                    ]
                }
            )
        queryset = filter_public_found_items(
            category=request.args.get("category", "").strip(),
            exact_date=optional_date_query(request.args.get("date"), "date"),
            date_from=optional_date_query(request.args.get("date_from"), "date_from"),
            date_to=optional_date_query(request.args.get("date_to"), "date_to"),
            location=location,
            status=request.args.get("status", "").strip(),
            keyword=keyword,
        )
    else:
        queryset = filter_public_found_items()

    page = Paginator(queryset, 24).get_page(request.args.get("page"))
    results = [serialize_public_item(item) for item in page.object_list]
    response = {"count": page.paginator.count, "results": results}
    if not results:
        response["message"] = "Kayıt bulunamadı."
    return jsonify(response)


@items_api.get("/api/catalog/<int:pk>/")
@authenticated
def catalog_detail_view(pk):
    item = get_object_or_404(
        FoundItemInventory.objects.exclude(status=InventoryStatus.DELIVERED)
        .exclude(source_report__status=FoundItemReportStatus.PENDING)
        .defer(
            "secret_details",
            "storage_code",
        ),
        pk=pk,
    )
    return jsonify(serialize_public_item(item))


@items_api.post("/api/catalog/<int:pk>/claims/")
@role_required("is_student_staff", "Sahiplik talebini yalnızca Öğrenci/Personel oluşturabilir.")
def catalog_claim_create_view(pk):
    item = get_object_or_404(FoundItemInventory, pk=pk)
    values = validate_claim_create(request_data())
    claim = create_claim_request(
        item=item,
        user=g.current_user,
        proof_text=values["proof_text"],
    )
    return jsonify(serialize_claim_for_owner(claim)), 201


@items_api.get("/api/claims/")
@role_required("is_student_staff", "Bu işlem yalnızca Öğrenci/Personel içindir.")
def my_claims_list_view():
    queryset = ClaimRequest.objects.filter(user=g.current_user).select_related("item")
    claim_status = request.args.get("status", "").strip()
    if claim_status:
        if claim_status not in ClaimStatus.values:
            raise ApiValidationError({"status": ["Geçerli bir talep durumu seçiniz."]})
        queryset = queryset.filter(status=claim_status)
    page = Paginator(queryset, 24).get_page(request.args.get("page"))
    return jsonify(
        {
            "count": page.paginator.count,
            "results": [serialize_claim_for_owner(claim) for claim in page.object_list],
        }
    )


@items_api.get("/api/claims/<int:pk>/")
@role_required("is_student_staff", "Bu işlem yalnızca Öğrenci/Personel içindir.")
def my_claim_detail_view(pk):
    claim = get_object_or_404(
        ClaimRequest.objects.select_related("item"),
        pk=pk,
        user=g.current_user,
    )
    return jsonify(serialize_claim_for_owner(claim))


@items_api.get("/api/security/panel/")
@role_required("is_security_officer", "Bu işlem yalnızca Güvenlik Görevlisi içindir.")
def security_panel_view():
    return jsonify(
        {
            "pending_count": FoundItemInventory.objects.filter(status=InventoryStatus.PENDING).count(),
            "review_count": FoundItemInventory.objects.filter(status=InventoryStatus.UNDER_REVIEW).count(),
            "delivered_count": FoundItemInventory.objects.filter(status=InventoryStatus.DELIVERED).count(),
            "total_count": FoundItemInventory.objects.count(),
            "monthly_statistics": monthly_inventory_statistics(),
        }
    )


def _parse_report_month_arg() -> date:
    month_text = request.args.get("month", "").strip()
    if not month_text:
        return timezone.localdate().replace(day=1)
    try:
        month_start = date.fromisoformat(f"{month_text}-01")
    except ValueError:
        raise ApiValidationError(
            {"month": ["Ay YYYY-MM biçiminde geçerli bir değer olmalıdır."]}
        ) from None
    if month_start.strftime("%Y-%m") != month_text:
        raise ApiValidationError(
            {"month": ["Ay YYYY-MM biçiminde geçerli bir değer olmalıdır."]}
        )
    return month_start


@items_api.get("/api/security/reports/monthly/")
@role_required("is_security_officer", "Aylık raporlara yalnızca Güvenlik Görevlisi erişebilir.")
def monthly_inventory_report_view():
    month_start = _parse_report_month_arg()
    return jsonify({"report": monthly_inventory_statistics(on_date=month_start)})


@items_api.get("/api/security/reports/monthly/pdf/")
@role_required("is_security_officer", "Aylık raporlara yalnızca Güvenlik Görevlisi erişebilir.")
def monthly_inventory_report_pdf_view():
    month_start = _parse_report_month_arg()
    report = monthly_inventory_statistics(on_date=month_start)
    officer_name = (getattr(g.current_user, "full_name", "") or "").strip() or "Güvenlik Görevlisi"
    pdf_bytes = build_monthly_report_pdf(
        report,
        month_start=month_start,
        officer_name=officer_name,
    )
    disposition = "attachment" if request.args.get("download") == "1" else "inline"
    filename = f"campuslost-rapor-{report['month']}.pdf"
    return Response(
        pdf_bytes,
        mimetype="application/pdf",
        headers={
            "Content-Disposition": f'{disposition}; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@items_api.get("/api/security/reports/monthly/history/")
@role_required("is_security_officer", "Aylık raporlara yalnızca Güvenlik Görevlisi erişebilir.")
def monthly_inventory_report_history_view():
    return jsonify({"results": monthly_inventory_report_history()})


@items_api.get("/api/security/archive/excel/")
@role_required("is_security_officer", "Arşiv raporlarına yalnızca Güvenlik Görevlisi erişebilir.")
def monthly_archive_excel_view():
    month_start = _parse_report_month_arg()
    filename, xlsx_bytes = build_monthly_archive_xlsx(on_date=month_start)
    return Response(
        xlsx_bytes,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@items_api.route("/api/security/inventory/", methods=["GET", "POST"])
@role_required("is_security_officer", "Bu işlem yalnızca Güvenlik Görevlisi içindir.")
def inventory_list_view():
    if request.method == "POST":
        data = request_data()
        found_report_id = data.pop("found_report_id", None)
        with transaction.atomic():
            report = None
            if found_report_id not in (None, ""):
                try:
                    found_report_id = int(found_report_id)
                except (TypeError, ValueError):
                    raise ApiValidationError(
                        {"found_report_id": ["Geçerli bir bildirim numarası giriniz."]}
                    ) from None
                report = get_object_or_404(
                    FoundItemReport.objects.select_for_update(),
                    pk=found_report_id,
                )
                if report.status != FoundItemReportStatus.PENDING:
                    raise ApiValidationError(
                        {"found_report_id": ["Bu bildirim zaten onaylanmış."]}
                    )
                if report.approved_inventory_id is not None:
                    raise ApiValidationError(
                        {"found_report_id": ["Bu bildirim için envanter kaydı zaten oluşturulmuş."]}
                    )
                for field in ("item_name", "category", "found_location", "found_date", "description"):
                    data.setdefault(field, getattr(report, field))

            values = validate_inventory(data)
            photos = request.files.getlist("photo")
            if len(photos) > 1:
                raise ApiValidationError(
                    {"photo": ["Yalnızca bir fotoğraf yükleyebilirsiniz."]}
                )
            photo = photos[0] if photos else None
            uploaded_photo = None
            if photo and photo.filename:
                uploaded_photo = SimpleUploadedFile(
                    photo.filename,
                    photo.read(),
                    content_type=photo.mimetype,
                )
            if report is not None:
                _, item = record_inventory_for_found_report(
                    report=report,
                    recorded_by=g.current_user,
                    item_name=values["item_name"],
                    category=values["category"],
                    found_location=values["found_location"],
                    found_date=values["found_date"],
                    storage_code=values["storage_code"],
                    description=values["description"],
                    secret_details=values["secret_details"],
                    photo=uploaded_photo,
                )
            else:
                item = create_inventory_item(
                    recorded_by=g.current_user,
                    item_name=values["item_name"],
                    category=values["category"],
                    found_location=values["found_location"],
                    found_date=values["found_date"],
                    storage_code=values["storage_code"],
                    description=values["description"],
                    secret_details=values["secret_details"],
                    photo=uploaded_photo,
                )
        return jsonify(serialize_security_item(item)), 201

    queryset = visible_found_inventory(
        FoundItemInventory.objects.select_related("recorded_by")
    )
    category = request.args.get("category", "").strip()
    inventory_status = request.args.get("status", "").strip()
    storage_code = request.args.get("storage_code", "").strip()
    keyword = request.args.get("q", "").strip()
    if len(keyword) > MAX_FREE_TEXT_LENGTH:
        raise ApiValidationError(
            {"q": [f"Arama en fazla {MAX_FREE_TEXT_LENGTH} karakter olabilir."]}
        )
    if len(storage_code) > 50:
        raise ApiValidationError(
            {"storage_code": ["Dolap/raf kodu en fazla 50 karakter olabilir."]}
        )
    if category:
        queryset = queryset.filter(category=category)
    if inventory_status:
        queryset = queryset.filter(
            status=normalize_choice_value(inventory_status, InventoryStatus.choices)
        )
    if storage_code:
        queryset = queryset.filter(storage_code__icontains=storage_code)
    if keyword:
        queryset = queryset.filter(
            Q(item_name__icontains=keyword)
            | Q(inventory_code__icontains=keyword)
            | Q(storage_code__icontains=keyword)
            | Q(found_location__icontains=keyword)
            | Q(description__icontains=keyword)
        )

    queryset = queryset.order_by("-created_at")
    page = Paginator(queryset, 25).get_page(request.args.get("page"))
    return jsonify(
        {
            "count": page.paginator.count,
            "results": [
                serialize_security_item(item) for item in page.object_list
            ],
        }
    )


@items_api.get("/api/security/inventory/<int:pk>/")
@role_required("is_security_officer", "Bu işlem yalnızca Güvenlik Görevlisi içindir.")
def inventory_detail_view(pk):
    item = get_object_or_404(
        FoundItemInventory.objects.select_related("recorded_by"),
        pk=pk,
    )
    return jsonify(
        {
            "item": serialize_security_item(item),
            "same_locker_count": FoundItemInventory.objects.filter(
                storage_code=item.storage_code
            ).count(),
        }
    )


@items_api.get("/api/security/lost-listings/")
@role_required("is_security_officer", "Bu işlem yalnızca Güvenlik Görevlisi içindir.")
def security_lost_listings_view():
    listings = visible_lost_listings(
        LostItemListing.objects.select_related("owner")
    ).order_by("-created_at")
    page = Paginator(listings, 24).get_page(request.args.get("page"))
    return jsonify(
        {
            "count": page.paginator.count,
            "results": [serialize_lost_listing(listing) for listing in page.object_list],
        }
    )


@items_api.patch("/api/security/lost-listings/<int:pk>/")
@role_required("is_security_officer", "Bu işlem yalnızca Güvenlik Görevlisi içindir.")
def security_lost_listing_status_view(pk):
    status = request_data().get("status")
    if not isinstance(status, str) or not status.strip():
        raise ApiValidationError({"status": ["Durum alanı zorunludur."]})

    listing = get_object_or_404(LostItemListing, pk=pk)
    updated = update_lost_listing_status(
        listing=listing,
        updated_by=g.current_user,
        status=status.strip(),
    )
    return jsonify(serialize_lost_listing(updated))


@items_api.get("/api/security/claims/")
@role_required("is_security_officer", "Bu işlem yalnızca Güvenlik Görevlisi içindir.")
def security_claims_list_view():
    queryset = ClaimRequest.objects.select_related(
        "user", "decided_by", "item", "item__recorded_by"
    )
    claim_status = request.args.get("status", "").strip()
    if claim_status:
        if claim_status not in ClaimStatus.values:
            raise ApiValidationError({"status": ["Geçerli bir talep durumu seçiniz."]})
        queryset = queryset.filter(status=claim_status)

    item_id = request.args.get("item_id", "").strip()
    if item_id:
        try:
            parsed_item_id = int(item_id)
        except ValueError:
            raise ApiValidationError(
                {"item_id": ["Geçerli bir eşya numarası giriniz."]}
            ) from None
        queryset = queryset.filter(item_id=parsed_item_id)

    page = Paginator(queryset, 25).get_page(request.args.get("page"))
    return jsonify(
        {
            "count": page.paginator.count,
            "results": [
                serialize_claim_for_security(claim) for claim in page.object_list
            ],
        }
    )


@items_api.get("/api/security/claims/<int:pk>/")
@role_required("is_security_officer", "Bu işlem yalnızca Güvenlik Görevlisi içindir.")
def security_claim_detail_view(pk):
    claim = get_object_or_404(
        ClaimRequest.objects.select_related(
            "user", "decided_by", "item", "item__recorded_by"
        ),
        pk=pk,
    )
    return jsonify(serialize_claim_for_security(claim))


@items_api.post("/api/security/claims/<int:pk>/approve/")
@role_required("is_security_officer", "Sahiplik talebi kararını yalnızca Güvenlik Görevlisi verebilir.")
def security_claim_approve_view(pk):
    claim = get_object_or_404(
        ClaimRequest.objects.select_related(
            "user", "decided_by", "item", "item__recorded_by"
        ),
        pk=pk,
    )
    decided = approve_claim_request(claim=claim, decided_by=g.current_user)
    decided = ClaimRequest.objects.select_related(
        "user", "decided_by", "item", "item__recorded_by"
    ).get(pk=decided.pk)
    return jsonify(serialize_claim_for_security(decided))


@items_api.post("/api/security/claims/<int:pk>/reject/")
@role_required("is_security_officer", "Sahiplik talebi kararını yalnızca Güvenlik Görevlisi verebilir.")
def security_claim_reject_view(pk):
    claim = get_object_or_404(
        ClaimRequest.objects.select_related(
            "user", "decided_by", "item", "item__recorded_by"
        ),
        pk=pk,
    )
    values = validate_claim_rejection(request_data())
    decided = reject_claim_request(
        claim=claim,
        decided_by=g.current_user,
        rejection_reason=values["rejection_reason"],
    )
    decided = ClaimRequest.objects.select_related(
        "user", "decided_by", "item", "item__recorded_by"
    ).get(pk=decided.pk)
    return jsonify(serialize_claim_for_security(decided))


@items_api.post("/api/security/claims/<int:pk>/decision/")
@role_required("is_security_officer", "Sahiplik talebi kararını yalnızca Güvenlik Görevlisi verebilir.")
def security_claim_decision_view(pk):
    claim = get_object_or_404(
        ClaimRequest.objects.select_related(
            "user", "decided_by", "item", "item__recorded_by"
        ),
        pk=pk,
    )
    values = validate_claim_decision(request_data())
    if values["decision"] == ClaimStatus.APPROVED:
        decided = approve_claim_request(claim=claim, decided_by=g.current_user)
    else:
        decided = reject_claim_request(
            claim=claim,
            decided_by=g.current_user,
            rejection_reason=values["rejection_reason"],
        )
    decided = ClaimRequest.objects.select_related(
        "user", "decided_by", "item", "item__recorded_by"
    ).get(pk=decided.pk)
    return jsonify(serialize_claim_for_security(decided))


@items_api.post("/api/security/claims/<int:pk>/deliver/")
@role_required("is_security_officer", "Bu işlem yalnızca Güvenlik Görevlisi içindir.")
def claim_delivery_view(pk):
    claim = get_object_or_404(ClaimRequest.objects.select_related("item", "user"), pk=pk)
    delivered = deliver_claim_request(claim=claim, delivered_by=g.current_user)
    return jsonify(
        {
            "claim_id": delivered.pk,
            "item_id": delivered.item_id,
            "user_id": delivered.user_id,
            "status": delivered.status,
            "inventory_status": delivered.item.status,
            "delivered_at": delivered.item.delivered_at.isoformat(),
        }
    )

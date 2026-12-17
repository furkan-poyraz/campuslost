"""Aylık otomatik yenilenen arşiv teslim kayıt defteri (Excel / .xlsx) servisi.

Her takvim ayı için yalnızca o ay içinde teslim edilen (`status='Teslim Edildi'`)
eşyaları kronolojik olarak listeler. Yeni ay başladığında varsayılan rapor otomatik
olarak yeni döneme geçerek sıfırlanmış (tertemiz) bir kayıt defteri üretir.
"""

from __future__ import annotations

from datetime import date, datetime
from io import BytesIO
from xml.sax.saxutils import escape
import zipfile

from django.utils import timezone

from items.constants import ClaimStatus, InventoryStatus
from items.models import FoundItemInventory, ItemMatchNotification, LostItemListing
from items.report_pdf import format_month_tr

LEDGER_HEADERS = (
    "Sıra No",
    "Envanter Kodu",
    "Eşya Adı",
    "Türü",
    "Konumu",
    "Kaybolma Tarihi",
    "Bulunma Tarihi",
    "Teslim Tarihi",
    "Kime Verildiği",
)

_COL_LETTERS = ("A", "B", "C", "D", "E", "F", "G", "H", "I")


def month_bounds(on_date: date | None = None) -> tuple[date, datetime, datetime]:
    """Verilen tarihin takvim ayı için (ay_başı, başlangıç_dt, sonraki_ay_başı_dt) döner."""
    target = on_date or timezone.localdate()
    month_start = target.replace(day=1)
    if month_start.month == 12:
        next_month = date(month_start.year + 1, 1, 1)
    else:
        next_month = date(month_start.year, month_start.month + 1, 1)

    tz = timezone.get_current_timezone()
    start_dt = timezone.make_aware(datetime.combine(month_start, datetime.min.time()), tz)
    end_dt = timezone.make_aware(datetime.combine(next_month, datetime.min.time()), tz)
    return month_start, start_dt, end_dt


def _resolve_lost_date(item: FoundItemInventory, recipient) -> date | None:
    """Teslim alan kullanıcının eşleşen kayıp ilanından kaybolma tarihini bulur."""
    if recipient is None:
        return None
    match_notification = (
        ItemMatchNotification.objects.filter(
            found_item=item,
            recipient=recipient,
            lost_listing__isnull=False,
        )
        .select_related("lost_listing")
        .order_by("-created_at")
        .first()
    )
    if match_notification is not None and match_notification.lost_listing is not None:
        return match_notification.lost_listing.lost_date

    candidate = (
        LostItemListing.objects.filter(
            owner=recipient,
            category=item.category,
            lost_date__lte=item.found_date,
        )
        .order_by("-lost_date", "-created_at")
        .first()
    )
    return candidate.lost_date if candidate is not None else None


def monthly_archive_ledger_rows(*, on_date: date | None = None) -> tuple[date, list[dict]]:
    """Belirtilen ay içinde teslim edilmiş arşiv eşyalarını kayıt defteri satırlarına dönüştürür.

    Yeni bir aya girildiğinde önceki ay kayıtları dahil edilmez; defter sıfırdan başlar.
    """
    month_start, start_dt, end_dt = month_bounds(on_date)
    delivered_items = (
        FoundItemInventory.objects.filter(
            status=InventoryStatus.DELIVERED,
            delivered_at__gte=start_dt,
            delivered_at__lt=end_dt,
        )
        .prefetch_related("claim_requests__user")
        .order_by("delivered_at", "id")
    )

    rows: list[dict] = []
    for index, item in enumerate(delivered_items, start=1):
        approved_claim = next(
            (c for c in item.claim_requests.all() if c.status == ClaimStatus.APPROVED),
            None,
        )
        recipient = approved_claim.user if approved_claim is not None else None
        recipient_name = (
            ((recipient.full_name or "").strip() or recipient.email)
            if recipient is not None
            else "-"
        )
        lost_date = _resolve_lost_date(item, recipient)
        delivered_local = (
            timezone.localtime(item.delivered_at).strftime("%d.%m.%Y %H:%M")
            if item.delivered_at is not None
            else "-"
        )
        rows.append(
            {
                "row_number": index,
                "inventory_code": item.inventory_code,
                "item_name": item.item_name,
                "category": item.get_category_display(),
                "location": item.found_location,
                "lost_date": lost_date.strftime("%d.%m.%Y") if lost_date else "-",
                "found_date": item.found_date.strftime("%d.%m.%Y"),
                "delivered_at": delivered_local,
                "delivered_to": recipient_name,
            }
        )
    return month_start, rows


def _inline_str_cell(cell_ref: str, value: str, style_idx: int) -> str:
    safe_text = escape(str(value or ""))
    return (
        f'<c r="{cell_ref}" t="inlineStr" s="{style_idx}">'
        f'<is><t xml:space="preserve">{safe_text}</t></is></c>'
    )


def _number_cell(cell_ref: str, value: int, style_idx: int) -> str:
    return f'<c r="{cell_ref}" s="{style_idx}"><v>{int(value)}</v></c>'


def _build_sheet_xml(month_code: str, month_tr: str, rows: list[dict]) -> str:
    col_widths = [10, 17, 26, 26, 22, 17, 17, 20, 26]
    for row in rows:
        values = (
            str(row["row_number"]),
            row["inventory_code"],
            row["item_name"],
            row["category"],
            row["location"],
            row["lost_date"],
            row["found_date"],
            row["delivered_at"],
            row["delivered_to"],
        )
        for idx, text in enumerate(values):
            col_widths[idx] = min(44, max(col_widths[idx], len(str(text)) + 4))

    cols_xml = "".join(
        f'<col min="{i + 1}" max="{i + 1}" width="{w}" customWidth="1"/>'
        for i, w in enumerate(col_widths)
    )

    xml_rows: list[str] = []

    # Satır 1: Başlık bandı (birleştirilmiş A1:I1, stil 1)
    title_text = f"CampusLost - Aylık Teslim Edilen Eşyalar Kayıt Defteri ({month_tr} / {month_code})"
    row1_cells = [_inline_str_cell("A1", title_text, 1)] + [
        f'<c r="{col}1" s="1"/>' for col in _COL_LETTERS[1:]
    ]
    xml_rows.append(f'<row r="1" ht="30" customHeight="1">{"".join(row1_cells)}</row>')

    # Satır 2: Dönem ve otomatik yenileme bilgisi (birleştirilmiş A2:I2, stil 2)
    meta_text = (
        f"Dönem: {month_tr} ({month_code})  |  Toplam Teslimat: {len(rows)}  |  "
        "Aylık Kayıt Defteri (her ay başında otomatik olarak yenilenir)"
    )
    row2_cells = [_inline_str_cell("A2", meta_text, 2)] + [
        f'<c r="{col}2" s="2"/>' for col in _COL_LETTERS[1:]
    ]
    xml_rows.append(f'<row r="2" ht="22" customHeight="1">{"".join(row2_cells)}</row>')

    # Satır 3: Sütun başlıkları (stil 3)
    header_cells = [
        _inline_str_cell(f"{_COL_LETTERS[idx]}3", header, 3)
        for idx, header in enumerate(LEDGER_HEADERS)
    ]
    xml_rows.append(f'<row r="3" ht="24" customHeight="1">{"".join(header_cells)}</row>')

    merges = ["A1:I1", "A2:I2"]

    if rows:
        for offset, row in enumerate(rows):
            row_idx = 4 + offset
            style_text = 4 if offset % 2 == 0 else 5
            style_center = 6 if offset % 2 == 0 else 7
            cells = [
                _number_cell(f"A{row_idx}", row["row_number"], style_center),
                _inline_str_cell(f"B{row_idx}", row["inventory_code"], style_center),
                _inline_str_cell(f"C{row_idx}", row["item_name"], style_text),
                _inline_str_cell(f"D{row_idx}", row["category"], style_text),
                _inline_str_cell(f"E{row_idx}", row["location"], style_text),
                _inline_str_cell(f"F{row_idx}", row["lost_date"], style_center),
                _inline_str_cell(f"G{row_idx}", row["found_date"], style_center),
                _inline_str_cell(f"H{row_idx}", row["delivered_at"], style_center),
                _inline_str_cell(f"I{row_idx}", row["delivered_to"], style_text),
            ]
            xml_rows.append(f'<row r="{row_idx}" ht="21" customHeight="1">{"".join(cells)}</row>')
    else:
        empty_text = f"{month_tr} dönemi için henüz teslim edilen eşya kaydı bulunmamaktadır."
        empty_cells = [_inline_str_cell("A4", empty_text, 8)] + [
            f'<c r="{col}4" s="8"/>' for col in _COL_LETTERS[1:]
        ]
        xml_rows.append(f'<row r="4" ht="24" customHeight="1">{"".join(empty_cells)}</row>')
        merges.append("A4:I4")

    merge_xml = "".join(f'<mergeCell ref="{ref}"/>' for ref in merges)
    last_row = max(4, 3 + len(rows))

    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<dimension ref="A1:I{last_row}"/>'
        "<sheetViews>"
        '<sheetView tabSelected="1" workbookViewId="0">'
        '<pane ySplit="3" topLeftCell="A4" activePane="bottomLeft" state="frozen"/>'
        "</sheetView>"
        "</sheetViews>"
        '<sheetFormatPr defaultRowHeight="20"/>'
        f"<cols>{cols_xml}</cols>"
        f'<sheetData>{"".join(xml_rows)}</sheetData>'
        f'<mergeCells count="{len(merges)}">{merge_xml}</mergeCells>'
        '<pageSetup orientation="landscape" paperSize="9"/>'
        "</worksheet>"
    )


_CONTENT_TYPES_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Override PartName="/xl/workbook.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
    '<Override PartName="/xl/worksheets/sheet1.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
    '<Override PartName="/xl/styles.xml" '
    'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
    "</Types>"
)

_ROOT_RELS_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" '
    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
    'Target="xl/workbook.xml"/>'
    "</Relationships>"
)

_WORKBOOK_RELS_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" '
    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
    'Target="worksheets/sheet1.xml"/>'
    '<Relationship Id="rId2" '
    'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" '
    'Target="styles.xml"/>'
    "</Relationships>"
)

_STYLES_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
    '<fonts count="5">'
    '<font><sz val="11"/><color rgb="FF0F172A"/><name val="Calibri"/></font>'
    '<font><b/><sz val="14"/><color rgb="FFFFFFFF"/><name val="Calibri"/></font>'
    '<font><sz val="10"/><color rgb="FF475569"/><name val="Calibri"/></font>'
    '<font><b/><sz val="11"/><color rgb="FF0F172A"/><name val="Calibri"/></font>'
    '<font><i/><sz val="11"/><color rgb="FF64748B"/><name val="Calibri"/></font>'
    "</fonts>"
    '<fills count="6">'
    '<fill><patternFill patternType="none"/></fill>'
    '<fill><patternFill patternType="gray125"/></fill>'
    '<fill><patternFill patternType="solid"><fgColor rgb="FF0F172A"/></patternFill></fill>'
    '<fill><patternFill patternType="solid"><fgColor rgb="FFF1F5F9"/></patternFill></fill>'
    '<fill><patternFill patternType="solid"><fgColor rgb="FFFACC15"/></patternFill></fill>'
    '<fill><patternFill patternType="solid"><fgColor rgb="FFF8FAFC"/></patternFill></fill>'
    "</fills>"
    '<borders count="2">'
    "<border><left/><right/><top/><bottom/><diagonal/></border>"
    '<border>'
    '<left style="thin"><color rgb="FFCBD5E1"/></left>'
    '<right style="thin"><color rgb="FFCBD5E1"/></right>'
    '<top style="thin"><color rgb="FFCBD5E1"/></top>'
    '<bottom style="thin"><color rgb="FFCBD5E1"/></bottom>'
    "<diagonal/>"
    "</border>"
    "</borders>"
    '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
    '<cellXfs count="9">'
    '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
    '<xf numFmtId="0" fontId="1" fillId="2" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="left" vertical="center"/></xf>'
    '<xf numFmtId="0" fontId="2" fillId="3" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="left" vertical="center"/></xf>'
    '<xf numFmtId="0" fontId="3" fillId="4" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf>'
    '<xf numFmtId="0" fontId="0" fillId="0" borderId="1" xfId="0" applyFont="1" applyBorder="1" applyAlignment="1"><alignment horizontal="left" vertical="center"/></xf>'
    '<xf numFmtId="0" fontId="0" fillId="5" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="left" vertical="center"/></xf>'
    '<xf numFmtId="0" fontId="0" fillId="0" borderId="1" xfId="0" applyFont="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf>'
    '<xf numFmtId="0" fontId="0" fillId="5" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf>'
    '<xf numFmtId="0" fontId="4" fillId="5" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf>'
    "</cellXfs>"
    "</styleSheet>"
)


def build_monthly_archive_xlsx(*, on_date: date | None = None) -> tuple[str, bytes]:
    """Belirtilen ay için (varsayılan: içinde bulunulan ay) Excel (.xlsx) kayıt defteri üretir."""
    month_start, rows = monthly_archive_ledger_rows(on_date=on_date)
    month_code = month_start.strftime("%Y-%m")
    month_tr = format_month_tr(month_code)
    sheet_name = f"Teslim Defteri {month_code}"
    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        "<sheets>"
        f'<sheet name="{escape(sheet_name)}" sheetId="1" r:id="rId1"/>'
        "</sheets>"
        "</workbook>"
    )
    sheet_xml = _build_sheet_xml(month_code, month_tr, rows)

    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", _CONTENT_TYPES_XML)
        zf.writestr("_rels/.rels", _ROOT_RELS_XML)
        zf.writestr("xl/workbook.xml", workbook_xml)
        zf.writestr("xl/_rels/workbook.xml.rels", _WORKBOOK_RELS_XML)
        zf.writestr("xl/styles.xml", _STYLES_XML)
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)

    filename = f"campuslost-arsiv-defteri-{month_code}.xlsx"
    return filename, buf.getvalue()

"""Görsel ve istatistiksel aylık envanter PDF raporu üreticisi (Pillow tabanlı)."""

from __future__ import annotations

from datetime import date, datetime
from io import BytesIO
from pathlib import Path

from django.db.models import Count
from django.utils import timezone
from PIL import Image, ImageDraw, ImageFont

from items.models import FoundItemInventory

TURKISH_MONTHS = {
    1: "Ocak",
    2: "Şubat",
    3: "Mart",
    4: "Nisan",
    5: "Mayıs",
    6: "Haziran",
    7: "Temmuz",
    8: "Ağustos",
    9: "Eylül",
    10: "Ekim",
    11: "Kasım",
    12: "Aralık",
}

_FONT_CANDIDATES_REGULAR = (
    Path(r"C:\Windows\Fonts\segoeui.ttf"),
    Path(r"C:\Windows\Fonts\arial.ttf"),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    Path("/usr/share/fonts/TTF/DejaVuSans.ttf"),
)
_FONT_CANDIDATES_BOLD = (
    Path(r"C:\Windows\Fonts\segoeuib.ttf"),
    Path(r"C:\Windows\Fonts\arialbd.ttf"),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    Path("/usr/share/fonts/TTF/DejaVuSans-Bold.ttf"),
)


def format_month_tr(month_text: str) -> str:
    """'YYYY-MM' biçimini 'Aralık 2026' biçimine çevirir."""
    try:
        year_str, month_str = month_text.split("-")
        month_num = int(month_str)
        return f"{TURKISH_MONTHS[month_num]} {int(year_str)}"
    except (ValueError, KeyError):
        return month_text


def _load_font(size: int, *, bold: bool = False):
    candidates = _FONT_CANDIDATES_BOLD if bold else _FONT_CANDIDATES_REGULAR
    for path in candidates:
        if path.is_file():
            try:
                return ImageFont.truetype(str(path), size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _month_category_breakdown(month_start: date) -> list[tuple[str, int]]:
    """Belirtilen ayda envantere eklenen kayıtların kategori dağılımı (en çoktan aza)."""
    if month_start.month == 12:
        next_month = date(month_start.year + 1, 1, 1)
    else:
        next_month = date(month_start.year, month_start.month + 1, 1)

    tz = timezone.get_current_timezone()
    start_dt = timezone.make_aware(datetime.combine(month_start, datetime.min.time()), tz)
    end_dt = timezone.make_aware(datetime.combine(next_month, datetime.min.time()), tz)

    rows = (
        FoundItemInventory.objects.filter(created_at__gte=start_dt, created_at__lt=end_dt)
        .values("category")
        .annotate(total=Count("id"))
        .order_by("-total", "category")
    )
    return [(row["category"], row["total"]) for row in rows]


def _draw_rounded_card(draw: ImageDraw.ImageDraw, box, *, fill, outline=None, radius=18, width=1):
    draw.rounded_rectangle(box, radius=radius, fill=fill, outline=outline, width=width)


def _fit_text(draw: ImageDraw.ImageDraw, text: str, font, max_width: int) -> str:
    """Metin max_width değerini aşarsa taşmadan '...' ile kısaltır."""
    if not text:
        return ""
    bbox = draw.textbbox((0, 0), text, font=font)
    if (bbox[2] - bbox[0]) <= max_width:
        return text
    ellipsis = "..."
    trimmed = text
    while len(trimmed) > 1:
        trimmed = trimmed[:-1]
        cand = trimmed.rstrip() + ellipsis
        cb = draw.textbbox((0, 0), cand, font=font)
        if (cb[2] - cb[0]) <= max_width:
            return cand
    return ellipsis


def _render_monthly_report_image(
    report: dict,
    *,
    month_start: date,
    officer_name: str = "Güvenlik Birimi",
    generated_at: datetime | None = None,
) -> Image.Image:
    """Aylık envanter istatistiklerinin görsel A4 rapor sayfasını çizer."""
    width, height = 1240, 1754  # A4 @ 150 DPI
    bg_color = (248, 250, 252)
    navy = (15, 23, 42)
    slate = (51, 65, 85)
    muted = (100, 116, 139)
    border = (226, 232, 240)
    white = (255, 255, 255)
    gold = (217, 159, 6)
    gold_light = (254, 249, 195)
    sky = (2, 132, 199)
    sky_light = (224, 242, 254)
    green = (22, 163, 74)
    green_light = (220, 252, 231)

    img = Image.new("RGB", (width, height), bg_color)
    draw = ImageDraw.Draw(img)

    f_logo = _load_font(26, bold=True)
    f_title = _load_font(32, bold=True)
    f_subtitle = _load_font(18)
    f_sec = _load_font(22, bold=True)
    f_kpi_label = _load_font(16, bold=True)
    f_kpi_val = _load_font(48, bold=True)
    f_body = _load_font(16)
    f_body_bold = _load_font(16, bold=True)
    f_small = _load_font(14)
    f_small_bold = _load_font(14, bold=True)

    month_code = report["month"]
    month_tr = format_month_tr(month_code)
    inv_count = int(report.get("inventory_created_count", 0))
    app_count = int(report.get("approved_count", 0))
    del_count = int(report.get("delivered_count", 0))
    now_local = timezone.localtime(generated_at or timezone.now())
    generated_str = now_local.strftime("%d.%m.%Y %H:%M")

    margin_x = 64
    content_w = width - 2 * margin_x

    # 1. Üst Başlık Bandı
    draw.rectangle([0, 0, width, 224], fill=navy)
    draw.rectangle([0, 218, width, 224], fill=(250, 204, 21))
    _draw_rounded_card(draw, [margin_x, 36, margin_x + 196, 84], fill=(250, 204, 21), radius=10)
    logo_bbox = draw.textbbox((0, 0), "CampusLost", font=f_logo)
    logo_x = margin_x + (196 - (logo_bbox[2] - logo_bbox[0])) // 2
    logo_y = 36 + (48 - (logo_bbox[3] - logo_bbox[1])) // 2 - logo_bbox[1]
    draw.text((logo_x, logo_y), "CampusLost", fill=navy, font=f_logo)

    draw.text((margin_x, 102), "Aylık Envanter ve İstatistik Raporu", fill=white, font=f_title)
    meta_line = _fit_text(
        draw,
        f"Dönem: {month_tr} ({month_code})   |   Hazırlayan: {officer_name}   |   Tarih: {generated_str}",
        f_subtitle,
        content_w,
    )
    draw.text((margin_x, 158), meta_line, fill=(203, 213, 225), font=f_subtitle)

    # 2. KPI Özet Kartları
    card_gap = 24
    card_w = (content_w - 2 * card_gap) // 3
    card_top = 256
    card_h = 192
    kpis = [
        ("Envantere Eklenen", inv_count, gold, gold_light, "Bu ay sisteme kaydedilen eşya"),
        ("Onaylanan Talepler", app_count, sky, sky_light, "Doğrulanan sahiplik talebi"),
        ("Teslim Edilen Eşyalar", del_count, green, green_light, "Sahibine teslim edilen eşya"),
    ]
    for idx, (label, value, accent, soft_bg, hint) in enumerate(kpis):
        x0 = margin_x + idx * (card_w + card_gap)
        x1 = x0 + card_w
        _draw_rounded_card(draw, [x0, card_top, x1, card_top + card_h], fill=white, outline=border, radius=16)
        draw.rounded_rectangle([x0, card_top, x1, card_top + 10], radius=6, fill=accent)

        badge_box = [x0 + 22, card_top + 24, x1 - 22, card_top + 60]
        _draw_rounded_card(draw, badge_box, fill=soft_bg, radius=8)
        lb = draw.textbbox((0, 0), label, font=f_kpi_label)
        ly = badge_box[1] + ((badge_box[3] - badge_box[1]) - (lb[3] - lb[1])) // 2 - lb[1]
        draw.text((x0 + 34, ly), label, fill=navy, font=f_kpi_label)

        draw.text((x0 + 26, card_top + 74), str(value), fill=accent, font=f_kpi_val)
        fitted_hint = _fit_text(draw, hint, f_small, card_w - 48)
        draw.text((x0 + 26, card_top + 150), fitted_hint, fill=muted, font=f_small)

    # 3. Tam Genişlik Görsel Sütun Grafiği
    chart_top = 480
    chart_h = 410
    _draw_rounded_card(
        draw,
        [margin_x, chart_top, width - margin_x, chart_top + chart_h],
        fill=white,
        outline=border,
        radius=16,
    )
    draw.text((margin_x + 32, chart_top + 26), "Aylık İşlem Dağılım Grafiği", fill=navy, font=f_sec)
    draw.text(
        (margin_x + 32, chart_top + 60),
        f"{month_tr} dönemi için envanter, onay ve teslimat sayıları karşılaştırması",
        fill=muted,
        font=f_small,
    )

    plot_x0 = margin_x + 86
    plot_x1 = width - margin_x - 48
    plot_y0 = chart_top + 116
    plot_y1 = chart_top + chart_h - 66
    plot_h = plot_y1 - plot_y0
    max_val = max(inv_count, app_count, del_count, 1)
    scale_max = max(4, ((max_val + 3) // 4) * 4)

    for step in range(5):
        frac = step / 4
        y = int(plot_y1 - frac * plot_h)
        tick_val = str(int(round(scale_max * frac)))
        draw.line([(plot_x0, y), (plot_x1, y)], fill=(226, 232, 240), width=1)
        tb = draw.textbbox((0, 0), tick_val, font=f_small)
        draw.text((plot_x0 - 16 - (tb[2] - tb[0]), y - (tb[3] - tb[1]) // 2 - tb[1]), tick_val, fill=muted, font=f_small)

    bars = [
        ("Envantere Eklenen", inv_count, gold),
        ("Onaylanan Talepler", app_count, sky),
        ("Teslim Edilen Eşyalar", del_count, green),
    ]
    slot_w = (plot_x1 - plot_x0) // 3
    bar_w = 136
    for idx, (bar_label, val, color) in enumerate(bars):
        center_x = plot_x0 + idx * slot_w + slot_w // 2
        bx0 = center_x - bar_w // 2
        bx1 = center_x + bar_w // 2
        bar_h = int((val / scale_max) * (plot_h - 18)) if val > 0 else 6
        by0 = plot_y1 - bar_h
        draw.rounded_rectangle([bx0, by0, bx1, plot_y1], radius=10, fill=color)

        val_text = str(val)
        vb = draw.textbbox((0, 0), val_text, font=f_body_bold)
        vw = vb[2] - vb[0]
        vh = vb[3] - vb[1]
        draw.text((center_x - vw // 2, by0 - vh - 12 - vb[1]), val_text, fill=navy, font=f_body_bold)

        lb = draw.textbbox((0, 0), bar_label, font=f_body_bold)
        lw = lb[2] - lb[0]
        draw.text((center_x - lw // 2, plot_y1 + 18), bar_label, fill=slate, font=f_body_bold)

    # 4. Kategori Bazlı Envanter Dağılımı
    cat_top = 922
    cat_h = 336
    _draw_rounded_card(
        draw,
        [margin_x, cat_top, width - margin_x, cat_top + cat_h],
        fill=white,
        outline=border,
        radius=16,
    )
    draw.text((margin_x + 32, cat_top + 26), "Kategori Bazlı Envanter Dağılımı", fill=navy, font=f_sec)
    draw.text(
        (margin_x + 32, cat_top + 60),
        f"{month_tr} döneminde mevcut envanter kayıtlarına göre kategori dağılımı",
        fill=muted,
        font=f_small,
    )

    categories = _month_category_breakdown(month_start)
    if categories:
        cat_max = max(cnt for _, cnt in categories)
        cat_colors = [gold, sky, green, (139, 92, 246), (249, 115, 22), (20, 184, 166)]
        visible_cats = categories[:5]
        label_max_w = 240
        track_x0 = margin_x + 32 + label_max_w + 20
        track_x1 = width - margin_x - 126
        track_w = track_x1 - track_x0
        for idx, (cat_name, cnt) in enumerate(visible_cats):
            cy = cat_top + 106 + idx * 42
            label_str = _fit_text(draw, str(cat_name), f_body, label_max_w)
            draw.text((margin_x + 32, cy), label_str, fill=slate, font=f_body)
            draw.rounded_rectangle([track_x0, cy + 3, track_x1, cy + 21], radius=9, fill=(226, 232, 240))
            fw = max(18, int(track_w * (cnt / cat_max)))
            draw.rounded_rectangle(
                [track_x0, cy + 3, track_x0 + fw, cy + 21],
                radius=9,
                fill=cat_colors[idx % len(cat_colors)],
            )
            draw.text((track_x1 + 18, cy), f"{cnt} adet", fill=navy, font=f_body_bold)
    else:
        empty_cat_msg = (
            "Bu dönem için henüz envanter kaydı bulunmamaktadır (aylık rapor her ay başında otomatik olarak sıfırlanır)."
            if inv_count == 0
            else "Bu dönem için aktif envanter kategori kaydı bulunmuyor (kalıcı aylık sayaçlar yukarıda yer almaktadır)."
        )
        draw.text(
            (margin_x + 32, cat_top + 150),
            _fit_text(draw, empty_cat_msg, f_body, content_w - 64),
            fill=muted,
            font=f_body,
        )

    # 5. Dönem Özet Tablosu
    tbl_top = 1290
    tbl_h = 342
    _draw_rounded_card(
        draw,
        [margin_x, tbl_top, width - margin_x, tbl_top + tbl_h],
        fill=white,
        outline=border,
        radius=16,
    )
    draw.text((margin_x + 32, tbl_top + 26), "Dönem Özet Tablosu", fill=navy, font=f_sec)

    tbl_x0 = margin_x + 24
    tbl_x1 = width - margin_x - 24
    col1_x = tbl_x0 + 18
    col2_x = tbl_x0 + 340
    col3_x = tbl_x0 + 585
    col1_w = col2_x - col1_x - 16
    col2_w = col3_x - col2_x - 16
    col3_w = tbl_x1 - col3_x - 16

    header_y = tbl_top + 76
    header_h = 44
    draw.rounded_rectangle([tbl_x0, header_y, tbl_x1, header_y + header_h], radius=8, fill=navy)
    hb = draw.textbbox((0, 0), "Gösterge", font=f_body_bold)
    hy = header_y + (header_h - (hb[3] - hb[1])) // 2 - hb[1]
    draw.text((col1_x, hy), "Gösterge", fill=white, font=f_body_bold)
    draw.text((col2_x, hy), "Değer", fill=white, font=f_body_bold)
    draw.text((col3_x, hy), "Açıklama", fill=white, font=f_body_bold)

    table_rows = [
        ("Rapor Dönemi", f"{month_tr} ({month_code})", "İstatistiklerin kapsadığı takvim ayı"),
        ("Envantere Eklenen Eşya", str(inv_count), "Güvenlik birimi tarafından envantere kaydedilen eşyalar"),
        ("Onaylanan Sahiplik Talebi", str(app_count), "Doğrulaması tamamlanıp onaylanan sahiplik talepleri"),
        ("Teslim Edilen Eşya", str(del_count), "Fiziksel teslimatı tamamlanıp arşive alınan eşyalar"),
    ]
    row_h = 50
    for idx, (metric, val, desc) in enumerate(table_rows):
        ry = header_y + header_h + 6 + idx * row_h
        row_bg = (248, 250, 252) if idx % 2 == 0 else white
        draw.rectangle([tbl_x0, ry, tbl_x1, ry + row_h], fill=row_bg)
        draw.line([(tbl_x0, ry + row_h), (tbl_x1, ry + row_h)], fill=border, width=1)

        mb = draw.textbbox((0, 0), metric, font=f_body_bold)
        ty = ry + (row_h - (mb[3] - mb[1])) // 2 - mb[1]
        draw.text((col1_x, ty), _fit_text(draw, metric, f_body_bold, col1_w), fill=navy, font=f_body_bold)
        draw.text((col2_x, ty), _fit_text(draw, val, f_body_bold, col2_w), fill=slate, font=f_body_bold)
        db = draw.textbbox((0, 0), desc, font=f_small)
        dy = ry + (row_h - (db[3] - db[1])) // 2 - db[1]
        draw.text((col3_x, dy), _fit_text(draw, desc, f_small, col3_w), fill=muted, font=f_small)

    # 6. Alt Bilgi
    draw.line([(margin_x, height - 84), (width - margin_x, height - 84)], fill=border, width=2)
    draw.text(
        (margin_x, height - 62),
        "CampusLost Kampüs Kayıp Eşya Yönetim Sistemi  |  Kalıcı Aylık İstatistik Raporu",
        fill=muted,
        font=f_small,
    )
    page_text = "Sayfa 1 / 1"
    pb = draw.textbbox((0, 0), page_text, font=f_small_bold)
    draw.text((width - margin_x - (pb[2] - pb[0]), height - 62), page_text, fill=slate, font=f_small_bold)

    return img


def build_monthly_report_pdf(
    report: dict,
    *,
    month_start: date,
    officer_name: str = "Güvenlik Birimi",
    generated_at: datetime | None = None,
) -> bytes:
    """Aylık envanter istatistiklerinden görsel grafikli A4 PDF raporu üretir."""
    img = _render_monthly_report_image(
        report,
        month_start=month_start,
        officer_name=officer_name,
        generated_at=generated_at,
    )
    buf = BytesIO()
    img.save(
        buf,
        format="PDF",
        resolution=150.0,
        title=f"CampusLost Aylık Rapor - {report['month']}",
        author="CampusLost",
    )
    return buf.getvalue()

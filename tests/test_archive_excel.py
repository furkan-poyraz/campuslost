"""Arşiv ekranı aylık yenilenen Excel (.xlsx) kayıt defteri servisi ve uç noktası testleri."""

from datetime import date, datetime
from io import BytesIO
import xml.etree.ElementTree as ET
import zipfile

from django.test import TestCase
from django.utils import timezone

from accounts.models import User, UserRole
from campuslost.flask_app import create_app
from items.archive_excel import build_monthly_archive_xlsx, monthly_archive_ledger_rows
from items.constants import ClaimStatus, InventoryStatus, ItemCategory, LostListingStatus
from items.models import (
    ClaimRequest,
    FoundItemInventory,
    ItemMatchNotification,
    LostItemListing,
)

_NS = {"main": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def _read_xlsx_sheet_text(xlsx_bytes: bytes) -> tuple[list[str], list[list[str]]]:
    """Üretilen .xlsx dosyasını zipfile + XML ile açıp satır hücre metinlerini döndürür."""
    with zipfile.ZipFile(BytesIO(xlsx_bytes), "r") as zf:
        names = zf.namelist()
        sheet_xml = zf.read("xl/worksheets/sheet1.xml")
    root = ET.fromstring(sheet_xml)
    rows: list[list[str]] = []
    for row_el in root.findall(".//main:sheetData/main:row", _NS):
        vals = []
        for cell in row_el.findall("main:c", _NS):
            t_el = cell.find(".//main:t", _NS)
            v_el = cell.find("main:v", _NS)
            if t_el is not None and t_el.text is not None:
                vals.append(t_el.text)
            elif v_el is not None and v_el.text is not None:
                vals.append(v_el.text)
        rows.append(vals)
    return names, rows


class MonthlyArchiveExcelTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.student = User.objects.create_user(
            email="arsiv-ogrenci@example.test",
            password="StrongPass123!",
            full_name="Elif Yılmaz",
            role=UserRole.STUDENT_STAFF,
        )
        cls.other_student = User.objects.create_user(
            email="arsiv-diger@example.test",
            password="StrongPass123!",
            full_name="Mert Aydın",
            role=UserRole.STUDENT_STAFF,
        )
        cls.security = User.objects.create_user(
            email="arsiv-guvenlik@example.test",
            password="StrongPass123!",
            full_name="Güvenlik Birimi",
            role=UserRole.SECURITY,
        )

    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "pytest-archive-xlsx"})

    def make_client(self, user=None):
        client = self.app.test_client()
        if user is not None:
            with client.session_transaction() as sess:
                sess["user_id"] = user.pk
                sess["csrf_token"] = "csrf-archive"
            client.set_cookie("csrftoken", "csrf-archive")
        return client

    def _aware(self, year, month, day, hour=14, minute=30):
        return timezone.make_aware(
            datetime(year, month, day, hour, minute),
            timezone.get_current_timezone(),
        )

    def test_monthly_excel_contains_required_fields_and_resets_cleanly_on_new_month(self):
        # Aralık 2026'da teslim edilen eşya (eşleşen kayıp ilanıyla birlikte)
        dec_item = FoundItemInventory.objects.create(
            recorded_by=self.security,
            item_name="Lacivert Deri Cüzdan",
            category=ItemCategory.CUZDAN_KART,
            found_location="Merkez Kütüphane",
            found_date=date(2026, 12, 10),
            storage_code="D-05",
            description="İçinde öğrenci kartı var",
            status=InventoryStatus.DELIVERED,
            delivered_at=self._aware(2026, 12, 12, 15, 45),
        )
        lost_listing = LostItemListing.objects.create(
            owner=self.student,
            item_name="Lacivert Deri Cüzdan",
            category=ItemCategory.CUZDAN_KART,
            lost_date=date(2026, 12, 9),
            estimated_location="Merkez Kütüphane",
            description="İçinde öğrenci kartı var",
            status=LostListingStatus.FOUND,
        )
        ItemMatchNotification.objects.create(
            recipient=self.student,
            lost_listing=lost_listing,
            found_item=dec_item,
        )
        ClaimRequest.objects.create(
            item=dec_item,
            user=self.student,
            proof_text="İçinde mavi otobüs kartı ve öğrenci kimliği bulunuyor.",
            status=ClaimStatus.APPROVED,
            decided_by=self.security,
            decided_at=self._aware(2026, 12, 12, 15, 0),
        )

        # Kasım 2026'da teslim edilen eşya (Aralık defterine sızmamalı)
        nov_item = FoundItemInventory.objects.create(
            recorded_by=self.security,
            item_name="Siyah Şemsiye",
            category=ItemCategory.DIGER,
            found_location="Kantin",
            found_date=date(2026, 11, 20),
            storage_code="D-01",
            description="Katlanır siyah şemsiye",
            status=InventoryStatus.DELIVERED,
            delivered_at=self._aware(2026, 11, 25, 11, 10),
        )
        ClaimRequest.objects.create(
            item=nov_item,
            user=self.other_student,
            proof_text="Sapında küçük beyaz etiket ve kırmızı şerit var.",
            status=ClaimStatus.APPROVED,
            decided_by=self.security,
            decided_at=self._aware(2026, 11, 25, 10, 0),
        )

        # Henüz teslim edilmemiş eşya (arşiv Excel'inde yer almamalı)
        FoundItemInventory.objects.create(
            recorded_by=self.security,
            item_name="Teslim Edilmemiş Kulaklık",
            category=ItemCategory.ELEKTRONIK,
            found_location="Amfi 2",
            found_date=date(2026, 12, 11),
            storage_code="D-09",
            description="Beyaz kulaklık",
            status=InventoryStatus.PENDING,
        )

        # Aralık 2026 kayıt defteri
        month_start, dec_rows = monthly_archive_ledger_rows(on_date=date(2026, 12, 15))
        self.assertEqual(month_start, date(2026, 12, 1))
        self.assertEqual(len(dec_rows), 1)
        row = dec_rows[0]
        self.assertEqual(row["item_name"], "Lacivert Deri Cüzdan")
        self.assertEqual(row["category"], "Cüzdan / Kimlik / Kart")
        self.assertEqual(row["location"], "Merkez Kütüphane")
        self.assertEqual(row["lost_date"], "09.12.2026")
        self.assertEqual(row["found_date"], "10.12.2026")
        self.assertEqual(row["delivered_to"], "Elif Yılmaz")

        filename, xlsx_bytes = build_monthly_archive_xlsx(on_date=date(2026, 12, 15))
        self.assertEqual(filename, "campuslost-arsiv-defteri-2026-12.xlsx")
        names, sheet_rows = _read_xlsx_sheet_text(xlsx_bytes)
        self.assertIn("xl/worksheets/sheet1.xml", names)
        self.assertIn("xl/styles.xml", names)
        self.assertEqual(
            sheet_rows[2],
            [
                "Sıra No",
                "Envanter Kodu",
                "Eşya Adı",
                "Türü",
                "Konumu",
                "Kaybolma Tarihi",
                "Bulunma Tarihi",
                "Teslim Tarihi",
                "Kime Verildiği",
            ],
        )
        self.assertIn("Lacivert Deri Cüzdan", sheet_rows[3])
        self.assertIn("09.12.2026", sheet_rows[3])
        self.assertIn("10.12.2026", sheet_rows[3])
        self.assertIn("Merkez Kütüphane", sheet_rows[3])
        self.assertIn("Elif Yılmaz", sheet_rows[3])
        all_text = " ".join(" ".join(r) for r in sheet_rows)
        self.assertNotIn("Siyah Şemsiye", all_text)
        self.assertNotIn("Teslim Edilmemiş Kulaklık", all_text)

        # Yeni ay başladığında (Ocak 2027) defter otomatik olarak tertemiz sıfırlanır
        _, jan_rows = monthly_archive_ledger_rows(on_date=date(2027, 1, 1))
        self.assertEqual(jan_rows, [])
        jan_name, jan_bytes = build_monthly_archive_xlsx(on_date=date(2027, 1, 1))
        self.assertEqual(jan_name, "campuslost-arsiv-defteri-2027-01.xlsx")
        _, jan_sheet_rows = _read_xlsx_sheet_text(jan_bytes)
        self.assertEqual(len(jan_sheet_rows), 4)
        self.assertIn("henüz teslim edilen eşya kaydı bulunmamaktadır", jan_sheet_rows[3][0])

    def test_archive_ui_hide_does_not_erase_official_monthly_excel_record(self):
        item = FoundItemInventory.objects.create(
            recorded_by=self.security,
            item_name="Arşivden Gizli Gözlük",
            category=ItemCategory.GOZLUK_SAAT,
            found_location="Bahçe",
            found_date=date(2026, 12, 8),
            storage_code="D-02",
            description="Siyah çerçeveli gözlük",
            status=InventoryStatus.DELIVERED,
            delivered_at=self._aware(2026, 12, 13, 9, 0),
            hidden_from_archive=True,
        )
        ClaimRequest.objects.create(
            item=item,
            user=self.student,
            proof_text="Sağ sapında küçük gümüş marka logosu bulunuyor.",
            status=ClaimStatus.APPROVED,
            decided_by=self.security,
            decided_at=self._aware(2026, 12, 13, 8, 50),
        )
        _, rows = monthly_archive_ledger_rows(on_date=date(2026, 12, 13))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["item_name"], "Arşivden Gizli Gözlük")
        self.assertEqual(rows[0]["lost_date"], "-")

    def test_archive_excel_endpoint_authorization_and_admin_ui_button(self):
        sec_client = self.make_client(self.security)
        stu_client = self.make_client(self.student)
        anon_client = self.make_client()

        # Yetki kontrolleri
        self.assertEqual(anon_client.get("/api/security/archive/excel/").status_code, 403)
        self.assertEqual(stu_client.get("/api/security/archive/excel/").status_code, 403)
        self.assertEqual(sec_client.get("/api/security/archive/excel/?month=2026-99").status_code, 400)

        # Güvenlik görevlisi Excel dosyasını indirebilir
        res = sec_client.get("/api/security/archive/excel/?month=2026-12")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(
            res.mimetype,
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        self.assertIn(
            'attachment; filename="campuslost-arsiv-defteri-2026-12.xlsx"',
            res.headers["Content-Disposition"],
        )
        self.assertTrue(res.data.startswith(b"PK"))

        # Admin Arşiv ekranında Exceli Görüntüle ve Excel İndir butonları görünür
        admin_html = sec_client.get("/admin").get_data(as_text=True)
        month_code = timezone.localdate().strftime("%Y-%m")
        self.assertIn(f"/api/security/archive/excel/?month={month_code}", admin_html)
        self.assertIn("Exceli Görüntüle", admin_html)
        self.assertIn("Excel İndir", admin_html)
        self.assertIn('id="archive-excel-modal"', admin_html)

    def test_deleting_archive_card_keeps_excel_and_pdf_intact_and_both_reset_monthly(self):
        from items.services import monthly_inventory_statistics, record_monthly_inventory_event
        from items.report_pdf import build_monthly_report_pdf

        dec_dt = self._aware(2026, 12, 13, 10, 0)
        item = FoundItemInventory.objects.create(
            recorded_by=self.security,
            item_name="Arşivden Kaldırılacak Saat",
            category=ItemCategory.GOZLUK_SAAT,
            found_location="Kütüphane",
            found_date=date(2026, 12, 12),
            storage_code="D-08",
            description="Gümüş kol saati",
            status=InventoryStatus.DELIVERED,
            delivered_at=dec_dt,
        )
        FoundItemInventory.objects.filter(pk=item.pk).update(created_at=dec_dt)
        claim = ClaimRequest.objects.create(
            item=item,
            user=self.student,
            proof_text="Arka kapağında özel tarih işlemesi bulunuyor.",
            status=ClaimStatus.APPROVED,
            decided_by=self.security,
            decided_at=dec_dt,
        )
        record_monthly_inventory_event("inventory_created", occurred_at=dec_dt)
        record_monthly_inventory_event("claim_approved", occurred_at=dec_dt)
        record_monthly_inventory_event("item_delivered", occurred_at=dec_dt)

        sec_client = self.make_client(self.security)
        stu_client = self.make_client(self.student)

        # Arşiv, Talepler ve Sahiplik Taleplerim ekranlarından çöp kutusuyla kaldır
        sec_client.post(f"/panel/archive/{item.pk}/delete/", data={"csrf_token": "csrf-archive"})
        sec_client.post(f"/panel/claims/{claim.pk}/delete/", data={"csrf_token": "csrf-archive"})
        stu_client.post(f"/my-claims/{claim.pk}/delete/", data={"csrf_token": "csrf-archive"})

        # Admin Arşiv HTML'inde artık görünmez, ama Exceli Görüntüle modalında hâlâ görünür
        admin_html = sec_client.get("/admin").get_data(as_text=True)
        self.assertNotIn(f"/panel/archive/{item.pk}/delete/", admin_html)
        excel_modal_html = admin_html.split('id="archive-excel-modal"')[1]
        self.assertIn("Arşivden Kaldırılacak Saat", excel_modal_html)
        self.assertIn("Elif Yılmaz", excel_modal_html)

        # Ama Aralık 2026 Excel kayıt defterinde eksiksiz durur
        excel_res = sec_client.get("/api/security/archive/excel/?month=2026-12")
        self.assertEqual(excel_res.status_code, 200)
        _, dec_sheet_rows = _read_xlsx_sheet_text(excel_res.data)
        self.assertIn("Arşivden Kaldırılacak Saat", dec_sheet_rows[3])
        self.assertIn("Elif Yılmaz", dec_sheet_rows[3])

        # Ve Aralık 2026 istatistik + PDF raporu etkilenmez
        dec_stats = monthly_inventory_statistics(on_date=date(2026, 12, 13))
        self.assertEqual(dec_stats["inventory_created_count"], 1)
        self.assertEqual(dec_stats["approved_count"], 1)
        self.assertEqual(dec_stats["delivered_count"], 1)
        dec_pdf = sec_client.get("/api/security/reports/monthly/pdf/?month=2026-12")
        self.assertEqual(dec_pdf.status_code, 200)
        self.assertTrue(dec_pdf.data.startswith(b"%PDF-"))

        # Ay bitip yeni aya (Ocak 2027) geçildiğinde HEM Excel HEM İstatistik PDF sıfırlanır
        jan_stats = monthly_inventory_statistics(on_date=date(2027, 1, 1))
        self.assertEqual(jan_stats["month"], "2027-01")
        self.assertEqual(jan_stats["inventory_created_count"], 0)
        self.assertEqual(jan_stats["approved_count"], 0)
        self.assertEqual(jan_stats["delivered_count"], 0)

        jan_pdf_bytes = build_monthly_report_pdf(jan_stats, month_start=date(2027, 1, 1))
        self.assertTrue(jan_pdf_bytes.startswith(b"%PDF-"))
        jan_pdf_res = sec_client.get("/api/security/reports/monthly/pdf/?month=2027-01")
        self.assertEqual(jan_pdf_res.status_code, 200)
        self.assertTrue(jan_pdf_res.data.startswith(b"%PDF-"))

        jan_excel_res = sec_client.get("/api/security/archive/excel/?month=2027-01")
        self.assertEqual(jan_excel_res.status_code, 200)
        _, jan_sheet_rows = _read_xlsx_sheet_text(jan_excel_res.data)
        self.assertEqual(len(jan_sheet_rows), 4)
        self.assertNotIn("Arşivden Kaldırılacak Saat", " ".join(" ".join(r) for r in jan_sheet_rows))

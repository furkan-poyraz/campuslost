"""HTML arayüzü (campuslost/web.py): şablon bağlama, CSRF, rol, veri uyarlama ve köprü testleri."""

import html
import inspect
import re
from datetime import date, datetime, timedelta, timezone as dt_timezone
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import mock

from django.test import TestCase, override_settings
from django.utils import timezone
from PIL import Image

from accounts.models import User, UserRole
from campuslost import store_claims, store_errors, store_inventory, store_lost, web, web_adapter, web_store
from items.constants import ClaimStatus, InventoryStatus, ItemCategory, LostListingStatus
from items.models import (
    ClaimRequest,
    FoundItemInventory,
    FoundItemReport,
    ItemMatchNotification,
    LostItemFinder,
    LostItemImage,
    LostItemListing,
)
from items.services import monthly_inventory_statistics, record_monthly_inventory_event

REPO = Path(__file__).resolve().parent.parent
SABLONLAR = REPO / "campuslost" / "templates"

# Veri katmanı bağlandıktan sonra HİÇBİR işlemde çıkmaması gereken eski köprü uyarısı (yalnızca olumsuz denetimlerde kullanılır).
KOPRU_UYARISI = "Bu işlem için veri katmanı henüz bağlanmadı."
CSRF_RE = re.compile(r'name="csrf_token" value="([^"]+)"')


def metin(yanit):
    return html.unescape(yanit.get_data(as_text=True))


def medya_ayir(test):
    """MEDIA_ROOT'u testin ömrü boyunca geçici dizine yönlendirir (repo içine media/ yazılmaz)."""
    medya = TemporaryDirectory(ignore_cleanup_errors=True)
    test.addCleanup(medya.cleanup)
    ayar = override_settings(MEDIA_ROOT=medya.name)
    ayar.enable()
    test.addCleanup(ayar.disable)
    return medya.name


def basliklar(sayfa, bolum="explore"):
    """İlan kartlarının data-title değerleri; 'explore' bölümü 'Kayıp Eşyalarım'dan önceki kısımdır."""
    if bolum == "explore":
        sayfa = sayfa.split('id="section-myitems"')[0]
    return re.findall(r'data-title="([^"]*)"', sayfa)


def png():
    veri = BytesIO()
    Image.new("RGB", (2, 2), color="blue").save(veri, format="PNG")
    return veri.getvalue()


class WebTestTabani(TestCase):
    @classmethod
    def setUpTestData(cls):
        # Parolasız kullanıcılar: oturum doğrudan kurulur (PBKDF2 doğrulaması ~1 sn sürer); gerçek giriş AuthFlowTests'te sınanır.
        cls.student = User.objects.create_user(
            email="ogr@universite.edu.tr", full_name="Ayşe Yılmaz", role=UserRole.STUDENT_STAFF
        )
        cls.other = User.objects.create_user(
            email="diger@universite.edu.tr", full_name="Mehmet Kaya", role=UserRole.STUDENT_STAFF
        )
        cls.security = User.objects.create_user(
            email="guvenlik@universite.edu.tr", full_name="Güvenlik Birimi", role=UserRole.SECURITY
        )

    def setUp(self):
        from campuslost.flask_app import create_app

        self.app = create_app({"TESTING": True, "SECRET_KEY": "pytest-only-key"})
        self.client = self.app.test_client()

    # -- yardımcılar -------------------------------------------------------
    def token(self, istemci=None, yol="/"):
        """Sayfadaki gizli csrf_token alanını okur (tarayıcının yaptığı gibi)."""
        yanit = (istemci or self.client).get(yol)
        bulunan = CSRF_RE.search(yanit.get_data(as_text=True))
        self.assertIsNotNone(bulunan, "Sayfada csrf_token alanı yok: %s" % yol)
        return bulunan.group(1)

    def giris(self, kullanici):
        """Oturumu doğrudan kurulmuş yeni istemci döndürür (main'in test kalıbı: session_transaction)."""
        istemci = self.app.test_client()
        with istemci.session_transaction() as oturum:
            oturum["user_id"] = kullanici.pk
        return istemci

    def gercek_giris(self, istemci, eposta, parola, login_role=UserRole.STUDENT_STAFF):
        """Sayfa -> gizli alan -> POST /login akışı (gerçek parola doğrulaması)."""
        return istemci.post(
            "/login",
            data={
                "csrf_token": self.token(istemci),
                "email": eposta,
                "password": parola,
                "login_role": login_role,
            },
        )

    def post(self, istemci, yol, veri=None, yol_belirteci="/home", **ek):
        veri = dict(veri or {})
        veri.setdefault("csrf_token", self.token(istemci, yol_belirteci))
        return istemci.post(yol, data=veri, **ek)

    def envanter(self, **ek):
        degerler = {
            "recorded_by": self.security,
            "item_name": "Siyah cüzdan",
            "category": ItemCategory.CUZDAN_KART,
            "found_location": "Kantin",
            "found_date": timezone.localdate(),
            "storage_code": "GIZLI-RAF-77",
            "description": "Genel açıklama",
            "secret_details": "GIZLI-NOT-ICERIK",
        }
        degerler.update(ek)
        item = FoundItemInventory.objects.create(**degerler)
        record_monthly_inventory_event("inventory_created", occurred_at=item.created_at)
        if item.delivered_at:
            record_monthly_inventory_event("item_delivered", occurred_at=item.delivered_at)
        return item

    def kayip(self, sahip=None, **ek):
        degerler = {
            "owner": sahip or self.student,
            "item_name": "Mavi çanta",
            "category": ItemCategory.CANTA_GIYIM,
            "lost_date": timezone.localdate(),
            "estimated_location": "Kütüphane",
            "description": "İçinde defter var",
        }
        degerler.update(ek)
        return LostItemListing.objects.create(**degerler)

    def ekleme_verisi(self, **ek):
        veri = {
            "title": "Siyah deri cüzdan",
            "category": "Cüzdan",
            "found_date": timezone.localdate().isoformat(),
            "location": "Kantin",
            "storage_code": "R-12",
            "description": "Marka etiketi yok",
            "secret_note": "İçinde otobüs kartı var",
        }
        veri.update(ek)
        return veri


class AccessControlTests(WebTestTabani):
    def test_anonymous_home_redirects_to_index_with_flash(self):
        yanit = self.client.get("/home")
        self.assertEqual(yanit.status_code, 302)
        self.assertEqual(yanit.headers["Location"], "/")
        self.assertIn("giriş yapmalısınız", metin(self.client.get("/")))

    def test_anonymous_admin_redirects_to_index(self):
        yanit = self.client.get("/admin")
        self.assertEqual(yanit.status_code, 302)
        self.assertEqual(yanit.headers["Location"], "/")

    def test_student_gets_403_on_admin(self):
        istemci = self.giris(self.student)
        yanit = istemci.get("/admin")
        self.assertEqual(yanit.status_code, 403)
        self.assertIn("yalnızca Güvenlik Görevlisi", metin(yanit))

    def test_student_cannot_post_security_actions(self):
        istemci = self.giris(self.student)
        self.assertEqual(self.post(istemci, "/panel/items/add/", self.ekleme_verisi()).status_code, 403)
        self.assertEqual(self.post(istemci, "/panel/items/1/delete/").status_code, 403)
        self.assertEqual(self.post(istemci, "/panel/claims/1/approve/").status_code, 403)
        self.assertEqual(FoundItemInventory.objects.count(), 0)

    def test_security_cannot_use_student_actions(self):
        istemci = self.giris(self.security)
        yanit = self.post(
            istemci, "/my-items/create/",
            {"title": "x", "category": "Diğer", "lost_date": timezone.localdate().isoformat(), "location": "Kantin", "description": "d"},
            yol_belirteci="/admin",
        )
        self.assertEqual(yanit.status_code, 403)
        self.assertEqual(LostItemListing.objects.count(), 0)
        self.assertEqual(self.post(istemci, "/items/1/claim/", {"proof_text": "a" * 30}, "/admin").status_code, 403)

    def test_anonymous_post_to_protected_routes_redirects(self):
        for yol in ("/panel/items/add/", "/my-items/create/", "/items/1/claim/", "/panel/claims/1/reject/"):
            with self.subTest(yol=yol):
                yanit = self.client.post(yol, data={"csrf_token": "x"})
                self.assertEqual(yanit.status_code, 302)
                self.assertEqual(yanit.headers["Location"], "/")

    def test_get_on_post_only_route_is_405_json(self):
        yanit = self.client.get("/panel/items/add/")
        self.assertEqual(yanit.status_code, 405)

    def test_security_gets_200_on_admin_and_student_on_home(self):
        self.assertEqual(self.giris(self.security).get("/admin").status_code, 200)
        self.assertEqual(self.giris(self.student).get("/home").status_code, 200)

    def test_personal_pages_are_not_cached(self):
        self.assertEqual(self.giris(self.student).get("/home").headers["Cache-Control"], "no-store")
        self.assertEqual(self.giris(self.security).get("/admin").headers["Cache-Control"], "no-store")


class AuthFlowTests(WebTestTabani):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.p_ogr = User.objects.create_user(
            email="parolali.ogr@universite.edu.tr", password="Ogrenci123!", full_name="Parola Öğrenci",
            role=UserRole.STUDENT_STAFF,
        )
        cls.p_guv = User.objects.create_user(
            email="parolali.guv@universite.edu.tr", password="Guvenlik123!", full_name="Parola Güvenlik",
            role=UserRole.SECURITY,
        )

    def test_login_redirects_by_role(self):
        for kullanici, parola, hedef in ((self.p_guv, "Guvenlik123!", "/admin"), (self.p_ogr, "Ogrenci123!", "/home")):
            with self.subTest(rol=kullanici.role):
                istemci = self.app.test_client()
                yanit = self.gercek_giris(
                    istemci,
                    kullanici.email,
                    parola,
                    login_role=kullanici.role,
                )
                self.assertEqual(yanit.status_code, 302)
                self.assertEqual(yanit.headers["Location"], hedef)
                self.assertEqual(istemci.get(hedef).status_code, 200)

    def test_selected_login_role_must_match_account_role(self):
        istemci = self.app.test_client()
        yanit = self.gercek_giris(
            istemci,
            self.p_ogr.email,
            "Ogrenci123!",
            login_role=UserRole.SECURITY,
        )
        self.assertEqual(yanit.status_code, 302)
        self.assertEqual(yanit.headers["Location"], "/?role=security")
        with istemci.session_transaction() as oturum:
            self.assertNotIn("user_id", oturum)
        self.assertIn(
            "Bu hesap seçilen giriş türüyle eşleşmiyor.",
            metin(istemci.get("/?role=security")),
        )

    def test_login_screen_has_user_and_security_modes(self):
        user_page = metin(self.client.get("/"))
        security_page = metin(self.client.get("/?role=security"))
        self.assertIn('id="login-role-user"', user_page)
        self.assertIn('id="login-role-security"', user_page)
        self.assertIn('value="student_staff"', user_page)
        self.assertIn('value="security"', security_page)
        self.assertIn("kayıp ilanı oluşturamazsınız", security_page)

    def test_student_cannot_open_admin_after_real_login(self):
        istemci = self.app.test_client()
        self.gercek_giris(istemci, self.p_ogr.email, "Ogrenci123!")
        self.assertEqual(istemci.get("/admin").status_code, 403)
        self.assertEqual(istemci.get("/home").status_code, 200)

    def kayit_verisi(self, **ek):
        veri = {
            "first_name": "Zeynep",
            "last_name": "Demir",
            "user_type": "personel",
            "email": "Zeynep.Demir@universite.edu.tr",
            "password": "GucluParola1!",
        }
        veri.update(ek)
        return veri

    def test_register_login_logout_flow_with_csrf(self):
        indeks = self.client.get("/")
        self.assertEqual(indeks.status_code, 200)

        kayit = self.client.post("/register", data={"csrf_token": self.token(), **self.kayit_verisi()})
        self.assertEqual(kayit.status_code, 302)
        self.assertEqual(kayit.headers["Location"], "/")
        self.assertIn("Kayıt işleminiz tamamlandı", metin(self.client.get("/")))

        kullanici = User.objects.get(email="zeynep.demir@universite.edu.tr")
        self.assertEqual(kullanici.full_name, "Zeynep Demir")
        self.assertEqual(kullanici.role, UserRole.STUDENT_STAFF)
        self.assertTrue(kullanici.password.startswith("pbkdf2_sha256$"))

        giris = self.client.post(
            "/login",
            data={"csrf_token": self.token(), "email": "ZEYNEP.DEMIR@universite.edu.tr", "password": "GucluParola1!"},
        )
        self.assertEqual(giris.status_code, 302)
        self.assertEqual(giris.headers["Location"], "/home")
        self.assertEqual(self.client.get("/home").status_code, 200)
        with self.client.session_transaction() as oturum:
            self.assertEqual(oturum["user_id"], kullanici.pk)

        cikis_get = self.client.get("/logout")
        self.assertEqual(cikis_get.status_code, 405)
        self.assertEqual(self.client.get("/home").status_code, 200)

        cikis_csrf = self.client.post("/logout")
        self.assertEqual(cikis_csrf.status_code, 403)
        self.assertEqual(self.client.get("/home").status_code, 200)

        cikis = self.client.post("/logout", data={"csrf_token": self.token(self.client, "/home")})
        self.assertEqual(cikis.status_code, 302)
        self.assertEqual(cikis.headers["Location"], "/")
        self.assertEqual(self.client.get("/home").status_code, 302)
        with self.client.session_transaction() as oturum:
            self.assertNotIn("user_id", oturum)

    def test_register_cannot_pick_security_role(self):
        yanit = self.client.post(
            "/register",
            data={"csrf_token": self.token(), **self.kayit_verisi(role="security", is_staff="1", user_type="security")},
        )
        self.assertEqual(yanit.headers["Location"], "/?tab=register&user_type=security")
        self.assertFalse(User.objects.filter(email="zeynep.demir@universite.edu.tr").exists())
        self.assertIn(
            "onaylı e-posta ve geçerli kayıt kodu gereklidir",
            metin(self.client.get(yanit.headers["Location"])),
        )

    def test_allowlisted_security_registration_can_login_to_admin(self):
        email = "guvenlik.yeni@universite.edu.tr"
        with override_settings(
            SECURITY_REGISTRATION_ALLOWLIST=frozenset({email.upper()}),
            SECURITY_REGISTRATION_CODE="campus-security-code",
        ):
            kayit = self.client.post(
                "/register",
                data={
                    "csrf_token": self.token(),
                    **self.kayit_verisi(
                        email=email,
                        user_type="security",
                        security_registration_code="campus-security-code",
                    ),
                },
            )
            self.assertEqual(kayit.headers["Location"], "/")
            kullanici = User.objects.get(email=email)
            self.assertEqual(kullanici.role, UserRole.SECURITY)
            self.assertFalse(kullanici.is_staff)

            giris = self.client.post(
                "/login",
                data={
                    "csrf_token": self.token(),
                    "email": email,
                    "password": "GucluParola1!",
                    "login_role": UserRole.SECURITY,
                },
            )
            self.assertEqual(giris.headers["Location"], "/admin")
            self.assertEqual(self.client.get("/admin").status_code, 200)

    def test_security_registration_requires_both_allowlist_and_code(self):
        email = "guvenlik.yeni@universite.edu.tr"
        with override_settings(
            SECURITY_REGISTRATION_ALLOWLIST=frozenset({email}),
            SECURITY_REGISTRATION_CODE="campus-security-code",
        ):
            yanit = self.client.post(
                "/register",
                data={
                    "csrf_token": self.token(),
                    **self.kayit_verisi(email=email, user_type="security"),
                },
            )
        self.assertEqual(yanit.status_code, 302)
        self.assertFalse(User.objects.filter(email=email).exists())

        with override_settings(
            SECURITY_REGISTRATION_ALLOWLIST=frozenset(),
            SECURITY_REGISTRATION_CODE="campus-security-code",
        ):
            yanit = self.client.post(
                "/register",
                data={
                    "csrf_token": self.token(),
                    **self.kayit_verisi(
                        email=email,
                        user_type="security",
                        security_registration_code="campus-security-code",
                    ),
                },
            )
        self.assertEqual(yanit.status_code, 302)
        self.assertFalse(User.objects.filter(email=email).exists())

    def test_register_validation_errors_are_flashed_in_turkish(self):
        yanit = self.client.post(
            "/register", data={"csrf_token": self.token(), **self.kayit_verisi(password="zayif")}
        )
        self.assertEqual(yanit.status_code, 302)
        self.assertEqual(yanit.headers["Location"], "/?tab=register")
        sayfa = metin(self.client.get(yanit.headers["Location"]))
        self.assertIn("Parola en az 8 karakter uzunluğunda olmalıdır.", sayfa)
        self.assertIn("büyük harf", sayfa)
        self.assertRegex(sayfa, r'class="tab-btn active" id="tab-register"')
        self.assertFalse(User.objects.filter(email="zeynep.demir@universite.edu.tr").exists())

    def test_register_rejects_duplicate_email_and_bad_email(self):
        yanit = self.client.post(
            "/register", data={"csrf_token": self.token(), **self.kayit_verisi(email=self.student.email)}
        )
        self.assertIn("kayıtlı bir hesap zaten var", metin(self.client.get(yanit.headers["Location"])))
        yanit = self.client.post("/register", data={"csrf_token": self.token(), **self.kayit_verisi(email="gecersiz")})
        self.assertIn("Geçerli bir e-posta adresi giriniz.", metin(self.client.get(yanit.headers["Location"])))
        self.assertEqual(User.objects.count(), 5)

    def test_register_requires_a_name(self):
        yanit = self.client.post(
            "/register", data={"csrf_token": self.token(), **self.kayit_verisi(first_name=" ", last_name="")}
        )
        self.assertIn("Ad Soyad alanı zorunludur.", metin(self.client.get(yanit.headers["Location"])))

    def test_register_rejects_full_name_over_140_characters(self):
        yanit = self.client.post(
            "/register",
            data={
                "csrf_token": self.token(),
                **self.kayit_verisi(first_name="A" * 140, last_name="B"),
            },
        )
        self.assertIn(
            "en fazla 140 karakter",
            metin(self.client.get(yanit.headers["Location"])),
        )
        self.assertFalse(User.objects.filter(email="zeynep@universite.edu.tr").exists())

    def test_logged_in_user_cannot_register_again(self):
        istemci = self.giris(self.student)
        yanit = istemci.post("/register", data={"csrf_token": self.token(istemci, "/home"), **self.kayit_verisi()})
        self.assertEqual(yanit.headers["Location"], "/home")
        self.assertFalse(User.objects.filter(email="zeynep.demir@universite.edu.tr").exists())

    def test_wrong_password_flashes_error_and_does_not_login(self):
        yanit = self.gercek_giris(self.client, self.p_ogr.email, "YanlisParola1!")
        self.assertEqual(yanit.status_code, 302)
        self.assertEqual(yanit.headers["Location"], "/")
        self.assertIn("E-posta adresi veya parola hatalı.", metin(self.client.get("/")))
        with self.client.session_transaction() as oturum:
            self.assertNotIn("user_id", oturum)
        self.assertEqual(self.client.get("/home").status_code, 302)

    def test_unknown_email_gives_same_error(self):
        yanit = self.client.post(
            "/login", data={"csrf_token": self.token(), "email": "yok@universite.edu.tr", "password": "Ogrenci123!"}
        )
        self.assertIn("E-posta adresi veya parola hatalı.", metin(self.client.get(yanit.headers["Location"])))

    def test_inactive_account_cannot_login(self):
        User.objects.filter(pk=self.p_ogr.pk).update(is_active=False)
        yanit = self.gercek_giris(self.client, self.p_ogr.email, "Ogrenci123!")
        self.assertEqual(yanit.headers["Location"], "/")
        self.assertEqual(self.client.get("/home").status_code, 302)

    def test_session_is_rotated_on_login(self):
        istemci = self.app.test_client()
        onceki = self.token(istemci)
        istemci.post(
            "/login", data={"csrf_token": onceki, "email": self.p_ogr.email, "password": "Ogrenci123!"}
        )
        self.assertNotEqual(self.token(istemci, "/home"), onceki)

    def test_wrong_or_missing_csrf_gives_403(self):
        self.client.get("/")
        girisler = {"email": self.student.email, "password": "Ogrenci123!"}
        for ad, veri in (
            ("eksik", girisler),
            ("yanlış", {**girisler, "csrf_token": "yanlis-belirtec"}),
            ("ascii dışı", {**girisler, "csrf_token": "ğüşiöç"}),
            ("boş", {**girisler, "csrf_token": ""}),
        ):
            with self.subTest(durum=ad):
                yanit = self.client.post("/login", data=veri)
                self.assertEqual(yanit.status_code, 403)
                self.assertIn("CSRF", metin(yanit))
        with self.client.session_transaction() as oturum:
            self.assertNotIn("user_id", oturum)

    def test_wrong_csrf_on_register_gives_403_and_creates_nothing(self):
        self.client.get("/")
        yanit = self.client.post("/register", data={"csrf_token": "x", **self.kayit_verisi()})
        self.assertEqual(yanit.status_code, 403)
        self.assertFalse(User.objects.filter(email="zeynep.demir@universite.edu.tr").exists())

    def test_csrf_without_session_gives_403(self):
        yanit = self.app.test_client().post("/login", data={"email": "a@b.c", "password": "x", "csrf_token": "t"})
        self.assertEqual(yanit.status_code, 403)

    def test_wrong_csrf_on_logged_in_actions_gives_403(self):
        istemci = self.giris(self.student)
        yanit = istemci.post("/my-items/create/", data={"csrf_token": "sahte", "title": "x"})
        self.assertEqual(yanit.status_code, 403)
        istemci = self.giris(self.security)
        self.assertEqual(istemci.post("/panel/items/add/", data={"csrf_token": "sahte"}).status_code, 403)
        self.assertEqual(istemci.post("/panel/items/1/delete/", data={}).status_code, 403)

    def test_form_csrf_token_equals_session_and_cookie_token(self):
        yanit = self.client.get("/")
        belirtec = CSRF_RE.search(yanit.get_data(as_text=True)).group(1)
        with self.client.session_transaction() as oturum:
            self.assertEqual(oturum["csrf_token"], belirtec)
        self.assertIn("csrftoken=%s" % belirtec, " ".join(yanit.headers.getlist("Set-Cookie")))

    def test_index_tabs(self):
        self.assertRegex(metin(self.client.get("/")), r'class="tab-btn active" id="tab-login"')
        self.assertRegex(metin(self.client.get("/?tab=register")), r'class="tab-btn active" id="tab-register"')

    def test_json_api_csrf_is_unchanged(self):
        """Web CSRF'si JSON API'yi gevşetmez: oturumlu API POST'u hâlâ X-CSRFToken ister."""
        istemci = self.giris(self.student)
        yanit = istemci.post("/api/lost-listings/", json={})
        self.assertEqual(yanit.status_code, 403)
        self.assertIn("CSRF", yanit.json["detail"])


class FoundItemFlowTests(WebTestTabani):
    def test_add_item_creates_record_and_hides_secrets_from_home(self):
        guvenlik = self.giris(self.security)
        yanit = self.post(guvenlik, "/panel/items/add/", self.ekleme_verisi(category="Giyim"), "/admin")
        self.assertEqual(yanit.status_code, 302)
        self.assertEqual(yanit.headers["Location"], "/admin")
        self.assertIn("Eşya ilanı eklendi.", metin(guvenlik.get("/admin")))

        kayit = FoundItemInventory.objects.get()
        self.assertEqual(kayit.item_name, "Siyah deri cüzdan")
        self.assertEqual(kayit.category, ItemCategory.CANTA_GIYIM)
        self.assertEqual(kayit.found_location, "Kantin")
        self.assertEqual(kayit.storage_code, "R-12")
        self.assertEqual(kayit.description, "Marka etiketi yok")
        self.assertEqual(kayit.secret_details, "İçinde otobüs kartı var")
        self.assertEqual(kayit.status, InventoryStatus.PENDING)
        self.assertEqual(kayit.recorded_by, self.security)

        ogrenci_sayfa = metin(self.giris(self.student).get("/home"))
        self.assertIn("Siyah deri cüzdan", ogrenci_sayfa)
        self.assertIn("Marka etiketi yok", ogrenci_sayfa)
        self.assertNotIn("İçinde otobüs kartı var", ogrenci_sayfa)
        self.assertNotIn("R-12", ogrenci_sayfa)
        self.assertNotIn("data-secret", ogrenci_sayfa)

        guvenlik_sayfa = metin(guvenlik.get("/admin"))
        self.assertIn("İçinde otobüs kartı var", guvenlik_sayfa)

    def test_add_item_missing_fields_flashes_errors_and_creates_nothing(self):
        guvenlik = self.giris(self.security)
        veri = self.ekleme_verisi(storage_code="", description="", title="  ")
        yanit = self.post(guvenlik, "/panel/items/add/", veri, "/admin")
        self.assertEqual(yanit.status_code, 302)
        sayfa = metin(guvenlik.get("/admin"))
        self.assertIn("Dolap/raf kodu alanı zorunludur.", sayfa)
        self.assertIn("Açıklama alanı zorunludur.", sayfa)
        self.assertIn("Eşya adı alanı boş bırakılamaz.", sayfa)
        self.assertEqual(FoundItemInventory.objects.count(), 0)

    def test_add_item_rejects_bad_category_date_and_long_values(self):
        guvenlik = self.giris(self.security)
        yarin = (timezone.localdate() + timedelta(days=1)).isoformat()
        for ad, veri, mesaj in (
            ("kategori", self.ekleme_verisi(category="YokBoyleKategori"), "Geçerli bir kategori seçiniz."),
            ("gelecek tarih", self.ekleme_verisi(found_date=yarin), "bugünden ileri olamaz"),
            ("bozuk tarih", self.ekleme_verisi(found_date="31.12.2026"), "geçerli bir tarih olmalıdır"),
            ("uzun kod", self.ekleme_verisi(storage_code="K" * 60), "en fazla 50 karakter"),
        ):
            with self.subTest(durum=ad):
                self.post(guvenlik, "/panel/items/add/", veri, "/admin")
                self.assertIn(mesaj, metin(guvenlik.get("/admin")))
        self.assertEqual(FoundItemInventory.objects.count(), 0)

    def test_add_item_with_two_photos_is_rejected(self):
        guvenlik = self.giris(self.security)
        with TemporaryDirectory() as medya, override_settings(MEDIA_ROOT=medya):
            yanit = self.post(
                guvenlik, "/panel/items/add/",
                self.ekleme_verisi(images=[(BytesIO(png()), "bir.png"), (BytesIO(png()), "iki.png")]),
                "/admin", content_type="multipart/form-data",
            )
        self.assertEqual(yanit.status_code, 302)
        self.assertIn("Yalnızca bir fotoğraf yükleyebilirsiniz.", metin(guvenlik.get("/admin")))
        self.assertEqual(FoundItemInventory.objects.count(), 0)

    def test_add_item_rejects_fake_image(self):
        guvenlik = self.giris(self.security)
        with TemporaryDirectory() as medya, override_settings(MEDIA_ROOT=medya):
            self.post(
                guvenlik, "/panel/items/add/",
                self.ekleme_verisi(images=(BytesIO(b"gorsel degil"), "sahte.png")),
                "/admin", content_type="multipart/form-data",
            )
        self.assertIn("geçerli bir görsel olarak doğrulanamadı", metin(guvenlik.get("/admin")))
        self.assertEqual(FoundItemInventory.objects.count(), 0)

    def test_add_item_with_one_photo_serves_comma_free_url(self):
        guvenlik = self.giris(self.security)
        with TemporaryDirectory() as medya, override_settings(MEDIA_ROOT=medya):
            self.post(
                guvenlik, "/panel/items/add/",
                self.ekleme_verisi(images=(BytesIO(png()), "cüzdan, siyah.png")),
                "/admin", content_type="multipart/form-data",
            )
            kayit = FoundItemInventory.objects.get()
            self.assertTrue(kayit.photo.name.startswith("found_items/"))
            sayfa = guvenlik.get("/admin").get_data(as_text=True)
            adres = re.search(r'data-images="([^"]*)"', sayfa).group(1)
            self.assertTrue(adres.startswith("/media/found_items/"))
            self.assertNotIn(",", adres)
            self.assertIn('src="%s"' % adres, sayfa)
            if self.app.config["DEBUG"]:
                self.assertEqual(guvenlik.get(adres).status_code, 200)

    def test_delivered_items_are_hidden_from_home_but_visible_to_security(self):
        self.envanter(item_name="Teslim edilmiş kart", status=InventoryStatus.DELIVERED)
        self.envanter(item_name="Bekleyen kulaklık", status=InventoryStatus.PENDING)
        self.envanter(item_name="İncelenen anahtar", status=InventoryStatus.UNDER_REVIEW)
        ogrenci = self.giris(self.student)
        self.assertEqual(sorted(basliklar(ogrenci.get("/home").get_data(as_text=True))), ["Bekleyen kulaklık", "İncelenen anahtar"])
        self.assertNotIn("Teslim edilmiş kart", metin(ogrenci.get("/home?q=Teslim")))
        self.assertNotIn("Teslim edilmiş kart", metin(ogrenci.get("/home?q=kart&post_type=found")))
        guvenlik = self.giris(self.security)
        self.assertEqual(len(basliklar(guvenlik.get("/admin").get_data(as_text=True))), 3)
        self.assertEqual(basliklar(guvenlik.get("/admin?status=Teslim+Edildi").get_data(as_text=True)), ["Teslim edilmiş kart"])

    def test_secret_and_storage_code_never_reach_any_student_page(self):
        self.envanter()
        self.kayip()
        ogrenci = self.giris(self.student)
        for yol in ("/home", "/home?q=cüzdan", "/home?category=Cüzdan", "/home?q=GIZLI", "/home?post_type=found", "/home?location=Kantin"):
            with self.subTest(yol=yol):
                sayfa = ogrenci.get(yol).get_data(as_text=True)
                self.assertNotIn("GIZLI-NOT-ICERIK", sayfa)
                self.assertNotIn("GIZLI-RAF-77", sayfa)
        self.assertEqual(basliklar(ogrenci.get("/home?q=GIZLI").get_data(as_text=True)), [])

    def test_admin_filters(self):
        self.envanter(item_name="Cüzdan A", category=ItemCategory.CUZDAN_KART, found_location="Kantin")
        self.envanter(item_name="Kulaklık B", category=ItemCategory.ELEKTRONIK, found_location="Kütüphane",
                      status=InventoryStatus.UNDER_REVIEW, secret_details="özel-kelime")
        guvenlik = self.giris(self.security)

        def liste(sorgu):
            return sorted(basliklar(guvenlik.get("/admin" + sorgu).get_data(as_text=True)))

        self.assertEqual(liste(""), ["Cüzdan A", "Kulaklık B"])
        self.assertEqual(liste("?category=Elektronik"), ["Kulaklık B"])
        self.assertEqual(liste("?category=Kart"), ["Cüzdan A"])
        self.assertEqual(liste("?location=kütüp"), ["Kulaklık B"])
        self.assertEqual(liste("?status=Beklemede"), ["Cüzdan A"])
        self.assertEqual(liste("?status=İnceleniyor"), ["Kulaklık B"])
        self.assertEqual(liste("?q=özel-kelime"), ["Kulaklık B"])
        self.assertEqual(liste("?q=GIZLI-RAF"), ["Cüzdan A", "Kulaklık B"])
        self.assertEqual(liste("?category=Olmayan"), [])
        self.assertEqual(liste("?status=Olmayan"), [])
        self.assertIn('class="filter-clear-btn" href="/admin"', metin(guvenlik.get("/admin?q=Cüzdan")))

    def test_admin_date_filter(self):
        self.envanter(item_name="Eski eşya", found_date=date(2026, 11, 1), status=InventoryStatus.PENDING)
        self.envanter(item_name="Yeni eşya", found_date=date(2026, 11, 5), status=InventoryStatus.UNDER_REVIEW)
        guvenlik = self.giris(self.security)

        def liste(sorgu):
            return sorted(basliklar(guvenlik.get("/admin" + sorgu).get_data(as_text=True)))

        self.assertEqual(liste("?date=2026-11-01"), ["Eski eşya"])
        self.assertEqual(liste("?date=2026-11-05"), ["Yeni eşya"])
        self.assertEqual(liste("?date=2026-11-99"), [])
        sayfa = guvenlik.get("/admin?date=2026-11-01").get_data(as_text=True)
        self.assertIn('name="date" value="2026-11-01"', sayfa)

    def test_profile_menu_renders_initial_name_role_and_logout(self):
        ogrenci = self.giris(self.student)
        user_html = ogrenci.get("/home").get_data(as_text=True)
        self.assertIn('id="profile-menu-btn"', user_html)
        self.assertIn(">\n                    A\n", user_html)
        self.assertIn("Ad Soyad:", user_html)
        self.assertIn("Ayşe Yılmaz", user_html)
        self.assertIn("Profil Türü:", user_html)
        self.assertIn("Öğrenci / Kullanıcı", user_html)
        self.assertIn('<form method="POST" action="/logout" class="profile-logout-form" role="none">', user_html)
        self.assertIn('<button type="submit" class="profile-logout-btn" role="menuitem">Çıkış</button>', user_html)
        self.assertNotIn('href="/logout"', user_html)

        guvenlik = self.giris(self.security)
        admin_html = guvenlik.get("/admin").get_data(as_text=True)
        self.assertIn('id="profile-menu-btn"', admin_html)
        self.assertIn(">\n                    G\n", admin_html)
        self.assertIn("Ad Soyad:", admin_html)
        self.assertIn("Güvenlik Birimi", admin_html)
        self.assertIn("Profil Türü:", admin_html)
        self.assertIn("Güvenlik Görevlisi", admin_html)
        self.assertIn('<form method="POST" action="/logout" class="profile-logout-form" role="none">', admin_html)
        self.assertIn('<button type="submit" class="profile-logout-btn" role="menuitem">Çıkış</button>', admin_html)
        self.assertNotIn('href="/logout"', admin_html)

    def test_admin_hides_user_emails_and_shows_full_names(self):
        self.kayip(sahip=self.student, item_name="Kayıp defter")
        FoundItemReport.objects.create(
            reporter=self.other,
            item_name="Bulunan anahtarlık",
            category=ItemCategory.ANAHTAR,
            found_date=timezone.localdate(),
            found_location="Kantin",
            description="Kırmızı anahtarlık",
        )
        admin_html = metin(self.giris(self.security).get("/admin"))
        self.assertIn("İlan sahibi: Ayşe Yılmaz", admin_html)
        self.assertIn("Bildiren: Mehmet Kaya", admin_html)
        self.assertNotIn(self.student.email, admin_html)
        self.assertNotIn(self.other.email, admin_html)

    def test_home_filters_and_post_type(self):
        self.envanter(item_name="Bulunan cüzdan", found_location="Kantin")
        self.envanter(item_name="Bulunan telefon", category=ItemCategory.ELEKTRONIK, found_location="Kütüphane")
        self.kayip(item_name="Kayıp çanta", estimated_location="Kütüphane")
        self.kayip(sahip=self.other, item_name="Başkasının ilanı")
        ogrenci = self.giris(self.student)

        def liste(sorgu):
            return sorted(basliklar(ogrenci.get("/home" + sorgu).get_data(as_text=True)))

        self.assertEqual(
            liste(""),
            ["Bulunan cüzdan", "Bulunan telefon"],
        )
        self.assertEqual(liste("?post_type=found"), ["Bulunan cüzdan", "Bulunan telefon"])
        self.assertEqual(liste("?post_type=lost"), ["Başkasının ilanı"])
        self.assertEqual(
            liste("?location=Kütüphane"),
            ["Bulunan telefon"],
        )
        self.assertEqual(
            liste("?location=Kütüphane&post_type=lost"),
            ["Başkasının ilanı"],
        )
        self.assertEqual(liste("?q=TELEFON"), ["Bulunan telefon"])
        self.assertEqual(liste("?q=çanta"), [])
        self.assertEqual(liste("?q=çanta&post_type=lost"), ["Başkasının ilanı"])
        self.assertEqual(liste("?category=Elektronik"), ["Bulunan telefon"])
        self.assertEqual(liste("?category=Giyim"), [])
        self.assertEqual(liste("?category=Giyim&post_type=lost"), ["Başkasının ilanı"])
        self.assertEqual(liste("?category=Bilinmeyen"), [])

    def test_explore_has_independent_found_and_lost_filters_without_create_button(self):
        self.envanter(item_name="Bulunan cüzdan")
        self.kayip(sahip=self.other, item_name="Başkasının cüzdanı")
        sayfa = metin(self.giris(self.student).get("/home"))

        self.assertIn('id="found-explore-filter"', sayfa)
        self.assertIn('id="lost-explore-filter"', sayfa)
        self.assertIn('name="found_category"', sayfa)
        self.assertIn('name="lost_category"', sayfa)
        self.assertEqual(sayfa.count('class="filter-clear-btn"'), 2)
        self.assertIn("clearFilterForm('found-explore-filter')", sayfa)
        self.assertIn("clearFilterForm('lost-explore-filter')", sayfa)
        self.assertNotIn("Kayıp Eşya Bildirimi Oluştur</button>", sayfa)

        bulunan = self.giris(self.student).get(
            "/home",
            query_string={
                "post_type": "found",
                "found_q": "bulunan",
                "lost_q": "başkasının",
            },
        )
        kayip = self.giris(self.student).get(
            "/home",
            query_string={
                "post_type": "lost",
                "found_q": "bulunan",
                "lost_q": "başkasının",
            },
        )
        self.assertIn("Bulunan cüzdan", metin(bulunan))
        self.assertNotIn("Başkasının cüzdanı", metin(bulunan))
        self.assertIn("Başkasının cüzdanı", metin(kayip))
        self.assertNotIn("Bulunan cüzdan", metin(kayip))

    def test_home_date_and_status_filters(self):
        self.envanter(item_name="Eski bulunan", found_date=date(2026, 11, 1), status=InventoryStatus.PENDING)
        self.envanter(item_name="Yeni bulunan", found_date=date(2026, 11, 5), status=InventoryStatus.UNDER_REVIEW)
        self.kayip(item_name="Eski kayıp", lost_date=date(2026, 11, 1))
        self.kayip(sahip=self.other, item_name="Yeni kayıp", lost_date=date(2026, 11, 5), status=LostListingStatus.FOUND)
        ogrenci = self.giris(self.student)

        def liste(sorgu):
            return sorted(basliklar(ogrenci.get("/home" + sorgu).get_data(as_text=True)))

        self.assertEqual(liste("?date=2026-11-01"), ["Eski bulunan"])
        self.assertEqual(liste("?date=2026-11-05"), ["Yeni bulunan"])
        self.assertEqual(liste("?date=2026-11-05&post_type=found"), ["Yeni bulunan"])
        self.assertEqual(liste("?date=2026-11-05&post_type=lost"), ["Yeni kayıp"])
        self.assertEqual(liste("?date=2026-11-99"), [])
        self.assertEqual(liste("?status=İnceleniyor"), ["Yeni bulunan"])
        self.assertEqual(liste("?status=Bulundu"), [])
        self.assertEqual(liste("?status=Bulundu&post_type=lost"), ["Yeni kayıp"])

    def test_category_filter_maps_template_values_to_item_categories(self):
        adlar = {}
        for ana in ItemCategory.values:
            adlar[ana] = "Eşya-" + ana
            self.envanter(item_name=adlar[ana], category=ana)
        beklenen = {
            "Cüzdan": ["Cüzdan ve Kart"],
            "Kart": ["Cüzdan ve Kart"],
            "Elektronik": ["Elektronik"],
            "Giyim": ["Çanta ve Giyim", "Gözlük ve Saat"],
            "Anahtar": ["Anahtar"],
            "Diğer": ["Diğer", "Kitap ve Kırtasiye"],
        }
        ogrenci = self.giris(self.student)
        for sablon_degeri, ana_liste in beklenen.items():
            with self.subTest(kategori=sablon_degeri):
                sayfa = ogrenci.get("/home?category=" + sablon_degeri).get_data(as_text=True)
                self.assertEqual(sorted(basliklar(sayfa)), sorted(adlar[a] for a in ana_liste))
        self.assertEqual(len(basliklar(ogrenci.get("/home").get_data(as_text=True))), len(ItemCategory.values))

    def test_created_item_category_label_uses_template_value(self):
        self.envanter(item_name="Gözlük", category=ItemCategory.GOZLUK_SAAT)
        self.envanter(item_name="Defter", category=ItemCategory.KITAP_KIRTASIYE)
        sayfa = self.giris(self.student).get("/home").get_data(as_text=True)
        self.assertRegex(sayfa, r'data-title="Gözlük"\s+data-category="Giyim"')
        self.assertRegex(sayfa, r'data-title="Defter"\s+data-category="Diğer"')

    def test_special_characters_are_escaped_in_html_and_js(self):
        baslik = "O'Brien \"özel\" <b>&</b> kulaklık"
        self.envanter(item_name=baslik)
        sayfa = self.giris(self.student).get("/home").get_data(as_text=True)
        self.assertNotIn("<b>&</b>", sayfa)
        self.assertIn("O&#39;Brien &#34;özel&#34; &lt;b&gt;&amp;&lt;/b&gt; kulaklık", sayfa)
        self.assertIn("O\\u0027Brien \\u0022özel\\u0022 \\u003Cb\\u003E\\u0026\\u003C/b\\u003E kulaklık", sayfa)

    def test_dates_are_shown_in_local_time(self):
        kayit = self.envanter()
        FoundItemInventory.objects.filter(pk=kayit.pk).update(
            created_at=datetime(2026, 11, 5, 22, 30, tzinfo=dt_timezone.utc)  # İstanbul: 06.11.2026 01:30
        )
        sayfa = self.giris(self.student).get("/home").get_data(as_text=True)
        self.assertIn('data-date="06.11.2026"', sayfa)

    def test_admin_shows_found_date_and_status(self):
        self.envanter(found_date=date(2026, 11, 3), status=InventoryStatus.UNDER_REVIEW)
        sayfa = self.giris(self.security).get("/admin").get_data(as_text=True)
        self.assertIn('data-date="03.11.2026"', sayfa)
        self.assertIn('data-status="İnceleniyor"', sayfa)
        self.assertIn('data-secret="GIZLI-NOT-ICERIK"', sayfa)

    def test_admin_statistics_section_shows_counts(self):
        self.envanter(item_name="Bekleyen 1", status=InventoryStatus.PENDING)
        onayli_esya = self.envanter(item_name="Onaylanan 1", status=InventoryStatus.UNDER_REVIEW)
        self.envanter(item_name="Teslim 1", status=InventoryStatus.DELIVERED, delivered_at=timezone.now())
        self.envanter(item_name="Teslim 2", status=InventoryStatus.DELIVERED, delivered_at=timezone.now())
        talep_id = web_store.claim_item(onayli_esya.pk, user=self.student, proof_text="Kırmızı fermuarlı ve içinde kartlık var.")
        web_store.approve_claim(talep_id, actor=self.security)

        sayfa = self.giris(self.security).get("/admin").get_data(as_text=True)
        self.assertIn('id="nav-stats"', sayfa)
        self.assertIn('id="section-stats"', sayfa)
        self.assertIn(timezone.localdate().strftime("%Y-%m"), sayfa)
        self.assertRegex(sayfa, r'id="stat-pending"[\s\S]*?>4<')
        self.assertRegex(sayfa, r'id="stat-approved"[\s\S]*?>1<')
        self.assertRegex(sayfa, r'id="stat-delivered"[\s\S]*?>2<')

    def test_monthly_inventory_statistics_ignore_records_outside_month(self):
        today = timezone.localdate()
        month_start = today.replace(day=1)
        if month_start.month == 12:
            previous_month = month_start.replace(year=month_start.year - 1, month=12)
        else:
            previous_month = month_start.replace(month=month_start.month - 1)
        previous_month_at = timezone.make_aware(
            datetime.combine(previous_month.replace(day=15), datetime.min.time())
        )

        pending_this_month = self.envanter(item_name="Bu ay bekleyen")
        pending_last_month = self.envanter(item_name="Geçen ay bekleyen")
        FoundItemInventory.objects.filter(pk=pending_last_month.pk).update(
            created_at=previous_month_at
        )
        approved_item = self.envanter(item_name="Bu ay onaylanan", status=InventoryStatus.UNDER_REVIEW)
        approved_id = web_store.claim_item(
            approved_item.pk,
            user=self.student,
            proof_text="Kırmızı fermuarlı ve içinde kartlık var.",
        )
        web_store.approve_claim(approved_id, actor=self.security)
        delivered_this_month = self.envanter(
            item_name="Bu ay teslim",
            status=InventoryStatus.DELIVERED,
            delivered_at=timezone.now(),
        )
        delivered_last_month = self.envanter(
            item_name="Geçen ay teslim",
            status=InventoryStatus.DELIVERED,
            delivered_at=previous_month_at,
        )

        self.assertTrue(pending_this_month.pk)
        self.assertTrue(delivered_this_month.pk)
        self.assertTrue(delivered_last_month.pk)
        self.assertEqual(
            monthly_inventory_statistics(on_date=today),
            {
                "month": month_start.strftime("%Y-%m"),
                "inventory_created_count": 5,
                "pending_count": 5,
                "approved_count": 1,
                "delivered_count": 1,
            },
        )

    def test_monthly_report_pdf_endpoint_and_visual_history_ui(self):
        self.envanter(item_name="PDF test eşyası")
        month_code = timezone.localdate().strftime("%Y-%m")
        sec = self.giris(self.security)
        stu = self.giris(self.student)

        admin_html = sec.get("/admin").get_data(as_text=True)
        self.assertIn("reports-panel", admin_html)
        self.assertIn(f"/api/security/reports/monthly/pdf/?month={month_code}", admin_html)
        self.assertIn("PDF Görüntüle", admin_html)
        self.assertNotIn("JSON raporu", admin_html)

        # Öğrenci PDF raporuna erişemez
        self.assertEqual(stu.get(f"/api/security/reports/monthly/pdf/?month={month_code}").status_code, 403)

        # Geçersiz ay biçimi reddedilir
        self.assertEqual(sec.get("/api/security/reports/monthly/pdf/?month=2026-99").status_code, 400)

        # Inline PDF yanıtı geçerli PDF üretir
        pdf_res = sec.get(f"/api/security/reports/monthly/pdf/?month={month_code}")
        self.assertEqual(pdf_res.status_code, 200)
        self.assertEqual(pdf_res.mimetype, "application/pdf")
        self.assertTrue(pdf_res.data.startswith(b"%PDF-"))
        self.assertIn(f'inline; filename="campuslost-rapor-{month_code}.pdf"', pdf_res.headers["Content-Disposition"])

        # download=1 parametresiyle ek dosya olarak indirilebilir
        dl_res = sec.get(f"/api/security/reports/monthly/pdf/?month={month_code}&download=1")
        self.assertEqual(dl_res.status_code, 200)
        self.assertIn(f'attachment; filename="campuslost-rapor-{month_code}.pdf"', dl_res.headers["Content-Disposition"])

    def test_admin_and_user_can_remove_claim_and_found_report_cards_independently(self):
        esya = self.envanter(item_name="Kaldırılacak talep eşyası")
        talep_id = web_store.claim_item(
            esya.pk, user=self.student, proof_text="Kırmızı fermuarlı ve içinde kartlık var."
        )
        rapor = FoundItemReport.objects.create(
            reporter=self.student,
            item_name="Kaldırılacak bildirim eşyası",
            category=ItemCategory.ANAHTAR,
            found_date=timezone.localdate(),
            found_location="Kantin",
            description="Sarı anahtarlık",
        )
        sec = self.giris(self.security)
        stu = self.giris(self.student)
        other = self.giris(self.other)

        # Yetki kontrolü: öğrenci admin silme rotalarına erişemez
        self.assertEqual(self.post(stu, f"/panel/claims/{talep_id}/delete/", {}).status_code, 403)
        self.assertEqual(self.post(stu, f"/panel/found-reports/{rapor.pk}/delete/", {}).status_code, 403)

        # Başka öğrenci, öğrencinin talebini veya bildirimini kaldıramaz
        self.post(other, f"/my-claims/{talep_id}/delete/", {}, yol_belirteci="/home")
        self.post(other, f"/found-reports/{rapor.pk}/delete/", {}, yol_belirteci="/home")
        self.assertFalse(ClaimRequest.objects.get(pk=talep_id).hidden_by_user)
        self.assertFalse(FoundItemReport.objects.get(pk=rapor.pk).hidden_by_reporter)

        # Öğrenci kendi ekranından talep ve bulunan bildirim kartlarını kaldırır
        self.post(stu, f"/my-claims/{talep_id}/delete/", {}, yol_belirteci="/home")
        self.post(stu, f"/found-reports/{rapor.pk}/delete/", {}, yol_belirteci="/home")
        stu_home = metin(stu.get("/home"))
        self.assertNotIn("Kaldırılacak bildirim eşyası", stu_home)
        self.assertTrue(ClaimRequest.objects.get(pk=talep_id).hidden_by_user)
        self.assertTrue(FoundItemReport.objects.get(pk=rapor.pk).hidden_by_reporter)

        # Güvenlik ekranında kayıtlar hâlâ görünür
        admin_before = metin(sec.get("/admin"))
        self.assertIn(f"/panel/claims/{talep_id}/delete/", admin_before)
        self.assertIn("Kaldırılacak bildirim eşyası", admin_before)

        # Güvenlik kendi ekranından da kaldırır
        self.post(sec, f"/panel/claims/{talep_id}/delete/", {}, yol_belirteci="/admin")
        self.post(sec, f"/panel/found-reports/{rapor.pk}/delete/", {}, yol_belirteci="/admin")
        admin_after = metin(sec.get("/admin"))
        self.assertNotIn(f"/panel/claims/{talep_id}/delete/", admin_after)
        self.assertNotIn("Kaldırılacak bildirim eşyası", admin_after)
        self.assertTrue(ClaimRequest.objects.get(pk=talep_id).hidden_by_security)
        self.assertTrue(FoundItemReport.objects.get(pk=rapor.pk).hidden_by_security)

    def test_user_can_remove_notification_and_admin_can_remove_archive_item(self):
        esya = self.envanter(
            item_name="Arşivden kaldırılacak eşya",
            status=InventoryStatus.DELIVERED,
            delivered_at=timezone.now(),
        )
        rapor = FoundItemReport.objects.create(
            reporter=self.student,
            item_name="Bildirim eşyası",
            category=ItemCategory.ANAHTAR,
            found_date=timezone.localdate(),
            found_location="Kütüphane",
            description="Mavi anahtarlık",
        )
        bildirim = ItemMatchNotification.objects.create(
            recipient=self.student,
            found_report=rapor,
            title="Bulduğunuz Eşyayı Güvenliğe Teslim Edin",
            message="Lütfen güvenlik birimine teslim ediniz.",
        )
        sec = self.giris(self.security)
        stu = self.giris(self.student)
        other = self.giris(self.other)

        # Öğrenci arşiv silme rotasına erişemez
        self.assertEqual(self.post(stu, f"/panel/archive/{esya.pk}/delete/", {}).status_code, 403)
        # Başka öğrenci başkasının bildirimini kaldıramaz
        self.post(other, f"/notifications/{bildirim.pk}/delete/", {}, yol_belirteci="/home")
        bildirim.refresh_from_db()
        self.assertFalse(bildirim.hidden_by_recipient)

        # Öğrenci kendi bildirimini kaldırır; okunmamış sayısı düşer ve kayıt DB'de kalır
        res = self.post(stu, f"/notifications/{bildirim.pk}/delete/", {}, yol_belirteci="/home")
        self.assertEqual(res.status_code, 302)
        bildirim.refresh_from_db()
        self.assertTrue(bildirim.hidden_by_recipient)
        self.assertIsNotNone(bildirim.read_at)
        self.assertNotIn("Bulduğunuz Eşyayı Güvenliğe Teslim Edin", metin(stu.get("/home")))
        self.assertEqual(stu.get("/api/notifications/unread-count/").json["unread_count"], 0)

        # Güvenlik arşiv kaydını kaldırır; kayıt DB'de ve aylık raporlarda korunur
        self.assertIn(f"/panel/archive/{esya.pk}/delete/", metin(sec.get("/admin")))
        self.post(sec, f"/panel/archive/{esya.pk}/delete/", {}, yol_belirteci="/admin")
        esya.refresh_from_db()
        self.assertTrue(esya.hidden_from_archive)
        self.assertNotIn(f"/panel/archive/{esya.pk}/delete/", metin(sec.get("/admin")))

    def test_kh10_user_sees_pending_approved_and_rejected_claim_results(self):
        pending_item = self.envanter(item_name="Bekleyen talep eşyası")
        rejected_item = self.envanter(item_name="Reddedilen talep eşyası")
        approved_item = self.envanter(item_name="Onaylanan talep eşyası")
        web_store.claim_item(
            pending_item.pk,
            user=self.student,
            proof_text="Mavi etiketli, iç kapağında ismim yazıyor.",
        )
        rejected_id = web_store.claim_item(
            rejected_item.pk,
            user=self.student,
            proof_text="Kapağının içinde benim ismim ve numaram yazıyor.",
        )
        approved_id = web_store.claim_item(
            approved_item.pk,
            user=self.student,
            proof_text="Arka kısmındaki çizik ve özel etiket bana ait.",
        )
        web_store.reject_claim(
            rejected_id,
            actor=self.security,
            rejection_reason="Eşyanın rengi verdiğiniz tarifle uyuşmuyor.",
        )
        web_store.approve_claim(approved_id, actor=self.security)

        sayfa = metin(self.giris(self.student).get("/home"))
        talepler = sayfa.split('id="section-myclaims"')[1].split('id="section-report"')[0]
        self.assertIn("Beklemede", talepler)
        self.assertIn("Talebiniz Güvenlik Birimi tarafından inceleniyor.", talepler)
        self.assertIn("Reddedildi", talepler)
        self.assertIn("Eşyanın rengi verdiğiniz tarifle uyuşmuyor.", talepler)
        self.assertIn("Onaylandı", talepler)
        self.assertIn("Güvenlikten teslim alabilirsiniz.", talepler)

        rejected_claim = ClaimRequest.objects.get(pk=rejected_id)
        self.assertEqual(rejected_claim.rejection_reason, "Eşyanın rengi verdiğiniz tarifle uyuşmuyor.")
        self.assertEqual(rejected_claim.decided_by, self.security)
        self.assertIsNotNone(rejected_claim.decided_at)

    def test_empty_states_render(self):
        self.assertIn("Sistemde henüz kayıtlı ilan bulunmuyor", metin(self.giris(self.student).get("/home")))
        self.assertIn("Sistemde henüz kayıtlı eşya bulunmuyor", metin(self.giris(self.security).get("/admin")))


class LostReportFlowTests(WebTestTabani):
    def rapor(self, **ek):
        veri = {
            "title": "Lacivert sırt çantası",
            "category": "Giyim",
            "lost_date": timezone.localdate().isoformat(),
            "location": "Kütüphane",
            "description": "Ön gözde rozet var",
        }
        veri.update(ek)
        return veri

    def test_create_lost_report_success(self):
        ogrenci = self.giris(self.student)
        yanit = self.post(ogrenci, "/my-items/create/", self.rapor())
        self.assertEqual(yanit.status_code, 302)
        self.assertEqual(yanit.headers["Location"], "/home")
        self.assertIn("Kayıp eşya bildirimi oluşturuldu.", metin(ogrenci.get("/home")))

        ilan = LostItemListing.objects.get()
        self.assertEqual(ilan.owner, self.student)
        self.assertEqual(ilan.item_name, "Lacivert sırt çantası")
        self.assertEqual(ilan.category, ItemCategory.CANTA_GIYIM)
        self.assertEqual(ilan.estimated_location, "Kütüphane")
        self.assertEqual(ilan.description, "Ön gözde rozet var")
        self.assertEqual(ilan.status, "Aktif İlan")

        sayfa = ogrenci.get("/home").get_data(as_text=True)
        self.assertEqual(basliklar(sayfa), [])
        self.assertEqual(basliklar(sayfa, bolum="hepsi").count("Lacivert sırt çantası"), 1)
        self.assertIn("Kayıp Eşyalarım", sayfa)

    def test_lost_listing_is_visible_to_other_users_but_only_in_owners_list(self):
        self.kayip(sahip=self.other, item_name="Başkasının çantası")
        ogrenci = self.giris(self.student)
        bulunan_sayfa = metin(ogrenci.get("/home"))
        kayip_sayfa = metin(ogrenci.get("/home?post_type=lost"))
        self.assertNotIn("Başkasının çantası", bulunan_sayfa)
        self.assertIn("Başkasının çantası", kayip_sayfa)
        sayfa = kayip_sayfa
        benim_ilanlarim = sayfa.split('id="section-myitems"')[1].split('id="section-report"')[0]
        self.assertNotIn("Başkasının çantası", benim_ilanlarim)

    def test_security_can_review_and_change_status_of_user_lost_listing(self):
        listing = self.kayip(sahip=self.other, item_name="Başkasının çantası")
        security_client = self.giris(self.security)
        page = metin(security_client.get("/admin"))
        self.assertIn("Kullanıcı Kayıp İlanları", page)
        self.assertIn("Başkasının çantası", page)
        self.assertIn("İlan sahibi: Mehmet Kaya", page)
        self.assertNotIn("diger@universite.edu.tr", page)

        response = self.post(
            security_client,
            f"/panel/lost-items/{listing.pk}/status/",
            {"status": LostListingStatus.UNDER_REVIEW},
            yol_belirteci="/admin",
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers["Location"], "/admin")
        listing.refresh_from_db()
        self.assertEqual(listing.status, LostListingStatus.UNDER_REVIEW)
        self.assertIn("İnceleniyor", metin(self.giris(self.other).get("/home")))

        admin_mid = metin(security_client.get("/admin"))
        self.assertIn('<option value="Eşya Bulundu" >Bulundu</option>', admin_mid)
        self.post(
            security_client,
            f"/panel/lost-items/{listing.pk}/status/",
            {"status": LostListingStatus.LOCATED},
            yol_belirteci="/admin",
        )
        listing.refresh_from_db()
        self.assertEqual(listing.status, LostListingStatus.LOCATED)
        self.assertEqual(listing.get_status_display(), "Bulundu")
        self.assertIn("Bulundu", metin(self.giris(self.other).get("/home")))

        self.post(
            security_client,
            f"/panel/lost-items/{listing.pk}/status/",
            {"status": LostListingStatus.FOUND},
            yol_belirteci="/admin",
        )
        self.assertIn("Bulundu", metin(self.giris(self.other).get("/home")))

        # Sahibine teslim edildi olduktan sonra güvenlik durumu geri alamaz ve arayüzde form gösterilmez
        admin_after = metin(security_client.get("/admin"))
        self.assertNotIn(f'/panel/lost-items/{listing.pk}/status/', admin_after)
        self.assertIn("Sahibine teslim edildi — durum güncellenemez.", admin_after)
        self.post(
            security_client,
            f"/panel/lost-items/{listing.pk}/status/",
            {"status": LostListingStatus.ACTIVE},
            yol_belirteci="/admin",
        )
        listing.refresh_from_db()
        self.assertEqual(listing.status, LostListingStatus.FOUND)
        self.assertIn("Sahibine teslim edilen ilanlar güncellenemez.", metin(security_client.get("/admin")))

        # İlan sahibi de sahibine teslim edilen ilanı güncelleyemez ve düzenle butonu gizlenir
        owner_client = self.giris(self.other)
        owner_home = metin(owner_client.get("/home"))
        self.assertNotIn("openUserEditModal(this.closest('.item-card'))", owner_home)
        self.post(
            owner_client,
            f"/my-items/{listing.pk}/edit/",
            {
                "title": "Değiştirilmiş Başlık",
                "category": "Diğer",
                "location": "Kantin",
                "description": "Güncellenmemeli",
            },
            yol_belirteci="/home",
        )
        listing.refresh_from_db()
        self.assertEqual(listing.item_name, "Başkasının çantası")
        self.assertIn("Sahibine teslim edilen ilanlar güncellenemez.", metin(owner_client.get("/home")))

    def test_delivered_inventory_item_hides_bu_ilan_benim_button(self):
        delivered_item = self.envanter(
            item_name="Teslim Edilmiş Şemsiye",
            status=InventoryStatus.FOUND,
        )
        active_item = self.envanter(
            item_name="Aktif Şemsiye",
            status=InventoryStatus.ACTIVE,
        )
        stu = self.giris(self.student)
        home_html = metin(stu.get("/home"))
        self.assertNotIn(f"openClaimModal('{delivered_item.pk}'", home_html)
        self.assertIn(f"openClaimModal('{active_item.pk}'", home_html)
        self.assertNotIn("Bu İlan Sahibine Ulaştırılmıştır", home_html)
        self.assertIn("status === 'Teslim Edildi' || status === 'Sahibine Teslim Edildi'", home_html)

    def test_student_cannot_change_lost_listing_status_as_security(self):
        listing = self.kayip(sahip=self.other)
        response = self.post(
            self.giris(self.student),
            f"/panel/lost-items/{listing.pk}/status/",
            {"status": LostListingStatus.FOUND},
        )
        self.assertEqual(response.status_code, 403)
        listing.refresh_from_db()
        self.assertEqual(listing.status, LostListingStatus.ACTIVE)

    def test_create_lost_report_missing_fields(self):
        ogrenci = self.giris(self.student)
        self.post(ogrenci, "/my-items/create/", self.rapor(title="", description="", location=""))
        sayfa = metin(ogrenci.get("/home"))
        self.assertIn("Eşya adı alanı zorunludur.", sayfa)
        self.assertIn("Açıklama alanı zorunludur.", sayfa)
        self.assertIn("Tahmini konum alanı zorunludur.", sayfa)
        self.assertEqual(LostItemListing.objects.count(), 0)

    def test_create_lost_report_rejects_future_date_and_bad_category(self):
        ogrenci = self.giris(self.student)
        yarin = (timezone.localdate() + timedelta(days=1)).isoformat()
        self.post(ogrenci, "/my-items/create/", self.rapor(lost_date=yarin, category="Yok"))
        sayfa = metin(ogrenci.get("/home"))
        self.assertIn("bugünden ileri olamaz", sayfa)
        self.assertIn("Geçerli bir kategori seçiniz.", sayfa)
        self.assertEqual(LostItemListing.objects.count(), 0)

    def test_lost_report_description_max_140_chars(self):
        ogrenci = self.giris(self.student)
        html_sayfa = ogrenci.get("/home").get_data(as_text=True)
        self.assertIn('name="found_q" maxlength="140"', html_sayfa)
        self.assertIn('name="lost_q" maxlength="140"', html_sayfa)
        self.assertIn('id="rep-title" name="title" maxlength="140"', html_sayfa)
        self.assertIn('id="rep-desc" name="description" rows="3" maxlength="140"', html_sayfa)
        self.assertIn('id="u-edit-desc" name="description" rows="3" maxlength="140"', html_sayfa)

        self.post(ogrenci, "/my-items/create/", self.rapor(title="a" * 141))
        self.assertIn("en fazla 140 karakter olabilir", metin(ogrenci.get("/home")))
        self.assertEqual(LostItemListing.objects.count(), 0)

        self.post(ogrenci, "/my-items/create/", self.rapor(description="a" * 141))
        self.assertIn("en fazla 140 karakter olabilir", metin(ogrenci.get("/home")))
        self.assertEqual(LostItemListing.objects.count(), 0)

        self.post(ogrenci, "/my-items/create/", self.rapor(description="a" * 140))
        self.assertEqual(LostItemListing.objects.count(), 1)
        ilan = LostItemListing.objects.first()

        self.post(
            ogrenci,
            f"/my-items/{ilan.pk}/edit/",
            {"title": ilan.item_name, "category": "Diğer", "location": ilan.estimated_location, "description": "b" * 141},
        )
        self.assertIn("en fazla 140 karakter olabilir", metin(ogrenci.get("/home")))
        ilan.refresh_from_db()
        self.assertEqual(ilan.description, "a" * 140)

    def test_home_search_rejects_query_over_140_characters(self):
        ogrenci = self.giris(self.student)
        response = ogrenci.get("/home", query_string={"q": "x" * 141})
        self.assertEqual(response.status_code, 302)
        self.assertIn(
            "Arama en fazla 140 karakter olabilir",
            metin(ogrenci.get("/home")),
        )

    def test_create_lost_report_with_photo_stores_images_in_data_layer(self):
        medya = medya_ayir(self)
        ogrenci = self.giris(self.student)
        self.post(
            ogrenci, "/my-items/create/",
            self.rapor(images=(BytesIO(png()), "canta.png")),
            content_type="multipart/form-data",
        )
        ilan = LostItemListing.objects.get()
        gorseller = list(LostItemImage.objects.filter(listing=ilan))
        self.assertEqual(len(gorseller), 1)
        for gorsel in gorseller:
            self.assertTrue(gorsel.image.name.startswith("lost_items/"))
            self.assertTrue(Path(medya, gorsel.image.name).is_file())
        sayfa = metin(ogrenci.get("/home"))
        self.assertIn("Kayıp eşya bildirimi oluşturuldu.", sayfa)
        self.assertNotIn("fotoğraflar kaydedilemedi", sayfa)
        self.assertNotIn(KOPRU_UYARISI, sayfa)

    def test_create_lost_report_with_fake_photo_keeps_listing_and_flashes_error(self):
        medya_ayir(self)
        ogrenci = self.giris(self.student)
        self.post(
            ogrenci, "/my-items/create/", self.rapor(images=(BytesIO(b"gorsel degil"), "sahte.png")),
            content_type="multipart/form-data",
        )
        self.assertEqual(LostItemListing.objects.count(), 1)
        self.assertEqual(LostItemImage.objects.count(), 0)
        sayfa = metin(ogrenci.get("/home"))
        self.assertIn("İlan oluşturuldu ancak fotoğraflar kaydedilemedi: ", sayfa)
        self.assertIn("geçerli bir görsel olarak doğrulanamadı", sayfa)
        self.assertNotIn(KOPRU_UYARISI, sayfa)

    def test_create_lost_report_with_photo_uses_bridge_when_connected(self):
        ogrenci = self.giris(self.student)
        with mock.patch.object(web_store, "attach_lost_images") as kopru:
            self.post(
                ogrenci, "/my-items/create/", self.rapor(images=(BytesIO(png()), "a.png")),
                content_type="multipart/form-data",
            )
        ilan = LostItemListing.objects.get()
        kopru.assert_called_once()
        self.assertEqual(kopru.call_args.args, (ilan.pk,))
        self.assertEqual(kopru.call_args.kwargs["user"], self.student)
        self.assertEqual([d.name for d in kopru.call_args.kwargs["files"]], ["a.png"])
        self.assertIn("Kayıp eşya bildirimi oluşturuldu.", metin(ogrenci.get("/home")))

    def test_my_items_section_uses_finders_and_claims_hooks(self):
        ilan = self.kayip()
        envanter = self.envanter(item_name="Bulunan kulaklık")
        ClaimRequest.objects.create(item=envanter, user=self.student, proof_text="Eşyanın üzerinde belirgin bir çizik var.")
        ogrenci = self.giris(self.student)
        with mock.patch.object(web_store, "lost_item_finders", return_value={ilan.pk: {"email": "bulan@x.edu.tr", "full_name": "Bulan Kişi"}}):
            sayfa = metin(ogrenci.get("/home"))
        self.assertIn("Bu eşyanız bulunmuştur.", sayfa)
        self.assertIn("Güvenlik ile iletişime geçin.", sayfa)
        self.assertNotIn("Bulan Kişi", sayfa)
        self.assertIn('<span class="found-badge-nav">1</span>', sayfa)
        self.assertIn("Sahiplik talebiniz: Beklemede", sayfa)
        self.assertIn("Talebiniz Güvenlik Birimi tarafından inceleniyor.", sayfa)
        self.assertIn("Sahiplik Taleplerim", sayfa)
        self.assertNotIn("openClaimModal('", sayfa)

    def test_claim_button_present_when_no_claims(self):
        envanter = self.envanter(item_name="Bulunan kulaklık")
        sayfa = metin(self.giris(self.student).get("/home"))
        self.assertIn("openClaimModal('%d'" % envanter.pk, sayfa)


class BridgeEndpointTests(WebTestTabani):
    """web_store köprüsü işlemleri hata 500 yerine kullanıcıya bildirilir."""

    UCLAR = (
        # köprü fonksiyonu, kullanıcı, yol, form alanları, beklenen yönlendirme
        ("claim_item", "student", "/items/5/claim/", {"proof_text": "Cüzdanın iç gözünde sarı otobüs kartı var"}, "/home"),
        ("found_item", "student", "/items/5/found/", {}, "/home"),
        ("delete_user_item", "student", "/my-items/5/delete/", {}, "/home"),
        (
            "edit_user_item", "student", "/my-items/5/edit/",
            {"title": "Yeni ad", "category": "Kart", "location": "Kantin", "description": "Yeni açıklama"}, "/home",
        ),
        ("approve_claim", "security", "/panel/claims/5/approve/", {}, "/admin"),
        ("reject_claim", "security", "/panel/claims/5/reject/", {}, "/admin"),
        (
            "edit_item", "security", "/panel/items/5/edit/",
            {"title": "Yeni ad", "category": "Giyim", "status": "İnceleniyor", "location": "Kantin", "secret_note": "not"}, "/admin",
        ),
        ("delete_item", "security", "/panel/items/5/delete/", {}, "/admin"),
    )

    BASARI = {
        "claim_item": "Sahiplik talebiniz Güvenlik Birimi'ne iletildi.",
        "found_item": "Bulundu bildiriminiz iletildi.",
        "delete_user_item": "İlanınız kaldırıldı.",
        "edit_user_item": "İlanınız güncellendi.",
        "approve_claim": "Talep onaylandı.",
        "reject_claim": "Talep reddedildi.",
        "edit_item": "İlan güncellendi.",
        "delete_item": "İlan silindi.",
    }

    def istemci(self, rol):
        return self.giris(self.student if rol == "student" else self.security)

    def sayfa_yolu(self, rol):
        return "/home" if rol == "student" else "/admin"

    YOK_MESAJI = {
        "claim_item": "Eşya bulunamadı.",
        "found_item": "İlan bulunamadı.",
        "delete_user_item": "İlan bulunamadı.",
        "edit_user_item": "İlan bulunamadı.",
        "approve_claim": "Talep bulunamadı.",
        "reject_claim": "Talep bulunamadı.",
        "edit_item": "Eşya bulunamadı.",
        "delete_item": "Eşya bulunamadı.",
    }

    def test_every_bridge_endpoint_reaches_data_layer_and_reports_missing_record_without_500(self):
        """Kayıt yokken her uç gerçek veri katmanına ulaşır: 'bağlanmadı' değil, o işlemin iş kuralı mesajı çıkar."""
        self.assertEqual(set(self.YOK_MESAJI), {u[0] for u in self.UCLAR})
        for kopru, rol, yol, veri, hedef in self.UCLAR:
            with self.subTest(kopru=kopru):
                istemci = self.istemci(rol)
                yanit = self.post(istemci, yol, veri, self.sayfa_yolu(rol))
                self.assertEqual(yanit.status_code, 302)
                self.assertEqual(yanit.headers["Location"], hedef)
                izlenen = istemci.get(hedef)
                self.assertEqual(izlenen.status_code, 200)
                sayfa = metin(izlenen)
                self.assertNotIn(KOPRU_UYARISI, sayfa)
                self.assertNotIn(self.BASARI[kopru], sayfa)
                self.assertIn(self.YOK_MESAJI[kopru], sayfa)

    def test_every_bridge_endpoint_succeeds_against_real_data_layer(self):
        """Gerçek kayıtlarla her uç başarı mesajı verir ve veritabanını beklenen biçimde değiştirir."""
        medya_ayir(self)
        talep_esya = self.envanter(item_name="Talep edilecek")
        onay_esya = self.envanter(item_name="Onaylanacak")
        ret_esya = self.envanter(item_name="Reddedilecek")
        duzen_esya = self.envanter(item_name="Düzenlenecek")
        silinecek_esya = self.envanter(item_name="Silinecek")
        onay = ClaimRequest.objects.create(item=onay_esya, user=self.other, proof_text="a" * 25)
        ret = ClaimRequest.objects.create(item=ret_esya, user=self.other, proof_text="b" * 25)
        baskasinin = self.kayip(sahip=self.other, item_name="Başkasının çantası")
        duzen_ilan = self.kayip(item_name="Eski ad")
        silinecek_ilan = self.kayip(item_name="Silinecek ilan")

        ogrenci, guvenlik = self.istemci("student"), self.istemci("security")
        adimlar = (
            ("claim_item", ogrenci, "/items/%d/claim/" % talep_esya.pk, {"proof_text": "c" * 25}, "/home"),
            ("found_item", ogrenci, "/items/%d/found/" % baskasinin.pk, {}, "/home"),
            ("delete_user_item", ogrenci, "/my-items/%d/delete/" % silinecek_ilan.pk, {}, "/home"),
            (
                "edit_user_item", ogrenci, "/my-items/%d/edit/" % duzen_ilan.pk,
                {"title": "Yeni ad", "category": "Kart", "location": "Kantin", "description": "Yeni açıklama"}, "/home",
            ),
            ("approve_claim", guvenlik, "/panel/claims/%d/approve/" % onay.pk, {}, "/admin"),
            ("reject_claim", guvenlik, "/panel/claims/%d/reject/" % ret.pk, {}, "/admin"),
            (
                "edit_item", guvenlik, "/panel/items/%d/edit/" % duzen_esya.pk,
                {"title": "Yeni eşya adı", "category": "Giyim", "status": "İnceleniyor", "location": "Mescit",
                 "secret_note": "yeni gizli not"}, "/admin",
            ),
            ("delete_item", guvenlik, "/panel/items/%d/delete/" % silinecek_esya.pk, {}, "/admin"),
        )
        self.assertEqual({a[0] for a in adimlar}, {u[0] for u in self.UCLAR})
        for kopru, istemci, yol, veri, hedef in adimlar:
            with self.subTest(kopru=kopru):
                yanit = self.post(istemci, yol, veri, hedef)
                self.assertEqual(yanit.status_code, 302)
                sayfa = metin(istemci.get(hedef))
                self.assertIn(self.BASARI[kopru], sayfa)
                self.assertNotIn(KOPRU_UYARISI, sayfa)

        self.assertTrue(ClaimRequest.objects.filter(item=talep_esya, user=self.student).exists())
        self.assertTrue(LostItemFinder.objects.filter(listing=baskasinin, finder=self.student).exists())
        baskasinin.refresh_from_db()
        self.assertEqual(baskasinin.status, LostListingStatus.FOUND)
        self.assertFalse(LostItemListing.objects.filter(pk=silinecek_ilan.pk).exists())
        duzen_ilan.refresh_from_db()
        self.assertEqual((duzen_ilan.item_name, duzen_ilan.category), ("Yeni ad", ItemCategory.CUZDAN_KART))
        onay.refresh_from_db()
        onay_esya.refresh_from_db()
        self.assertEqual(onay.status, ClaimStatus.APPROVED)
        self.assertEqual(onay_esya.status, InventoryStatus.UNDER_REVIEW)
        self.assertIsNone(onay_esya.delivered_at)
        ret.refresh_from_db()
        ret_esya.refresh_from_db()
        self.assertEqual(ret.status, ClaimStatus.REJECTED)
        self.assertNotEqual(ret_esya.status, InventoryStatus.DELIVERED)  # ret envantere dokunmaz
        duzen_esya.refresh_from_db()
        self.assertEqual(
            (duzen_esya.item_name, duzen_esya.status, duzen_esya.found_location, duzen_esya.secret_details),
            ("Yeni eşya adı", InventoryStatus.UNDER_REVIEW, "Mescit", "yeni gizli not"),
        )
        self.assertFalse(FoundItemInventory.objects.filter(pk=silinecek_esya.pk).exists())

    def test_bridge_is_called_with_validated_arguments(self):
        for kopru, rol, yol, veri, hedef in self.UCLAR:
            with self.subTest(kopru=kopru), mock.patch.object(web_store, kopru, return_value=None) as sahte:
                istemci = self.istemci(rol)
                yanit = self.post(istemci, yol, veri, self.sayfa_yolu(rol))
                self.assertEqual(yanit.status_code, 302)
                sahte.assert_called_once()
                self.assertEqual(sahte.call_args.args, ())
                kwargs = sahte.call_args.kwargs
                self.assertEqual(kwargs.get("item_id", kwargs.get("claim_id")), 5)
                kullanici = kwargs.get("user") or kwargs.get("actor")
                self.assertEqual(kullanici.role, UserRole.STUDENT_STAFF if rol == "student" else UserRole.SECURITY)
                sayfa = metin(istemci.get(hedef))
                self.assertNotIn(KOPRU_UYARISI, sayfa)
                self.assertIn(self.BASARI[kopru], sayfa)

    def test_bridge_arguments_carry_mapped_fields(self):
        istemci = self.istemci("security")
        with mock.patch.object(web_store, "edit_item") as sahte:
            self.post(
                istemci, "/panel/items/5/edit/",
                {"title": " Yeni ad ", "category": "Giyim", "status": "Teslim Edildi", "location": "Mescit", "secret_note": " gizli ",
                 "new_images": (BytesIO(png()), "yeni.png"), "remove_image": "1"},
                "/admin", content_type="multipart/form-data",
            )
        alanlar = sahte.call_args.kwargs["fields"]
        self.assertEqual(
            alanlar,
            {"item_name": "Yeni ad", "category": "Çanta ve Giyim", "found_location": "Mescit",
             "status": "Teslim Edildi", "secret_details": "gizli"},
        )
        self.assertEqual([d.name for d in sahte.call_args.kwargs["new_images"]], ["yeni.png"])
        self.assertTrue(sahte.call_args.kwargs["remove_image"])

        istemci = self.istemci("student")
        with mock.patch.object(web_store, "edit_user_item") as sahte:
            self.post(istemci, "/my-items/5/edit/", {"title": "Ad", "category": "Kart", "location": "Kantin", "description": "Açık"})
        self.assertEqual(
            sahte.call_args.kwargs["fields"],
            {"item_name": "Ad", "category": "Cüzdan ve Kart", "estimated_location": "Kantin", "description": "Açık"},
        )

    def test_business_rule_error_from_bridge_is_flashed(self):
        istemci = self.istemci("student")
        with mock.patch.object(web_store, "claim_item", side_effect=web_store.IslemHatasi("Bu ilana zaten talep açtınız.")):
            self.post(istemci, "/items/5/claim/", {"proof_text": "a" * 25})
        self.assertIn("Bu ilana zaten talep açtınız.", metin(istemci.get("/home")))

    def test_bridge_permission_denied_gives_403(self):
        from django.core.exceptions import PermissionDenied

        istemci = self.istemci("student")
        with mock.patch.object(web_store, "delete_user_item", side_effect=PermissionDenied("Bu ilan size ait değil.")):
            yanit = self.post(istemci, "/my-items/5/delete/")
        self.assertEqual(yanit.status_code, 403)
        self.assertIn("Bu ilan size ait değil.", metin(yanit))

    def test_claim_requires_at_least_20_characters_before_bridge(self):
        istemci = self.istemci("student")
        with mock.patch.object(web_store, "claim_item") as sahte:
            for kisa in ("", "   ", "çok kısa", "x" * 19, " " * 10 + "y" * 19 + " " * 10):
                with self.subTest(kanit=repr(kisa)):
                    self.post(istemci, "/items/5/claim/", {"proof_text": kisa})
                    self.assertIn("en az 20 karakter", metin(istemci.get("/home")))
            self.post(istemci, "/items/5/claim/", {"proof_text": "y" * 20})
            sahte.assert_called_once()
            self.post(istemci, "/items/5/claim/", {"proof_text": "z" * 141})
            sahte.assert_called_once()
            self.assertIn("en fazla 140", metin(istemci.get("/home")))

    def test_invalid_edit_input_is_rejected_before_bridge(self):
        guvenlik = self.istemci("security")
        ogrenci = self.istemci("student")
        with mock.patch.object(web_store, "edit_item") as kopru_a, mock.patch.object(web_store, "edit_user_item") as kopru_b:
            self.post(guvenlik, "/panel/items/5/edit/",
                      {"title": "", "category": "Yok", "status": "Yok", "location": "", "secret_note": ""}, "/admin")
            sayfa = metin(guvenlik.get("/admin"))
            self.assertIn("Eşya adı alanı zorunludur.", sayfa)
            self.assertIn("Geçerli bir kategori seçiniz.", sayfa)
            self.assertIn("Geçerli bir durum seçiniz.", sayfa)
            self.post(ogrenci, "/my-items/5/edit/", {"title": "", "category": "Yok", "location": "", "description": ""})
            self.assertIn("Açıklama alanı zorunludur.", metin(ogrenci.get("/home")))
            kopru_a.assert_not_called()
            kopru_b.assert_not_called()

    def test_business_error_class_is_shared_with_store_errors(self):
        """Veri katmanı store_errors.IslemHatasi fırlatırsa web katmanı onu yakalayabilmeli (sınıf kimliği aynı)."""
        self.assertIs(web_store.IslemHatasi, store_errors.IslemHatasi)
        for modul in (store_claims, store_inventory, store_lost):
            with self.subTest(modul=modul.__name__):
                self.assertIs(modul.IslemHatasi, web_store.IslemHatasi)
        istemci = self.istemci("student")
        with mock.patch.object(web_store, "found_item", side_effect=store_errors.IslemHatasi("Kendi ilanınızı bulamazsınız.")):
            self.post(istemci, "/items/5/found/")
        self.assertIn("Kendi ilanınızı bulamazsınız.", metin(istemci.get("/home")))

    # web_store işlevi -> gövdesini taşıyan store modülü
    KOPRU_HEDEFLERI = {
        "claim_item": store_claims, "approve_claim": store_claims, "deliver_claim": store_claims,
        "reject_claim": store_claims,
        "list_claim_requests": store_claims, "list_user_claims": store_claims,
        "claimed_item_ids": store_claims,
        "edit_item": store_inventory, "delete_item": store_inventory,
        "found_item": store_lost, "edit_user_item": store_lost, "close_user_listing": store_lost,
        "delete_user_item": store_lost,
        "attach_lost_images": store_lost, "lost_item_finders": store_lost,
    }

    def test_bridge_functions_have_same_signature_as_store_functions(self):
        """Köprü işlevlerinin imzaları veri katmanı işlevleriyle aynıdır."""
        self.assertEqual(len(self.KOPRU_HEDEFLERI), 15)
        for ad, modul in self.KOPRU_HEDEFLERI.items():
            with self.subTest(islev=ad):
                self.assertEqual(inspect.signature(getattr(web_store, ad)), inspect.signature(getattr(modul, ad)))
                self.assertTrue(getattr(web_store, ad).__doc__)

    def test_bridge_functions_delegate_to_store_functions_and_return_their_result(self):
        """Her köprü işlevi argümanlarını aynen store işlevine iletir, sonucunu aynen döndürür, hatayı yutmaz."""
        ornek = {
            "claim_item": ((7,), dict(user="k", proof_text="kanit")),
            "found_item": ((7,), dict(user="k")),
            "approve_claim": ((7,), dict(actor="k")),
            "deliver_claim": ((7,), dict(actor="k")),
            "reject_claim": ((7,), dict(actor="k")),
            "edit_item": (
                (7,),
                dict(actor="k", fields={"a": 1}, new_images=["d"], remove_image=False),
            ),
            "delete_item": ((7,), dict(actor="k")),
            "edit_user_item": (
                (7,),
                dict(user="k", fields={"a": 1}, new_images=["d"], remove_image=False),
            ),
            "close_user_listing": ((7,), dict(user="k")),
            "delete_user_item": ((7,), dict(user="k")),
            "attach_lost_images": ((7,), dict(user="k", files=["d"])),
            "list_claim_requests": ((), {}),
            "list_user_claims": ((7,), {}),
            "claimed_item_ids": ((7,), {}),
            "lost_item_finders": (([7, 8],), {}),
        }
        self.assertEqual(set(ornek), set(self.KOPRU_HEDEFLERI))
        for ad, (args, kwargs) in ornek.items():
            modul = self.KOPRU_HEDEFLERI[ad]
            with self.subTest(islev=ad):
                sonuc = object()
                with mock.patch.object(modul, ad, return_value=sonuc) as sahte:
                    self.assertIs(getattr(web_store, ad)(*args, **kwargs), sonuc)
                sahte.assert_called_once_with(*args, **kwargs)
                with mock.patch.object(modul, ad, side_effect=store_errors.IslemHatasi("iş kuralı")):
                    with self.assertRaises(web_store.IslemHatasi):
                        getattr(web_store, ad)(*args, **kwargs)

    def test_bridge_functions_run_against_real_data_layer_without_not_implemented(self):
        """Gerçek (boş) veritabanında hiçbir köprü işlevi 'bağlanmadı' hatası vermez: iş kuralı hatası (IslemHatasi) fırlatır."""
        guvenlik, ogrenci = self.security, self.student
        cagrilar = {
            "claim_item": dict(user=ogrenci, proof_text="x" * 25),
            "found_item": dict(user=ogrenci),
            "approve_claim": dict(actor=guvenlik),
            "deliver_claim": dict(actor=guvenlik),
            "reject_claim": dict(actor=guvenlik),
            "edit_item": dict(actor=guvenlik, fields={}, new_images=[]),
            "delete_item": dict(actor=guvenlik),
            "edit_user_item": dict(user=ogrenci, fields={}, new_images=[]),
            "close_user_listing": dict(user=ogrenci),
            "delete_user_item": dict(user=ogrenci),
        }
        for ad, kwargs in cagrilar.items():
            with self.subTest(islev=ad), self.assertRaises(web_store.IslemHatasi):
                getattr(web_store, ad)(999999, **kwargs)
        # boş dosya listesi: yapılacak iş yok, hata da yok
        self.assertIsNone(web_store.attach_lost_images(999999, user=ogrenci, files=[]))

    def test_read_hooks_return_empty_values_when_no_records(self):
        self.assertEqual(web_store.list_claim_requests(), [])
        self.assertEqual(web_store.claimed_item_ids(self.student.pk), [])
        self.assertEqual(web_store.lost_item_finders([1]), {})
        self.assertEqual(web_store.lost_item_finders([]), {})

    def test_read_hooks_return_real_data(self):
        """3 okuma kancası artık boş değil, veritabanındaki gerçek kayıtları döndürür."""
        esya = self.envanter(item_name="Bulunan kulaklık", found_location="Mescit")
        diger_esya = self.envanter(item_name="Başka eşya")
        talep = ClaimRequest.objects.create(item=esya, user=self.student, proof_text="Kulaklığın sol tarafında çizik var")
        ClaimRequest.objects.create(item=diger_esya, user=self.other, proof_text="Başkasının talebi, en az yirmi karakter")
        ilan = self.kayip(sahip=self.other)
        bulunmamis = self.kayip(sahip=self.other, item_name="Bulunmamış ilan")
        LostItemFinder.objects.create(listing=ilan, finder=self.student)

        talepler = web_store.list_claim_requests()
        self.assertEqual(len(talepler), 2)
        kendi = next(t for t in talepler if t["id"] == talep.pk)
        self.assertEqual(kendi["status"], ClaimStatus.PENDING)
        self.assertEqual(kendi["proof_text"], "Kulaklığın sol tarafında çizik var")
        self.assertEqual(kendi["user"], {"email": self.student.email, "full_name": "Ayşe Yılmaz"})
        self.assertEqual(kendi["item"], {"title": "Bulunan kulaklık", "location": "Mescit", "images": []})
        self.assertIsInstance(kendi["created_at"], datetime)
        self.assertIsNone(kendi["created_at"].tzinfo)  # şablon sözleşmesi: naive yerel zaman

        self.assertEqual(web_store.claimed_item_ids(self.student.pk), [esya.pk])
        self.assertEqual(web_store.claimed_item_ids(self.other.pk), [diger_esya.pk])
        self.assertEqual(
            web_store.lost_item_finders([ilan.pk, bulunmamis.pk]),
            {ilan.pk: {"email": self.student.email, "full_name": "Ayşe Yılmaz"}},
        )

    def test_web_module_has_no_unconnected_warning_left(self):
        self.assertFalse(hasattr(web, "KOPRU_MESAJI"))

    def test_admin_context_defaults_without_claims(self):
        sayfa = metin(self.istemci("security").get("/admin"))
        self.assertNotIn('<span class="badge-count">', sayfa)
        self.assertIn("Henüz sahiplik talebi bulunmuyor", sayfa)

    def test_admin_context_with_claim_requests(self):
        talepler = [
            {"id": 1, "status": "Beklemede", "proof_text": "Kanıt <b>metni</b>", "created_at": datetime(2026, 11, 25, 14, 32),
             "user": {"email": "a@x.edu.tr", "full_name": "A Kişi"}, "item": {"title": "Cüzdan", "location": "Kantin", "images": []}},
            {"id": 2, "status": "Onaylandı", "proof_text": "Kanıt 2", "created_at": datetime(2026, 11, 26, 9, 5),
             "user": {"email": "b@x.edu.tr", "full_name": ""}, "item": {"title": "Kulaklık", "location": "Mescit", "images": []}},
        ]
        istemci = self.istemci("security")
        with mock.patch.object(web_store, "list_claim_requests", return_value=talepler):
            sayfa = istemci.get("/admin").get_data(as_text=True)
        self.assertIn('<span class="badge-count">1</span>', sayfa)
        self.assertIn("25.11.2026 14:32", sayfa)
        self.assertIn("/panel/claims/1/approve/", sayfa)
        self.assertIn("Kanıt &lt;b&gt;metni&lt;/b&gt;", sayfa)
        unescaped = html.unescape(sayfa)
        self.assertIn("Talep Eden: A Kişi", unescaped)
        self.assertIn("Talep Eden: Kullanıcı", unescaped)
        self.assertNotIn("a@x.edu.tr", unescaped)
        self.assertNotIn("b@x.edu.tr", unescaped)


class TemplateWiringTests(WebTestTabani):
    def sablon_metinleri(self):
        return {yol.name: yol.read_text(encoding="utf-8") for yol in sorted(SABLONLAR.glob("*.html"))}

    def test_three_templates_exist(self):
        self.assertEqual(sorted(self.sablon_metinleri()), ["admin.html", "index.html", "user-home.html"])

    def test_all_url_for_endpoints_and_arguments_are_registered(self):
        kurallar = {}
        for kural in self.app.url_map.iter_rules():
            kurallar.setdefault(kural.endpoint, []).append(kural)
        kullanilan = set()
        for ad, kaynak in self.sablon_metinleri().items():
            for uc, arguman in re.findall(r"url_for\(\s*'([^']+)'(?:\s*,\s*(\w+)\s*=)?", kaynak):
                kullanilan.add(uc)
                with self.subTest(sablon=ad, uc=uc):
                    self.assertIn(uc, kurallar, "url_for('%s') kayıtlı değil" % uc)
                    if arguman:
                        self.assertTrue(any(arguman in k.arguments for k in kurallar[uc]))
        beklenen = {
            "static", "login", "register", "logout", "admin_dashboard", "add_item", "delete_item", "approve_claim",
            "reject_claim", "deliver_claim", "delete_claim", "send_found_report_notification",
            "approve_found_report", "delete_found_report", "delete_archived_item", "user_home",
            "delete_user_item", "delete_user_claim", "create_lost_report", "create_found_report",
            "delete_user_notification", "update_lost_item_status",
        }
        self.assertEqual(kullanilan, beklenen)

    def test_js_embedded_paths_are_served_by_the_app(self):
        beklenen = {
            "/panel/items/${itemId}/edit/": "edit_item",
            "/my-items/${itemId}/edit/": "edit_user_item",
            "/items/${itemId}/claim/": "claim_item",
            "/items/${itemId}/found/": "found_item",
        }
        bulunan = {}
        for kaynak in self.sablon_metinleri().values():
            for yol in re.findall(r"\.action\s*=\s*`([^`]+)`", kaynak):
                bulunan[yol] = None
        self.assertEqual(set(bulunan), set(beklenen))
        baglayici = self.app.url_map.bind("localhost")
        for yol, uc in beklenen.items():
            with self.subTest(yol=yol):
                eslesen, argumanlar = baglayici.match(re.sub(r"\$\{[^}]+\}", "7", yol), method="POST")
                self.assertEqual(eslesen, uc)
                self.assertEqual(argumanlar, {"item_id": 7})

    def test_every_post_form_carries_a_csrf_field(self):
        for ad, kaynak in self.sablon_metinleri().items():
            for form in re.findall(r"<form\b[^>]*method=\"POST\"[^>]*>.*?</form>", kaynak, flags=re.S | re.I):
                with self.subTest(sablon=ad, form=form[:80]):
                    self.assertIn('name="csrf_token" value="{{ csrf_token() }}"', form)

    def test_form_field_names_match_what_the_routes_read(self):
        kaynaklar = self.sablon_metinleri()
        alanlar = lambda ad, kimlik: set(re.findall(r'name="(\w+)"', re.search(r'<form[^>]*%s.*?</form>' % kimlik, kaynaklar[ad], re.S).group(0)))
        self.assertEqual(
            alanlar("index.html", 'id="login-form"'),
            {"csrf_token", "login_role", "email", "password"},
        )
        self.assertEqual(
            alanlar("index.html", 'id="register-form"'),
            {
                "csrf_token",
                "first_name",
                "last_name",
                "user_type",
                "security_registration_code",
                "email",
                "password",
            },
        )
        self.assertEqual(
            alanlar("admin.html", r"action=\"\{\{ url_for\('add_item'\) \}\}\""),
            {"csrf_token", "found_report_id", "images", "title", "category", "found_date", "location", "storage_code", "description", "secret_note"},
        )
        self.assertEqual(
            alanlar("user-home.html", r"action=\"\{\{ url_for\('create_lost_report'\) \}\}\""),
            {"csrf_token", "images", "title", "category", "lost_date", "location", "description"},
        )

    def test_admin_add_form_has_required_storage_code_and_description(self):
        kaynak = self.sablon_metinleri()["admin.html"]
        self.assertRegex(kaynak, r'<label for="item-storage">Dolap/Raf Kodu</label>\s*<input type="text" id="item-storage" name="storage_code"[^>]*\brequired>')
        self.assertRegex(kaynak, r'<label for="item-desc">Açıklama</label>\s*<textarea id="item-desc" name="description"[^>]*\brequired></textarea>')

    def test_templates_are_served_from_campuslost_templates(self):
        self.assertEqual((Path(self.app.root_path) / self.app.template_folder).resolve(), SABLONLAR.resolve())
        templates = self.sablon_metinleri()
        for name in ("index.html", "user-home.html", "admin.html"):
            self.assertIn("character-limit.js", templates[name])

        script = self.client.get("/static/character-limit.js")
        self.assertEqual(script.status_code, 200)
        script_text = script.get_data(as_text=True)
        self.assertIn("karakter kaldı", script_text)
        self.assertIn("field.addEventListener('input', update)", script_text)
        self.assertIn("field.closest('#register-form')", script_text)
        self.assertIn("field.closest('.filter-bar')", script_text)


class HelperTests(WebTestTabani):
    def test_template_filters_are_registered(self):
        self.assertIs(self.app.jinja_env.filters["tarih"], web.tarih)
        self.assertIs(self.app.jinja_env.filters["tarih_saat"], web.tarih_saat)
        self.assertIs(self.app.jinja_env.filters["js_kacis"], web.js_kacis)
        self.assertIs(self.app.jinja_env.globals["csrf_token"], web.csrf_token)

    def test_filter_examples(self):
        self.assertEqual(web.tarih(date(2026, 11, 5)), "05.11.2026")
        self.assertEqual(web.tarih(datetime(2026, 11, 5, 14, 7)), "05.11.2026")
        self.assertEqual(web.tarih("2026-11-05"), "")
        self.assertEqual(web.tarih(None), "")
        self.assertEqual(web.tarih_saat(datetime(2026, 11, 5, 14, 7)), "05.11.2026 14:07")
        self.assertEqual(web.tarih_saat(date(2026, 11, 5)), "")
        self.assertEqual(
            web.js_kacis("O'Brien \"özel\" <b>&</b>"),
            "O\\u0027Brien \\u0022özel\\u0022 \\u003Cb\\u003E\\u0026\\u003C/b\\u003E",
        )
        self.assertEqual(web.js_kacis("a\\b=c;d-e`f"), "a\\u005Cb\\u003Dc\\u003Bd\\u002De\\u0060f")
        self.assertEqual(web.js_kacis("a\nb c d\x7f"), "a\\u000Ab\\u2028c\\u2029d\\u007F")
        self.assertEqual(web.js_kacis(42), "42")

    def test_csrf_token_global_creates_and_reuses_session_token(self):
        with self.app.test_request_context("/"):
            from flask import session

            self.assertNotIn("csrf_token", session)
            ilk = web.csrf_token()
            self.assertGreaterEqual(len(ilk), 32)
            self.assertEqual(session["csrf_token"], ilk)
            self.assertEqual(web.csrf_token(), ilk)
        with self.app.test_request_context("/"):
            self.assertNotEqual(web.csrf_token(), ilk)

    def test_category_tables_cover_every_item_category(self):
        self.assertEqual(set(web_adapter.KATEGORI_ANADAN_SABLONA), set(ItemCategory.values))
        self.assertTrue(set(web_adapter.KATEGORI_SABLONDAN_ANA.values()) <= set(ItemCategory.values))
        self.assertEqual(
            {k for grup in web_adapter.KATEGORI_FILTRE_GRUPLARI.values() for k in grup}, set(ItemCategory.values)
        )
        self.assertEqual(set(web_adapter.KATEGORI_SABLONDAN_ANA), set(web_adapter.KATEGORI_FILTRE_GRUPLARI))
        for sablon, ana in web_adapter.KATEGORI_SABLONDAN_ANA.items():
            self.assertIn(ana, web_adapter.KATEGORI_FILTRE_GRUPLARI[sablon])
            self.assertEqual(web_adapter.kategori_ana(sablon), ana)

    def test_category_mapping_is_many_to_one_and_documented(self):
        beklenen_ileri = {
            "Cüzdan": "Cüzdan ve Kart", "Kart": "Cüzdan ve Kart", "Elektronik": "Elektronik",
            "Giyim": "Çanta ve Giyim", "Anahtar": "Anahtar", "Diğer": "Diğer",
        }
        beklenen_geri = {
            "Cüzdan ve Kart": "Cüzdan", "Elektronik": "Elektronik", "Çanta ve Giyim": "Giyim", "Gözlük ve Saat": "Giyim",
            "Anahtar": "Anahtar", "Kitap ve Kırtasiye": "Diğer", "Diğer": "Diğer",
        }
        self.assertEqual(web_adapter.KATEGORI_SABLONDAN_ANA, beklenen_ileri)
        self.assertEqual(web_adapter.KATEGORI_ANADAN_SABLONA, beklenen_geri)
        self.assertEqual(web_adapter.kategori_ana("Bilinmeyen"), "Bilinmeyen")
        self.assertEqual(web_adapter.kategori_filtre("Bilinmeyen"), [])
        self.assertEqual(web_adapter.kategori_filtre("Gözlük ve Saat"), ["Gözlük ve Saat"])

    def test_photo_urls_never_contain_commas(self):
        self.assertEqual(web_adapter.foto_listesi(None), [])
        self.assertEqual(web_adapter.foto_listesi(SimpleNamespace(url="/media/a,b.png")), [{"url": "/media/a%2Cb.png"}])

    def test_local_time_conversion(self):
        self.assertEqual(
            web_adapter.yerel_zaman(datetime(2026, 7, 1, 21, 0, tzinfo=dt_timezone.utc)), datetime(2026, 7, 2, 0, 0)
        )
        self.assertEqual(web_adapter.yerel_zaman(datetime(2026, 7, 1, 21, 0)), datetime(2026, 7, 1, 21, 0))
        self.assertIsNone(web_adapter.yerel_zaman(None))

    def test_existing_json_api_still_registered(self):
        yollar = {k.rule for k in self.app.url_map.iter_rules()}
        for yol in ("/api/", "/api/auth/login/", "/api/catalog/", "/api/security/inventory/", "/api/lost-listings/"):
            self.assertIn(yol, yollar)
        self.assertEqual(self.app.test_client().get("/api/").status_code, 403)

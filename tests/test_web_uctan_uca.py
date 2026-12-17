"""Web arayüzü uçtan uca testleri: Flask test client + gerçek veri katmanı (store_*.py) + Django ORM.

Köprü (web_store) sahte nesneyle değiştirilmez. Her senaryo hem HTTP yanıtını (yönlendirme/403, flash
metni) hem de veritabanı durumunu doğrular. Yüklenen dosyalar geçici MEDIA_ROOT'a yazılır (repoda media/ olmaz).

Senaryolar: 1 talep -> onay | 2 ret | 3 hata yolları | 4 kayıp ilanı yaşam döngüsü | 5 bulundu bildirimi |
6 güvenlik düzenleme/silme | 7 gizli not sızıntısı.
"""

import html
import re
from datetime import timedelta
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from django.test import TestCase, override_settings
from django.utils import timezone
from markupsafe import escape
from PIL import Image

from accounts.models import User, UserRole
from campuslost.web import js_kacis
from items.constants import ClaimStatus, FoundItemReportStatus, InventoryStatus, ItemCategory, LostListingStatus
from items.models import ClaimRequest, FoundItemInventory, FoundItemReport, LostItemFinder, LostItemImage, LostItemListing

KANIT_A = "Cüzdanın iç gözünde sarı otobüs kartı var"
KANIT_B = "Kartın arkasında mavi kalemle yazılmış numara var"
GIZLI_JETON = "SIRRI731"  # ASCII ve tire içermez: HTML/JS kaçışlarından sonra da aynen kalır
GIZLI_NOT = "SIRRI731 sarı otobüs kartı & 150 TL"
YOK_ID = 99999

# Kullanıcıya gösterilen metinler (veri katmanı sabitleri içe aktarılmaz: kullanıcıya görünen metni kilitlemek için)
MSG_TALEP = "Sahiplik talebiniz Güvenlik Birimi'ne iletildi."
MSG_ONAY = "Talep onaylandı."
MSG_RED = "Talep reddedildi."
MSG_ILAN_OLUSTU = "Kayıp eşya bildirimi oluşturuldu."
MSG_ILAN_GUNCEL = "İlanınız güncellendi."
MSG_ILAN_SILINDI = "İlanınız kaldırıldı."
MSG_BULUNDU = "Bulundu bildiriminiz iletildi. Lütfen eşyayı Güvenlik Noktası'na teslim edin."
MSG_ESYA_GUNCEL = "İlan güncellendi."
MSG_ESYA_SILINDI = "İlan silindi."
ERR_KISA = "Ayırt edici bilgi en az 20 karakter olmalıdır."
ERR_UZUN = "Ayırt edici bilgi en fazla 140 karakter olabilir."
ERR_MUKERRER = "Bu eşya için zaten bir sahiplik talebiniz var."
ERR_TESLIM = "Bu eşya zaten teslim edildi; sahiplik talebi açılamaz."
ERR_ESYA_YOK = "Eşya bulunamadı."
ERR_TALEP_YOK = "Talep bulunamadı."
ERR_ILAN_YOK = "İlan bulunamadı."
ERR_ONAY_DURUM = "Yalnızca beklemedeki talepler onaylanabilir."
ERR_RED_DURUM = "Yalnızca beklemedeki talepler reddedilebilir."
ERR_KENDI_ILAN = "Kendi ilanınız için bulundu bildirimi yapamazsınız."
ERR_BULUNDU_ZATEN = "Bu ilan için bulundu bildirimi zaten yapıldı."
ERR_ROL_OGRENCI = "Bu işlem yalnızca Öğrenci/Personel içindir."
ERR_ROL_GUVENLIK = "Bu sayfaya yalnızca Güvenlik Görevlisi erişebilir."
ERR_CSRF = "Güvenlik doğrulaması (CSRF) başarısız."

CSRF_RE = re.compile(r'name="csrf_token" value="([^"]+)"')
BILDIRIM_RE = re.compile(r'<div class="flash-toast">(.*?)</div>', re.S)
KART_RE = re.compile(r'<div class="item-card"\s+data-id="(\d+)"\s+data-title="([^"]*)"')


def png(renk="blue"):
    """Doğrulamadan geçen küçük bir PNG (bayt dizisi)."""
    veri = BytesIO()
    Image.new("RGB", (2, 2), color=renk).save(veri, format="PNG")
    return veri.getvalue()


def dosya(ad="foto.png", renk="blue"):
    """Werkzeug test istemcisinin çok parçalı gövdede dosya olarak gönderdiği (akış, ad) çifti."""
    return (BytesIO(png(renk)), ad)


def metin(yanit):
    return html.unescape(yanit.get_data(as_text=True))


def bildirimler(yanit):
    """Sayfadaki flash bildirimleri (flash-toast kutuları), HTML kaçışı çözülmüş."""
    return [html.unescape(m.strip()) for m in BILDIRIM_RE.findall(yanit.get_data(as_text=True))]


def kartlar(yanit, bolum="explore"):
    """{data-title: kart HTML'i (kaçışı çözülmüş)}. bolum: explore | myitems | hepsi (admin sayfası için)."""
    sayfa = yanit.get_data(as_text=True)
    if bolum == "explore":
        sayfa = sayfa.split('id="section-myitems"')[0]
    elif bolum == "myitems":
        sayfa = sayfa.split('id="section-myitems"')[1].split('id="section-report"')[0]
    sonuc = {}
    for parca in re.split(r'(?=<div class="item-card")', sayfa):
        bulunan = KART_RE.match(parca)
        if bulunan:
            sonuc[html.unescape(bulunan.group(2))] = html.unescape(parca)
    return sonuc


def nitelik(kart, ad):
    """Kart HTML'inden data-<ad> niteliğinin değeri."""
    return re.search(r'data-%s="([^"]*)"' % ad, kart).group(1)


class UcTanUcaTabani(TestCase):
    @classmethod
    def setUpTestData(cls):
        # Parolasız kullanıcılar: oturum doğrudan kurulur (gerçek giriş tests/test_web.py'de sınanır).
        cls.ayse = User.objects.create_user(
            email="ayse@universite.edu.tr", full_name="Ayşe Yılmaz", role=UserRole.STUDENT_STAFF
        )
        cls.mehmet = User.objects.create_user(
            email="mehmet@universite.edu.tr", full_name="Mehmet Kaya", role=UserRole.STUDENT_STAFF
        )
        cls.zeynep = User.objects.create_user(
            email="zeynep@universite.edu.tr", full_name="Zeynep Demir", role=UserRole.STUDENT_STAFF
        )
        cls.guvenlik = User.objects.create_user(
            email="guvenlik@universite.edu.tr", full_name="Güvenlik Birimi", role=UserRole.SECURITY
        )

    def setUp(self):
        from campuslost.flask_app import create_app

        # Yüklemeler geçici dizine yazılır; temizlik sırası: önce ayar kapanır, sonra dizin silinir.
        self._medya = TemporaryDirectory()
        self.addCleanup(self._medya.cleanup)
        ayar = override_settings(MEDIA_ROOT=self._medya.name)
        ayar.enable()
        self.addCleanup(ayar.disable)
        self.medya_kok = Path(self._medya.name)

        self.app = create_app({"TESTING": True, "SECRET_KEY": "pytest-only-key"})

    # -- istemci ve istek yardımcıları -----------------------------------------
    def giris(self, kullanici):
        """Oturumu kurulmuş yeni istemci (main'in test kalıbı: session_transaction)."""
        istemci = self.app.test_client()
        with istemci.session_transaction() as oturum:
            oturum["user_id"] = kullanici.pk
        istemci.get("/")  # uygulama CSRF belirtecini oturuma kendisi yazar (after_request)
        return istemci

    def token(self, istemci):
        """Oturumdaki CSRF belirteci (sayfalardaki gizli csrf_token alanıyla aynı değer)."""
        with istemci.session_transaction() as oturum:
            return oturum["csrf_token"]

    def post(self, istemci, yol, veri=None, *, belirtec=True, dosyali=False):
        """belirtec: True -> oturumdaki geçerli belirteç | str -> verilen değer | None -> alan hiç gönderilmez."""
        veri = dict(veri or {})
        if belirtec is True:
            veri["csrf_token"] = self.token(istemci)
        elif belirtec:
            veri["csrf_token"] = belirtec
        ek = {"content_type": "multipart/form-data"} if dosyali else {}
        return istemci.post(yol, data=veri, **ek)

    def islem(self, istemci, yol, mesaj, veri=None, *, hedef, dosyali=False):
        """POST -> 302 + yönlendirme hedefi; hedef sayfada TEK flash mesajı (mesaj) görünür. Hedef sayfa yanıtını döndürür."""
        yanit = self.post(istemci, yol, veri, dosyali=dosyali)
        self.assertEqual(yanit.status_code, 302, yanit.get_data(as_text=True)[:300])
        self.assertEqual(yanit.headers["Location"], hedef)
        sayfa = istemci.get(hedef)
        self.assertEqual(sayfa.status_code, 200)
        self.assertEqual(bildirimler(sayfa), [mesaj])
        return sayfa

    def yasak(self, istemci, yol, veri=None, *, parca, **ek):
        """POST -> 403 ve gövdede parca metni (500 değil)."""
        yanit = self.post(istemci, yol, veri, **ek)
        self.assertEqual(yanit.status_code, 403, yanit.get_data(as_text=True)[:300])
        self.assertIn(parca, metin(yanit))
        return yanit

    def home(self, istemci, yol="/home", *gizli):
        """/home'u açar (200) ve verilen gizli belirteçlerin (varsayılan: envanter gizli notu) sayfada geçmediğini doğrular."""
        yanit = istemci.get(yol)
        self.assertEqual(yanit.status_code, 200)
        for belirtec in gizli or (GIZLI_JETON,):
            self.assertNotIn(belirtec, yanit.get_data(as_text=True))
        return yanit

    # -- veri yardımcıları -------------------------------------------------------
    def envanter(self, **ek):
        degerler = {
            "recorded_by": self.guvenlik,
            "item_name": "Siyah cüzdan",
            "category": ItemCategory.CUZDAN_KART,
            "found_location": "Kantin",
            "found_date": timezone.localdate(),
            "storage_code": "R-12",
            "description": "Genel açıklama",
            "secret_details": GIZLI_NOT,
        }
        degerler.update(ek)
        return FoundItemInventory.objects.create(**degerler)

    def kayip(self, sahip=None, **ek):
        degerler = {
            "owner": sahip or self.ayse,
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
            "secret_note": GIZLI_NOT,
        }
        veri.update(ek)
        return veri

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

    def duzenleme_verisi(self, **ek):
        veri = {"title": "Güncel ad", "category": "Elektronik", "location": "Yemekhane", "description": "Güncel açıklama"}
        veri.update(ek)
        return veri

    def talep_ac(self, istemci, esya, kanit=KANIT_A):
        """Gerçek rota ile talep açar (flash tüketilir) ve oluşan ClaimRequest'i döndürür."""
        self.islem(istemci, "/items/%d/claim/" % esya.pk, MSG_TALEP, {"proof_text": kanit}, hedef="/home")
        with istemci.session_transaction() as oturum:
            kullanici_id = oturum["user_id"]
        return ClaimRequest.objects.get(item=esya, user_id=kullanici_id)

    def ozet(self, kayit):
        """Kaydın tüm somut alanlarının (updated_at dahil) anlık görüntüsü: 'hiçbir şey değişmedi' kanıtı."""
        kayit.refresh_from_db()
        return {alan.attname: getattr(kayit, alan.attname) for alan in kayit._meta.concrete_fields}

    def dosyalar(self):
        """Geçici MEDIA_ROOT altındaki dosya yolları (küme)."""
        return {p for p in self.medya_kok.rglob("*") if p.is_file()}


# ---------------------------------------------------------------------------
# Senaryo 1: talep -> /home durumu -> güvenlik görür -> onay
# ---------------------------------------------------------------------------
class TalepOnayAkisiTests(UcTanUcaTabani):
    def test_talep_olusur_ve_home_da_talep_gonderildi_durumu_gorunur(self):
        esya = self.envanter()
        ayse, mehmet = self.giris(self.ayse), self.giris(self.mehmet)

        # Talep öncesi: düğme var, durum metni yok
        kart = kartlar(self.home(ayse))["Siyah cüzdan"]
        self.assertIn("openClaimModal('%d'" % esya.pk, kart)
        self.assertNotIn("btn-claimed-done", kart)

        yanit = self.post(ayse, "/items/%d/claim/" % esya.pk, {"proof_text": "  %s  " % KANIT_A})
        self.assertEqual(yanit.status_code, 302)
        self.assertEqual(yanit.headers["Location"], "/home")

        talep = ClaimRequest.objects.get()
        self.assertEqual((talep.item_id, talep.user_id), (esya.pk, self.ayse.pk))
        self.assertEqual(talep.status, ClaimStatus.PENDING)
        self.assertEqual(talep.proof_text, KANIT_A)  # kenar boşlukları kırpılır
        esya.refresh_from_db()
        self.assertEqual(esya.status, InventoryStatus.UNDER_REVIEW)

        sayfa = self.home(ayse)
        self.assertEqual(bildirimler(sayfa), [MSG_TALEP])
        kart = kartlar(sayfa)["Siyah cüzdan"]
        self.assertIn("Sahiplik talebiniz: Beklemede", kart)
        self.assertIn("btn-claimed-done", kart)
        self.assertNotIn("openClaimModal('%d'" % esya.pk, kart)  # talep düğmesi yerinde durum metniyle değişti
        self.assertNotIn("btn-claim-mine", kart)
        self.assertIn("Talebiniz Güvenlik Birimi tarafından inceleniyor.", metin(sayfa))
        self.assertIn("Sahiplik Taleplerim", metin(sayfa))
        self.assertEqual(bildirimler(self.home(ayse)), [])  # flash bir kez gösterilir

        # Durum kullanıcıya özeldir: aynı eşya Mehmet için hâlâ talep düğmeli
        kart_mehmet = kartlar(self.home(mehmet))["Siyah cüzdan"]
        self.assertIn("openClaimModal('%d'" % esya.pk, kart_mehmet)
        self.assertNotIn("btn-claimed-done", kart_mehmet)

    def test_esya_detay_modalinda_kanit_formu_ve_data_claimed_durumu(self):
        esya = self.envanter()
        ayse, mehmet = self.giris(self.ayse), self.giris(self.mehmet)

        sayfa_oncesi = self.home(ayse)
        html_oncesi = metin(sayfa_oncesi)
        self.assertIn('id="detail-claim-section"', html_oncesi)
        self.assertIn('id="detail-claim-form"', html_oncesi)
        self.assertIn('id="detail-claim-proof-input"', html_oncesi)
        self.assertEqual(nitelik(kartlar(sayfa_oncesi)["Siyah cüzdan"], "claimed"), "false")

        self.talep_ac(ayse, esya, kanit=KANIT_A)

        sayfa_sonrasi = self.home(ayse)
        self.assertEqual(nitelik(kartlar(sayfa_sonrasi)["Siyah cüzdan"], "claimed"), "true")
        self.assertEqual(nitelik(kartlar(self.home(mehmet))["Siyah cüzdan"], "claimed"), "false")

    def test_guvenlik_admin_de_talebi_gorur(self):
        esya = self.envanter()
        talep = self.talep_ac(self.giris(self.ayse), esya)
        guvenlik = self.giris(self.guvenlik)

        yanit = guvenlik.get("/admin")
        self.assertEqual(yanit.status_code, 200)
        sayfa = metin(yanit)
        talepler = sayfa.split('<div class="claims-list-container">')[1]
        self.assertNotIn("Henüz sahiplik talebi bulunmuyor", talepler)
        self.assertIn("Siyah cüzdan", talepler)
        self.assertIn(KANIT_A, talepler)
        self.assertIn("Talep Eden: Ayşe Yılmaz", talepler)
        self.assertNotIn("ayse@universite.edu.tr", talepler)
        self.assertRegex(talepler, r'status-pill status-beklemede">\s*Beklemede\s*</span>')
        self.assertIn('action="/panel/claims/%d/approve/"' % talep.pk, sayfa)
        self.assertIn('action="/panel/claims/%d/reject/"' % talep.pk, sayfa)
        self.assertIn('<span class="badge-count">1</span>', sayfa)

    def test_onay_ve_fiziksel_teslimat_ayri_kaydedilir(self):
        esya = self.envanter()
        diger_esya = self.envanter(item_name="Gri şemsiye")  # onaydan etkilenmemeli
        ayse, mehmet, guvenlik = self.giris(self.ayse), self.giris(self.mehmet), self.giris(self.guvenlik)
        talep_ayse = self.talep_ac(ayse, esya, KANIT_A)
        talep_mehmet = self.talep_ac(mehmet, esya, KANIT_B)
        talep_diger = self.talep_ac(mehmet, diger_esya, KANIT_B)

        admin = metin(guvenlik.get("/admin"))
        self.assertIn(KANIT_A, admin)
        self.assertIn(KANIT_B, admin)
        self.assertIn('<span class="badge-count">3</span>', admin)

        sayfa = self.islem(guvenlik, "/panel/claims/%d/approve/" % talep_ayse.pk, MSG_ONAY, hedef="/admin")

        for kayit in (talep_ayse, talep_mehmet, talep_diger, esya, diger_esya):
            kayit.refresh_from_db()
        self.assertEqual(talep_ayse.status, ClaimStatus.APPROVED)
        self.assertEqual(talep_mehmet.status, ClaimStatus.REJECTED)  # aynı eşyanın diğer bekleyen talebi
        self.assertEqual(talep_diger.status, ClaimStatus.PENDING)  # başka eşyanın talebi
        self.assertEqual(esya.status, InventoryStatus.UNDER_REVIEW)
        self.assertIsNone(esya.delivered_at)
        self.assertEqual(diger_esya.status, InventoryStatus.UNDER_REVIEW)

        # Onay envanteri doğrudan teslim edilmiş yapmaz; teslimat ayrı adımla yapılır.
        metni = metin(sayfa)
        self.assertEqual(nitelik(kartlar(sayfa, "hepsi")["Siyah cüzdan"], "status"), "İnceleniyor")
        self.assertIn("İşlem tamamlandı (Reddedildi)", metni)
        self.assertIn('<span class="badge-count">1</span>', metni)
        self.assertIn('action="/panel/claims/%d/approve/"' % talep_diger.pk, metni)  # yalnızca bekleyen kaldı
        self.assertNotIn('action="/panel/claims/%d/approve/"' % talep_ayse.pk, metni)
        self.assertIn('action="/panel/claims/%d/deliver/"' % talep_ayse.pk, metni)
        ayse_talepleri = metin(self.home(ayse)).split('id="section-myclaims"')[1].split('id="section-report"')[0]
        self.assertIn("Onaylandı", ayse_talepleri)
        self.assertIn("Güvenlikten teslim alabilirsiniz.", ayse_talepleri)
        mehmet_talepleri = metin(self.home(mehmet)).split('id="section-myclaims"')[1].split('id="section-report"')[0]
        self.assertIn("Reddedildi", mehmet_talepleri)
        self.assertIn(
            "Bu eşya için başka bir kullanıcının sahiplik talebi güvenlik görevlisi "
            "tarafından onaylanmıştır. Aynı eşya için birden fazla sahiplik talebi "
            "kabul edilemediğinden talebiniz reddedilmiştir.",
            mehmet_talepleri,
        )

    def test_onayli_kisiye_teslimat_sonrasi_arsive_alinir(self):
        esya = self.envanter(item_name="Arşivlenecek Saat")
        ayse, guvenlik = self.giris(self.ayse), self.giris(self.guvenlik)
        talep = self.talep_ac(ayse, esya, KANIT_A)

        # Onay sonrası teslimat düğmesi görünür
        self.islem(guvenlik, "/panel/claims/%d/approve/" % talep.pk, MSG_ONAY, hedef="/admin")

        # Teslimat sonrası eşya 'Teslim Edildi' olur, kullanıcı kataloğundan arşive çekilir
        sayfa = self.islem(
            guvenlik,
            "/panel/claims/%d/deliver/" % talep.pk,
            "Eşya onaylı kişiye teslim edildi ve arşive alındı.",
            hedef="/admin",
        )
        esya.refresh_from_db()
        self.assertEqual(esya.status, InventoryStatus.DELIVERED)
        self.assertIsNotNone(esya.delivered_at)

        # Öğrenci kataloğunda artık görünmez (arşivlendi)
        self.assertNotIn("Arşivlenecek Saat", kartlar(self.home(ayse)))

        # Admin panelinde Arşiv bölümünde ve talepte teslim edilmiş olarak görünür
        admin_metni = metin(sayfa)
        self.assertIn("✓ Teslim Edildi (Arşivde)", admin_metni)
        arsiv_bolumu = admin_metni.split('id="section-archive"')[1].split('id="section-stats"')[0]
        self.assertIn("Arşivlenecek Saat", arsiv_bolumu)


# ---------------------------------------------------------------------------
# Senaryo 2: reddetme
# ---------------------------------------------------------------------------
class TalepRedAkisiTests(UcTanUcaTabani):
    def test_ret_talebi_reddeder_envantere_ve_diger_talebe_dokunmaz(self):
        esya = self.envanter(status=InventoryStatus.UNDER_REVIEW)
        ayse, mehmet, guvenlik = self.giris(self.ayse), self.giris(self.mehmet), self.giris(self.guvenlik)
        talep_ayse = self.talep_ac(ayse, esya, KANIT_A)
        talep_mehmet = self.talep_ac(mehmet, esya, KANIT_B)
        esya_oncesi = self.ozet(esya)

        sayfa = self.islem(guvenlik, "/panel/claims/%d/reject/" % talep_ayse.pk, MSG_RED, hedef="/admin")

        for kayit in (talep_ayse, talep_mehmet):
            kayit.refresh_from_db()
        self.assertEqual(talep_ayse.status, ClaimStatus.REJECTED)
        self.assertEqual(talep_mehmet.status, ClaimStatus.PENDING)
        self.assertEqual(self.ozet(esya), esya_oncesi)  # durum ve updated_at dahil hiçbir alan değişmedi
        self.assertEqual(esya.status, InventoryStatus.UNDER_REVIEW)

        metni = metin(sayfa)
        self.assertIn("İşlem tamamlandı (Reddedildi)", metni)
        self.assertIn('action="/panel/claims/%d/approve/"' % talep_mehmet.pk, metni)
        self.assertIn('<span class="badge-count">1</span>', metni)
        self.assertEqual(nitelik(kartlar(sayfa, "hepsi")["Siyah cüzdan"], "status"), "İnceleniyor")

    def test_reddedilen_talepte_esya_katalogda_kalir_ve_kullanici_tekrar_talep_acamaz(self):
        esya = self.envanter()
        ayse, guvenlik = self.giris(self.ayse), self.giris(self.guvenlik)
        talep = self.talep_ac(ayse, esya)
        self.islem(guvenlik, "/panel/claims/%d/reject/" % talep.pk, MSG_RED, hedef="/admin")

        # Eşya kataloğa döner; kullanıcı sonuç durumunu ve ret bilgisini görebilir.
        kart = kartlar(self.home(ayse))["Siyah cüzdan"]
        self.assertIn("btn-claimed-done", kart)
        self.assertIn("Sahiplik talebiniz: Reddedildi", kart)
        ayse_talepleri = metin(self.home(ayse)).split('id="section-myclaims"')[1].split('id="section-report"')[0]
        self.assertIn("Güvenlik Birimi gerekçe belirtmemiş.", ayse_talepleri)
        esya.refresh_from_db()
        self.assertEqual(esya.status, InventoryStatus.PENDING)

        # Aynı kullanıcı yeniden talep açamaz (kullanıcı+eşya başına tek talep)
        self.islem(ayse, "/items/%d/claim/" % esya.pk, ERR_MUKERRER, {"proof_text": KANIT_B}, hedef="/home")
        self.assertEqual(ClaimRequest.objects.count(), 1)
        talep.refresh_from_db()
        self.assertEqual((talep.status, talep.proof_text), (ClaimStatus.REJECTED, KANIT_A))

    def test_gerekceli_ret_ve_inceleme_modali(self):
        esya = self.envanter()
        ayse, guvenlik = self.giris(self.ayse), self.giris(self.guvenlik)
        talep = self.talep_ac(ayse, esya, KANIT_A)

        sayfa_oncesi = metin(guvenlik.get("/admin"))
        self.assertIn('id="claim-review-modal"', sayfa_oncesi)
        self.assertIn("openClaimReviewModal", sayfa_oncesi)

        gerekce = "Belirtilen ayırt edici özellik envanter kaydıyla eşleşmiyor."
        sayfa_sonrasi = self.islem(
            guvenlik,
            "/panel/claims/%d/reject/" % talep.pk,
            MSG_RED,
            {"rejection_reason": "  %s  " % gerekce},
            hedef="/admin",
        )
        talep.refresh_from_db()
        self.assertEqual(talep.status, ClaimStatus.REJECTED)
        self.assertEqual(talep.rejection_reason, gerekce)
        self.assertEqual(talep.decided_by_id, self.guvenlik.pk)
        self.assertIsNotNone(talep.decided_at)

        metni = metin(sayfa_sonrasi)
        self.assertIn("Ret Gerekçesi:", metni)
        self.assertIn(gerekce, metni)
        ayse_talepleri = metin(self.home(ayse)).split('id="section-myclaims"')[1].split('id="section-report"')[0]
        self.assertIn(gerekce, ayse_talepleri)


# ---------------------------------------------------------------------------
# Senaryo 3: hata yolları (500 yok; flash veya 403)
# ---------------------------------------------------------------------------
class HataYollariTests(UcTanUcaTabani):
    def test_kisa_kanit_flash_verir_talep_olusmaz(self):
        esya = self.envanter()
        ayse = self.giris(self.ayse)
        for ad, kanit in (("bos", ""), ("bosluk", " " * 30), ("19 karakter", "x" * 19), ("kenar boşluklu", " " * 5 + "y" * 19 + " " * 5)):
            with self.subTest(durum=ad):
                self.islem(ayse, "/items/%d/claim/" % esya.pk, ERR_KISA, {"proof_text": kanit}, hedef="/home")
        self.islem(ayse, "/items/%d/claim/" % esya.pk, ERR_UZUN, {"proof_text": "z" * 141}, hedef="/home")
        self.assertEqual(ClaimRequest.objects.count(), 0)
        # 20 karakter sınırdır ve kabul edilir
        self.islem(ayse, "/items/%d/claim/" % esya.pk, MSG_TALEP, {"proof_text": "y" * 20}, hedef="/home")
        self.assertEqual(ClaimRequest.objects.count(), 1)

    def test_ayni_kullanicinin_ikinci_talebi_flash_verir_ilk_talep_degismez(self):
        esya = self.envanter()
        ayse = self.giris(self.ayse)
        ilk = self.talep_ac(ayse, esya, KANIT_A)
        self.islem(ayse, "/items/%d/claim/" % esya.pk, ERR_MUKERRER, {"proof_text": KANIT_B}, hedef="/home")
        self.assertEqual(ClaimRequest.objects.count(), 1)
        ilk.refresh_from_db()
        self.assertEqual((ilk.status, ilk.proof_text), (ClaimStatus.PENDING, KANIT_A))
        # Başka kullanıcı aynı eşyaya talep açabilir
        self.talep_ac(self.giris(self.mehmet), esya, KANIT_B)
        self.assertEqual(ClaimRequest.objects.filter(item=esya).count(), 2)

    def test_teslim_edilmis_esyaya_talep_acilamaz(self):
        esya = self.envanter(status=InventoryStatus.DELIVERED)
        self.islem(self.giris(self.ayse), "/items/%d/claim/" % esya.pk, ERR_TESLIM, {"proof_text": KANIT_A}, hedef="/home")
        self.assertEqual(ClaimRequest.objects.count(), 0)

    def test_guvenlik_gorevlisi_talep_acamaz(self):
        esya = self.envanter()
        self.yasak(self.giris(self.guvenlik), "/items/%d/claim/" % esya.pk, {"proof_text": KANIT_A}, parca=ERR_ROL_OGRENCI)
        self.assertEqual(ClaimRequest.objects.count(), 0)

    def test_ogrenci_talebi_onaylayamaz_reddedemez(self):
        esya = self.envanter()
        talep = self.talep_ac(self.giris(self.mehmet), esya, KANIT_B)
        ayse = self.giris(self.ayse)
        oncesi = (self.ozet(esya), self.ozet(talep))
        for islem in ("approve", "reject"):
            with self.subTest(islem=islem):
                self.yasak(ayse, "/panel/claims/%d/%s/" % (talep.pk, islem), parca=ERR_ROL_GUVENLIK)
        self.assertEqual((self.ozet(esya), self.ozet(talep)), oncesi)
        self.assertEqual(talep.status, ClaimStatus.PENDING)

    def test_ogrenci_envanteri_duzenleyemez_silemez_ekleyemez(self):
        esya = self.envanter()
        ayse = self.giris(self.ayse)
        oncesi = self.ozet(esya)
        self.yasak(ayse, "/panel/items/%d/delete/" % esya.pk, parca=ERR_ROL_GUVENLIK)
        self.yasak(
            ayse, "/panel/items/%d/edit/" % esya.pk,
            {"title": "Ele geçirildi", "category": "Giyim", "status": "Teslim Edildi", "location": "X", "secret_note": "y"},
            parca=ERR_ROL_GUVENLIK,
        )
        self.yasak(ayse, "/panel/items/add/", self.ekleme_verisi(), parca=ERR_ROL_GUVENLIK)
        self.assertEqual(self.ozet(esya), oncesi)
        self.assertEqual(FoundItemInventory.objects.count(), 1)

    def test_csrfsiz_ve_yanlis_belirtecli_post_403_verir_hicbir_sey_degismez(self):
        esya = self.envanter()
        talep = self.talep_ac(self.giris(self.mehmet), esya, KANIT_B)
        ilan = self.kayip()
        ayse, guvenlik = self.giris(self.ayse), self.giris(self.guvenlik)
        oncesi = (self.ozet(esya), self.ozet(talep), self.ozet(ilan))

        istekler = (
            (ayse, "/items/%d/claim/" % esya.pk, {"proof_text": KANIT_A}),
            (ayse, "/items/%d/found/" % ilan.pk, {}),
            (ayse, "/my-items/create/", self.rapor()),
            (ayse, "/my-items/%d/edit/" % ilan.pk, self.duzenleme_verisi()),
            (ayse, "/my-items/%d/delete/" % ilan.pk, {}),
            (guvenlik, "/panel/claims/%d/approve/" % talep.pk, {}),
            (guvenlik, "/panel/claims/%d/reject/" % talep.pk, {}),
            (guvenlik, "/panel/items/%d/delete/" % esya.pk, {}),
            (guvenlik, "/panel/items/%d/edit/" % esya.pk,
             {"title": "Yeni", "category": "Giyim", "status": "Teslim Edildi", "location": "X", "secret_note": "y"}),
            (guvenlik, "/panel/items/add/", self.ekleme_verisi()),
        )
        for istemci, yol, veri in istekler:
            for ad, belirtec in (("belirteçsiz", None), ("yanlış belirteç", "sahte-belirtec")):
                with self.subTest(yol=yol, durum=ad):
                    self.yasak(istemci, yol, veri, parca=ERR_CSRF, belirtec=belirtec)

        self.assertEqual((self.ozet(esya), self.ozet(talep), self.ozet(ilan)), oncesi)
        self.assertEqual(ClaimRequest.objects.count(), 1)
        self.assertEqual(FoundItemInventory.objects.count(), 1)
        self.assertEqual(LostItemListing.objects.count(), 1)
        self.assertEqual(LostItemFinder.objects.count(), 0)

    def test_sayfadaki_gizli_alanin_belirteci_kabul_edilir(self):
        """Tarayıcının yaptığı gibi: sayfa -> gizli csrf_token alanı -> POST."""
        esya = self.envanter()
        ayse, guvenlik = self.giris(self.ayse), self.giris(self.guvenlik)

        alan = CSRF_RE.search(ayse.get("/home").get_data(as_text=True))
        self.assertIsNotNone(alan)
        self.assertEqual(alan.group(1), self.token(ayse))  # gizli alan = oturum belirteci
        yanit = ayse.post("/items/%d/claim/" % esya.pk, data={"csrf_token": alan.group(1), "proof_text": KANIT_A})
        self.assertEqual((yanit.status_code, yanit.headers["Location"]), (302, "/home"))
        talep = ClaimRequest.objects.get()

        alan = CSRF_RE.search(guvenlik.get("/admin").get_data(as_text=True))
        self.assertIsNotNone(alan)
        yanit = guvenlik.post("/panel/claims/%d/approve/" % talep.pk, data={"csrf_token": alan.group(1)})
        self.assertEqual((yanit.status_code, yanit.headers["Location"]), (302, "/admin"))
        talep.refresh_from_db()
        self.assertEqual(talep.status, ClaimStatus.APPROVED)

    def test_kayit_olmayan_idler_flash_verir_500_yok(self):
        ayse, guvenlik = self.giris(self.ayse), self.giris(self.guvenlik)
        duzenleme_envanter = {"title": "Yeni", "category": "Giyim", "status": "İnceleniyor", "location": "Kantin", "secret_note": "n"}
        durumlar = (
            (ayse, "/items/%d/claim/" % YOK_ID, {"proof_text": KANIT_A}, "/home", ERR_ESYA_YOK),
            (ayse, "/items/%d/found/" % YOK_ID, {}, "/home", ERR_ILAN_YOK),
            (ayse, "/my-items/%d/edit/" % YOK_ID, self.duzenleme_verisi(), "/home", ERR_ILAN_YOK),
            (ayse, "/my-items/%d/delete/" % YOK_ID, {}, "/home", ERR_ILAN_YOK),
            (guvenlik, "/panel/claims/%d/approve/" % YOK_ID, {}, "/admin", ERR_TALEP_YOK),
            (guvenlik, "/panel/claims/%d/reject/" % YOK_ID, {}, "/admin", ERR_TALEP_YOK),
            (guvenlik, "/panel/items/%d/edit/" % YOK_ID, duzenleme_envanter, "/admin", ERR_ESYA_YOK),
            (guvenlik, "/panel/items/%d/delete/" % YOK_ID, {}, "/admin", ERR_ESYA_YOK),
        )
        for istemci, yol, veri, hedef, mesaj in durumlar:
            with self.subTest(yol=yol):
                self.islem(istemci, yol, mesaj, veri, hedef=hedef)
        for model in (ClaimRequest, FoundItemInventory, LostItemListing, LostItemFinder, LostItemImage):
            self.assertEqual(model.objects.count(), 0, model.__name__)

    def test_islenmis_talep_tekrar_onaylanamaz_reddedilemez(self):
        esya = self.envanter()
        talep_ayse = self.talep_ac(self.giris(self.ayse), esya, KANIT_A)
        talep_mehmet = self.talep_ac(self.giris(self.mehmet), esya, KANIT_B)
        guvenlik = self.giris(self.guvenlik)
        self.islem(guvenlik, "/panel/claims/%d/approve/" % talep_ayse.pk, MSG_ONAY, hedef="/admin")
        sonrasi = (self.ozet(esya), self.ozet(talep_ayse), self.ozet(talep_mehmet))

        # Onaylanmış talep tekrar onaylanamaz/reddedilemez; otomatik reddedilen talep de onaylanamaz
        self.islem(guvenlik, "/panel/claims/%d/approve/" % talep_ayse.pk, ERR_ONAY_DURUM, hedef="/admin")
        self.islem(guvenlik, "/panel/claims/%d/reject/" % talep_ayse.pk, ERR_RED_DURUM, hedef="/admin")
        self.islem(guvenlik, "/panel/claims/%d/approve/" % talep_mehmet.pk, ERR_ONAY_DURUM, hedef="/admin")
        self.islem(guvenlik, "/panel/claims/%d/reject/" % talep_mehmet.pk, ERR_RED_DURUM, hedef="/admin")
        self.assertEqual((self.ozet(esya), self.ozet(talep_ayse), self.ozet(talep_mehmet)), sonrasi)
        self.assertEqual(esya.status, InventoryStatus.UNDER_REVIEW)
        self.assertIsNone(esya.delivered_at)

    def test_anonim_kullanici_islem_yapamaz(self):
        esya = self.envanter()
        anonim = self.app.test_client()
        yanit = anonim.post("/items/%d/claim/" % esya.pk, data={"proof_text": KANIT_A})
        self.assertEqual((yanit.status_code, yanit.headers["Location"]), (302, "/"))
        self.assertEqual(ClaimRequest.objects.count(), 0)


# ---------------------------------------------------------------------------
# Senaryo 4: fotoğraflı kayıp ilanı yaşam döngüsü
# ---------------------------------------------------------------------------
class KayipIlaniYasamDongusuTests(UcTanUcaTabani):
    def fotografli_ilan(self, istemci, adet=1):
        """Gerçek rota ile fotoğraflı ilan oluşturur; oluşan LostItemListing'i döndürür."""
        gorseller = [dosya("canta%d.png" % i, ("blue", "red", "green", "yellow", "white")[i]) for i in range(adet)]
        self.islem(
            istemci, "/my-items/create/", MSG_ILAN_OLUSTU,
            self.rapor(images=gorseller if adet > 1 else gorseller[0]), hedef="/home", dosyali=True,
        )
        return LostItemListing.objects.latest("id")

    def test_fotografli_ilan_olusturulur_kayitlar_ve_dosyalar_yazilir(self):
        ayse = self.giris(self.ayse)
        ilan = self.fotografli_ilan(ayse)

        self.assertEqual(ilan.owner, self.ayse)
        self.assertEqual(ilan.item_name, "Lacivert sırt çantası")
        self.assertEqual(ilan.category, ItemCategory.CANTA_GIYIM)
        self.assertEqual(ilan.status, LostListingStatus.ACTIVE)
        gorseller = list(ilan.images.all())
        self.assertEqual(len(gorseller), 1)
        for gorsel in gorseller:
            self.assertTrue(gorsel.image.name.startswith("lost_items/"))
            self.assertTrue(Path(gorsel.image.path).is_file())
            self.assertTrue(Path(gorsel.image.path).is_relative_to(self.medya_kok))
        self.assertEqual(len(self.dosyalar()), 1)

        # Kendi ilanı akıştan gizlidir; fotoğraf Kayıp Eşyalarım kartında gösterilir.
        sayfa = self.home(ayse)
        adresler = ",".join(g.image.url for g in gorseller)
        self.assertNotIn("Lacivert sırt çantası", kartlar(sayfa, "explore"))
        kart = kartlar(sayfa, "myitems")["Lacivert sırt çantası"]
        self.assertEqual(nitelik(kart, "images"), adresler)
        self.assertIn('src="%s"' % gorseller[0].image.url, kart)
        self.assertEqual(ayse.get(gorseller[0].image.url).status_code, 200)

    def test_ilan_olusturma_birden_fazla_fotografi_reddeder(self):
        ayse = self.giris(self.ayse)
        yanit = self.post(
            ayse,
            "/my-items/create/",
            self.rapor(images=[dosya("bir.png"), dosya("iki.png", "red")]),
            dosyali=True,
        )
        self.assertEqual((yanit.status_code, yanit.headers["Location"]), (302, "/home"))
        self.assertEqual(
            bildirimler(ayse.get("/home")),
            ["Yalnızca bir fotoğraf yükleyebilirsiniz."],
        )
        self.assertEqual(LostItemListing.objects.count(), 0)
        self.assertEqual(self.dosyalar(), set())

    def test_admin_kullanici_kayip_ilani_fotografini_gosterir(self):
        ilan = self.fotografli_ilan(self.giris(self.ayse))
        gorsel = ilan.images.get()
        sayfa = self.home(self.giris(self.guvenlik), "/admin")
        self.assertIn('src="%s"' % gorsel.image.url, sayfa.get_data(as_text=True))

    def test_sahip_ilani_yeni_fotografla_duzenler(self):
        ayse = self.giris(self.ayse)
        ilan = self.fotografli_ilan(ayse)
        eski = ilan.images.get()
        lost_date = ilan.lost_date

        with self.captureOnCommitCallbacks(execute=True):
            sayfa = self.islem(
                ayse, "/my-items/%d/edit/" % ilan.pk, MSG_ILAN_GUNCEL,
                self.duzenleme_verisi(new_images=dosya("yeni.png", "red")), hedef="/home", dosyali=True,
            )
        ilan.refresh_from_db()
        self.assertEqual(ilan.item_name, "Güncel ad")
        self.assertEqual(ilan.category, ItemCategory.ELEKTRONIK)  # şablon "Elektronik" -> ana kategori
        self.assertEqual(ilan.estimated_location, "Yemekhane")
        self.assertEqual(ilan.description, "Güncel açıklama")
        self.assertEqual(ilan.lost_date, lost_date)  # düzenlemeyle değişmeyen alanlar
        self.assertEqual(ilan.status, LostListingStatus.ACTIVE)
        self.assertEqual(ilan.owner, self.ayse)

        gorseller = list(ilan.images.all())
        self.assertEqual(len(gorseller), 1)
        self.assertNotEqual(gorseller[0].pk, eski.pk)
        self.assertEqual(len(self.dosyalar()), 1)
        kart = kartlar(sayfa, "myitems")["Güncel ad"]
        self.assertEqual(nitelik(kart, "images"), ",".join(g.image.url for g in gorseller))
        self.assertNotIn("Lacivert sırt çantası", kartlar(sayfa, "myitems"))

    def test_sahip_ilan_fotografini_duzenleme_ekranindan_siler(self):
        ayse = self.giris(self.ayse)
        ilan = self.fotografli_ilan(ayse)
        gorsel = ilan.images.get()

        with self.captureOnCommitCallbacks(execute=True):
            sayfa = self.islem(
                ayse,
                "/my-items/%d/edit/" % ilan.pk,
                MSG_ILAN_GUNCEL,
                self.duzenleme_verisi(remove_image="1"),
                hedef="/home",
            )

        self.assertEqual(ilan.images.count(), 0)
        self.assertFalse(Path(gorsel.image.path).exists())
        self.assertEqual(nitelik(kartlar(sayfa, "myitems")["Güncel ad"], "images"), "")

    def test_baska_ogrenci_ilani_duzenleyemez_ve_silemez(self):
        ayse, mehmet = self.giris(self.ayse), self.giris(self.mehmet)
        ilan = self.fotografli_ilan(ayse)
        oncesi = self.ozet(ilan)
        gorseller = [(g.pk, g.image.name) for g in ilan.images.all()]
        dosyalar_oncesi = self.dosyalar()

        # Düzenleme (yeni fotoğraf dahil): kayıt yokmuş gibi aynı mesaj; hiçbir şey yazılmaz
        self.islem(
            mehmet, "/my-items/%d/edit/" % ilan.pk, ERR_ILAN_YOK,
            self.duzenleme_verisi(
                title="Ele geçirildi",
                new_images=dosya("kotu.png", "black"),
                remove_image="1",
            ), hedef="/home", dosyali=True,
        )
        # Silme
        self.islem(mehmet, "/my-items/%d/delete/" % ilan.pk, ERR_ILAN_YOK, hedef="/home")

        self.assertEqual(self.ozet(ilan), oncesi)
        self.assertEqual([(g.pk, g.image.name) for g in ilan.images.all()], gorseller)
        self.assertEqual(self.dosyalar(), dosyalar_oncesi)
        self.assertEqual(LostItemListing.objects.count(), 1)

        # Varlık sızmaz: olmayan kayıtla aynı mesaj ve aynı yönlendirme
        self.islem(mehmet, "/my-items/%d/delete/" % YOK_ID, ERR_ILAN_YOK, hedef="/home")
        # Başkasının ilanı keşifte görünür, ancak yalnızca sahibi kendi ilanlarım listesinde görür.
        mehmet_anasayfa = self.home(mehmet, "/home?post_type=lost")
        mehmet_sayfasi = mehmet_anasayfa.get_data(as_text=True)
        self.assertIn("Lacivert sırt çantası", mehmet_sayfasi)
        self.assertNotIn("Lacivert sırt çantası", kartlar(mehmet_anasayfa, "myitems"))
        self.assertIn("Lacivert sırt çantası", kartlar(self.home(ayse), "myitems"))

    def test_guvenlik_ogrenci_ilanini_duzenleyemez_silemez(self):
        ilan = self.fotografli_ilan(self.giris(self.ayse))
        oncesi = self.ozet(ilan)
        guvenlik = self.giris(self.guvenlik)
        self.yasak(guvenlik, "/my-items/%d/delete/" % ilan.pk, parca=ERR_ROL_OGRENCI)
        self.yasak(guvenlik, "/my-items/%d/edit/" % ilan.pk, self.duzenleme_verisi(), parca=ERR_ROL_OGRENCI)
        self.assertEqual(self.ozet(ilan), oncesi)
        self.assertEqual(ilan.images.count(), 1)

    def test_sahip_siler_fotograf_kayitlari_ve_dosyalari_da_gider(self):
        ayse = self.giris(self.ayse)
        ilan = self.fotografli_ilan(ayse)
        ilan_id = ilan.pk
        adresler = [g.image.url for g in ilan.images.all()]
        self.assertEqual(len(self.dosyalar()), 1)

        with self.captureOnCommitCallbacks(execute=True):  # dosya silme işlem onaylanınca çalışır
            sayfa = self.islem(ayse, "/my-items/%d/delete/" % ilan_id, MSG_ILAN_SILINDI, hedef="/home")

        self.assertFalse(LostItemListing.objects.filter(pk=ilan_id).exists())
        self.assertEqual(LostItemImage.objects.count(), 0)
        self.assertEqual(self.dosyalar(), set())
        self.assertIn("Henüz oluşturduğunuz bir kayıp eşya ilanı yok", metin(sayfa))
        self.assertEqual(kartlar(sayfa, "hepsi"), {})
        self.assertEqual(ayse.get(adresler[0]).status_code, 404)

    def test_gecersiz_fotograf_ilan_kalir_uyari_gosterilir(self):
        ayse = self.giris(self.ayse)
        yanit = self.post(ayse, "/my-items/create/", self.rapor(images=(BytesIO(b"gorsel degil"), "sahte.png")), dosyali=True)
        self.assertEqual((yanit.status_code, yanit.headers["Location"]), (302, "/home"))
        mesajlar = bildirimler(ayse.get("/home"))
        self.assertEqual(len(mesajlar), 1)
        self.assertTrue(mesajlar[0].startswith("İlan oluşturuldu ancak fotoğraflar kaydedilemedi:"), mesajlar[0])
        self.assertIn("geçerli bir görsel olarak doğrulanamadı", mesajlar[0])
        ilan = LostItemListing.objects.get()  # ilan oluşturuldu, fotoğraf yok
        self.assertEqual(ilan.images.count(), 0)
        self.assertEqual(self.dosyalar(), set())

    def test_fotograf_siniri_asilirsa_duzenleme_hicbir_sey_degistirmez(self):
        ayse = self.giris(self.ayse)
        ilan = self.fotografli_ilan(ayse)
        oncesi = self.ozet(ilan)
        dosyalar_oncesi = self.dosyalar()

        yeniler = [dosya("fazla%d.png" % i) for i in range(2)]
        self.islem(
            ayse, "/my-items/%d/edit/" % ilan.pk,
            "Yalnızca bir fotoğraf yükleyebilirsiniz.",
            self.duzenleme_verisi(new_images=yeniler), hedef="/home", dosyali=True,
        )
        self.assertEqual(self.ozet(ilan), oncesi)  # alan güncellemesi de yapılmadı (atomik)
        self.assertEqual(ilan.images.count(), 1)
        self.assertEqual(self.dosyalar(), dosyalar_oncesi)

    def test_ilan_alanlari_gecersizse_ilan_olusmaz_veya_degismez(self):
        ayse = self.giris(self.ayse)
        yarin = (timezone.localdate() + timedelta(days=1)).isoformat()
        for ad, veri, parca in (
            ("bos baslik", self.rapor(title=""), "Eşya adı alanı zorunludur."),
            ("gelecek tarih", self.rapor(lost_date=yarin), "bugünden ileri olamaz"),
            ("kötü kategori", self.rapor(category="Yok"), "Geçerli bir kategori seçiniz."),
        ):
            with self.subTest(durum=ad):
                self.post(ayse, "/my-items/create/", veri)
                self.assertIn(parca, " ".join(bildirimler(ayse.get("/home"))))
        self.assertEqual(LostItemListing.objects.count(), 0)

        ilan = self.fotografli_ilan(ayse)
        oncesi = self.ozet(ilan)
        self.post(ayse, "/my-items/%d/edit/" % ilan.pk, self.duzenleme_verisi(title="", description=""))
        self.assertIn("Eşya adı alanı zorunludur.", " ".join(bildirimler(ayse.get("/home"))))
        self.assertEqual(self.ozet(ilan), oncesi)


# ---------------------------------------------------------------------------
# Senaryo 5: "Bu ilanı ben buldum" (found_item rotası)
# ---------------------------------------------------------------------------
class BulunduBildirimiTests(UcTanUcaTabani):
    def test_bildirim_ilani_bulundu_yapar_ve_sahibin_home_unda_bulan_gorunur(self):
        ilan = self.kayip(sahip=self.ayse)
        ayse, mehmet = self.giris(self.ayse), self.giris(self.mehmet)

        # Bildirim öncesi: bulan yok, rozet yok
        sayfa = self.home(ayse)
        self.assertNotIn("found-notification-box", kartlar(sayfa, "myitems")["Mavi çanta"])
        self.assertNotIn('<span class="found-badge-nav">', sayfa.get_data(as_text=True))

        self.islem(mehmet, "/items/%d/found/" % ilan.pk, MSG_BULUNDU, hedef="/home")

        ilan.refresh_from_db()
        self.assertEqual(ilan.status, LostListingStatus.FOUND)
        bildirim = LostItemFinder.objects.get()
        self.assertEqual((bildirim.listing_id, bildirim.finder_id), (ilan.pk, self.mehmet.pk))

        sayfa = self.home(ayse)
        kart = kartlar(sayfa, "myitems")["Mavi çanta"]
        self.assertIn("Bu eşyanız bulunmuştur.", kart)
        self.assertIn("Güvenlik ile iletişime geçin.", kart)
        self.assertNotIn("Mehmet Kaya", kart)
        self.assertIn("status-bulundu", kart)
        self.assertIn('<span class="found-badge-nav">1</span>', sayfa.get_data(as_text=True))
        self.assertNotIn("Mavi çanta", kartlar(sayfa))
        self.assertEqual(bildirimler(sayfa), [])

    def test_bulan_adi_yoksa_e_posta_gorunur(self):
        adsiz = User.objects.create_user(email="adsiz.bulan@universite.edu.tr", full_name="", role=UserRole.STUDENT_STAFF)
        ilan = self.kayip(sahip=self.ayse)
        self.islem(self.giris(adsiz), "/items/%d/found/" % ilan.pk, MSG_BULUNDU, hedef="/home")
        kart = kartlar(self.home(self.giris(self.ayse)), "myitems")["Mavi çanta"]
        self.assertIn("Bu eşyanız bulunmuştur.", kart)
        self.assertIn("Güvenlik ile iletişime geçin.", kart)
        self.assertNotIn("adsiz.bulan@universite.edu.tr", kart)

    def test_kendi_ilani_icin_bulundu_bildirimi_hata_verir(self):
        ilan = self.kayip(sahip=self.ayse)
        ayse = self.giris(self.ayse)
        oncesi = self.ozet(ilan)
        self.islem(ayse, "/items/%d/found/" % ilan.pk, ERR_KENDI_ILAN, hedef="/home")
        self.assertEqual(self.ozet(ilan), oncesi)
        self.assertEqual(ilan.status, LostListingStatus.ACTIVE)
        self.assertEqual(LostItemFinder.objects.count(), 0)

    def test_ikinci_bildirim_hata_verir_ilk_bulan_degismez(self):
        ilan = self.kayip(sahip=self.ayse)
        mehmet, zeynep = self.giris(self.mehmet), self.giris(self.zeynep)
        self.islem(mehmet, "/items/%d/found/" % ilan.pk, MSG_BULUNDU, hedef="/home")
        sonrasi = self.ozet(ilan)

        # Aynı kişi ve başka kişi: ilan zaten "Bulundu"
        self.islem(mehmet, "/items/%d/found/" % ilan.pk, ERR_BULUNDU_ZATEN, hedef="/home")
        self.islem(zeynep, "/items/%d/found/" % ilan.pk, ERR_BULUNDU_ZATEN, hedef="/home")

        self.assertEqual(self.ozet(ilan), sonrasi)
        self.assertEqual(LostItemFinder.objects.get().finder_id, self.mehmet.pk)
        kart = kartlar(self.home(self.giris(self.ayse)), "myitems")["Mavi çanta"]
        self.assertIn("Bu eşyanız bulunmuştur.", kart)
        self.assertNotIn("Mehmet Kaya", kart)
        self.assertNotIn("Zeynep Demir", kart)

    def test_guvenlik_gorevlisi_bulundu_bildirimi_yapamaz(self):
        ilan = self.kayip(sahip=self.ayse)
        oncesi = self.ozet(ilan)
        self.yasak(self.giris(self.guvenlik), "/items/%d/found/" % ilan.pk, parca=ERR_ROL_OGRENCI)
        self.assertEqual(self.ozet(ilan), oncesi)
        self.assertEqual(LostItemFinder.objects.count(), 0)

    def test_bulundu_ilani_silinince_bulan_kaydi_da_gider(self):
        ilan = self.kayip(sahip=self.ayse)
        self.islem(self.giris(self.mehmet), "/items/%d/found/" % ilan.pk, MSG_BULUNDU, hedef="/home")
        self.assertEqual(LostItemFinder.objects.count(), 1)
        self.islem(self.giris(self.ayse), "/my-items/%d/delete/" % ilan.pk, MSG_ILAN_SILINDI, hedef="/home")
        self.assertEqual(LostItemListing.objects.count(), 0)
        self.assertEqual(LostItemFinder.objects.count(), 0)
        self.assertTrue(User.objects.filter(pk=self.mehmet.pk).exists())  # cascade yalnızca bildirimi siler

    def test_bulunan_esya_bildirimi_olusturulur_ve_guvenlik_onaylayinca_kataloga_duser(self):
        ayse, guvenlik = self.giris(self.ayse), self.giris(self.guvenlik)
        bugun = timezone.localdate().isoformat()
        yanit_home = self.islem(
            ayse,
            "/found-reports/create/",
            "Bulunan eşya bildiriminiz Güvenlik Birimi'ne iletildi. Lütfen eşyayı Güvenlik Noktası'na teslim edin.",
            {
                "title": "Gümüş Anahtarlık",
                "category": "Anahtar",
                "found_date": bugun,
                "location": "Kütüphane",
                "description": "Üzerinde mavi boncuk olan gümüş anahtarlık.",
            },
            hedef="/home",
        )
        rapor = FoundItemReport.objects.get()
        self.assertEqual(rapor.status, FoundItemReportStatus.PENDING)
        self.assertEqual(rapor.reporter_id, self.ayse.pk)
        self.assertNotIn("Gümüş Anahtarlık", kartlar(yanit_home))  # onay öncesi keşfet kataloğunda yok
        self.assertNotIn("Bildirdiğim Bulunan Eşyalar", metin(yanit_home))

        # Güvenlik bildirimleri görür; fiziksel teslim + KH-03 kaydı olmadan onaylanamaz
        admin_oncesi = metin(guvenlik.get("/admin"))
        self.assertIn("Gümüş Anahtarlık", admin_oncesi)
        self.assertIn('/panel/found-reports/%d/notify/' % rapor.pk, admin_oncesi)
        self.assertIn('/panel/found-reports/%d/approve/' % rapor.pk, admin_oncesi)

        self.islem(
            guvenlik,
            "/panel/found-reports/%d/approve/" % rapor.pk,
            "Fiziksel teslim alınıp envanter kaydı tamamlanmadan bildirim onaylanamaz.",
            {},
            hedef="/admin",
        )
        rapor.refresh_from_db()
        self.assertEqual(rapor.status, FoundItemReportStatus.PENDING)
        self.assertIsNone(rapor.approved_inventory_id)
        self.assertNotIn("Gümüş Anahtarlık", kartlar(self.home(ayse)))

        # Güvenlik fiziksel teslimi KH-03 envanter ekranından kaydeder
        self.islem(
            guvenlik,
            "/panel/items/add/",
            "Fiziksel teslim envanter kaydı oluşturuldu. Artık bildirimi onaylayabilirsiniz.",
            {
                "found_report_id": str(rapor.pk),
                "title": "Gümüş Anahtarlık",
                "category": "Anahtar",
                "found_date": bugun,
                "location": "Kütüphane",
                "storage_code": "RAF-A1",
                "description": "Üzerinde mavi boncuk olan gümüş anahtarlık.",
                "secret_note": "Özel seri detayı",
            },
            hedef="/admin",
        )
        rapor.refresh_from_db()
        self.assertEqual(rapor.status, FoundItemReportStatus.PENDING)
        self.assertIsNotNone(rapor.approved_inventory_id)
        self.assertEqual(rapor.approved_inventory.storage_code, "RAF-A1")
        self.assertNotIn("Gümüş Anahtarlık", kartlar(self.home(ayse)))

        # Fiziksel teslim ve envanter kaydı sonrası onaylanır ve kataloğa düşer
        self.islem(
            guvenlik,
            "/panel/found-reports/%d/approve/" % rapor.pk,
            "Bulunan eşya bildirimi onaylandı ve bulunan eşyalar listesinde yayınlandı.",
            {},
            hedef="/admin",
        )
        rapor.refresh_from_db()
        self.assertEqual(rapor.status, FoundItemReportStatus.APPROVED)

        # Onay sonrası keşfet kataloğuna düşer ve bildirimler panelinde onay bildirimi görünür
        ayse_home = self.home(ayse)
        self.assertIn("Gümüş Anahtarlık", kartlar(ayse_home))
        self.assertIn("Bulunan Eşya Bildiriminiz Onaylandı", metin(ayse_home))


# ---------------------------------------------------------------------------
# Senaryo 6: güvenlik edit_item / delete_item
# ---------------------------------------------------------------------------
class GuvenlikEnvanterTests(UcTanUcaTabani):
    def fotografli_esya(self, guvenlik):
        """Gerçek rota ile fotoğraflı envanter kaydı ekler; kaydı döndürür."""
        self.islem(
            guvenlik, "/panel/items/add/", "Eşya ilanı eklendi.",
            self.ekleme_verisi(images=dosya("cuzdan.png")), hedef="/admin", dosyali=True,
        )
        return FoundItemInventory.objects.get()

    def test_guvenlik_ad_durum_gizli_not_ve_fotografi_gunceller(self):
        guvenlik = self.giris(self.guvenlik)
        esya = self.fotografli_esya(guvenlik)
        eski_yol = Path(esya.photo.path)
        self.assertTrue(eski_yol.is_file())
        degismeyenler = (esya.found_date, esya.storage_code, esya.description, esya.inventory_code, esya.recorded_by_id)

        with self.captureOnCommitCallbacks(execute=True):  # eski dosya işlem onaylanınca silinir
            sayfa = self.islem(
                guvenlik, "/panel/items/%d/edit/" % esya.pk, MSG_ESYA_GUNCEL,
                {"title": "Siyah deri cüzdan (güncel)", "category": "Elektronik", "status": "İnceleniyor",
                 "location": "Yemekhane", "secret_note": "  Yeni gizli not  ", "new_images": dosya("yeni.png", "red")},
                hedef="/admin", dosyali=True,
            )

        esya.refresh_from_db()
        self.assertEqual(esya.item_name, "Siyah deri cüzdan (güncel)")
        self.assertEqual(esya.category, ItemCategory.ELEKTRONIK)
        self.assertEqual(esya.status, InventoryStatus.UNDER_REVIEW)
        self.assertEqual(esya.found_location, "Yemekhane")
        self.assertEqual(esya.secret_details, "Yeni gizli not")
        self.assertEqual(
            (esya.found_date, esya.storage_code, esya.description, esya.inventory_code, esya.recorded_by_id), degismeyenler
        )
        # Fotoğraf yenisiyle değişti, eskisi diskten silindi (KH-03: eşya başına tek fotoğraf)
        yeni_yol = Path(esya.photo.path)
        self.assertNotEqual(yeni_yol, eski_yol)
        self.assertTrue(yeni_yol.is_file())
        self.assertFalse(eski_yol.exists())
        self.assertEqual(self.dosyalar(), {yeni_yol})

        kart = kartlar(sayfa, "hepsi")["Siyah deri cüzdan (güncel)"]
        self.assertEqual(nitelik(kart, "status"), "İnceleniyor")
        self.assertEqual(nitelik(kart, "secret"), "Yeni gizli not")
        self.assertEqual(nitelik(kart, "category"), "Elektronik")
        self.assertEqual(nitelik(kart, "location"), "Yemekhane")
        self.assertEqual(nitelik(kart, "images"), esya.photo.url)

    def test_only_approved_claim_delivery_archives_item_and_archived_item_is_immutable(self):
        guvenlik = self.giris(self.guvenlik)
        ayse = self.giris(self.ayse)
        esya = self.envanter(item_name="Arşivlenecek Kulaklık", status=InventoryStatus.PENDING)
        talep = self.talep_ac(ayse, esya, KANIT_A)

        sayfa = metin(guvenlik.get("/admin"))
        ilanlar_bolumu = sayfa.split('id="section-items"')[1].split('id="section-add"')[0]
        arsiv_bolumu = sayfa.split('id="section-archive"')[1].split('id="section-stats"')[0]
        self.assertIn("Arşivlenecek Kulaklık", ilanlar_bolumu)
        self.assertNotIn("Arşivlenecek Kulaklık", arsiv_bolumu)
        self.assertNotIn('<option value="Teslim Edildi">', sayfa)

        self.post(
            guvenlik, "/panel/items/%d/edit/" % esya.pk,
            {"title": "Arşivlenecek Kulaklık", "category": "Cüzdan", "status": "Teslim Edildi",
             "location": "Kantin", "secret_note": "Teslim edildi notu"},
        )
        sayfa = metin(guvenlik.get("/admin"))
        self.assertIn("Teslim durumu yalnızca onaylı talep teslim edilirken kaydedilebilir.", sayfa)
        esya.refresh_from_db()
        self.assertEqual(esya.status, InventoryStatus.UNDER_REVIEW)
        self.assertIsNone(esya.delivered_at)

        self.islem(guvenlik, "/panel/claims/%d/approve/" % talep.pk, MSG_ONAY, hedef="/admin")
        esya.refresh_from_db()
        self.assertEqual(esya.status, InventoryStatus.UNDER_REVIEW)

        sayfa = metin(self.islem(
            guvenlik, "/panel/claims/%d/deliver/" % talep.pk,
            "Eşya onaylı kişiye teslim edildi ve arşive alındı.",
            hedef="/admin",
        ))
        esya.refresh_from_db()
        self.assertEqual(esya.status, InventoryStatus.DELIVERED)
        self.assertIsNotNone(esya.delivered_at)
        arsiv_bolumu = sayfa.split('id="section-archive"')[1].split('id="section-stats"')[0]
        self.assertIn("Arşivlenecek Kulaklık", arsiv_bolumu)
        self.assertNotIn("openEditModal(this.closest('.claim-record-card'))", arsiv_bolumu)

        self.post(
            guvenlik, "/panel/items/%d/edit/" % esya.pk,
            {"title": "Güncel Kulaklık", "category": "Elektronik", "status": "Beklemede",
             "location": "Kütüphane", "secret_note": "Arşivde güncellendi"},
        )
        sayfa = metin(guvenlik.get("/admin"))
        self.assertIn("Teslim edilmiş envanter kaydı düzenlenemez.", sayfa)
        esya.refresh_from_db()
        self.assertEqual(esya.status, InventoryStatus.DELIVERED)
        self.assertEqual(esya.item_name, "Arşivlenecek Kulaklık")

        kullanici_sayfasi = metin(self.home(ayse))
        talepler_bolumu = kullanici_sayfasi.split('id="section-myclaims"')[1].split('id="section-report"')[0]
        self.assertIn("teslimat Güvenlik Birimi tarafından tamamlandı.", talepler_bolumu)

    def test_gecersiz_duzenleme_kaydi_degistirmez(self):
        guvenlik = self.giris(self.guvenlik)
        esya = self.fotografli_esya(guvenlik)
        oncesi = self.ozet(esya)
        dosyalar_oncesi = self.dosyalar()
        gecerli = {"title": "Yeni ad", "category": "Giyim", "status": "İnceleniyor", "location": "Mescit", "secret_note": "n"}

        durumlar = (
            ("iki fotoğraf", {**gecerli, "new_images": [dosya("a.png"), dosya("b.png")]}, True, "Yalnızca bir fotoğraf yükleyebilirsiniz."),
            ("sahte görsel", {**gecerli, "new_images": (BytesIO(b"gorsel degil"), "sahte.png")}, True, "geçerli bir görsel olarak doğrulanamadı"),
            ("kötü durum", {**gecerli, "status": "Yok"}, False, "Geçerli bir durum seçiniz."),
            ("kötü kategori", {**gecerli, "category": "Yok"}, False, "Geçerli bir kategori seçiniz."),
            ("boş ad", {**gecerli, "title": ""}, False, "Eşya adı alanı zorunludur."),
            ("boş konum", {**gecerli, "location": ""}, False, "Bulunma yeri alanı zorunludur."),
        )
        for ad, veri, dosyali, parca in durumlar:
            with self.subTest(durum=ad):
                yanit = self.post(guvenlik, "/panel/items/%d/edit/" % esya.pk, veri, dosyali=dosyali)
                self.assertEqual((yanit.status_code, yanit.headers["Location"]), (302, "/admin"))
                self.assertIn(parca, " ".join(bildirimler(guvenlik.get("/admin"))))
                self.assertEqual(self.ozet(esya), oncesi)
                self.assertEqual(self.dosyalar(), dosyalar_oncesi)

    def test_silme_esyayi_baglanti_talepleri_ve_fotografi_ile_kaldirir(self):
        guvenlik = self.giris(self.guvenlik)
        esya = self.fotografli_esya(guvenlik)
        diger = self.envanter(item_name="Gri şemsiye")
        diger_talep = self.talep_ac(self.giris(self.zeynep), diger, KANIT_B)
        self.talep_ac(self.giris(self.ayse), esya, KANIT_A)
        self.talep_ac(self.giris(self.mehmet), esya, KANIT_B)
        foto_yolu = Path(esya.photo.path)
        self.assertTrue(foto_yolu.is_file())
        self.assertEqual(ClaimRequest.objects.count(), 3)

        with self.captureOnCommitCallbacks(execute=True):
            sayfa = self.islem(guvenlik, "/panel/items/%d/delete/" % esya.pk, MSG_ESYA_SILINDI, hedef="/admin")

        self.assertFalse(FoundItemInventory.objects.filter(pk=esya.pk).exists())
        self.assertEqual(list(ClaimRequest.objects.values_list("pk", flat=True)), [diger_talep.pk])  # yalnızca bağlı talepler gitti
        self.assertFalse(foto_yolu.exists())
        self.assertEqual(User.objects.filter(pk__in=[self.ayse.pk, self.mehmet.pk, self.zeynep.pk]).count(), 3)
        self.assertTrue(FoundItemInventory.objects.filter(pk=diger.pk).exists())

        metni = metin(sayfa)
        self.assertNotIn("Siyah deri cüzdan", metni)
        self.assertNotIn(KANIT_A, metni)
        self.assertIn(KANIT_B, metni)  # diğer eşyanın talebi duruyor
        self.assertEqual(set(kartlar(sayfa, "hepsi")), {"Gri şemsiye"})
        # Öğrenci tarafı: katalogda yalnızca kalan eşya var
        self.assertEqual(set(kartlar(self.home(self.giris(self.ayse)))), {"Gri şemsiye"})

    def test_silinen_esya_icin_talep_ve_onay_artik_kayit_bulamaz(self):
        guvenlik, ayse = self.giris(self.guvenlik), self.giris(self.ayse)
        esya = self.envanter()
        talep = self.talep_ac(ayse, esya)
        self.islem(guvenlik, "/panel/items/%d/delete/" % esya.pk, MSG_ESYA_SILINDI, hedef="/admin")
        self.islem(guvenlik, "/panel/claims/%d/approve/" % talep.pk, ERR_TALEP_YOK, hedef="/admin")
        self.islem(ayse, "/items/%d/claim/" % esya.pk, ERR_ESYA_YOK, {"proof_text": KANIT_B}, hedef="/home")
        self.assertEqual(ClaimRequest.objects.count(), 0)


# ---------------------------------------------------------------------------
# Senaryo 7: gizli not (secret_details) yalnızca güvenlik /admin'inde
# ---------------------------------------------------------------------------
class GizliNotSizintiTests(UcTanUcaTabani):
    # Arama kutusu sorguyu yankıladığı için sorgularda gizli belirtecin kendisi değil, notun başka bir sözcüğü (150) aranır.
    HOME_YOLLARI = (
        "/home", "/home?q=150", "/home?q=Siyah", "/home?post_type=found", "/home?post_type=lost",
        "/home?location=Kantin", "/home?category=C%C3%BCzdan",
    )

    def gizli_yok(self, yanit, *notlar):
        """Yanıtın ham HTML'inde ve kaçışı çözülmüş metninde gizli not (HTML/JS kaçışlı biçimleri dahil) geçmez."""
        ham = yanit.get_data(as_text=True)
        cozulmus = html.unescape(ham)
        for parca in notlar or (GIZLI_NOT,):
            for bicim in (parca, str(escape(parca)), js_kacis(parca)):
                self.assertNotIn(bicim, ham)
            self.assertNotIn(parca, cozulmus)
        self.assertNotIn(GIZLI_JETON, ham)

    def tum_home_sayfalari_temiz(self, istemci):
        for yol in self.HOME_YOLLARI:
            with self.subTest(yol=yol):
                self.gizli_yok(self.home(istemci, yol))

    def test_gizli_not_ogrenci_home_unda_hicbir_asamada_gecmez(self):
        guvenlik = self.giris(self.guvenlik)
        # Eşya gerçek rota ile eklenir (secret_note alanı)
        self.islem(guvenlik, "/panel/items/add/", "Eşya ilanı eklendi.", self.ekleme_verisi(), hedef="/admin")
        esya = FoundItemInventory.objects.get()
        self.assertEqual(esya.secret_details, GIZLI_NOT)

        ayse, mehmet = self.giris(self.ayse), self.giris(self.mehmet)
        # 1) talep açılmadan: eşya katalogda görünür ama gizli not yok
        self.assertIn("Siyah deri cüzdan", kartlar(self.home(ayse)))
        self.tum_home_sayfalari_temiz(ayse)
        self.tum_home_sayfalari_temiz(mehmet)
        # 2) talepler açıkken
        self.talep_ac(ayse, esya, KANIT_A)
        self.talep_ac(mehmet, esya, KANIT_B)
        self.tum_home_sayfalari_temiz(ayse)
        # 3) güvenlik gizli notu değiştirir: ne eskisi ne yenisi görünür
        yeni_not = "YENI-SIRRI902 mavi kılıf"
        self.islem(
            guvenlik, "/panel/items/%d/edit/" % esya.pk, MSG_ESYA_GUNCEL,
            {"title": "Siyah deri cüzdan", "category": "Cüzdan", "status": "İnceleniyor", "location": "Kantin", "secret_note": yeni_not},
            hedef="/admin",
        )
        for yol in self.HOME_YOLLARI:
            with self.subTest(yol=yol, asama="gizli not değişti"):
                sayfa = self.home(ayse, yol, GIZLI_JETON, "SIRRI902")
                self.gizli_yok(sayfa, GIZLI_NOT, yeni_not)
        # 4) onaydan sonra (eşya katalogdan kalkar)
        talep = ClaimRequest.objects.get(user=self.ayse)
        self.islem(guvenlik, "/panel/claims/%d/approve/" % talep.pk, MSG_ONAY, hedef="/admin")
        for istemci in (ayse, mehmet):
            for yol in self.HOME_YOLLARI:
                with self.subTest(yol=yol, asama="onaydan sonra"):
                    self.gizli_yok(self.home(istemci, yol, GIZLI_JETON, "SIRRI902"), GIZLI_NOT, yeni_not)

    def test_gizli_not_yalnizca_guvenlik_admin_inde_gorunur(self):
        esya = self.envanter(item_name="Kahverengi kemer")
        guvenlik = self.giris(self.guvenlik)

        yanit = guvenlik.get("/admin")
        self.assertEqual(yanit.status_code, 200)
        self.assertIn('data-secret="%s"' % GIZLI_NOT, metin(yanit))
        self.assertIn("Admin Notu:", metin(yanit))
        self.assertEqual(nitelik(kartlar(yanit, "hepsi")["Kahverengi kemer"], "secret"), GIZLI_NOT)
        # Olumlu kontrol: güvenlik gizli not sözcüğüyle arayıp eşyayı bulur; öğrenci aynı sözcükle bulamaz
        self.assertIn("Kahverengi kemer", kartlar(guvenlik.get("/admin?q=150"), "hepsi"))
        ayse = self.giris(self.ayse)
        self.assertEqual(kartlar(self.home(ayse, "/home?q=150")), {})
        self.assertIn("Kahverengi kemer", kartlar(self.home(ayse)))
        self.assertEqual(FoundItemInventory.objects.get(pk=esya.pk).secret_details, GIZLI_NOT)

    def test_anonim_yanit_gizli_not_icermez(self):
        self.envanter()
        anonim = self.app.test_client()
        for yol in ("/home", "/admin", "/"):
            with self.subTest(yol=yol):
                yanit = anonim.get(yol)
                self.assertIn(yanit.status_code, (200, 302))
                self.gizli_yok(yanit)
        yonlenen = anonim.get("/home", follow_redirects=True)
        self.assertEqual(yonlenen.status_code, 200)
        self.assertEqual(anonim.get("/home").headers["Location"], "/")
        self.gizli_yok(yonlenen)

    def test_ogrenci_admin_sayfasini_acamaz_403_gizli_not_icermez(self):
        self.envanter()
        yanit = self.giris(self.ayse).get("/admin")
        self.assertEqual(yanit.status_code, 403)
        self.gizli_yok(yanit)

    def test_talep_bilgileri_baska_ogrencinin_home_una_sizmaz(self):
        esya = self.envanter()
        ayse, mehmet = self.giris(self.ayse), self.giris(self.mehmet)
        self.talep_ac(ayse, esya, "AYSE-KANIT-4410 sarı kılıf")
        self.talep_ac(mehmet, esya, "MEHMET-KANIT-5521 mavi kılıf")

        sayfa_ayse = self.home(ayse).get_data(as_text=True)
        sayfa_mehmet = self.home(mehmet).get_data(as_text=True)
        for ham, yabanci in ((sayfa_ayse, ("MEHMET-KANIT-5521", "mehmet@universite.edu.tr")),
                             (sayfa_mehmet, ("AYSE-KANIT-4410", "ayse@universite.edu.tr"))):
            for parca in yabanci:
                self.assertNotIn(parca, ham)
        # Talep listesi yalnızca güvenlik panelinde; orada her iki beyan da var
        admin = metin(self.giris(self.guvenlik).get("/admin"))
        self.assertIn("AYSE-KANIT-4410", admin)
        self.assertIn("MEHMET-KANIT-5521", admin)

    def test_dolap_raf_kodu_home_a_sizmaz(self):
        self.envanter(storage_code="RAF-GIZLI-42")
        sayfa = self.home(self.giris(self.ayse), "/home", "RAF-GIZLI-42")
        self.assertIn("Siyah cüzdan", kartlar(sayfa))
        self.assertEqual(kartlar(self.home(self.giris(self.ayse), "/home?q=GIZLI-42", "RAF-GIZLI-42")), {})  # arama kutusu yalnızca GIZLI-42'yi yankılar

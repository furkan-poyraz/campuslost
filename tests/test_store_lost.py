"""campuslost.store_lost: kayıp ilanı işlemleri (bulundu bildirimi, düzenleme, silme, fotoğraf, bulan sorgusu)."""

import os
from datetime import timedelta
from io import BytesIO
from tempfile import TemporaryDirectory
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone
from PIL import Image

from accounts.models import User, UserRole
from campuslost import store_lost
from campuslost.store_errors import IslemHatasi
from campuslost.store_lost import (
    MAX_LOST_IMAGES,
    attach_lost_images,
    delete_user_item,
    edit_user_item,
    found_item,
    lost_item_finders,
)
from items.constants import ItemCategory, LostListingStatus
from items.models import LostItemFinder, LostItemImage, LostItemListing

ILAN_YOK = "İlan bulunamadı."
BULUNDU_ZATEN = "Bu ilan için bulundu bildirimi zaten yapıldı."


def png_dosyasi(ad="foto.png", renk="blue"):
    """Doğrulamadan geçen küçük bir PNG yüklemesi."""
    tampon = BytesIO()
    Image.new("RGB", (2, 2), color=renk).save(tampon, format="PNG")
    return SimpleUploadedFile(ad, tampon.getvalue(), content_type="image/png")


def bozuk_dosya(ad="bozuk.png"):
    """Uzantısı geçerli ama içeriği görsel olmayan yükleme."""
    return SimpleUploadedFile(ad, b"bu bir gorsel degil", content_type="image/png")


class KayipIlaniTestTabani(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.sahip = User.objects.create_user(
            email="sahip@campus.test", full_name="İlan Sahibi", role=UserRole.STUDENT_STAFF
        )
        cls.diger = User.objects.create_user(
            email="diger@campus.test", full_name="Diğer Öğrenci", role=UserRole.STUDENT_STAFF
        )
        cls.bulan = User.objects.create_user(
            email="bulan@campus.test", full_name="Bulan Kişi", role=UserRole.STUDENT_STAFF
        )
        cls.guvenlik = User.objects.create_user(
            email="guvenlik@campus.test", full_name="Güvenlik Görevlisi", role=UserRole.SECURITY
        )

    def setUp(self):
        self._medya = TemporaryDirectory()
        self.addCleanup(self._medya.cleanup)
        ayar = override_settings(MEDIA_ROOT=self._medya.name)
        ayar.enable()
        self.addCleanup(ayar.disable)

    def ilan_olustur(self, *, owner=None, **degerler):
        varsayilan = {
            "owner": owner or self.sahip,
            "item_name": "Kayıp defter",
            "category": ItemCategory.KITAP_KIRTASIYE,
            "lost_date": timezone.localdate() - timedelta(days=3),
            "estimated_location": "Ana Kütüphane",
            "description": "Mavi kapaklı defter",
        }
        varsayilan.update(degerler)
        return LostItemListing.objects.create(**varsayilan)

    def alanlar(self, **degerler):
        varsayilan = {
            "item_name": "Yeni ad",
            "category": ItemCategory.ELEKTRONIK,
            "estimated_location": "Yemekhane",
            "description": "Yeni açıklama",
        }
        varsayilan.update(degerler)
        return varsayilan

    def gorsel_ekle(self, ilan, adet=1):
        """İlana doğrudan (köprüyü kullanmadan) fotoğraf kaydı ekler."""
        return [LostItemImage.objects.create(listing=ilan, image=png_dosyasi("var%d.png" % i)) for i in range(adet)]

    def diskteki_dosyalar(self):
        return [os.path.join(kok, ad) for kok, _, adlar in os.walk(self._medya.name) for ad in adlar]

    def ilan_yenile(self, ilan):
        ilan.refresh_from_db()
        return ilan


class FoundItemTests(KayipIlaniTestTabani):
    def test_bulundu_bildirimi_bulan_kaydi_olusturur_ve_durumu_bulundu_yapar(self):
        ilan = self.ilan_olustur()
        eski = timezone.now() - timedelta(days=1)
        LostItemListing.objects.filter(pk=ilan.pk).update(updated_at=eski)

        sonuc = found_item(ilan.pk, user=self.bulan)

        self.assertIsNone(sonuc)
        ilan.refresh_from_db()
        self.assertEqual(ilan.status, LostListingStatus.FOUND)
        self.assertGreater(ilan.updated_at, eski)
        kayit = LostItemFinder.objects.get(listing=ilan)
        self.assertEqual(kayit.finder, self.bulan)

    def test_bulundu_bildirimi_diger_alanlara_dokunmaz(self):
        ilan = self.ilan_olustur()
        found_item(ilan.pk, user=self.bulan)
        yeni = LostItemListing.objects.get(pk=ilan.pk)
        self.assertEqual(
            (yeni.owner_id, yeni.item_name, yeni.category, yeni.lost_date, yeni.estimated_location, yeni.description),
            (ilan.owner_id, ilan.item_name, ilan.category, ilan.lost_date, ilan.estimated_location, ilan.description),
        )

    def test_kayit_yoksa_ilan_bulunamadi(self):
        with self.assertRaises(IslemHatasi) as baglam:
            found_item(999999, user=self.bulan)
        self.assertEqual(str(baglam.exception), ILAN_YOK)
        self.assertEqual(LostItemFinder.objects.count(), 0)

    def test_ilan_sahibi_kendi_ilanini_bulamaz(self):
        ilan = self.ilan_olustur()
        with self.assertRaises(IslemHatasi) as baglam:
            found_item(ilan.pk, user=self.sahip)
        self.assertIn("Kendi ilanınız", str(baglam.exception))
        self.assertEqual(self.ilan_yenile(ilan).status, LostListingStatus.ACTIVE)
        self.assertEqual(LostItemFinder.objects.count(), 0)

    def test_zaten_bulundu_ilan_icin_ikinci_bildirim_reddedilir(self):
        ilan = self.ilan_olustur()
        found_item(ilan.pk, user=self.bulan)
        with self.assertRaises(IslemHatasi) as baglam:
            found_item(ilan.pk, user=self.diger)
        self.assertEqual(str(baglam.exception), BULUNDU_ZATEN)
        self.assertEqual(LostItemFinder.objects.filter(listing=ilan).count(), 1)

    def test_ayni_kullanici_ayni_ilani_iki_kez_bildiremez(self):
        ilan = self.ilan_olustur()
        found_item(ilan.pk, user=self.bulan)
        with self.assertRaises(IslemHatasi) as baglam:
            found_item(ilan.pk, user=self.bulan)
        self.assertEqual(str(baglam.exception), BULUNDU_ZATEN)
        self.assertEqual(LostItemFinder.objects.filter(listing=ilan).count(), 1)

    def test_guvenlik_gorevlisi_bulundu_bildirimi_yapamaz(self):
        ilan = self.ilan_olustur()
        with self.assertRaises(IslemHatasi) as baglam:
            found_item(ilan.pk, user=self.guvenlik)
        self.assertEqual(str(baglam.exception), "Bu işlem yalnızca Öğrenci/Personel içindir.")
        self.assertEqual(self.ilan_yenile(ilan).status, LostListingStatus.ACTIVE)
        self.assertEqual(LostItemFinder.objects.count(), 0)

    def test_tutarsiz_veride_integrity_error_islem_hatasina_cevrilir(self):
        # Durum 'Aktif İlan' iken aynı (ilan, bulan) kaydı zaten var: benzersizlik kısıtı devreye girer.
        ilan = self.ilan_olustur()
        LostItemFinder.objects.create(listing=ilan, finder=self.bulan)
        with self.assertRaises(IslemHatasi) as baglam:
            found_item(ilan.pk, user=self.bulan)
        self.assertEqual(str(baglam.exception), BULUNDU_ZATEN)
        self.assertEqual(self.ilan_yenile(ilan).status, LostListingStatus.ACTIVE)
        self.assertEqual(LostItemFinder.objects.filter(listing=ilan).count(), 1)

    def test_durum_guncellemesi_basarisiz_olursa_bulan_kaydi_da_geri_alinir(self):
        ilan = self.ilan_olustur()
        with mock.patch.object(LostItemListing, "save", side_effect=RuntimeError("disk hatası")):
            with self.assertRaises(RuntimeError):
                found_item(ilan.pk, user=self.bulan)
        self.assertEqual(LostItemFinder.objects.count(), 0)
        self.assertEqual(self.ilan_yenile(ilan).status, LostListingStatus.ACTIVE)


class EditUserItemTests(KayipIlaniTestTabani):
    def test_sahibi_ilani_gunceller_alanlar_kirpilir(self):
        ilan = self.ilan_olustur()
        eski = timezone.now() - timedelta(days=1)
        LostItemListing.objects.filter(pk=ilan.pk).update(updated_at=eski)

        sonuc = edit_user_item(
            ilan.pk,
            user=self.sahip,
            fields=self.alanlar(item_name="  Yeni ad  ", estimated_location=" Yemekhane ", description=" Yeni açıklama "),
            new_images=[],
        )

        self.assertIsNone(sonuc)
        ilan.refresh_from_db()
        self.assertEqual(ilan.item_name, "Yeni ad")
        self.assertEqual(ilan.category, ItemCategory.ELEKTRONIK)
        self.assertEqual(ilan.estimated_location, "Yemekhane")
        self.assertEqual(ilan.description, "Yeni açıklama")
        self.assertGreater(ilan.updated_at, eski)

    def test_lost_date_ve_status_degismez(self):
        ilan = self.ilan_olustur(status=LostListingStatus.UNDER_REVIEW)
        lost_date = ilan.lost_date
        # Çağıran fazladan anahtar gönderse bile yalnızca dört alan işlenir.
        fields = self.alanlar(lost_date="2000-01-01", status=LostListingStatus.ACTIVE, owner=self.diger.pk)
        edit_user_item(ilan.pk, user=self.sahip, fields=fields, new_images=[])
        ilan.refresh_from_db()
        self.assertEqual(ilan.lost_date, lost_date)
        self.assertEqual(ilan.status, LostListingStatus.UNDER_REVIEW)
        self.assertEqual(ilan.owner_id, self.sahip.pk)
        self.assertEqual(ilan.item_name, "Yeni ad")

    def test_sahibine_teslim_edilen_ilan_guncellenemez(self):
        ilan = self.ilan_olustur(status=LostListingStatus.FOUND)
        with self.assertRaises(IslemHatasi) as baglam:
            edit_user_item(ilan.pk, user=self.sahip, fields=self.alanlar(), new_images=[])
        self.assertIn("Sahibine teslim edilen ilanlar güncellenemez.", str(baglam.exception))
        with self.assertRaises(IslemHatasi) as foto_hata:
            attach_lost_images(ilan.pk, user=self.sahip, files=[png_dosyasi()])
        self.assertIn("Sahibine teslim edilen ilanlar güncellenemez.", str(foto_hata.exception))
        ilan.refresh_from_db()
        self.assertEqual(ilan.item_name, "Kayıp defter")
        self.assertEqual(ilan.status, LostListingStatus.FOUND)

    def test_baskasinin_ilani_ve_olmayan_ilan_ayni_mesaji_verir(self):
        ilan = self.ilan_olustur()
        with self.assertRaises(IslemHatasi) as baskasi:
            edit_user_item(ilan.pk, user=self.diger, fields=self.alanlar(), new_images=[])
        with self.assertRaises(IslemHatasi) as yok:
            edit_user_item(999999, user=self.diger, fields=self.alanlar(), new_images=[])
        self.assertEqual(str(baskasi.exception), ILAN_YOK)
        self.assertEqual(str(yok.exception), str(baskasi.exception))
        self.assertEqual(self.ilan_yenile(ilan).item_name, "Kayıp defter")

    def test_sahip_olmayan_kullaniciya_girdi_hatasi_sizdirilmaz(self):
        # Geçersiz alan ve bozuk dosya olsa bile başkasının ilanı için mesaj yine 'İlan bulunamadı.' olur.
        ilan = self.ilan_olustur()
        with self.assertRaises(IslemHatasi) as baglam:
            edit_user_item(
                ilan.pk,
                user=self.diger,
                fields=self.alanlar(item_name="", category="Yok"),
                new_images=[bozuk_dosya()],
            )
        self.assertEqual(str(baglam.exception), ILAN_YOK)

    def test_guvenlik_gorevlisi_ilani_duzenleyemez(self):
        ilan = self.ilan_olustur()
        with self.assertRaises(IslemHatasi) as baglam:
            edit_user_item(ilan.pk, user=self.guvenlik, fields=self.alanlar(), new_images=[])
        self.assertEqual(str(baglam.exception), ILAN_YOK)

    def test_bos_alanlar_reddedilir(self):
        ilan = self.ilan_olustur()
        for alan in ("item_name", "estimated_location", "description"):
            for bos in ("", "   ", None):
                with self.subTest(alan=alan, deger=bos):
                    with self.assertRaises(IslemHatasi) as baglam:
                        edit_user_item(ilan.pk, user=self.sahip, fields=self.alanlar(**{alan: bos}), new_images=[])
                    self.assertIn("boş bırakılamaz", str(baglam.exception))
        ilan.refresh_from_db()
        self.assertEqual(ilan.item_name, "Kayıp defter")
        self.assertEqual(ilan.estimated_location, "Ana Kütüphane")
        self.assertEqual(ilan.description, "Mavi kapaklı defter")

    def test_eksik_alan_bos_sayilir(self):
        ilan = self.ilan_olustur()
        fields = self.alanlar()
        del fields["description"]
        with self.assertRaises(IslemHatasi):
            edit_user_item(ilan.pk, user=self.sahip, fields=fields, new_images=[])

    def test_gecersiz_veya_eksik_kategori_reddedilir(self):
        ilan = self.ilan_olustur()
        for kategori in ("Uzay Aracı", "", None, "elektronik"):
            with self.subTest(kategori=kategori):
                with self.assertRaises(IslemHatasi) as baglam:
                    edit_user_item(ilan.pk, user=self.sahip, fields=self.alanlar(category=kategori), new_images=[])
                self.assertEqual(str(baglam.exception), "Geçerli bir kategori seçiniz.")
        self.assertEqual(self.ilan_yenile(ilan).category, ItemCategory.KITAP_KIRTASIYE)

    def test_modeldeki_uzunluk_sinirlari_asilamaz(self):
        ilan = self.ilan_olustur()
        for alan in ("item_name", "estimated_location"):
            with self.subTest(alan=alan):
                with self.assertRaises(IslemHatasi) as baglam:
                    edit_user_item(ilan.pk, user=self.sahip, fields=self.alanlar(**{alan: "a" * 141}), new_images=[])
                self.assertIn("en fazla 140 karakter", str(baglam.exception))
        # Tam sınırdaki değer kabul edilir.
        edit_user_item(ilan.pk, user=self.sahip, fields=self.alanlar(item_name="a" * 140), new_images=[])
        self.assertEqual(len(self.ilan_yenile(ilan).item_name), 140)

    def test_yeni_fotograflar_kaydedilir_ve_diskte_olusur(self):
        ilan = self.ilan_olustur()
        edit_user_item(
            ilan.pk, user=self.sahip, fields=self.alanlar(), new_images=[png_dosyasi("a.png")]
        )
        gorseller = list(LostItemImage.objects.filter(listing=ilan))
        self.assertEqual(len(gorseller), 1)
        self.assertEqual(len(self.diskteki_dosyalar()), 1)
        for gorsel in gorseller:
            self.assertTrue(gorsel.image.name.startswith("lost_items/"))
            self.assertTrue(os.path.exists(gorsel.image.path))

    def test_fotograf_gonderilmezse_mevcut_fotograflara_dokunulmaz(self):
        ilan = self.ilan_olustur()
        self.gorsel_ekle(ilan, 2)
        edit_user_item(ilan.pk, user=self.sahip, fields=self.alanlar(), new_images=[])
        self.assertEqual(LostItemImage.objects.filter(listing=ilan).count(), 2)
        self.assertEqual(len(self.diskteki_dosyalar()), 2)

    def test_gecersiz_uzanti_reddedilir_ve_hicbir_sey_kaydedilmez(self):
        ilan = self.ilan_olustur()
        metin = SimpleUploadedFile("not.txt", b"merhaba", content_type="text/plain")
        with self.assertRaises(IslemHatasi) as baglam:
            edit_user_item(ilan.pk, user=self.sahip, fields=self.alanlar(), new_images=[metin])
        self.assertIn("Desteklenmeyen dosya formatı", str(baglam.exception))
        self.assertEqual(LostItemImage.objects.count(), 0)
        self.assertEqual(self.ilan_yenile(ilan).item_name, "Kayıp defter")

    def test_bozuk_gorsel_icerigi_reddedilir(self):
        ilan = self.ilan_olustur()
        with self.assertRaises(IslemHatasi) as baglam:
            edit_user_item(ilan.pk, user=self.sahip, fields=self.alanlar(), new_images=[bozuk_dosya()])
        self.assertIn("geçerli bir görsel olarak doğrulanamadı", str(baglam.exception))
        self.assertEqual(LostItemImage.objects.count(), 0)
        self.assertEqual(self.diskteki_dosyalar(), [])

    def test_buyuk_dosya_reddedilir(self):
        ilan = self.ilan_olustur()
        with override_settings(MAX_PHOTO_UPLOAD_SIZE_BYTES=10):
            with self.assertRaises(IslemHatasi) as baglam:
                edit_user_item(ilan.pk, user=self.sahip, fields=self.alanlar(), new_images=[png_dosyasi()])
        self.assertEqual(str(baglam.exception), "Fotoğraf boyutu en fazla 5 MB olabilir.")

    def test_ikinci_dosya_bozuksa_birincisi_de_kaydedilmez(self):
        ilan = self.ilan_olustur()
        with self.assertRaises(IslemHatasi):
            edit_user_item(
                ilan.pk, user=self.sahip, fields=self.alanlar(), new_images=[png_dosyasi("ilk.png"), bozuk_dosya("ikinci.png")]
            )
        self.assertEqual(LostItemImage.objects.count(), 0)
        self.assertEqual(self.diskteki_dosyalar(), [])
        self.assertEqual(self.ilan_yenile(ilan).item_name, "Kayıp defter")  # alanlar da güncellenmedi

    def test_tek_fotograf_siniri_asilinca_hicbir_sey_kaydedilmez(self):
        self.assertEqual(MAX_LOST_IMAGES, 1)
        ilan = self.ilan_olustur()
        with self.assertRaises(IslemHatasi) as baglam:
            edit_user_item(
                ilan.pk,
                user=self.sahip,
                fields=self.alanlar(),
                new_images=[png_dosyasi("a.png"), png_dosyasi("b.png")],
            )
        self.assertEqual(str(baglam.exception), "Yalnızca bir fotoğraf yükleyebilirsiniz.")
        self.assertEqual(LostItemImage.objects.filter(listing=ilan).count(), 0)
        self.assertEqual(self.diskteki_dosyalar(), [])
        self.assertEqual(self.ilan_yenile(ilan).item_name, "Kayıp defter")
        edit_user_item(ilan.pk, user=self.sahip, fields=self.alanlar(), new_images=[png_dosyasi()])
        self.assertEqual(LostItemImage.objects.filter(listing=ilan).count(), 1)

    def test_yeni_fotograf_varsa_mevcut_fotografin_yerine_gecer(self):
        ilan = self.ilan_olustur()
        (eski,) = self.gorsel_ekle(ilan)
        with self.captureOnCommitCallbacks(execute=True):
            edit_user_item(
                ilan.pk,
                user=self.sahip,
                fields=self.alanlar(),
                new_images=[png_dosyasi("yeni.png", "red")],
            )
        (yeni,) = ilan.images.all()
        self.assertNotEqual(yeni.pk, eski.pk)
        self.assertEqual(yeni.image.name.split("/")[-1], "yeni.png")
        self.assertEqual(LostItemImage.objects.filter(listing=ilan).count(), 1)
        self.assertEqual(len(self.diskteki_dosyalar()), 1)

    def test_fotograf_degisimi_basarisizsa_eski_fotograf_korunur(self):
        ilan = self.ilan_olustur()
        (eski,) = self.gorsel_ekle(ilan)
        with mock.patch.object(
            store_lost, "_gorsel_ekle", side_effect=RuntimeError("disk dolu")
        ):
            with self.assertRaises(RuntimeError):
                edit_user_item(
                    ilan.pk,
                    user=self.sahip,
                    fields=self.alanlar(item_name="Değişiklik olmamalı"),
                    new_images=[png_dosyasi("yeni.png")],
                )

        self.assertEqual(list(ilan.images.values_list("pk", flat=True)), [eski.pk])
        self.assertTrue(os.path.exists(eski.image.path))
        self.assertEqual(self.ilan_yenile(ilan).item_name, "Kayıp defter")

    def test_sahip_fotografi_silmek_isteyince_kayit_ve_dosya_kaldirilir(self):
        ilan = self.ilan_olustur()
        (gorsel,) = self.gorsel_ekle(ilan)
        with self.captureOnCommitCallbacks(execute=True):
            edit_user_item(
                ilan.pk,
                user=self.sahip,
                fields=self.alanlar(),
                new_images=[],
                remove_image=True,
            )

        self.assertEqual(ilan.images.count(), 0)
        self.assertFalse(os.path.exists(gorsel.image.path))

    def test_sinir_ilan_basinadir_baska_ilanin_fotograflari_sayilmaz(self):
        ilan = self.ilan_olustur()
        baska = self.ilan_olustur(item_name="Başka ilan")
        self.gorsel_ekle(baska, 5)
        edit_user_item(ilan.pk, user=self.sahip, fields=self.alanlar(), new_images=[png_dosyasi()])
        self.assertEqual(LostItemImage.objects.filter(listing=ilan).count(), 1)

    def test_yazim_ortasinda_hata_olursa_yarim_kayit_ve_artik_dosya_kalmaz(self):
        ilan = self.ilan_olustur()
        with mock.patch.object(
            store_lost, "_gorsel_ekle", side_effect=RuntimeError("disk dolu")
        ):
            with self.assertRaises(RuntimeError):
                edit_user_item(
                    ilan.pk,
                    user=self.sahip,
                    fields=self.alanlar(),
                    new_images=[png_dosyasi("a.png")],
                )
        self.assertEqual(LostItemImage.objects.count(), 0)
        self.assertEqual(self.diskteki_dosyalar(), [])
        self.assertEqual(self.ilan_yenile(ilan).item_name, "Kayıp defter")


class DeleteUserItemTests(KayipIlaniTestTabani):
    def test_sahibi_ilani_siler_ve_bagli_kayitlar_cascade_silinir(self):
        ilan = self.ilan_olustur()
        self.gorsel_ekle(ilan, 2)
        LostItemFinder.objects.create(listing=ilan, finder=self.bulan)
        diger = self.ilan_olustur(item_name="Dokunulmayacak ilan")
        self.gorsel_ekle(diger, 1)

        with self.captureOnCommitCallbacks(execute=True):
            sonuc = delete_user_item(ilan.pk, user=self.sahip)

        self.assertIsNone(sonuc)
        self.assertFalse(LostItemListing.objects.filter(pk=ilan.pk).exists())
        self.assertEqual(LostItemImage.objects.filter(listing_id=ilan.pk).count(), 0)
        self.assertEqual(LostItemFinder.objects.filter(listing_id=ilan.pk).count(), 0)
        # Başka ilan ve fotoğrafı yerinde.
        self.assertTrue(LostItemListing.objects.filter(pk=diger.pk).exists())
        self.assertEqual(LostItemImage.objects.filter(listing=diger).count(), 1)

    def test_gorsel_dosyalari_commit_sonrasi_silinir(self):
        ilan = self.ilan_olustur()
        diger = self.ilan_olustur(item_name="Dokunulmayacak ilan")
        self.gorsel_ekle(ilan, 2)
        kalan = self.gorsel_ekle(diger, 1)[0]
        self.assertEqual(len(self.diskteki_dosyalar()), 3)

        with self.captureOnCommitCallbacks(execute=True) as geri_cagrilar:
            delete_user_item(ilan.pk, user=self.sahip)

        self.assertEqual(len(geri_cagrilar), 1)
        self.assertEqual(len(self.diskteki_dosyalar()), 1)
        self.assertTrue(os.path.exists(kalan.image.path))

    def test_dosyalar_commit_olmadan_silinmez(self):
        ilan = self.ilan_olustur()
        self.gorsel_ekle(ilan, 2)
        with self.captureOnCommitCallbacks(execute=False) as geri_cagrilar:
            delete_user_item(ilan.pk, user=self.sahip)
        self.assertEqual(len(geri_cagrilar), 1)  # silme commit'e ertelendi
        self.assertEqual(len(self.diskteki_dosyalar()), 2)

    def test_dosya_silme_hatasi_yutulur(self):
        ilan = self.ilan_olustur()
        self.gorsel_ekle(ilan, 2)
        with mock.patch("django.core.files.storage.FileSystemStorage.delete", side_effect=OSError("kilitli")):
            with self.assertLogs("campuslost.store_lost", level="WARNING"):
                with self.captureOnCommitCallbacks(execute=True):
                    delete_user_item(ilan.pk, user=self.sahip)
        self.assertFalse(LostItemListing.objects.filter(pk=ilan.pk).exists())
        self.assertEqual(len(self.diskteki_dosyalar()), 2)  # silinemeyen dosyalar kaldı ama işlem başarılı

    def test_fotografsiz_ilan_silinebilir(self):
        ilan = self.ilan_olustur()
        with self.captureOnCommitCallbacks(execute=True):
            delete_user_item(ilan.pk, user=self.sahip)
        self.assertEqual(LostItemListing.objects.count(), 0)

    def test_baskasinin_ilani_ve_olmayan_ilan_ayni_mesaji_verir(self):
        ilan = self.ilan_olustur()
        self.gorsel_ekle(ilan, 1)
        with self.assertRaises(IslemHatasi) as baskasi:
            delete_user_item(ilan.pk, user=self.diger)
        with self.assertRaises(IslemHatasi) as yok:
            delete_user_item(999999, user=self.diger)
        self.assertEqual(str(baskasi.exception), ILAN_YOK)
        self.assertEqual(str(yok.exception), str(baskasi.exception))
        self.assertTrue(LostItemListing.objects.filter(pk=ilan.pk).exists())
        self.assertEqual(len(self.diskteki_dosyalar()), 1)

    def test_guvenlik_gorevlisi_ilani_silemez(self):
        ilan = self.ilan_olustur()
        with self.assertRaises(IslemHatasi) as baglam:
            delete_user_item(ilan.pk, user=self.guvenlik)
        self.assertEqual(str(baglam.exception), ILAN_YOK)
        self.assertTrue(LostItemListing.objects.filter(pk=ilan.pk).exists())


class AttachLostImagesTests(KayipIlaniTestTabani):
    def test_yeni_ilanin_fotografi_saklanir(self):
        ilan = self.ilan_olustur()
        sonuc = attach_lost_images(ilan.pk, user=self.sahip, files=[png_dosyasi("a.png")])
        self.assertIsNone(sonuc)
        gorseller = list(LostItemImage.objects.filter(listing=ilan))
        self.assertEqual(len(gorseller), 1)
        self.assertEqual(len(self.diskteki_dosyalar()), 1)
        self.assertTrue(all(os.path.exists(g.image.path) for g in gorseller))

    def test_dosya_yoksa_hicbir_sey_yapilmaz(self):
        ilan = self.ilan_olustur()
        with self.assertNumQueries(0):
            self.assertIsNone(attach_lost_images(ilan.pk, user=self.sahip, files=[]))
            self.assertIsNone(attach_lost_images(ilan.pk, user=self.sahip, files=None))
        self.assertEqual(LostItemImage.objects.count(), 0)

    def test_baskasinin_ilani_ve_olmayan_ilan_ayni_mesaji_verir(self):
        ilan = self.ilan_olustur()
        with self.assertRaises(IslemHatasi) as baskasi:
            attach_lost_images(ilan.pk, user=self.diger, files=[png_dosyasi()])
        with self.assertRaises(IslemHatasi) as yok:
            attach_lost_images(999999, user=self.diger, files=[png_dosyasi()])
        self.assertEqual(str(baskasi.exception), ILAN_YOK)
        self.assertEqual(str(yok.exception), str(baskasi.exception))
        self.assertEqual(LostItemImage.objects.count(), 0)
        self.assertEqual(self.diskteki_dosyalar(), [])

    def test_sahip_olmayana_dosya_hatasi_sizdirilmaz(self):
        ilan = self.ilan_olustur()
        with self.assertRaises(IslemHatasi) as baglam:
            attach_lost_images(ilan.pk, user=self.diger, files=[bozuk_dosya()])
        self.assertEqual(str(baglam.exception), ILAN_YOK)

    def test_gecersiz_dosya_reddedilir(self):
        ilan = self.ilan_olustur()
        for dosya in (bozuk_dosya(), SimpleUploadedFile("x.gif", b"GIF89a", content_type="image/gif")):
            with self.subTest(ad=dosya.name):
                with self.assertRaises(IslemHatasi):
                    attach_lost_images(ilan.pk, user=self.sahip, files=[dosya])
        self.assertEqual(LostItemImage.objects.count(), 0)

    def test_ikinci_dosya_bozuksa_birincisi_de_kaydedilmez(self):
        ilan = self.ilan_olustur()
        with self.assertRaises(IslemHatasi):
            attach_lost_images(ilan.pk, user=self.sahip, files=[png_dosyasi("ilk.png"), bozuk_dosya("ikinci.png")])
        self.assertEqual(LostItemImage.objects.count(), 0)
        self.assertEqual(self.diskteki_dosyalar(), [])

    def test_tek_fotograf_kabul_edilir_ikincisi_reddedilir(self):
        ilan = self.ilan_olustur()
        with self.assertRaises(IslemHatasi) as baglam:
            attach_lost_images(ilan.pk, user=self.sahip, files=[png_dosyasi("a.png"), png_dosyasi("b.png")])
        self.assertEqual(str(baglam.exception), "Yalnızca bir fotoğraf yükleyebilirsiniz.")
        self.assertEqual(LostItemImage.objects.count(), 0)
        self.assertEqual(self.diskteki_dosyalar(), [])
        attach_lost_images(ilan.pk, user=self.sahip, files=[png_dosyasi("tek.png")])
        self.assertEqual(LostItemImage.objects.filter(listing=ilan).count(), 1)

    def test_tek_yeni_fotograf_eskilerin_yerine_gecer(self):
        ilan = self.ilan_olustur()
        self.gorsel_ekle(ilan, 4)
        with self.captureOnCommitCallbacks(execute=True):
            attach_lost_images(ilan.pk, user=self.sahip, files=[png_dosyasi("tek.png")])
        self.assertEqual(LostItemImage.objects.filter(listing=ilan).count(), 1)

    def test_yazim_ortasinda_hata_olursa_yarim_kayit_kalmaz(self):
        ilan = self.ilan_olustur()
        with mock.patch.object(
            store_lost, "_gorsel_ekle", side_effect=RuntimeError("disk dolu")
        ):
            with self.assertRaises(RuntimeError):
                attach_lost_images(ilan.pk, user=self.sahip, files=[png_dosyasi("a.png")])
        self.assertEqual(LostItemImage.objects.count(), 0)
        self.assertEqual(self.diskteki_dosyalar(), [])


class LostItemFindersTests(KayipIlaniTestTabani):
    def test_bos_liste_sorgusuz_bos_sozluk_doner(self):
        with self.assertNumQueries(0):
            self.assertEqual(lost_item_finders([]), {})
            self.assertEqual(lost_item_finders(()), {})
            self.assertEqual(lost_item_finders(None), {})

    def test_bulan_kisi_email_ve_ad_soyad_ile_doner(self):
        ilan = self.ilan_olustur()
        LostItemFinder.objects.create(listing=ilan, finder=self.bulan)
        self.assertEqual(
            lost_item_finders([ilan.pk]),
            {ilan.pk: {"email": "bulan@campus.test", "full_name": "Bulan Kişi"}},
        )

    def test_bulan_olmayan_ilan_icin_anahtar_yoktur(self):
        bulunan = self.ilan_olustur(item_name="Bulunan")
        bulunmayan = self.ilan_olustur(item_name="Bulunmayan")
        LostItemFinder.objects.create(listing=bulunan, finder=self.bulan)
        sonuc = lost_item_finders([bulunan.pk, bulunmayan.pk, 999999])
        self.assertEqual(set(sonuc), {bulunan.pk})

    def test_yalnizca_istenen_ilanlar_doner(self):
        a = self.ilan_olustur(item_name="A")
        b = self.ilan_olustur(item_name="B")
        LostItemFinder.objects.create(listing=a, finder=self.bulan)
        LostItemFinder.objects.create(listing=b, finder=self.diger)
        self.assertEqual(set(lost_item_finders([a.pk])), {a.pk})

    def test_birden_cok_kayitta_en_eski_bulan_secilir(self):
        ilan = self.ilan_olustur()
        sonraki = LostItemFinder.objects.create(listing=ilan, finder=self.diger)
        en_eski = LostItemFinder.objects.create(listing=ilan, finder=self.bulan)
        simdi = timezone.now()
        LostItemFinder.objects.filter(pk=en_eski.pk).update(created_at=simdi - timedelta(days=2))
        LostItemFinder.objects.filter(pk=sonraki.pk).update(created_at=simdi - timedelta(days=1))
        sonuc = lost_item_finders([ilan.pk])
        self.assertEqual(sonuc[ilan.pk]["email"], "bulan@campus.test")

    def test_ayni_zamanli_kayitlarda_kucuk_id_kazanir(self):
        ilan = self.ilan_olustur()
        ilk = LostItemFinder.objects.create(listing=ilan, finder=self.diger)
        ikinci = LostItemFinder.objects.create(listing=ilan, finder=self.bulan)
        LostItemFinder.objects.filter(pk__in=[ilk.pk, ikinci.pk]).update(created_at=timezone.now())
        self.assertEqual(lost_item_finders([ilan.pk])[ilan.pk]["email"], "diger@campus.test")

    def test_cok_ilan_icin_tek_sorgu_calisir(self):
        ilanlar = [self.ilan_olustur(item_name="İlan %d" % i) for i in range(4)]
        LostItemFinder.objects.create(listing=ilanlar[0], finder=self.bulan)
        LostItemFinder.objects.create(listing=ilanlar[0], finder=self.diger)  # aynı ilanda ikinci kayıt
        LostItemFinder.objects.create(listing=ilanlar[2], finder=self.diger)
        with self.assertNumQueries(1):
            sonuc = lost_item_finders(i.pk for i in ilanlar)  # üreteç de kabul edilir
            self.assertEqual(sonuc[ilanlar[0].pk]["full_name"], "Bulan Kişi")  # select_related: ek sorgu yok
            self.assertEqual(sonuc[ilanlar[2].pk]["full_name"], "Diğer Öğrenci")
        self.assertEqual(set(sonuc), {ilanlar[0].pk, ilanlar[2].pk})

    def test_found_item_sonrasi_bulan_sorgudan_gorunur(self):
        ilan = self.ilan_olustur()
        found_item(ilan.pk, user=self.bulan)
        self.assertEqual(lost_item_finders([ilan.pk])[ilan.pk]["email"], "bulan@campus.test")

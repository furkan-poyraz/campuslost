import inspect
import os
from datetime import timedelta
from io import BytesIO
from tempfile import TemporaryDirectory
from unittest import mock

from django.core.files.storage import FileSystemStorage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone
from PIL import Image

from accounts.models import User, UserRole
from campuslost import store_inventory, web_store
from campuslost.store_errors import IslemHatasi
from campuslost.store_inventory import delete_item, edit_item
from items.constants import ClaimStatus, InventoryStatus, ItemCategory
from items.models import ClaimRequest, FoundItemInventory


def png_bayt():
    tampon = BytesIO()
    Image.new("RGB", (2, 2), color="blue").save(tampon, format="PNG")
    return tampon.getvalue()


def png_dosyasi(ad="foto.png"):
    return SimpleUploadedFile(ad, png_bayt(), content_type="image/png")


class StoreInventoryTestBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.student = User.objects.create_user(
            email="ogrenci@campus.test", full_name="Ayşe Öğrenci", role=UserRole.STUDENT_STAFF
        )
        cls.other = User.objects.create_user(
            email="diger@campus.test", full_name="Can Diğer", role=UserRole.STUDENT_STAFF
        )
        cls.security = User.objects.create_user(
            email="guvenlik@campus.test", full_name="Görevli Güvenlik", role=UserRole.SECURITY
        )

    def setUp(self):
        # Repo içindeki media/ klasörüne yazılmaması için MEDIA_ROOT geçici dizine yönlendirilir.
        medya = TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(medya.cleanup)
        self.media_root = medya.name
        degisiklik = override_settings(MEDIA_ROOT=medya.name)
        degisiklik.enable()
        self.addCleanup(degisiklik.disable)

    def esya_olustur(self, **ayar):
        degerler = {
            "recorded_by": self.security,
            "item_name": "Mavi cüzdan",
            "category": ItemCategory.CUZDAN_KART,
            "found_location": "Kütüphane",
            "found_date": timezone.localdate(),
            "storage_code": "R-01",
            "description": "Mavi deri cüzdan",
            "secret_details": "İçinde öğrenci kartı var",
        }
        degerler.update(ayar)
        return FoundItemInventory.objects.create(**degerler)

    def alanlar(self, **ayar):
        degerler = {
            "item_name": "Siyah kulaklık",
            "category": ItemCategory.ELEKTRONIK,
            "found_location": "Yemekhane",
            "status": InventoryStatus.UNDER_REVIEW,
            "secret_details": "Sol kulaklıkta çizik var",
        }
        degerler.update(ayar)
        return degerler

    def yenile(self, nesne):
        return type(nesne).objects.get(pk=nesne.pk)

    def dosya_yolu(self, kayit):
        return os.path.join(self.media_root, *kayit.photo.name.split("/"))


class EditItemTests(StoreInventoryTestBase):
    def test_updates_editable_fields(self):
        esya = self.esya_olustur()
        sonuc = edit_item(esya.pk, actor=self.security, fields=self.alanlar(), new_images=[])
        self.assertIsNone(sonuc)
        esya = self.yenile(esya)
        self.assertEqual(esya.item_name, "Siyah kulaklık")
        self.assertEqual(esya.category, ItemCategory.ELEKTRONIK)
        self.assertEqual(esya.found_location, "Yemekhane")
        self.assertEqual(esya.status, InventoryStatus.UNDER_REVIEW)
        self.assertEqual(esya.secret_details, "Sol kulaklıkta çizik var")

    def test_leaves_other_fields_untouched(self):
        esya = self.esya_olustur()
        once = self.yenile(esya)
        edit_item(esya.pk, actor=self.security, fields=self.alanlar(), new_images=[])
        sonra = self.yenile(esya)
        for alan in ("inventory_code", "found_date", "storage_code", "description", "recorded_by_id", "created_at"):
            with self.subTest(alan=alan):
                self.assertEqual(getattr(sonra, alan), getattr(once, alan))

    def test_strips_text_fields(self):
        esya = self.esya_olustur()
        edit_item(
            esya.pk,
            actor=self.security,
            fields=self.alanlar(item_name="  Kulaklık  ", found_location="\tYemekhane\n", secret_details="  not  "),
            new_images=[],
        )
        esya = self.yenile(esya)
        self.assertEqual(
            (esya.item_name, esya.found_location, esya.secret_details), ("Kulaklık", "Yemekhane", "not")
        )

    def test_updates_updated_at(self):
        esya = self.esya_olustur()
        gecmis = timezone.now() - timedelta(days=1)
        FoundItemInventory.objects.filter(pk=esya.pk).update(updated_at=gecmis)
        edit_item(esya.pk, actor=self.security, fields=self.alanlar(), new_images=[])
        self.assertGreater(self.yenile(esya).updated_at, gecmis)

    def test_allows_clearing_secret_details(self):
        esya = self.esya_olustur()
        edit_item(esya.pk, actor=self.security, fields=self.alanlar(secret_details="   "), new_images=[])
        self.assertEqual(self.yenile(esya).secret_details, "")

    def test_accepts_editable_inventory_statuses(self):
        esya = self.esya_olustur()
        for durum in (InventoryStatus.PENDING, InventoryStatus.ACTIVE, InventoryStatus.UNDER_REVIEW):
            with self.subTest(durum=durum):
                edit_item(esya.pk, actor=self.security, fields=self.alanlar(status=durum), new_images=[])
                self.assertEqual(self.yenile(esya).status, durum)

    def test_edit_can_mark_item_found_and_then_locks_further_edits(self):
        esya = self.esya_olustur()
        edit_item(esya.pk, actor=self.security, fields=self.alanlar(status=InventoryStatus.FOUND), new_images=[])
        esya = self.yenile(esya)
        self.assertEqual(esya.status, InventoryStatus.FOUND)
        self.assertIsNotNone(esya.found_at)

        with self.assertRaisesMessage(IslemHatasi, "Teslim edilmiş envanter kaydı düzenlenemez."):
            edit_item(esya.pk, actor=self.security, fields=self.alanlar(status=InventoryStatus.ACTIVE), new_images=[])
        self.assertEqual(self.yenile(esya).status, InventoryStatus.FOUND)

    def test_edit_cannot_mark_item_delivered(self):
        esya = self.esya_olustur()
        with self.assertRaisesMessage(IslemHatasi, "yalnızca onaylı talep teslim edilirken"):
            edit_item(
                esya.pk,
                actor=self.security,
                fields=self.alanlar(status=InventoryStatus.DELIVERED),
                new_images=[],
            )
        esya = self.yenile(esya)
        self.assertEqual(esya.status, InventoryStatus.PENDING)
        self.assertIsNone(esya.delivered_at)

    def test_delivered_item_cannot_be_edited_or_reopened(self):
        esya = self.esya_olustur(
            status=InventoryStatus.DELIVERED,
            delivered_at=timezone.now(),
        )
        with self.assertRaisesMessage(IslemHatasi, "Teslim edilmiş envanter kaydı düzenlenemez."):
            edit_item(
                esya.pk,
                actor=self.security,
                fields=self.alanlar(status=InventoryStatus.PENDING, item_name="Yeni ad"),
                new_images=[],
            )
        esya = self.yenile(esya)
        self.assertEqual(esya.status, InventoryStatus.DELIVERED)
        self.assertEqual(esya.item_name, "Mavi cüzdan")
        self.assertIsNotNone(esya.delivered_at)

    def test_accepts_every_category(self):
        esya = self.esya_olustur()
        for kategori in ItemCategory.values:
            with self.subTest(kategori=kategori):
                edit_item(esya.pk, actor=self.security, fields=self.alanlar(category=kategori), new_images=[])
                self.assertEqual(self.yenile(esya).category, kategori)

    def test_rejects_student_actor(self):
        esya = self.esya_olustur()
        with self.assertRaisesMessage(IslemHatasi, "yalnızca Güvenlik Görevlisi"):
            edit_item(esya.pk, actor=self.student, fields=self.alanlar(), new_images=[])
        self.assertEqual(self.yenile(esya).item_name, "Mavi cüzdan")

    def test_rejects_missing_item(self):
        with self.assertRaisesMessage(IslemHatasi, "Eşya bulunamadı."):
            edit_item(999999, actor=self.security, fields=self.alanlar(), new_images=[])

    def test_rejects_blank_item_name(self):
        esya = self.esya_olustur()
        for bos in ("", "   ", None):
            with self.subTest(deger=bos):
                with self.assertRaisesMessage(IslemHatasi, "Eşya adı boş olamaz."):
                    edit_item(esya.pk, actor=self.security, fields=self.alanlar(item_name=bos), new_images=[])
        self.assertEqual(self.yenile(esya).item_name, "Mavi cüzdan")

    def test_rejects_blank_found_location(self):
        esya = self.esya_olustur()
        for bos in ("", "  \n ", None):
            with self.subTest(deger=bos):
                with self.assertRaisesMessage(IslemHatasi, "Bulunma yeri boş olamaz."):
                    edit_item(esya.pk, actor=self.security, fields=self.alanlar(found_location=bos), new_images=[])
        self.assertEqual(self.yenile(esya).found_location, "Kütüphane")

    def test_rejects_too_long_name_and_location(self):
        esya = self.esya_olustur()
        with self.assertRaisesMessage(IslemHatasi, "en fazla 140"):
            edit_item(esya.pk, actor=self.security, fields=self.alanlar(item_name="a" * 141), new_images=[])
        with self.assertRaisesMessage(IslemHatasi, "en fazla 140"):
            edit_item(esya.pk, actor=self.security, fields=self.alanlar(found_location="a" * 141), new_images=[])
        edit_item(esya.pk, actor=self.security, fields=self.alanlar(item_name="a" * 140), new_images=[])

    def test_rejects_invalid_category(self):
        esya = self.esya_olustur()
        for gecersiz in ("Uzay Gemisi", "", None, "Cüzdan"):  # "Cüzdan" şablon değeridir, ana kategori değil
            with self.subTest(deger=gecersiz):
                with self.assertRaisesMessage(IslemHatasi, "Geçerli bir kategori"):
                    edit_item(esya.pk, actor=self.security, fields=self.alanlar(category=gecersiz), new_images=[])
        self.assertEqual(self.yenile(esya).category, ItemCategory.CUZDAN_KART)

    def test_rejects_invalid_status(self):
        esya = self.esya_olustur()
        for gecersiz in ("Kayıp", "", None):
            with self.subTest(deger=gecersiz):
                with self.assertRaisesMessage(IslemHatasi, "Geçerli bir durum"):
                    edit_item(esya.pk, actor=self.security, fields=self.alanlar(status=gecersiz), new_images=[])
        self.assertEqual(self.yenile(esya).status, InventoryStatus.PENDING)

    def test_missing_field_keys_are_rejected_not_crashed(self):
        esya = self.esya_olustur()
        with self.assertRaises(IslemHatasi):
            edit_item(esya.pk, actor=self.security, fields={}, new_images=[])

    def test_no_images_keeps_existing_photo(self):
        esya = self.esya_olustur(photo=png_dosyasi())
        eski_ad = esya.photo.name
        with self.captureOnCommitCallbacks(execute=True) as cagrilar:
            edit_item(esya.pk, actor=self.security, fields=self.alanlar(), new_images=[])
        self.assertEqual(cagrilar, [])
        esya = self.yenile(esya)
        self.assertEqual(esya.photo.name, eski_ad)
        self.assertTrue(os.path.exists(self.dosya_yolu(esya)))

    def test_remove_photo_clears_field_and_deletes_file_on_commit(self):
        esya = self.esya_olustur(photo=png_dosyasi())
        eski_yol = self.dosya_yolu(esya)
        with self.captureOnCommitCallbacks(execute=True) as cagrilar:
            edit_item(
                esya.pk,
                actor=self.security,
                fields=self.alanlar(),
                new_images=[],
                remove_image=True,
            )
        self.assertEqual(len(cagrilar), 1)
        esya = self.yenile(esya)
        self.assertFalse(esya.photo)
        self.assertFalse(os.path.exists(eski_yol))

    def test_remove_photo_file_is_kept_until_commit(self):
        esya = self.esya_olustur(photo=png_dosyasi())
        eski_yol = self.dosya_yolu(esya)
        with self.captureOnCommitCallbacks(execute=False) as cagrilar:
            edit_item(
                esya.pk,
                actor=self.security,
                fields=self.alanlar(),
                new_images=[],
                remove_image=True,
            )
        self.assertEqual(len(cagrilar), 1)
        self.assertTrue(os.path.exists(eski_yol))

    def test_new_images_none_is_treated_as_empty(self):
        esya = self.esya_olustur()
        edit_item(esya.pk, actor=self.security, fields=self.alanlar(), new_images=None)
        self.assertEqual(self.yenile(esya).item_name, "Siyah kulaklık")

    def test_saves_single_new_photo(self):
        esya = self.esya_olustur()
        with self.captureOnCommitCallbacks(execute=True) as cagrilar:
            edit_item(esya.pk, actor=self.security, fields=self.alanlar(), new_images=[png_dosyasi("kulaklik.png")])
        self.assertEqual(cagrilar, [])  # silinecek eski dosya yok
        esya = self.yenile(esya)
        self.assertTrue(esya.photo.name.startswith("found_items/"))
        self.assertTrue(os.path.exists(self.dosya_yolu(esya)))

    def test_new_photo_replaces_old_and_removes_old_file_on_commit(self):
        esya = self.esya_olustur(photo=png_dosyasi("eski.png"))
        eski_yol = self.dosya_yolu(esya)
        self.assertTrue(os.path.exists(eski_yol))
        with self.captureOnCommitCallbacks(execute=True) as cagrilar:
            edit_item(esya.pk, actor=self.security, fields=self.alanlar(), new_images=[png_dosyasi("yeni.png")])
        self.assertEqual(len(cagrilar), 1)
        esya = self.yenile(esya)
        yeni_yol = self.dosya_yolu(esya)
        self.assertNotEqual(yeni_yol, eski_yol)
        self.assertTrue(os.path.exists(yeni_yol))
        self.assertFalse(os.path.exists(eski_yol))

    def test_old_file_is_kept_until_commit(self):
        esya = self.esya_olustur(photo=png_dosyasi("eski.png"))
        eski_yol = self.dosya_yolu(esya)
        with self.captureOnCommitCallbacks(execute=False) as cagrilar:
            edit_item(esya.pk, actor=self.security, fields=self.alanlar(), new_images=[png_dosyasi("yeni.png")])
        self.assertEqual(len(cagrilar), 1)
        self.assertTrue(os.path.exists(eski_yol))

    def test_old_file_delete_failure_is_swallowed(self):
        esya = self.esya_olustur(photo=png_dosyasi("eski.png"))
        with mock.patch.object(FileSystemStorage, "delete", side_effect=OSError("kilitli")):
            with self.assertLogs("campuslost.store_inventory", level="WARNING"):
                with self.captureOnCommitCallbacks(execute=True):
                    edit_item(
                        esya.pk, actor=self.security, fields=self.alanlar(), new_images=[png_dosyasi("yeni.png")]
                    )
        esya = self.yenile(esya)
        self.assertEqual(esya.item_name, "Siyah kulaklık")
        self.assertIn("yeni", esya.photo.name)

    def test_rejects_two_images(self):
        esya = self.esya_olustur(photo=png_dosyasi("eski.png"))
        eski_ad = esya.photo.name
        with self.assertRaisesMessage(IslemHatasi, "Yalnızca bir fotoğraf"):
            edit_item(
                esya.pk,
                actor=self.security,
                fields=self.alanlar(),
                new_images=[png_dosyasi("bir.png"), png_dosyasi("iki.png")],
            )
        esya = self.yenile(esya)
        self.assertEqual(esya.photo.name, eski_ad)
        self.assertEqual(esya.item_name, "Mavi cüzdan")
        self.assertEqual(sorted(os.listdir(os.path.dirname(self.dosya_yolu(esya)))), [os.path.basename(eski_ad)])

    def test_rejects_corrupt_image_and_keeps_record_unchanged(self):
        esya = self.esya_olustur(photo=png_dosyasi("eski.png"))
        eski_ad = esya.photo.name
        bozuk = SimpleUploadedFile("bozuk.png", b"bu bir gorsel degil", content_type="image/png")
        with self.assertRaisesMessage(IslemHatasi, "görsel olarak doğrulanamadı"):
            edit_item(esya.pk, actor=self.security, fields=self.alanlar(), new_images=[bozuk])
        esya = self.yenile(esya)
        self.assertEqual(esya.photo.name, eski_ad)
        self.assertEqual(esya.item_name, "Mavi cüzdan")
        self.assertTrue(os.path.exists(self.dosya_yolu(esya)))

    def test_rejects_unsupported_extension(self):
        esya = self.esya_olustur()
        metin = SimpleUploadedFile("not.txt", b"merhaba", content_type="text/plain")
        with self.assertRaisesMessage(IslemHatasi, "Desteklenmeyen dosya formatı"):
            edit_item(esya.pk, actor=self.security, fields=self.alanlar(), new_images=[metin])
        self.assertFalse(self.yenile(esya).photo)

    @override_settings(MAX_PHOTO_UPLOAD_SIZE_BYTES=10)
    def test_rejects_oversized_image(self):
        esya = self.esya_olustur()
        with self.assertRaisesMessage(IslemHatasi, "5 MB"):
            edit_item(esya.pk, actor=self.security, fields=self.alanlar(), new_images=[png_dosyasi()])
        self.assertFalse(self.yenile(esya).photo)

    def test_rejects_image_content_in_disallowed_format(self):
        esya = self.esya_olustur()
        tampon = BytesIO()
        Image.new("RGB", (2, 2)).save(tampon, format="GIF")
        gif_png_adli = SimpleUploadedFile("sahte.png", tampon.getvalue(), content_type="image/png")
        with self.assertRaisesMessage(IslemHatasi, "geçerli bir JPG, PNG veya WEBP"):
            edit_item(esya.pk, actor=self.security, fields=self.alanlar(), new_images=[gif_png_adli])

    def test_accepts_str_enum_members_for_category_and_status(self):
        esya = self.esya_olustur()
        edit_item(
            esya.pk,
            actor=self.security,
            fields=self.alanlar(category=ItemCategory.ANAHTAR, status=InventoryStatus.UNDER_REVIEW),
            new_images=[],
        )
        esya = self.yenile(esya)
        self.assertEqual((esya.category, esya.status), ("Anahtar", "İnceleniyor"))

    def test_does_not_touch_other_items_or_claims(self):
        esya, baska = self.esya_olustur(), self.esya_olustur(item_name="Kırmızı anahtarlık")
        talep = ClaimRequest.objects.create(item=esya, user=self.student, proof_text="x" * 25)
        edit_item(esya.pk, actor=self.security, fields=self.alanlar(), new_images=[])
        self.assertEqual(self.yenile(baska).item_name, "Kırmızı anahtarlık")
        self.assertEqual(self.yenile(talep).status, ClaimStatus.PENDING)


class DeleteItemTests(StoreInventoryTestBase):
    def test_deletes_item(self):
        esya = self.esya_olustur()
        self.assertIsNone(delete_item(esya.pk, actor=self.security))
        self.assertFalse(FoundItemInventory.objects.filter(pk=esya.pk).exists())

    def test_deletes_only_target_item(self):
        esya, baska = self.esya_olustur(), self.esya_olustur(item_name="Kırmızı anahtarlık")
        delete_item(esya.pk, actor=self.security)
        self.assertTrue(FoundItemInventory.objects.filter(pk=baska.pk).exists())

    def test_cascades_claims_but_keeps_users(self):
        esya, baska = self.esya_olustur(), self.esya_olustur(item_name="Kırmızı anahtarlık")
        ClaimRequest.objects.create(item=esya, user=self.student, proof_text="x" * 25)
        ClaimRequest.objects.create(item=esya, user=self.other, proof_text="y" * 25, status=ClaimStatus.REJECTED)
        korunan = ClaimRequest.objects.create(item=baska, user=self.student, proof_text="z" * 25)
        delete_item(esya.pk, actor=self.security)
        self.assertEqual(list(ClaimRequest.objects.values_list("pk", flat=True)), [korunan.pk])
        self.assertTrue(User.objects.filter(pk=self.student.pk).exists())
        self.assertTrue(User.objects.filter(pk=self.other.pk).exists())

    def test_rejects_student_actor(self):
        esya = self.esya_olustur()
        with self.assertRaisesMessage(IslemHatasi, "yalnızca Güvenlik Görevlisi"):
            delete_item(esya.pk, actor=self.student)
        self.assertTrue(FoundItemInventory.objects.filter(pk=esya.pk).exists())

    def test_rejects_missing_item(self):
        with self.assertRaisesMessage(IslemHatasi, "Eşya bulunamadı."):
            delete_item(999999, actor=self.security)

    def test_second_delete_reports_missing_item(self):
        esya = self.esya_olustur()
        delete_item(esya.pk, actor=self.security)
        with self.assertRaisesMessage(IslemHatasi, "Eşya bulunamadı."):
            delete_item(esya.pk, actor=self.security)

    def test_removes_photo_file_on_commit(self):
        esya = self.esya_olustur(photo=png_dosyasi())
        yol = self.dosya_yolu(esya)
        self.assertTrue(os.path.exists(yol))
        with self.captureOnCommitCallbacks(execute=True) as cagrilar:
            delete_item(esya.pk, actor=self.security)
        self.assertEqual(len(cagrilar), 1)
        self.assertFalse(os.path.exists(yol))

    def test_photo_file_is_kept_until_commit(self):
        esya = self.esya_olustur(photo=png_dosyasi())
        yol = self.dosya_yolu(esya)
        with self.captureOnCommitCallbacks(execute=False) as cagrilar:
            delete_item(esya.pk, actor=self.security)
        self.assertEqual(len(cagrilar), 1)
        self.assertTrue(os.path.exists(yol))

    def test_item_without_photo_registers_no_cleanup(self):
        esya = self.esya_olustur()
        with self.captureOnCommitCallbacks(execute=True) as cagrilar:
            delete_item(esya.pk, actor=self.security)
        self.assertEqual(cagrilar, [])

    def test_photo_delete_failure_is_swallowed(self):
        esya = self.esya_olustur(photo=png_dosyasi())
        with mock.patch.object(FileSystemStorage, "delete", side_effect=OSError("kilitli")):
            with self.assertLogs("campuslost.store_inventory", level="WARNING"):
                with self.captureOnCommitCallbacks(execute=True):
                    delete_item(esya.pk, actor=self.security)
        self.assertFalse(FoundItemInventory.objects.filter(pk=esya.pk).exists())

    def test_failed_delete_keeps_photo_file(self):
        esya = self.esya_olustur(photo=png_dosyasi())
        yol = self.dosya_yolu(esya)
        with self.captureOnCommitCallbacks(execute=True) as cagrilar:
            with self.assertRaises(IslemHatasi):
                delete_item(esya.pk, actor=self.student)
        self.assertEqual(cagrilar, [])
        self.assertTrue(os.path.exists(yol))


class BridgeContractTests(TestCase):
    def test_signatures_match_web_store(self):
        for ad in ("edit_item", "delete_item"):
            with self.subTest(islev=ad):
                self.assertEqual(
                    inspect.signature(getattr(store_inventory, ad)), inspect.signature(getattr(web_store, ad))
                )

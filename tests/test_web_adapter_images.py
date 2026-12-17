"""campuslost.web_adapter: kayıp ilanlarının images alanı (LostItemImage -> [{url}]) ve N+1 yokluğu."""

from datetime import timedelta
from io import BytesIO
from tempfile import TemporaryDirectory

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from PIL import Image

from accounts.models import User, UserRole
from campuslost import web_adapter
from items.constants import ItemCategory
from items.models import LostItemImage, LostItemListing

SORGU_SAYISI = 2  # 1 ilan sorgusu (owner join'li) + 1 prefetch_related("images") sorgusu


def png_dosyasi(ad="foto.png", renk="blue"):
    """Doğrulamadan geçen küçük bir PNG yüklemesi."""
    tampon = BytesIO()
    Image.new("RGB", (2, 2), color=renk).save(tampon, format="PNG")
    return SimpleUploadedFile(ad, tampon.getvalue(), content_type="image/png")


class KayipIlaniGorselTestTabani(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.sahip = User.objects.create_user(
            email="sahip@campus.test", full_name="İlan Sahibi", role=UserRole.STUDENT_STAFF
        )
        cls.diger = User.objects.create_user(
            email="diger@campus.test", full_name="Diğer Öğrenci", role=UserRole.STUDENT_STAFF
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

    def gorsel_ekle(self, ilan, adet=1, onek="foto"):
        """İlana doğrudan fotoğraf kaydı ekler; oluşturulma sırasıyla döner."""
        return [
            LostItemImage.objects.create(listing=ilan, image=png_dosyasi("%s%d.png" % (onek, i)))
            for i in range(adet)
        ]

    def sozluk(self, ilan, user=None):
        """kullanici_kayip_ilanlari çıktısında ilanın sözlüğü."""
        for kayit in web_adapter.kullanici_kayip_ilanlari(user or ilan.owner):
            if kayit["id"] == ilan.pk:
                return kayit
        self.fail("İlan listede yok.")


class KayipGorselListesiTests(KayipIlaniGorselTestTabani):
    def test_listing_without_images_has_empty_list(self):
        ilan = self.ilan_olustur()
        self.assertEqual(self.sozluk(ilan)["images"], [])

    def test_listing_with_one_image_has_single_url_entry(self):
        ilan = self.ilan_olustur()
        (gorsel,) = self.gorsel_ekle(ilan, 1)
        self.assertEqual(self.sozluk(ilan)["images"], [{"url": "/media/" + gorsel.image.name}])

    def test_listing_with_three_images_lists_all_in_id_order(self):
        ilan = self.ilan_olustur()
        gorseller = self.gorsel_ekle(ilan, 3)
        beklenen = [{"url": "/media/" + g.image.name} for g in sorted(gorseller, key=lambda g: g.pk)]
        self.assertEqual(self.sozluk(ilan)["images"], beklenen)
        self.assertEqual(len(beklenen), 3)

    def test_url_format_is_media_url_plus_lost_items_path(self):
        ilan = self.ilan_olustur()
        (gorsel,) = self.gorsel_ekle(ilan, 1, onek="harita")
        (giris,) = self.sozluk(ilan)["images"]
        self.assertEqual(set(giris), {"url"})
        self.assertTrue(giris["url"].startswith("/media/lost_items/"), giris["url"])
        self.assertTrue(giris["url"].endswith(".png"), giris["url"])
        self.assertEqual(giris["url"], gorsel.image.url)

    def test_order_follows_id_not_creation_time_or_name(self):
        ilan = self.ilan_olustur()
        ilk = LostItemImage.objects.create(listing=ilan, image=png_dosyasi("z-son-ad.png"))
        ikinci = LostItemImage.objects.create(listing=ilan, image=png_dosyasi("a-ilk-ad.png"))
        # created_at ters çevrilse bile sıra id'ye göre kalır
        LostItemImage.objects.filter(pk=ilk.pk).update(created_at=timezone.now() + timedelta(days=1))
        urller = [g["url"] for g in self.sozluk(ilan)["images"]]
        self.assertEqual(urller, ["/media/" + ilk.image.name, "/media/" + ikinci.image.name])

    def test_url_never_contains_comma(self):
        ilan = self.ilan_olustur()
        LostItemImage.objects.create(listing=ilan, image="lost_items/2026/11/a,b.png")  # galeri JS'i split(',') yapar
        (giris,) = self.sozluk(ilan)["images"]
        self.assertNotIn(",", giris["url"])
        self.assertEqual(giris["url"], "/media/lost_items/2026/11/a%2Cb.png")

    def test_other_listings_images_do_not_leak(self):
        benim = self.ilan_olustur(item_name="Benim ilanım")
        baskasi = self.ilan_olustur(item_name="Aynı kullanıcının diğer ilanı")
        yabanci = self.ilan_olustur(owner=self.diger, item_name="Başka öğrencinin ilanı")
        benim_g = self.gorsel_ekle(benim, 1, onek="benim")
        baskasi_g = self.gorsel_ekle(baskasi, 2, onek="baska")
        yabanci_g = self.gorsel_ekle(yabanci, 3, onek="yabanci")

        sozlukler = {k["id"]: k for k in web_adapter.kullanici_kayip_ilanlari(self.sahip)}
        self.assertEqual(set(sozlukler), {benim.pk, baskasi.pk})  # başka kullanıcının ilanı listede yok
        self.assertEqual(
            [g["url"] for g in sozlukler[benim.pk]["images"]], ["/media/" + g.image.name for g in benim_g]
        )
        self.assertEqual(
            [g["url"] for g in sozlukler[baskasi.pk]["images"]], ["/media/" + g.image.name for g in baskasi_g]
        )
        tum_urller = {g["url"] for k in sozlukler.values() for g in k["images"]}
        self.assertTrue(tum_urller.isdisjoint("/media/" + g.image.name for g in yabanci_g))

        # diğer kullanıcının listesinde yalnızca kendi görselleri var
        diger_liste = web_adapter.kullanici_kayip_ilanlari(self.diger)
        self.assertEqual([k["id"] for k in diger_liste], [yabanci.pk])
        self.assertEqual(
            [g["url"] for g in diger_liste[0]["images"]], ["/media/" + g.image.name for g in yabanci_g]
        )

    def test_empty_image_field_is_skipped_without_error(self):
        ilan = self.ilan_olustur()
        LostItemImage.objects.create(listing=ilan, image="")
        (gecerli,) = self.gorsel_ekle(ilan, 1)
        self.assertEqual(self.sozluk(ilan)["images"], [{"url": "/media/" + gecerli.image.name}])

    def test_only_empty_image_gives_empty_list(self):
        ilan = self.ilan_olustur()
        LostItemImage.objects.create(listing=ilan, image="")
        self.assertEqual(self.sozluk(ilan)["images"], [])

    def test_image_file_missing_on_disk_does_not_raise(self):
        ilan = self.ilan_olustur()
        (gorsel,) = self.gorsel_ekle(ilan, 1)
        gorsel.image.storage.delete(gorsel.image.name)  # dosya diskten silindi, kayıt duruyor
        self.assertEqual(self.sozluk(ilan)["images"], [{"url": "/media/" + gorsel.image.name}])

    def test_template_contract_keys_are_unchanged(self):
        ilan = self.ilan_olustur()
        self.gorsel_ekle(ilan, 1)
        sozluk = self.sozluk(ilan)
        self.assertEqual(
            set(sozluk),
            {
                "id", "title", "category", "ana_kategori", "location", "lost_date", "description",
                "created_at", "status", "status_value", "found_at", "auto_delete_at",
                "is_admin_post", "owner", "found_by", "images",
            },
        )
        self.assertIsInstance(sozluk["images"], list)
        self.assertTrue(all(set(g) == {"url"} for g in sozluk["images"]))

    def test_images_survive_in_memory_filter(self):
        ilan = self.ilan_olustur(item_name="Süzülecek defter")
        (gorsel,) = self.gorsel_ekle(ilan, 1)
        liste = web_adapter.kullanici_kayip_ilanlari(self.sahip)
        suzulen = web_adapter.kayip_ilanlari_suz(liste, q="defter")
        self.assertEqual([k["images"] for k in suzulen], [[{"url": "/media/" + gorsel.image.name}]])

    def test_ilan_kayip_works_without_prefetch(self):
        ilan = self.ilan_olustur()
        gorseller = self.gorsel_ekle(ilan, 2)
        sozluk = web_adapter.ilan_kayip(LostItemListing.objects.select_related("owner").get(pk=ilan.pk))
        self.assertEqual([g["url"] for g in sozluk["images"]], ["/media/" + g.image.name for g in gorseller])


class KayipGorselSorguSayisiTests(KayipIlaniGorselTestTabani):
    def ilanlar_olustur(self, adet, gorsel_sayisi=2):
        for sira in range(adet):
            ilan = self.ilan_olustur(item_name="İlan %d" % sira)
            self.gorsel_ekle(ilan, gorsel_sayisi, onek="i%d" % sira)

    def test_query_count_is_two_for_one_listing(self):
        self.ilanlar_olustur(1)
        with self.assertNumQueries(SORGU_SAYISI):
            sonuc = web_adapter.kullanici_kayip_ilanlari(self.sahip)
        self.assertEqual(len(sonuc), 1)

    def test_query_count_is_independent_of_listing_count(self):
        for toplam in (1, 3, 8):
            LostItemListing.objects.all().delete()
            self.ilanlar_olustur(toplam)
            with self.subTest(ilan_sayisi=toplam):
                with self.assertNumQueries(SORGU_SAYISI):
                    sonuc = web_adapter.kullanici_kayip_ilanlari(self.sahip)
                self.assertEqual(len(sonuc), toplam)
                self.assertTrue(all(len(k["images"]) == 2 for k in sonuc))

    def test_query_count_is_independent_of_image_count(self):
        ilan = self.ilan_olustur()
        self.gorsel_ekle(ilan, 5)
        with self.assertNumQueries(SORGU_SAYISI):
            sonuc = web_adapter.kullanici_kayip_ilanlari(self.sahip)
        self.assertEqual(len(sonuc[0]["images"]), 5)

    def test_listings_without_images_still_use_two_queries(self):
        for sira in range(4):
            self.ilan_olustur(item_name="Görselsiz %d" % sira)
        with self.assertNumQueries(SORGU_SAYISI):
            sonuc = web_adapter.kullanici_kayip_ilanlari(self.sahip)
        self.assertEqual([k["images"] for k in sonuc], [[]] * 4)

    def test_no_listings_costs_a_single_query(self):
        with self.assertNumQueries(1):
            self.assertEqual(web_adapter.kullanici_kayip_ilanlari(self.sahip), [])

    def test_without_prefetch_queries_grow_with_listing_count(self):
        """Kontrol: prefetch olmasaydı sorgu sayısı ilanla artardı; yukarıdaki sabit sayı testlerinin anlamlı olduğunu gösterir."""
        self.ilanlar_olustur(5)
        with CaptureQueriesContext(connection) as ctx:
            kayitlar = LostItemListing.objects.filter(owner=self.sahip).select_related("owner")
            for kayit in kayitlar:
                web_adapter.ilan_kayip(kayit)
        self.assertGreaterEqual(len(ctx.captured_queries), 1 + 5)

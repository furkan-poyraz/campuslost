import inspect
from datetime import timedelta
from io import BytesIO
from tempfile import TemporaryDirectory
from unittest import mock

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError
from django.test import TestCase, override_settings
from django.utils import timezone
from PIL import Image

from accounts.models import User, UserRole
from campuslost import store_claims, web_store
from campuslost.store_claims import (
    approve_claim,
    claim_item,
    claimed_item_ids,
    deliver_claim,
    list_claim_requests,
    list_user_claims,
    reject_claim,
)
from campuslost.store_errors import IslemHatasi
from items.constants import ClaimStatus, InventoryStatus, ItemCategory
from items.models import ClaimRequest, FoundItemInventory

KANIT = "Kılıfın içinde mavi bir toka var ve ekranda çizik bulunuyor."


def png_dosyasi(ad="foto.png"):
    tampon = BytesIO()
    Image.new("RGB", (2, 2), color="blue").save(tampon, format="PNG")
    return SimpleUploadedFile(ad, tampon.getvalue(), content_type="image/png")


class StoreClaimsTestBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.student = User.objects.create_user(
            email="ogrenci@campus.test", full_name="Ayşe Öğrenci", role=UserRole.STUDENT_STAFF
        )
        cls.other = User.objects.create_user(
            email="diger@campus.test", full_name="Can Diğer", role=UserRole.STUDENT_STAFF
        )
        cls.third = User.objects.create_user(
            email="ucuncu@campus.test", full_name="Elif Üçüncü", role=UserRole.STUDENT_STAFF
        )
        cls.security = User.objects.create_user(
            email="guvenlik@campus.test", full_name="Görevli Güvenlik", role=UserRole.SECURITY
        )

    def setUp(self):
        # Repo içindeki media/ klasörüne yazılmaması için MEDIA_ROOT geçici dizine yönlendirilir.
        medya = TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(medya.cleanup)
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

    def talep_olustur(self, esya, user, durum=ClaimStatus.PENDING, kanit=KANIT):
        return ClaimRequest.objects.create(item=esya, user=user, proof_text=kanit, status=durum)

    def yenile(self, nesne):
        return type(nesne).objects.get(pk=nesne.pk)


class ClaimItemTests(StoreClaimsTestBase):
    def test_creates_pending_claim_and_returns_id(self):
        esya = self.esya_olustur()
        talep_id = claim_item(esya.pk, user=self.student, proof_text=KANIT)
        self.assertIsInstance(talep_id, int)
        talep = ClaimRequest.objects.get(pk=talep_id)
        self.assertEqual(talep.item_id, esya.pk)
        self.assertEqual(talep.user_id, self.student.pk)
        self.assertEqual(talep.status, ClaimStatus.PENDING)
        self.assertEqual(talep.proof_text, KANIT)

    def test_claim_moves_pending_inventory_to_under_review(self):
        esya = self.esya_olustur()
        claim_item(esya.pk, user=self.student, proof_text=KANIT)
        self.assertEqual(self.yenile(esya).status, InventoryStatus.UNDER_REVIEW)

    def test_strips_proof_text_before_saving(self):
        esya = self.esya_olustur()
        talep_id = claim_item(esya.pk, user=self.student, proof_text="   " + KANIT + "  \n")
        self.assertEqual(ClaimRequest.objects.get(pk=talep_id).proof_text, KANIT)

    def test_rejects_proof_shorter_than_20_characters(self):
        esya = self.esya_olustur()
        with self.assertRaisesMessage(IslemHatasi, "en az 20 karakter"):
            claim_item(esya.pk, user=self.student, proof_text="x" * 19)
        self.assertFalse(ClaimRequest.objects.exists())

    def test_proof_length_is_measured_after_strip(self):
        esya = self.esya_olustur()
        with self.assertRaises(IslemHatasi):
            claim_item(esya.pk, user=self.student, proof_text="  " + "x" * 19 + "  ")
        with self.assertRaises(IslemHatasi):
            claim_item(esya.pk, user=self.student, proof_text=" " * 30)
        with self.assertRaises(IslemHatasi):
            claim_item(esya.pk, user=self.student, proof_text=None)
        self.assertFalse(ClaimRequest.objects.exists())

    def test_accepts_exactly_20_characters(self):
        esya = self.esya_olustur()
        talep_id = claim_item(esya.pk, user=self.student, proof_text="x" * 20)
        self.assertTrue(ClaimRequest.objects.filter(pk=talep_id).exists())

    def test_rejects_missing_item(self):
        with self.assertRaisesMessage(IslemHatasi, "Eşya bulunamadı."):
            claim_item(999999, user=self.student, proof_text=KANIT)
        self.assertFalse(ClaimRequest.objects.exists())

    def test_rejects_delivered_item(self):
        esya = self.esya_olustur(status=InventoryStatus.DELIVERED)
        with self.assertRaisesMessage(IslemHatasi, "teslim edildi"):
            claim_item(esya.pk, user=self.student, proof_text=KANIT)
        self.assertFalse(ClaimRequest.objects.exists())

    def test_accepts_under_review_item(self):
        esya = self.esya_olustur(status=InventoryStatus.UNDER_REVIEW)
        talep_id = claim_item(esya.pk, user=self.student, proof_text=KANIT)
        self.assertEqual(ClaimRequest.objects.get(pk=talep_id).status, ClaimStatus.PENDING)

    def test_rejects_second_claim_by_same_user(self):
        esya = self.esya_olustur()
        claim_item(esya.pk, user=self.student, proof_text=KANIT)
        with self.assertRaisesMessage(IslemHatasi, "zaten bir sahiplik talebiniz"):
            claim_item(esya.pk, user=self.student, proof_text=KANIT)
        self.assertEqual(ClaimRequest.objects.filter(item=esya, user=self.student).count(), 1)

    def test_rejects_claim_for_owner_delivered_item(self):
        esya = self.esya_olustur(status=InventoryStatus.FOUND)
        with self.assertRaisesMessage(IslemHatasi, "zaten teslim edildi"):
            claim_item(esya.pk, user=self.student, proof_text=KANIT)
        self.assertFalse(ClaimRequest.objects.filter(item=esya).exists())

    def test_rejects_second_claim_even_after_rejection(self):
        esya = self.esya_olustur()
        self.talep_olustur(esya, self.student, durum=ClaimStatus.REJECTED)
        with self.assertRaisesMessage(IslemHatasi, "zaten bir sahiplik talebiniz"):
            claim_item(esya.pk, user=self.student, proof_text=KANIT)

    def test_different_users_can_claim_same_item(self):
        esya = self.esya_olustur()
        ilk = claim_item(esya.pk, user=self.student, proof_text=KANIT)
        ikinci = claim_item(esya.pk, user=self.other, proof_text=KANIT)
        self.assertNotEqual(ilk, ikinci)
        self.assertEqual(esya.claim_requests.count(), 2)

    def test_same_user_can_claim_different_items(self):
        birinci, ikinci = self.esya_olustur(), self.esya_olustur(item_name="Kırmızı anahtarlık")
        claim_item(birinci.pk, user=self.student, proof_text=KANIT)
        claim_item(ikinci.pk, user=self.student, proof_text=KANIT)
        self.assertEqual(ClaimRequest.objects.filter(user=self.student).count(), 2)

    def test_security_officer_cannot_claim(self):
        esya = self.esya_olustur()
        with self.assertRaisesMessage(IslemHatasi, "Güvenlik Görevlisi sahiplik talebi açamaz"):
            claim_item(esya.pk, user=self.security, proof_text=KANIT)
        self.assertFalse(ClaimRequest.objects.exists())

    def test_unique_constraint_race_becomes_islem_hatasi(self):
        esya = self.esya_olustur()
        with mock.patch.object(ClaimRequest.objects, "create", side_effect=IntegrityError("UNIQUE")):
            with self.assertRaisesMessage(IslemHatasi, "zaten bir sahiplik talebiniz"):
                claim_item(esya.pk, user=self.student, proof_text=KANIT)

    def test_race_with_deleted_item_reports_missing_item(self):
        esya = self.esya_olustur()
        gercek_filter = FoundItemInventory.objects.filter
        cagrilar = []

        def filtre(*args, **kwargs):
            cagrilar.append(1)
            # İlk sorgu eşyayı bulur; yarış sonrası yeniden denetimde eşya artık yoktur.
            return gercek_filter(*args, **kwargs) if len(cagrilar) == 1 else FoundItemInventory.objects.none()

        with mock.patch.object(FoundItemInventory.objects, "filter", side_effect=filtre):
            with mock.patch.object(ClaimRequest.objects, "create", side_effect=IntegrityError("FK")):
                with self.assertRaisesMessage(IslemHatasi, "Eşya bulunamadı."):
                    claim_item(esya.pk, user=self.student, proof_text=KANIT)


class ApproveClaimTests(StoreClaimsTestBase):
    def test_approves_claim_without_recording_physical_delivery(self):
        esya = self.esya_olustur()
        talep = self.talep_olustur(esya, self.student)
        self.assertIsNone(approve_claim(talep.pk, actor=self.security))
        self.assertEqual(self.yenile(talep).status, ClaimStatus.APPROVED)
        esya.refresh_from_db()
        self.assertEqual(esya.status, InventoryStatus.UNDER_REVIEW)
        self.assertIsNone(esya.delivered_at)

    def test_approving_rejects_other_pending_claims_of_same_item(self):
        esya = self.esya_olustur()
        hedef = self.talep_olustur(esya, self.student)
        bekleyen = self.talep_olustur(esya, self.other)
        eski_red = self.talep_olustur(esya, self.third, durum=ClaimStatus.REJECTED)
        approve_claim(hedef.pk, actor=self.security)
        self.assertEqual(self.yenile(hedef).status, ClaimStatus.APPROVED)
        self.assertEqual(self.yenile(bekleyen).status, ClaimStatus.REJECTED)
        self.assertEqual(
            self.yenile(bekleyen).rejection_reason,
            "Bu eşya için başka bir kullanıcının sahiplik talebi güvenlik görevlisi "
            "tarafından onaylanmıştır. Aynı eşya için birden fazla sahiplik talebi "
            "kabul edilemediğinden talebiniz reddedilmiştir.",
        )
        self.assertEqual(self.yenile(bekleyen).decided_by, self.security)
        self.assertIsNotNone(self.yenile(bekleyen).decided_at)
        self.assertEqual(self.yenile(eski_red).status, ClaimStatus.REJECTED)

    def test_approving_leaves_other_items_claims_untouched(self):
        esya, baska_esya = self.esya_olustur(), self.esya_olustur(item_name="Siyah kulaklık")
        hedef = self.talep_olustur(esya, self.student)
        baska_talep = self.talep_olustur(baska_esya, self.student)
        approve_claim(hedef.pk, actor=self.security)
        self.assertEqual(self.yenile(baska_talep).status, ClaimStatus.PENDING)
        self.assertEqual(self.yenile(baska_esya).status, InventoryStatus.PENDING)

    def test_approve_updates_updated_at_of_touched_rows_only(self):
        esya, baska_esya = self.esya_olustur(), self.esya_olustur(item_name="Siyah kulaklık")
        hedef = self.talep_olustur(esya, self.student)
        bekleyen = self.talep_olustur(esya, self.other)
        eski_red = self.talep_olustur(esya, self.third, durum=ClaimStatus.REJECTED)
        baska_talep = self.talep_olustur(baska_esya, self.student)
        gecmis = timezone.now() - timedelta(days=1)
        ClaimRequest.objects.update(updated_at=gecmis)
        FoundItemInventory.objects.update(updated_at=gecmis)
        approve_claim(hedef.pk, actor=self.security)
        self.assertGreater(self.yenile(hedef).updated_at, gecmis)
        self.assertGreater(self.yenile(bekleyen).updated_at, gecmis)
        self.assertGreater(self.yenile(esya).updated_at, gecmis)
        self.assertEqual(self.yenile(eski_red).updated_at, gecmis)
        self.assertEqual(self.yenile(baska_talep).updated_at, gecmis)
        self.assertEqual(self.yenile(baska_esya).updated_at, gecmis)

    def test_rejects_student_actor(self):
        esya = self.esya_olustur()
        talep = self.talep_olustur(esya, self.student)
        with self.assertRaisesMessage(IslemHatasi, "yalnızca Güvenlik Görevlisi"):
            approve_claim(talep.pk, actor=self.other)
        self.assertEqual(self.yenile(talep).status, ClaimStatus.PENDING)
        self.assertEqual(self.yenile(esya).status, InventoryStatus.PENDING)

    def test_rejects_missing_claim(self):
        with self.assertRaisesMessage(IslemHatasi, "Talep bulunamadı."):
            approve_claim(999999, actor=self.security)

    def test_cannot_approve_already_approved_claim(self):
        esya = self.esya_olustur()
        talep = self.talep_olustur(esya, self.student)
        approve_claim(talep.pk, actor=self.security)
        with self.assertRaisesMessage(IslemHatasi, "beklemedeki talepler"):
            approve_claim(talep.pk, actor=self.security)
        self.assertEqual(self.yenile(talep).status, ClaimStatus.APPROVED)

    def test_cannot_approve_rejected_claim(self):
        esya = self.esya_olustur()
        talep = self.talep_olustur(esya, self.student, durum=ClaimStatus.REJECTED)
        with self.assertRaisesMessage(IslemHatasi, "beklemedeki talepler"):
            approve_claim(talep.pk, actor=self.security)
        self.assertEqual(self.yenile(talep).status, ClaimStatus.REJECTED)
        self.assertEqual(self.yenile(esya).status, InventoryStatus.PENDING)

    def test_cannot_approve_rejected_sibling_after_first_approval(self):
        esya = self.esya_olustur()
        ilk = self.talep_olustur(esya, self.student)
        ikinci = self.talep_olustur(esya, self.other)
        approve_claim(ilk.pk, actor=self.security)
        with self.assertRaises(IslemHatasi):
            approve_claim(ikinci.pk, actor=self.security)
        self.assertEqual(self.yenile(ikinci).status, ClaimStatus.REJECTED)

    def test_item_already_delivered_blocks_approval_and_rolls_back(self):
        esya = self.esya_olustur(status=InventoryStatus.DELIVERED)
        talep = self.talep_olustur(esya, self.student)
        diger = self.talep_olustur(esya, self.other)
        with self.assertRaisesMessage(IslemHatasi, "zaten teslim edildi"):
            approve_claim(talep.pk, actor=self.security)
        # transaction.atomic: talep durumu Onaylandı'ya çekilmiş olarak kalmamalı.
        self.assertEqual(self.yenile(talep).status, ClaimStatus.PENDING)
        self.assertEqual(self.yenile(diger).status, ClaimStatus.PENDING)

    def test_approves_claim_for_under_review_item(self):
        esya = self.esya_olustur(status=InventoryStatus.UNDER_REVIEW)
        talep = self.talep_olustur(esya, self.student)
        approve_claim(talep.pk, actor=self.security)
        self.assertEqual(self.yenile(esya).status, InventoryStatus.UNDER_REVIEW)

    def test_approved_item_no_longer_accepts_new_claims(self):
        esya = self.esya_olustur()
        talep = self.talep_olustur(esya, self.student)
        approve_claim(talep.pk, actor=self.security)
        with self.assertRaisesMessage(IslemHatasi, "zaten onaylandı"):
            claim_item(esya.pk, user=self.other, proof_text=KANIT)


class DeliverClaimTests(StoreClaimsTestBase):
    def test_delivers_an_approved_claim_and_records_timestamp(self):
        esya = self.esya_olustur()
        talep = self.talep_olustur(esya, self.student, durum=ClaimStatus.APPROVED)
        self.assertIsNone(deliver_claim(talep.pk, actor=self.security))
        esya.refresh_from_db()
        self.assertEqual(esya.status, InventoryStatus.DELIVERED)
        self.assertIsNotNone(esya.delivered_at)

    def test_pending_claim_cannot_be_delivered(self):
        esya = self.esya_olustur()
        talep = self.talep_olustur(esya, self.student)
        with self.assertRaisesMessage(IslemHatasi, "Yalnızca onaylanmış"):
            deliver_claim(talep.pk, actor=self.security)
        esya.refresh_from_db()
        self.assertEqual(esya.status, InventoryStatus.PENDING)
        self.assertIsNone(esya.delivered_at)

    def test_delivery_requires_security_and_cannot_be_repeated(self):
        esya = self.esya_olustur()
        talep = self.talep_olustur(esya, self.student, durum=ClaimStatus.APPROVED)
        with self.assertRaisesMessage(IslemHatasi, "yalnızca Güvenlik Görevlisi"):
            deliver_claim(talep.pk, actor=self.student)
        deliver_claim(talep.pk, actor=self.security)
        with self.assertRaisesMessage(IslemHatasi, "zaten kaydedildi"):
            deliver_claim(talep.pk, actor=self.security)


class RejectClaimTests(StoreClaimsTestBase):
    def test_rejects_pending_claim(self):
        esya = self.esya_olustur()
        talep = self.talep_olustur(esya, self.student)
        self.assertIsNone(reject_claim(talep.pk, actor=self.security))
        self.assertEqual(self.yenile(talep).status, ClaimStatus.REJECTED)

    def test_reject_does_not_touch_inventory_or_other_claims(self):
        esya = self.esya_olustur()
        hedef = self.talep_olustur(esya, self.student)
        diger = self.talep_olustur(esya, self.other)
        gecmis = timezone.now() - timedelta(days=1)
        FoundItemInventory.objects.update(updated_at=gecmis)
        reject_claim(hedef.pk, actor=self.security)
        esya = self.yenile(esya)
        self.assertEqual(esya.status, InventoryStatus.PENDING)
        self.assertEqual(esya.updated_at, gecmis)
        self.assertEqual(self.yenile(diger).status, ClaimStatus.PENDING)

    def test_reject_updates_updated_at(self):
        esya = self.esya_olustur()
        talep = self.talep_olustur(esya, self.student)
        gecmis = timezone.now() - timedelta(days=1)
        ClaimRequest.objects.update(updated_at=gecmis)
        reject_claim(talep.pk, actor=self.security)
        self.assertGreater(self.yenile(talep).updated_at, gecmis)

    def test_rejects_student_actor(self):
        talep = self.talep_olustur(self.esya_olustur(), self.student)
        with self.assertRaisesMessage(IslemHatasi, "yalnızca Güvenlik Görevlisi"):
            reject_claim(talep.pk, actor=self.student)
        self.assertEqual(self.yenile(talep).status, ClaimStatus.PENDING)

    def test_rejects_missing_claim(self):
        with self.assertRaisesMessage(IslemHatasi, "Talep bulunamadı."):
            reject_claim(999999, actor=self.security)

    def test_cannot_reject_approved_claim(self):
        esya = self.esya_olustur()
        talep = self.talep_olustur(esya, self.student)
        approve_claim(talep.pk, actor=self.security)
        with self.assertRaisesMessage(IslemHatasi, "beklemedeki talepler"):
            reject_claim(talep.pk, actor=self.security)
        self.assertEqual(self.yenile(talep).status, ClaimStatus.APPROVED)
        self.assertEqual(self.yenile(esya).status, InventoryStatus.UNDER_REVIEW)

    def test_cannot_reject_already_rejected_claim(self):
        talep = self.talep_olustur(self.esya_olustur(), self.student, durum=ClaimStatus.REJECTED)
        with self.assertRaisesMessage(IslemHatasi, "beklemedeki talepler"):
            reject_claim(talep.pk, actor=self.security)

    def test_rejects_with_reason_and_records_decision(self):
        esya = self.esya_olustur()
        talep = self.talep_olustur(esya, self.student)
        reject_claim(talep.pk, actor=self.security, rejection_reason="  Seri numarası eşleşmiyor.  ")
        talep = self.yenile(talep)
        self.assertEqual(talep.status, ClaimStatus.REJECTED)
        self.assertEqual(talep.rejection_reason, "Seri numarası eşleşmiyor.")
        self.assertEqual(talep.decided_by, self.security)
        self.assertIsNotNone(talep.decided_at)


class ListClaimRequestsTests(StoreClaimsTestBase):
    def test_empty_list(self):
        self.assertEqual(list_claim_requests(), [])

    def test_item_shape_and_values(self):
        esya = self.esya_olustur(photo=png_dosyasi("cuzdan.png"))
        talep = self.talep_olustur(esya, self.student)
        (kayit,) = list_claim_requests()
        self.assertEqual(
            set(kayit), {"id", "status", "proof_text", "created_at", "user", "item"}
        )
        self.assertEqual(kayit["id"], talep.pk)
        self.assertEqual(kayit["status"], ClaimStatus.PENDING)
        self.assertEqual(kayit["proof_text"], KANIT)
        self.assertEqual(kayit["user"], {"email": "ogrenci@campus.test", "full_name": "Ayşe Öğrenci"})
        self.assertEqual(set(kayit["item"]), {"title", "location", "images"})
        self.assertEqual(kayit["item"]["title"], "Mavi cüzdan")
        self.assertEqual(kayit["item"]["location"], "Kütüphane")
        self.assertEqual(len(kayit["item"]["images"]), 1)
        self.assertTrue(kayit["item"]["images"][0]["url"].startswith("/media/found_items/"))

    def test_created_at_is_naive_local_time(self):
        talep = self.talep_olustur(self.esya_olustur(), self.student)
        (kayit,) = list_claim_requests()
        self.assertIsNone(kayit["created_at"].tzinfo)
        self.assertEqual(kayit["created_at"], timezone.localtime(talep.created_at).replace(tzinfo=None))

    def test_item_without_photo_has_empty_images(self):
        self.talep_olustur(self.esya_olustur(), self.student)
        (kayit,) = list_claim_requests()
        self.assertEqual(kayit["item"]["images"], [])

    def test_ordered_newest_first_with_id_tiebreak(self):
        esya = self.esya_olustur()
        eski = self.talep_olustur(esya, self.student)
        yeni = self.talep_olustur(esya, self.other)
        ayni_ani_1 = self.talep_olustur(esya, self.third)
        simdi = timezone.now()
        ClaimRequest.objects.filter(pk=eski.pk).update(created_at=simdi - timedelta(days=2))
        ClaimRequest.objects.filter(pk=yeni.pk).update(created_at=simdi)
        ClaimRequest.objects.filter(pk=ayni_ani_1.pk).update(created_at=simdi)
        self.assertEqual(
            [k["id"] for k in list_claim_requests()],
            [ayni_ani_1.pk, yeni.pk, eski.pk],  # aynı anda: büyük id önce
        )

    def test_query_count_is_constant(self):
        kullanicilar = [self.student, self.other, self.third]
        for sayi in range(4):
            esya = self.esya_olustur(item_name="Eşya %d" % sayi, photo=png_dosyasi("e%d.png" % sayi))
            for kullanici in kullanicilar:
                self.talep_olustur(esya, kullanici)
        with self.assertNumQueries(1):
            sonuc = list_claim_requests()
        self.assertEqual(len(sonuc), 12)

    def test_query_count_with_single_claim_is_also_one(self):
        self.talep_olustur(self.esya_olustur(photo=png_dosyasi()), self.student)
        with self.assertNumQueries(1):
            list_claim_requests()

    def test_reflects_status_changes(self):
        esya = self.esya_olustur()
        ilk = self.talep_olustur(esya, self.student)
        ikinci = self.talep_olustur(esya, self.other)
        approve_claim(ilk.pk, actor=self.security)
        durumlar = {k["id"]: k["status"] for k in list_claim_requests()}
        self.assertEqual(durumlar, {ilk.pk: ClaimStatus.APPROVED, ikinci.pk: ClaimStatus.REJECTED})


class ClaimedItemIdsTests(StoreClaimsTestBase):
    def test_empty_for_user_without_claims(self):
        self.assertEqual(claimed_item_ids(self.student.pk), [])

    def test_returns_item_ids_of_all_statuses_for_that_user_only(self):
        a, b, c, d = (self.esya_olustur(item_name="Eşya %d" % i) for i in range(4))
        self.talep_olustur(a, self.student, durum=ClaimStatus.PENDING)
        self.talep_olustur(b, self.student, durum=ClaimStatus.APPROVED)
        self.talep_olustur(c, self.student, durum=ClaimStatus.REJECTED)
        self.talep_olustur(d, self.other)
        sonuc = claimed_item_ids(self.student.pk)
        self.assertIsInstance(sonuc, list)
        self.assertEqual(sonuc, sorted([a.pk, b.pk, c.pk]))
        self.assertTrue(all(isinstance(i, int) for i in sonuc))
        self.assertEqual(claimed_item_ids(self.other.pk), [d.pk])

    def test_claim_item_result_shows_up_in_claimed_ids(self):
        esya = self.esya_olustur()
        claim_item(esya.pk, user=self.student, proof_text=KANIT)
        self.assertEqual(claimed_item_ids(self.student.pk), [esya.pk])


class ListUserClaimsTests(StoreClaimsTestBase):
    def test_returns_only_owner_claims_with_decision_and_item_status(self):
        esya = self.esya_olustur(status=InventoryStatus.DELIVERED, delivered_at=timezone.now())
        talep = ClaimRequest.objects.create(
            item=esya,
            user=self.student,
            proof_text=KANIT,
            status=ClaimStatus.REJECTED,
            rejection_reason="Seri numarası eşleşmiyor.",
        )
        ClaimRequest.objects.create(item=esya, user=self.other, proof_text=KANIT)

        sonuc = list_user_claims(self.student.pk)

        self.assertEqual(len(sonuc), 1)
        self.assertEqual(sonuc[0]["id"], talep.pk)
        self.assertEqual(sonuc[0]["status"], ClaimStatus.REJECTED)
        self.assertEqual(sonuc[0]["rejection_reason"], "Seri numarası eşleşmiyor.")
        self.assertEqual(sonuc[0]["item"]["title"], esya.item_name)
        self.assertEqual(sonuc[0]["item"]["status"], InventoryStatus.DELIVERED)
        self.assertIsNotNone(sonuc[0]["item"]["delivered_at"])
        self.assertNotIn("proof_text", sonuc[0])
        self.assertNotIn("secret_details", sonuc[0]["item"])

    def test_empty_for_user_without_claims(self):
        self.assertEqual(list_user_claims(self.student.pk), [])


class BridgeContractTests(TestCase):
    def test_signatures_match_web_store(self):
        for ad in (
            "claim_item",
            "approve_claim",
            "deliver_claim",
            "reject_claim",
            "list_claim_requests",
            "list_user_claims",
            "claimed_item_ids",
        ):
            with self.subTest(islev=ad):
                self.assertEqual(
                    inspect.signature(getattr(store_claims, ad)), inspect.signature(getattr(web_store, ad))
                )

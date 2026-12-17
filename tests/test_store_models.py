from datetime import timedelta
from io import BytesIO
from tempfile import TemporaryDirectory

from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.utils import timezone
from PIL import Image

from accounts.models import User, UserRole
from items.constants import ClaimStatus, ItemCategory
from items.models import (
    ClaimRequest,
    FoundItemInventory,
    FoundItemReport,
    LostItemFinder,
    LostItemImage,
    LostItemListing,
)


def png_dosyasi(ad="foto.png"):
    veri = BytesIO()
    Image.new("RGB", (2, 2), color="blue").save(veri, format="PNG")
    return SimpleUploadedFile(ad, veri.getvalue(), content_type="image/png")


class StoreModelTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.student = User.objects.create_user(
            email="student@campus.test",
            password="Student123!",
            full_name="Test Student",
            role=UserRole.STUDENT_STAFF,
        )
        cls.other_student = User.objects.create_user(
            email="other@campus.test",
            password="Other123!",
            full_name="Other Student",
            role=UserRole.STUDENT_STAFF,
        )
        cls.security = User.objects.create_user(
            email="security@campus.test",
            password="Security123!",
            full_name="Test Security",
            role=UserRole.SECURITY,
        )

    def setUp(self):
        # Görseller repo içindeki media/ yerine geçici dizine yazılır.
        self.medya = TemporaryDirectory()
        self.addCleanup(self.medya.cleanup)
        ayar = override_settings(MEDIA_ROOT=self.medya.name)
        ayar.enable()
        self.addCleanup(ayar.disable)

    def create_inventory(self, **overrides):
        values = {
            "recorded_by": self.security,
            "item_name": "Test headphones",
            "category": ItemCategory.ELEKTRONIK,
            "found_location": "Main Library",
            "found_date": timezone.localdate(),
            "storage_code": "R-01",
            "description": "Black wireless headphones",
        }
        values.update(overrides)
        return FoundItemInventory.objects.create(**values)

    def create_lost_listing(self, **overrides):
        values = {
            "owner": self.student,
            "item_name": "Lost notebook",
            "category": ItemCategory.KITAP_KIRTASIYE,
            "lost_date": timezone.localdate(),
            "estimated_location": "Main Library",
            "description": "Blue cover",
        }
        values.update(overrides)
        return LostItemListing.objects.create(**values)

    def create_claim(self, item, user=None, **overrides):
        values = {"item": item, "user": user or self.student, "proof_text": "Kılıfında çizik var"}
        values.update(overrides)
        return ClaimRequest.objects.create(**values)

    def test_claim_request_defaults_to_pending(self):
        claim = self.create_claim(self.create_inventory())
        claim.refresh_from_db()
        self.assertEqual(claim.status, ClaimStatus.PENDING)
        self.assertEqual(claim.status, "Beklemede")

    def test_claim_status_values(self):
        self.assertEqual(ClaimStatus.PENDING.value, "Beklemede")
        self.assertEqual(ClaimStatus.APPROVED.value, "Onaylandı")
        self.assertEqual(ClaimStatus.REJECTED.value, "Reddedildi")

    def test_duplicate_claim_for_same_user_and_item_is_rejected(self):
        item = self.create_inventory()
        self.create_claim(item)
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.create_claim(item, proof_text="Tekrar deneme")
        self.assertEqual(ClaimRequest.objects.filter(item=item).count(), 1)

    def test_same_item_can_be_claimed_by_different_users(self):
        item = self.create_inventory()
        self.create_claim(item, self.student)
        self.create_claim(item, self.other_student)
        self.assertEqual(item.claim_requests.count(), 2)

    def test_same_user_can_claim_different_items(self):
        self.create_claim(self.create_inventory(item_name="Bir"))
        self.create_claim(self.create_inventory(item_name="İki"))
        self.assertEqual(self.student.claim_requests.count(), 2)

    def test_duplicate_finder_for_same_listing_is_rejected(self):
        listing = self.create_lost_listing()
        LostItemFinder.objects.create(listing=listing, finder=self.other_student)
        with self.assertRaises(IntegrityError), transaction.atomic():
            LostItemFinder.objects.create(listing=listing, finder=self.other_student)
        self.assertEqual(listing.finder_reports.count(), 1)

    def test_different_finders_can_report_same_listing(self):
        listing = self.create_lost_listing()
        LostItemFinder.objects.create(listing=listing, finder=self.other_student)
        LostItemFinder.objects.create(listing=listing, finder=self.security)
        self.assertEqual(listing.finder_reports.count(), 2)

    def test_finder_reports_are_ordered_oldest_first(self):
        listing = self.create_lost_listing()
        ilk = LostItemFinder.objects.create(listing=listing, finder=self.other_student)
        ikinci = LostItemFinder.objects.create(listing=listing, finder=self.security)
        LostItemFinder.objects.filter(pk=ilk.pk).update(
            created_at=timezone.now() - timedelta(hours=2)
        )
        self.assertEqual(list(listing.finder_reports.all()), [ilk, ikinci])

    def test_deleting_listing_cascades_to_finders_and_images(self):
        listing = self.create_lost_listing()
        LostItemFinder.objects.create(listing=listing, finder=self.other_student)
        LostItemImage.objects.create(listing=listing, image=png_dosyasi())
        survivor = self.create_lost_listing(item_name="Kalan ilan")
        LostItemImage.objects.create(listing=survivor, image=png_dosyasi("kalan.png"))

        listing.delete()

        self.assertEqual(LostItemFinder.objects.count(), 0)
        self.assertEqual(LostItemImage.objects.count(), 1)
        self.assertEqual(LostItemImage.objects.get().listing, survivor)

    def test_deleting_item_cascades_to_claim_requests(self):
        item = self.create_inventory()
        self.create_claim(item, self.student)
        self.create_claim(item, self.other_student)
        other_item = self.create_inventory(item_name="Kalan eşya")
        self.create_claim(other_item, self.student)

        item.delete()

        self.assertEqual(ClaimRequest.objects.count(), 1)
        self.assertEqual(ClaimRequest.objects.get().item, other_item)

    def test_claim_requests_are_ordered_newest_first(self):
        item = self.create_inventory()
        eski = self.create_claim(item, self.student)
        yeni = self.create_claim(item, self.other_student)
        # created_at id sırasına rağmen belirleyici olmalı: ilk kayda daha yeni tarih verilir.
        ClaimRequest.objects.filter(pk=eski.pk).update(created_at=timezone.now() + timedelta(hours=1))
        ClaimRequest.objects.filter(pk=yeni.pk).update(created_at=timezone.now() - timedelta(hours=1))
        self.assertEqual(list(ClaimRequest.objects.all()), [eski, yeni])

    def test_claim_requests_with_same_timestamp_are_ordered_by_id_desc(self):
        item = self.create_inventory()
        birinci = self.create_claim(item, self.student)
        ikinci = self.create_claim(item, self.other_student)
        ayni_an = timezone.now()
        ClaimRequest.objects.filter(pk__in=[birinci.pk, ikinci.pk]).update(created_at=ayni_an)
        self.assertEqual(list(ClaimRequest.objects.all()), [ikinci, birinci])

    def test_free_text_fields_are_limited_in_the_database(self):
        long_text = "x" * 141
        item = self.create_inventory()
        invalid_writes = [
            (
                "user.full_name",
                lambda: User.objects.create_user(
                    email="long-name@campus.test",
                    password="Student123!",
                    full_name=long_text,
                ),
            ),
            ("lost.item_name", lambda: self.create_lost_listing(item_name=long_text)),
            (
                "lost.estimated_location",
                lambda: self.create_lost_listing(estimated_location=long_text),
            ),
            (
                "lost.description",
                lambda: self.create_lost_listing(description=long_text),
            ),
            ("inventory.item_name", lambda: self.create_inventory(item_name=long_text)),
            (
                "inventory.found_location",
                lambda: self.create_inventory(found_location=long_text),
            ),
            (
                "inventory.description",
                lambda: self.create_inventory(description=long_text),
            ),
            (
                "inventory.secret_details",
                lambda: self.create_inventory(secret_details=long_text),
            ),
            (
                "report.description",
                lambda: FoundItemReport.objects.create(
                    reporter=self.student,
                    item_name="Lost keys",
                    category=ItemCategory.ANAHTAR,
                    found_location="Library",
                    found_date=timezone.localdate(),
                    description=long_text,
                ),
            ),
            (
                "report.item_name",
                lambda: FoundItemReport.objects.create(
                    reporter=self.student,
                    item_name=long_text,
                    category=ItemCategory.ANAHTAR,
                    found_location="Library",
                    found_date=timezone.localdate(),
                    description="Keys",
                ),
            ),
            (
                "report.found_location",
                lambda: FoundItemReport.objects.create(
                    reporter=self.student,
                    item_name="Lost keys",
                    category=ItemCategory.ANAHTAR,
                    found_location=long_text,
                    found_date=timezone.localdate(),
                    description="Keys",
                ),
            ),
            (
                "claim.proof_text",
                lambda: self.create_claim(item, proof_text=long_text),
            ),
            (
                "claim.rejection_reason",
                lambda: self.create_claim(item, rejection_reason=long_text),
            ),
        ]

        for field, write in invalid_writes:
            with self.subTest(field=field):
                with self.assertRaises(IntegrityError):
                    with transaction.atomic():
                        write()

    def test_lost_item_images_are_ordered_by_id(self):
        listing = self.create_lost_listing()
        bir = LostItemImage.objects.create(listing=listing, image=png_dosyasi("bir.png"))
        iki = LostItemImage.objects.create(listing=listing, image=png_dosyasi("iki.png"))
        self.assertEqual(list(listing.images.all()), [bir, iki])
        self.assertTrue(bir.image.name.startswith("lost_items/"))

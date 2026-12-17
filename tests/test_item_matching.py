from django.test import TestCase
from django.utils import timezone

from accounts.models import User, UserRole
from items.constants import InventoryStatus, ItemCategory, LostListingStatus
from items.matching import backfill_item_matches, match_new_lost_listing
from items.models import FoundItemInventory, ItemMatchNotification, LostItemListing
from items.services import create_inventory_item, create_lost_listing


class AutomaticItemMatchingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.student = User.objects.create_user(
            email="match-student@example.test", password="StrongPass123!",
            full_name="Match Student", role=UserRole.STUDENT_STAFF,
        )
        cls.other_student = User.objects.create_user(
            email="match-other@example.test", password="StrongPass123!",
            full_name="Other Student", role=UserRole.STUDENT_STAFF,
        )
        cls.security = User.objects.create_user(
            email="match-security@example.test", password="StrongPass123!",
            full_name="Security Officer", role=UserRole.SECURITY,
        )

    def make_lost_listing(self, **overrides):
        values = {
            "owner": self.student,
            "item_name": "Mavi deri cüzdan",
            "category": ItemCategory.CUZDAN_KART,
            "lost_date": timezone.localdate(),
            "estimated_location": "Merkez kütüphane giriş",
            "description": "İçinde öğrenci kartı ve iki banka kartı var",
            "status": LostListingStatus.ACTIVE,
        }
        values.update(overrides)
        return LostItemListing.objects.create(**values)

    def make_found_item(self, **overrides):
        values = {
            "recorded_by": self.security,
            "item_name": "Mavi deri cüzdan",
            "category": ItemCategory.CUZDAN_KART,
            "found_location": "Merkez kütüphane giriş",
            "found_date": timezone.localdate(),
            "storage_code": "G-01",
            "description": "İçinde öğrenci kartı ve iki banka kartı var",
            "status": InventoryStatus.PENDING,
        }
        values.update(overrides)
        return FoundItemInventory.objects.create(**values)

    def test_security_inventory_creation_matches_without_changing_initial_status(self):
        listing = self.make_lost_listing()
        item = create_inventory_item(
            recorded_by=self.security,
            item_name="Mavi deri cüzdan",
            category=ItemCategory.CUZDAN_KART,
            found_location="Merkez kütüphane giriş",
            found_date=timezone.localdate(),
            storage_code="G-02",
            description="İçinde öğrenci kartı ve iki banka kartı var",
        )

        item.refresh_from_db()
        notification = ItemMatchNotification.objects.get()
        self.assertEqual(item.status, InventoryStatus.PENDING)
        self.assertEqual(notification.recipient, listing.owner)
        self.assertEqual(notification.found_item, item)
        self.assertIsNone(notification.read_at)

    def test_new_lost_listing_matches_existing_unresolved_inventory(self):
        item = self.make_found_item()
        listing = create_lost_listing(
            owner=self.student,
            item_name="Mavi deri cüzdan",
            category=ItemCategory.CUZDAN_KART,
            lost_date=timezone.localdate(),
            estimated_location="Merkez kütüphane giriş",
            description="İçinde öğrenci kartı ve iki banka kartı var",
        )
        self.assertTrue(ItemMatchNotification.objects.filter(
            lost_listing=listing, found_item=item, recipient=self.student
        ).exists())

    def test_delivered_statuses_are_excluded_from_new_matches_and_backfill(self):
        listing = self.make_lost_listing()
        delivered = self.make_found_item(status=InventoryStatus.DELIVERED)
        handed_to_owner = self.make_found_item(
            inventory_code="CL-TEST0002", status=InventoryStatus.FOUND
        )

        match_new_lost_listing(listing)
        self.assertFalse(ItemMatchNotification.objects.exists())
        self.assertEqual(backfill_item_matches(), 0)
        self.assertFalse(ItemMatchNotification.objects.filter(
            found_item__in=[delivered, handed_to_owner]
        ).exists())

    def test_backfill_is_idempotent(self):
        listing = self.make_lost_listing()
        item = self.make_found_item()

        self.assertEqual(backfill_item_matches(), 1)
        self.assertEqual(backfill_item_matches(), 0)
        self.assertEqual(ItemMatchNotification.objects.filter(
            lost_listing=listing, found_item=item
        ).count(), 1)

    def test_unmatched_category_does_not_notify(self):
        listing = self.make_lost_listing()
        item = self.make_found_item(category=ItemCategory.ELEKTRONIK)

        match_new_lost_listing(listing)
        self.assertFalse(ItemMatchNotification.objects.filter(found_item=item).exists())

    def test_only_recipient_can_read_notification_through_api(self):
        item = self.make_found_item()
        listing = self.make_lost_listing()
        notification = ItemMatchNotification.objects.create(
            recipient=self.student, lost_listing=listing, found_item=item
        )
        from campuslost.flask_app import create_app

        app = create_app({"TESTING": True, "SECRET_KEY": "pytest-only-key"})
        client = app.test_client()
        with client.session_transaction() as session:
            session["user_id"] = self.other_student.pk
            session["csrf_token"] = "test-token"
        client.set_cookie("csrftoken", "test-token")
        response = client.patch(
            f"/api/notifications/{notification.pk}/read/",
            headers={"X-CSRFToken": "test-token"},
        )
        self.assertEqual(response.status_code, 404)
        notification.refresh_from_db()
        self.assertIsNone(notification.read_at)

    def test_recipient_lists_and_reads_notifications_and_count_updates(self):
        item = self.make_found_item()
        listing = self.make_lost_listing()
        notification = ItemMatchNotification.objects.create(
            recipient=self.student, lost_listing=listing, found_item=item
        )
        from campuslost.flask_app import create_app

        app = create_app({"TESTING": True, "SECRET_KEY": "pytest-only-key"})
        client = app.test_client()
        with client.session_transaction() as session:
            session["user_id"] = self.student.pk
            session["csrf_token"] = "test-token"
        client.set_cookie("csrftoken", "test-token")

        response = client.get("/api/notifications/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["unread_count"], 1)
        self.assertEqual(response.json["results"][0]["found_item"]["id"], item.pk)

        response = client.patch(
            f"/api/notifications/{notification.pk}/read/",
            headers={"X-CSRFToken": "test-token"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json["read"])
        self.assertEqual(client.get("/api/notifications/unread-count/").json["unread_count"], 0)

    def test_html_notifications_tab_marks_own_item_read_when_opened(self):
        item = self.make_found_item()
        listing = self.make_lost_listing()
        notification = ItemMatchNotification.objects.create(
            recipient=self.student, lost_listing=listing, found_item=item
        )
        from campuslost.flask_app import create_app

        app = create_app({"TESTING": True, "SECRET_KEY": "pytest-only-key"})
        client = app.test_client()
        with client.session_transaction() as session:
            session["user_id"] = self.student.pk

        response = client.get("/home")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Bildirimler".encode(), response.data)
        self.assertIn(b"Bu e\xc5\x9fya sizin olabilir mi?", response.data)

        response = client.get(
            f"/home?post_type=found&notification_id={notification.pk}&open_item={item.pk}"
        )
        self.assertEqual(response.status_code, 200)
        notification.refresh_from_db()
        self.assertIsNotNone(notification.read_at)

"""KH-09 bulunan eşya bildirimi, güvenlik teslim bildirimi ve KH-03 teslim/onay akışı testleri."""

from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase
from django.utils import timezone

from accounts.models import User, UserRole
from campuslost.flask_app import create_app
from items.constants import (
    FoundItemReportStatus,
    InventoryStatus,
    ItemCategory,
    LostListingStatus,
)
from items.matching import (
    KH09_DELIVERY_NOTIFICATION_BODY,
    KH09_DELIVERY_NOTIFICATION_TITLE,
)
from items.models import (
    FoundItemInventory,
    FoundItemReport,
    ItemMatchNotification,
    LostItemListing,
)
from items.services import (
    approve_found_item_report,
    create_found_item_report,
    filter_public_found_items,
    record_inventory_for_found_report,
    send_found_report_delivery_notification,
)


class KH09DeliveryWorkflowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.student = User.objects.create_user(
            email="kh09-student@example.test",
            password="StrongPass123!",
            full_name="Zeynep Kaya",
            role=UserRole.STUDENT_STAFF,
        )
        cls.other_student = User.objects.create_user(
            email="kh09-other@example.test",
            password="StrongPass123!",
            full_name="Ali Demir",
            role=UserRole.STUDENT_STAFF,
        )
        cls.security = User.objects.create_user(
            email="kh09-security@example.test",
            password="StrongPass123!",
            full_name="Güvenlik Görevlisi",
            role=UserRole.SECURITY,
        )

    def setUp(self):
        self.app = create_app({"TESTING": True, "SECRET_KEY": "pytest-kh09-key"})

    def make_client(self, user=None, csrf="csrf-kh09-token"):
        client = self.app.test_client()
        if user is not None:
            with client.session_transaction() as sess:
                sess["user_id"] = user.pk
                sess["csrf_token"] = csrf
            client.set_cookie("csrftoken", csrf)
        return client

    def make_report(self, reporter=None, **overrides):
        values = {
            "reporter": reporter or self.student,
            "item_name": "Siyah Kablosuz Kulaklık",
            "category": ItemCategory.ELEKTRONIK,
            "found_location": "Kütüphane",
            "found_date": timezone.localdate(),
            "description": "Şarj kutusuyla birlikte siyah kablosuz kulaklık.",
        }
        values.update(overrides)
        return create_found_item_report(**values)

    def test_send_delivery_notification_targets_only_reporter_and_does_not_approve_or_publish(self):
        report = self.make_report()
        security_client = self.make_client(self.security)
        student_client = self.make_client(self.student)
        other_client = self.make_client(self.other_student)

        response = security_client.post(
            f"/panel/found-reports/{report.pk}/notify/",
            data={"csrf_token": "csrf-kh09-token"},
            follow_redirects=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("Kullanıcıya teslim bildirimi gönderildi.".encode(), response.data)

        report.refresh_from_db()
        self.assertEqual(report.status, FoundItemReportStatus.PENDING)
        self.assertIsNone(report.approved_inventory_id)
        self.assertEqual(FoundItemInventory.objects.count(), 0)
        self.assertEqual(filter_public_found_items().count(), 0)

        notification = ItemMatchNotification.objects.get()
        self.assertEqual(notification.recipient_id, self.student.pk)
        self.assertEqual(notification.found_report_id, report.pk)
        self.assertIsNone(notification.found_item_id)
        self.assertIsNone(notification.lost_listing_id)
        self.assertEqual(notification.title, KH09_DELIVERY_NOTIFICATION_TITLE)
        self.assertEqual(notification.message, KH09_DELIVERY_NOTIFICATION_BODY)
        self.assertIsNone(notification.read_at)

        # Reporter sees the unread notification in Bildirimler; other student does not.
        student_home = student_client.get("/home")
        self.assertEqual(student_home.status_code, 200)
        self.assertIn(KH09_DELIVERY_NOTIFICATION_TITLE.encode(), student_home.data)
        self.assertIn(KH09_DELIVERY_NOTIFICATION_BODY.encode(), student_home.data)

        other_home = other_client.get("/home")
        self.assertEqual(other_home.status_code, 200)
        self.assertNotIn(KH09_DELIVERY_NOTIFICATION_TITLE.encode(), other_home.data)
        self.assertEqual(other_client.get("/api/notifications/").json["count"], 0)

        # Opening the notification marks it as read and keeps it in history.
        api_before = student_client.get("/api/notifications/")
        self.assertEqual(api_before.json["unread_count"], 1)
        self.assertEqual(api_before.json["results"][0]["title"], KH09_DELIVERY_NOTIFICATION_TITLE)
        self.assertEqual(api_before.json["results"][0]["message"], KH09_DELIVERY_NOTIFICATION_BODY)
        self.assertFalse(api_before.json["results"][0]["read"])

        opened = student_client.get(
            f"/home?section=notifications&notification_id={notification.pk}"
        )
        self.assertEqual(opened.status_code, 200)
        notification.refresh_from_db()
        self.assertIsNotNone(notification.read_at)

        api_after = student_client.get("/api/notifications/")
        self.assertEqual(api_after.json["count"], 1)
        self.assertEqual(api_after.json["unread_count"], 0)
        self.assertTrue(api_after.json["results"][0]["read"])

    def test_duplicate_delivery_notification_is_prevented_via_html_api_and_service(self):
        report = self.make_report()
        security_client = self.make_client(self.security)

        first = security_client.post(
            f"/api/security/found-reports/{report.pk}/notify/",
            headers={"X-CSRFToken": "csrf-kh09-token"},
        )
        self.assertEqual(first.status_code, 201)
        self.assertFalse(first.json["already_sent"])

        second_api = security_client.post(
            f"/api/security/found-reports/{report.pk}/notify/",
            headers={"X-CSRFToken": "csrf-kh09-token"},
        )
        self.assertEqual(second_api.status_code, 409)
        self.assertTrue(second_api.json["already_sent"])

        second_html = security_client.post(
            f"/panel/found-reports/{report.pk}/notify/",
            data={"csrf_token": "csrf-kh09-token"},
            follow_redirects=True,
        )
        self.assertEqual(second_html.status_code, 200)
        self.assertIn("zaten teslim bildirimi gönderildi".encode(), second_html.data)

        _, created = send_found_report_delivery_notification(
            report=report, actor=self.security
        )
        self.assertFalse(created)
        self.assertEqual(ItemMatchNotification.objects.filter(found_report=report).count(), 1)

    def test_authorization_blocks_students_and_other_users_server_side(self):
        report = self.make_report()
        student_client = self.make_client(self.student)
        other_client = self.make_client(self.other_student)

        # Student cannot call notify or approve (HTML or API)
        for url in (
            f"/panel/found-reports/{report.pk}/notify/",
            f"/panel/found-reports/{report.pk}/approve/",
        ):
            res = student_client.post(url, data={"csrf_token": "csrf-kh09-token"})
            self.assertEqual(res.status_code, 403)

        for url in (
            f"/api/security/found-reports/{report.pk}/notify/",
            f"/api/security/found-reports/{report.pk}/approve/",
        ):
            res = student_client.post(url, headers={"X-CSRFToken": "csrf-kh09-token"})
            self.assertEqual(res.status_code, 403)

        # Service-level authorization enforcement
        with self.assertRaises(PermissionDenied):
            send_found_report_delivery_notification(report=report, actor=self.student)
        with self.assertRaises(PermissionDenied):
            approve_found_item_report(report=report, approved_by=self.student)
        with self.assertRaises(PermissionDenied):
            record_inventory_for_found_report(
                report=report,
                recorded_by=self.student,
                item_name=report.item_name,
                category=report.category,
                found_location=report.found_location,
                found_date=report.found_date,
                storage_code="D-01",
                description=report.description,
            )

        # Other student cannot view reporter's KH-09 report
        self.assertEqual(other_client.get(f"/api/found-reports/{report.pk}/").status_code, 404)
        self.assertEqual(other_client.get("/api/found-reports/").json["count"], 0)
        self.assertEqual(student_client.get(f"/api/found-reports/{report.pk}/").status_code, 200)

        # Other student cannot read reporter's delivery notification
        notification, _ = send_found_report_delivery_notification(
            report=report, actor=self.security
        )
        res = other_client.patch(
            f"/api/notifications/{notification.pk}/read/",
            headers={"X-CSRFToken": "csrf-kh09-token"},
        )
        self.assertEqual(res.status_code, 404)
        other_client.get(f"/home?section=notifications&notification_id={notification.pk}")
        notification.refresh_from_db()
        self.assertIsNone(notification.read_at)

    def test_approval_is_blocked_before_physical_delivery_and_kh03_inventory_record(self):
        report = self.make_report()
        security_client = self.make_client(self.security)

        # Even after sending delivery notification, approval must be blocked until KH-03 recording
        send_found_report_delivery_notification(report=report, actor=self.security)

        with self.assertRaises(ValidationError):
            approve_found_item_report(report=report, approved_by=self.security)

        api_res = security_client.post(
            f"/api/security/found-reports/{report.pk}/approve/",
            headers={"X-CSRFToken": "csrf-kh09-token"},
        )
        self.assertEqual(api_res.status_code, 400)

        html_res = security_client.post(
            f"/panel/found-reports/{report.pk}/approve/",
            data={"csrf_token": "csrf-kh09-token"},
            follow_redirects=True,
        )
        self.assertEqual(html_res.status_code, 200)
        self.assertIn(
            "Fiziksel teslim alınıp envanter kaydı tamamlanmadan bildirim onaylanamaz.".encode(),
            html_res.data,
        )

        report.refresh_from_db()
        self.assertEqual(report.status, FoundItemReportStatus.PENDING)
        self.assertIsNone(report.approved_inventory_id)
        self.assertEqual(filter_public_found_items().count(), 0)

    def test_kh03_inventory_record_keeps_item_private_until_approval_then_publishes_and_matches(self):
        # Another student has a matching lost listing
        lost_listing = LostItemListing.objects.create(
            owner=self.other_student,
            item_name="Siyah Kablosuz Kulaklık",
            category=ItemCategory.ELEKTRONIK,
            lost_date=timezone.localdate(),
            estimated_location="Kütüphane",
            description="Şarj kutusuyla birlikte siyah kablosuz kulaklık.",
            status=LostListingStatus.ACTIVE,
        )
        report = self.make_report()
        security_client = self.make_client(self.security)
        other_client = self.make_client(self.other_student)

        # Missing KH-03 mandatory storage_code must fail
        invalid_intake = security_client.post(
            "/api/security/inventory/",
            json={"found_report_id": report.pk, "storage_code": ""},
            headers={"X-CSRFToken": "csrf-kh09-token"},
        )
        self.assertEqual(invalid_intake.status_code, 400)
        report.refresh_from_db()
        self.assertIsNone(report.approved_inventory_id)

        # Valid KH-03 inventory record links item to report, but stays hidden from public list until approval
        intake = security_client.post(
            "/api/security/inventory/",
            json={
                "found_report_id": report.pk,
                "storage_code": "DOLAP-7",
                "secret_details": "Kapağında küçük çizik var",
            },
            headers={"X-CSRFToken": "csrf-kh09-token"},
        )
        self.assertEqual(intake.status_code, 201)
        inventory_id = intake.json["id"]

        report.refresh_from_db()
        self.assertEqual(report.status, FoundItemReportStatus.PENDING)
        self.assertEqual(report.approved_inventory_id, inventory_id)
        self.assertEqual(report.approved_inventory.status, InventoryStatus.PENDING)

        # Still NOT visible in public catalog or detail endpoint, cannot be claimed, no premature match notification
        self.assertEqual(other_client.get("/api/catalog/").json["count"], 0)
        self.assertEqual(other_client.get(f"/api/catalog/{inventory_id}/").status_code, 404)
        claim_before = other_client.post(
            f"/api/catalog/{inventory_id}/claims/",
            json={"proof_text": "Kapağında küçük bir çizik ve seri numarası mevcut."},
            headers={"X-CSRFToken": "csrf-kh09-token"},
        )
        self.assertEqual(claim_before.status_code, 400)
        self.assertFalse(
            ItemMatchNotification.objects.filter(
                lost_listing=lost_listing, found_item_id=inventory_id
            ).exists()
        )

        # Delivery notification cannot be sent once physically delivered & recorded in inventory
        late_notify = security_client.post(
            f"/api/security/found-reports/{report.pk}/notify/",
            headers={"X-CSRFToken": "csrf-kh09-token"},
        )
        self.assertEqual(late_notify.status_code, 400)

        # Now Security approves the KH-09 report -> item becomes visible in public list and triggers match notification
        approve = security_client.post(
            f"/api/security/found-reports/{report.pk}/approve/",
            headers={"X-CSRFToken": "csrf-kh09-token"},
        )
        self.assertEqual(approve.status_code, 200)
        self.assertEqual(approve.json["status"], FoundItemReportStatus.APPROVED)

        catalog_after = other_client.get("/api/catalog/")
        self.assertEqual(catalog_after.json["count"], 1)
        self.assertEqual(catalog_after.json["results"][0]["id"], inventory_id)
        self.assertEqual(other_client.get(f"/api/catalog/{inventory_id}/").status_code, 200)
        self.assertTrue(
            ItemMatchNotification.objects.filter(
                lost_listing=lost_listing,
                found_item_id=inventory_id,
                recipient=self.other_student,
            ).exists()
        )

    def test_approving_found_report_sends_approval_notification_to_reporter_and_coexists_with_delivery(self):
        report = self.make_report(item_name="Deri Cüzdan")
        security_client = self.make_client(self.security)
        student_client = self.make_client(self.student)
        other_client = self.make_client(self.other_student)

        # First send delivery notification
        notify_res = security_client.post(
            f"/api/security/found-reports/{report.pk}/notify/",
            headers={"X-CSRFToken": "csrf-kh09-token"},
        )
        self.assertEqual(notify_res.status_code, 201)

        # Record inventory and approve report
        record_res = security_client.post(
            "/api/security/inventory/",
            json={"found_report_id": report.pk, "storage_code": "R-42"},
            headers={"X-CSRFToken": "csrf-kh09-token"},
        )
        self.assertEqual(record_res.status_code, 201)

        approve_res = security_client.post(
            f"/api/security/found-reports/{report.pk}/approve/",
            headers={"X-CSRFToken": "csrf-kh09-token"},
        )
        self.assertEqual(approve_res.status_code, 200)
        self.assertTrue(approve_res.json["delivery_notification_sent"])

        # Reporter has both delivery and approval notifications in Bildirimler
        api_notifs = student_client.get("/api/notifications/").json
        self.assertEqual(api_notifs["count"], 2)
        self.assertEqual(api_notifs["unread_count"], 2)
        types = {n["notification_type"] for n in api_notifs["results"]}
        self.assertEqual(types, {"kh09_delivery", "found_report_approved"})

        student_home = student_client.get("/home")
        self.assertEqual(student_home.status_code, 200)
        self.assertIn("Bulunan Eşya Bildiriminiz Onaylandı".encode(), student_home.data)
        self.assertNotIn("Bildirdiğim Bulunan Eşyalar".encode(), student_home.data)

        # Other student does not receive the approval notification
        self.assertEqual(other_client.get("/api/notifications/").json["count"], 0)
        self.assertNotIn(
            "Bulunan Eşya Bildiriminiz Onaylandı".encode(),
            other_client.get("/home").data,
        )

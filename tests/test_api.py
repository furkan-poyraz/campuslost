from datetime import timedelta
from io import BytesIO
from tempfile import TemporaryDirectory

from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase, override_settings
from django.utils import timezone
from PIL import Image
from werkzeug.datastructures import MultiDict

from accounts.models import User, UserRole
from accounts.validators import validate_strong_password
from items.constants import (
    ClaimStatus,
    FoundItemReportStatus,
    InventoryStatus,
    ItemCategory,
    LostListingStatus,
)
from items.models import ClaimRequest, FoundItemInventory, FoundItemReport, LostItemListing
from items.services import (
    create_inventory_item,
    create_lost_listing,
    filter_public_found_items,
    serialize_public_item,
)


class CampusLostSprintOneTests(TestCase):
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
        from campuslost.flask_app import create_app

        self.app = create_app({"TESTING": True, "SECRET_KEY": "pytest-only-key"})
        self.client = self.app.test_client()

    def authenticate(self, user):
        token = "csrf-test-token"
        with self.client.session_transaction() as api_session:
            api_session["user_id"] = user.pk
            api_session["csrf_token"] = token
        self.client.set_cookie("csrftoken", token)
        return {"X-CSRFToken": token}

    def create_inventory(self, **overrides):
        values = {
            "recorded_by": self.security,
            "item_name": "Test headphones",
            "category": ItemCategory.ELEKTRONIK,
            "found_location": "Main Library",
            "found_date": timezone.localdate(),
            "storage_code": "R-01",
            "description": "Black wireless headphones",
            "secret_details": "Small scratch on the left side",
        }
        values.update(overrides)
        return FoundItemInventory.objects.create(**values)

    def create_lost_listing(self, *, owner=None, **overrides):
        values = {
            "owner": owner or self.student,
            "item_name": "Lost notebook",
            "category": ItemCategory.KITAP_KIRTASIYE,
            "lost_date": timezone.localdate(),
            "estimated_location": "Main Library",
            "description": "Blue cover",
        }
        values.update(overrides)
        return LostItemListing.objects.create(**values)

    def inventory_payload(self, **overrides):
        values = {
            "item_name": "Found wallet",
            "category": ItemCategory.CUZDAN_KART,
            "found_location": "Cafeteria",
            "found_date": timezone.localdate().isoformat(),
            "storage_code": "R-01",
            "description": "Brown leather wallet",
            "secret_details": "Student card inside",
        }
        values.update(overrides)
        return values

    def lost_payload(self, **overrides):
        values = {
            "item_name": "Lost headphones",
            "category": ItemCategory.ELEKTRONIK,
            "lost_date": timezone.localdate().isoformat(),
            "estimated_location": "Main Library",
            "description": "Black wireless headphones",
        }
        values.update(overrides)
        return values

    def found_report_payload(self, **overrides):
        values = {
            "item_name": "Found umbrella",
            "category": ItemCategory.DIGER,
            "found_location": "Student Center",
            "found_date": timezone.localdate().isoformat(),
            "description": "Black umbrella left by the entrance",
        }
        values.update(overrides)
        return values

    def test_registration_creates_student_and_hashes_password(self):
        response = self.client.post(
            "/api/auth/register/",
            json={
                "full_name": "New Student",
                "email": "new@campus.test",
                "password": "StrongPass1!",
                "password_confirm": "StrongPass1!",
            },
        )
        user = User.objects.get(email="new@campus.test")
        self.assertEqual(response.status_code, 201)
        self.assertEqual(user.role, UserRole.STUDENT_STAFF)
        self.assertTrue(user.password.startswith("pbkdf2_sha256$"))
        self.assertNotEqual(user.password, "StrongPass1!")

    def test_registration_rejects_invalid_email(self):
        response = self.client.post(
            "/api/auth/register/",
            json={
                "full_name": "New Student",
                "email": "not-an-email",
                "password": "StrongPass1!",
                "password_confirm": "StrongPass1!",
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("email", response.json)

    def test_registration_rejects_email_longer_than_model_limit(self):
        response = self.client.post(
            "/api/auth/register/",
            json={
                "full_name": "New Student",
                "email": f"{'a' * 245}@campus.test",
                "password": "StrongPass1!",
                "password_confirm": "StrongPass1!",
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("email", response.json)

    def test_registration_rejects_weak_password(self):
        response = self.client.post(
            "/api/auth/register/",
            json={
                "full_name": "New Student",
                "email": "weak@campus.test",
                "password": "weak",
                "password_confirm": "weak",
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("password", response.json)

    def test_password_validator_requires_all_character_classes(self):
        with self.assertRaises(ValidationError):
            validate_strong_password("lowercase1!")

    def test_password_validator_accepts_strong_password(self):
        self.assertIsNone(validate_strong_password("StrongPass1!"))

    def test_registration_rejects_password_mismatch(self):
        response = self.client.post(
            "/api/auth/register/",
            json={
                "full_name": "New Student",
                "email": "mismatch@campus.test",
                "password": "StrongPass1!",
                "password_confirm": "Different1!",
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("password_confirm", response.json)

    def test_registration_rejects_duplicate_email(self):
        response = self.client.post(
            "/api/auth/register/",
            json={
                "full_name": "Duplicate Student",
                "email": self.student.email,
                "password": "StrongPass1!",
                "password_confirm": "StrongPass1!",
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("email", response.json)

    def test_authenticated_user_cannot_register_again(self):
        self.authenticate(self.student)
        response = self.client.post(
            "/api/auth/register/",
            json={
                "full_name": "Another Student",
                "email": "another@campus.test",
                "password": "StrongPass1!",
                "password_confirm": "StrongPass1!",
            },
        )
        self.assertEqual(response.status_code, 400)

    def test_login_me_and_logout_use_session_authentication(self):
        login = self.client.post(
            "/api/auth/login/",
            json={"email": self.student.email, "password": "Student123!"},
        )
        self.assertEqual(login.status_code, 200)
        self.assertEqual(self.client.get("/api/auth/me/").status_code, 200)
        access = login.json["access"]
        refresh = login.json["refresh"]
        csrf = self.client.get_cookie("csrftoken").value
        logout = self.client.post(
            "/api/auth/logout/",
            headers={"X-CSRFToken": csrf},
        )
        self.assertEqual(logout.status_code, 200)
        self.assertEqual(self.client.get("/api/auth/me/").status_code, 403)
        self.assertEqual(
            self.client.get(
                "/api/auth/me/",
                headers={"Authorization": f"Bearer {access}"},
            ).status_code,
            401,
        )
        self.assertEqual(
            self.client.post(
                "/api/auth/token/refresh/",
                json={"refresh": refresh},
            ).status_code,
            401,
        )

    def test_login_rejects_invalid_credentials_in_turkish(self):
        response = self.client.post(
            "/api/auth/login/",
            json={"email": self.student.email, "password": "Wrong123!"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("hatalı", response.json["detail"])

    def test_form_authentication_requires_csrf(self):
        credentials = {
            "email": self.student.email,
            "password": "Student123!",
        }
        for path, data in (
            ("/api/auth/login/", credentials),
            (
                "/api/auth/register/",
                {
                    "full_name": "New Student",
                    "email": "new@campus.test",
                    "password": "StrongPass1!",
                    "password_confirm": "StrongPass1!",
                },
            ),
        ):
            with self.subTest(path=path):
                client = self.app.test_client()
                response = client.post(path, data=data)
                self.assertEqual(response.status_code, 403)
                self.assertIn("CSRF", response.json["detail"])

    def test_form_login_accepts_valid_csrf_token(self):
        client = self.app.test_client()
        client.get("/")
        csrf = client.get_cookie("csrftoken").value

        response = client.post(
            "/api/auth/login/",
            data={"email": self.student.email, "password": "Student123!"},
            headers={"X-CSRFToken": csrf},
        )

        self.assertEqual(response.status_code, 200)

    def test_unauthenticated_api_access_returns_turkish_403(self):
        response = self.client.get("/api/catalog/")
        self.assertEqual(response.status_code, 403)
        self.assertIn("oturum açmalısınız", response.json["detail"])

    def test_api_overview_returns_authenticated_role(self):
        self.authenticate(self.student)
        response = self.client.get("/api/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json["authenticated_user"]["role"],
            UserRole.STUDENT_STAFF,
        )

    def test_student_creates_active_lost_listing(self):
        headers = self.authenticate(self.student)
        response = self.client.post(
            "/api/lost-listings/",
            json=self.lost_payload(),
            headers=headers,
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json["status"], "Aktif İlan")
        self.assertEqual(response.json["owner"], self.student.pk)

    def test_lost_listing_requires_every_sprint_one_field(self):
        headers = self.authenticate(self.student)
        response = self.client.post(
            "/api/lost-listings/",
            json={"item_name": "Missing fields"},
            headers=headers,
        )
        self.assertEqual(response.status_code, 400)
        self.assertTrue(
            {"category", "lost_date", "estimated_location", "description"}
            .issubset(response.json)
        )
        self.assertFalse(LostItemListing.objects.exists())

    def test_lost_listing_rejects_future_date(self):
        headers = self.authenticate(self.student)
        future_date = (timezone.localdate() + timezone.timedelta(days=1)).isoformat()
        response = self.client.post(
            "/api/lost-listings/",
            json=self.lost_payload(lost_date=future_date),
            headers=headers,
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("lost_date", response.json)

    def test_student_lost_listing_list_includes_other_users_records(self):
        own_listing = self.create_lost_listing(owner=self.student)
        other_listing = self.create_lost_listing(owner=self.other_student, item_name="Other item")
        self.authenticate(self.student)
        response = self.client.get("/api/lost-listings/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["count"], 2)
        self.assertEqual(
            {result["owner"] for result in response.json["results"]},
            {self.student.pk, self.other_student.pk},
        )
        self.assertEqual(
            {result["id"] for result in response.json["results"]},
            {own_listing.pk, other_listing.pk},
        )

    def test_security_cannot_create_student_lost_listing(self):
        headers = self.authenticate(self.security)
        response = self.client.post(
            "/api/lost-listings/",
            json=self.lost_payload(),
            headers=headers,
        )
        self.assertEqual(response.status_code, 403)

    def test_student_can_partially_update_only_their_own_lost_listing(self):
        listing = self.create_lost_listing()
        original_date = listing.lost_date
        previous_update = timezone.now() - timedelta(days=1)
        LostItemListing.objects.filter(pk=listing.pk).update(updated_at=previous_update)
        headers = self.authenticate(self.student)
        response = self.client.patch(
            f"/api/lost-listings/{listing.pk}/",
            json={"item_name": "Updated notebook"},
            headers=headers,
        )
        self.assertEqual(response.status_code, 200)
        listing.refresh_from_db()
        self.assertEqual(listing.item_name, "Updated notebook")
        self.assertEqual(listing.lost_date, original_date)
        self.assertEqual(listing.status, LostListingStatus.ACTIVE)
        self.assertGreater(listing.updated_at, previous_update)
        self.assertEqual(response.json["lost_date"], original_date.isoformat())
        self.assertEqual(response.json["updated_at"], listing.updated_at.isoformat())

    def test_student_cannot_edit_or_close_another_users_lost_listing(self):
        listing = self.create_lost_listing(owner=self.other_student)
        headers = self.authenticate(self.student)
        update = self.client.patch(
            f"/api/lost-listings/{listing.pk}/",
            json={"item_name": "Unauthorized edit"},
            headers=headers,
        )
        close = self.client.post(
            f"/api/lost-listings/{listing.pk}/close/",
            headers=headers,
        )
        self.assertEqual(update.status_code, 404)
        self.assertEqual(close.status_code, 404)
        listing.refresh_from_db()
        self.assertEqual(listing.item_name, "Lost notebook")
        self.assertEqual(listing.status, LostListingStatus.ACTIVE)

    def test_student_cannot_edit_listing_after_marked_delivered_to_owner(self):
        listing = self.create_lost_listing()
        headers = self.authenticate(self.student)
        close = self.client.post(
            f"/api/lost-listings/{listing.pk}/close/",
            headers=headers,
        )
        self.assertEqual(close.status_code, 200)
        self.assertEqual(close.json["status"], "Sahibine Teslim Edildi")

        update = self.client.patch(
            f"/api/lost-listings/{listing.pk}/",
            json={"item_name": "Updated after close"},
            headers=headers,
        )
        self.assertEqual(update.status_code, 400)
        self.assertIn("güncellenemez", update.json["detail"])
        listing.refresh_from_db()
        self.assertEqual(listing.item_name, "Lost notebook")
        self.assertEqual(listing.status, LostListingStatus.FOUND)

    def test_student_creates_private_found_item_report_until_inventory_intake(self):
        student_headers = self.authenticate(self.student)
        created = self.client.post(
            "/api/found-reports/",
            json=self.found_report_payload(),
            headers=student_headers,
        )
        self.assertEqual(created.status_code, 201)
        self.assertEqual(created.json["status"], FoundItemReportStatus.PENDING)
        report = FoundItemReport.objects.get(pk=created.json["id"])

        own_reports = self.client.get("/api/found-reports/")
        self.assertEqual(own_reports.json["count"], 1)
        self.assertEqual(own_reports.json["results"][0]["id"], report.pk)

        self.authenticate(self.other_student)
        other_reports = self.client.get("/api/found-reports/")
        self.assertEqual(other_reports.json["count"], 0)

        self.authenticate(self.student)
        forbidden_reports = self.client.get("/api/security/found-reports/")
        self.assertEqual(forbidden_reports.status_code, 403)

        self.authenticate(self.security)
        catalog = self.client.get("/api/catalog/")
        security_reports = self.client.get("/api/security/found-reports/")
        self.assertEqual(catalog.json["count"], 0)
        self.assertEqual(security_reports.json["results"][0]["status"], FoundItemReportStatus.PENDING)

        pre_approve = self.client.post(
            f"/api/security/found-reports/{report.pk}/approve/",
            headers=self.authenticate(self.security),
        )
        self.assertEqual(pre_approve.status_code, 400)

        intake = self.client.post(
            "/api/security/inventory/",
            json={"found_report_id": report.pk, "storage_code": "R-09"},
            headers=self.authenticate(self.security),
        )
        self.assertEqual(intake.status_code, 201)
        report.refresh_from_db()
        self.assertEqual(report.status, FoundItemReportStatus.PENDING)
        self.assertEqual(report.approved_inventory_id, intake.json["id"])
        self.assertEqual(report.approved_inventory.status, InventoryStatus.PENDING)
        self.assertEqual(self.client.get("/api/catalog/").json["count"], 0)
        duplicate_intake = self.client.post(
            "/api/security/inventory/",
            json={"found_report_id": report.pk, "storage_code": "R-09"},
            headers=self.authenticate(self.security),
        )
        self.assertEqual(duplicate_intake.status_code, 400)

        approved = self.client.post(
            f"/api/security/found-reports/{report.pk}/approve/",
            headers=self.authenticate(self.security),
        )
        self.assertEqual(approved.status_code, 200)
        report.refresh_from_db()
        self.assertEqual(report.status, FoundItemReportStatus.APPROVED)
        approved_reports = self.client.get("/api/security/found-reports/")
        self.assertEqual(approved_reports.json["results"][0]["status"], FoundItemReportStatus.APPROVED)
        public_catalog = self.client.get("/api/catalog/")
        self.assertEqual(public_catalog.json["count"], 1)
        self.assertEqual(public_catalog.json["results"][0]["id"], intake.json["id"])

    def test_found_report_requires_student_role_and_valid_fields(self):
        response = self.client.post(
            "/api/found-reports/",
            json=self.found_report_payload(),
        )
        self.assertEqual(response.status_code, 403)

        self.authenticate(self.student)
        missing = self.client.post(
            "/api/found-reports/",
            json={"item_name": "Incomplete report"},
            headers={"X-CSRFToken": "csrf-test-token"},
        )
        self.assertEqual(missing.status_code, 400)
        self.assertTrue({"category", "found_location", "found_date", "description"}.issubset(missing.json))
        self.assertFalse(FoundItemReport.objects.exists())

        self.authenticate(self.security)
        forbidden = self.client.post(
            "/api/found-reports/",
            json=self.found_report_payload(),
            headers=self.authenticate(self.security),
        )
        self.assertEqual(forbidden.status_code, 403)

    def test_found_report_rejects_free_text_over_140_characters(self):
        headers = self.authenticate(self.student)
        for field in ("item_name", "found_location", "description"):
            with self.subTest(field=field):
                response = self.client.post(
                    "/api/found-reports/",
                    json=self.found_report_payload(**{field: "x" * 141}),
                    headers=headers,
                )
                self.assertEqual(response.status_code, 400)
                self.assertIn(field, response.json)
        self.assertFalse(FoundItemReport.objects.exists())

    def test_lost_listing_service_trims_fields_and_sets_active_status(self):
        item = create_lost_listing(
            owner=self.student,
            item_name="  Lost book  ",
            category=ItemCategory.KITAP_KIRTASIYE,
            lost_date=timezone.localdate(),
            estimated_location="  Library  ",
            description="  Blue cover  ",
        )
        self.assertEqual(item.item_name, "Lost book")
        self.assertEqual(item.estimated_location, "Library")
        self.assertEqual(item.description, "Blue cover")
        self.assertEqual(item.status, "Aktif İlan")

    def test_lost_listing_service_rejects_future_dates(self):
        with self.assertRaises(ValidationError):
            create_lost_listing(
                owner=self.student,
                item_name="Lost book",
                category=ItemCategory.KITAP_KIRTASIYE,
                lost_date=timezone.localdate() + timezone.timedelta(days=1),
                estimated_location="Library",
                description="Blue cover",
            )

    def test_lost_listing_service_rejects_non_student_creator(self):
        with self.assertRaises(PermissionDenied):
            create_lost_listing(
                owner=self.security,
                item_name="Item",
                category=ItemCategory.ELEKTRONIK,
                lost_date=timezone.localdate(),
                estimated_location="Library",
                description="Description",
            )

    def test_inventory_service_trims_fields_and_defaults_to_pending(self):
        item = create_inventory_item(
            recorded_by=self.security,
            item_name="  Wallet  ",
            category=ItemCategory.CUZDAN_KART,
            found_location="  Cafeteria  ",
            found_date=timezone.localdate(),
            storage_code="  R-03  ",
            description="  Brown leather  ",
            secret_details="  Student card inside  ",
        )
        self.assertEqual(item.item_name, "Wallet")
        self.assertEqual(item.found_location, "Cafeteria")
        self.assertEqual(item.storage_code, "R-03")
        self.assertEqual(item.secret_details, "Student card inside")
        self.assertEqual(item.status, InventoryStatus.PENDING)

    def test_inventory_service_rejects_non_security_creator(self):
        with self.assertRaises(PermissionDenied):
            create_inventory_item(
                recorded_by=self.student,
                item_name="Item",
                category=ItemCategory.ELEKTRONIK,
                found_location="Library",
                found_date=timezone.localdate(),
                storage_code="R-01",
                description="Description",
            )

    def test_inventory_rejects_free_text_over_140_characters(self):
        headers = self.authenticate(self.security)
        for field in ("item_name", "found_location", "description", "secret_details"):
            with self.subTest(field=field):
                response = self.client.post(
                    "/api/security/inventory/",
                    json=self.inventory_payload(**{field: "x" * 141}),
                    headers=headers,
                )
                self.assertEqual(response.status_code, 400)
                self.assertIn(field, response.json)
        self.assertFalse(FoundItemInventory.objects.exists())

    def test_student_is_denied_all_five_security_operations(self):
        item = self.create_inventory()
        headers = self.authenticate(self.student)
        responses = [
            self.client.get("/api/security/panel/"),
            self.client.get("/api/security/inventory/"),
            self.client.post(
                "/api/security/inventory/",
                json=self.inventory_payload(),
                headers=headers,
            ),
            self.client.get(f"/api/security/inventory/{item.pk}/"),
            self.client.get("/api/security/lost-listings/"),
            self.client.patch(
                f"/api/security/lost-listings/{self.create_lost_listing().pk}/",
                json={"status": LostListingStatus.UNDER_REVIEW},
                headers=headers,
            ),
        ]
        self.assertEqual([response.status_code for response in responses], [403] * 6)

    def test_security_can_change_lost_listing_status(self):
        listing = self.create_lost_listing()
        headers = self.authenticate(self.security)
        response = self.client.patch(
            f"/api/security/lost-listings/{listing.pk}/",
            json={"status": LostListingStatus.UNDER_REVIEW},
            headers=headers,
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["status"], LostListingStatus.UNDER_REVIEW)
        listing.refresh_from_db()
        self.assertEqual(listing.status, LostListingStatus.UNDER_REVIEW)

    def test_only_security_can_close_lost_listing(self):
        listing = self.create_lost_listing()
        headers = self.authenticate(self.security)
        response = self.client.post(
            f"/api/lost-listings/{listing.pk}/close/",
            headers=headers,
        )
        self.assertEqual(response.status_code, 403)
        listing.refresh_from_db()
        self.assertEqual(listing.status, LostListingStatus.ACTIVE)

    def test_security_cannot_set_an_unsupported_lost_listing_status(self):
        listing = self.create_lost_listing()
        headers = self.authenticate(self.security)
        response = self.client.patch(
            f"/api/security/lost-listings/{listing.pk}/",
            json={"status": "Silindi"},
            headers=headers,
        )
        self.assertEqual(response.status_code, 400)
        listing.refresh_from_db()
        self.assertEqual(listing.status, LostListingStatus.ACTIVE)

    def test_security_cannot_update_status_of_delivered_lost_listing(self):
        listing = self.create_lost_listing()
        listing.status = LostListingStatus.FOUND
        listing.found_at = timezone.now()
        listing.save(update_fields=["status", "found_at"])
        headers = self.authenticate(self.security)
        response = self.client.patch(
            f"/api/security/lost-listings/{listing.pk}/",
            json={"status": LostListingStatus.ACTIVE},
            headers=headers,
        )
        self.assertEqual(response.status_code, 400)
        listing.refresh_from_db()
        self.assertEqual(listing.status, LostListingStatus.FOUND)

    def test_security_creates_inventory_as_pending(self):
        headers = self.authenticate(self.security)
        response = self.client.post(
            "/api/security/inventory/",
            json=self.inventory_payload(),
            headers=headers,
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json["status"], InventoryStatus.PENDING)
        self.assertTrue(
            FoundItemInventory.objects.filter(
                inventory_code=response.json["inventory_code"]
            ).exists()
        )

    def test_inventory_requires_sprint_one_fields(self):
        headers = self.authenticate(self.security)
        response = self.client.post(
            "/api/security/inventory/",
            json={"item_name": "Incomplete item"},
            headers=headers,
        )
        self.assertEqual(response.status_code, 400)
        self.assertTrue(
            {"category", "found_location", "found_date", "storage_code", "description"}
            .issubset(response.json)
        )
        self.assertFalse(FoundItemInventory.objects.exists())

    def test_inventory_rejects_future_found_date(self):
        headers = self.authenticate(self.security)
        future_date = (timezone.localdate() + timezone.timedelta(days=1)).isoformat()
        response = self.client.post(
            "/api/security/inventory/",
            json=self.inventory_payload(found_date=future_date),
            headers=headers,
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("found_date", response.json)

    def test_multiple_inventory_records_can_share_storage_code(self):
        headers = self.authenticate(self.security)
        first = self.client.post(
            "/api/security/inventory/",
            json=self.inventory_payload(storage_code="R-01"),
            headers=headers,
        )
        second = self.client.post(
            "/api/security/inventory/",
            json=self.inventory_payload(storage_code="R-01", item_name="Second wallet"),
            headers=headers,
        )
        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 201)
        self.assertNotEqual(first.json["inventory_code"], second.json["inventory_code"])

    def test_inventory_accepts_one_valid_photo(self):
        headers = self.authenticate(self.security)
        image = BytesIO()
        Image.new("RGB", (2, 2), color="blue").save(image, format="PNG")
        image.seek(0)
        with TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                response = self.client.post(
                    "/api/security/inventory/",
                    data={**self.inventory_payload(), "photo": (image, "wallet.png")},
                    headers=headers,
                )
        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.json["photo"].endswith(".png"))

    def test_security_can_record_delivery_only_for_approved_claim(self):
        item = self.create_inventory()
        claim = ClaimRequest.objects.create(
            item=item,
            user=self.student,
            proof_text="Mavi kılıfın iç kısmında çizik bulunuyor.",
            status=ClaimStatus.APPROVED,
        )
        headers = self.authenticate(self.security)
        response = self.client.post(
            f"/api/security/claims/{claim.pk}/deliver/",
            headers=headers,
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["claim_id"], claim.pk)
        self.assertEqual(response.json["inventory_status"], InventoryStatus.DELIVERED)
        item.refresh_from_db()
        self.assertIsNotNone(item.delivered_at)
        self.assertEqual(self.client.get("/api/catalog/").json["count"], 0)

    def test_delivery_requires_security_and_approved_claim(self):
        item = self.create_inventory()
        claim = ClaimRequest.objects.create(
            item=item,
            user=self.student,
            proof_text="Mavi kılıfın iç kısmında çizik bulunuyor.",
        )
        student_headers = self.authenticate(self.student)
        forbidden = self.client.post(
            f"/api/security/claims/{claim.pk}/deliver/",
            headers=student_headers,
        )
        self.assertEqual(forbidden.status_code, 403)

        security_headers = self.authenticate(self.security)
        pending = self.client.post(
            f"/api/security/claims/{claim.pk}/deliver/",
            headers=security_headers,
        )
        self.assertEqual(pending.status_code, 400)
        item.refresh_from_db()
        self.assertEqual(item.status, InventoryStatus.PENDING)
        self.assertIsNone(item.delivered_at)

    def test_inventory_rejects_unsupported_photo_extension(self):
        headers = self.authenticate(self.security)
        response = self.client.post(
            "/api/security/inventory/",
            data={**self.inventory_payload(), "photo": (BytesIO(b"not image"), "x.txt")},
            headers=headers,
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("detail", response.json)

    def test_inventory_rejects_multiple_photos(self):
        headers = self.authenticate(self.security)
        data = MultiDict(
            [
                *self.inventory_payload().items(),
                ("photo", (BytesIO(b"first"), "first.png")),
                ("photo", (BytesIO(b"second"), "second.png")),
            ]
        )
        response = self.client.post(
            "/api/security/inventory/",
            data=data,
            headers=headers,
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("photo", response.json)

    def test_unauthenticated_write_requires_session_and_csrf(self):
        response = self.client.post(
            "/api/lost-listings/",
            json=self.lost_payload(),
        )
        self.assertEqual(response.status_code, 403)

    def test_authenticated_write_rejects_missing_csrf_header(self):
        self.authenticate(self.student)
        response = self.client.post(
            "/api/lost-listings/",
            json=self.lost_payload(),
        )
        self.assertEqual(response.status_code, 403)
        self.assertIn("CSRF", response.json["detail"])

    def test_catalog_filters_category_date_location_status_and_keyword(self):
        match = self.create_inventory(
            item_name="Red headphones",
            found_location="Main Library",
            description="Red case and wireless headset",
        )
        self.create_inventory(
            item_name="Blue headphones",
            found_location="Cafeteria",
            description="Blue case",
        )
        self.authenticate(self.student)
        query = (
            "/api/catalog/?category=Elektronik&date="
            f"{timezone.localdate().isoformat()}&location=Library"
            "&status=Beklemede&q=wireless"
        )
        response = self.client.get(query)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["count"], 1)
        self.assertEqual(response.json["results"][0]["id"], match.pk)

    def test_catalog_rejects_search_fields_over_140_characters(self):
        self.authenticate(self.student)
        for field in ("q", "location"):
            with self.subTest(field=field):
                response = self.client.get(
                    "/api/catalog/",
                    query_string={field: "x" * 141},
                )
                self.assertEqual(response.status_code, 400)
                self.assertIn(field, response.json)

    def test_catalog_excludes_delivered_and_hides_private_fields(self):
        active = self.create_inventory()
        self.create_inventory(
            item_name="Delivered headphones",
            status=InventoryStatus.DELIVERED,
        )
        self.authenticate(self.student)
        response = self.client.get("/api/catalog/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["count"], 1)
        self.assertEqual(response.json["results"][0]["id"], active.pk)
        self.assertNotIn("storage_code", response.json["results"][0])
        self.assertNotIn("secret_details", response.json["results"][0])

    def test_public_catalog_service_excludes_delivered_items(self):
        active = self.create_inventory()
        self.create_inventory(status=InventoryStatus.DELIVERED)
        self.assertEqual(
            list(filter_public_found_items().values_list("pk", flat=True)),
            [active.pk],
        )

    def test_public_item_serializer_omits_private_fields(self):
        item = self.create_inventory()
        serialized = serialize_public_item(item)
        self.assertNotIn("secret_details", serialized)
        self.assertNotIn("storage_code", serialized)

    def test_catalog_detail_hides_private_fields(self):
        item = self.create_inventory()
        self.authenticate(self.student)
        response = self.client.get(f"/api/catalog/{item.pk}/")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("storage_code", response.json)
        self.assertNotIn("secret_details", response.json)

    def test_catalog_does_not_return_delivered_item_details(self):
        item = self.create_inventory(status=InventoryStatus.DELIVERED)
        self.authenticate(self.student)
        response = self.client.get(f"/api/catalog/{item.pk}/")
        self.assertEqual(response.status_code, 404)

    def test_empty_catalog_has_no_results_message(self):
        self.authenticate(self.student)
        response = self.client.get("/api/catalog/?q=no-match")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["count"], 0)
        self.assertEqual(response.json["message"], "Kayıt bulunamadı.")

    def test_catalog_rejects_invalid_filter_date_in_turkish(self):
        self.authenticate(self.student)
        response = self.client.get("/api/catalog/?date=not-a-date")
        self.assertEqual(response.status_code, 400)
        self.assertIn("Tarih", response.json["date"][0])

    def test_catalog_detail_unknown_id_returns_turkish_404(self):
        self.authenticate(self.student)
        response = self.client.get("/api/catalog/999999/")
        self.assertEqual(response.status_code, 404)
        self.assertIn("bulunamadı", response.json["detail"])

    def test_inventory_detail_reports_same_locker_count(self):
        first = self.create_inventory(storage_code="R-02")
        self.create_inventory(storage_code="R-02", item_name="Second item")
        self.authenticate(self.security)
        response = self.client.get(f"/api/security/inventory/{first.pk}/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["same_locker_count"], 2)

    def test_malformed_json_returns_turkish_400(self):
        response = self.client.post(
            "/api/auth/login/",
            data="{broken",
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("JSON", response.json["detail"])

    def test_non_object_json_returns_validation_error(self):
        response = self.client.post("/api/auth/register/", json=["not", "an", "object"])
        self.assertEqual(response.status_code, 400)
        self.assertIn("non_field_errors", response.json)

    def test_unsupported_http_method_returns_turkish_405(self):
        response = self.client.get("/api/auth/login/")
        self.assertEqual(response.status_code, 405)
        self.assertIn("desteklenmiyor", response.json["detail"])

    def test_unknown_api_route_returns_json_404(self):
        response = self.client.get("/api/not-a-route/")
        self.assertEqual(response.status_code, 404)
        self.assertIn("bulunamadı", response.json["detail"])

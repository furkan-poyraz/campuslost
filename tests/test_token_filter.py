"""Flask API JWT token yaşam döngüsü, korumalı servis testleri ve dış servis erişim filtresi."""

from datetime import timedelta

from django.test import TestCase, override_settings
from django.utils import timezone

from accounts.models import User, UserRole
from accounts.tokens import (
    TokenValidationError,
    create_access_token,
    create_refresh_token,
    issue_tokens_for_user,
    validate_jwt_access_token,
)
from items.constants import InventoryStatus, ItemCategory
from items.models import FoundItemInventory


class FlaskJWTAndServiceFilterTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.student = User.objects.create_user(
            email="ogr.jwt@campus.test",
            password="Ogrenci123!",
            full_name="JWT Öğrenci",
            role=UserRole.STUDENT_STAFF,
        )
        cls.security = User.objects.create_user(
            email="guv.jwt@campus.test",
            password="Guvenlik123!",
            full_name="JWT Güvenlik",
            role=UserRole.SECURITY,
        )

    def setUp(self):
        from campuslost.flask_app import create_app

        self.app = create_app({"TESTING": True, "SECRET_KEY": "pytest-only-key"})
        self.client = self.app.test_client()

    def _bearer(self, user) -> dict:
        token = issue_tokens_for_user(user)["access"]
        return {"Authorization": f"Bearer {token}"}

    def test_register_and_login_return_jwt_access_and_refresh_tokens(self):
        reg = self.client.post(
            "/api/auth/register/",
            json={
                "full_name": "Yeni Öğrenci",
                "email": "yeni.jwt@campus.test",
                "password": "YeniParola1!",
                "password_confirm": "YeniParola1!",
            },
        )
        self.assertEqual(reg.status_code, 201)
        self.assertIn("access", reg.json)
        self.assertIn("refresh", reg.json)
        self.assertEqual(reg.json["token_type"], "Bearer")

        # Yeni istemciyle (oturum çerezi olmadan) doğrudan JWT ile /api/auth/me/ erişimi
        stateless_client = self.app.test_client()
        me = stateless_client.get(
            "/api/auth/me/",
            headers={"Authorization": f"Bearer {reg.json['access']}"},
        )
        self.assertEqual(me.status_code, 200)
        self.assertEqual(me.json["email"], "yeni.jwt@campus.test")

        login = stateless_client.post(
            "/api/auth/login/",
            json={"email": self.student.email, "password": "Ogrenci123!"},
        )
        self.assertEqual(login.status_code, 200)
        self.assertIn("access", login.json)
        self.assertIn("refresh", login.json)

    def test_token_obtain_refresh_verify_and_claims(self):
        obtain = self.client.post(
            "/api/auth/token/",
            json={"email": self.student.email, "password": "Ogrenci123!"},
        )
        self.assertEqual(obtain.status_code, 200)
        access = obtain.json["access"]
        refresh = obtain.json["refresh"]
        self.assertEqual(obtain.json["user"]["role"], UserRole.STUDENT_STAFF)

        payload = validate_jwt_access_token(access)
        self.assertEqual(payload["email"], self.student.email)
        self.assertEqual(payload["role"], UserRole.STUDENT_STAFF)
        self.assertEqual(payload["full_name"], self.student.full_name)

        verify = self.client.post("/api/auth/token/verify/", json={"token": access})
        self.assertEqual(verify.status_code, 200)
        self.assertTrue(verify.json["valid"])
        self.assertEqual(verify.json["token_type"], "access")

        refreshed = self.client.post(
            "/api/auth/token/refresh/",
            json={"refresh": refresh},
        )
        self.assertEqual(refreshed.status_code, 200)
        new_access = refreshed.json["access"]

        me = self.client.get(
            "/api/auth/me/",
            headers={"Authorization": f"Bearer {new_access}"},
        )
        self.assertEqual(me.status_code, 200)
        self.assertEqual(me.json["email"], self.student.email)

    def test_jwt_logout_revokes_access_and_refresh_token_session(self):
        response = self.client.post(
            "/api/auth/token/",
            json={"email": self.student.email, "password": "Ogrenci123!"},
        )
        self.assertEqual(response.status_code, 200)
        access = response.json["access"]
        refresh = response.json["refresh"]

        refreshed = self.client.post(
            "/api/auth/token/refresh/",
            json={"refresh": refresh},
        )
        self.assertEqual(refreshed.status_code, 200)

        another_session = self.client.post(
            "/api/auth/token/",
            json={"email": self.student.email, "password": "Ogrenci123!"},
        )
        self.assertEqual(another_session.status_code, 200)

        logout = self.client.post(
            "/api/auth/logout/",
            headers={"Authorization": f"Bearer {access}"},
        )
        self.assertEqual(logout.status_code, 200)

        for token_name, token in (
            ("original", access),
            ("refreshed", refreshed.json["access"]),
        ):
            with self.subTest(token=token_name):
                revoked_access = self.client.get(
                    "/api/auth/me/",
                    headers={"Authorization": f"Bearer {token}"},
                )
                self.assertEqual(revoked_access.status_code, 401)

        revoked_refresh = self.client.post(
            "/api/auth/token/refresh/",
            json={"refresh": refresh},
        )
        self.assertEqual(revoked_refresh.status_code, 401)

        revoked_verify = self.client.post(
            "/api/auth/token/verify/",
            json={"token": access},
        )
        self.assertEqual(revoked_verify.status_code, 401)

        other_session_refresh = self.client.post(
            "/api/auth/token/refresh/",
            json={"refresh": another_session.json["refresh"]},
        )
        self.assertEqual(other_session_refresh.status_code, 200)

    def test_jwt_authenticates_student_and_security_services_without_csrf(self):
        # Öğrenci JWT ile kayıp ilanı oluşturabilir (CSRF olmadan) ve kataloğu görebilir
        create_lost = self.client.post(
            "/api/lost-listings/",
            json={
                "item_name": "Siyah Kulaklık",
                "category": ItemCategory.ELEKTRONIK,
                "lost_date": timezone.localdate().isoformat(),
                "estimated_location": "Kütüphane",
                "description": "Kablosuz kulaklık",
            },
            headers=self._bearer(self.student),
        )
        self.assertEqual(create_lost.status_code, 201)
        self.assertEqual(create_lost.json["status"], "Aktif İlan")

        overview = self.client.get("/api/", headers=self._bearer(self.student))
        self.assertEqual(overview.status_code, 200)
        self.assertEqual(
            overview.json["authenticated_user"]["role"], UserRole.STUDENT_STAFF
        )

        # Güvenlik JWT ile envanter oluşturabilir (CSRF olmadan) ve panel/detay görebilir
        create_inv = self.client.post(
            "/api/security/inventory/",
            json={
                "item_name": "Deri Cüzdan",
                "category": ItemCategory.CUZDAN_KART,
                "found_location": "Kantin",
                "found_date": timezone.localdate().isoformat(),
                "storage_code": "D-14",
                "description": "Kahverengi cüzdan",
                "secret_details": "İçinde kart var",
            },
            headers=self._bearer(self.security),
        )
        self.assertEqual(create_inv.status_code, 201)
        item_id = create_inv.json["id"]

        panel = self.client.get(
            "/api/security/panel/",
            headers=self._bearer(self.security),
        )
        self.assertEqual(panel.status_code, 200)
        self.assertEqual(panel.json["total_count"], 1)
        self.assertEqual(
            panel.json["monthly_statistics"],
            {
                "month": timezone.localdate().strftime("%Y-%m"),
                "inventory_created_count": 1,
                "pending_count": 1,
                "approved_count": 0,
                "delivered_count": 0,
            },
        )

        catalog = self.client.get(
            f"/api/catalog/{item_id}/",
            headers=self._bearer(self.student),
        )
        self.assertEqual(catalog.status_code, 200)
        self.assertNotIn("secret_details", catalog.json)
        self.assertNotIn("storage_code", catalog.json)

        logout = self.client.post(
            "/api/auth/logout/",
            headers=self._bearer(self.student),
        )
        self.assertEqual(logout.status_code, 200)

    def test_invalid_tampered_expired_and_refresh_jwt_rejected_with_401(self):
        # Bozuk format
        bad_format = self.client.get(
            "/api/catalog/",
            headers={"Authorization": "Basic abc123"},
        )
        self.assertEqual(bad_format.status_code, 401)

        # Geçersiz token
        invalid = self.client.get(
            "/api/catalog/",
            headers={"Authorization": "Bearer gecersiz.jwt.token"},
        )
        self.assertEqual(invalid.status_code, 401)
        self.assertEqual(invalid.json["code"], "token_not_valid")

        # İmzası bozulmuş token
        valid = create_access_token(self.student)
        tampered = valid[:-1] + ("A" if valid[-1] != "A" else "B")
        resp_tampered = self.client.get(
            "/api/catalog/",
            headers={"Authorization": f"Bearer {tampered}"},
        )
        self.assertEqual(resp_tampered.status_code, 401)

        # Süresi dolmuş token
        expired = create_access_token(self.student, lifetime=timedelta(seconds=-10))
        resp_expired = self.client.get(
            "/api/catalog/",
            headers={"Authorization": f"Bearer {expired}"},
        )
        self.assertEqual(resp_expired.status_code, 401)

        # Refresh token access token olarak kullanılamaz
        refresh = create_refresh_token(self.student)
        with self.assertRaises(TokenValidationError):
            validate_jwt_access_token(refresh)
        resp_refresh = self.client.get(
            "/api/auth/me/",
            headers={"Authorization": f"Bearer {refresh}"},
        )
        self.assertEqual(resp_refresh.status_code, 401)

    def test_jwt_role_enforcement_returns_403_for_wrong_role(self):
        item = FoundItemInventory.objects.create(
            recorded_by=self.security,
            item_name="Anahtar",
            category=ItemCategory.ANAHTAR,
            found_location="Giriş",
            found_date=timezone.localdate(),
            storage_code="D-01",
            description="Metal anahtar",
            status=InventoryStatus.PENDING,
        )

        for url in (
            "/api/security/panel/",
            "/api/security/inventory/",
            f"/api/security/inventory/{item.pk}/",
            "/api/security/lost-listings/",
        ):
            with self.subTest(url=url):
                resp = self.client.get(url, headers=self._bearer(self.student))
                self.assertEqual(resp.status_code, 403)

        sec_on_student = self.client.get(
            "/api/lost-listings/",
            headers=self._bearer(self.security),
        )
        self.assertEqual(sec_on_student.status_code, 403)

    def test_inactive_user_jwt_rejected_with_401(self):
        inactive_user = User.objects.create_user(
            email="pasif@campus.test",
            password="PasifUser1!",
            full_name="Pasif Kullanıcı",
            role=UserRole.STUDENT_STAFF,
        )
        access = create_access_token(inactive_user)
        inactive_user.is_active = False
        inactive_user.save(update_fields=["is_active"])

        resp = self.client.get(
            "/api/auth/me/",
            headers={"Authorization": f"Bearer {access}"},
        )
        self.assertEqual(resp.status_code, 401)
        self.assertEqual(resp.json["code"], "user_inactive")

    @override_settings(
        SERVICE_ACCESS_TOKEN="campuslost-internal-secret-2026",
        SERVICE_ACCESS_TOKEN_REQUIRED=True,
    )
    def test_service_access_token_filter_blocks_external_requests(self):
        blocked = self.client.post(
            "/api/auth/token/",
            json={"email": self.student.email, "password": "Ogrenci123!"},
        )
        self.assertEqual(blocked.status_code, 403)
        self.assertEqual(blocked.json["code"], "invalid_service_token")

        wrong = self.client.post(
            "/api/auth/token/",
            json={"email": self.student.email, "password": "Ogrenci123!"},
            headers={"X-Service-Token": "yanlis-token"},
        )
        self.assertEqual(wrong.status_code, 403)

        ok_token = self.client.post(
            "/api/auth/token/",
            json={"email": self.student.email, "password": "Ogrenci123!"},
            headers={"X-Service-Token": "campuslost-internal-secret-2026"},
        )
        self.assertEqual(ok_token.status_code, 200)
        jwt_access = ok_token.json["access"]

        missing_svc = self.client.get(
            "/api/catalog/",
            headers={"Authorization": f"Bearer {jwt_access}"},
        )
        self.assertEqual(missing_svc.status_code, 403)

        both_ok = self.client.get(
            "/api/catalog/",
            headers={
                "X-Service-Token": "campuslost-internal-secret-2026",
                "Authorization": f"Bearer {jwt_access}",
            },
        )
        self.assertEqual(both_ok.status_code, 200)

    @override_settings(
        SERVICE_ACCESS_TOKEN="",
        SERVICE_ACCESS_TOKEN_REQUIRED=True,
    )
    def test_service_access_filter_fails_closed_when_required_but_unconfigured(self):
        resp = self.client.get("/api/catalog/")
        self.assertEqual(resp.status_code, 503)
        self.assertEqual(resp.json["code"], "service_token_not_configured")

    @override_settings(
        SERVICE_ACCESS_TOKEN="campuslost-internal-secret-2026",
        SERVICE_ACCESS_TOKEN_REQUIRED=True,
    )
    def test_options_preflight_passes_through_filters(self):
        resp = self.client.options("/api/auth/token/")
        self.assertNotIn(resp.status_code, (401, 403))

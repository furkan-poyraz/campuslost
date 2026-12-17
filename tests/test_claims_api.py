"""KH-05 (Sahiplik Talebi Oluşturma) ve KH-06 (İnceleme, Onaylama ve Gerekçeli Reddetme) backend testleri."""

from unittest import mock

from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase
from django.utils import timezone

from accounts.models import User, UserRole
from accounts.tokens import issue_tokens_for_user
from campuslost import store_claims
from campuslost.store_errors import IslemHatasi
from items.constants import ClaimStatus, InventoryStatus, ItemCategory
from items.models import ClaimRequest, FoundItemInventory
from items.services import (
    approve_claim_request,
    create_claim_request,
    deliver_claim_request,
    reject_claim_request,
)

VALID_PROOF = "Siyah deri cüzdanın iç gözünde sarı otobüs kartı ve 150 TL nakit var."
OTHER_PROOF = "Arka cebinde köşesi yırtık kütüphane kartım ve metal anahtar bulunuyor."


class KH05AndKH06ClaimsBackendTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.student_a = User.objects.create_user(
            email="ogr_a@campus.test",
            password="StudentA1!",
            full_name="Ayşe Öğrenci",
            role=UserRole.STUDENT_STAFF,
        )
        cls.student_b = User.objects.create_user(
            email="ogr_b@campus.test",
            password="StudentB1!",
            full_name="Mehmet Öğrenci",
            role=UserRole.STUDENT_STAFF,
        )
        cls.security = User.objects.create_user(
            email="guvenlik.claims@campus.test",
            password="Security1!",
            full_name="Ali Güvenlik",
            role=UserRole.SECURITY,
        )

    def setUp(self):
        from campuslost.flask_app import create_app

        self.app = create_app({"TESTING": True, "SECRET_KEY": "pytest-only-key"})
        self.client = self.app.test_client()

    def _bearer(self, user) -> dict:
        token = issue_tokens_for_user(user)["access"]
        return {"Authorization": f"Bearer {token}"}

    def _create_item(self, **overrides) -> FoundItemInventory:
        values = {
            "recorded_by": self.security,
            "item_name": "Siyah Deri Cüzdan",
            "category": ItemCategory.CUZDAN_KART,
            "found_location": "Mühendislik Kantini",
            "found_date": timezone.localdate(),
            "storage_code": "D-14",
            "description": "Kantin masasında bulundu.",
            "secret_details": "İç gözde sarı otobüs kartı ve 150 TL var.",
            "status": InventoryStatus.PENDING,
        }
        values.update(overrides)
        return FoundItemInventory.objects.create(**values)

    # ------------------------------------------------------------------
    # KH-05: Ayırt Edici Bilgi ile Sahiplik Talebi Oluşturma
    # ------------------------------------------------------------------
    def test_kh05_student_creates_claim_pending_and_item_becomes_under_review(self):
        item = self._create_item()
        resp = self.client.post(
            f"/api/catalog/{item.pk}/claims/",
            json={"proof_text": VALID_PROOF},
            headers=self._bearer(self.student_a),
        )
        self.assertEqual(resp.status_code, 201)
        data = resp.json
        self.assertEqual(data["status"], ClaimStatus.PENDING)
        self.assertEqual(data["inventory_status"], InventoryStatus.UNDER_REVIEW)
        self.assertEqual(data["proof_text"], VALID_PROOF)
        self.assertNotIn("secret_details", data)
        self.assertNotIn("storage_code", data)

        item.refresh_from_db()
        self.assertEqual(item.status, InventoryStatus.UNDER_REVIEW)

    def test_kh05_rejects_empty_and_short_proof_text(self):
        item = self._create_item()
        for bad_proof in ("", "   ", "kısa kanıt", "x" * 19, "   " + "a" * 19 + "   "):
            with self.subTest(proof=bad_proof):
                resp = self.client.post(
                    f"/api/catalog/{item.pk}/claims/",
                    json={"proof_text": bad_proof},
                    headers=self._bearer(self.student_a),
                )
                self.assertEqual(resp.status_code, 400)
                self.assertIn("proof_text", resp.json)
        self.assertEqual(ClaimRequest.objects.count(), 0)
        item.refresh_from_db()
        self.assertEqual(item.status, InventoryStatus.PENDING)

    def test_kh05_rejects_proof_text_over_140_characters(self):
        item = self._create_item()
        response = self.client.post(
            f"/api/catalog/{item.pk}/claims/",
            json={"proof_text": "x" * 141},
            headers=self._bearer(self.student_a),
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("proof_text", response.json)
        self.assertFalse(ClaimRequest.objects.exists())

    def test_kh05_prevents_duplicate_claim_by_same_user_on_same_item(self):
        item = self._create_item()
        first = self.client.post(
            f"/api/catalog/{item.pk}/claims/",
            json={"proof_text": VALID_PROOF},
            headers=self._bearer(self.student_a),
        )
        self.assertEqual(first.status_code, 201)

        duplicate = self.client.post(
            f"/api/catalog/{item.pk}/claims/",
            json={"proof_text": OTHER_PROOF},
            headers=self._bearer(self.student_a),
        )
        self.assertEqual(duplicate.status_code, 400)
        self.assertEqual(ClaimRequest.objects.filter(item=item, user=self.student_a).count(), 1)

    def test_kh05_rejects_claim_on_delivered_item_and_blocks_security_role(self):
        delivered_item = self._create_item(status=InventoryStatus.DELIVERED)
        resp_delivered = self.client.post(
            f"/api/catalog/{delivered_item.pk}/claims/",
            json={"proof_text": VALID_PROOF},
            headers=self._bearer(self.student_a),
        )
        self.assertEqual(resp_delivered.status_code, 400)
        self.assertFalse(ClaimRequest.objects.filter(item=delivered_item).exists())

        owner_delivered_item = self._create_item(status=InventoryStatus.FOUND)
        resp_owner_delivered = self.client.post(
            f"/api/catalog/{owner_delivered_item.pk}/claims/",
            json={"proof_text": VALID_PROOF},
            headers=self._bearer(self.student_a),
        )
        self.assertEqual(resp_owner_delivered.status_code, 400)
        self.assertFalse(ClaimRequest.objects.filter(item=owner_delivered_item).exists())

        active_item = self._create_item()
        resp_security = self.client.post(
            f"/api/catalog/{active_item.pk}/claims/",
            json={"proof_text": VALID_PROOF},
            headers=self._bearer(self.security),
        )
        self.assertEqual(resp_security.status_code, 403)

    def test_kh05_rejects_claim_when_delivery_timestamp_is_set(self):
        item = self._create_item(delivered_at=timezone.now())
        response = self.client.post(
            f"/api/catalog/{item.pk}/claims/",
            json={"proof_text": VALID_PROOF},
            headers=self._bearer(self.student_a),
        )
        self.assertEqual(response.status_code, 400)
        self.assertFalse(ClaimRequest.objects.filter(item=item).exists())

    def test_kh05_student_lists_only_own_claims(self):
        item = self._create_item()
        claim_a = create_claim_request(item=item, user=self.student_a, proof_text=VALID_PROOF)
        claim_b = create_claim_request(item=item, user=self.student_b, proof_text=OTHER_PROOF)

        list_a = self.client.get("/api/claims/", headers=self._bearer(self.student_a))
        self.assertEqual(list_a.status_code, 200)
        self.assertEqual(list_a.json["count"], 1)
        self.assertEqual(list_a.json["results"][0]["id"], claim_a.pk)

        # Başka kullanıcının talep detayı 404 döner
        other_detail = self.client.get(
            f"/api/claims/{claim_b.pk}/",
            headers=self._bearer(self.student_a),
        )
        self.assertEqual(other_detail.status_code, 404)

    # ------------------------------------------------------------------
    # KH-06: Sahiplik Taleplerini İnceleme, Onaylama ve Gerekçeli Reddetme
    # ------------------------------------------------------------------
    def test_kh06_security_lists_and_inspects_claims_with_secret_item_details(self):
        item = self._create_item()
        claim = create_claim_request(item=item, user=self.student_a, proof_text=VALID_PROOF)

        listing = self.client.get(
            f"/api/security/claims/?status=Beklemede&item_id={item.pk}",
            headers=self._bearer(self.security),
        )
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(listing.json["count"], 1)
        row = listing.json["results"][0]
        self.assertEqual(row["id"], claim.pk)
        self.assertEqual(row["proof_text"], VALID_PROOF)
        self.assertEqual(row["claimant"]["email"], self.student_a.email)
        self.assertEqual(row["item"]["storage_code"], "D-14")
        self.assertEqual(row["item"]["secret_details"], item.secret_details)

        detail = self.client.get(
            f"/api/security/claims/{claim.pk}/",
            headers=self._bearer(self.security),
        )
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.json["item"]["storage_code"], "D-14")

    def test_kh06_security_approves_claim_auto_rejects_siblings_and_chains_to_delivery(self):
        item = self._create_item()
        claim_a = create_claim_request(item=item, user=self.student_a, proof_text=VALID_PROOF)
        claim_b = create_claim_request(item=item, user=self.student_b, proof_text=OTHER_PROOF)

        approve_resp = self.client.post(
            f"/api/security/claims/{claim_a.pk}/approve/",
            headers=self._bearer(self.security),
        )
        self.assertEqual(approve_resp.status_code, 200)
        self.assertEqual(approve_resp.json["status"], ClaimStatus.APPROVED)
        self.assertEqual(approve_resp.json["decided_by"], self.security.pk)
        self.assertIsNotNone(approve_resp.json["decided_at"])

        # Diğer bekleyen talep otomatik gerekçeli reddedilir
        claim_b.refresh_from_db()
        self.assertEqual(claim_b.status, ClaimStatus.REJECTED)
        expected_reason = (
            "Bu eşya için başka bir kullanıcının sahiplik talebi güvenlik görevlisi "
            "tarafından onaylanmıştır. Aynı eşya için birden fazla sahiplik talebi "
            "kabul edilemediğinden talebiniz reddedilmiştir."
        )
        self.assertEqual(claim_b.rejection_reason, expected_reason)
        self.assertEqual(claim_b.decided_by, self.security)
        self.assertIsNotNone(claim_b.decided_at)

        other_owner_view = self.client.get(
            f"/api/claims/{claim_b.pk}/",
            headers=self._bearer(self.student_b),
        )
        self.assertEqual(other_owner_view.status_code, 200)
        self.assertEqual(other_owner_view.json["status"], ClaimStatus.REJECTED)
        self.assertEqual(other_owner_view.json["rejection_reason"], expected_reason)

        # Talep sahibi kendi kararını ve teslim bilgisini görür (KH-06 / KH-10)
        owner_view = self.client.get(
            f"/api/claims/{claim_a.pk}/",
            headers=self._bearer(self.student_a),
        )
        self.assertEqual(owner_view.status_code, 200)
        self.assertEqual(owner_view.json["status"], ClaimStatus.APPROVED)
        self.assertEqual(owner_view.json["delivery_notice"], "Güvenlikten teslim alabilirsiniz.")

        # Onaylanan talep KH-07 fiziksel teslimat ucuna sorunsuz bağlanır
        deliver_resp = self.client.post(
            f"/api/security/claims/{claim_a.pk}/deliver/",
            headers=self._bearer(self.security),
        )
        self.assertEqual(deliver_resp.status_code, 200)
        self.assertEqual(deliver_resp.json["inventory_status"], InventoryStatus.DELIVERED)

    def test_kh06_api_does_not_approve_claim_when_delivery_timestamp_is_set(self):
        item = self._create_item(delivered_at=timezone.now())
        claim = ClaimRequest.objects.create(
            item=item,
            user=self.student_a,
            proof_text=VALID_PROOF,
            status=ClaimStatus.PENDING,
        )
        response = self.client.post(
            f"/api/security/claims/{claim.pk}/approve/",
            headers=self._bearer(self.security),
        )
        self.assertEqual(response.status_code, 400)
        claim.refresh_from_db()
        self.assertEqual(claim.status, ClaimStatus.PENDING)

    def test_kh06_reject_requires_reason_saves_decision_and_restores_item_status(self):
        item = self._create_item()
        claim = create_claim_request(item=item, user=self.student_a, proof_text=VALID_PROOF)
        self.assertEqual(FoundItemInventory.objects.get(pk=item.pk).status, InventoryStatus.UNDER_REVIEW)

        # Ret gerekçesi olmadan reddedilemez (KH-06)
        no_reason = self.client.post(
            f"/api/security/claims/{claim.pk}/reject/",
            json={"rejection_reason": "   "},
            headers=self._bearer(self.security),
        )
        self.assertEqual(no_reason.status_code, 400)
        self.assertIn("rejection_reason", no_reason.json)
        self.assertEqual(ClaimRequest.objects.get(pk=claim.pk).status, ClaimStatus.PENDING)

        too_long = self.client.post(
            f"/api/security/claims/{claim.pk}/reject/",
            json={"rejection_reason": "x" * 141},
            headers=self._bearer(self.security),
        )
        self.assertEqual(too_long.status_code, 400)
        self.assertIn("rejection_reason", too_long.json)

        # Gerekçeli ret başarılı olur
        reason = "Verilen kart rengi ve içerik bilgisi eşya üzerindeki detaylarla uyuşmuyor."
        rejected = self.client.post(
            f"/api/security/claims/{claim.pk}/reject/",
            json={"rejection_reason": reason},
            headers=self._bearer(self.security),
        )
        self.assertEqual(rejected.status_code, 200)
        self.assertEqual(rejected.json["status"], ClaimStatus.REJECTED)
        self.assertEqual(rejected.json["rejection_reason"], reason)
        self.assertEqual(rejected.json["decided_by"], self.security.pk)

        # Başka aktif talep kalmadığı için eşya tekrar 'Beklemede' durumuna döner
        item.refresh_from_db()
        self.assertEqual(item.status, InventoryStatus.PENDING)

        # Talep sahibi ret gerekçesini görebilir
        owner_view = self.client.get(
            f"/api/claims/{claim.pk}/",
            headers=self._bearer(self.student_a),
        )
        self.assertEqual(owner_view.status_code, 200)
        self.assertEqual(owner_view.json["status"], ClaimStatus.REJECTED)
        self.assertEqual(owner_view.json["rejection_reason"], reason)

    def test_kh06_unified_decision_endpoint_supports_approve_and_reject(self):
        item_1 = self._create_item(item_name="Kulaklık")
        claim_1 = create_claim_request(item=item_1, user=self.student_a, proof_text=VALID_PROOF)
        resp_approve = self.client.post(
            f"/api/security/claims/{claim_1.pk}/decision/",
            json={"decision": ClaimStatus.APPROVED},
            headers=self._bearer(self.security),
        )
        self.assertEqual(resp_approve.status_code, 200)
        self.assertEqual(resp_approve.json["status"], ClaimStatus.APPROVED)

        item_2 = self._create_item(item_name="Saat")
        claim_2 = create_claim_request(item=item_2, user=self.student_a, proof_text=VALID_PROOF)
        missing_reason = self.client.post(
            f"/api/security/claims/{claim_2.pk}/decision/",
            json={"decision": ClaimStatus.REJECTED},
            headers=self._bearer(self.security),
        )
        self.assertEqual(missing_reason.status_code, 400)

        resp_reject = self.client.post(
            f"/api/security/claims/{claim_2.pk}/decision/",
            json={
                "decision": ClaimStatus.REJECTED,
                "rejection_reason": "Seri numarası eşleşmiyor.",
            },
            headers=self._bearer(self.security),
        )
        self.assertEqual(resp_reject.status_code, 200)
        self.assertEqual(resp_reject.json["status"], ClaimStatus.REJECTED)
        self.assertEqual(resp_reject.json["rejection_reason"], "Seri numarası eşleşmiyor.")

    def test_kh06_student_forbidden_on_all_security_claim_endpoints(self):
        item = self._create_item()
        claim = create_claim_request(item=item, user=self.student_a, proof_text=VALID_PROOF)
        headers = self._bearer(self.student_a)

        checks = [
            self.client.get("/api/security/claims/", headers=headers),
            self.client.get(f"/api/security/claims/{claim.pk}/", headers=headers),
            self.client.post(f"/api/security/claims/{claim.pk}/approve/", headers=headers),
            self.client.post(
                f"/api/security/claims/{claim.pk}/reject/",
                json={"rejection_reason": "Yetkisiz deneme"},
                headers=headers,
            ),
            self.client.post(
                f"/api/security/claims/{claim.pk}/decision/",
                json={"decision": ClaimStatus.APPROVED},
                headers=headers,
            ),
        ]
        self.assertEqual([r.status_code for r in checks], [403] * 5)

    def test_kh05_and_kh06_service_layer_unit_rules(self):
        item = self._create_item()
        with self.assertRaises(PermissionDenied):
            create_claim_request(item=item, user=self.security, proof_text=VALID_PROOF)

        claim = create_claim_request(item=item, user=self.student_a, proof_text=VALID_PROOF)
        with self.assertRaises(PermissionDenied):
            approve_claim_request(claim=claim, decided_by=self.student_b)
        with self.assertRaises(PermissionDenied):
            reject_claim_request(
                claim=claim,
                decided_by=self.student_b,
                rejection_reason="Yetkisiz ret",
            )
        with self.assertRaises(ValidationError):
            reject_claim_request(
                claim=claim,
                decided_by=self.security,
                rejection_reason="   ",
            )

        approve_claim_request(claim=claim, decided_by=self.security)
        with self.assertRaises(ValidationError):
            approve_claim_request(claim=claim, decided_by=self.security)
        with self.assertRaises(ValidationError):
            reject_claim_request(
                claim=claim,
                decided_by=self.security,
                rejection_reason="Sonradan reddedilemez",
            )
        with self.assertRaises(PermissionDenied):
            deliver_claim_request(claim=claim, delivered_by=self.student_a)
        delivered = deliver_claim_request(claim=claim, delivered_by=self.security)
        self.assertEqual(delivered.item.status, InventoryStatus.DELIVERED)
        self.assertIsNotNone(delivered.item.delivered_at)
        with self.assertRaises(ValidationError):
            deliver_claim_request(claim=claim, delivered_by=self.security)

    def test_store_claims_delegates_all_business_rules_to_items_services(self):
        """Web köprüsü (store_claims) kendi kural kopyasını tutmaz; tek kaynak items.services'tir."""
        fake_claim = mock.Mock(pk=42)
        with mock.patch.object(
            store_claims, "create_claim_request", return_value=fake_claim
        ) as mocked_create:
            created_id = store_claims.claim_item(
                10, user=self.student_a, proof_text=VALID_PROOF
            )
        self.assertEqual(created_id, 42)
        mocked_create.assert_called_once_with(
            item_id=10, user=self.student_a, proof_text=VALID_PROOF
        )

        with mock.patch.object(store_claims, "approve_claim_request") as mocked_approve:
            self.assertIsNone(store_claims.approve_claim(42, actor=self.security))
        mocked_approve.assert_called_once_with(claim_id=42, decided_by=self.security)

        with mock.patch.object(store_claims, "reject_claim_request") as mocked_reject:
            self.assertIsNone(
                store_claims.reject_claim(
                    42, actor=self.security, rejection_reason="Uyuşmuyor."
                )
            )
        mocked_reject.assert_called_once_with(
            claim_id=42,
            decided_by=self.security,
            rejection_reason="Uyuşmuyor.",
            require_reason=False,
        )

        with mock.patch.object(store_claims, "deliver_claim_request") as mocked_deliver:
            self.assertIsNone(store_claims.deliver_claim(42, actor=self.security))
        mocked_deliver.assert_called_once_with(claim_id=42, delivered_by=self.security)

        # items.services hatalarının IslemHatasi olarak aynen iletildiğini doğrula
        with mock.patch.object(
            store_claims,
            "create_claim_request",
            side_effect=ValidationError("Tek kaynak kural hatası"),
        ):
            with self.assertRaisesMessage(IslemHatasi, "Tek kaynak kural hatası"):
                store_claims.claim_item(10, user=self.student_a, proof_text=VALID_PROOF)

    def test_web_and_api_share_identical_claim_limits_and_role_enforcement(self):
        from campuslost import web

        self.assertEqual(web.TALEP_EN_AZ, store_claims.KANIT_EN_AZ)
        self.assertEqual(web.TALEP_EN_FAZLA, store_claims.KANIT_EN_FAZLA)

        item = self._create_item()
        unknown_role_user = mock.Mock(
            is_security_officer=False,
            is_student_staff=False,
        )
        with self.assertRaises(PermissionDenied):
            create_claim_request(item=item, user=unknown_role_user, proof_text=VALID_PROOF)
        with self.assertRaises(IslemHatasi):
            store_claims.claim_item(item.pk, user=unknown_role_user, proof_text=VALID_PROOF)

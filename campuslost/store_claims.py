"""Sahiplik talebi işlemleri: web_store.py köprüsündeki claim_requests işlevlerinin uyarlayıcısı.

Tüm sahiplik talebi iş kuralları tek kaynak olarak items.services içinde tanımlıdır;
bu modül web köprüsünün beklediği imzaları ve IslemHatasi sözleşmesini koruyarak
doğrudan items.services işlevlerine devreder.
"""

from django.core.exceptions import PermissionDenied, ValidationError

from campuslost.store_errors import IslemHatasi
from campuslost.web_adapter import foto_listesi, yerel_zaman
from items.models import ClaimRequest
from items.services import (
    CLAIM_PROOF_MAX_LENGTH,
    CLAIM_PROOF_MIN_LENGTH,
    CLAIM_REJECTION_REASON_MAX_LENGTH,
    approve_claim_request,
    create_claim_request,
    deliver_claim_request,
    reject_claim_request,
)

KANIT_EN_AZ = CLAIM_PROOF_MIN_LENGTH
KANIT_EN_FAZLA = CLAIM_PROOF_MAX_LENGTH
RET_GEREKCESI_EN_FAZLA = CLAIM_REJECTION_REASON_MAX_LENGTH

ESYA_YOK = "Eşya bulunamadı."
TALEP_YOK = "Talep bulunamadı."
MUKERRER_TALEP = "Bu eşya için zaten bir sahiplik talebiniz var."


def _servis_cagir(islem, **kwargs):
    """items.services işlevini çağırır; ValidationError/PermissionDenied hatalarını IslemHatasi'na çevirir."""
    try:
        return islem(**kwargs)
    except ValidationError as hata:
        mesaj = hata.messages[0] if hata.messages else str(hata)
        raise IslemHatasi(mesaj) from hata
    except PermissionDenied as hata:
        raise IslemHatasi(str(hata)) from hata


def claim_item(item_id, *, user, proof_text):
    """Sahiplik talebi ("Bu İlan Benim"). Girdi: FoundItemInventory.id, öğrenci/personel, proof_text (>=20 kr).
    Çıktı: yeni talep id'si (int). İş kuralları items.services.create_claim_request tarafından uygulanır.
    """
    talep = _servis_cagir(
        create_claim_request,
        item_id=item_id,
        user=user,
        proof_text=proof_text,
    )
    return talep.pk


def approve_claim(claim_id, *, actor):
    """Talebi onaylar. Girdi: claim_requests.id, güvenlik görevlisi. Çıktı: None.
    İş kuralları items.services.approve_claim_request tarafından uygulanır.
    """
    _servis_cagir(
        approve_claim_request,
        claim_id=claim_id,
        decided_by=actor,
    )


def deliver_claim(claim_id, *, actor):
    """Onaylanmış talebin fiziksel teslimatını ve envanter kapanış zamanını kaydeder.
    İş kuralları items.services.deliver_claim_request tarafından uygulanır.
    """
    _servis_cagir(
        deliver_claim_request,
        claim_id=claim_id,
        delivered_by=actor,
    )


def reject_claim(claim_id, *, actor, rejection_reason=""):
    """Talebi reddeder. Girdi: claim_requests.id, güvenlik görevlisi, isteğe bağlı ret gerekçesi. Çıktı: None.
    İş kuralları items.services.reject_claim_request tarafından uygulanır.
    """
    _servis_cagir(
        reject_claim_request,
        claim_id=claim_id,
        decided_by=actor,
        rejection_reason=rejection_reason,
        require_reason=False,
    )


def list_claim_requests():
    """Admin 'Talepler' listesi: yeni->eski; her biri
    {id, status, proof_text, created_at (naive yerel datetime), user {email, full_name}, item {title, location, images [{url}]}}.
    """
    talepler = (
        ClaimRequest.objects.filter(hidden_by_security=False)
        .select_related("user", "item")
        .order_by("-created_at", "-id")
    )
    return [
        {
            "id": t.pk,
            "status": t.status,
            "proof_text": t.proof_text,
            "created_at": yerel_zaman(t.created_at),
            "user": {"email": t.user.email, "full_name": t.user.full_name},
            "item": {
                "title": t.item.item_name,
                "location": t.item.found_location,
                "images": foto_listesi(t.item.photo),
            },
        }
        for t in talepler
    ]


def list_user_claims(user_id):
    """Kullanıcının sahiplik talepleri; hassas kanıt ve güvenliğe özel eşya bilgileri döndürülmez."""
    talepler = (
        ClaimRequest.objects.filter(user_id=user_id, hidden_by_user=False)
        .select_related("item")
        .order_by("-created_at", "-id")
    )
    return [
        {
            "id": t.pk,
            "status": t.status,
            "rejection_reason": t.rejection_reason,
            "created_at": yerel_zaman(t.created_at),
            "decided_at": yerel_zaman(t.decided_at),
            "item": {
                "id": t.item_id,
                "title": t.item.item_name,
                "category": t.item.category,
                "location": t.item.found_location,
                "status": t.item.status,
                "delivered_at": yerel_zaman(t.item.delivered_at),
            },
        }
        for t in talepler
    ]


def claimed_item_ids(user_id):
    """Kullanıcının talep açtığı envanter id'leri (list[int]); talep durumu ne olursa olsun."""
    return list(ClaimRequest.objects.filter(user_id=user_id).order_by("item_id").values_list("item_id", flat=True))

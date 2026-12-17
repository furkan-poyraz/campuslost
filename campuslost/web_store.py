"""Veri katmanı köprüsü: web.py'nin çağırdığı işlemler store_*.py modüllerine yönlendirilir.

web.py rol/CSRF/kimlik/girdi doğrulamasını yapar ve buradaki fonksiyonları çağırır; gerçek iş
store_claims (talepler), store_inventory (envanter) ve store_lost (kayıp ilanları) modüllerindedir.
Fonksiyon adları/imzaları o modüllerle birebir aynıdır (tests/test_web.py imzaları kilitler).

Sözleşme:
  * İş kuralı ihlali (kayıt yok, kendi ilanı, yinelenen talep, yetkisiz sahip...) IslemHatasi ile
    bildirilir; mesaj kullanıcıya olduğu gibi gösterilir (Türkçe). IslemHatasi doğrudan
    campuslost.store_errors'tan alınır: web.py'nin yakaladığı sınıf, veri katmanının fırlattığıyla
    aynı nesnedir (farklı sınıf olsaydı hata yakalanmaz ve 500 dönerdi).
  * Okuma kancaları (son 3) sayfa verisini döndürür; kayıt yoksa boş değer (liste/sözlük) verir.
  * Kullanıcı nesnesi accounts.models.User; yüklenen dosyalar UploadedFile
    (items.services.validate_photo_file ile doğrulanır). Kategoriler main'in
    items.constants.ItemCategory değerleridir (şablon değeri çevrilmiş gelir).
  * Fotoğraf: envanterde eşya başına tek fotoğraf (FoundItemInventory.photo, KH-03);
    kayıp ilanında çok fotoğraf (items.models.LostItemImage).
"""

from campuslost import store_claims, store_inventory, store_lost
from campuslost.store_errors import IslemHatasi

__all__ = (
    "IslemHatasi",
    "claim_item", "found_item", "approve_claim", "reject_claim", "edit_item", "delete_item",
    "edit_user_item", "close_user_listing", "delete_user_item", "attach_lost_images",
    "deliver_claim",
    "list_claim_requests", "list_user_claims", "claimed_item_ids", "lost_item_finders",
)


def claim_item(item_id, *, user, proof_text):
    """Sahiplik talebi ("Bu İlan Benim"). Girdi: FoundItemInventory.id, öğrenci/personel, proof_text (>=20 kr).
    Çıktı: yeni talep id'si (int). Kayıt yok/Teslim Edildi/aynı kullanıcının ikinci talebi -> IslemHatasi.
    Gövde: store_claims.claim_item (ClaimRequest).
    """
    return store_claims.claim_item(item_id, user=user, proof_text=proof_text)


def found_item(item_id, *, user):
    """Kayıp ilanı için "Bu İlanı Ben Buldum" bildirimi. Girdi: LostItemListing.id, bildiren kullanıcı.
    Çıktı: None. Kayıt yok veya ilan sahibi kendisi ise IslemHatasi; ilan durumu 'Bulundu' olur.
    Gövde: store_lost.found_item (LostItemFinder + LostItemListing.status güncellemesi).
    """
    return store_lost.found_item(item_id, user=user)


def approve_claim(claim_id, *, actor):
    """Talebi onaylar. Girdi: ClaimRequest.id, güvenlik görevlisi. Çıktı: None.
    Yalnızca 'Beklemede' talep onaylanır; fiziksel teslimat deliver_claim ile ayrı kaydedilir.
    Aynı eşyanın diğer bekleyen talepleri 'Reddedildi'ye çekilir. Gövde: store_claims.approve_claim.
    """
    return store_claims.approve_claim(claim_id, actor=actor)


def reject_claim(claim_id, *, actor, rejection_reason=""):
    """Talebi reddeder. Girdi: ClaimRequest.id, güvenlik görevlisi, isteğe bağlı ret gerekçesi. Çıktı: None.
    Yalnızca 'Beklemede' talep reddedilir (aksi IslemHatasi); envanter kaydına dokunulmaz.
    Gövde: store_claims.reject_claim.
    """
    if rejection_reason:
        return store_claims.reject_claim(claim_id, actor=actor, rejection_reason=rejection_reason)
    return store_claims.reject_claim(claim_id, actor=actor)


def deliver_claim(claim_id, *, actor):
    """Onaylanmış talep için fiziksel teslimatı kaydeder. Gövde: store_claims.deliver_claim."""
    return store_claims.deliver_claim(claim_id, actor=actor)


def edit_item(item_id, *, actor, fields, new_images, remove_image=False):
    """Envanter kaydını günceller. Girdi: FoundItemInventory.id, güvenlik görevlisi, new_images (UploadedFile listesi),
    fields = {item_name, category (ItemCategory), found_location, status (InventoryStatus), secret_details},
    remove_image (bool). Çıktı: None. Kayıt yoksa IslemHatasi.
    Eşya başına tek fotoğraf (FoundItemInventory.photo). Gövde: store_inventory.edit_item.
    """
    return store_inventory.edit_item(
        item_id, actor=actor, fields=fields, new_images=new_images, remove_image=remove_image
    )


def delete_item(item_id, *, actor):
    """Envanter kaydını kalıcı siler. Girdi: FoundItemInventory.id, güvenlik görevlisi. Çıktı: None.
    Kayıt yoksa IslemHatasi; bağlı talepler cascade silinir. Gövde: store_inventory.delete_item.
    """
    return store_inventory.delete_item(item_id, actor=actor)


def edit_user_item(item_id, *, user, fields, new_images, remove_image=False):
    """Kullanıcının kendi kayıp ilanını günceller. Girdi: LostItemListing.id, sahip kullanıcı, new_images (UploadedFile),
    fields = {item_name, category (ItemCategory), estimated_location, description}, remove_image (bool). Çıktı: None.
    Sahip değilse/kayıt yoksa IslemHatasi (başkasının ilanı sızdırılmaz). Gövde: store_lost.edit_user_item.
    """
    return store_lost.edit_user_item(
        item_id, user=user, fields=fields, new_images=new_images, remove_image=remove_image
    )


def close_user_listing(item_id, *, user):
    """Kullanıcının kendi kayıp ilanını 'Bulundu' olarak kapatır."""
    return store_lost.close_user_listing(item_id, user=user)


def delete_user_item(item_id, *, user):
    """Kullanıcının kendi kayıp ilanını siler. Girdi: LostItemListing.id, sahip kullanıcı. Çıktı: None.
    Sahip değilse/kayıt yoksa IslemHatasi; fotoğraf ve bulan kayıtları cascade silinir. Gövde: store_lost.delete_user_item.
    """
    return store_lost.delete_user_item(item_id, user=user)


def attach_lost_images(listing_id, *, user, files):
    """Yeni kayıp ilanına yüklenen fotoğrafları saklar (LostItemImage).
    Girdi: oluşturulmuş LostItemListing.id, sahip, files (UploadedFile listesi). Çıktı: None.
    Doğrulama ve sınırlar edit_user_item ile aynıdır. Gövde: store_lost.attach_lost_images.
    """
    return store_lost.attach_lost_images(listing_id, user=user, files=files)


def list_claim_requests():
    """Okuma kancası (admin 'Talepler'). Çıktı: yeni->eski talepler; her biri
    {id, status, proof_text, created_at (naive yerel datetime), user {email, full_name}, item {title, location, images [{url}]}}.
    Gövde: store_claims.list_claim_requests.
    """
    return store_claims.list_claim_requests()


def list_user_claims(user_id):
    """Kullanıcının sahiplik taleplerini ve kullanıcıya gösterilebilecek sonuç bilgilerini döndürür."""
    return store_claims.list_user_claims(user_id)


def claimed_item_ids(user_id):
    """Okuma kancası: kullanıcının talep açtığı envanter id'leri (list[int]; FoundItemInventory.id ile aynı tür).
    Gövde: store_claims.claimed_item_ids.
    """
    return store_claims.claimed_item_ids(user_id)


def lost_item_finders(listing_ids):
    """Okuma kancası: {kayıp ilanı id -> {email, full_name}} (bulan kişi; bulunmamışsa anahtar yok).
    Gövde: store_lost.lost_item_finders.
    """
    return store_lost.lost_item_finders(listing_ids)

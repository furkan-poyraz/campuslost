"""Kayıp ilanı işlemleri: web_store köprüsündeki kayıp ilanı fonksiyonlarının Django ORM karşılığı.

İşlev adları ve imzaları web_store.py ile birebir aynıdır. İş kuralı ihlali IslemHatasi ile bildirilir
(mesaj kullanıcıya olduğu gibi gösterilir). Düzenleme/silme/fotoğraf işlemlerinde kaydı olmayan ile
sahibi olmayan kullanıcı AYNI mesajı alır; böylece başkasının ilanının varlığı sızmaz.
"""

import logging

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from campuslost.store_errors import IslemHatasi
from campuslost.text_limits import MAX_FREE_TEXT_LENGTH
from items.constants import (
    ClaimStatus,
    FOUND_LISTING_RETENTION,
    InventoryStatus,
    ItemCategory,
    LostListingStatus,
)
from items.models import (
    ClaimRequest,
    FoundItemInventory,
    LostItemFinder,
    LostItemImage,
    LostItemListing,
)
from items.services import validate_photo_file

logger = logging.getLogger(__name__)

MAX_LOST_IMAGES = 1  # ilan başına toplam fotoğraf sınırı
ILAN_YOK = "İlan bulunamadı."
BULUNDU_ZATEN = "Bu ilan için bulundu bildirimi zaten yapıldı."
TESLIM_EDILDI_GUNCELLEME = "Sahibine teslim edilen ilanlar güncellenemez."


# ---------------------------------------------------------------------------
# Ortak yardımcılar
# ---------------------------------------------------------------------------
def _sahip_ilani(item_id, user, *, kilitle=False):
    """Kullanıcının kendi ilanı. Kayıt yoksa veya başkasınınsa aynı IslemHatasi (varlık sızmaz).

    kilitle=True satırı transaction içinde kilitler (SQLite'ta etkisizdir, PostgreSQL/MySQL'de yarışı önler).
    """
    sorgu = LostItemListing.objects.filter(pk=item_id, owner=user)
    if kilitle:
        sorgu = sorgu.select_for_update()
    ilan = sorgu.first()
    if ilan is None:
        raise IslemHatasi(ILAN_YOK)
    return ilan


def _alanlari_dogrula(fields):
    """Düzenlenebilir dört alanı doğrular; temizlenmiş sözlük döner. lost_date/status asla geçmez."""
    temiz = {
        "item_name": _metin(
            fields, "item_name", "Eşya adı", MAX_FREE_TEXT_LENGTH
        )
    }
    kategori = fields.get("category")
    if kategori not in ItemCategory.values:
        raise IslemHatasi("Geçerli bir kategori seçiniz.")
    temiz["category"] = kategori
    temiz["estimated_location"] = _metin(
        fields, "estimated_location", "Tahmini konum", MAX_FREE_TEXT_LENGTH
    )
    temiz["description"] = _metin(
        fields, "description", "Açıklama", MAX_FREE_TEXT_LENGTH
    )
    return temiz


def _metin(fields, alan, etiket, en_fazla):
    """Zorunlu metin alanı: kırpılır; boş olamaz; en_fazla (modeldeki max_length) aşılamaz."""
    deger = str(fields.get(alan) or "").strip()
    if not deger:
        raise IslemHatasi("%s alanı boş bırakılamaz." % etiket)
    if en_fazla is not None and len(deger) > en_fazla:
        raise IslemHatasi("%s en fazla %d karakter olabilir." % (etiket, en_fazla))
    return deger


def _dosyalari_dogrula(files):
    """Hepsini doğrular (hiçbir şey yazmadan); ilk hata IslemHatasi(ilk mesaj) olur."""
    dosyalar = [f for f in (files or []) if f is not None]
    if len(dosyalar) > MAX_LOST_IMAGES:
        raise IslemHatasi("Yalnızca bir fotoğraf yükleyebilirsiniz.")
    for dosya in dosyalar:
        try:
            validate_photo_file(dosya)
        except ValidationError as hata:
            raise IslemHatasi(hata.messages[0]) from hata
    return dosyalar


def _gorsel_ekle(ilan, dosya):
    return LostItemImage.objects.create(listing=ilan, image=dosya)


def _dosyalari_sil(dosyalar):
    """(depo, ad) çiftlerini en iyi gayretle siler; hata yutulur (veritabanı kaydı zaten işlenmiştir)."""
    for depo, ad in dosyalar:
        if not ad:
            continue
        try:
            depo.delete(ad)
        except Exception:
            logger.warning("Fotoğraf dosyası silinemedi: %s", ad, exc_info=True)


def _kaydet(item_id, user, dosyalar, alanlar=None, remove_images=False):
    """Alan güncellemesi + fotoğraf değişimi/silme TEK transaction'da; ya hepsi ya hiçbiri.

    Sahipliği kilitler, yeni fotoğraf eskilerin yerini alır; silme istenirse tüm fotoğrafları kaldırır.
    Hata olursa bu çağrıda diske yazılmış fotoğraflar da silinir (yarım kayıt/artık dosya kalmaz).
    """
    kaydedilen = []
    try:
        with transaction.atomic():
            ilan = _sahip_ilani(item_id, user, kilitle=True)
            if ilan.status == LostListingStatus.FOUND:
                raise IslemHatasi(TESLIM_EDILDI_GUNCELLEME)
            eski_dosyalar = []
            if dosyalar or remove_images:
                eski_gorseller = list(ilan.images.all())
                eski_dosyalar = [
                    (g.image.storage, g.image.name) for g in eski_gorseller if g.image
                ]
                if eski_gorseller:
                    ilan.images.all().delete()
            if alanlar is not None:
                for ad, deger in alanlar.items():
                    setattr(ilan, ad, deger)
                ilan.save(update_fields=[*alanlar, "updated_at"])
            for dosya in dosyalar:
                kaydedilen.append(_gorsel_ekle(ilan, dosya))
            if eski_dosyalar:
                transaction.on_commit(lambda: _dosyalari_sil(eski_dosyalar))
    except Exception:
        _dosyalari_sil([(g.image.storage, g.image.name) for g in kaydedilen])
        raise


# ---------------------------------------------------------------------------
# web_store işlemleri
# ---------------------------------------------------------------------------
def found_item(item_id, *, user):
    """Kayıp ilanı için "Bu İlanı Ben Buldum" bildirimi. Girdi: LostItemListing.id, bildiren kullanıcı.
    Çıktı: None. Kayıt yok, ilan sahibi kendisi, ilan zaten 'Bulundu' veya güvenlik görevlisi ise IslemHatasi;
    bulan kaydı oluşturulur ve ilan durumu 'Bulundu' olur (tek transaction).
    """
    if getattr(user, "is_security_officer", False):
        raise IslemHatasi("Bu işlem yalnızca Öğrenci/Personel içindir.")
    try:
        with transaction.atomic():
            ilan = LostItemListing.objects.select_for_update().filter(pk=item_id).first()
            if ilan is None:
                raise IslemHatasi(ILAN_YOK)
            if ilan.owner_id == user.pk:
                raise IslemHatasi("Kendi ilanınız için bulundu bildirimi yapamazsınız.")
            if ilan.status == LostListingStatus.FOUND:
                raise IslemHatasi(BULUNDU_ZATEN)
            LostItemFinder.objects.create(listing=ilan, finder=user)
            ilan.status = LostListingStatus.FOUND
            ilan.found_at = timezone.now()
            ilan.save(update_fields=["status", "found_at", "updated_at"])
    except IntegrityError as hata:  # (ilan, bulan) çifti zaten kayıtlı
        raise IslemHatasi(BULUNDU_ZATEN) from hata


def edit_user_item(item_id, *, user, fields, new_images, remove_image=False):
    """Kullanıcının kendi kayıp ilanını günceller. Girdi: LostItemListing.id, sahip kullanıcı, new_images (UploadedFile),
    fields = {item_name, category (ItemCategory), estimated_location, description}. Çıktı: None.
    Sahip değilse/kayıt yoksa IslemHatasi('İlan bulunamadı.'); 'Sahibine Teslim Edildi' (Bulundu) durumundaki
    ilanlar güncellenemez; lost_date/status değişmez; en fazla tek fotoğraf yüklenebilir ve yenisi mevcut
    fotoğrafın yerini alır; remove_image=True tüm ilan fotoğraflarını kaldırır.
    """
    ilan = _sahip_ilani(item_id, user)  # önce sahiplik: başkasına girdi hatası bile sızdırılmaz
    if ilan.status == LostListingStatus.FOUND:
        raise IslemHatasi(TESLIM_EDILDI_GUNCELLEME)
    alanlar = _alanlari_dogrula(fields)
    dosyalar = _dosyalari_dogrula(new_images)
    _kaydet(item_id, user, dosyalar, alanlar, remove_images=remove_image)


def close_user_listing(item_id, *, user):
    """KH-08: İlan sahibinin kendi kaydını 'Bulundu' durumuna alıp kapatır."""
    with transaction.atomic():
        ilan = _sahip_ilani(item_id, user, kilitle=True)
        if ilan.status == LostListingStatus.FOUND:
            raise IslemHatasi("Bu ilan zaten bulundu olarak kapatılmış.")
        ilan.status = LostListingStatus.FOUND
        ilan.found_at = timezone.now()
        ilan.save(update_fields=["status", "found_at", "updated_at"])


def visible_lost_listings(queryset=None):
    """Beş saatlik süresi dolan 'Bulundu' ilanlarını akış sorgularından çıkarır."""
    if queryset is None:
        queryset = LostItemListing.objects.all()
    cutoff = timezone.now() - FOUND_LISTING_RETENTION
    return queryset.exclude(
        status=LostListingStatus.FOUND,
        found_at__lte=cutoff,
    )


def cleanup_expired_found_listings(*, batch_size=200):
    """Süresi dolan ilanları ve bağlı fotoğrafları siler.

    Devam eden sahiplik talepleri ve teslim edilmiş envanter kayıtları korunur.
    """
    deleted_count = 0
    cutoff = timezone.now() - FOUND_LISTING_RETENTION

    while True:
        files_to_delete = []
        with transaction.atomic():
            expired = list(
                LostItemListing.objects.filter(
                    status=LostListingStatus.FOUND,
                    found_at__lte=cutoff,
                )
                .order_by("found_at", "pk")
                .select_for_update()[:batch_size]
            )
            if not expired:
                break

            for listing in expired:
                files_to_delete.extend(
                    (image.image.storage, image.image.name)
                    for image in listing.images.all()
                    if image.image
                )
                listing.delete()

            transaction.on_commit(lambda files=files_to_delete: _dosyalari_sil(files))
            deleted_count += len(expired)

    while True:
        files_to_delete = []
        active_claim_item_ids = ClaimRequest.objects.filter(
            status__in=(ClaimStatus.PENDING, ClaimStatus.APPROVED)
        ).values("item_id")
        with transaction.atomic():
            expired_inventory = list(
                FoundItemInventory.objects.filter(found_at__lte=cutoff)
                .exclude(status=InventoryStatus.DELIVERED)
                .exclude(pk__in=active_claim_item_ids)
                .order_by("found_at", "pk")
                .select_for_update()[:batch_size]
            )
            if not expired_inventory:
                break

            for item in expired_inventory:
                if item.photo:
                    files_to_delete.append((item.photo.storage, item.photo.name))
                item.delete()

            transaction.on_commit(lambda files=files_to_delete: _dosyalari_sil(files))
            deleted_count += len(expired_inventory)

    return deleted_count


def delete_user_item(item_id, *, user):
    """Kullanıcının kendi kayıp ilanını siler. Girdi: LostItemListing.id, sahip kullanıcı. Çıktı: None.
    Sahip değilse/kayıt yoksa IslemHatasi('İlan bulunamadı.'); bulan kayıtları ve fotoğraf kayıtları cascade silinir,
    fotoğraf dosyaları commit sonrası en iyi gayretle silinir.
    """
    with transaction.atomic():
        ilan = _sahip_ilani(item_id, user, kilitle=True)
        dosyalar = [(g.image.storage, g.image.name) for g in ilan.images.all()]
        ilan.delete()
        transaction.on_commit(lambda: _dosyalari_sil(dosyalar))


def attach_lost_images(listing_id, *, user, files):
    """Yeni kayıp ilanına yüklenen fotoğrafları saklar. Girdi: oluşturulmuş LostItemListing.id, sahip,
    files (UploadedFile listesi). Çıktı: None. files boşsa bir şey yapılmaz; ilan başına tek fotoğraf sınırı
    ve doğrulama edit_user_item ile aynıdır; hepsi atomik kaydedilir.
    """
    ham = list(files or [])
    if not ham:
        return
    _sahip_ilani(listing_id, user)
    _kaydet(listing_id, user, _dosyalari_dogrula(ham))


def lost_item_finders(listing_ids):
    """{kayıp ilanı id -> {email, full_name}} (bulan kişi; bulunmamışsa anahtar yok).
    Bir ilanda birden çok kayıt varsa en eskisi alınır. Tek sorgu; boş girdi için sorgu yapılmaz.
    """
    idler = list(listing_ids or [])
    if not idler:
        return {}
    kayitlar = (
        LostItemFinder.objects.filter(listing_id__in=idler)
        .select_related("finder")
        .order_by("created_at", "id")
    )
    sonuc = {}
    for kayit in kayitlar:
        sonuc.setdefault(
            kayit.listing_id, {"email": kayit.finder.email, "full_name": kayit.finder.full_name}
        )
    return sonuc

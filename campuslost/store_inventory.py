"""Envanter işlemleri: web_store.py köprüsündeki edit_item/delete_item işlevlerinin Django ORM karşılığı.

İşlev adları/imzaları web_store.py ile birebir aynıdır; iş kuralı ihlali IslemHatasi ile bildirilir
(mesaj kullanıcıya olduğu gibi gösterilir). KH-03: eşya başına tek fotoğraf (FoundItemInventory.photo).
"""

import logging
from functools import partial

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from campuslost.store_errors import IslemHatasi
from campuslost.text_limits import MAX_FREE_TEXT_LENGTH
from items.constants import InventoryStatus, ItemCategory, normalize_choice_value
from items.models import FoundItemInventory
from items.services import validate_photo_file

logger = logging.getLogger(__name__)

ESYA_YOK = "Eşya bulunamadı."
AD_EN_FAZLA = MAX_FREE_TEXT_LENGTH


def _guvenlik_gerekli(actor):
    if not getattr(actor, "is_security_officer", False):
        raise IslemHatasi("Bu işlemi yalnızca Güvenlik Görevlisi yapabilir.")


def _zorunlu_metin(fields, alan, etiket):
    deger = str(fields.get(alan) or "").strip()
    if not deger:
        raise IslemHatasi("%s boş olamaz." % etiket)
    if len(deger) > AD_EN_FAZLA:
        raise IslemHatasi("%s en fazla %d karakter olabilir." % (etiket, AD_EN_FAZLA))
    return deger


def _dosya_sil(depo, ad):
    """En iyi gayretle dosya siler; hata yutulur (kayıt işlemi zaten tamamlandı)."""
    try:
        depo.delete(ad)
    except Exception:
        logger.warning("Fotoğraf dosyası silinemedi: %s", ad, exc_info=True)


def edit_item(item_id, *, actor, fields, new_images, remove_image=False):
    """Envanter kaydını günceller. Girdi: FoundItemInventory.id, güvenlik görevlisi, new_images (UploadedFile listesi),
    fields = {item_name, category (ItemCategory), found_location, status (InventoryStatus), secret_details},
    remove_image (bool). Çıktı: None.
    Teslim edilmiş kayıtlar değiştirilemez; teslim durumu yalnızca onaylı talebin teslim işlemiyle verilir.
    En çok bir yeni fotoğraf verilebilir; verilirse eskisinin yerine geçer. remove_image istenirse fotoğraf kaldırılır.
    """
    _guvenlik_gerekli(actor)
    kayit = FoundItemInventory.objects.filter(pk=item_id).first()
    if kayit is None:
        raise IslemHatasi(ESYA_YOK)

    ad = _zorunlu_metin(fields, "item_name", "Eşya adı")
    konum = _zorunlu_metin(fields, "found_location", "Bulunma yeri")
    kategori = fields.get("category")
    if kategori not in ItemCategory.values:
        raise IslemHatasi("Geçerli bir kategori seçiniz.")
    durum = normalize_choice_value(fields.get("status"), InventoryStatus.choices)
    if durum not in InventoryStatus.values:
        raise IslemHatasi("Geçerli bir durum seçiniz.")
    gizli = str(fields.get("secret_details") or "").strip()
    if len(gizli) > MAX_FREE_TEXT_LENGTH:
        raise IslemHatasi(
            "Gizli detay en fazla %d karakter olabilir." % MAX_FREE_TEXT_LENGTH
        )

    yeni = [f for f in (new_images or []) if f]
    if len(yeni) > 1:  # KH-03: en çok tek fotoğraf
        raise IslemHatasi("Yalnızca bir fotoğraf yükleyebilirsiniz.")
    for dosya in yeni:
        try:
            validate_photo_file(dosya)
        except ValidationError as hata:
            raise IslemHatasi(hata.messages[0])

    alanlar = [
        "item_name",
        "category",
        "found_location",
        "status",
        "found_at",
        "secret_details",
    ]
    with transaction.atomic():
        kayit = FoundItemInventory.objects.select_for_update().filter(pk=item_id).first()
        if kayit is None:
            raise IslemHatasi(ESYA_YOK)
        if (
            kayit.status in (InventoryStatus.FOUND, InventoryStatus.DELIVERED)
            or kayit.delivered_at is not None
        ):
            raise IslemHatasi("Teslim edilmiş envanter kaydı düzenlenemez.")
        if durum == InventoryStatus.DELIVERED:
            raise IslemHatasi("Teslim durumu yalnızca onaylı talep teslim edilirken kaydedilebilir.")
        depo = kayit.photo.storage
        eski_foto = kayit.photo.name if kayit.photo else None
        kayit.item_name = ad
        kayit.category = kategori
        kayit.found_location = konum
        if durum == InventoryStatus.FOUND:
            if kayit.status != InventoryStatus.FOUND or kayit.found_at is None:
                kayit.found_at = timezone.now()
        elif durum != InventoryStatus.UNDER_REVIEW:
            kayit.found_at = None
        kayit.status = durum
        kayit.secret_details = gizli
        if yeni:
            kayit.photo = yeni[0]
            alanlar.append("photo")
        elif remove_image:
            kayit.photo = None
            alanlar.append("photo")
        kayit.save(update_fields=alanlar + ["updated_at"])
        if (yeni or remove_image) and eski_foto:
            transaction.on_commit(partial(_dosya_sil, depo, eski_foto))


def delete_item(item_id, *, actor):
    """Envanter kaydını kalıcı siler. Girdi: FoundItemInventory.id, güvenlik görevlisi. Çıktı: None.
    Kayıt yoksa IslemHatasi; bağlı talepler cascade silinir, fotoğraf dosyası işlem onaylanınca silinir.
    """
    _guvenlik_gerekli(actor)
    with transaction.atomic():
        kayit = FoundItemInventory.objects.filter(pk=item_id).first()
        if kayit is None:
            raise IslemHatasi(ESYA_YOK)
        depo = kayit.photo.storage
        foto = kayit.photo.name if kayit.photo else None
        kayit.delete()
        if foto:
            transaction.on_commit(partial(_dosya_sil, depo, foto))

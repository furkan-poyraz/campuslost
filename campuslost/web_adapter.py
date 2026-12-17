"""Şablon sözleşmesi uyarlayıcısı: main model/servis çıktıları -> HTML şablonlarının beklediği sözlükler.

Şablonlar (campuslost/templates) kendi alan adlarını kullanır (title, location, secret_note,
images[].url ...); main ise item_name, found_location, secret_details, photo kullanır.
Bu modül yalnızca çeviri yapar; iş kuralı veya yazma işlemi içermez.

Kategori eşlemesi (şablon değeri <-> items.constants.ItemCategory):

  şablon -> main (kayıt oluşturma/düzenleme; çoktan-bire)
    Cüzdan, Kart   -> "Cüzdan ve Kart"
    Elektronik     -> "Elektronik"
    Giyim          -> "Çanta ve Giyim"
    Anahtar        -> "Anahtar"
    Diğer          -> "Diğer"
  main -> şablon (listeleme/gösterim; çoktan-bire)
    "Cüzdan ve Kart" -> Cüzdan     "Çanta ve Giyim"     -> Giyim
    "Gözlük ve Saat" -> Giyim      "Kitap ve Kırtasiye" -> Diğer
    "Elektronik" / "Anahtar" / "Diğer" -> aynı ad
  süzgeç (şablon değeri -> aranan main kategorileri)
    Cüzdan, Kart -> Cüzdan ve Kart | Giyim -> Çanta ve Giyim + Gözlük ve Saat | Diğer -> Diğer + Kitap ve Kırtasiye
Not: "Kart" ile oluşturulan kayıt listede "Cüzdan" görünür (main'de ayrı kategori yok).
"""

from django.db.models import Q
from django.utils import timezone

from items.constants import (
    InventoryStatus,
    ItemCategory,
    LostListingStatus,
    normalize_choice_value,
)
from items.models import FoundItemInventory, LostItemListing
from campuslost.store_lost import visible_lost_listings
from items.report_pdf import format_month_tr
from items.services import (
    filter_public_found_items,
    monthly_inventory_report_history,
    monthly_inventory_statistics,
    visible_found_inventory,
)

KATEGORI_SABLONDAN_ANA = {
    "Cüzdan": ItemCategory.CUZDAN_KART.value,
    "Kart": ItemCategory.CUZDAN_KART.value,
    "Elektronik": ItemCategory.ELEKTRONIK.value,
    "Giyim": ItemCategory.CANTA_GIYIM.value,
    "Anahtar": ItemCategory.ANAHTAR.value,
    "Diğer": ItemCategory.DIGER.value,
}

KATEGORI_ANADAN_SABLONA = {
    ItemCategory.CUZDAN_KART.value: "Cüzdan",
    ItemCategory.ELEKTRONIK.value: "Elektronik",
    ItemCategory.CANTA_GIYIM.value: "Giyim",
    ItemCategory.GOZLUK_SAAT.value: "Giyim",
    ItemCategory.ANAHTAR.value: "Anahtar",
    ItemCategory.KITAP_KIRTASIYE.value: "Diğer",
    ItemCategory.DIGER.value: "Diğer",
}

KATEGORI_FILTRE_GRUPLARI = {
    "Cüzdan": [ItemCategory.CUZDAN_KART.value],
    "Kart": [ItemCategory.CUZDAN_KART.value],
    "Elektronik": [ItemCategory.ELEKTRONIK.value],
    "Giyim": [ItemCategory.CANTA_GIYIM.value, ItemCategory.GOZLUK_SAAT.value],
    "Anahtar": [ItemCategory.ANAHTAR.value],
    "Diğer": [ItemCategory.DIGER.value, ItemCategory.KITAP_KIRTASIYE.value],
}

LISTE_SINIRI = 200  # şablonlarda sayfalama yok; tek sayfada gösterilecek en çok ilan


def kategori_ana(deger):
    """Şablon kategori değerini main kategorisine çevirir; bilinmeyen değer olduğu gibi döner (doğrulayıcı reddeder)."""
    return KATEGORI_SABLONDAN_ANA.get(deger, deger)


def kategori_sablon(ana):
    """Main kategorisini şablonun seçenek değerine çevirir."""
    return KATEGORI_ANADAN_SABLONA.get(ana, "Diğer")


def kategori_filtre(deger):
    """Süzgeç değerine karşılık gelen main kategorileri; bilinmeyen değer için boş liste."""
    if deger in KATEGORI_FILTRE_GRUPLARI:
        return list(KATEGORI_FILTRE_GRUPLARI[deger])
    if deger in ItemCategory.values:
        return [deger]
    return []


def yerel_zaman(deger):
    """Zaman dilimli datetime'ı naive yerel zamana çevirir (şablon filtreleri dönüşüm yapmaz)."""
    if deger is None:
        return None
    if timezone.is_aware(deger):
        deger = timezone.localtime(deger)
    return deger.replace(tzinfo=None)


def foto_listesi(alan):
    """FileField -> [{'url': ...}]; fotoğraf yoksa boş liste. URL'de virgül olmaz (galeri JS'i split(',') yapar)."""
    if not alan:
        return []
    try:
        url = alan.url
    except ValueError:
        return []
    return [{"url": url.replace(",", "%2C")}]


def _kullanici(user):
    return {"id": user.pk, "email": user.email, "full_name": user.full_name}


def ilan_katalog(kayit):
    """Herkese açık katalog kaydı. SADECE açık alanlar okunur (secret_details/storage_code sorguda zaten dışarıda)."""
    return {
        "id": kayit.pk,
        "title": kayit.item_name,
        "category": kategori_sablon(kayit.category),
        "ana_kategori": kayit.category,
        "location": kayit.found_location,
        "found_date": kayit.found_date,
        "description": kayit.description,
        "created_at": yerel_zaman(kayit.created_at),
        "status": kayit.get_status_display(),
        "status_value": kayit.status,
        "is_admin_post": True,
        "owner": None,
        "found_by": None,
        "images": foto_listesi(kayit.photo),
    }


def ilan_guvenlik(kayit):
    """Güvenlik envanteri kaydı (gizli not dahil; yalnızca güvenlik rolüne verilmelidir)."""
    return {
        "id": kayit.pk,
        "title": kayit.item_name,
        "category": kategori_sablon(kayit.category),
        "found_date": kayit.found_date,
        "location": kayit.found_location,
        "status": kayit.get_status_display(),
        "status_value": kayit.status,
        "found_at": yerel_zaman(kayit.found_at),
        "auto_delete_at": yerel_zaman(kayit.auto_delete_at),
        "secret_note": kayit.secret_details,
        "images": foto_listesi(kayit.photo),
    }


def kayip_foto_listesi(ilan):
    """İlanın LostItemImage kayıtları -> [{'url': ...}] (id sırası). Boş/geçersiz görsel atlanır, hata fırlatılmaz.

    ilan.images.all() kullanılır: liste sorgusu prefetch_related("images") yaptıysa ek sorgu atılmaz.
    """
    return [foto for gorsel in ilan.images.all() for foto in foto_listesi(gorsel.image)]


def ilan_kayip(ilan):
    """Öğrencinin kayıp ilanı; found_by None başlar (main'de bulan bilgisi tutulmaz, web_store.lost_item_finders doldurur).

    images için ilanlar prefetch_related("images") ile çekilmelidir (aksi hâlde ilan başına bir ek sorgu atılır)."""
    return {
        "id": ilan.pk,
        "title": ilan.item_name,
        "category": kategori_sablon(ilan.category),
        "ana_kategori": ilan.category,
        "location": ilan.estimated_location,
        "lost_date": ilan.lost_date,
        "description": ilan.description,
        "created_at": yerel_zaman(ilan.created_at),
        "status": ilan.get_status_display(),
        "status_value": ilan.status,
        "found_at": yerel_zaman(ilan.found_at),
        "auto_delete_at": yerel_zaman(ilan.auto_delete_at),
        "is_admin_post": False,
        "owner": _kullanici(ilan.owner),
        "found_by": None,
        "images": kayip_foto_listesi(ilan),
    }


def _kucult(metin):
    """Türkçe için İ/I dönüşümünü doğru yapan küçük harfe çevirme."""
    return str(metin).replace("İ", "i").replace("I", "ı").lower()


def katalog_ilanlari(*, q="", category="", location="", exact_date=None, status=""):
    """Herkese açık katalog: items.services.filter_public_found_items çağrılır ('Teslim Edildi' dönmez).

    Şablon kategorisi birden çok main kategorisine denk gelebildiği için servis grup başına çağrılır,
    sonuçlar (bulunma tarihi, kayıt zamanı) azalan sırada birleştirilir.
    """
    gruplar = [""]
    if category:
        gruplar = kategori_filtre(category)
        if not gruplar:
            return []
    kayitlar = {}
    for ana in gruplar:
        for kayit in filter_public_found_items(
            category=ana,
            location=location,
            keyword=q,
            exact_date=exact_date,
            status=status,
        )[:LISTE_SINIRI]:
            kayitlar[kayit.pk] = kayit
    sirali = sorted(kayitlar.values(), key=lambda k: (k.found_date, k.created_at), reverse=True)
    return [ilan_katalog(k) for k in sirali[:LISTE_SINIRI]]


def kullanici_kayip_ilanlari(user):
    """Kullanıcının kendi kayıp ilanları (yeni -> eski). Main'de bunun için servis yok; API görünümündeki sorgu birebir."""
    kayitlar = (
        visible_lost_listings(LostItemListing.objects.filter(owner=user))
        .select_related("owner")
        .prefetch_related("images")
        .order_by("-created_at")
    )
    return [ilan_kayip(k) for k in kayitlar[:LISTE_SINIRI]]


def tum_kayip_ilanlari():
    """Tüm kullanıcıların kayıp ilanları (yeni -> eski), ilan sahibi ve fotoğraflarıyla."""
    kayitlar = (
        visible_lost_listings(LostItemListing.objects.select_related("owner"))
        .prefetch_related("images")
        .order_by("-created_at")
    )
    return [ilan_kayip(k) for k in kayitlar]


def kayip_ilanlari_suz(ilanlar, *, q="", category="", location="", exact_date=None, status=""):
    """Kayıp ilanı sözlüklerine q/category/location/date/status süzgecini bellekte uygular."""
    gruplar = None
    if category:
        gruplar = kategori_filtre(category)
    konum = _kucult(location.strip())
    aranan = _kucult(q.strip())
    durum = normalize_choice_value(status.strip(), LostListingStatus.choices)
    sonuc = []
    for ilan in ilanlar:
        if gruplar is not None and ilan["ana_kategori"] not in gruplar:
            continue
        if konum and konum not in _kucult(ilan["location"]):
            continue
        if exact_date is not None and ilan.get("lost_date") != exact_date:
            continue
        if durum and ilan.get("status_value", ilan.get("status")) != durum:
            continue
        if aranan and not any(aranan in _kucult(ilan[a]) for a in ("title", "description", "location", "ana_kategori")):
            continue
        sonuc.append(ilan)
    return sonuc


def guvenlik_envanteri(
    *, q="", category="", location="", exact_date=None, status="", include_hidden_archive=True
):
    """Güvenlik envanteri listesi. Main'de bunun için servis yok; items.views.inventory_list_view sorgusu birebir
    (kategori grubu, tarih ve konum süzgeci eklenmiş hâliyle)."""
    kayitlar = visible_found_inventory()
    if not include_hidden_archive:
        kayitlar = kayitlar.filter(hidden_from_archive=False)
    if category:
        gruplar = kategori_filtre(category)
        if not gruplar:
            return []
        kayitlar = kayitlar.filter(category__in=gruplar)
    if status:
        status_value = normalize_choice_value(status, InventoryStatus.choices)
        kayitlar = kayitlar.filter(status=status_value)
    if location:
        kayitlar = kayitlar.filter(found_location__icontains=location)
    if exact_date is not None:
        kayitlar = kayitlar.filter(found_date=exact_date)
    if q:
        kayitlar = kayitlar.filter(
            Q(item_name__icontains=q)
            | Q(inventory_code__icontains=q)
            | Q(storage_code__icontains=q)
            | Q(found_location__icontains=q)
            | Q(description__icontains=q)
            | Q(secret_details__icontains=q)
        )
    return [ilan_guvenlik(k) for k in kayitlar.order_by("-created_at")[:LISTE_SINIRI]]


def admin_istatistikleri():
    """Güvenlik panelinde gösterilecek aylık envanter ve talep istatistikleri."""
    return monthly_inventory_statistics()


def admin_istatistik_raporlari(limit=24):
    """Güvenlik paneli için kaynak ilanlardan bağımsız aylık rapor geçmişi."""
    raporlar = monthly_inventory_report_history(limit=limit)
    en_yuksek = max(
        (
            max(
                r["inventory_created_count"],
                r["approved_count"],
                r["delivered_count"],
            )
            for r in raporlar
        ),
        default=1,
    ) or 1
    sonuc = []
    for r in raporlar:
        inv = r["inventory_created_count"]
        app = r["approved_count"]
        deliv = r["delivered_count"]
        sonuc.append(
            {
                **r,
                "month_label": format_month_tr(r["month"]),
                "inv_pct": round((inv / en_yuksek) * 100) if inv > 0 else 0,
                "app_pct": round((app / en_yuksek) * 100) if app > 0 else 0,
                "del_pct": round((deliv / en_yuksek) * 100) if deliv > 0 else 0,
            }
        )
    return sonuc

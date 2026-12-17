"""CampusLost şema kuralları testleri (NFR-07, İ-28).

Her adlandırılmış CHECK, UNIQUE ve kısmi UNIQUE indeks KURAL_TESTLERI haritasında bir teste bağlıdır.
Harita ile şemadaki (sqlite_master) kurallar birebir eşleşmezse test_her_kural_bir_teste_bagli kırılır.
Kural adları ve gerekçeleri docs/veritabani-tasarimi.xlsx "Kısıtlar ve İndeksler" sayfasındandır.

Çalıştırma (repo kökünden):  pytest -v -o addopts="" database/tests

Tablo ve sütun adları bu dosyadaki sabitlerden gelir (SQL'de parametre olamazlar); değerler her zaman
? ile bağlanır (NFR-05). Uygulamanın doğruladığı kurallar (boş metin, ilan/bildirim değer kümesi,
durum geçişleri) DB'de olmadığı için burada sınanmaz.
"""
import re
import sqlite3

import pytest

from database.tests.conftest import YABANCI_ANAHTARLAR

# Tablo güdümlü kural aileleri; kural adı Excel'deki adlandırmadan türetilir: ck_<tablo>_<sütun>_<ek>.
UZUNLUK = [  # (tablo, sütun, en çok karakter)
    ("users", "email", 254), ("users", "password_hash", 128), ("users", "full_name", 140),
    ("lost_listings", "core_item_name", 140), ("lost_listings", "core_category", 50),
    ("lost_listings", "estimated_location", 140), ("lost_listings", "core_description", 140),
    ("lost_listings", "status", 30),
    ("lost_listing_photos", "photo_path", 100),
    ("inventory_items", "core_item_name", 140), ("inventory_items", "core_category", 50),
    ("inventory_items", "core_found_location", 140), ("inventory_items", "storage_code", 50),
    ("inventory_items", "core_description", 140),
    ("found_reports", "core_item_name", 140), ("found_reports", "core_category", 50),
    ("found_reports", "core_found_location", 140), ("found_reports", "core_description", 140),
    ("found_reports", "status", 30),
]
TARIHLER = [  # (tablo, sütun)
    ("lost_listings", "lost_date"), ("inventory_items", "core_found_date"), ("found_reports", "core_found_date"),
]
ZAMANLAR = [  # (tablo, sütun)
    ("lost_listing_finders", "core_created_at"), ("inventory_items", "delivered_at"),
    ("inventory_items", "core_created_at"), ("ownership_claims", "decided_at"),
    ("match_notifications", "created_at"), ("match_notifications", "read_at"),
]
DEGER_KUMELERI = [  # (tablo, sütun, geçerli değerler, geçersiz değerler, satıra eklenecek ek sütunlar)
    ("users", "role", ("Öğrenci/Personel", "Güvenlik Görevlisi"), ("Admin", "öğrenci/personel"), {}),
    ("inventory_items", "status", ("Beklemede", "İnceleniyor", "Teslim Edildi"), ("Teslim", "beklemede"), {}),
    ("ownership_claims", "status", ("Beklemede", "Onaylandı", "Reddedildi"), ("İptal", "onaylandı"),
     {"rejection_reason": "Tanım uyuşmuyor"}),
]
ISTEGE_BAGLI_METINLER = [  # (tablo, sütun, en çok karakter)
    ("inventory_items", "secret_details", 140), ("inventory_items", "photo_path", 100),
    ("ownership_claims", "rejection_reason", 140),
]

# Tüm NOT NULL sütunlar (id hariç; DEFAULT değeri olan sütunlarda açık None verilince de NOT NULL devreye girer).
ZORUNLU_SUTUNLAR = [
    ("users", "email"), ("users", "password_hash"), ("users", "full_name"), ("users", "role"),
    ("lost_listings", "owner_id"), ("lost_listings", "core_item_name"), ("lost_listings", "core_category"),
    ("lost_listings", "lost_date"), ("lost_listings", "estimated_location"), ("lost_listings", "core_description"),
    ("lost_listings", "status"),
    ("lost_listing_photos", "core_listing_id"), ("lost_listing_photos", "photo_path"),
    ("lost_listing_finders", "core_listing_id"), ("lost_listing_finders", "finder_id"),
    ("lost_listing_finders", "core_created_at"),
    ("found_reports", "reporter_id"), ("found_reports", "core_item_name"), ("found_reports", "core_category"),
    ("found_reports", "core_found_location"), ("found_reports", "core_found_date"),
    ("found_reports", "core_description"), ("found_reports", "status"),
    ("inventory_items", "core_item_name"), ("inventory_items", "core_category"),
    ("inventory_items", "core_found_location"), ("inventory_items", "core_found_date"),
    ("inventory_items", "storage_code"), ("inventory_items", "core_description"), ("inventory_items", "status"),
    ("inventory_items", "recorded_by_id"), ("inventory_items", "core_created_at"),
    ("ownership_claims", "item_id"), ("ownership_claims", "user_id"), ("ownership_claims", "proof_text"),
    ("ownership_claims", "status"),
    ("match_notifications", "recipient_id"), ("match_notifications", "lost_listing_id"),
    ("match_notifications", "found_item_id"),
]

# STRICT tablolarda INTEGER sütunlara metin yazılamayacağını sınamak için (tablo, sütun, beklenen hata).
STRICT_INTEGER_SUTUNLAR = [
    ("users", "id", "datatype mismatch"),
    *[
        (t, s, f"cannot store TEXT value in INTEGER column {t}.{s}")
        for t, s in [
            ("lost_listings", "owner_id"),
            ("lost_listing_photos", "core_listing_id"),
            ("lost_listing_finders", "core_listing_id"),
            ("lost_listing_finders", "finder_id"),
            ("found_reports", "reporter_id"),
            ("found_reports", "approved_inventory_id"),
            ("inventory_items", "recorded_by_id"),
            ("ownership_claims", "item_id"),
            ("ownership_claims", "user_id"),
            ("ownership_claims", "decided_by_id"),
            ("match_notifications", "recipient_id"),
            ("match_notifications", "lost_listing_id"),
            ("match_notifications", "found_item_id"),
        ]
    ],
]

# Şemadaki 13 düzenli indeks (idx_*) ve 2 kısmi tekil indeks (uq_*): ad -> (tablo, sütunlar, benzersiz_mi).
BEKLENEN_INDEKSLER = {
    "idx_lost_listings_owner_id": ("lost_listings", ("owner_id",), False),
    "idx_lost_listing_photos_core_listing_id": ("lost_listing_photos", ("core_listing_id",), False),
    "idx_lost_listing_finders_finder_id": ("lost_listing_finders", ("finder_id",), False),
    "idx_found_reports_reporter_id": ("found_reports", ("reporter_id",), False),
    "idx_found_reports_approved_inventory_id": ("found_reports", ("approved_inventory_id",), False),
    "idx_inventory_items_recorded_by_id": ("inventory_items", ("recorded_by_id",), False),
    "idx_inventory_items_core_category": ("inventory_items", ("core_category",), False),
    "idx_inventory_items_core_found_date": ("inventory_items", ("core_found_date",), False),
    "idx_inventory_items_core_found_location": ("inventory_items", ("core_found_location",), False),
    "idx_inventory_items_status": ("inventory_items", ("status",), False),
    "idx_ownership_claims_item_id": ("ownership_claims", ("item_id",), False),
    "idx_ownership_claims_user_id": ("ownership_claims", ("user_id",), False),
    "idx_ownership_claims_decided_by_id": ("ownership_claims", ("decided_by_id",), False),
    "uq_ownership_claims_active_per_user_item": ("ownership_claims", ("item_id", "user_id"), True),
    "uq_ownership_claims_one_approved_per_item": ("ownership_claims", ("item_id",), True),
    "idx_match_notifications_recipient_read_created": ("match_notifications", ("recipient_id", "read_at", "created_at"), False),
}

# Kural adı -> o kuralı sınayan test fonksiyonu. Şemadaki her adlı CHECK/UNIQUE/kısmi indeks burada olmalıdır.
KURAL_TESTLERI = {
    **{f"ck_{t}_{s}_length": "test_uzunluk_siniri_asilamaz" for t, s, _ in UZUNLUK},
    **{f"ck_{t}_{s}_date_format": "test_tarih_gecerli_gun_olmali" for t, s in TARIHLER},
    **{f"ck_{t}_{s}_datetime_format": "test_zaman_utc_bicimi_olmali" for t, s in ZAMANLAR},
    **{f"ck_{t}_{s}_values": "test_deger_kumesi_disi_reddedilir" for t, s, *_ in DEGER_KUMELERI},
    **{f"ck_{t}_{s}_optional_text": "test_istege_bagli_metin_bos_olmaz" for t, s, _ in ISTEGE_BAGLI_METINLER},
    "ck_users_email_lowercase": "test_email_kucuk_harf_zorunlu",
    "uq_users_email": "test_email_nocase_benzersiz",
    "ck_ownership_claims_proof_text_length_20_140": "test_ayirt_edici_bilgi_uzunlugu",
    "ck_ownership_claims_rejection_reason_required_if_rejected": "test_ret_gerekcesi_zorunlu",
    "uq_lost_listing_finders_listing_finder": "test_ayni_kisi_ayni_ilana_bir_kez_bildirir",
    "uq_ownership_claims_active_per_user_item": "test_ayni_esyaya_ikinci_aktif_talep_olmaz",
    "uq_ownership_claims_one_approved_per_item": "test_esyada_en_cok_bir_onayli_talep",
    "uq_match_notifications_lost_found": "test_eslesme_bildirimi_tekil",
}


# --- yardımcılar -------------------------------------------------------------------------------


def reddedilir(ekle, kural, tablo, **degerler):
    """Satırın adlı CHECK kuralı yüzünden reddedildiğini doğrular."""
    with pytest.raises(sqlite3.IntegrityError) as hata:
        ekle(tablo, **degerler)
    assert f"CHECK constraint failed: {kural}" in str(hata.value)


def benzersiz_reddedilir(ekle, sutunlar, tablo, **degerler):
    """Satırın UNIQUE ihlaliyle (belirtilen sütunlarda) reddedildiğini doğrular."""
    with pytest.raises(sqlite3.IntegrityError) as hata:
        ekle(tablo, **degerler)
    assert f"UNIQUE constraint failed: {sutunlar}" in str(hata.value)


def sema_kurallari(db):
    """sqlite_master'dan adlı CHECK/UNIQUE ve kısmi UNIQUE indeks adlarını çıkarır; adsız kural içeren tabloları da döndürür."""
    kurallar, adsiz = set(), []
    tablolar = db.execute(
        "SELECT name, sql FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    for tablo, sql in tablolar:
        adli = re.findall(r"\bCONSTRAINT\s+(\w+)\s+(?:CHECK|UNIQUE)\b", sql, re.IGNORECASE)
        kurallar.update(adli)
        if len(re.findall(r"\b(?:CHECK|UNIQUE)\b", sql, re.IGNORECASE)) != len(adli):
            adsiz.append(tablo)
    kurallar.update(
        ad for (ad,) in db.execute(
            "SELECT name FROM sqlite_master WHERE type = 'index' AND sql LIKE 'CREATE UNIQUE INDEX%'"
        )
    )
    return kurallar, adsiz


# --- kural haritası (İ-28) ---------------------------------------------------------------------


def test_her_kural_bir_teste_bagli(db):
    """KH-01…KH-11 (NFR-07, İ-28): şemadaki her adlı CHECK/UNIQUE/kısmi indeks KURAL_TESTLERI'nde bir teste bağlıdır."""
    kurallar, adsiz = sema_kurallari(db)
    assert adsiz == [], "Adsız CHECK/UNIQUE içeren tablolar var (kurallar adlandırılmalı)"
    assert sorted(kurallar - set(KURAL_TESTLERI)) == [], "Teste bağlanmamış kural var"
    assert sorted(set(KURAL_TESTLERI) - kurallar) == [], "Haritada olup şemada olmayan kural var"


@pytest.mark.parametrize(("kural", "test_adi"), KURAL_TESTLERI.items(), ids=list(KURAL_TESTLERI))
def test_haritadaki_testler_var(kural, test_adi):
    """KH-01…KH-11 (NFR-07, İ-28): KURAL_TESTLERI'nde adı geçen her test fonksiyonu bu modülde gerçekten vardır."""
    islev = globals().get(test_adi)
    assert test_adi.startswith("test_") and callable(islev), f"{kural} -> {test_adi} bulunamadı"


# --- tablo güdümlü aileler ---------------------------------------------------------------------


@pytest.mark.parametrize(("tablo", "sutun", "sinir"), UZUNLUK, ids=[f"{t}.{s}" for t, s, _ in UZUNLUK])
def test_uzunluk_siniri_asilamaz(ekle, tablo, sutun, sinir):
    """KH-01, KH-02, KH-03, KH-09 (İ-14): metin sütunu sınırında kabul edilir, bir fazlası adlı uzunluk CHECK'iyle reddedilir."""
    ekle(tablo, **{sutun: "a" * sinir})
    reddedilir(ekle, f"ck_{tablo}_{sutun}_length", tablo, **{sutun: "a" * (sinir + 1)})


@pytest.mark.parametrize(("tablo", "sutun"), TARIHLER, ids=[f"{t}.{s}" for t, s in TARIHLER])
def test_tarih_gecerli_gun_olmali(ekle, tablo, sutun):
    """KH-02, KH-03, KH-09 (İ-25): tarih sütunları yalnızca geçerli 'YYYY-MM-DD' günü kabul eder (2026-02-30 reddedilir)."""
    kural = f"ck_{tablo}_{sutun}_date_format"
    for gecerli in ("2026-03-01", "2024-02-29"):
        ekle(tablo, **{sutun: gecerli})
    for gecersiz in ("2026-02-30", "2026-13-01", "2026-03-01T10:00:00", "2026-3-5"):
        reddedilir(ekle, kural, tablo, **{sutun: gecersiz})


@pytest.mark.parametrize(("tablo", "sutun"), ZAMANLAR, ids=[f"{t}.{s}" for t, s in ZAMANLAR])
def test_zaman_utc_bicimi_olmali(ekle, tablo, sutun):
    """KH-03, KH-06, KH-07, KH-08 (İ-25): zaman sütunları 'YYYY-MM-DD HH:MM:SS' ister; 24:00:00, T/Z eki, kesirli saniye reddedilir."""
    kural = f"ck_{tablo}_{sutun}_datetime_format"
    for gecerli in ("2026-03-01 00:00:00", "2026-03-01 23:59:59"):
        ekle(tablo, **{sutun: gecerli})
    for gecersiz in (
        "2026-03-01 24:00:00", "2026-03-01T10:00:00", "2026-03-01 10:00:00Z",
        "2026-03-01 10:00:00.123", "2026-02-30 10:00:00", "2026-03-01 10:00",
    ):
        reddedilir(ekle, kural, tablo, **{sutun: gecersiz})


@pytest.mark.parametrize(
    ("tablo", "sutun", "gecerliler", "gecersizler", "ek"),
    DEGER_KUMELERI,
    ids=[f"{t}.{s}" for t, s, *_ in DEGER_KUMELERI],
)
def test_deger_kumesi_disi_reddedilir(ekle, tablo, sutun, gecerliler, gecersizler, ek):
    """KH-01, KH-03, KH-05, KH-06 (İ-11): rol, envanter durumu ve talep durumu yalnızca tanımlı değerleri kabul eder."""
    kural = f"ck_{tablo}_{sutun}_values"
    for gecerli in gecerliler:
        ekle(tablo, **{**ek, sutun: gecerli})
    for gecersiz in gecersizler:
        reddedilir(ekle, kural, tablo, **{**ek, sutun: gecersiz})


@pytest.mark.parametrize(
    ("tablo", "sutun", "sinir"),
    ISTEGE_BAGLI_METINLER,
    ids=[f"{t}.{s}" for t, s, _ in ISTEGE_BAGLI_METINLER],
)
def test_istege_bagli_metin_bos_olmaz(ekle, tablo, sutun, sinir):
    """KH-03, KH-06 (İ-13, İ-14): gizli bilgi, fotoğraf yolu ve ret gerekçesi boşsa NULL olur; '' ve yalnızca boşluk reddedilir."""
    kural = f"ck_{tablo}_{sutun}_optional_text"
    for gecerli in (None, "x", "a" * sinir):
        ekle(tablo, **{sutun: gecerli})
    for gecersiz in ("", "   ", "a" * (sinir + 1)):
        reddedilir(ekle, kural, tablo, **{sutun: gecersiz})


# --- tekil kurallar ----------------------------------------------------------------------------


def test_email_kucuk_harf_zorunlu(ekle):
    """KH-01 (İ-24): e-posta yalnızca küçük harfle saklanır; DB büyük harfli değeri reddeder (küçültmek uygulamanın işi)."""
    kural = "ck_users_email_lowercase"
    for gecersiz in ("Ali@x.com", "ALI@X.COM"):
        reddedilir(ekle, kural, "users", email=gecersiz)
    ekle("users", email="ali@x.com")


def test_email_nocase_benzersiz(db, ekle):
    """KH-01: e-posta benzersizdir ve NOCASE karşılaştırılır (Ali@x.com ile ali@x.com aynı hesap)."""
    ekle("users", email="ali@x.com")
    benzersiz_reddedilir(ekle, "users.email", "users", email="ali@x.com")
    bulunan = db.execute("SELECT count(*) FROM users WHERE email = ?", ("ALI@X.COM",)).fetchone()[0]
    assert bulunan == 1  # sütun NOCASE: giriş sorgusu büyük/küçük harfe bakmaz
    # küçük harf CHECK'i geçici kapatılınca da büyük harfli kopya UNIQUE tarafından yakalanmalı
    db.execute("PRAGMA ignore_check_constraints = ON")
    try:
        benzersiz_reddedilir(ekle, "users.email", "users", email="Ali@x.com")
    finally:
        db.execute("PRAGMA ignore_check_constraints = OFF")


def test_ayirt_edici_bilgi_uzunlugu(ekle):
    """KH-05: ayırt edici bilgi kırpılmış en az 20 karakter olmalı; ham uzunluk 140'ı aşamaz (boşlukla şişirilemez)."""
    kural = "ck_ownership_claims_proof_text_length_20_140"
    for gecerli in ("a" * 20, "a" * 140, " " + "a" * 20 + " ", "a" * 20 + " " * 120):
        ekle("ownership_claims", proof_text=gecerli)
    for gecersiz in ("", "a" * 19, "a" * 19 + " " * 30, " " * 30, "a" * 141, "a" * 20 + " " * 121):
        reddedilir(ekle, kural, "ownership_claims", proof_text=gecersiz)


def test_ret_gerekcesi_zorunlu(ekle):
    """KH-06: 'Reddedildi' talepte gerekçe zorunludur; Beklemede ve Onaylandı talepte gerekçe boş olabilir."""
    kural = "ck_ownership_claims_rejection_reason_required_if_rejected"
    reddedilir(ekle, kural, "ownership_claims", status="Reddedildi", rejection_reason=None)
    ekle("ownership_claims", status="Reddedildi", rejection_reason="Tanım uyuşmuyor")
    ekle("ownership_claims", status="Beklemede", rejection_reason=None)
    ekle("ownership_claims", status="Onaylandı", rejection_reason=None)


def test_ayni_esyaya_ikinci_aktif_talep_olmaz(ekle):
    """KH-05: aynı kullanıcı aynı eşya için ikinci aktif talep açamaz; reddedilen talepten sonra yeniden açabilir."""
    esya, kullanici, baska = ekle("inventory_items"), ekle("users"), ekle("users")
    ekle("ownership_claims", item_id=esya, user_id=kullanici)
    for durum in ("Beklemede", "Onaylandı"):
        benzersiz_reddedilir(
            ekle,
            "ownership_claims.item_id, ownership_claims.user_id",
            "ownership_claims",
            item_id=esya,
            user_id=kullanici,
            status=durum,
        )
    ekle("ownership_claims", item_id=esya, user_id=baska)  # başka kullanıcı aynı eşyaya talep açabilir
    # reddedilen talep aktif sayılmaz: yeniden talep açılır, reddedilenler birikebilir
    esya2 = ekle("inventory_items")
    for durum in ("Reddedildi", "Beklemede", "Reddedildi"):
        ekle("ownership_claims", item_id=esya2, user_id=kullanici, status=durum, rejection_reason="Tanım uyuşmuyor")


def test_esyada_en_cok_bir_onayli_talep(ekle):
    """KH-07: bir eşyanın en çok bir 'Onaylandı' talebi olur (teslim tek kullanıcıya yapılır); başka eşya etkilenmez."""
    esya, ilk, ikinci = ekle("inventory_items"), ekle("users"), ekle("users")
    ekle("ownership_claims", item_id=esya, user_id=ilk, status="Onaylandı")
    with pytest.raises(sqlite3.IntegrityError) as hata:
        ekle("ownership_claims", item_id=esya, user_id=ikinci, status="Onaylandı")
    assert "UNIQUE constraint failed: ownership_claims.item_id" in str(hata.value)
    assert "user_id" not in str(hata.value)  # (eşya, kullanıcı) indeksi değil, tek-onay indeksi devrede
    ekle("ownership_claims", item_id=ekle("inventory_items"), user_id=ikinci, status="Onaylandı")


def test_ayni_kisi_ayni_ilana_bir_kez_bildirir(ekle):
    """KH-08 (ekip kararı): aynı kişi aynı ilan için 'Bu eşyayı ben buldum' bildirimini bir kez yapabilir."""
    ilan, bulan, baska = ekle("lost_listings"), ekle("users"), ekle("users")
    ekle("lost_listing_finders", core_listing_id=ilan, finder_id=bulan)
    benzersiz_reddedilir(
        ekle,
        "lost_listing_finders.core_listing_id, lost_listing_finders.finder_id",
        "lost_listing_finders",
        core_listing_id=ilan,
        finder_id=bulan,
    )
    ekle("lost_listing_finders", core_listing_id=ilan, finder_id=baska)  # başka kişi aynı ilana bildirebilir
    ekle("lost_listing_finders", core_listing_id=ekle("lost_listings"), finder_id=bulan)  # başka ilan


def test_eslesme_bildirimi_tekil(ekle):
    ilan, bulunan = ekle("lost_listings"), ekle("inventory_items")
    ekle("match_notifications", lost_listing_id=ilan, found_item_id=bulunan)
    benzersiz_reddedilir(
        ekle,
        "match_notifications.lost_listing_id, match_notifications.found_item_id",
        "match_notifications",
        lost_listing_id=ilan,
        found_item_id=bulunan,
    )


# --- yabancı anahtarlar, indeksler, NOT NULL ve STRICT (yapısal bütünlük) -------------------


def test_yabanci_anahtarlar_restrict_tanimli(db):
    """KH-01…KH-10 (İ-19): şemadaki tüm yabancı anahtarlar beklenen tabloya bağlıdır ve ON DELETE RESTRICT'tir."""
    satirlar = db.execute(
        "SELECT m.name, f.\"from\", f.\"table\", f.on_delete FROM sqlite_master m, "
        "pragma_foreign_key_list(m.name) f WHERE m.type = 'table'"
    ).fetchall()
    assert {(a, s, u) for a, s, u, _ in satirlar} == {(a, s, u) for a, s, u, _ in YABANCI_ANAHTARLAR}
    assert {d for *_, d in satirlar} == {"RESTRICT"}


@pytest.mark.parametrize(
    ("alt", "sutun", "ust", "_bos_olabilir"),
    YABANCI_ANAHTARLAR,
    ids=[f"{a}.{s}" for a, s, _, _ in YABANCI_ANAHTARLAR],
)
def test_bagli_kaydi_olan_ust_kayit_silinemez(db, ekle, alt, sutun, ust, _bos_olabilir):
    """KH-01…KH-10 (İ-19): bağlı kaydı olan üst kayıt silinemez (FK RESTRICT); bağlı kayıt kalkınca silinir."""
    ust_id = ekle(ust)
    alt_id = ekle(alt, **{sutun: ust_id})
    with pytest.raises(sqlite3.IntegrityError) as hata:
        db.execute(f"DELETE FROM {ust} WHERE id = ?", (ust_id,))
    assert "FOREIGN KEY constraint failed" in str(hata.value)
    db.execute(f"DELETE FROM {alt} WHERE id = ?", (alt_id,))
    assert db.execute(f"DELETE FROM {ust} WHERE id = ?", (ust_id,)).rowcount == 1


def test_beklenen_indeksler_mevcut(db):
    """KH-01…KH-10 (İ-26): şemadaki 13 düzenli (idx_*) ve 2 kısmi tekil (uq_*) indeks beklenen tablo ve sütunlarda kuruludur."""
    satirlar = db.execute(
        "SELECT name, tbl_name, sql FROM sqlite_master WHERE type = 'index' AND sql IS NOT NULL"
    ).fetchall()
    mevcut = {}
    for ad, tablo, sql in satirlar:
        sutunlar = tuple(
            sutun for (_, _, sutun) in db.execute(
                "SELECT seqno, cid, name FROM pragma_index_info(?) ORDER BY seqno", (ad,)
            ).fetchall()
        )
        mevcut[ad] = (tablo, sutunlar, sql.upper().startswith("CREATE UNIQUE INDEX"))
    assert mevcut == BEKLENEN_INDEKSLER
    assert sum(1 for _, _, tekil in mevcut.values() if not tekil) == 14
    assert sum(1 for _, _, tekil in mevcut.values() if tekil) == 2


@pytest.mark.parametrize(
    ("tablo", "sutun"),
    ZORUNLU_SUTUNLAR,
    ids=[f"{t}.{s}" for t, s in ZORUNLU_SUTUNLAR],
)
def test_not_null_sutunlar_bos_birakilamaz(ekle, tablo, sutun):
    """KH-01…KH-10 (İ-13): tüm NOT NULL sütunlar (varsayılanlı olanlar dahil) NULL verildiğinde reddedilir."""
    with pytest.raises(sqlite3.IntegrityError) as hata:
        ekle(tablo, **{sutun: None})
    assert f"NOT NULL constraint failed: {tablo}.{sutun}" in str(hata.value)


@pytest.mark.parametrize(
    ("tablo", "sutun", "beklenen_hata"),
    STRICT_INTEGER_SUTUNLAR,
    ids=[f"{t}.{s}" for t, s, _ in STRICT_INTEGER_SUTUNLAR],
)
def test_strict_tip_zorunlulugu(ekle, tablo, sutun, beklenen_hata):
    """KH-01…KH-11 (İ-25): STRICT tablolarda INTEGER sütunlara sayısal olmayan metin ('abc') yazılamaz."""
    with pytest.raises(sqlite3.IntegrityError) as hata:
        ekle(tablo, **{sutun: "abc"})
    assert beklenen_hata in str(hata.value)


# --- DB'de bilerek bulunmayanlar ve varsayılanlar -----------------------------------------------


def test_iki_bildirim_ayni_envanter_kaydina_baglanabilir(db, ekle):
    """KH-09 (ekip kararı): found_reports.approved_inventory_id UNIQUE değildir; iki bildirim aynı envanter kaydına bağlanabilir."""
    esya = ekle("inventory_items")
    ekle("found_reports", approved_inventory_id=esya)
    ekle("found_reports", approved_inventory_id=esya)
    bagli = db.execute(
        "SELECT count(*) FROM found_reports WHERE approved_inventory_id = ?", (esya,)
    ).fetchone()[0]
    assert bagli == 2


def test_envanter_kategori_degeri_dbde_kisitli_degil(ekle, oku):
    """KH-03, KH-04: eşya kategorisinin değer kümesini uygulama doğrular; DB'de değer CHECK'i yoktur, her metin kabul edilir."""
    esya = ekle("inventory_items", core_category="Uygulamada tanımsız kategori")
    assert oku("inventory_items", "core_category", esya) == "Uygulamada tanımsız kategori"


def test_ayni_dolap_kodu_birden_cok_esya(ekle):
    """KH-03: dolap/raf kodu yalnızca saklama konumudur; aynı koda birden fazla eşya kaydedilir, her kayıt ayrı kimlik alır."""
    ilk = ekle("inventory_items", storage_code="A-12")
    ikinci = ekle("inventory_items", storage_code="A-12")
    assert ilk != ikinci


def test_varsayilan_degerler(ekle, oku):
    """KH-01, KH-02, KH-03, KH-05, KH-09: rol, ilan, envanter, talep ve bildirim kayıtları belirtilen varsayılan durumla başlar."""
    assert oku("users", "role", ekle("users")) == "Öğrenci/Personel"
    assert oku("lost_listings", "status", ekle("lost_listings")) == "Aktif İlan"
    assert oku("found_reports", "status", ekle("found_reports")) == "Beklemede"
    assert oku("ownership_claims", "status", ekle("ownership_claims")) == "Beklemede"
    esya = ekle("inventory_items")
    assert oku("inventory_items", "status", esya) == "Beklemede"
    assert oku("inventory_items", "delivered_at", esya) is None
    assert re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", oku("inventory_items", "core_created_at", esya))

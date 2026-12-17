"""CampusLost veritabanı testleri için ortak pytest fikstürleri ve şema sabitleri."""
from itertools import count

import pytest

from database.connection import baglan
from database.create_db import olustur

# (alt tablo, sütun, üst tablo, sütun boş olabilir mi)
YABANCI_ANAHTARLAR = [
    ("lost_listings", "owner_id", "users", False),
    ("lost_listing_photos", "core_listing_id", "lost_listings", False),
    ("lost_listing_finders", "core_listing_id", "lost_listings", False),
    ("lost_listing_finders", "finder_id", "users", False),
    ("found_reports", "reporter_id", "users", False),
    ("found_reports", "approved_inventory_id", "inventory_items", True),
    ("inventory_items", "recorded_by_id", "users", False),
    ("ownership_claims", "item_id", "inventory_items", False),
    ("ownership_claims", "user_id", "users", False),
    ("ownership_claims", "decided_by_id", "users", True),
    ("match_notifications", "recipient_id", "users", False),
    ("match_notifications", "lost_listing_id", "lost_listings", False),
    ("match_notifications", "found_item_id", "inventory_items", False),
]

# Geçerli bir satır için sabit sütun değerleri; yabancı anahtarlar ve users.email ekle() içinde üretilir.
VARSAYILAN_SUTUNLAR = {
    "users": {"password_hash": "hash", "full_name": "Ayşe Yılmaz"},
    "lost_listings": {
        "core_item_name": "Siyah cüzdan", "core_category": "Cüzdan ve Kart", "lost_date": "2026-03-01",
        "estimated_location": "Merkez Kütüphane", "core_description": "İçinde öğrenci kartı var",
    },
    "lost_listing_photos": {"photo_path": "uploads/ilan.jpg"},
    "lost_listing_finders": {},
    "found_reports": {
        "core_item_name": "Anahtarlık", "core_category": "Anahtar", "core_found_location": "Yemekhane",
        "core_found_date": "2026-03-02", "core_description": "Mavi anahtarlık",
    },
    "inventory_items": {
        "core_item_name": "Telefon", "core_category": "Elektronik", "core_found_location": "Amfi 3",
        "core_found_date": "2026-03-02", "storage_code": "A-12", "core_description": "Siyah akıllı telefon",
    },
    "ownership_claims": {"proof_text": "Kılıfın sol köşesinde çizik var"},
    "match_notifications": {},
}


@pytest.fixture
def db_yolu(tmp_path):
    """Geçici klasörde boş test veritabanı kurar ve Path nesnesini döndürür."""
    return olustur(tmp_path / "test.sqlite3")


@pytest.fixture
def db(db_yolu):
    """Yabancı anahtarlar ve tr_fold etkin bağlantıyı açar; test sonunda kapatır."""
    baglanti = baglan(db_yolu)
    try:
        yield baglanti
    finally:
        baglanti.close()


@pytest.fixture
def ekle(db):
    """Tabloya geçerli bir satır ekler; verilmeyen zorunlu üst kayıtları da özyinelemeli üretir."""
    sayac = count(1)

    def _ekle(tablo, **degerler):
        satir = dict(VARSAYILAN_SUTUNLAR[tablo])
        if tablo == "users":
            satir["email"] = f"kullanici{next(sayac)}@kampus.test"
        for alt, sutun, ust, bos_olabilir in YABANCI_ANAHTARLAR:
            if alt == tablo and not bos_olabilir and sutun not in degerler:
                satir[sutun] = _ekle(ust)
        satir.update(degerler)
        sutunlar = ", ".join(satir)
        yer_tutucular = ", ".join("?" for _ in satir)
        imlec = db.execute(f"INSERT INTO {tablo} ({sutunlar}) VALUES ({yer_tutucular})", list(satir.values()))
        return imlec.lastrowid

    return _ekle


@pytest.fixture
def oku(db):
    """Verilen tablo, sütun ve id için tek hücre değerini döndürür."""
    def _oku(tablo, sutun, kimlik):
        return db.execute(f"SELECT {sutun} FROM {tablo} WHERE id = ?", (kimlik,)).fetchone()[0]

    return _oku

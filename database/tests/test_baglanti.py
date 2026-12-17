"""CampusLost veritabanı çekirdek iş mantığı testleri: tr_fold, baglan ve create_db (NFR-07).

Çalıştırma (repo kökünden):  pytest database/tests/test_baglanti.py

Testler repo içine dosya bırakmaz: veritabanları geçici klasörlerde kurulur. Sorgu değerleri ? ile
bağlanır (NFR-05).
"""
import contextlib
import sqlite3
from pathlib import Path

import pytest

from database import create_db
from database.connection import baglan, tr_fold
from database.create_db import KurulumHatasi, olustur

TABLOLAR = {
    "users", "lost_listings", "lost_listing_photos", "lost_listing_finders",
    "found_reports", "inventory_items", "ownership_claims", "match_notifications",
}
# KH-04 anahtar kelime araması: LIKE değil instr; '%' ve '_' joker olmaz, harf farkı yok sayılır.
ARAMA = (
    "SELECT core_found_location FROM inventory_items "
    "WHERE instr(tr_fold(core_found_location), tr_fold(?)) > 0 ORDER BY id"
)


def _ara(db, anahtar):
    return [satir[0] for satir in db.execute(ARAMA, (anahtar,))]


# --- tr_fold testleri --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("girdi", "beklenen"),
    [
        ("ISTANBUL", "istanbul"),
        ("İstanbul Kapısı", "istanbul kapisi"),
        ("ıspartA", "isparta"),
        ("ISPARTA", "isparta"),
        ("I\u0307stanbul", "istanbul"),
        ("i\u0307", "i"),
        ("ŞEKER ÖĞÜT", "şeker öğüt"),
        ("", ""),
    ],
)
def test_tr_fold_buyuk_kucuk_harf_ve_i_ayni_sayilir(girdi, beklenen):
    """KH-04: büyük/küçük harf farkı yok sayılır; İ, I, ı ve i (ve birleşik üstte nokta) tek harfe katlanır."""
    assert tr_fold(girdi) == beklenen


def test_tr_fold_aksan_korunur():
    """KH-04: ç, ş, ğ, ü, ö aksanı korunur (büyük ve küçük); 'canta' araması 'Çanta'yı bulmaz, 'ÇANTA' bulur."""
    assert tr_fold("ÇŞĞÜÖ çşğüö") == "çşğüö çşğüö"
    assert tr_fold("Çanta") != tr_fold("canta")
    assert tr_fold("ÇANTA") == tr_fold("Çanta")


def test_tr_fold_none_none_doner():
    """KH-04: boş (NULL) değer katlanmaz; None gelirse None döner."""
    assert tr_fold(None) is None


def test_tr_fold_bosluk_kirpilmaz():
    """KH-04: baştaki/sondaki boşluk kırpılmaz (strip() uygulamanın işidir)."""
    assert tr_fold("  Anahtar ") == "  anahtar "


# --- baglan testleri ---------------------------------------------------------------------------


def test_baglan_yabanci_anahtarlar_acik(db):
    """KH-01…KH-10 (İ-19): baglan() ile açılan bağlantıda PRAGMA foreign_keys = 1'dir."""
    assert db.execute("PRAGMA foreign_keys").fetchone()[0] == 1


def test_baglan_tr_fold_sql_islevi_kayitli_ve_belirleyici(db):
    """KH-04: tr_fold SQL işlevi kayıtlıdır, Python işleviyle uyumludur ve deterministic=True ile indekste çalışır."""
    for ornek in ("ISTANBUL", "İstanbul Kapısı", "ÇŞĞÜÖ", ""):
        assert db.execute("SELECT tr_fold(?)", (ornek,)).fetchone()[0] == tr_fold(ornek)

    db.execute("CREATE TEMP TABLE konumlar (ad TEXT)")
    db.execute("CREATE INDEX idx_temp_konumlar_tr_fold ON konumlar (tr_fold(ad))")
    db.execute("INSERT INTO konumlar (ad) VALUES (?)", ("İstanbul Kapısı",))
    sonuc = db.execute("SELECT ad FROM konumlar WHERE tr_fold(ad) = tr_fold(?)", ("ISTANBUL KAPISI",)).fetchall()
    assert sonuc == [("İstanbul Kapısı",)]


@pytest.mark.parametrize("yol_tipi", [Path, str], ids=["Path", "str"])
def test_baglan_path_ve_str_kabul_eder(db_yolu, yol_tipi):
    """NFR-07: baglan() hem Path hem str tipindeki veritabanı yolunu açar."""
    with contextlib.closing(baglan(yol_tipi(db_yolu))) as baglanti:
        assert baglanti.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert baglanti.execute("SELECT tr_fold(?)", ("ISTANBUL",)).fetchone()[0] == "istanbul"


def test_ham_baglantida_ikisi_de_yok(db_yolu):
    """KH-04, KH-01…KH-10: sqlite3.connect ile açılan ham bağlantıda tr_fold da FK denetimi de yoktur."""
    with contextlib.closing(sqlite3.connect(db_yolu)) as ham:
        assert ham.execute("PRAGMA foreign_keys").fetchone()[0] == 0
        with pytest.raises(sqlite3.OperationalError):
            ham.execute("SELECT tr_fold(?)", ("A",))


# --- Türkçe SQL arama testleri (KH-04) ---------------------------------------------------------


@pytest.mark.parametrize(
    ("anahtar", "beklenen"),
    [
        ("ISTANBUL", ["İstanbul Kapısı"]),
        ("istanbul", ["İstanbul Kapısı"]),
        ("KAPISI", ["İstanbul Kapısı"]),
        ("kapısı", ["İstanbul Kapısı"]),
        ("KÜTÜPHANE", ["Merkez Kütüphane"]),
        ("ÇANTA", ["Çanta Dolabı"]),
        ("canta", []),
    ],
)
def test_turkce_arama_eslesmeleri(db, ekle, anahtar, beklenen):
    """KH-04: 'ISTANBUL' araması 'İstanbul Kapısı'nı bulur; aksanlı harfler tabloya göre eşleşir veya eşleşmez."""
    for konum in ("İstanbul Kapısı", "Çanta Dolabı", "Merkez Kütüphane"):
        ekle("inventory_items", core_found_location=konum)
    assert _ara(db, anahtar) == beklenen


def test_turkce_arama_alt_cizgi_joker_degil(db, ekle):
    """KH-04: 'a_b' araması 'aXb'yi getirmez; instr'de '_' sıradan karakterdir (LIKE'ta joker olurdu)."""
    ekle("inventory_items", core_found_location="a_b")
    ekle("inventory_items", core_found_location="aXb")
    assert _ara(db, "a_b") == ["a_b"]
    like = db.execute("SELECT count(*) FROM inventory_items WHERE core_found_location LIKE ?", ("%a_b%",))
    assert like.fetchone()[0] == 2


def test_turkce_arama_yuzde_joker_degil(db, ekle):
    """KH-04: '%' araması yalnızca '%' içeren kaydı getirir, tüm listeyi değil; LIKE'ta '%' joker olurdu."""
    ekle("inventory_items", core_found_location="%50 indirim rafı")
    ekle("inventory_items", core_found_location="Merkez Kütüphane")
    assert _ara(db, "%") == ["%50 indirim rafı"]
    like = db.execute("SELECT count(*) FROM inventory_items WHERE core_found_location LIKE ?", ("%%%",))
    assert like.fetchone()[0] == 2


def test_turkce_arama_none_sql_tarafinda_none(db, ekle):
    """KH-04: SQL'de tr_fold(NULL) NULL döner; NULL ile arama hiçbir kaydı eşleştirmez."""
    ekle("inventory_items", core_found_location="Merkez Kütüphane")
    assert db.execute("SELECT tr_fold(?)", (None,)).fetchone()[0] is None
    assert _ara(db, None) == []


# --- create_db.olustur ve create_db.main testleri ----------------------------------------------


def test_olustur_sekiz_strict_tablo_kurar(tmp_path):
    """KH-01…KH-11 (İ-25): olustur() beklenen 7 tabloyu, hepsi STRICT olarak kurar ve Path döndürür."""
    hedef = tmp_path / "yeni.sqlite3"
    sonuc = olustur(hedef)
    assert isinstance(sonuc, Path)
    assert sonuc == hedef
    with contextlib.closing(baglan(hedef)) as baglanti:
        tablolar = baglanti.execute(
            "SELECT name, strict FROM pragma_table_list "
            "WHERE schema = 'main' AND type = 'table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
    assert {ad for ad, _ in tablolar} == TABLOLAR
    assert {strict for _, strict in tablolar} == {1}


def test_olustur_str_yol_kabul_eder(tmp_path):
    """NFR-06: olustur() str tipinde hedef yol verildiğinde de veritabanını kurar ve Path döndürür."""
    hedef = tmp_path / "str_hedef.sqlite3"
    sonuc = olustur(str(hedef))
    assert isinstance(sonuc, Path)
    assert sonuc == hedef
    assert hedef.exists()


def test_var_olan_hedef_ezilmez(tmp_path):
    """KH-01…KH-11 (NFR-06): hedef dosya varsa olustur() KurulumHatasi verir ve dosyanın içeriğine dokunmaz."""
    hedef = tmp_path / "var.sqlite3"
    hedef.write_bytes(b"onemli veri")
    with pytest.raises(KurulumHatasi, match="zaten var"):
        olustur(hedef)
    assert hedef.read_bytes() == b"onemli veri"


@pytest.mark.parametrize(
    ("hedef_uret", "beklenen_parca"),
    [
        (lambda kok: kok, "klasör"),
        (lambda kok: kok / "yok" / "db.sqlite3", "Hedef klasör yok"),
    ],
    ids=["klasor", "ust_klasor_yok"],
)
def test_gecersiz_hedef_anlasilir_hata_verir(tmp_path, hedef_uret, beklenen_parca):
    """KH-01…KH-11 (NFR-06): hedef klasörse ya da üst klasörü yoksa KurulumHatasi verilir, hiçbir şey oluşmaz."""
    hedef = hedef_uret(tmp_path)
    with pytest.raises(KurulumHatasi) as hata:
        olustur(hedef)
    assert beklenen_parca in str(hata.value)
    assert not (tmp_path / "yok").exists()


@pytest.mark.parametrize(
    ("durum", "bozuk_icerik"),
    [
        ("bozuk_sql", b"CREATE TABLE bozuk (id INTEGER;"),
        ("gecersiz_utf8", b"CREATE TABLE x (id INTEGER); \xff\xfe"),
    ],
)
def test_bozuk_sql_yarim_dosya_birakmaz(tmp_path, monkeypatch, durum, bozuk_icerik):
    """KH-01…KH-11 (NFR-06): şema dosyası bozuksa KurulumHatasi verilir; yarım veritabanı kalmaz."""
    klasor = tmp_path / f"sema_{durum}"
    klasor.mkdir()
    (klasor / "a_iyi.sql").write_bytes(b"CREATE TABLE iyi (id INTEGER NOT NULL PRIMARY KEY) STRICT;")
    (klasor / "b_bozuk.sql").write_bytes(bozuk_icerik)

    hedef = tmp_path / f"{durum}.sqlite3"
    monkeypatch.setattr(create_db, "SEMA_KLASORU", klasor)
    with pytest.raises(KurulumHatasi, match=r"b_bozuk\.sql"):
        olustur(hedef)
    assert not hedef.exists()


def test_sema_dosyasi_yoksa_hata(tmp_path, monkeypatch):
    """KH-01…KH-11 (NFR-06): şema klasöründe .sql dosyası yoksa KurulumHatasi verilir ve hedef dosya oluşmaz."""
    bos_klasor = tmp_path / "bos_sema"
    bos_klasor.mkdir()
    hedef = tmp_path / "hedef.sqlite3"
    monkeypatch.setattr(create_db, "SEMA_KLASORU", bos_klasor)
    with pytest.raises(KurulumHatasi, match="Şema dosyası bulunamadı"):
        olustur(hedef)
    assert not hedef.exists()


def test_eski_sqlite_surumunde_dosya_olusmaz(tmp_path, monkeypatch):
    """KH-01…KH-11 (İ-25): SQLite 3.37'den eskiyse (STRICT yok) olustur() dosya oluşturmadan KurulumHatasi verir."""
    hedef = tmp_path / "hedef.sqlite3"
    monkeypatch.setattr(create_db.sqlite3, "sqlite_version_info", (3, 36, 0))
    with pytest.raises(KurulumHatasi, match=r"3\.37"):
        olustur(hedef)
    assert not hedef.exists()


def test_komut_satiri_acik_yol_basarili(tmp_path, capsys):
    """KH-01…KH-11 (NFR-06): CLI açık yol ile 0 döner, stdout'a 'oluşturuldu' yazar, stderr boş kalır."""
    hedef = tmp_path / "cli.sqlite3"
    kod = create_db.main(["create_db.py", str(hedef)])
    yakalanan = capsys.readouterr()
    assert kod == 0
    assert "oluşturuldu" in yakalanan.out
    assert yakalanan.err == ""
    assert hedef.exists()


def test_komut_satiri_varsayilan_yol_basarili(tmp_path, monkeypatch, capsys):
    """KH-01…KH-11 (NFR-06): argümansız CLI VARSAYILAN_YOL'u kurar ve 0 döner."""
    varsayilan = tmp_path / "varsayilan.sqlite3"
    monkeypatch.setattr(create_db, "VARSAYILAN_YOL", varsayilan)
    kod = create_db.main(["create_db.py"])
    yakalanan = capsys.readouterr()
    assert kod == 0
    assert "oluşturuldu" in yakalanan.out
    assert yakalanan.err == ""
    assert varsayilan.exists()


def test_komut_satiri_var_olan_hedef_hata_kodu_1(tmp_path, capsys):
    """KH-01…KH-11 (NFR-06): hedef dosya varsa CLI 1 döner ve stderr'e anlaşılır hata yazar."""
    hedef = tmp_path / "var.sqlite3"
    olustur(hedef)
    kod = create_db.main(["create_db.py", str(hedef)])
    yakalanan = capsys.readouterr()
    assert kod == 1
    assert yakalanan.out == ""
    assert "Hata:" in yakalanan.err
    assert "zaten var" in yakalanan.err


def test_komut_satiri_fazla_arguman_hata_kodu_2(capsys):
    """KH-01…KH-11 (NFR-06): fazla argümanda CLI 2 döner ve stderr'e kullanım bilgisi yazar."""
    kod = create_db.main(["create_db.py", "bir", "iki"])
    yakalanan = capsys.readouterr()
    assert kod == 2
    assert yakalanan.out == ""
    assert "Kullanım" in yakalanan.err

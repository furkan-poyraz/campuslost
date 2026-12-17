"""CampusLost boş SQLite veritabanını database/schema/*.sql dosyalarından üretir.

Kullanım:  python database/create_db.py [hedef_yol]
Varsayılan hedef database/campuslost.sqlite3 dosyasıdır; hedef varsa üzerine yazılmaz.
"""
import sqlite3
import sys
from pathlib import Path

KLASOR = Path(__file__).resolve().parent
SEMA_KLASORU = KLASOR / "schema"
VARSAYILAN_YOL = KLASOR / "campuslost.sqlite3"
EN_DUSUK_SURUM = (3, 37, 0)  # STRICT tablolar bu sürümden itibaren vardır (İ-25)


class KurulumHatasi(Exception):
    """Kullanıcıya olduğu gibi gösterilecek, anlaşılır Türkçe hata."""


def olustur(hedef):
    """Boş veritabanını kurar; sorun olursa KurulumHatasi fırlatır ve yarım dosya bırakmaz."""
    hedef = Path(hedef)
    if sqlite3.sqlite_version_info < EN_DUSUK_SURUM:
        raise KurulumHatasi(
            "SQLite 3.37 veya üstü gerekli (STRICT tablolar için); bu Python'daki sürüm "
            f"{sqlite3.sqlite_version}. Veritabanı dosyası oluşturulmadı."
        )
    dosyalar = sorted(SEMA_KLASORU.glob("*.sql"))  # tablo başına bir dosya; sıra önemli değil
    if not dosyalar:
        raise KurulumHatasi(f"Şema dosyası bulunamadı: {SEMA_KLASORU}")
    if hedef.is_dir():
        raise KurulumHatasi(f"Hedef bir klasör, bir dosya yolu verin: {hedef}")
    if hedef.exists():
        raise KurulumHatasi(f"Hedef dosya zaten var, üzerine yazılmaz: {hedef}")
    if not hedef.parent.is_dir():
        raise KurulumHatasi(f"Hedef klasör yok: {hedef.parent}")

    bitti, son = False, hedef.name
    try:
        baglanti = sqlite3.connect(hedef)
        try:
            for dosya in dosyalar:
                son = dosya.name
                baglanti.executescript(dosya.read_text(encoding="utf-8"))
        finally:
            baglanti.close()
        bitti = True
    except (sqlite3.Error, OSError, ValueError) as e:
        raise KurulumHatasi(f"Veritabanı kurulamadı ({son}): {e}. Oluşan yarım dosya silindi.") from e
    finally:
        if not bitti:
            hedef.unlink(missing_ok=True)
    return hedef


def main(argv):
    for akis in (sys.stdout, sys.stderr):
        akis.reconfigure(errors="replace")
    if len(argv) > 2:
        print("Kullanım: python create_db.py [hedef_yol]", file=sys.stderr)
        return 2
    try:
        hedef = olustur(argv[1] if len(argv) == 2 else VARSAYILAN_YOL)
    except KurulumHatasi as e:
        print(f"Hata: {e}", file=sys.stderr)
        return 1
    print(f"Boş veritabanı oluşturuldu: {hedef}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

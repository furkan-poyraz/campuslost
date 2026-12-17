"""CampusLost veritabanı bağlantısı ve Türkçe arama işlevi (KH-04, E12).

Kullanım:  from database.connection import baglan
Her bağlantı baglan() ile açılmalıdır: yabancı anahtar denetimi (FK RESTRICT) ve
SQL tarafındaki tr_fold işlevi yalnızca böyle açılan bağlantıda vardır.
"""
import sqlite3

# İ, I, ı ve i tek harfe katlanır (ISTANBUL aramasında İstanbul bulunur); U+0307 (üstte nokta) atılır.
_ESLEME = str.maketrans({"İ": "i", "I": "i", "ı": "i", "\u0307": None})


def tr_fold(metin):
    """Türkçe büyük/küçük harf farkını yok sayan arama biçimini döndürür; None gelirse None döner.

    Aksan (ç, ş, ğ, ü, ö) korunur: 'canta' araması 'Çanta'yı bulmaz. Baştaki/sondaki boşluğu
    kırpmaz, bunu uygulama strip() ile yapar.
    """
    if metin is None:
        return None
    return metin.translate(_ESLEME).lower()


def baglan(yol):
    """Veritabanına bağlanır: yabancı anahtarlar açık, tr_fold SQL işlevi kayıtlı bağlantı döndürür."""
    baglanti = sqlite3.connect(yol)
    baglanti.execute("PRAGMA foreign_keys = ON")
    baglanti.create_function("tr_fold", 1, tr_fold, deterministic=True)
    return baglanti

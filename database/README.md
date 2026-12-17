# database — CampusLost SQLite3 şeması

Tasarım ilkeleri: [docs/veritabani-hazirlama-ilkeleri.md](../docs/veritabani-hazirlama-ilkeleri.md).
[docs/veritabani-tasarimi.xlsx](../docs/veritabani-tasarimi.xlsx) tasarım kaynağıdır (tablolar, sütunlar, kısıtlar, değer listeleri); kod ondan türetilir. İkisi arasında fark çıkarsa önce Excel düzeltilir, sonra kod (İ-07).

```
database/
  schema/            tablo başına bir .sql dosyası: CREATE TABLE + o tablonun indeksleri (7 tablo, STRICT)
  create_db.py       schema/*.sql dosyalarından boş bir .sqlite3 dosyası üretir
  connection.py      baglan(yol) ve tr_fold(metin)
  tests/             pytest testleri: şema kuralları, bağlantı, create_db
```

## Kullanım

```
python database/create_db.py [dosya_yolu]        # varsayılan: database/campuslost.sqlite3; var olan dosyanın üzerine yazılmaz
python -m pytest database/tests                  # repo kökünden
```

Yeni tablo = `schema/` altına yeni bir dosya; `create_db.py` değişmez. Dosyalar ada göre çalışır; SQLite
`REFERENCES` hedefini tablo oluşturulurken aramadığı için sıra önemsizdir.

## Bağlantı notları

- **Her bağlantı `baglan(yol)` ile açılmalıdır** (`from database.connection import baglan`, repo kökünden): yabancı anahtar
  denetimi (`PRAGMA foreign_keys = ON`, hepsi `RESTRICT`) ve `tr_fold` SQL işlevi yalnızca böyle açılan bağlantıda vardır.
- Türkçe arama (KH-04): `WHERE instr(tr_fold(sütun), tr_fold(?)) > 0`. `LIKE` kullanılmaz: `%` ve `_` joker olur.
- `tr_fold` büyük/küçük harf farkını yok sayar; `İ`, `I`, `ı`, `i` aynı sayılır (`ISTANBUL` araması `İstanbul`u bulur). Aksan
  korunur: `canta` araması `Çanta`yı bulmaz. Boşluk kırpmaz: arama metnini uygulama `strip()` eder. `None` → `None`.
- Sorgu değerleri her zaman `?` ile bağlanır (NFR-05).

## Biçimler

- Tarih `'YYYY-MM-DD'`; zaman UTC `'YYYY-MM-DD HH:MM:SS'` (boşluk ayraçlı, saat 00-23; `T`, `Z`, saat dilimi eki ve kesirli saniye reddedilir).
- E-posta yalnızca küçük harfle saklanır; DB küçültmez, büyük harfliyi reddeder (küçültmek uygulamanın işi).
- Tüm tablolar `STRICT`: SQLite ≥ 3.37 gerekir; `create_db.py` daha eskisinde dosya oluşturmadan hata verir.

## Bilinen sınırlar

SQLite'ın doğal özellikleri (NUL karakterde `LENGTH()`, yalnızca boşluğu kırpan `TRIM()`, ASCII'ye özgü `NOCASE` vb.) için
[docs/veritabani-hazirlama-ilkeleri.md](../docs/veritabani-hazirlama-ilkeleri.md) içindeki "Bilinen sınırlar" bölümüne bakın.

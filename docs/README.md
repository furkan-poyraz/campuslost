# docs — CampusLost Dokümantasyon ve Veritabanı Tasarım Dizini

Bu klasör CampusLost projesinin gereksinim planını, veritabanı tasarım ilkelerini ve tasarım kaynağını içerir.

## Klasör İçeriği

- **[Gereksinim_Plan.pdf](Gereksinim_Plan.pdf)** — Projenin Kullanıcı Hikâyeleri (`KH-01`…`KH-12`), NFR'ler, durum değerleri (Tablo 1) ve rol tanımları (Tablo 2).
- **[veritabani-hazirlama-ilkeleri.md](veritabani-hazirlama-ilkeleri.md)** — Veritabanı tasarımının anayasası sayılan **28 ilke (`İ-01`…`İ-28`)**, kapalı ekip kararları, yapılmayacaklar listesi ve SQLite'ın bilinen sınırları.
- **[veritabani-tasarimi.xlsx](veritabani-tasarimi.xlsx)** — Entity → attribute → tablo → sütun tasarımını ve KH/NFR atıflarını tutan tek doğruluk kaynağı.

---

## Veritabanı Hazırlama İlkeleri Özeti

Tasarım süreci [`veritabani-hazirlama-ilkeleri.md`](veritabani-hazirlama-ilkeleri.md) belgesindeki **4 adımlı yol haritasını** izler (`1. İlke → 2. Excel → 3. Kod → 4. Bağlama`). Öne çıkan kurallar:

- **KH/NFR Dayanağı ve YAGNI (`İ-01`, `İ-02`, `İ-03`):** Her tablo, sütun, kısıt ve indeks bir KH kabul kriterine, NFR'ye veya ekip kararına dayanır; ileride lazım olur düşüncesiyle ekstra sütun/tablo açılmaz.
- **Excel Tasarım Kaynağıdır (`İ-06`, `İ-07`):** Şema kodu Excel'den türetilir; arada fark oluşursa önce [`veritabani-tasarimi.xlsx`](veritabani-tasarimi.xlsx), ardından kod güncellenir.
- **Hesaplanabilen Sayı Saklanmaz (`İ-04`):** Aylık bekleyen, onaylanan ve teslim edilen sayaçları veritabanında ayrıca tutulmaz; mevcut tarih ve durum sütunlarından türetilir.
- **Adlandırma ve Türkçe Değerler (`İ-09`, `İ-10`, `İ-11`):** Tablo ve sütun adları ASCII küçük harf `snake_case` İngilizcedir; ortak sütunlar `core_` öneki alır (`core_created_at`). Kullanıcıya görünen durumlar (`Beklemede`, `İnceleniyor`, `Teslim Edildi`, `Onaylandı`, `Reddedildi`, `Aktif İlan`, `Bulundu`), roller ve 7 kategori Türkçe yazımıyla saklanır.
- **Sıkı Tip, Boyut ve Bütünlük Kuralları (`İ-12`…`İ-25`):**
  - Tüm tablolar **`STRICT`** olarak tanımlanır (SQLite ≥ 3.37 gerekir).
  - Metin şişmesini önlemek için serbest metin sütunları en fazla **140 karakter**, dolap/raf kodu en fazla **50 karakter** ile `CHECK` kısıtına bağlanır.
  - Tarihler `'YYYY-MM-DD'`, zaman damgaları UTC `'YYYY-MM-DD HH:MM:SS'` (`< 24:00:00`) biçiminde `CHECK` ile zorlanır; e-postalar `COLLATE NOCASE UNIQUE` ve küçük harf zorunluluğuyla (`COLLATE BINARY = lower(email)`) saklanır.
  - Yabancı anahtarlar **`ON DELETE RESTRICT`** ile korunur; fotoğraf dosyaları veritabanına konmaz, yalnızca dosya yolu tutulur.
  - Kısmi benzersiz indeksler aynı kullanıcının aynı eşyaya birden fazla aktif talep açmasını ve aynı eşyada birden fazla `Onaylandı` talep bulunmasını engeller.
- **Performans ve Test (`İ-27`, `İ-28`):** Her `CHECK`, `UNIQUE` ve kısmi indeks bir pytest doğrulamasıyla eşlenir.

---

## `database/` Klasörü ile İlişkisi

[`database/`](../database/README.md) dizini, [`veritabani-hazirlama-ilkeleri.md`](veritabani-hazirlama-ilkeleri.md) ve [`veritabani-tasarimi.xlsx`](veritabani-tasarimi.xlsx) dosyalarından türetilmiş **bağımsız STRICT SQLite3 şema ve test paketidir**:

```text
database/
├── schema/                   # Tablo başına 1 .sql dosyası (8 STRICT tablo + indeksler)
│   ├── users.sql
│   ├── lost_listings.sql
│   ├── lost_listing_photos.sql
│   ├── lost_listing_finders.sql
│   ├── inventory_items.sql
│   ├── found_reports.sql
│   ├── ownership_claims.sql
│   └── match_notifications.sql
├── create_db.py              # schema/*.sql dosyalarından boş .sqlite3 veritabanı oluşturur
├── connection.py             # baglan(yol) (PRAGMA foreign_keys = ON) ve Türkçe arama için tr_fold()
└── tests/                    # Şema kısıtları, bağlantı ve kurulum pytest testleri
```

### Temel Komutlar (Repo Kökünden)

```powershell
# Şema dosyalarından boş STRICT SQLite3 veritabanı üret (varsayılan: database/campuslost.sqlite3)
python database/create_db.py

# database/ altındaki şema ve kısıt testlerini çalıştır
python -m pytest database/tests
```

> **Bağlantı Notu:** [`database/connection.py`](../database/connection.py) içindeki `baglan(yol)` fonksiyonu her bağlantıda `PRAGMA foreign_keys = ON` ayarını etkinleştirir ve Türkçe karakterleri (`İ`, `I`, `ı`, `i`) tek biçimde eşleyen `tr_fold()` SQL fonksiyonunu kaydeder.

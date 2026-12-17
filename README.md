# CampusLost (BIL403 Grup 07)

Kampüs içi kayıp ve bulunan eşyaların yönetimini sağlayan web uygulaması ve REST API platformudur.  
HTML arayüzü ve API uçları **Flask** ile sunulur; kullanıcı/eşya modelleri, parola doğrulaması, iş kuralları ve migration'lar **Django ORM** altyapısını kullanır. Depoda varsayılan örnek kullanıcı veya örnek veri bulunmaz.

## Mimari ve Dizin Yapısı

```text
campuslost/
├── accounts/                 # Özel User modeli (Student/Staff & Security), JWT ve servis erişim middleware'i
├── items/                    # Eşya modelleri, iş servisleri (services.py), eşleşme bildirimleri, PDF & Excel raporlama
│   ├── management/commands/  # cleanup_found_listings & backfill_item_matches yönetim komutları
│   └── migrations/           # 0001 - 0020 Django şema göçleri
├── campuslost/               # Flask uygulaması (flask_app.py), Web rotaları (web.py), şablonlar ve statik dosyalar
├── database/                 # Bağımsız STRICT SQLite3 şema dosyaları (schema/*.sql), bağlantı yardımcıları ve testleri
├── docs/                     # Gereksinim planı (PDF), veritabanı tasarım Excel'i ve hazırlama ilkeleri
├── tests/                    # Uçtan uca web, API, matching, PDF/Excel rapor ve güvenlik testleri
├── manage.py                 # Django yönetim komutları
├── pytest.ini                # Pytest & kapsama (%70 alt sınır) ayarları
├── requirements.txt          # Python bağımlılıkları
└── run_local.ps1             # Yerel geliştirme başlatıcısı (Flask + arka plan temizlik görevi)
```

## Temel Özellikler

- **Rol Tabanlı Erişim (`Student/Staff` & `Security`):**
  - Öğrenci/Personel kaydı açıkken, **Güvenlik Görevlisi** kaydı yalnızca `SECURITY_REGISTRATION_ALLOWLIST` içindeki onaylı e-posta ve geçerli `SECURITY_REGISTRATION_CODE` ile yapılabilir (iki ayar boşsa güvenlik kaydı kapalıdır).
- **Kayıp İlanları ve Bulunan Eşya Kataloğu:**
  - Öğrenci/Personel kendi kayıp ilanını oluşturur, düzenler (1 adet fotoğrafa kadar), *Sahibine Teslim Edildi* olarak kapatabilir veya silebilir.
  - Güvenlik dışındaki kullanıcıların bulduğu eşyalar `/found-reports` üzerinden bildirilir; güvenlik fiziksel teslim alıp envantere kaydedip onaylayana kadar açık katalogda görünmez.
  - Metin aramalarında Türkçe karakter duyarlı normalizasyon ve `MAX_FREE_TEXT_LENGTH` (140 karakter) sınırı uygulanır. Fotoğraflar en fazla **5 MB** ve yalnızca `.jpg`, `.jpeg`, `.png`, `.webp` formatında olabilir.
- **Sahiplik Talepleri ve Teslim Akışı (KH-05 / KH-06 / KH-09 / KH-10):**
  - Öğrenci/Personel katalogdaki bir eşya için **20–140 karakter** uzunluğunda ayırt edici sahiplik kanıtı (`proof_text`) ile talep açar; eşya durumu `İnceleniyor` olur.
  - Güvenlik Görevlisi gizli eşya detayları ve raf/dolap koduyla talebi inceler; **onaylar**, **gerekçeli reddeder** veya onaylı talebi **fiziksel teslim** (`Teslim Edildi`) olarak tamamlar.
- **Otomatik Eşleşme ve Teslim Bildirimleri (`items.matching`):**
  - Yeni eklenen kayıp ilanı ile envanterdeki bulunan eşyalar arasında kategori, isim, açıklama, konum ve tarih benzerliği hesaplanarak alıcıya özel eşleşme bildirimleri (`ItemMatchNotification`) üretilir.
  - Güvenlik birimi, onay bekleyen bulunan eşya bildirimlerinin sahibine *"Bulduğunuz Eşyayı Güvenliğe Teslim Edin"* (`KH09_DELIVERY`) ve onay bildirimleri gönderebilir.
- **Kalıcı Aylık İstatistikler, Görsel PDF Raporu ve Excel Arşiv Defteri (KH-11):**
  - Aylık sayaçlar (`inventory_created_count`, `approved_count`, `delivered_count`) envanter/talep/teslim işlemleriyle aynı veritabanı transaction'ında artar; sonradan ilan silinse de aylık rapor verileri korunur.
  - Güvenlik panelinden aylık görsel **PDF raporu** (`items.report_pdf`, Pillow tabanlı) ve aya özel **Excel teslim kayıt defteri (`.xlsx`)** (`items.archive_excel`) indirilebilir veya önizlenebilir.
- **Otomatik Süre Sonu Temizliği:**
  - `Sahibine Teslim Edildi` (API/DB değeri `Bulundu`) durumuna geçen kayıtlar 5 saat sonra akış ve liste API'lerinden düşer; `cleanup_found_listings` komutu süresi dolan kayıtları ve fotoğraf dosyalarını temizler (aktif/onaylı talebi olan teslim edilmiş envanter kayıtları talep geçmişi için korunur).

## Kimlik Doğrulama, JWT, CSRF ve Servis Filtresi

- **JWT Bearer Token (`accounts.tokens`, `accounts.middleware`):**
  - `POST /api/auth/register/`, `POST /api/auth/login/` ve `POST /api/auth/token/` uçları imzalı `access` ve `refresh` JWT tokenları döndürür.
  - Korumalı tüm `/api/` uçlarına `Authorization: Bearer <access_token>` başlığı ile erişilebilir (JWT kullanan yazma isteklerinde CSRF başlığı gerekmez).
  - Geçersiz, süresi dolmuş, iptal edilmiş, imzası bozuk veya `refresh` tipindeki tokenlar **HTTP 401** ile reddedilir.
  - `POST /api/auth/logout/` ilgili oturuma ait access/refresh token çiftini sunucu tarafında (`JWTTokenSession`) iptal eder.
- **Oturum + CSRF Koruması:**
  - HTML arayüzü form tabanlı CSRF (`csrf_token`), `/api/` yazma uçları ise çerez oturumu kullanıldığında `csrftoken` çerezi + `X-CSRFToken` başlığı doğrular.
  - API login/kayıt istekleri JSON olarak CSRF başlığı olmadan kullanılabilir; form gövdesiyle gönderildiğinde cookie oturumu oluşturduğu için CSRF ister.
- **Dış Servis Erişim Filtresi (`X-Service-Token`):**
  - `SERVICE_ACCESS_TOKEN` tanımlandığında veya `SERVICE_ACCESS_TOKEN_REQUIRED=True` olduğunda tüm `/api/` isteklerinde `X-Service-Token` başlığı zorunludur; eksik/hatalı istekler **HTTP 403** ile engellenir.

## API Uçları (`/api/...`)

### Kimlik Doğrulama & JWT
- `POST /api/auth/register/` — Kullanıcı kaydı (`user`, `access`, `refresh` döner)
- `POST /api/auth/login/` — Oturum açma + JWT üretimi (`user`, `access`, `refresh` döner)
- `POST /api/auth/token/` — JWT `access` / `refresh` token alma
- `POST /api/auth/token/refresh/` — `refresh` token ile yeni `access` token alma
- `POST /api/auth/token/verify/` — JWT doğrulama
- `POST /api/auth/logout/` — Oturumu kapatma ve token oturumunu iptal etme *(Korumalı)*
- `GET /api/auth/me/` — Kimliği doğrulanmış kullanıcı bilgisi *(Korumalı)*

### Öğrenci / Personel & Genel Katalog Servisleri *(JWT Bearer veya Oturum zorunlu)*
- `GET /api/` — Servis durumu ve oturum kullanıcısı özeti
- `GET|POST /api/lost-listings/` — Kayıp ilanlarını listeleme / yeni ilan oluşturma
- `PATCH /api/lost-listings/<id>/` — Yalnızca kendi kayıp ilanını güncelleme
- `POST /api/lost-listings/<id>/close/` — Kendi ilanını *Sahibine Teslim Edildi* (`Bulundu`) olarak kapatma
- `GET|POST /api/found-reports/` ve `GET /api/found-reports/<id>/` — Bulunan eşya bildirimi oluşturma ve kendi bildirimlerini görüntüleme
- `GET /api/catalog/` ve `GET /api/catalog/<id>/` — Onaylı bulunan eşya kataloğu (`?q=`, `?category=`, `?location=`, `?date=`, `?date_from=`, `?date_to=`, `?status=`, `?page=`)
- `POST /api/catalog/<id>/claims/` — Ayırt edici kanıt (`proof_text`, 20–140 karakter) ile sahiplik talebi oluşturma
- `GET /api/claims/` ve `GET /api/claims/<id>/` — Kullanıcının kendi sahiplik taleplerini, karar durumunu, ret gerekçesini ve teslim bilgisini görmesi
- `GET /api/notifications/` — Kullanıcının gizlenmemiş eşleşme ve teslim bildirimleri (`unread_count`, `results`)
- `GET /api/notifications/unread-count/` — Okunmamış bildirim sayısı
- `PATCH /api/notifications/<id>/read/` — Bildirimi okundu olarak işaretleme

### Güvenlik Görevlisi Servisleri *(Yalnızca `Güvenlik Görevlisi`)*
- `GET /api/security/panel/` — Bekleyen/incelenen/teslim edilen sayaçlar ve mevcut ay istatistikleri (`monthly_statistics`)
- `GET|POST /api/security/inventory/` ve `GET /api/security/inventory/<id>/` — Envanter listeleme, filtreleme (`?category=`, `?status=`, `?storage_code=`, `?q=`) ve yeni kayıt oluşturma (`found_report_id` ile bildirimden envantere alma destekli)
- `GET /api/security/found-reports/` — Tüm bulunan eşya bildirimlerini görüntüleme
- `POST /api/security/found-reports/<id>/notify/` — Bildirim sahibine fiziksel teslim uyarısı (KH-09) gönderme
- `POST /api/security/found-reports/<id>/approve/` — Envantere alınan bildirimi onaylayıp katalogda yayınlama
- `GET /api/security/claims/` ve `GET /api/security/claims/<id>/` — Sahiplik taleplerini inceleme (`?status=`, `?item_id=`)
- `POST /api/security/claims/<id>/approve/`, `POST /api/security/claims/<id>/reject/`, `POST /api/security/claims/<id>/decision/` — Talep onaylama veya gerekçeli reddetme
- `POST /api/security/claims/<id>/deliver/` — Onaylı talebi fiziksel olarak teslim etme (`delivered_at` yazar)
- `GET /api/security/lost-listings/` ve `PATCH /api/security/lost-listings/<id>/` — Kullanıcı kayıp ilanlarını izleme ve durum güncelleme (`Aktif İlan`, `İnceleniyor`, `Sahibine Teslim Edildi` / `Bulundu`)
- `GET /api/security/reports/monthly/?month=YYYY-MM` — Aylık kalıcı istatistik raporu
- `GET /api/security/reports/monthly/history/` — Geçmiş aylık raporlar listesi
- `GET /api/security/reports/monthly/pdf/?month=YYYY-MM&download=1` — Görsel aylık envanter PDF raporu
- `GET /api/security/archive/excel/?month=YYYY-MM` — Aylık teslim arşiv defteri (`.xlsx`) indirme

## Web HTML Rotaları (`campuslost/web.py`)

- **Genel & Oturum:** `GET /`, `POST /login`, `POST /register`, `POST /logout`
- **Öğrenci / Personel (`/home`):**
  - `GET /home` (Kayıp & bulunan eşya keşfi, bildirimler, ilanlarım, bulduklarım, sahiplik taleplerim)
  - `POST /my-items/create/`, `POST /my-items/<id>/edit/`, `POST /my-items/<id>/delete/`
  - `POST /items/<id>/claim/`, `POST /items/<id>/found/`
  - `POST /found-reports/create/`, `POST /found-reports/<id>/delete/`
  - `POST /my-claims/<id>/delete/`, `POST /notifications/<id>/delete/`
- **Güvenlik Paneli (`/admin`):**
  - `GET /admin` (Envanter yönetimi, bekleyen talepler, bulunan eşya bildirimleri, kullanıcı kayıp ilanları, aylık istatistik/PDF/Excel arşivi)
  - `POST /panel/items/add/`, `POST /panel/items/<id>/edit/`, `POST /panel/items/<id>/delete/`
  - `POST /panel/lost-items/<id>/status/`
  - `POST /panel/claims/<id>/approve/`, `POST /panel/claims/<id>/reject/`, `POST /panel/claims/<id>/deliver/`, `POST /panel/claims/<id>/delete/`
  - `POST /panel/found-reports/<id>/notify/`, `POST /panel/found-reports/<id>/approve/`, `POST /panel/found-reports/<id>/delete/`
  - `POST /panel/archive/<id>/delete/`

## Ortam Değişkenleri

### Veritabanı
- Varsayılan veritabanı proje kökündeki `db.sqlite3` dosyasıdır (`python manage.py migrate` ile oluşturulur).
- `DB_ENGINE`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT` ile farklı Django veritabanı motorları yapılandırılabilir.

### Güvenlik, JWT ve Servis Erişimi
- `DJANGO_DEBUG` — Hata ayıklama modu (varsayılan: `False`). Flask `/media/` dosyalarını DEBUG ayarından bağımsız olarak sunar; yayın ortamında uygun medya sunumu yapılandırılmalıdır.
- `DJANGO_SECRET_KEY` — Oturum çerezleri ve (ayrı verilmemişse) JWT imzalama anahtarı. Yayın ortamında (`DJANGO_DEBUG=False`) en az **32 karakterli** güçlü bir anahtar **zorunludur** (ör. `python -c "import secrets; print(secrets.token_urlsafe(48))"`).
- `SECURITY_REGISTRATION_ALLOWLIST` — Güvenlik hesabı açabilecek onaylı e-posta adresleri (virgülle ayrılmış).
- `SECURITY_REGISTRATION_CODE` — Güvenlik hesabı kayıt formunda istenen doğrulama kodu (boşsa güvenlik kaydı kapalıdır).
- `JWT_SIGNING_KEY` — JWT imza anahtarı (varsayılan: `DJANGO_SECRET_KEY`).
- `JWT_ACCESS_TOKEN_MINUTES` — Access token geçerlilik süresi (varsayılan: `60`).
- `JWT_REFRESH_TOKEN_DAYS` — Refresh token geçerlilik süresi (varsayılan: `7`).
- `SERVICE_ACCESS_TOKEN` — Dış servis erişim engelleme tokenı.
- `SERVICE_ACCESS_TOKEN_HEADER` — Servis token başlık adı (varsayılan: `X-Service-Token`).
- `SERVICE_ACCESS_TOKEN_REQUIRED` — `True`/`False` (varsayılan: `SERVICE_ACCESS_TOKEN` doluysa `True`).

## Kurulum, Çalıştırma ve Testler

### 1. Manuel Başlatma (PowerShell)

```powershell
python -m pip install -r requirements.txt
$env:DJANGO_DEBUG = "True"
python manage.py migrate
python -m flask --app campuslost.flask_app run
```

### 2. Yerel Başlatıcı Script (`.venv` / `venv` ile)

`run_local.ps1` Flask uygulamasını ve dakikada bir çalışan otomatik temizlik görevini (`cleanup_found_listings --loop`) birlikte başlatır, Flask kapatıldığında arka plan görevini sonlandırır:

```powershell
.\run_local.ps1
```

### 3. Yardımcı Yönetim Komutları

```powershell
python manage.py cleanup_found_listings           # Süresi (5 saat) dolan kayıtları tek sefer temizle
python manage.py cleanup_found_listings --loop    # Arka planda periyodik temizlik (--interval 60 sn)
python manage.py backfill_item_matches            # Mevcut ilanlar için eksik eşleşme bildirimlerini oluştur
```

### 4. Testler

Ana uygulama testleri (`tests/`) bellek içi SQLite ve `campuslost.test_settings` ile çalışır (`pytest.ini` üzerinde `--cov-fail-under=70` tanımlıdır):

```powershell
python -m pytest
```

`database/` altındaki STRICT SQLite3 şema ve bağlantı testleri için ([database/README.md](database/README.md)):

```powershell
python -m pytest database/tests
```

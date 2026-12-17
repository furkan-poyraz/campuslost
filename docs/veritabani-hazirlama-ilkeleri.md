# CampusLost — Veritabanı Hazırlama İlkeleri

**Durum:** Onaylandı. **Kapsam:** yalnızca veritabanı; projeye bağlanmaz.
**Kaynaklar:** KH listesi, NFR listesi, `BIL403_Grup07_Gereksinim_Plan.pdf` (Tablo 1: durum değerleri, Tablo 2: roller).

Bu belge veritabanı iskeletinin ilk adımıdır. Excel, kod ve bağlama bu ilkelere göre yapılır.

## 1. Yol haritası

| Adım | Çıktı | Bu adım bitti sayılır, çünkü |
|---|---|---|
| 1. İlke | Bu belge | Ekip onayladı; açık kararlar (Bölüm 5) kapandı. |
| 2. Excel | Entity → attribute → tablo → sütun tasarımı | Her satır bir KH/NFR atfı taşıyor; İ-06'daki alanlar dolu. |
| 3. Kod | Excel'den türetilen SQLite şeması ve testleri | Kod ile Excel arasında fark yok. |
| 4. Bağlama | DB'nin projeye bağlanması | Ayrı onayla, en son yapılır. |

## 2. İlkeler

Her ilkenin sonunda dayanağı yazılıdır. Dayanağı olmayan kural bu belgeye girmez. İ-23…İ-25 KH-01, 02, 03 incelemesinden, İ-26 KH-04/05 incelemesinden eklenmiştir.

### A. Kapsam

| ID | İlke | Dayanak |
|---|---|---|
| İ-01 | **Tek kaynak KH ve NFR'dir.** Her tablo, sütun, kısıt ve indeksin Excel'de bir KH kabul kriterine, NFR'ye ya da bu belgede kayıtlı bir ekip kararına atfı olur. Atıf yazılamıyorsa eklenmez. | KH-01…KH-12, NFR-01…09 |
| İ-02 | **YAGNI.** "İleride lazım olur" diye tablo, sütun, indeks, tetikleyici, görünüm ya da fonksiyon eklenmez. Gerekirse sonra migration ile eklenir; sonradan eklemek genelde ucuzdur. | Proje kararı |
| İ-03 | **Yapılmayacak işler kayıt altına alınır.** Kapsam dışı ya da KH'de olmayan bir iş sessizce atlanmaz; "Yapılmayacaklar" tablosuna (Bölüm 4) dayanağıyla yazılır. Bir madde yalnızca yeni bir KH ile geri açılır. KH'nin dışına çok çıkılmaz, ama ekip kararıyla esnetilebilir. | Proje kararı |
| İ-04 | **Hesaplanabilen sayı saklanmaz.**<br>• Sayaçlar (bekleyen, onaylanan, teslim edilen eşya sayısı) her seferinde tablolardan sorguyla hesaplanır; sayaç tablosu ya da sütunu açılmaz.<br>• Sebep: sayıyı ayrıca saklarsak durum her değiştiğinde onu da güncellemek gerekir, unutulursa yanlış sayı görünür.<br>• Neyin sayıldığı ve ayın nasıl belirlendiği aşağıdaki tabloda. | KH-11; PDF Tablo 1 |
| İ-05 | **Tasarım Must ile başlar.** Must (KH-01…07) tablo yapısını belirler; Should (KH-08…10) sonra eklenir; Could KH-11 yeni veri istemez; KH-12 yapılmaz. | MoSCoW, KH-12 notu |

**İ-04 ek açıklaması: KH-11 sayaç tanımları.** Sayaçlar ay bazında gösterilir (KH-11: "aylık").

| Sayaç | Neyi sayar? | Ay hangi tarihe göre belirlenir? |
|---|---|---|
| Bekleyen | Durumu `Beklemede` olan eşya (o ay kaydedilip hâlâ `Beklemede` olanlar) | Kayıt anı (`core_created_at`) |
| Onaylanan | `Onaylandı` talebi olan ve henüz `Teslim Edildi` olmayan eşya; eşya başına bir kez sayılır, talep sayısı değil | Karar zamanı (`decided_at`) |
| Teslim edilen | Durumu `Teslim Edildi` olan eşya | Teslim tarihi (`delivered_at`) |

Zamanlar veritabanında UTC saklanır; ay sınırı Türkiye saatine (UTC+3) göre alınır. Örnek: 30 Kasım 22:30 (UTC) 1 Aralık 01:30 olduğu için Aralık'a sayılır. Bu üç tarih sütunu zaten var (İ-20), sayaç için yeni sütun gerekmez.

### B. Excel ve modülerlik

| ID | İlke | Dayanak |
|---|---|---|
| İ-06 | **Excel sırası sabittir: entity → attribute → tablo → sütun.**<br>• Her adım bir öncekinden türer.<br>• Tablo için ad, entity, açıklama, KH yazılır.<br>• Sütun için ad, özellik, tip, zorunlu, varsayılan, kısıt/şart, ilişki (hedef, kardinalite, ON DELETE), KH/NFR atfı ve not yazılır.<br>• Tablolar ve sütunlar arası ilişkiler ayrı bir sayfada toplanır. | Yol haritası |
| İ-07 | **Excel tasarım kaynağıdır, kod ondan türetilir.** İkisi arasında fark çıkarsa önce Excel düzeltilir, sonra kod. | Yol haritası |
| İ-08 | **Entity'ler modülerdir.** Her entity kendi biriminde yaşar: tablo başına bir şema birimi (tablo + o tablonun indeksleri). Birimler birbirinin içini bilmez; yalnızca yabancı anahtarla bağlanır. | Proje kararı |
| İ-09 | **Ortak sütunlar `core_` ile başlar.**<br>• Birden fazla tabloda aynı ad, anlam, tip ve kısıtla geçen sütun ortaktır; adı `core_` ile başlar (ör. `core_created_at`) ve tanımı tek yerde (core) tutulur.<br>• Tek tabloya özgü sütun önek almaz.<br>• Her tablonun kendi kimliği `id` ortak sayılmaz.<br>• Hangi sütunların ortak olduğu Excel'in sütun adımında belirlenir; hiç çıkmayabilir. | Proje kararı |

### C. Adlandırma

| ID | İlke | Dayanak |
|---|---|---|
| İ-10 | **Ad biçimi:** tablo ve sütun adları ASCII, küçük harf, `snake_case`, İngilizce; tablo adı çoğul (`users`), kimlik `id`, yabancı anahtar `<anlam>_id`. Adlarda Türkçe karakter olmaz. | Sade ve tutarlı adlandırma |
| İ-11 | **Kullanıcıya görünen değerler KH/PDF'teki Türkçe yazımıyla saklanır:**<br>• Durumlar: `Beklemede`, `İnceleniyor`, `Teslim Edildi`, `Onaylandı`, `Reddedildi`, `Aktif İlan`, `Bulundu`.<br>• Bulunan eşya bildirimi durumları `Beklemede` ve `Onaylandı`'dır. KH-09 yalnızca "onayına düşer" ve "onaylanmış sayılır" der; değer adları bu ifadelerin karşılığı olarak ekip kararıyla seçilmiştir.<br>• Roller: `Öğrenci/Personel`, `Güvenlik Görevlisi`.<br>• Kategoriler KH'de listelenmemiştir; ekip kararıyla 7 değer alınır: `Elektronik`, `Cüzdan ve Kart`, `Anahtar`, `Çanta ve Giyim`, `Kitap ve Kırtasiye`, `Gözlük ve Saat`, `Diğer`.<br>• Durum değer kümesi envanter ve talepte CHECK ile sınırlanır (ilan ve bildirimde uygulama sınırlar: D bölümü kapsam notu). Kategori değer kümesi üç tabloda da uygulamada denetlenir. Bu listelerde geçmeyen değer eklenmez. | PDF Tablo 1-2, KH-02, 03, 05, 06, 07, 10; ekip kararı (kategori, bildirim durum adları) |

### D. Tip ve kısıtlar

**Kapsam notu:** Proje bir yazılım mühendisliği ders projesidir ve tüm yazımlar uygulamadan geçer. Uygulamayı atlayan doğrudan yazıma (betik, ham SQL) karşı ek `CHECK`'ler eklenmez: zorunlu metinde boş olmama, ilan ve bildirimde değer kümesi, envanterde kategori değer kümesi, `Teslim Edildi` ⇔ teslim tarihi, karar alanlarının birlikte dolu olması, bildirimde `Onaylandı` ⇔ envanter bağı. İ-11, İ-13 ve İ-16'nın bu kısımları ilgili tablolar için uygulama katmanındadır; gerekirse sonradan migration ile eklenir (İ-02). Şemada kalanlar: tip ve biçim kısıtları, `NOT NULL`, `DEFAULT`, `UNIQUE` ve kısmi indeksler, ret gerekçesi `CHECK`'i, envanter ve talepte durum değer kümeleri, `ON DELETE RESTRICT`.

| ID | İlke | Dayanak |
|---|---|---|
| İ-12 | **Tipler:** SQLite'ta `INTEGER` ve `TEXT`. Tarih `'YYYY-MM-DD'`, zaman UTC `'YYYY-MM-DD HH:MM:SS'` metni; mantıksal değer `INTEGER` 0/1. | SQLite tip afinitesi |
| İ-13 | **Zorunluluk KH'den gelir.**<br>• KH bir alana "zorunlu" diyorsa alan `NOT NULL` olur.<br>• Zorunlu metin boş ya da yalnızca boşluk olamaz; bu denetim uygulama katmanındadır (D bölümü kapsam notu).<br>• KH "zorunlu" demiyorsa alan boş olabilir (ör. envanterde tek fotoğraf, teslim tarihi).<br>• İsteğe bağlı metin boşsa `NULL` olur; boş metin (`''`) ya da yalnızca boşluktan oluşan metin reddedilir: `CHECK (x IS NULL OR (length(trim(x)) > 0 AND length(x) <= N))`.<br>• KH'de yazılı alt sınır ya da biçim kuralı `CHECK` olur (ör. ayırt edici bilgi en az 20 karakter); en çok uzunluk sınırları İ-14'tedir.<br>• Parola kuralları (büyük/küçük harf, rakam, noktalama) hash'e uygulanamaz; uygulama katmanındadır. | KH-01, 02, 03, 05 |
| İ-14 | **Veritabanının şişmesi engellenir: her metin sütununun boyutu sınırlıdır.**<br>• Serbest metin sütunları (ad, konum, açıklama, ayırt edici bilgi, ret gerekçesi) en çok 140 karakter olur.<br>• Dolap/raf kodu en çok 50 karakter olur.<br>• Sınırlar yalnızca arayüzde değil DB'de `CHECK (length(sütun) <= N)` ile de zorlanır.<br>• Sınırsız metin sütunu açılmaz: Excel'de her metin sütununun üst sınırı yazılır; sınır konmuyorsa gerekçesi yazılır.<br>• Sınırı aşan metin sessizce kısaltılmaz ve kaydedilmez; kullanıcıya anlaşılır mesaj gösterilir (NFR-06).<br>• Dosya (fotoğraf) DB'ye konmaz, yalnızca yolu saklanır (İ-18).<br>• Sınırı değiştirmek ekip kararıdır; bu belge ve Excel birlikte güncellenir. | Ekip kararı |
| İ-15 | **Benzersizlik KH'nin cümlesine göre yazılır.**<br>• E-posta benzersizdir.<br>• Her envanter kaydı ayrı kimlik alır, dolap/raf kodu benzersiz değildir.<br>• "Aynı kullanıcı aynı eşya için birden fazla *aktif* talep oluşturamaz": (eşya, kullanıcı) çifti yalnızca `Beklemede` ve `Onaylandı` talepler arasında benzersizdir (kısmi benzersiz indeks); reddedilen talepten sonra yeniden talep açılabilir.<br>• Bir eşyanın en çok bir `Onaylandı` talebi olur (kısmi benzersiz indeks); teslim, onaylanan tek kullanıcıya yapılır (KH-07). | KH-01, 03, 05, 07; PDF Tablo 1 |
| İ-16 | **Durum tutarlılığı korunur.**<br>• `Reddedildi` ⇒ ret gerekçesi dolu (`CHECK` ile).<br>• `Teslim Edildi` ⇔ teslim tarihi dolu; karar verildiyse karar veren ve karar zamanı dolu: uygulama bunları birlikte, sistem saatinden yazar (D bölümü kapsam notu).<br>• Durum geçiş sırası (`Beklemede → İnceleniyor → Teslim Edildi`) ve kapanan kaydın düzenlenememesi uygulamadadır.<br>• "Arşiv" ayrı tablo değil, `Teslim Edildi` durumudur; aktif liste durum filtresiyle gelir. | KH-04, 06, 07 |
| İ-17 | **Gizli bilgi aynı tabloda ayrı sütundur.**<br>• Ayırt edici/gizli bilgi envanter tablosunda tek sütun olur; ayrı tablo ya da görünüm açılmaz.<br>• Herkese açık sorgular bu sütunu ve dolap/raf kodunu (`storage_code`) seçmez; ikisini yalnızca Güvenlik Görevlisi görür.<br>• Talep sahibinin kendi talepleri sorgusu (KH-10) `user_id` ile oturum sahibine sınırlanır ve bu iki sütunu da seçmez.<br>• Bir talebi yalnızca sahibi ve Güvenlik Görevlisi görür; başka kullanıcı (onaylı talep dahil) göremez (ekip kararı). | KH-04, 05, 06, 10; ekip kararı |
| İ-18 | **Fotoğraf isteğe bağlıdır: envanterde eşya başına en çok bir tane, kayıp ilanında ilan başına en çok beş tane.**<br>• Envanterde tek boş olabilen yol sütunu durur (KH-03).<br>• Kayıp ilanının fotoğrafları ayrı bir tabloda durur, ilan başına birden çok satır (ekip kararı).<br>• Dosya diskte, DB'de yalnızca yol durur. | KH-03; ekip kararı |
| İ-19 | **Silme akışı tasarlanmaz.**<br>• KH'de silme ya da hesap kapatma yok; yabancı anahtarlar `ON DELETE RESTRICT`.<br>• `CASCADE` / `SET NULL` yalnızca bir KH silmeyi isterse kullanılır.<br>• Silme akışı bugün tasarlanmaz, ama ileride sistem bakımı için yeni bir güncellemeyle eklenebilir; o zaman bu ilke ve ilgili yabancı anahtarlar birlikte güncellenir.<br>• Her bağlantıda `PRAGMA foreign_keys = ON`. | KH'de silme yok |
| İ-20 | **Zaman damgası yalnızca bir KH'nin kaydettiği, gösterdiği ya da saydığı olay için konur:**<br>• Bu olaylar: kaybolma ve bulunma tarihi, karar zamanı, teslim tarihi, aylık sayım için kayıt zamanı.<br>• `updated_at` ve benzeri izleme sütunları KH istemedikçe yok.<br>• Karar zamanı ve teslim tarihi kullanıcıdan alınmaz; uygulama sistem saatinden (UTC) yazar. | KH-02, 03, 06, 07, 11 |
| İ-21 | **Rol tek bir sütundur.**<br>• İki sabit rol kullanıcı tablosunda CHECK'li bir sütunda durur; rol/izin tablosu yok.<br>• Yetki denetimi sunucudadır, DB yalnızca rolü saklar.<br>• Kaydı oluşturan (ilan sahibi, kaydeden görevli, talep eden, bildiren) sütunları zorunlu yabancı anahtardır (`NOT NULL`).<br>• Bu kullanıcının rolünün işleme uygun olması (ör. kaydeden gerçekten Güvenlik Görevlisi mi) DB'de denetlenmez, uygulamadadır (tetikleyici yok, İ-02).<br>• Kayıp ilanını yalnızca sahibi düzenler ve `Bulundu` yapar (KH-08); düzenleme ilanın sahibini, durumunu ve kayıp tarihini değiştirmez.<br>• Tek istisna ekip kararıyla eklenen "Bu eşyayı ben buldum" bildirimidir: ilan sahibi dışındaki bir Öğrenci/Personel bildirince bulan kaydı tutulur ve ilan `Bulundu` olur.<br>• Bu bildirimde: sahibi kendi ilanı için bildiremez; ilan zaten `Bulundu` ise bildirilemez; aynı kişi aynı ilan için bir kez bildirebilir; ilan sahibine bulanın adı gösterilir. | KH-01, 08, PDF Tablo 2, NFR-04; ekip kararı |
| İ-22 | **Parola yalnızca hash olarak saklanır** (`password_hash`). Parolalar düz metin saklanmaz; PBKDF2 veya bcrypt ile hash'lenir. Düz parola sütunu, parola ipucu ya da benzeri yok. | KH-01, NFR-03 |
| İ-23 | **Başlangıç değerleri DB'de tanımlıdır.**<br>• KH'nin "…oluşur" dediği durumlar `DEFAULT` ile verilir:<br>• Kayıp ilanı: `Aktif İlan` (KH-02).<br>• Envanter kaydı: `Beklemede` (KH-03).<br>• Sahiplik talebi: `Beklemede` (KH-05).<br>• Bulunan eşya bildirimi: `Beklemede` (KH-09: onaya düşer; değer adı ekip kararı).<br>• Kullanıcı rolü: `Öğrenci/Personel` (kayıt bu rolle yapılır; Güvenlik Görevlisi hesabı sunucu ayarındaki onaylı e-posta listesi ve kayıt koduyla açılır, DB'de ek yapı gerekmez). | KH-01, 02, 03, 05, 09 |
| İ-24 | **E-posta büyük/küçük harf duyarsız benzersizdir** (`COLLATE NOCASE UNIQUE`): `Ali@x.com` ve `ali@x.com` aynı hesaptır.<br>• E-posta yalnızca küçük harfle saklanır (`CHECK (email COLLATE BINARY = lower(email))`): DB e-postayı kendisi küçültmez, büyük harfli değeri reddeder; kaydetmeden önce küçültmek uygulamanın işidir.<br>• Sütun `NOCASE` olduğu için CHECK'te `COLLATE BINARY` şarttır; yoksa karşılaştırma harf duyarsız olur ve büyük harfi geçirir.<br>• E-posta biçimi ve alan adı kısıtı (`.edu.tr` gibi) DB'de denetlenmez, uygulamadadır. | KH-01 |
| İ-25 | **Tipler DB'de zorlanır.**<br>• Tüm tablolar `STRICT` (SQLite ≥ 3.37).<br>• Tarih sütunları `CHECK (x IS date(x))`, zaman sütunları `CHECK (x IS datetime(x) AND substr(x, 12, 2) < '24')`, mantıksal sütunlar `CHECK (x IN (0, 1))`.<br>• CHECK'te `date(x) = x` yazılmaz: geçersiz değerde `date(x)` `NULL` döner ve SQLite CHECK'i `NULL` sonuçta geçirir; `IS` kullanılır.<br>• Saat sınırı ayrıca yazılır çünkü SQLite `24:00:00`'ı geçerli sayar. | KH-02, 03 (tarihler zorunlu), İ-12 |
| İ-26 | **Eşya durumu aktif taleplerle tutarlı kalır.**<br>• Eşya `İnceleniyor`'dur ⇔ en az bir aktif talebi vardır (`Beklemede` ya da `Onaylandı`) ve henüz teslim edilmemiştir.<br>• Talep açılınca eşya `İnceleniyor` olur (KH-05); son aktif talep reddedilince eşya tekrar `Beklemede` olur; teslimde `Teslim Edildi` olur (KH-07).<br>• Bir talep onaylanınca aynı eşyanın diğer bekleyen talepleri aynı işlemde `Reddedildi` olur ve ret gerekçesi sistem tarafından otomatik yazılır ("Başka bir kullanıcı kabul edildi").<br>• Teslim yalnızca `Onaylandı` talebi olan ve henüz teslim edilmemiş eşya için, o talebin sahibine yapılır; teslim talep kimliğiyle yapılır, "teslim alan" ayrıca saklanmaz (onaylı talebin kullanıcısıdır).<br>• Talep sahibine "Güvenlikten teslim alabilirsiniz" bilgisi yalnızca talep `Onaylandı` ve eşya henüz `Teslim Edildi` değilse gösterilir; metin saklanmaz, durumdan türetilir (KH-10, İ-04).<br>• Bu kural birden çok tabloyu kapsadığı için DB'de `CHECK` ile korunamaz: uygulama kuralıdır, talebi ve eşya durumunu aynı işlemde günceller ve testle bağlanır (İ-28). | KH-05, KH-06, KH-10, KH-11; PDF Tablo 1 (`Beklemede` = sahiplik talebi yok); ekip kararı |

### E. Performans ve doğrulama

| ID | İlke | Dayanak |
|---|---|---|
| İ-27 | **İndeks yalnızca ihtiyaca göre açılır:** KH-04 filtre sütunları (kategori, bulunma tarihi, konum, durum) ve yabancı anahtar aramaları. Ölçüm NFR-01/02 hedefinin (100 kayıtta < 500 ms, 500 kayıtta ≤ 2 sn) kaçtığını göstermeden başka indeks açılmaz. | KH-04, NFR-01, 02 |
| İ-28 | **Her kısıt bir testle bağlanır.** Her CHECK / UNIQUE / kısmi indeks, bir KH kabul kriterini doğrulayan testle eşleşir. Test sayısı kural sayısıyla orantılı tutulur; hedef NFR-07'nin asgarisidir (≥ 20 test, ≥ 5 çekirdek, kapsam ≥ %70), üzeri istenmez. | NFR-07 |

**Kod adımına devredilenler:** tüm sorgular parametreli (`?`), kullanıcı girdisi SQL'e birleştirilmez (NFR-05); hatalar kullanıcıya anlaşılır Türkçe mesajla döner (NFR-06). Birden fazla tabloyu değiştiren KH adımları (ör. KH-05: talep + eşya durumu) uygulama katmanında tek işlemde (`transaction.atomic()`) yapılır; DB'de ek yapı gerekmez. İş bölümü: DB yapısal bütünlüğü (`NOT NULL`, `CHECK`, `UNIQUE`, kısmi indeks) taşır; işlem sınırları, alan görünürlüğü, durum geçişleri ve hata mesajları gibi davranış kuralları uygulamada kalır.

## 3. Entity adaylarının girdisi: KH → veri ihtiyacı

Excel'in ilk adımına girdidir; entity ve tablo kararları orada netleşir.

| KH | Saklanması gereken veri | Not |
|---|---|---|
| KH-01 | e-posta, parola hash'i, rol, ad-soyad (ekip kararı) | Kullanıcı |
| KH-02 | eşya adı, kategori, kaybolma tarihi, tahmini konum, açıklama, durum (`Aktif İlan` / `Bulundu`), ilan sahibi, isteğe bağlı fotoğraflar (ekip kararı; ilan başına en çok 5) | Kayıp ilanı |
| KH-03 | eşya adı, kategori, bulunma yeri, bulunma tarihi, dolap/raf kodu, açıklama, isteğe bağlı tek fotoğraf, durum, kaydeden görevli | Envanter kaydı |
| KH-04 | yeni veri yok; filtre sütunları ve gizli/ayırt edici bilgi sütunu (İ-17) | Envanter üzerinde okuma |
| KH-05 | eşya, talep eden, ayırt edici bilgi (≥ 20), talep durumu | Sahiplik talebi; eşya durumu `İnceleniyor` olur |
| KH-06 | karar (`Onaylandı` / `Reddedildi`), ret gerekçesi, karar veren, karar zamanı | Talep üzerinde |
| KH-07 | teslim tarihi, durum `Teslim Edildi`; teslim alan, onaylı talep sahibidir | Envanter üzerinde |
| KH-08 | ilan durumu `Bulundu`; düzenleme yeni veri istemez. Ekip kararı: "Bu eşyayı ben buldum" bildirimi için bulan kaydı (ilan, bulan kullanıcı, zaman) | Kayıp ilanı üzerinde |
| KH-09 | bildiren, eşya bilgileri, onay durumu, onaylanınca envanter kaydı bağlantısı | Bulunan eşya bildirimi; ayrı tablodur, herkese açık sorgular yalnızca envanter tablosundan okuduğu için onaylanana kadar görünmez |
| KH-10 | yeni veri yok | Talep üzerinde okuma |
| KH-11 | yeni veri yok, türetilir (İ-04) | — |
| KH-12 | yok | Yapılmayacak |

## 4. Yapılmayacaklar

| Madde | Karar | Dayanak |
|---|---|---|
| E-posta bildirimi | Tablo ve sütun yok | KH-12: sprint dışı, yapılmayacak |
| Ödül, ceza, ödeme; kargo ücreti | Yok | PDF Won't Have |
| GPS / harita; Bluetooth etiket | Yok; konum serbest metindir | PDF Won't Have |
| Kampüs dışı ilan; ikinci el ticaret | Yok | PDF Won't Have |
| Hesap silme, pasifleştirme, parola sıfırlama, profil düzenleme | Yok | KH'de yok (İ-01, İ-19) |
| Giriş oturumu/token saklama tablosu | Yok; oturum uygulamada tutulur | KH-01 oturumun saklanmasını ya da çıkışta iptalini istemiyor (İ-01) |
| Eşya, talep, ilan ve bildirim kaydını silme | Yok; yabancı anahtarlar `RESTRICT`. İleride sistem bakımı için yeni bir güncellemeyle eklenebilir | KH'de silme yok; ekip kararı, İ-19 |
| Bulunan eşya bildirimini reddetme, iptal etme ya da silme | Yok; bildirim onaylanana kadar `Beklemede` kalır | KH-09 yalnızca onayı tanımlar |
| Kategori yönetimi, rol/izin yönetimi | Tablo yok; roller CHECK'te, kategoriler uygulamada tutulur | KH'de yönetim ekranı yok |
| Durum geçmişi, denetim günlüğü, bildirim kutusu | Yok | KH-10 yalnızca güncel durumu gösterir |

## 5. Kararlar

**Kapanan:**

| Soru | Karar | İşlendiği yer |
|---|---|---|
| Ortak sütunların adına `core_` öneki verilsin mi? | Ortak sütunun adına uygulanır (`core_created_at`). | İ-09 |
| Kategori listesi ne olsun? | İ-11'deki 7 değer alınır; üç tabloda da uygulama denetler, DB'de `CHECK` yoktur. | İ-11 |
| Serbest metinlerin üst sınırı ne olsun? | 140 karakter (dolap/raf kodu 50); veritabanı şişmesin diye. | İ-14 |
| Eşya durumu saklanır mı? | Saklanır. KH-03/05/07 durumu saklanan değer olarak tanımlıyor, KH-04 durum filtresi istiyor. İ-04 sayaç ve özetler içindir. | Ek ilke yok |
| Eşya kimliği ne olsun: `id` mi, okunabilir bir kod mu? | Kayıt başına `id`. KH-03 yalnızca ayrı benzersiz kimlik istiyor, okunabilir kod isteyen KH yok. | İ-01, İ-15 |
| Tek talebi reddedilen eşya `Beklemede`'ye döner mi? | **Evet, döner**. KH söylemiyor ama PDF Tablo 1 `Beklemede`'yi "sahiplik talebi yok" diye tanımlıyor ve KH-11 "bekleyen" sayacı doğru kalıyor; gerçek sahip eşyayı "İnceleniyor" görüp vazgeçmez. Şema değişmez. | İ-26 |
| Bir talep onaylanınca aynı eşyanın diğer bekleyen talepleri ne olsun? | **Otomatik `Reddedildi` olur, gerekçe otomatik yazılır: "Başka bir kullanıcı kabul edildi"**. KH söylemiyor; ekip kararıdır. Aksi hâlde teslimden sonra bekleyen talepler sonsuza dek `Beklemede` kalırdı. Şema değişmez. | İ-26 |
| Kayıtlar silinebilsin mi? | **Silme akışı eklenmez**: KH'de silme yok. Teslim edilmiş kayıt silinemez; yabancı anahtarlar `RESTRICT`. | İ-19, Bölüm 4 |
| Ret gerekçesi zorunlu mu? | **Zorunlu**. Görevli reddederken gerekçe yazar; otomatik reddedilen başvurulara "Başka bir kullanıcı kabul edildi" yazılır. DB'de `CHECK` ile korunur. | İ-16, İ-26 |
| Türkçe harflerle arama nasıl çözülsün? | **`tr_fold` SQL işlevi**. Yazımı Kod adımında, KH-04 testiyle. | KH-04/05 incelemesi |
| Dolap/raf kodu herkese açık katalogda görünsün mü? | **Herkese açık katalogda gizli**, yalnızca Güvenlik Görevlisi görür. Şema değişmez. | İ-17 |
| KH-11 sayaçları aylık mı gösterilsin? | **Aylık gösterim yapılacak**: KH-11 hikâyesi "aylık" diyor, karar gerekmedi. Şema değişmez. | İ-04 |
| Uygulamayı atlayan doğrudan yazıma karşı ek `CHECK` eklensin mi? | **Eklenmez**: ders projesi, tüm yazımlar uygulamadan geçer. Gerekirse sonra migration ile eklenir. | Bölüm 2, D (kapsam notu) |
| Giriş oturumu/token veritabanında saklansın mı? | **DB'de tablo açılmaz**: KH-01, NFR'ler ve PDF oturumun saklanmasını ya da çıkışta iptalini istemiyor (İ-01). Oturum uygulamada tutulur. `accounts_jwttokensession` yeni tasarıma alınmaz. | İ-01 |
| "Bu eşyayı ben buldum" düğmesi ne yapsın? | **İlana bağlı düğme olur**: basınca bulan kaydı tutulur, ilan `Bulundu` olur, ilan sahibine bulanın adı gösterilir. Bulan kaydı tablosu kalır. KH'de yok, ekip kararı. Etiket "Bu Eşyayı Ben Buldum". | İ-21, Bölüm 3 (KH-08) |
| Kayıp ilanına fotoğraf eklenebilsin mi? | **İsteğe bağlı fotoğraf olsun** (ilan başına en çok 5). KH-02'de yok, ekip kararı. | İ-18, Bölüm 3 (KH-02) |
| Kullanıcıda ad-soyad tutulsun mu? | **Tutulur**. KH-01'de yok, ekip kararı. | Bölüm 3 (KH-01) |
| `Teslim Edildi` kayıtları kime, nerede gösterilsin? | Herkese açık listede gösterilmez; Güvenlik Görevlisi görür ve listenin en sonunda (arşiv) gösterilir. DB'yi etkilemez. | İ-16 |
| Bir talebi başka kullanıcı görebilir mi; onaylı talep varken ya da teslim edilmiş eşyaya talep açılabilir mi? | **Onaylanmış talebi (ve herhangi bir talebi) başka kullanıcı göremez**. Onaylı talep varken başka talep açılamaz. Teslim edilmiş eşya kullanıcıya görünmediği için ona kimse talep açamaz. | İ-17, İ-16 |

**Bilinen sınırlar (SQLite'ın doğal özellikleri, kasıtlı olarak DB'de çözülmedi):**

| Sınır | Etki |
|---|---|
| `LENGTH()` NUL karakterde (`\x00`) durur | NUL içeren metin uzunluk CHECK'lerini aşabilir; uygulama girdiyi temizlemelidir. |
| `TRIM()` yalnızca boşluğu (U+0020) kırpar | Yalnızca tab ya da satır sonundan oluşan metin "boş olmasın" kuralından geçer. |
| `COLLATE NOCASE` yalnızca ASCII harfleri katlar | E-postalar ASCII olduğu için sorun değil; Türkçe harfli alanlarda geçerli değildir. |
| `STRICT`, sayıya çevrilebilen metni (`'1'`) `INTEGER` sütuna çevirir | Yalnızca `'abc'` gibi çevrilemeyen metin reddedilir. |

"""Version 1 of the local engineering suite. Never execute model answers."""

ENGINEERING_CASES: tuple[tuple[str, str, str], ...] = (
    (
        "python-01",
        "Bir istekten diğerine etiket sızıyor. Python kodu:\ndef add(x, tags=[]):\n    "
        "tags.append(x)\n    return len(tags)\nadd('a')\nprint(add('b'))\nYazılan sayı "
        "kaç?",
        "2",
    ),
    (
        "python-02",
        "Bir API istemcisi 'port' anahtarını None değeriyle döndürüyor. "
        "cfg.get('port', 443) sonucu nedir? A) 443 B) None C) KeyError D) 0 Yalnız "
        "seçenek harfi.",
        "B",
    ),
    (
        "python-03",
        "Görev kuyruğunda jobs = [lambda: i for i in range(4)] çalıştı. sum(f() for "
        "f in jobs) kaçtır? Yalnız sayı.",
        "12",
    ),
    (
        "python-04",
        "Bir CSV okuyucusu satırları tek geçişli bir generator olarak veriyor. count "
        "= sum(1 for _ in rows) satırından sonra len(list(rows)) kaçtır? Yalnız "
        "sayı.",
        "0",
    ),
    (
        "python-05",
        "Python raporunda for k in counts: döngüsü içinde del counts[k] yapılıyor. "
        "Tüm anahtarları silerken boyut değişimi hatasını hangi döngü önler? A) for "
        "k in counts.keys() B) for k in iter(counts) C) for k in list(counts) D) for "
        "k in counts.items() Yalnız seçenek harfi.",
        "C",
    ),
    (
        "typescript-01",
        "Fiyat göstergesi 0 değerinde yanlışlıkla 99 yazıyor. price: number | null "
        "için yalnız null olduğunda 99 seçen ifade hangisi? A) price || 99 B) price "
        "&& 99 C) price ? price : 99 D) price ?? 99 Yalnız seçenek harfi.",
        "D",
    ),
    (
        "typescript-02",
        "Arayüzde Promise.resolve().then(() => log('B')); log('A'); "
        "queueMicrotask(() => log('C')); çalışıyor. log eşzamanlı kaydediyor. "
        "Harfleri sırayla bitişik yaz.",
        "ABC",
    ),
    (
        "typescript-03",
        "TypeScript istemcisi ağdan gelen value: unknown değerini büyük harfe "
        "çevirecek. Hangi koşul bloğunda value.toUpperCase() tip açısından güvenli? "
        "A) typeof value === 'string' B) !!value C) value !== null D) typeof value "
        "=== 'object' Yalnız seçenek harfi.",
        "A",
    ),
    (
        "typescript-04",
        "Önbellekteki const a = {meta:{hits:1}}; const b = {...a}; b.meta.hits++; "
        "işlemlerinden sonra a.meta.hits kaç? Yalnız sayı.",
        "2",
    ),
    (
        "typescript-05",
        "İki ID için ids.map(async id => fetchName(id)) kullanılıyor. fetchName "
        "Promise<string> döndürüyor. Sonucu giriş sırasında string[] olarak almak "
        "için map sonucunu hangi çağrıyla beklemeli? A) await Promise.any B) await "
        "Promise.all C) await Promise.race D) await Promise.resolve Yalnız seçenek "
        "harfi.",
        "B",
    ),
    (
        "sql-01",
        "PostgreSQL'de users tablosunda 3 kullanıcı var. İlk kullanıcının 2 siparişi "
        "var, diğerlerinin yok. SELECT COUNT(*) FROM users u LEFT JOIN orders o ON "
        "o.user_id=u.id kaç döndürür? Yalnız sayı.",
        "4",
    ),
    (
        "sql-02",
        "PostgreSQL'de tutarlar 5, NULL, 5 ve 8. SELECT COUNT(DISTINCT amount) FROM "
        "sales kaç döndürür? Yalnız sayı.",
        "2",
    ),
    (
        "sql-03",
        "SELECT team, COUNT(*) FROM tickets GROUP BY team sorgusunda yalnız 10'dan "
        "fazla bileti olan grupları tutmak için hangi ek gerekir? A) LIMIT 10 B) "
        "WHERE COUNT(*) > 10 C) HAVING COUNT(*) > 10 D) ORDER BY COUNT(*) Yalnız "
        "seçenek harfi.",
        "C",
    ),
    (
        "sql-04",
        "PostgreSQL'de engelli kimlikler alt sorgusu 2 ve NULL döndürüyor. "
        "Kimlikleri 1, 2, 3 olan kullanıcılar için WHERE id NOT IN (SELECT id FROM "
        "blocked) kaç satır bırakır? Yalnız sayı.",
        "0",
    ),
    (
        "sql-05",
        "PostgreSQL sipariş listesinde created_at değerleri eşit olabiliyor. id "
        "benzersiz. En yeni kayıtlar önce gelecek şekilde deterministik sıralama "
        "hangisi? A) ORDER BY created_at DESC B) ORDER BY id C) ORDER BY created_at "
        "ASC, id D) ORDER BY created_at DESC, id DESC Yalnız seçenek harfi.",
        "D",
    ),
    (
        "api-01",
        "REST istemcisi If-None-Match ile GET gönderdi. ETag eşleşiyor, kaynak "
        "değişmedi. Başarılı önbellek doğrulamasında gövdesiz yanıtın HTTP kodu kaç? "
        "Yalnız sayı.",
        "304",
    ),
    (
        "api-02",
        "Bir REST kaynağı başarıyla silindi. Sunucu açıkça No Content dönecek. HTTP "
        "kodu kaç? Yalnız sayı.",
        "204",
    ),
    (
        "api-03",
        "Bir ödeme POST isteğinin yanıtı ağda kayboldu. Tekrar göndermek gerekiyor. "
        "Sunucu idempotency anahtarı destekliyor. Çift tahsilatı hangisi önler? A) "
        "Aynı gövde ve aynı anahtarla tekrar B) Yeni anahtar C) Zaman aşımını "
        "azaltmak D) Eşzamanlı iki yeni istek Yalnız seçenek harfi.",
        "A",
    ),
    (
        "api-04",
        "PUT isteğindeki If-Match eski sürümü gösteriyor. Sunucu koşul başarısız "
        "olduğu için güncellemeyi reddediyor. HTTP Precondition Failed kodu kaç? "
        "Yalnız sayı.",
        "412",
    ),
    (
        "api-05",
        "Hız limiti yanıtı Retry-After: 15 içeriyor. İstemci yanıtı aldıktan sonra "
        "belirtilen bekleme süresi en az kaç saniye? Yalnız sayı.",
        "15",
    ),
    (
        "git-01",
        "git add report.md yanlışlıkla çalıştı. Dosya daha önce izleniyordu. Çalışma "
        "kopyasını koruyup yalnız hazırlama alanından değişikliği çıkarmak için "
        "hangisi? A) git restore report.md B) git restore --staged report.md C) git "
        "clean -n D) git diff report.md Yalnız seçenek harfi.",
        "B",
    ),
    (
        "git-02",
        "Bir ekip arkadaşının paylaşılan main dalındaki tek ebeveynli abc1234 "
        "commit'ini geçmişi yeniden yazmadan yeni bir ters commit ile geri almak "
        "gerekiyor. git ile abc1234 arasındaki tek alt komutu yaz.",
        "revert",
    ),
    (
        "git-03",
        "Sürüm dalına başka bir dalın yalnız 8af421e commit'indeki değişikliği "
        "uygulamak gerekiyor. git ile 8af421e arasındaki tek alt komutu yaz.",
        "cherry-pick",
    ),
    (
        "git-04",
        "Bir dosya düzenlendi, git add yapıldı, sonra tekrar düzenlendi. Son git add "
        "anındaki içerikle HEAD arasındaki farkı hangisi gösterir? A) git diff B) "
        "git status C) git diff --cached D) git diff HEAD Yalnız seçenek harfi.",
        "C",
    ),
    (
        "git-05",
        "v1 iyi ve v2 bozuk. Aradaki doğrusal geçmişte ilk hatalı commit'i ikili "
        "aramayla bulacak Git alt komutunun adını tek kelime yaz.",
        "bisect",
    ),
    (
        "testing-01",
        "Ücretsiz kargo koşulu total >= 500 iken yanlışlıkla total > 500 yapıldı. "
        "Yalnız bu farkı yakalayacak tam sayı total değeri nedir? Yalnız sayı.",
        "500",
    ),
    (
        "testing-02",
        "pytest ile her biri bağımsız 3 dil ve 4 tarayıcı seçeneği iki ayrı "
        "parametrize dekoratörüyle çaprazlanıyor. Hiç atlama yok. Kaç test örneği "
        "çalışır? Yalnız sayı.",
        "12",
    ),
    (
        "testing-03",
        "billing.py içinde from clock import now var. billing.invoice fonksiyonu "
        "now() çağırıyor. Modüller yüklendikten sonra unittest.mock.patch ile hangi "
        "isim değiştirilmeli? A) time.now B) clock.now C) billing.invoice.now D) "
        "billing.now Yalnız seçenek harfi.",
        "D",
    ),
    (
        "testing-04",
        "Bir önbellek testi tek başına geçiyor, başka testin ardından bozuluyor. "
        "Neden aynı global sözlüğün paylaşılması. Hangi çözüm testleri sıradan "
        "bağımsız kılar? A) Her teste temiz sözlük sağlamak B) Testleri alfabetik "
        "sıralamak C) Uyku eklemek D) Yeniden denemek Yalnız seçenek harfi.",
        "A",
    ),
    (
        "testing-05",
        "Testte assert all(item.valid for item in items) kullanılıyor. Boş liste de "
        "hata olmalı ama test geçiyor. Hangi ifade isteneni sınar? A) any(item.valid "
        "for item in items) B) bool(items) and all(item.valid for item in items) C) "
        "not items or all(item.valid for item in items) D) len(items) >= 0 Yalnız "
        "seçenek harfi.",
        "B",
    ),
    (
        "concurrency-01",
        "İki işçi aynı 10 değerini okuyor. İkisi de kendi okuduğuna 1 ekleyip sonucu "
        "yazıyor. Başka yazım yok. Son sayaç kaç? Yalnız sayı.",
        "11",
    ),
    (
        "concurrency-02",
        "İşçi X önce A sonra B kilidini, Y önce B sonra A kilidini alıyor. İkinciyi "
        "alana kadar ilkini bırakmıyorlar. Döngüsel beklemeyi hangi değişiklik "
        "önler? A) İşçi sayısını artırmak B) Rastgele uyku C) İkisinde de A sonra B "
        "sırası D) Daha sık günlükleme Yalnız seçenek harfi.",
        "C",
    ),
    (
        "concurrency-03",
        "İstekleri sınırlayan Semaphore(3) var. Her görev bir izin alıp 2 saniye "
        "boyunca tutuyor. 8 görev aynı anda hazır. Ek masraf yok. Tümü en erken kaç "
        "saniyede biter? Yalnız sayı.",
        "6",
    ),
    (
        "concurrency-04",
        "asyncio olay döngüsünde bir async fonksiyon time.sleep(2) ile diğer işleri "
        "engelliyor. Yerine hangisi konmalı? A) asyncio.sleep(2) B) await "
        "time.sleep(2) C) while döngüsü D) await asyncio.sleep(2) Yalnız seçenek "
        "harfi.",
        "D",
    ),
    (
        "concurrency-05",
        "Tek tüketicili FIFO kuyruğunda başta 20 iş var. Her saniye 5 iş geliyor ve "
        "8 iş tamamlanıyor. 4 tam saniye sonra kaç iş kalır? Yalnız sayı.",
        "8",
    ),
    (
        "algorithms-01",
        "Bir serviste n farklı kullanıcı arasındaki tüm sırasız çiftler "
        "karşılaştırılıyor. Kendisiyle karşılaştırma yok. 10 kullanıcı için toplam "
        "kaç karşılaştırma yapılır? Yalnız sayı.",
        "45",
    ),
    (
        "algorithms-02",
        "Ağırlıksız bir bağımlılık grafiğinde en az kenar içeren yolu bulmak "
        "gerekiyor. Hangisi bunu garanti eder? A) BFS B) İlk bulunan DFS yolu C) "
        "Rastgele yürüyüş D) Alfabetik sıralama Yalnız seçenek harfi.",
        "A",
    ),
    (
        "algorithms-03",
        "Boş ve kapasitesi 2 olan LRU önbelleğinde sırasıyla A, B, A, C okunuyor. "
        "Iskalanan her anahtar ekleniyor. Son adımda hangi anahtar atılır? Tek harf.",
        "B",
    ),
    (
        "algorithms-04",
        "Sıralı bir dizide ilk kez hedefe eşit veya daha büyük olan elemanın "
        "indeksini arıyoruz. [1,3,3,3,7] ve hedef 3 için sıfır tabanlı indeks kaç? "
        "Yalnız sayı.",
        "1",
    ),
    (
        "algorithms-05",
        "Bir günlük dosyasının n satırında en büyük 10 değeri bulmak gerekiyor. Akış "
        "boyunca yalnız 10 değer tutulabilir. Hangisi uygundur? A) Tüm satırları "
        "sıralama B) Boyutu 10 ile sınırlı min-heap, taşınca en küçüğü çıkar C) İlk "
        "10 satır D) Son 10 satır Yalnız seçenek harfi.",
        "B",
    ),
    (
        "devops-01",
        "Docker komutu docker run --rm -p 8081:3000 web olarak verildi. Uygulama "
        "konteynerde 3000 portunu dinliyor. Ana makineden hangi porta bağlanılır? "
        "Yalnız sayı.",
        "8081",
    ),
    (
        "devops-02",
        "Kubernetes uygulaması başlangıçta ısınırken yeniden başlatılmadan Service "
        "trafiğinden çıkarılmalı. Hangi denetim başarısız olunca bu olur? A) "
        "livenessProbe B) cron C) readinessProbe D) postStart Yalnız seçenek harfi.",
        "C",
    ),
    (
        "devops-03",
        "CI grafiğinde lint 2 dk ve test 5 dk paralel başlıyor. build ikisini de "
        "bekleyip 3 dk sürüyor. deploy build sonrası 1 dk. Bekleme maliyeti yok. "
        "Toplam kaç dakika? Yalnız sayı.",
        "9",
    ),
    (
        "devops-04",
        "Bir Dockerfile'da kaynak dosyası her değiştiğinde npm ci yeniden çalışıyor. "
        "Tek paketli projede kurulum yalnız package.json ve package-lock.json "
        "gerektiriyor. Önbelleği hangi sıra korur? A) COPY . sonra npm ci B) npm ci "
        "sonra manifestler C) Her seferinde --no-cache D) Önce manifestleri kopyala, "
        "npm ci çalıştır, sonra kaynakları kopyala Yalnız seçenek harfi.",
        "D",
    ),
    (
        "devops-05",
        "Bir servis 99,9% kullanılabilirlik hedefliyor. 100000 isteğin kaç tanesi "
        "başarısız olursa tam sınırda kalır? Yalnız sayı.",
        "100",
    ),
    (
        "debugging-01",
        "Python logunda JSONDecodeError var. Gelen HTTP yanıtı 204 ve gövde boş. "
        "İstemci her yanıt için response.json() çağırıyor. Hangisi doğru düzeltme? "
        "A) Timeout artır B) 204 için ayrıştırmayı atla C) Her yanıtı yeniden iste "
        "D) Kodlamayı değiştir Yalnız seçenek harfi.",
        "B",
    ),
    (
        "debugging-02",
        "Ödeme kayıtlarında toplam 0.1 + 0.2 == 0.3 testi Python float ile geçmiyor. "
        "Kesin ondalık aritmetik için hangisi uygun? A) float('0.1') B) str(0.1 + "
        "0.2) C) Decimal('0.1') ve Decimal('0.2') D) int(0.1) Yalnız seçenek harfi.",
        "C",
    ),
    (
        "debugging-03",
        "Bir ağ geçidi önce 1 saniye sonra 2 saniye bekleyerek iki kez yeniden "
        "deniyor. İlk istek ve iki tekrar ayrı ayrı 3 saniyede zaman aşımına "
        "uğruyor. Toplam kaç saniye? Yalnız sayı.",
        "12",
    ),
    (
        "debugging-04",
        "Sayfalama 1 tabanlı. SQL LIMIT 25 ile 4. sayfa isteniyor. İlk üç sayfayı "
        "atlamak için OFFSET kaç olmalı? Yalnız sayı.",
        "75",
    ),
    (
        "debugging-05",
        "Bir logda GET /orders için önce 1 liste sorgusu sonra 30 siparişin her biri "
        "için 1 müşteri sorgusu görünüyor. Sipariş sayısından bağımsız tek sorguya "
        "hangi yaklaşım indirir? A) Daha uzun timeout B) Döngüde sorguları "
        "paralelleştirmek C) Satır başına ayrı bağlantı D) Liste sorgusunda "
        "müşteriyi JOIN ile almak Yalnız seçenek harfi.",
        "D",
    ),
)

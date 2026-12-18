# aios · Orbit

Orbit, aios için Türkçe ve İngilizce kullanılabilen tek sayfalık bir ürün demosudur. Three.js sahneyi çizer, Lenis kaydırmayı yumuşatır ve GSAP ScrollTrigger sahne geçişlerini sayfadaki konumla eşleştirir. Siteyi çalıştırmak için aios sunucusu gerekmez.

## Demoyu keşfedin

12 sahnede tek bir isteği izleyin. Sayfayı kaydırın veya sahne menüsünü kullanın. Üst çubuktan dili değiştirebilir ve animasyonları durdurabilirsiniz. Tarayıcı bu iki tercihi saklar. Sayfayı yenilediğinizde örnek görev sıfırlanır.

**Hızlı bakış** 54 saniyelik otomatik turu başlatır. Turu duraklatıp sürdürebilir veya sonlandırabilirsiniz. Tur sırasında gösterilen kararlar kendi görevinize kaydedilmez. **Kurulum** doğrudan son sahneye gider. Sağ ve sol oklar sahneler arasında geçiş yapar. Görev çubuğu plan, kod, test, denetim ve karar adımlarını izler. Sahneyi paylaşmak için adresi kopyalayın (örneğin `?lang=tr#plan` veya üretimde `en.html#merge`). Bağlantı görev durumunu taşımaz.

1. **01–04 · İstek ve modeller.** Karanlık mod isteğini planlayacak sağlayıcıyı seçin. ASK, DESIGN ve BUILD sekmelerinde aynı isteğin farklı aşamalarını inceleyin.
2. **05–06 · Plan ve izolasyon.** Tema, arayüz ve test görevlerini inceleyip planı onaylayın. Her görev için ayrılan Git çalışma ağacını görüntüleyin.
3. **07–08 · Kontrol ve denetim.** Testleri çalıştırın. Kontrast hatasını düzeltip tekrar deneyin ve bağımsız denetimi başlatın. Alternatif olarak **Aynı hata** ile ikinci başarısız denemede görevin insana devredilmesini ya da **Sağlayıcı hatası** ile devre kesiciyi deneyin. Devam etmek için yeni koşu başlatın.
4. **09–10 · AI Lab ve karar.** Görev türüne göre sonuçları karşılaştırın. İsterseniz yönlendirme önerisini inceleyip onaylayın. Kod farkını inceleyin ve örnek değişikliği birleştirin veya reddedin. Diğer sonucu görmek için demoyu yeniden başlatın.
5. **11–12 · Gizlilik ve kurulum.** Yerel veriler ile bulut sağlayıcılarına iletilebilen bilgileri inceleyin. Bir kurulum yolu seçin. Son sahnenin altında sık sorulan sorular bulunur.

Demo tarayıcıda çalışan bir simülasyondur. Model çağırmaz, test çalıştırmaz, Git deposuna veya yönlendirme politikasına yazmaz. AI Lab rakamları örnek verilerdir. Galeri, gerçek aios arayüzünü kontrollü örnek verilerle gösterir. Görseli seçerek büyütebilir, × veya Esc ile kapatabilirsiniz.

SSS bölümündeki yerel sayaçlar sahne ziyaretlerini, turları, kullanıcı kararlarını ve bağlantı ya da kopyalama tıklamalarını sayar. Kimlik oluşturmaz ve sunucuya veri göndermez. Sayfa yenilenince toplamlar silinir. Sayaçları kapatabilir, sıfırlayabilir veya JSON olarak indirebilirsiniz. Global Privacy Control veya Do Not Track etkinse sayım kapalıdır.

## Yerel kurulum

Node.js 24 ve npm ile depo kökünde şu komutları çalıştırın. Yalnızca Orbit klasörünü aldıysanız terminali bu klasörde açıp ilk satırı atlayın.

```bash
cd site
npm ci
npm run dev
```

Terminalde Vite'ın gösterdiği yerel adresi tarayıcıda açın. Varsayılan adres [localhost:5173](http://localhost:5173) olur.

## Üretim sürümü

Orbit klasöründe çalıştırın.

```bash
npm run build
npm run preview
```

Önizleme için terminaldeki bağlantıyı açın. Yayınlamak için `dist/` içeriğini statik bir web sunucusuna kopyalayın. Derleme göreli dosya yolları kullandığından siteyi bir alt dizinde de sunabilirsiniz.

### Yayın adresi ve denetim

Nihai alan adını ve varsa alt dizini belirledikten sonra örnek adresi gerçek adresle değiştirin.

```bash
ORBIT_SITE_URL=https://example.org/orbit/ npm run build
npm run preview
```

Bu derleme `tr.html`, `en.html`, Türkçe `index.html`, mutlak paylaşım bağlantıları, iki sosyal kart, `robots.txt` ve `sitemap.xml` üretir. Adres verilmezse bağlantılar göreli kalır ve site haritası üretilmez. Sunucu her dil dosyasını doğrudan sunmalıdır. Alt dizine yayınlıyorsanız alan adı kökündeki robots.txt içinde site haritasını belirtin.

Chrome yüklü bir makinede önizleme çalışırken ikinci terminalde Orbit klasöründen test edin. Vite başka bir port bildirdiyse değiştirin. Playwright Core yalnızca geliştirme araçları için gerekir.

```bash
export PLAYWRIGHT_ROOT="$(mktemp -d)"
npm install --prefix "$PLAYWRIGHT_ROOT" playwright-core@1.66.0
NODE_PATH="$PLAYWRIGHT_ROOT/node_modules" node scripts/verify.mjs http://localhost:4173/
```

Test iki dilde görev akışını, hata sonrası kurtarmayı, klavye geçişini, erişilebilir düğme adlarını, sanal saatle turu ve WebGL olmadığında alternatif görünümü sınar. Yayından önce gerçek iPhone Safari ve Android Chrome üzerinde kaydırmayı, ekran döndürmeyi, yakınlaştırmayı ve kopyalamayı kontrol edin. VoiceOver ve TalkBack ile gezinmeyi sınayın. Tarayıcı boyutu benzetimi bu kontrolleri kapsamaz. Canlı adreste iki dilin paylaşım kartlarını, JavaScript kapalıyken açıklamaları ve kurulum bağlantılarını doğrulayın.

### Ürün ekranlarını yeniden üretme

Bu işlem için tam depo, kurulu `ui` bağımlılıkları, Chrome ve yukarıdaki `PLAYWRIGHT_ROOT` gerekir. Orbit klasöründen çalıştırın. Betik, hazırlanan HTTP ve WebSocket yanıtlarıyla gerçek arayüzde her dil için altı görüntünün üzerine yazar. Yalnızca sistem sağlığı ekranları ortak görsel klasöründen alınır.

```bash
node scripts/capture.mjs
cp ../docs/images/settings.png ../docs/images/settings-tr.png public/img/
```

### Bağlam ölçümünü doğrulama

`03b7488` sürümünde iki yapay test deposunda ham dosya toplamı ve dilimlenmiş bağlam uzunluğu Python için 9.446 → 1.851, TypeScript için 4.138 → 1.435 karakterdi. Bu ölçümden gerçek projelerde token, süre veya maliyet düşüşü çıkarılamaz. Tam depo kökünden Python 3.12+ ve uv ile çalıştırın.

```bash
cd daemon
uv run python - <<'PY'
import runpy
from pathlib import Path
from tempfile import TemporaryDirectory

cases = runpy.run_path("tests/unit/test_context_slicer.py")
for lang, (make, allowed) in cases["_REPOS"].items():
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        repo = root / "repo"
        make(repo)
        result = cases["slice_repo"](
            repo, allowed_paths=[allowed], context_files=[], indexer=cases["_indexer"](root)
        )
        print(lang, result.raw_chars, result.estimated_chars)
PY
```

## Dosya ağacı

```text
orbit/
├── .gitignore          Git kapsamı dışında tutulan dosyalar
├── index.html          Sayfa içeriği ve bağlantılar
├── package.json        Bağımlılıklar ve npm komutları
├── package-lock.json   Sabitlenmiş bağımlılık sürümleri
├── README.md           Kurulum ve yayınlama
├── public/             Ürün ekranları, logolar, sosyal kartlar ve WebGL alternatifi
├── scripts/            Yayın, ekran yakalama ve tarayıcı denetimi
└── src/
    ├── copy.js         Türkçe ve İngilizce sahne metinleri
    ├── demo.js         Örnek görevin durumu, kararlar ve iki dilli kartlar
    ├── demo.css        Etkileşimli görev kartları ve grafikler
    ├── gallery.js      Ekran seçimi ve yakınlaştırma
    ├── gallery.css     Galeri ve görüntüleyici stilleri
    ├── main.js         Kaydırma, sahne eşleştirmesi ve kopyalama
    ├── metrics.js      Yerel sayaçlar
    ├── metrics.css     Sayaç görünümü
    ├── scene.js        Three.js kamerası, parçacıklar ve 3B nesneler
    └── style.css       Tipografi, cam kartlar ve mobil düzen
```

## aios kurulumu

Son sahnede **Kendi modellerim** veya **Modelsiz dene** seçeneğini kullanın. İkinci yol hazır yanıtlar ve geçici bir kullanıcı dizini kullanır. Bash veya Zsh ile kontrol ve sunucu adımlarını aynı terminalde çalıştırın.

Her iki yol da depoyu klonlama, sunucuyu kurma ve ikinci terminalde arayüzü başlatma adımlarını içerir. Orbit ve aios aynı anda çalışıyorsa her birinin terminalinde bildirilen portu kullanın. Ürünü kurmak için [Türkçe hızlı kurulum kılavuzunu](https://github.com/mvelinamli/personal-ai-engineering-os/blob/main/README.tr.md#hızlı-kurulum) izleyin.

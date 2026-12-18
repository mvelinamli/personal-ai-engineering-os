# aios — kişisel yapay zekâ mühendislik işletim sistemi

**Türkçe** | [English](README.md)

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg)
[![CI](https://github.com/mvelinamli/personal-ai-engineering-os/actions/workflows/ci.yml/badge.svg)](https://github.com/mvelinamli/personal-ai-engineering-os/actions)

**Yalıtılmış `git worktree` yürütmesi, çapraz aile doğrulaması ve kendini optimize eden yerel bir AI
Lab ile sıfır API maliyetli, çok sağlayıcılı yapay zekâ orkestrasyon motoru.**

Yalnızca Ana Ajan ile konuşursunuz; o işi böler, alt ajanları yalıtılmış git worktree'lerinde
çalıştırır, sonucu farklı bir model ailesiyle denetler ve size bir merge kartı sunar. İş kuyruğu,
worktree'ler, bütçeler ve devre kesiciler deterministik Python koduyla (0 token) yönetilir; LLM'ler
yalnızca kendi bağlam dilimini okuyup karar ya da kod üretir.

![Ana IDE görünümü](docs/images/ide-tr.png)
*Ana IDE görünümü: etkinlik çubuğu, dosya ağacı, açık dosya sekmesi, ajan paneli ve durum çubuğu.*

![Koşu sekmesi](docs/images/run-tr.png)
*Biten bir koşunun birleştirme onayı: hazırlanan diff, kapı sonucu ve Birleştir / Reddet eylemleri (ekran görüntüleri sağlayıcı CLI yerine betikli bir taklit kullanır, gerçek LLM yok).*

![Komut paleti](docs/images/palette-tr.png)
*Komut paleti (`Cmd+K` / `Ctrl+K`).*

![AI Lab](docs/images/lab-tr.png)
*AI Lab: üç tamamlanmış koşunun model başına istatistikleri ve koşu geçmişi; gölge A/B ve danışman sekmeleri.*

![Sistem Sağlığı](docs/images/settings-tr.png)
*Ayarlar / Sistem Sağlığı: ortam teşhisi ve sürücü durumu.*

> Arayüz varsayılan olarak İngilizcedir; Türkçe, Ayarlar'dan ya da Cmd/Ctrl+K ("Dil: Türkçe") ile seçilir.

## Neden aios?

- **Geçici Orchestrator-Worker-Verifier**: alt ajanlar kısa ömürlüdür, yalnızca kendi bağlam dilimini
  alır, raporunu verir ve ölür; her denetimi yeni bir ajan yapar, bağlam kartopu gibi büyümez.
- **Sıfır API maliyeti**: sürücüler resmi abonelik CLI'ları (`claude`, `codex`, `agy`) ve OpenAI
  uyumlu yerel sunuculardır (Ollama, llama.cpp, LM Studio, ...). API anahtarı ve token başına fatura yok.
- **Bulut denetiminden önce deterministik kapı**: ön kontrol, otomatik düzeltme, hızlı başarısız olan
  lint/tip/test kapısı, ardından deterministik log sıkıştırma (yerel model yalnızca ayrıştırıcıların
  okuyamadığı loglar için).
- **Çapraz aile doğrulaması**: sonucu farklı bir model ailesi, salt okunur kipte denetler.
- **Tek sohbet, sonra Build**: model seçicili (abonelikler ve yerel modeller), isteğe bağlı salt okunur
  proje erişimli tek sohbet paneli; sohbetten başlattığınız görevler, kabul ya da reddettiğiniz bir
  merge kartıyla biten, worktree ile yalıtılmış tam Build koşularıdır.
- **Yerleşik AI Lab**: yerel bir SQLite dosyasında (`~/.aios/lab.db`) telemetri, isteğe bağlı gölge A/B
  deneyleri, deterministik istatistik danışmanı ve yalnızca sizin onayladığınız diff olarak yazılan
  `routing_policy.yaml` değişiklikleri.

## Ne değildir

- Bir IDE ya da editör klonu değildir: arayüz IDE benzeri bir düzen kullanır ama dosyalar salt okunurdur; IDE'nizin yanında çalışır ve git depolarınız üzerinde iş yapar.
- SaaS değildir: API anahtarı ve barındırılan bir hizmet yoktur; her şey loopback üzerinde yerelde çalışır.

## Mimari

```mermaid
flowchart TD
    UI["UI (React) / Masaüstü kabuğu (Tauri)"] -->|REST + WebSocket, loopback| API["daemon api (FastAPI)"]
    API --> CORE["core (kontrol döngüsü, DAG, yönlendirici)"]
    API --> SESSION["session (ASK / DESIGN)"]
    API --> SYSTEM["system (doctor, init, bootstrap)"]
    CORE --> DRV["drivers (ProviderAdapter, ProviderPool, devre kesici)"]
    SESSION --> DRV
    CORE --> WS["workspace (git worktree'leri)"]
    CORE --> CTX["context (AST dilimleyici)"]
    DRV --> CLI["Sağlayıcı CLI'ları: claude, codex, agy"]
    DRV --> LOCAL["Yerel OpenAI uyumlu sunucu"]
```

Bağımlılıklar tek yönlüdür: `osutil/` ve `contracts/` en alt katmandır;
`contracts/ ◄ config, workspace, drivers, lab, context ◄ core ◄ api`; `session/` ve `system/`
`core/` ile kardeştir. `desktop/` orkestrasyon mantığı içermeyen ince bir kabuktur.
Ayrıntılar: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) ve [CONTRIBUTING.tr.md](CONTRIBUTING.tr.md).

## Önkoşullar

- git >= 2.30
- Python >= 3.12 ve [uv](https://docs.astral.sh/uv/)
- Node.js 20+ (UI, Vite 8 kullanır; Node 20.19+ ya da 22 LTS önerilir) ve npm
- Rust (stable) - **yalnızca** masaüstü uygulaması için
- En az bir sürücü: oturumu açık `claude`, `codex` veya `agy` (Antigravity) CLI'ı ya da Ollama gibi yerel
  bir OpenAI uyumlu sunucu

## Hızlı kurulum

```bash
# 0. Depoyu klonlayın
git clone https://github.com/mvelinamli/personal-ai-engineering-os.git
cd personal-ai-engineering-os

# 1. Daemon'u kurun ve ~/.aios yapılandırmasını üretin (var olan dosyaların üzerine yazılmaz)
cd daemon && uv sync
uv run aios bootstrap

# 2. Ortamı denetleyin (çıkış kodu 0 tamam, 1 uyarı, 2 engelleyici sorun)
uv run aios doctor

# 3. Daemon'u başlatın (daemon/ içinden)
uv run aios serve

# İkinci terminalde, depo kök dizininden:
cd ui && npm ci && npm run dev        # http://localhost:5173 adresini açın
```

Masaüstü uygulamasını (Tauri, macOS) tercih ederseniz daemon'u sizin yerinize başlatır ve durdurur:

```bash
# depo kök dizininden
cd ui && npm ci && cd ../desktop && npm ci
npx tauri dev                          # ya da: npx tauri build --debug --bundles app
```

`~/.aios/config.yaml` henüz yoksa daemon **kurulum modunda** açılır; UI'daki kurulum ekranı tek
tıkla bootstrap yapar. Şablonlardan elle başlamak da mümkündür:
[examples/config.example.yaml](examples/config.example.yaml) ve
[examples/routing_policy.example.yaml](examples/routing_policy.example.yaml).

Masaüstü uygulaması şu an macOS arm64 ve Linux x86_64, imzasızdır; yerel derleme yalnız debug,
sürüm paketleri CI'dan gelir; bkz. [ADR-003](docs/adr/003-tauri-ince-kabuk.md).

### İndirilen paketler (GitHub Releases)

Etiketli sürümler (`vX.Y.Z`) macOS arm64 (`.app.zip`, `.dmg`) ve Linux x86_64 (`.AppImage`, `.deb`)
paketlerini ekler. Paketler **imzasızdır** ve **daemon'u içermez**: uygulama daemon'u bir repo
klonundan başlatır; bu yüzden şunlar gerekir:

1. Bu deponun bir klonu ve [`uv`](https://docs.astral.sh/uv/).
2. `AIOS_DAEMON_DIR` değişkeninin `<klon>/daemon` yolunu göstermesi (derleme anında gömülen varsayılan
   yol CI runner'ınındır, sizin makinenizde yoktur):
   - macOS: `launchctl setenv AIOS_DAEMON_DIR "$HOME/src/aios/daemon"`, ardından uygulamayı yeniden
     açın (yeniden başlatma sonrası tekrarlayın ya da LaunchAgent kullanın).
   - Linux: `~/.profile` içine `export AIOS_DAEMON_DIR=$HOME/src/aios/daemon` (oturumu kapatıp açın)
     ya da `.desktop` dosyasında `Exec=env AIOS_DAEMON_DIR=... aios`.
3. Yalnız macOS: imzasız uygulamanın karantina bayrağını kaldırın,
   `xattr -dr com.apple.quarantine /Applications/aios.app`.

Gelecek iş: klon gerekmesin diye daemon'u pakete gömmek (bkz.
[ADR-003](docs/adr/003-tauri-ince-kabuk.md), 2026-12-18 eki).

### LLM olmadan deneme (mock sürücü)

CLI, abonelik ya da token gerekmez: [examples/config.mock.example.yaml](examples/config.mock.example.yaml)
sağlayıcıyı yerleşik `mock` sürücüyle tanımlar (hazır yanıtlar; süreç başlatmaz, ağa çıkmaz). Gerçek
`~/.aios` dizininize dokunmamak için geçici bir `HOME` kullanın:

```bash
cd daemon
export AIOS_TRY_HOME="$(mktemp -d)"
export UV_CACHE_DIR="$(uv cache dir)"              # uv önbelleği kalsın; HOME değişmek üzere
HOME="$AIOS_TRY_HOME" uv run aios bootstrap        # routing_policy.yaml yazar (ve gerçek sürücülü config)
cp ../examples/config.mock.example.yaml "$AIOS_TRY_HOME/.aios/config.yaml"
HOME="$AIOS_TRY_HOME" uv run aios doctor           # mock sağlayıcı hazır görünür
HOME="$AIOS_TRY_HOME" uv run aios serve            # 1. terminal (Ctrl+C ile durdurun)
curl http://127.0.0.1:7337/api/health              # 2. terminal: {"status":"ok","mode":"normal"}
```

`aios serve` için `--port` bayrağı yoktur; 7337 doluysa kopyalanan config'te `daemon.port` değerini
değiştirin. İşiniz bitince `$AIOS_TRY_HOME` dizinini silin. Mock sürücü yalnız daemon'u ve UI'ı denemek
içindir, gerçek iş için değildir.

İlk koşuyu tetikleyin (2. terminal, aynı `AIOS_TRY_HOME`; token izole dizinden okunur, yazdırılmaz):

```bash
git init -q -b main "$AIOS_TRY_HOME/sample" && (cd "$AIOS_TRY_HOME/sample" && echo "# demo" > README.md \
  && git add -A && git -c user.name=t -c user.email=t@t commit -qm init)
A="Authorization: Bearer $(cat "$AIOS_TRY_HOME/.aios/daemon.token")"; B=http://127.0.0.1:7337
curl -s -X POST $B/api/projects/init -H "$A" -H 'Content-Type: application/json' \
  -d "{\"project_path\":\"$AIOS_TRY_HOME/sample\"}"          # .aios/ dosyalarını yazar, projeyi kaydeder
PID=$(curl -s $B/api/projects -H "$A" | python3 -c 'import sys,json;print(json.load(sys.stdin)[0]["id"])')
RID=$(curl -s -X POST $B/api/runs -H "$A" -H 'Content-Type: application/json' \
  -d "{\"project_id\":\"$PID\",\"request\":\"README'ye bir satir ekle\"}" \
  | python3 -c 'import sys,json;print(json.load(sys.stdin)["run_id"])')
curl -s $B/api/runs/$RID/snapshot -H "$A"                      # son duruma gelene dek sorgulayın
```

Mock sürücü yalnız boş hazır yanıt döner; plan yapamaz, kod düzenleyemez: koşu bir saniye içinde
`"state":"ESCALATED"`, `"escalation_reason":"infra"` ile biter, görev ya da diff olmaz. Bu, tüm hattın
(kayıt, koşu başlatma, orkestratör, durum) LLM olmadan çalıştığını gösterir; kodu gerçekten değiştiren
koşu için gerçek bir CLI sürücüsü gerekir. Aynı akış `daemon/tests/e2e/test_e2e_onboarding.py` ile
test edilir. UI'da aynı adımlar "+ Proje" ve koşu kutusudur.

### Proje ekleme

```bash
cd daemon
uv run aios init /depo/yolu            # .aios/project.yaml ve .aios/context.md yazar
uv run aios init /depo/yolu --git      # depo değilse ayrıca `git init` yapar
```

`aios init` asla commit atmaz; `--overwrite` verilmedikçe var olan dosyaların üzerine yazmaz. Makine
tarafından okunur çıktı için `--json` ekleyin. Projeyi UI'dan da ekleyebilirsiniz: "+ Proje"ye tıklayıp
**Gözat…** ile klasörü dosya gezgini penceresinden seçin (yol yazmanız gerekmez; tasarım taslağını Build'e
aktarırken de aynı pencere kullanılır). Seçici yalnızca ev dizininizdeki klasörleri listeler, git depolarını
ve zaten eklenmiş projeleri işaretler; "Bunun yerine yol yaz" yedeği de durur.

Bir projeyi çalışma ortamından kaldırmak için sol menüde satırın üzerine gelip **×** düğmesine tıklayın
(ya da sağ tıklayıp "Çalışma ortamından kaldır"ı seçin). Bu yalnızca kaydı listeden siler: dosyalarınıza,
git geçmişinize ve koşu geçmişinize dokunulmaz; klasörü sonra yeniden ekleyebilirsiniz. Etkin koşusu olan
proje, koşular bitirilene ya da iptal edilene kadar kaldırılamaz.

## Yapılandırma

[examples/](examples/) altında yorumlu şablonları bulunan üç dosya:

| Dosya | Amaç | Şablon |
|-------|------|--------|
| `~/.aios/config.yaml` | sağlayıcılar, sürücüler, bütçeler, daemon portu | [config.example.yaml](examples/config.example.yaml) |
| `~/.aios/routing_policy.yaml` | hangi rolü hangi sağlayıcı/model üstlenir | [routing_policy.example.yaml](examples/routing_policy.example.yaml) |
| `<depo>/.aios/project.yaml` | projeye özel ayarlar (`aios init` yazar) | `aios init` üretir |

`aios bootstrap` ilk ikisini üretir ve var olan dosyaların üzerine yazmaz.

### Modellerinizi ve aboneliklerinizi bağlama

`config.yaml` dosyasını elle düzenlemeniz gerekmez. Uygulamada **Ayarlar > Sağlayıcılar > Bağlantılar**
bölümünü açın (ilk kurulum da bunu isteğe bağlı son adım olarak sunar). Kurulu CLI'ları (Claude Code,
Codex, Antigravity, Gemini API anahtarı) ve yerel sunucuları (`:11434` Ollama, `:1234` LM Studio,
`:8080` llama.cpp) arar, kopyalanabilir kurulum ve oturum açma komutlarını gösterir; **Bağla** seçimi
`~/.aios/providers.local.yaml` dosyasına yazar. Kendi `config.yaml` dosyanız asla yeniden yazılmaz (ad
çakışmasında onun girdileri kazanır), yorumlarınız ve elle düzenlemeleriniz korunur. Bağlantılar daemon
açılırken yüklenir; panel **yeniden başlatma gerekiyor** bandı gösterir (masaüstü uygulamada Yeniden
başlat düğmesi vardır). Yeni bir bağlantı, `routing_policy.yaml` içinde listelenene dek hiçbir rolde
kullanılmaz; panel yapıştırmaya hazır bir örnek verir. Tespit ve "Denetle" hiçbir model çağırmaz.

**Google hesapları: Antigravity CLI kullanın.** Gemini CLI, 2026-06-18'den beri kişisel Google
hesaplarına (ücretsiz, AI Pro, Ultra) hizmet vermiyor; yalnızca ücretli API anahtarıyla ya da Code
Assist Standard/Enterprise ile çalışır. Kişisel hesap için Antigravity CLI'ı kurup oturum açın:

```bash
curl -fsSL https://antigravity.google/cli/install.sh | bash
agy login            # ya da: agy login --no-browser
```

`google_antigravity_cli` sürücüsü yalnızca salt okunur rollerle (planlayıcı, denetçi, mimar, triage,
ASK/DESIGN) sınırlıdır; çünkü `agy`nin belgelenmiş katı bir salt okunur kipi yoktur: yalnız metin
çağrıları boş geçici dizinde, salt okunur çağrılar worktree'de çalışır ve worktree değişirse politika
ihlali olarak reddedilir; "her zaman onayla" bayrağı hiçbir zaman geçirilmez. Bayrakları ve çıktı
biçimleri agy 1.5.32 ile sınandı; `agy` stdin'i yok sayar, bu yüzden istem `-p` argümanı olarak geçirilir
(yerel süreç listesinde (`ps`) diğer kullanıcılara görünür; `agy` ile sır göndermeyin). Sınır 100 000 bayttır:
büyük istem gönderilmez ve yönlendirme sıradaki adaya geçer (devre açılmaz). Bkz.
[ADR-011](docs/adr/011-saglayici-baglama-antigravity.md).

**Varsayılan doğrulayıcılar.** `aios bootstrap` (ve ilk kurulum) `codex` ve `agy`yi tespit eder, doğrulayıcı /
mimar zincirlerini üretir: `verifier_full` = codex, antigravity (`pro`), claude (opus); `verifier_light` =
codex, antigravity (`flash`), claude (haiku); `architect_wide_context` = birincil claude (opus), yedek antigravity (`pro`) (mimar istemleri büyüktür).
Tek bir sağlayıcının düşmesi (kimlik, kota, açık devre) doğrulayıcısız bırakmaz. Gemini CLI (`google_cli`)
artık hiçbir yerde varsayılan değildir. `require_cross_family: true` ve claude işçilerle claude girdileri
süzülür (`core/agents.py` `verifier_exclusions`); etkin zincir codex sonra antigravity olur. Varsayılan
`false`'tur (claude son çare).

## Kullanım

- **Sohbet** (ajan paneli): mesaj kutusunun altındaki seçiciden herhangi bir modeli seçin; proje bağlı
  ve okuma açıkken model depoyu salt okunur okur (AST bağlamı, düzenleme yok). Model bir görev önerirse
  kartta "Görevi başlat" çıkar; kendi mesajlarınızı da görev olarak başlatabilirsiniz. "⋯" menüsünde
  Eleştiri, Build'e aktar ve Karar Defteri vardır. Eski Ask/Design oturumları listede "(eski)"
  etiketiyle görünür ve çalışmaya devam eder.
- **Build**: görevi tarif edin; planı inceleyip onaylayın; alt ajanlar yalıtılmış worktree'lerde
  çalışır; farklı bir model denetler; kabul ya da reddetmeniz için bir **merge kartı** gelir.
- Kısayollar: [Klavye kısayolları](#klavye-kısayolları) bölümüne bakın; `Cmd+Enter` ya da `Ctrl+Enter` her platformda gönderir.
- **AI Lab**: isteğe bağlı gölge A/B deneyleri ve deterministik istatistik danışmanı; politika
  değişiklikleri yalnız onayınızdan sonra yazılır.

## IDE benzeri düzen

Arayüz beş bölgeli bir IDE düzenidir (ADR-010):

- **Etkinlik çubuğu** (sol kenar): Gezgin, Ara, Değişiklikler, Koşular, AI Lab ve Ayarlar. Her biri sol
  paneldeki listeyi değiştirir.
- **Sol panel**: projeler ve tembel dosya ağacı, arama, koşuya göre değişiklikler, koşular ve Lab/Ayarlar
  bölümleri. Dar pencerelerde (900-1200px) kaplama olarak açılır.
- **Editör sekmeleri** (orta): seçilen öğe sekme olarak açılır: koşu (Değişiklikler, Görev grafiği, AST
  dilimi ve Karar Defteri alt sekmeleriyle), birleştirme görünümü, proje özeti, salt okunur dosya ya da
  tasarım spec'i.
- **Alt panel** (`Olaylar` ve `Sorunlar`): etkin koşunun canlı olay akışı; kapı hataları, bulgular ve
  yükseltme nedenleri. Gömülü terminal bilerek yoktur.
- **Ajan paneli** (sağ, kalıcı): model seçicili tek sohbet, proje çipi, oturum seçici ve geçmiş (kip
  seçimi yok; Build koşuları Koşular görünümünden ya da görev kartından açılır). Ekran ya da proje
  değişince oturumu, mesajları ve yazılmakta olan metni korur. Etkin sekme yalnızca bağlam olarak
  *önerilir* (kesikli çip); token tasarrufu için kendiliğinden eklenmez.
- **Durum çubuğu**: daemon, etkin projenin dalı/temiz durumu ve kapı durumu.

**Salt okunur dosya görüntüleyici ve arama.** Gezgin projenin dosya ağacını gösterir ve dosyaları salt
okunur görüntüleyicide açar (tek tık = ön izleme sekmesi, çift tık = kalıcı sekme); Ara, proje genelinde
metin araması yapar (`git grep`; git deposu dışında saf Python yedeği) ve eşleşmeyi satırında açar.
Arayüzde dosya düzenleme yoktur. Daemon bunun için üç salt okunur uç sunar; kayıtlı proje kökleriyle
sınırlıdır, `.gitignore`'a uyar, symlink'leri ve gizli yolları reddeder:
`GET /api/projects/{id}/tree`, `/file` ve `/search` (bkz. ADR-010 D7).

![Proje araması](docs/images/search-tr.png)
*Ara paneli: proje genelinde sonuçlar; her biri kendi satırında açılır.*

### Klavye kısayolları

macOS'ta `Cmd`, Windows ve Linux'ta `Ctrl`. Palet dışındaki harf kısayolları bir metin alanında
yazarken yok sayılır.

| Kısayol | İşlev |
|---------|-------|
| `Cmd/Ctrl+K` | Komut paleti |
| `Cmd/Ctrl+P` | Dosyaya git (etkin projenin dosyalarında bulanık arama) |
| `Cmd/Ctrl+B` | Sol paneli aç/kapat |
| `Cmd/Ctrl+J` | Alt paneli aç/kapat |
| `Cmd/Ctrl+L` | Ajan panelini aç/kapat |
| `Cmd/Ctrl+N` | Yeni sohbet |
| `Cmd/Ctrl+I` | Etkin koşunun Değişiklikler alt sekmesini aç |
| `Shift+Cmd/Ctrl+E` | Gezgin |
| `Shift+Cmd/Ctrl+F` | Ara (arama kutusuna odaklanır) |
| `Shift+Cmd/Ctrl+G` | Değişiklikler |
| `F6` / `Shift+F6` | Bölgeler arası odak (ileri / geri) |
| `Cmd/Ctrl+Enter` | Ajan panelinde mesajı gönder |
| `Shift+Cmd/Ctrl+Enter` | Ajan panelindeki metni görev olarak gönder (Build koşusu başlatır; model turu yok) |

`Cmd/Ctrl+W` bilerek bağlı değildir (masaüstü uygulamasında pencereyi gizler); sekmeyi x düğmesiyle ya
da palet komutu "Sekmeyi kapat" ile kapatın. `Cmd/Ctrl+L` ve `Cmd/Ctrl+N` masaüstü uygulamasında çalışır;
tarayıcıda tarayıcının kendi kısayollarıyla çakışabilir, aynı işlemler paletten de yapılabilir.

## Güvenlik notları

- Daemon yalnızca **loopback**'e (`127.0.0.1`) bağlanır; izinli tarayıcı kökenleri açık bir listedir.
- Her istek, her açılışta yeniden üretilen ve `~/.aios/daemon.token` dosyasında (mod 0600) tutulan
  bir **bearer token** ister. Tarayıcı UI'ı onu `sessionStorage` içinde tutar (sekme kapanınca silinir).
- Sırlar loglanmaz. `~/.aios` altındaki dosyalar yalnız sahibine açık izinlerle oluşturulur.
- Alt ajanlar deponuzun dışındaki git worktree'lerinde (`~/.aios/worktrees/`) çalışır; Ask/Design
  oturumları salt okunurdur ve worktree açmaz.
- Gemini eklentileri ve MCP sunucuları, yapılandırmada adıyla yazmadıkça kapalıdır.

## Belgeler

- [Mimari](docs/ARCHITECTURE.md) ve [v0.2 planı](docs/plan-v0.2.md)
- ADR'ler: [001 kontrol döngüsü](docs/adr/001-token-optimize-kontrol-dongusu.md),
  [002 worktree](docs/adr/002-worktree-checkpoint-entegrasyon.md),
  [003 Tauri kabuğu](docs/adr/003-tauri-ince-kabuk.md),
  [004 AST dilimleyici](docs/adr/004-ast-baglam-dilimleyici.md),
  [005 DAG ve staging](docs/adr/005-dag-staging.md),
  [006 Google sürücüsü ve devre kesici](docs/adr/006-google-surucu-kalici-devre-kesici.md),
  [007 AI Lab](docs/adr/007-golge-ab-istatistik-lab-danismani.md),
  [008 Ask/Design oturumları](docs/adr/008-ask-design-oturumlari.md),
  [009 teşhis, init ve arayüz](docs/adr/009-sistem-teshis-init-arayuz.md),
  [010 IDE düzeni](docs/adr/010-ide-duzeni.md)
- [Katkı rehberi](CONTRIBUTING.tr.md)

## Sorumluluk reddi ve üçüncü taraf araçlar

aios bağımsız, açık kaynaklı bir orkestrasyon katmanıdır. Üçüncü taraf hiçbir yapay zekâ hizmetini
pakete dahil etmez, yeniden satmaz ya da atlatmaz. Kullanıcılar resmi CLI araçlarını kendi hesapları ve
kullanım koşulları altında, yerel açık ağırlıklı modellerle birlikte çalıştırır.

## Lisans

[MIT](LICENSE)

# ADR-003: Saf Tauri kabuğu (Faz 5)

- **Durum:** Kabul edildi (2026-12-13), sözleşme Dalga 0'da sabitlendi
- **Kapsam:** `desktop/` (Tauri v2, Rust), `ui/src/desktop/`, `ui/src/notify/`,
  `ui/src/components/DaemonBanner.tsx`, daemon `/ws/events`

## Bağlam
ARCHITECTURE.md §2/§11: masaüstü uygulaması bir pencere, sistem tepsisi ve OS bildirimleri sunar;
pencere kapansa da görev arka planda biter ve bildirim gelir. Rust katmanında **sıfır iş mantığı**
vardır: orkestrasyon, Git, ajan, koşu/proje bilgisi Rust'a girmez. UI daemon ile doğrudan
`127.0.0.1:7337` HTTP + WebSocket üzerinden konuşur; Rust yalnız pencere, tepsi, bildirim eklentisi
kaydı ve daemon sürecinin başlatılması/durdurulmasını yapar.

## Kararlar

### 1. Kapsam ve varsayılanlar
- Yalnız macOS arm64, imzasız (**ADR-014 ile Windows eklendi**; Unix davranışı değişmedi, Windows süreç/dosya farkları ADR-014'te); yalnız `--debug` derleme (`tauri build --debug --bundles app`).
  Release derlemesi yapılmaz. Tek `target/` (`desktop/src-tauri/target`), her kapıdan sonra
  `cargo clean`.
- Tauri araçları proje içine kurulur: `desktop/package.json` → `@tauri-apps/cli` (exact pin).
  `cargo install` kullanılmaz.
- Sürümler (exact pin): `tauri =2.13.1` (`tray-icon`), `tauri-build =2.8.1`,
  `tauri-plugin-notification =2.8.1`, `tauri-plugin-single-instance =2.5.5`,
  `@tauri-apps/cli 2.13.1`, `@tauri-apps/api 2.13.0`, `@tauri-apps/plugin-notification 2.8.1`.
  Rust bağımlılıkları ayrıca yalnız `serde`, `serde_json`, `libc`. **HTTP crate'i yok**: health
  yoklaması `std::net::TcpStream` ile elle yazılmış `GET /api/health` isteğidir.
- Pencereyi kapatmak **gizler**; uygulama tepside kalır. Tek örnek çalışır
  (`tauri-plugin-single-instance`; ikinci açılış mevcut pencereyi öne getirir).
- Otomatik başlatma (login item) yok. Tek sağlayıcı (Claude); cross-family ertelendi.
- Daemon paketlenmez; repodan `uv` ile çalışır.
- Daemon düşerse **otomatik yeniden başlatma yok**; banner "Yeniden başlat" gösterir.
- Daemon günlükleri `~/.aios/logs/daemon.out.log` ve `daemon.err.log` (0600), 10 MB'ta `.1`'e
  döndürülür (açılışta).

### 2. Rust komutları (`invoke`)
Komutlar `build.rs` içindeki `AppManifest::commands` ile listelenir; her biri bir izin
(`allow-<komut>`) ister ve **yalnız `main` penceresine** açılır (`capabilities/default.json`).

| Komut | Dönüş | Not |
|---|---|---|
| `daemon_status` | `DaemonStatus` | anlık durum |
| `daemon_token` | `Result<String, String>` | yalnız health yanıt verdiyse token dosyasını okur; **önbelleğe alınmaz** |
| `restart_daemon` | `Result<(), String>` | uygulamanın başlattığı ya da düşmüş (`failed`/`stopped`) daemon için. `external` iken: health **yanıt veriyorsa** `Err` (dış daemon'a dokunulmaz); **yanıt vermiyorsa** izinli (izleyici susturulur, açılış yeniden yoklar, gerekirse yeni daemon başlatır). Her iki durumda da dış sürece **hiçbir sinyal gönderilmez**. Uygulama kapanıyorsa ya da başlatma sürüyorsa `Err`. |
| `ack_quit_request` | `()` | argüman `{ id: u64 }`. Webview `aios://quit-requested`'i (kimliği `id`) aldı; bu istek artık kendiliğinden çıkmaz. Güncel istek dışındaki kimlikle gelen ack yok sayılır (§6) |
| `confirm_quit` | `()` | uygulamanın başlattığı daemon'u durdurur ve çıkar |

```text
DaemonStatus {
  state: "starting" | "ready" | "external" | "failed" | "stopped",
  base_url: String,          // "http://127.0.0.1:7337"
  message: Option<String>,   // insan okunur ayrıntı (hata nedeni vb.)
}
```
- `starting`: uygulama daemon'u başlattı, health henüz yanıt vermedi.
- `ready`: uygulamanın başlattığı daemon health'e yanıt veriyor.
- `external`: açılışta health zaten yanıt veriyordu; uygulama bu daemon'a **bağlanır ve ona
  dokunmaz** (durdurmaz, yeniden başlatmaz).
- `failed`: başlatılamadı ya da düştü. `stopped`: uygulamanın başlattığı daemon durduruldu.

Bloklayabilen komutlar (`daemon_token`, `restart_daemon`, `confirm_quit`) `async`tır; Tauri
senkron komutları ana iş parçacığında koşturur ve pencereyi dondururdu.

### 3. Rust olayları
- `aios://daemon-status` — yük `DaemonStatus`; her durum değişiminde.
- `aios://quit-requested` — yük `{ "id": u64 }` (Rust'ta her istekte artan kimlik); tepsi "Çık"
  ya da Cmd+Q sonrası. Webview alır almaz `ack_quit_request({ id })` çağırmalıdır (§6). Yük yoksa
  ya da `id` sayı değilse webview `id = 0` gönderir (`bridge.ts::quitRequestId`). Rust kimlikleri
  1'den başladığından `id = 0` hiçbir isteği eşlemez: ack etkisizdir ve 10 sn sonra yedek çıkış
  (`quit_now`) çalışır. Rust her zaman `{ id }` gönderdiği için pratikte bu yola düşülmez.

### 4. Ortam değişkenleri (geliştirme ve test)
- `AIOS_DAEMON_CMD`: başlatma komutunu **tümüyle** değiştirir (`$SHELL -lc '<cmd>'`).
- `AIOS_TOKEN_PATH`: varsayılan `~/.aios/daemon.token`.
- `AIOS_DAEMON_DIR`: varsayılan, derleme anında gömülen `<repo>/daemon`
  (`concat!(env!("CARGO_MANIFEST_DIR"), "/../../daemon")`).
- Port sabit **7337** (ortamdan değişmez).

### 5. Süreç yönetimi (`daemon_boot.rs`)
1. Açılışta (arka plan iş parçacığı) `GET /api/health`. Yanıt veriyorsa → `external`.
2. Vermiyorsa `$SHELL -lc 'exec uv run --project <dir> python -m aios_daemon.api'`
   (`$SHELL` yoksa `/bin/zsh`) ile başlatılır: `pre_exec(setsid)` (yeni süreç grubu, pgid = pid),
   stdout ve stderr **ayrı** dosyalara (`daemon.out.log`, `daemon.err.log`, 0600, ekleme kipi),
   stdin `/dev/null`. Durum `starting`, health yanıt verince `ready`.
3. Çıkış kodu **3** = "aynı aios_home için daemon zaten çalışıyor" (`api/__main__.py`): bu durumda
   health yeniden denenir; yanıt gelirse `external`, gelmezse `failed`. Diğer erken çıkışlar →
   `failed` (mesajda çıkış kodu; ayrıntı `daemon.err.log`'da).
4. Çalışırken süreç ölürse → `failed` (yeniden başlatma yok; banner'dan `restart_daemon`).
   **External izleyici:** `external` durumunda arka plan iş parçacığı health'i **5 sn**'de bir
   (`EXTERNAL_POLL`) yoklar; art arda **2** yoklama kaçarsa `failed` + mesaj
   **"Dış daemon yanıt vermiyor"** yayınlanır (banner "Yeniden başlat" gösterir; §2 kuralıyla
   izinli). İzleyici yalnız health okur, dış sürece sinyal göndermez; kapanışta ya da
   `restart_daemon`'da nesil (`generation`) artırılarak susturulur.
5. Durdurma: `killpg(pgid, SIGTERM)`, **35 sn** bekle (daemon yürüyen merge'i 30 sn'ye kadar
   bekler, ARCHITECTURE.md §7), sonra `killpg(SIGKILL)`. Yalnız uygulamanın başlattığı süreç grubu
   durdurulur; `external` daemon'a hiçbir zaman sinyal gönderilmez.

### 6. Çıkış akışı
Tepsi "Çık" / Cmd+Q → Rust `ExitRequested`'i engeller, pencereyi gösterir ve
`aios://quit-requested` yayınlar → webview `QuitGuard` daemon'dan etkin koşuları sorar; varsa
"etkin koşular INTERRUPTED olacak" uyarısı gösterir → onaylanırsa `confirm_quit` → Rust uygulamanın
başlattığı daemon'u durdurur (yarım koşular daemon'un açılış reconcile'ında INTERRUPTED olur) ve
`app.exit(0)` çağırır. Etkin koşu bilgisi Rust'a hiç gelmez (iş mantığı webview + daemon'da).
Daemon erişilemiyorsa ya da token yoksa `QuitGuard` doğrudan `confirm_quit` çağırır. Durum
(`daemon_status`) + `listRuns` denetimi 4 sn ile sınırlıdır; aşılırsa doğrudan `confirm_quit`.
Daemon `external` ise uygulama onu durdurmaz: koşular sürer, uyarı gösterilmez, doğrudan çıkılır
("Daemon dışarıda çalıştığı için koşular sürmeye devam edecek.").
`confirm_quit` sürerken (≤35 sn) `QuitGuard` "Kapanıyor…" gösterir, düğmeler devre dışıdır.

**Ack kuralı (onay atlatılamaz):** `request_quit` her istek için artan bir kimlik (`u64`) ve zaman
kaydeder (`window::QuitState`) ve kimliği olay yükünde gönderir (`{ "id": n }`). `QuitGuard` olayı
alır almaz — denetimden ve meşgul kontrolünden önce — olaydaki kimlikle
`ack_quit_request({ id })` çağırır (`bridge.ts::ackQuitRequest(id)`).
- Ack yalnız **güncel** isteğin kimliğiyle eşleşirse sayılır; eski bir isteğe ait (gecikmiş) ack
  yok sayılır: yeni isteğin 10 sn yedeği eski ack ile susturulamaz.
- Ack **geldiyse** o istek **asla** kendiliğinden çıkmaz: kullanıcı uyarıyı okurken ya da
  "Vazgeç"e bastıktan sonra koşular zamanlayıcıyla kesilmez. Sonraki her "Çık" isteği yeniden
  webview'a sorulur (uyarı yeniden gösterilir). (Eski kural — yanıtsız istekten 10–120 sn sonra
  gelen ikinci "Çık" onaysız çıkar — "Vazgeç" sonrası onayı atlattığı için kaldırıldı.)
- Ack **10 sn** (`QUIT_ACK_TIMEOUT`) içinde gelmezse webview ölü/yüklenmemiş sayılır ve
  `quit_now` yapılır ("Çık" boşa düşmez; sahip olunan daemon yine temiz durdurulur).
- Ack'siz bekleyen istek varken gelen tekrar (çift tık) aynı istek sayılır: ilk zaman korunur,
  yeni zamanlayıcı kurulmaz (tıklamak çıkışı ertelemez).
- Karar saf fonksiyonlardadır (`on_quit_request` / `on_ack` / `on_fallback_check`, saat dışarıdan)
  ve birim testlidir.

**Çıkış kalıcıdır:** `quit_now` önce `QuitState::mark_quitting` (sonraki `ExitRequested`
engellenmez, yeni istekler yalnız pencereyi gösterir), sonra `DaemonManager::shutdown_owned`:
`shutting_down` bayrağı ve nesil artışıyla sonrasında hiçbir başlatma/yeniden başlatma yapılmaz
(`restart_daemon` → `Err("uygulama kapanıyor")`). Süren başlatma ya da durdurma (ör. bir
`restart_daemon`) varsa en çok `35 sn + 3 sn` beklenir; süre dolarsa durdurulmakta olan gruplara
**SIGKILL yedeği** gönderilir: süreç çıksa da yetim kalmaz.

**macOS notu (Dalga 2 duman testi):** tao `applicationShouldTerminate:`'ı uygulamaz; Tauri'nin
varsayılan menüsündeki "Quit" (`terminate:`) ve dış `quit` Apple olayı `ExitRequested`
üretmeden doğrudan `RunEvent::Exit` ile sonlandırır (ilk denemede daemon yetim kaldı). Bu yüzden:
(1) uygulama menüsü `window::app_menu` ile kurulur, Cmd+Q özel `app-quit` öğesine bağlıdır →
`request_quit` (onay akışı); (2) yine de `terminate:` gelirse (Dock "Çık", oturum kapatma, dış
`quit` olayı) `RunEvent::Exit`'te `shutdown_owned` çağrılır: onay sorulmaz ama daemon yetim
kalmaz; yarım koşular sonraki açılışta INTERRUPTED olur. Bu yolda da tam **35 sn** grace
(`STOP_GRACE`) korunur: daemon yürüyen merge'i 30 sn'ye kadar bekler; erken SIGKILL hedef repoda
yarım merge (`index.lock`) bırakabilirdi. `quit_now` zaten durdurduysa `RunEvent::Exit` hemen döner.

### 7. Bildirimler
Bildirimi **webview (TS)** atar, `@tauri-apps/plugin-notification` ile; Rust yalnız eklentiyi
kaydeder. Kaynak daemon'un küresel olay akışıdır (`/ws/events`, §8). Bildirim yalnız kullanıcıdan
bir şey beklenince ve iş bitince gelir:
- plan onayı (`plan.proposed`), merge onayı (`run.ready_to_merge`), ESCALATED
  (`run.escalation_needed`), COMPLETED (`run.completed`), INTERRUPTED/ABORTED (`run.interrupted`,
  `run.state_changed` → ABORTED).
Pencere gizliyken de webview yaşar; JS çalışmaya devam eder.

**Token değişiminde kaçan olaylar (INTERRUPTED):** yarım koşuların `run.interrupted` olayı daemon'un
açılış reconcile'ında, yeni token dosyası yazılmadan **önce** yazılır; her yeni token'da hello ile
bağlanan istemci bu olayı kaçırırdı. Bu yüzden `Notifier` uygulama oturumu boyunca tek bir
`EventsStream` tutar ve son görülen `seq_id`'yi (S) token değişiminde korur:
- Oturumdaki ilk bağlantı `after_seq`'siz (hello) açılır; geçmiş için bildirim yok.
- Token değişince (prop ya da WS taze token) önce yine `after_seq`'siz "yoklama" bağlantısı açılır
  ve hello'daki M okunur: M < S → runs.db değişmiş (ör. farklı `AIOS_HOME`), S = M ve bu soket
  canlı akış olarak sürer; M = S → kaçan yok; M > S → soket bırakılır, `after_seq=S` ile yeniden
  bağlanılır. Bu bağlantıda `seq_id <= M` olaylar **geçmiştir**: aynı (run_id, event_type) için
  tek bildirim, en fazla 5 bildirim (fazlası tek özet: "N koşu güncellendi")
  (`rules.ts::backlogSpecs`). Bütçe **catch-up oturumu** başınadır: token değişiminden canlıya
  geçişe kadar (kopuşlar ve sessizlik nedeniyle bölünen partiler dahil) toplam 5; bütün partiler
  aynı oturum kimliğiyle (`onBacklog(evs, session)`) gelir, `Notifier` bütçeyi (`BacklogBudget`:
  kullanılan hak + görülen anahtarlar) oturum değişene kadar paylaşır. Bütçe bitince sonraki
  geçmiş partileri sessizdir. Yeni token değişimi yeni oturum (yeni bütçe) başlatır.
- Aynı token ile kopuşta `after_seq=S` ile devam edilir.

### 8. Daemon `/ws/events` (yeni uç)
`GET /ws/events?after_seq=N&token=T&types=a,b`
- `after_seq` **yoksa** ilk mesaj `{"type":"hello","last_seq":M}` (`StreamHello`); M o anki en
  büyük küresel `seq_id`; sonra yalnız yeni olaylar (`seq_id > M`) akar, geçmiş gönderilmez.
- `after_seq` **varsa** `seq_id > after_seq` geçmişi gönderilir, sonra canlı olaylar; hello yok.
- `types=a,b` verilirse yalnız bu `event_type`'lar; bilinmeyen tür → 1008.
- `/ws/runs` ile aynı kurallar: boşluk ya da tekrar yok, boşta `{"type":"ping","last_seq":N}`
  (`StreamPing`), kuyruk taşarsa 1013, daemon hazır değilse 1011.
- **Kimlik/Host/Origin reddi:** `LocalGuardMiddleware` accept'ten **önce** `websocket.close(1008)`
  gönderir; uvicorn bunu el sıkışmada **HTTP 403** olarak yanıtlar ve tarayıcı/WKWebView istemciye
  1008 değil **1006** bildirir (doğrulama betiğiyle görüldü). Yani istemci "1008 = yetki" dalına
  güvenemez. `EventsStream` yeniden bağlanma kuralları (`notify/eventsSocket.ts`):
  1. `open` (ya da mesaj) görmeden kapanan her bağlantıda `refreshToken()` (Tauri'de
     `TauriTokenProvider.refresh`, doğrulamalı) ile taze token istenir; token değiştiyse yeni
     token'la (yoklama kipinde, §7) bağlanılır.
  2. Açılmadan kapanan bağlantılar arasında **en az 1 sn** (`MIN_RETRY_MS`) ve üstel artan bekleme
     (0,5 → 15 sn tavan, alt sınır 1 sn) vardır — **token değişse de** (refresh'in her seferinde
     farklı token döndürmesi sınırsız hızlı döngü yaratamaz).
  3. Refresh kaynaklı token değişimleri ayrı sayılır: **60 sn içinde 5'ten fazla** değişim →
     sonraki deneme 60 sn sonra (`TOKEN_CHANGE_LIMIT` / `TOKEN_CHANGE_WINDOW_MS`). Sürekli değişen
     token ile ~4 bağlantı/dk (sahte saatle 10 dk'da ~41; düzeltme öncesi 3001+).
  4. Token değişmeden art arda 3 kez açılamazsa (`NO_OPEN_LIMIT`) 60 sn aralıklı denemeye geçilir.
     Dışarıdan yeni token gelince (`setToken`) açılamama ve üstel sayaçlar sıfırlanır (refresh
     kaynaklı değişim penceresi sıfırlanmaz).
  5. Açılamama sayacı yalnız sunucudan **ilk mesaj** (hello, olay ya da ping) gelince sıfırlanır;
     üstel bekleme ise ilk mesajdan en az 5 sn (`STABLE_MS`) sonra kapanan ("kararlı") sokette
     sıfırlanır. Açılıp mesajsız 1011/1013 ile kapanan ya da hello'dan hemen sonra kapanan soket
     beklemeyi sıfırlamaz (düzeltme öncesi dakikada ~121 bağlantı; şimdi ~8).
  6. **1012 (daemon yeniden başlıyor):** uvicorn kapanırken açık sokete 1012 gönderir. Açık soket
     1012 ile kapanırsa refresh + kısa bekleme (1 sn, `RESTART_RETRY_MS`) ile 15 deneme yapılır
     (`RESTART_GRACE_TRIES`): `external` daemon <10 sn'de yeni token ile dönerse durum `external`
     kalsa da App beklenmeden bağlanılır (refresh `onChange` ile App token'ını da günceller). Bu
     ödenek 60 sn'de en fazla bir kez verilir; aksi halde normal üstel bekleme (hello + 1012 döngüsü
     yapan sunucu sıcak döngü yaratamaz).
  Açılmış soket 1008/1000 ile kapanırsa (ör. bilinmeyen tür) akış durur ve yalnız yeni token ile
  uyanır. Taze token doğrulamasında 401 → sağlayıcı "doğrulanamadı"ya geçer (Risk 7) ve token null
  olur; akış kapanır. `TauriTokenProvider.refresh()` önbellekteki token'ı yalnız yeni token okunup
  doğrulanınca değiştirir: daemon geçici kapalıyken (okuma/ağ hatası) eski token korunur, koşu
  WS'leri token'sız bağlanmaz.
- Geçersiz `types` (bilinmeyen tür) accept'ten sonra 1008 ile kapatılır (istemci gerçekten 1008 görür).
- Geçersiz `after_seq` (negatif / sayı değil) FastAPI sorgu doğrulamasında accept'ten **önce**
  reddedilir: kimlik reddi gibi el sıkışmada **HTTP 403**, istemci **1006** görür (gerçek uvicorn
  ile doğrulandı; `TestClient` bunu 1008 olarak gösterir).
- Mesajlar `OSEvent` JSON'udur; `event_type` alanı olmayan mesajlar (hello/ping) olay değildir.

### 9. Güvenlik
- **CSP** (`tauri.conf.json` ve `ui/vite.config.ts` meta CSP, kesişim uygulanır — ikisi uyumlu
  tutulur): `connect-src 'self' ipc: http://ipc.localhost http://127.0.0.1:7337
  ws://127.0.0.1:7337` (+ `localhost:7337`). `ipc:` / `http://ipc.localhost` Tauri v2 invoke
  kanalıdır.
- **Origin:** Tauri v2 macOS'ta sayfa `tauri://localhost`'tan sunulur; WKWebView `fetch`/WS
  isteklerinde `Origin: tauri://localhost` gönderir. Bu değer daemon'un varsayılan
  `allowed_origins` listesindedir (`contracts/config.py::DEFAULT_ALLOWED_ORIGINS`; test
  `tests/api/test_security.py::test_tauri_origin_allowed`).
- **Bilinen risk 7 — sahte dinleyici:** 7337'yi daemon olmayan bir süreç dinleyebilir; health
  yanıtı (`{"status":"ok"}`) taklit edilebilir. Bu yüzden health "daemon çalışıyor" anlamına gelmez.
  UI token'ı aldıktan sonra **yetkili** bir uç (`GET /api/projects`) çağırır; 401 gelirse
  "doğrulanamadı" der ve token'ı bu sunucuya göndermeyi sürdürmez. Rust da yalnız health sonrası
  token okur; token önbelleğe alınmaz. Token dosyası 0600 ve `~/.aios` 0700 olduğundan başka
  kullanıcı token'ı okuyamaz; aynı kullanıcıdaki kötü niyetli süreç bu modelin kapsamı dışındadır.
  **Sınırlamalar (kabul edildi):** (a) doğrulama isteğinin kendisi token'ı `Authorization`
  başlığıyla sahte dinleyiciye **bir kez** iletir; dinleyici token'ı bu sırada ele geçirebilir.
  (b) Her isteğe 200 dönen kötü niyetli dinleyiciye karşı koruma **yoktur**: doğrulama yalnız
  "401 dönen yanlış sunucu"yu yakalar. Etki sınırlıdır: token her daemon açılışında yenilenir ve
  temiz kapanışta silinir; ele geçen token yalnız o daemon oturumu boyunca, yalnız 127.0.0.1'den
  geçerlidir (ve sahte dinleyici portu tuttuğu sürece gerçek daemon zaten 7337'yi bağlayamaz).
  (c) **Kapsam notu:** 127.0.0.1:7337 kullanıcıya özel değildir; aynı makinedeki **başka bir
  kullanıcı** portu önce bağlayabilir. Token dosyasını okuyamasa da (a)'daki yolla tek bir token'ı
  ele geçirebilir. Çok kullanıcılı makineler v0.x kapsamı dışındadır (çözüm adayı: Unix soketi ya da
  karşılıklı doğrulama).
- `external` daemon'a sinyal gönderilmez; yalnız uygulamanın kendi `setsid` süreç grubu öldürülür.
- **Capability (`capabilities/default.json`):** yalnız `main` penceresi, tam **10 izin**, başka
  hiçbir şey (`core:default` vb. yok):
  `core:event:allow-listen`, `core:event:allow-unlisten`,
  `notification:allow-is-permission-granted`, `notification:allow-request-permission`,
  `notification:allow-notify`, `allow-daemon-status`, `allow-daemon-token`,
  `allow-restart-daemon`, `allow-ack-quit-request`, `allow-confirm-quit`.
  Uygulama komutları `build.rs` `AppManifest::commands` ile listelendiği için listede olmayan bir
  komut webview'dan çağrılamaz.

### 10. Dosya sahipliği (Dalga 1)
- `desktop/src-tauri/src/daemon_boot.rs`: `boot`, `restart`, `shutdown_owned`, günlük döndürme,
  süreç izleme. Tipler, sabitler, `BootConfig::from_env`, `probe_health`, `token` hazırdır.
- `desktop/src-tauri/src/tray.rs`, `window.rs`: tepsi menüsü (Göster/Çık), kapat=gizle, Reopen,
  `request_quit`, `quit_now`.
- `ui/src/components/DaemonBanner.tsx`, `ui/src/notify/Notifier.tsx`,
  `ui/src/desktop/QuitGuard.tsx`, Tauri'de token'ın `daemonToken()` ile otomatik alınması.
- `daemon/src/aios_daemon/api/ws_events.py` (§8) ve `api/__main__.py` çıkış kodu 3.

## Spike sonucu (Dalga 0) — BAŞARILI, yedek plana gerek yok
`npx tauri build --debug --bundles app` ile üretilen `.app` (31 MiB), geçici AIOS_HOME ile elle
başlatılan daemon'a karşı (`AIOS_TOKEN_PATH` ile) çalıştırıldı. Geçici bir JS betiği sonuçları
geçici bir `spike_log` komutuyla stderr'e yazdı (ikisi de sonra silindi). Gözlenen:
- Sayfa origin'i `tauri://localhost`.
- `fetch("http://127.0.0.1:7337/api/health")` → 200 `{"status":"ok"}`: WKWebView'de
  mixed-content ya da CSP engeli **yok** (127.0.0.1 "potentially trustworthy" sayılır).
- `invoke("daemon_status")` çalıştı (izin `allow-daemon-status`, yalnız `main`).
- `invoke("daemon_token")` health sonrası dosyadan 43 karakterlik token'ı döndü.
- Yetkili uç: `GET /api/projects` doğru token → 200, yanlış token → 401 (risk 7 denetimi mümkün).
- `ws://127.0.0.1:7337/ws/runs/yok?token=…` açıldı, 4404 `unknown_run` ile kapandı (WS + Origin
  kabul edildi).
- **Negatif deneme:** daemon `allowed_origins` listesinden `tauri://localhost` çıkarılınca hem
  `fetch` (health dahil; CORS başlığı yok → "Load failed") hem WS (1006) başarısız oldu. Yani
  WKWebView gerçekten `Origin: tauri://localhost` gönderiyor ve daemon'un mevcut varsayılanı
  doğru; değişiklik gerekmedi. Not: health'in webview'dan okunabilmesi de CORS izni gerektirir.

Yedek plan (gerekmedi, kayıt için): engel çıksaydı Rust'ta yalnız ileten (iş mantığı olmayan)
bir köprü ya da `tauri-plugin-http` değerlendirilecekti; karar Ana Ajan'a bırakılacaktı.

## Sonuçlar
- Rust yüzeyi küçük ve denetlenebilir; iş kuralı değişikliği Rust'a dokunmaz.
- Tarayıcı erişimi aynen çalışır (`isTauri()` false → masaüstü bileşenleri hiçbir şey yapmaz).
- Daemon paketlenmediği için uygulama yalnız repo kurulu makinede çalışır (v0.3: sidecar).

## Ek (2026-12-18): yerel klasör seçici — `tauri-plugin-dialog`
- **Neden:** Uygulamanın kendi `FolderPicker` modali (daemon üzerinden dizin listeleme) kullanıcıya kötü
  geldi; masaüstünde macOS'un yerel `NSOpenPanel` penceresi ("Aç" düğmeli Finder penceresi) isteniyor.
  Eklenti yalnız kayıtlıdır (`lib.rs`: `.plugin(tauri_plugin_dialog::init())`); Rust'a iş mantığı eklenmedi.
- **Sürümler (tam sabit):** Rust `tauri-plugin-dialog =2.9.0`, UI `@tauri-apps/plugin-dialog 2.9.0`.
- **İzin:** `capabilities/default.json` içine yalnız `dialog:allow-open` (yalnız `main` penceresi);
  kaydetme/mesaj/onay izinleri verilmedi.
- **UI:** `ui/src/components/useFolderPicker.tsx` ortak kancası Tauri içinde (`isTauri()`) `open({ directory: true,
  multiple: false, defaultPath })` çağırır; iptal → değişiklik yok. Seçimden sonra `GET /api/fs/dirs` ile
  git/kayıt bilgisi alınır. Bilgi alınamazsa (ör. ev dizini dışı seçimde 400/403, ağ hatası) değer "bilinmiyor"
  (`null`) taşınır ve arayüz git satırını hiç göstermez; "git deposu değil" yalnız bilgi alındıysa yazılır.
  Asıl doğrulama proje ekleme API'sindedir. Yol yardımcıları (`pathUtils.ts`) Windows (`C:\...`) yollarını da tanır.
- **Tarayıcı yedeği:** Tauri dışında (`npm run dev`) ve yerel pencere açılamazsa eski `FolderPicker` modali
  açılır; davranışı değişmedi.
- **Platform:** Eklenti çapraz platformdur (Windows'ta Gezgin klasör seçicisi açılır); ancak masaüstü uygulaması
  bugün yalnız macOS için derlenmektedir.

## Ek (2026-12-18): CI sürüm paketleri — release derlemesi, Linux, indirilen paket sınırı
`.github/workflows/release.yml` `v*` etiketinde macOS arm64 (`.app` zip + `.dmg`) ve Linux x86_64
(`.AppImage` + `.deb`, ubuntu-22.04) paketlerini derleyip GitHub Release'e ekler. Windows girişi
matriste yorum satırıdır (ADR-014 sonrası açılır). Etiket `vX.Y.Z`, `tauri.conf.json`,
`desktop/package.json` ve `Cargo.toml` sürümleriyle eşleşmezse iş başarısız olur.

- **Karar — CI'da release derlemesi:** §1'deki "yalnız `--debug`" kuralı **yerel** geliştirme
  derlemesi (`npm run build:app`, değişmedi) için geçerli kalır. Dağıtılan paketler için
  `npm run build:release` (`tauri build`, `--bundles` CI'dan verilir) kullanılır. Gerekçe: debug
  derleme ~10x büyük ve yavaştır, kullanıcıya dağıtılacak ikili için uygun değildir; release
  derlemesi `cargo clean` disk kaygısını (yerel makine) ilgilendirmez, çünkü CI runner'ı atılır.
  Kod yolları aynıdır (Rust'ta `cfg(debug_assertions)` dalı yok).
- **Kapsam:** macOS arm64 + Linux x86_64 imzasız; macOS'ta Gatekeeper için kullanıcı
  `xattr -dr com.apple.quarantine` uygular (README).
- **Sınır (bilinen):** Daemon hâlâ paketlenmez ve `DEFAULT_DAEMON_DIR` derleme anında runner yoluna
  gömülür; indirilen pakette bu yol geçersizdir. Kullanıcı repoyu klonlayıp `uv` kurar ve
  `AIOS_DAEMON_DIR=<klon>/daemon` verir (§4). **Gelecek iş:** daemon'u (sidecar/gömülü) paketlemek.


# ADR-012: Birleşik sohbet paneli — model seçici, tek sohbet modu, sohbetten görev

- **Durum:** KABUL — uygulandı (2026-12-17; P1, P1-D/F, P2, P2-D/F, P3 tamam). K1–K6 varsayılanlarla açıldı; kullanıcı itiraz ederse ilgili karar güncellenir.
- **ADR-013 ile değişti (2026-12-18):** K2 (otomatik başlatma artık var), D4 "Görev olarak gönder" ve D5'teki ikincil eylem/kısayol (kalktı), D4 "onaysız koşu başlamaz" (model önerisi onaysız başlar), R6/D5 proje çipi ve `ask_tools` anahtarı (UI'dan kalktı). Ayrıntı: `docs/adr/013-otomatik-gorev-proje-bagi.md`.
- **Kapsam:** `contracts/session.py`, `contracts/models.py` (yeni), `session/` (yeni saf modüller `chat_prompt.py`, `task_proposal.py`;
  `service.py`), `api/routes_models.py` (yeni), `api/routes_sessions.py`, `api/session_wiring.py`, `api/app.py`,
  `config_templates/routing.yaml`, `test_import_rules.py`; `ui/src/screens/session/*`, `ui/src/layout/shellState.ts`,
  `ui/src/api/*`, `ui/src/i18n/*`, `ui/src/commands/registry.ts`.
- **Değiştirdiği kararlar:**
  - ADR-010 D3 "mod seçici (Ask/Design/Build) yazma alanında (K-03)" → **mod seçici kalkar**; yerine **model seçici** (D1, D2).
  - ADR-010 D10 K-07 (mod adlarının i18n'i) → UI'da mod adı gösterilmez; enum değerleri kodda kalır.
  - ADR-008 "oturum = ask **veya** design" → yeni oturumlar tek mod **`chat`** (D3). `ask`/`design` oturumları okunur ve
    sürdürülebilir; UI yeni ask/design oturumu açmaz.
  - ADR-008 D5 "model alanı serbest metin" → model kataloğundan seçim (D1).
- **Değiştirmediği:** ADR-001 kontrol döngüsü/token kuralları; ADR-005 DAG/staging; ADR-008 D5 **`workspace_write` hiçbir oturum
  çağrısında kullanılmaz** (görevler BUILD hattından yürür, D4); ADR-008 D6 gizli desen süzgeci; ADR-011 sürücü güvenlik kararları
  (Codex/Antigravity/Gemini/yerel yazma yok); `core/` ve `desktop/` kodu.

## Kullanıcı isteği (2026-12-17)

> Sağ panelde AI modelleri ile konuşabilmeliyim. Antigravity IDE'de olduğu gibi model seçebilmeli, sohbet edebilmeli ve görev
> verebilmeliyim; kısaca bir LLM ile ne yapabiliyorsam bu panelde aboneliklerimi veya yerel modellerimi kullanarak yapabilmeliyim.
> Ask | Design | Build gibi seçeneklere gerek olmamalı.

## Teknik isterler

| # | İster | Kabul ölçütü |
| - | ----- | ------------ |
| R1 | Model seçici | Yazma alanında tek tıkla açılan liste; yapılandırılmış **tüm** sağlayıcı×modeller (abonelik CLI'ları: Claude, Codex, Antigravity, Gemini; yerel: `local_http` üzerinden Ollama/LM Studio vb.) sağlayıcıya göre gruplu; arama; klavye ile gezinme; sağlık/devre durumu noktası; yetenek rozetleri ("projeyi okur", "akış"). |
| R2 | Yerel modeller canlı görünür | `local_http` sağlayıcısında sunucunun `/v1/models` listesi canlı okunur (zaman aşımı 2 sn, 60 sn önbellek); yapılandırmada takma adı olmayan ama sunucuda bulunan model de seçilebilir. Sunucu kapalıysa grup "çevrimdışı" görünür, panel bozulmaz. |
| R3 | Sohbet ortasında model değişir | Seçim değişince `PATCH /api/sessions/{id}/model`; geçmiş korunur; aile değişiminde mevcut defter sıkıştırması (ADR-008 D8) çalışır. Son seçilen model yeni sohbetin varsayılanıdır. |
| R4 | Mod yok | Ask/Design/Build seçici ve BUILD istek kutusu ajan panelinden kalkar. Tek yazma alanı: yaz, gönder. |
| R5 | Çok turlu sohbet | Her tur önceki konuşmayı bilir (D3: pencere + defter özeti). Akışlı yanıt, durdur, başarısız turu yeniden dene, mesajı kopyala; Markdown + kod bloğu (kopyala düğmeli). |
| R6 | Proje bağlamı otomatik | Etkin proje varsa sohbet ona bağlanır ve seçili sürücü destekliyorsa salt okunur dosya araçlarıyla repoyu okur (ADR-008 D6 süzgeçleri aynen). Yazma alanında "Proje: ad · okuma açık/kapalı" çipi; tıklayınca kapatılır (`ask_tools=false`). Proje yoksa nötr dizinde düz sohbet. |
| R7 | Görev verme | Kod değişikliği isteyen mesajda model bir **görev önerisi** üretir → sohbette "Görevi başlat" kartı. Kullanıcı ayrıca kendi herhangi bir mesajındaki "Görev olarak başlat" eylemini kullanabilir. Onay → mevcut BUILD hattı (`RunStarter`) koşuyu başlatır; kart koşu durumunu canlı gösterir ve koşu/birleştirme sekmesine bağlantı verir. Onaysız koşu başlamaz. |
| R8 | Ek eylemler | Eleştiri (çapraz aile) ve Promote, mod değil "⋯" menüsünde eylem olarak kalır. Oturum listesi, yeni sohbet (⌘N), yeniden adlandırma, silme korunur. |
| R9 | Uyumluluk | Eski `ask`/`design` oturumları listede görünür ve açılır; yazma alanı onlarda da çalışır (mevcut davranışla). Mevcut uçlar geriye uyumlu kalır. |
| R10 | Kalite | CLAUDE.md kalite kapıları yeşil; i18n en+tr eşliği; CSP (satır içi stil yok); yeni saf modüller `test_import_rules`'ta; UI test sayısı düşmez. |

## Kararlar

### D1 — Model kataloğu ucu: `GET /api/models`
Yeni `api/routes_models.py` (token + Origin + Host korumalı). Yanıt `ModelCatalog{providers: [ProviderModels]}`;
`ProviderModels{provider, driver, family, kind: "subscription"|"local", health: "ok"|"degraded"|"open"|"offline"|"unknown",
capabilities{read_project: bool, stream: bool, json_schema: bool}, models: [ModelOption], error?: str}`;
`ModelOption{alias, model_id, label, source: "config"|"discovered", default: bool}`.
- `kind`: `local_http` → `local`, diğer CLI sürücüleri → `subscription`.
- `health`: `ProviderPool` devre durumundan (mevcut `/api/providers/health` ile aynı kaynak).
- `read_project`: sürücü `supports_readonly_sandbox` **ve** `read_only` kipinde dosya aracı sunuyor mu (claude, codex, gemini,
  antigravity → evet; `local_http` → hayır: araç yok, yalnız AST dilimi bağlamı).
- `local_http` için `GET {base_url}/models` canlı keşif; enjekte edilen bir port (`LocalModelLister`) üzerinden, 2 sn zaman aşımı,
  60 sn bellek önbelleği; hata → `health="offline"`, `error`. Keşfedilen ama yapılandırmada olmayan modeller `source="discovered"`,
  `alias = model_id`.
- LLM çağrısı yok (0 token).

### D2 — Model seçimi doğrulaması
`SessionService._validate_model`: sağlayıcı `app_config.providers`'ta olmalı; model ya `models` takma adı **ya da** (yalnız
`local_http` için) katalogda `discovered` olarak görülmüş somut kimlik olmalı. Seçilen model sessizce başka aileye düşmez
(ADR-008 D5 aynen). Varsayılan: profil `chat_default` (tanımlı değilse kod içi `design_default` zinciri = claude sonnet).
UI son seçimi `localStorage`'da (`aios.chat.lastModel`) tutar ve yeni sohbette gönderir.

### D3 — Tek mod `chat`
`SessionMode = Literal["ask", "design", "chat"]`; `CreateSessionRequest.mode` varsayılanı `"chat"`; `CallKind`'e `"chat"`.
`chat` turu:
- **Geçmiş:** DESIGN'ın defter mekanizması yeniden kullanılır — son `SessionLimits.chat_window_turns` (varsayılan 12) tur tam
  metin + daha eskiler için `DecisionLedger` özeti (mevcut `ledger_compressor`, ADR-008 D8). Böylece eleştiri ve Promote chat
  oturumunda da çalışır.
- **Proje bağlı + `ask_tools=true` + sürücü `read_project`:** `read_only`, `workdir` = proje kökü, gizli desen deny kuralları,
  AST dilimi bağlamı (ADR-008 D6 akışı `ask_runner` üzerinden). Aksi: `text_only`, `workdir` = `~/.aios/drafts/<id>/`.
- **Sistem istemi:** saf `session/chat_prompt.py` üretir (genel asistan rolü + proje varsa salt okunur olduğu bilgisi + D4 görev
  bloğu protokolü). `workspace_write` hiçbir koşulda kullanılmaz (`ALLOWED_MODES` değişmez).

### D4 — Sohbetten görev (BUILD hattı)
- **Öneri protokolü:** sistem istemi, kullanıcı kod/dosya değişikliği istediğinde yanıtın sonuna tek bir
  ` ````aios-task ` çitli blok (4 backtick dış çit, P1-F F1) (ilk satır başlık, sonrası görev tanımı; ≤ 20 000 karakter) koymasını söyler. Saf
  `session/task_proposal.py` bloğu deterministik ayrıştırır (yoksa/bozuksa öneri yok; LLM'siz). Bulunursa turun sonunda kalıcı
  `task_proposed` olayı (`TaskProposal{proposal_id, turn_id, title, request}`) yayılır; blok yanıt metninde kalır, UI onu kart
  olarak çizer.
- **Elle görev:** kullanıcı kendi mesajında "Görev olarak başlat" der → aynı uç, `request` = mesaj metni (+ varsa defter spec'i).
- **Görev olarak gönder (P2-F):** yazma alanındaki metin, model turu açılmadan (0 token) doğrudan
  `POST /api/sessions/{id}/tasks {request: metin}` ile görev olur; yeni sohbette önce oturum açılır.
  Mod değil, tek seferlik eylem (bkz. D5).
- **Uç:** `POST /api/sessions/{id}/tasks` `StartTaskRequest{proposal_id? , turn_id?, request?}` → oturumun `project_id`'si zorunlu
  (yoksa 409 `project_required`); `RunStarter` portu (ADR-008 D12) ile `start_run`; yanıt `{run_id}`; kalıcı `task_started`
  olayı (`{proposal_id?, run_id, title}`). `Session.task_run_ids` listesi tutulur. Aynı öneri iki kez başlatılamaz (409).
- **Koşu durumu:** UI kartı koşunun durumunu mevcut `/ws/events` akışından okur; daemon'da yeni koşu olayı yok.
- Gerekçe: tek güvenli yazma yolu BUILD hattı (worktree `~/.aios/worktrees/`, kapılar, çapraz denetim, birleştirme ekranı).
  Doğrudan sohbet içi yazma yalnız claude'da mümkün olurdu ve ADR-008/011 güvenlik kararlarını bozardı (bkz. K1).

### D5 — Arayüz
- `ModeSelector`, `BuildRequestPanel` ve kabuk durumundaki `mode` (yalnız ajan paneli için kullanıldığı ölçüde) kaldırılır;
  BUILD ekranı ve koşular etkinlik çubuğundan erişilebilir kalır.
- `ModelPicker` (yeni): yazma alanının alt satırında, `aria-haspopup="listbox"` düğme + açılır liste (arama kutusu, gruplar,
  sağlık noktası, rozetler, ↑/↓/Enter/Esc). Sohbet yokken seçim yeni oturumun modelidir; sohbet varken `PATCH model`.
- `NewSessionForm` sadeleşir: ⌘N doğrudan yeni `chat` oturumu açar (etkin proje + son model); ayrı form yok.
- `TaskCard` (yeni): öneri → "Görevi başlat" / "Yoksay"; başlatılınca koşu durumu + "Koşuyu aç".
- Mesaj eylemleri: kopyala, (kullanıcı mesajında) "Görev olarak başlat", başarısız turda "Yeniden dene".
- Yazma alanında gönder düğmesinin yanında ikincil eylem **"Görev olarak gönder"** (Shift+Cmd/Ctrl+Enter;
  P2-F): proje yoksa devre dışı ve nedeni görünür; başarıda metin temizlenir ve görev kartı akışta belirir,
  hatada metin korunur (hata kodu → i18n).
- Eleştiri / Promote / Karar Defteri: sohbet başlığındaki "⋯" menüsünde.
- Tüm metinler i18n (en+tr); satır içi stil yok.

## Açık sorular (varsayılanla açıldı)
- **K1 — Doğrudan yazma:** Sohbet içinde modelin repoya doğrudan yazması (Antigravity/Claude Code gibi) yerine görevler BUILD
  hattından yürür. Gerekçe D4. Kullanıcı isterse ileride yalnız claude için ayrı worktree'li "ajan görevi" eklenebilir (yeni ADR).
- **K2 — Görev tespiti:** Model tabanlı öneri bloğu + elle başlatma; otomatik başlatma yok.
- **K3 — Eski oturumlar:** Silinmez/dönüştürülmez; listede küçük "ask"/"design" etiketiyle görünür.
- **K4 — Keşfedilen yerel modeller** yapılandırmaya yazılmaz (yalnız oturumda kullanılır); kalıcı eklemek Ayarlar > Bağlantılar'dan.
- **K5 — Pencere boyu** `chat_window_turns=12` (SessionLimits ile ayarlanır).
- **K6 — Varsayılan model** `chat_default` profili; yoksa claude sonnet.

## Uygulama planı (CLAUDE.md çalışma deseni)
- **P1 — daemon** (alt ajan, worktree): D1–D4 + testler + şema üretimi (`dump_event_schema`), `test_import_rules` güncellemesi.
- **P1-D — denetim** (taze alt ajan): P1 diff'i; bulgu → `FixPacket` ile taze düzeltici.
- **P2 — UI** (alt ajan, worktree; P1 birleştikten sonra): D5 + `gen:types` + testler.
- **P2-D — denetim** (taze alt ajan) → gerekirse `FixPacket`.
- **P3 — kapanış:** tüm kalite kapıları, README kısayol/özellik notu, bu ADR'nin durumu "KABUL — uygulandı".

## Uygulama durumu
- P1 (daemon, 2026-12-17): uygulandı — D1–D4 + R2/R3/R6/R7/R9 daemon tarafı, testler, şema üretimi
  (`dump_event_schema`: `TaskProposal`, `TaskStarted`), `test_import_rules` (`chat_prompt.py`,
  `task_proposal.py` saf). UI'da yalnız üretilen tipler + `SessionCommands.tsx` en küçük uyum
  (`chat` oturumu P2'ye dek DESIGN görünümünde açılır).
- P1-F (FixPacket, 2026-12-17): P1-D bulguları düzeltildi.
  - **F1:** `TASK_PROTOCOL` dış çit olarak 4 backtick (` ````aios-task ` … ` ```` `) ister; ayrıştırıcı
    3 ve 4+ backtick dış çiti kabul eder, kapanış CommonMark'a uygun (≥ açılış uzunluğu, bilgi
    dizgesiz). 3'lü dış çitte bilgi dizgeli iç açılış (` ```python `) izlenir; dengelenemeyen
    (kapanmamış) blok varsa öneri **yok** (önceki geçerli bloklar dahil). Doğrusal, saf.
  - **F2:** oturumda başlatılmakta olan görev varken `DELETE /api/sessions/{id}` → **409
    `task_starting`** (beklemez; başlatma bitince silme yeniden denenir).
  - **F3:** `Session.model_source: "config" | "discovered"` (varsayılan `config`; sessions.db **v4**
    göçü `ALTER TABLE … ADD COLUMN model_source … DEFAULT 'config'`, eski satırlar `config`).
    Oluşturma ve model değişiminde doğrulamanın sonucu yazılır. Tur başında yalnız `discovered`
    kaynaklı ve yapılandırmada olmayan kimlik havuza yeniden kaydedilir; yapılandırmadan kaldırılan
    takma ad ham kimlik olarak gönderilmez → havuz reddeder, tur `turn_failed`.
  - **F4:** chat isteminde defterin kapsamadığı tamamlanmış kullanıcı turu pencereden/bütçeden
    düşerse `session.limit_warning` `{code: "context_truncated", dropped_turns, window_turns}`.
  - **F5:** `ProviderAdapter.auth_headers()` (yalnız `local_http` dolu) → `ProviderPool.auth_headers`
    → katalog keşfi bunu yalnız yapılandırmadaki `base_url`'ye gönderir; anahtar günlüğe/yanıta girmez.
    (Not: `drivers/registry.py` bugün `api_key` geçirmiyor; kaynak eklendiğinde ikisi birlikte alır.)
  - **N1:** `StartTaskRequest.request` şemada uzunluk sınırı taşımaz; 20 000 karakter aşımı tek
    davranış: **413 `task_too_large`** (önceki 422 `validation_error` yerine). Yukarıdaki P1 notundaki
    hata tablosu buna göre okunmalıdır.
  - **N2:** keşfedilen model kimlikleri `GOOGLE_MODEL_ID_RE` (≤ 200 karakter) ile süzülür;
    geçersizler katalogdan ve `is_discovered`'dan atılır.
  - **N3:** `capabilities.stream` sürücünün gerçek delta davranışını yansıtır (`contracts/models.streams_text`):
    claude, `local_http` → true; gemini yalnız `parser_mode="stream_json"` iken true; codex (`--json`
    tam öğe, ADR-008 U9) ve antigravity → false.
- P2 (UI, 2026-12-17): uygulandı — D5 ve R1, R3–R9 UI tarafı. `ModeSelector`, `BuildRequestPanel`,
  `NewSessionForm` ve kabuk durumundaki `mode` kaldırıldı (BUILD ekranı/koşular etkinlik çubuğundan);
  ⌘N / "+ Yeni sohbet" formsuz `chat` sohbeti açar (etkin proje + `aios.chat.lastModel`). Composer alt
  satırında `ModelPicker` (arama, abonelik/yerel başlıkları altında sağlayıcı grupları, sağlık noktası,
  "projeyi okur"/"akış" rozetleri, çevrimdışı grup + hata, ↑/↓/Enter/Esc, dış tık); sohbet varken
  `PATCH /model` (hata → görünür uyarı, seçim geri alınır). Proje çipi (`ask_tools` PATCH) + Claude dışı
  ailede gizli dosya uyarısı; `TaskCard` (Görevi başlat / Yoksay, canlı koşu durumu, "Koşuyu aç", hata
  kodu → i18n); mesaj eylemleri (kopyala, "Görev olarak başlat", başarısız turda "Yeniden dene");
  bağımlılıksız küçük Markdown ayrıştırıcı (`ui/src/lib/markdown.ts`, kod bloğu kopyalama); "⋯" menüsü
  (Eleştiri / Promote / Karar Defteri / arşivle / sil); `context_truncated` ince bilgi satırı; eski
  ask/design oturumları listede "(eski)" etiketiyle açılır ve çalışır.

- P2-F (FixPacket, 2026-12-17): P2-D bulguları düzeltildi.
  - **M1 (Markdown ReDoS):** `ui/src/lib/markdown.ts` satır içi ayrıştırma doğrusal tarayıcıya geçti
    (backtick koşusu tam uzunlukla açar, aynı uzunluktaki ilk koşu kapatır; `**`/`__`/`*`/`[..](..)` için
    artan konumlu önbellekli arama; derinlik ≤ 4). Başlık sonu, yatay çizgi ve çit bilgi dizgesi kodla
    doğrulanır; kalan desenler çapalı ve geri izlemesiz. 20 000 karakteri aşan satır düz metin
    paragrafıdır. Asistan turu tek kez ayrıştırılır (bloklar `Markdown`'a verilir). Süre sınırlı testler.
  - **M2 (Ana Ajan kararı, kullanıcı isteğine dayanarak — EKLE):** "Görev olarak gönder" (D4/D5 notları).
  - **m1:** yeni sohbetten taşınan metin/hata görünüme alınınca bırakılır (geri dönüşte yinelenmez); ilk
    başarılı gönderim hata notunu temizler.
  - **m2:** yeni sohbette seçim yoksa seçici katalogdaki `default` modeli gösterir ve aile ondan çözülür;
    aile bilinmiyorsa (katalog yok/yükleniyor) okuma açıkken gizli dosya uyarısı gösterilir (temkinli taraf).
  - **m3:** koşu durumu: görünüm başına tek `/ws/events` akışı (yeni koşu akışı yeniden açmaz, süzgeç
    güncellenir); anlık görüntü her bağlantının `hello`'sundan sonra alınır (yeniden bağlanmada izlenen
    koşular tazelenir; istek sürerken gelen olay bayat yanıtı geçersiz kılar). Anlık görüntü alınamazsa
    "bilinmiyor". Bu, P2 notundaki "ayrı boşluk koruması yok" maddesinin yerini alır.
  - **m4:** yanıt akarken model seçici (palet/ipucu dahil) açılmaz; "Modeli değiştir" komutu gizlenir.
  - **m5:** `DELETE` 409 `task_starting` → "Bir görev başlatılıyor; birkaç saniye sonra yeniden deneyin."
  - **m6 (Ana Ajan kararı, kullanıcı isteğine dayanarak — EKLE):** "⋯" menüsünde ve komut paletinde
    "Yeniden adlandır" (`ConfirmDialog` deseninde küçük iletişim kutusu, `PATCH /api/sessions/{id} {title}`
    ≤ 200; Enter kaydeder, Esc iptal; hata kutuda görünür; oturum listesi tazelenir).
  - **m7 (daemon):** `session/task_proposal.py` üst düzey sıradan (aios-task olmayan) çitlerin içini atlar
    (örnek bloktaki `aios-task` öneri değildir; kapanmamış sıradan çit kalanı kod yapar). UI aynı kuralı
    izler (girintili çit listeyi keser); parite testleri iki tarafta aynı sabit girdi listesiyle
    (`PARITY_CASES`).
  - **Nit'ler:** `ModelPicker` seçenek/grup kimlikleri sıra numarasıyla (çakışmasız); `SessionMenu` neden
    kimlikleri `useId`; menü eyleminden sonra odak tetik düğmesine döner; yeni sohbette gönderim sürerken
    yazma alanı salt okunur.

### P2 notları (ADR'den dar sapmalar)
- **Tembel sohbet oluşturma:** "Yeni sohbet" boş composer gösterir; oturum ilk mesajda
  `POST /api/sessions {mode: "chat"}` ile oluşur (boş oturum birikmez). Başlık, ilk mesajın ilk satırından
  (≤ 60 karakter) UI'da verilir; daemon otomatik başlık üretmez.
- **Seçici:** yalnız `offline` sağlayıcının modelleri seçilemez; `open`/`degraded` seçilebilir (noktada
  gösterilir). Gizli dosya uyarısı, okuma açıkken Anthropic dışındaki **her** ailede gösterilir.
- **Promote (chat):** menüde/komut paletinde yalnız Karar Defteri varken etkindir (aksi daemon 422);
  devre dışı öğe nedenini gösterir.
- **"Yoksay"** yalnız UI'dadır (`aios.chat.dismissedTasks`, localStorage); daemon'a yazılmaz.
- **Koşu durumu:** kart, `GET /api/runs/{id}` anlık görüntüsü + `/ws/events` `run.state_changed`
  ile güncellenir; anlık görüntü ile WS `hello` arasındaki dar aralıkta kaçan olay bir sonraki geçişte
  düzelir (ayrı boşluk koruması yok).
- `openSession` artık bekleyen proje silme isteğini temizlemez (BUILD görünümünden ayrılma koruması
  yalnız `view === "workspace"` iken çalışır).

### P1 notları (ADR ile kod tabanı arasındaki dar kararlar)
- **Olay adları:** mevcut `session.*` ön ekiyle `session.task_proposed` / `session.task_started` (kalıcı,
  `seq`'li). `task_started` yükü D4'tekinden geniş: `{proposal_id, turn_id?, source: "model"|"manual",
  run_id, project_id, title}`. Elle başlatılan görev de bir `proposal_id` alır (tek tablo `session_tasks`).
- **`StartTaskRequest`:** `proposal_id`, `turn_id`, `request` alanlarından **tam olarak biri** (aksi 422
  `invalid_task_request`). `turn_id` yalnız kullanıcı turu (422 `not_user_turn`); aynı tur iki kez
  görev olamaz (409). `request` 20 000 karakteri aşarsa 413 `task_too_large` (P1-F N1). Yanıt 201
  `{run_id, proposal_id, title}`. RunStarter hatası 502
  `build_start_failed` (ayrıntı iletisi sızdırılmaz); başlatıcı yoksa 503 `tasks_unavailable`.
- **Öneri yalnız proje bağlı chat'te:** görev projesiz başlatılamadığı (409) için `aios-task` protokolü
  sistem istemine yalnız proje bağlıyken eklenir ve öneri yalnız orada ayrıştırılır. `ask` oturumu da
  projeye bağlı olduğundan elle görev ucu onda da çalışır; `design` (projesiz) 409 döner.
- **Sıkıştırma tetiği (chat):** DESIGN'ın "her N turda" tetiği yerine, defterin kapsamadığı kullanıcı
  turu sayısı `chat_window_turns`'ü **aştığında** (bir tur pencereden düşecekken; token tasarrufu).
  Aile değişiminde de aynı kural geçerlidir: yeni model pencereyi tam metin gördüğü için ayrıca
  sıkıştırılmaz (R3'teki "aile değişiminde sıkıştırma" yalnız pencere taşmışsa çalışır).
- **Bütçe:** chat geçmiş bütçesi mevcut `design_prompt_chars`; depo dilimi bütçeye sayılmaz (kendi sınırı
  `ask_context_chars`). Yeni ayar yalnız `SessionLimits.chat_window_turns=12`.
- **Okuma kipi (D3):** proje + `ask_tools` + dosya araçlı sürücü (`claude/codex/gemini/antigravity`) →
  `read_only`, proje kökü, gizli deny kuralları, AST dilimi; proje + `ask_tools` + `local_http` → AST
  dilimi + `text_only` + taslak dizini; aksi `text_only` + taslak dizini. `ask_runner.run_ask` chat için
  genelleştirildi (`system_prompt`, `compose`, `file_tools` parametreleri).
- **Keşfedilen yerel modeller (D2):** `api/model_catalog.ModelCatalogService` süreç boyunca görülen
  kimlikleri hatırlar (`session/ports.ModelDiscovery`); oturum doğrulaması bunları kabul eder ve
  `ProviderPool.allow_runtime_model` ile takma ad = kimlik olarak havuza ekler (yalnız
  `openai_compatible_http`; yapılandırmaya yazılmaz, K4). Yeniden başlatmadan sonra mevcut oturumun
  keşfedilmiş modeli tur başında yeniden kaydedilir; yeni oturum/model değişimi için katalog önce
  okunmalıdır (`GET /api/models`), aksi 422 `unknown_model`.
- **Sağlık eşlemesi:** devre `closed` → `ok`, `half_open` → `degraded`, `open` → `open`; CLI ikilisi yok ya
  da yerel sunucu yanıtsız → `offline`; bağdaştırıcı yok → `unknown`. `stream`: bkz. P1-F N3.
- **Eleştiri/Promote:** `chat` oturumunda da açıldı (defter gerektirir; defter ancak pencere taşınca
  oluşur → öncesinde 422 `no_ledger`/`empty_spec`).
- **Depo göçü (sessions.db v3):** `mode`/`kind` CHECK kısıtları `chat`'i içerecek şekilde `sessions` ve
  `session_calls` tabloları SQLite'ın tablo yeniden kurma prosedürüyle (foreign_keys kapalı, tek işlem,
  `foreign_key_check`) yeniden kuruldu; `task_run_ids_json` sütunu ve `session_tasks` tablosu eklendi.
  Eski satırlar aynen taşınır; hata olursa işlem geri alınır.
- P3 (kapanış, 2026-12-17): birleşik `main` üzerinde tüm kalite kapıları çalıştırıldı — daemon ruff/format/pyright temiz,
  pytest 2890 geçti / 1 atlandı / 2 kaldı (`test_project_search.py` `non_git` testleri; P1 öncesi `main`'de de kalıyor, ortam kaynaklı);
  UI typecheck, 56 dosya / 812 test, build, `gen:types:check` yeşil; Rust fmt/clippy/test yeşil, ardından `cargo clean`.
  Not: bir pytest koşusu >14 dk takıldı ve durduruldu; aynı koşu yeniden 4 dk 27 sn'de tamamlandı (tekrarlanmadı, kaynak bulunamadı).

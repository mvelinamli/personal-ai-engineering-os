# ADR-010: IDE düzeni — sol gezinme, sekmeli orta alan, sağda kalıcı ajan paneli

- **Durum:** KABUL (2026-12-15, kullanıcı onayı). K-07…K-11 kapatıldı (aşağıda "Kapatılan sorular").
- **Kapsam:** `ui/src/layout/*`, `ui/src/components/*`, `ui/src/screens/*`, `ui/src/commands/registry.ts`, `ui/src/styles/tokens.css`;
  Aşama 6 (K-09 a) için `daemon/src/aios_daemon/api/projects.py` (salt okunur dosya ağacı / dosya / arama uçları) ve testleri.
- **Değiştirdiği kararlar:** ADR-009 D11'in şu maddeleri:
  - "3 derinlik katmanı (220px şerit + `max-width:780px` akış; isteğe bağlı sağ çekmece)" → beş bölgeli IDE ızgarası (D1).
  - "Sabit sağ panel … kaldırılır" → sağda **kalıcı ajan paneli** (D3). Gerekçe: ajanla konuşma uygulamanın ana etkileşimi; ekran değiştikçe kesilmemesi gerekiyor.
  - "`Cmd+I` sağ çekmeceyi (inspector) aç/kapa" → `Cmd+I` etkin koşunun Değişiklikler alt sekmesini açar (D5). Kısayol ayrıntıları D9'da.
- **Değiştirmediği:** D11'in renk/token kuralları, CSP kısıtları (satır içi stil yok, `font-src 'self'`), kısayol modifikatör kuralları,
  korunan davranışlar listesi, test taşıma kuralı; ADR-001 token kuralları; ADR-008 oturum davranışları; `desktop/` kodu.
- **Kaynak:** Tasarım oturumu (2026-12-15); `docs/ide-duzeni/` paketi (13 ekran görüntüsü + uygulama planı).

## Bağlam

Faz 8 kabuğu tek sütunlu bir akış (780px) ve isteğe bağlı bir sağ çekmece üzerine kuruldu. Kullanıcı arayüzün alışık olduğu
IDE'lere (VS Code, Cursor, JetBrains) yakın olmasını istedi; dört varyasyon karşılaştırıldı (VS Code düzeni, ajan sağda,
araç pencereleri, odak modu) ve şu karar verildi: **ajanlarla sohbet sağ panelde; sol panel dosya yapısını görmek ve
ekranlar arasında geçiş yapmak için.**

## Kararlar

### D1 — Beş bölge (K-01)
Başlık çubuğu (36px), etkinlik çubuğu (48px), sol panel (260px, ⌘B), orta alan (sekmeler + ekran; altta 170px alt panel, ⌘J),
ajan paneli (420px, ⌘L), durum çubuğu (24px). < 1200px sol panel, < 900px orta alan gizlenir.

### D2 — Etkinlik çubuğu ekranları belirler
Gezgin, Ara, Değişiklikler, Koşular, AI Lab, Ayarlar. Her biri sol paneldeki listeyi değiştirir; seçilen öğe orta alanda sekme
olarak açılır. Oturumlar etkinlik çubuğunda yer almaz (D3).

### D3 — Ajan paneli kalıcı ve ekrandan bağımsız (K-05)
Oturum seçici, geçmiş ve yeni oturum düğmeleri panelin üstünde; mod seçici (Ask/Design/Build) yazma alanında (K-03).
Ekran veya proje değişince oturum, mesajlar ve yazılmakta olan metin korunur. Eleştiri, Build'e aktar ve Danışman onayı
gibi eylem kartları sohbetin içinde gösterilir.

### D4 — Bağlam önerisi (K-06)
Etkin sekmenin dosyası/koşusu yazma alanında kesikli bir çip olarak önerilir; kullanıcı tıklamadan bağlama eklenmez.
Gerekçe: ADR-001'in token tutumluluğu; her ek dosya maliyet.

### D5 — Müfettiş çekmecesi kalkar (K-02)
Diff, DAG, AST Dilimi ve Karar Defteri koşu ekranının alt sekmeleri olur (Değişiklikler, Görev grafiği, AST dilimi, Karar Defteri).
Design oturumunun Karar Defteri orta alanda ayrı sekme olarak da açılabilir. `Cmd+I` etkin koşunun Değişiklikler alt sekmesini açar.

### D6 — Kalıcılık ve erişilebilirlik (K-04)
Panel açık/kapalı durumları, boyutları ve açık sekmeler `localStorage`'da; okunamazsa varsayılanlar. F6 bölgeler arası odak.

### D7 — Salt okunur dosya erişimi (K-09, K-10; onaylandı, iki adımlı)
Adım (a): Gezgin için `tree` ve `file` uçları; adım (b): `search` (P6b, aşağıda). Hepsi salt okunur; yalnız kayıtlı proje kökü altında,
`.gitignore`'a uyarak, boyut ve sonuç sınırlarıyla; `git` çağrıları `workspace/git` üzerinden, `start_new_session=True`,
stdout/stderr ayrı. UI'da dosya düzenleme yoktur.
- `GET /api/projects/{id}/tree?path=<göreli dizin>` → `ProjectTree{path, entries[{name, path, kind: file|dir, size?}], truncated}`: tek seviye, dizinler önce sonra ada göre; `.git`, `node_modules`, `.venv`, `__pycache__`, `.aios/worktrees` ve `git check-ignore` ile yok sayılanlar gizli; tavan 2000 giriş.
- `GET /api/projects/{id}/file?path=<göreli dosya>` → `ProjectFile{path, size, binary, content?, truncated}`: tavan 1 MiB, UTF-8 (geçersiz baytlar değiştirilir); NUL içeren dosya `binary=true`, `content=null`.
- Güvenlik: mutlak yol, `..`, `\`, NUL ve her `.git` bileşeni → 400 `invalid_path`; **symlink'ler tümüyle reddedilir** (yoldaki herhangi bir bileşen symlink ise 400 `symlink_rejected`, listelerde görünmez); yok → 404 `not_found`; tür uyumsuzluğu → 400 `not_a_directory`/`not_a_file`. Yazma ucu yoktur.
- **P6b — `GET /api/projects/{id}/search?q=&path=&regex=false&case=false&limit=200`** → `ProjectSearch{query, path, matches[{path, line, column?, text}], truncated, engine: git|walk}`. `q` 1–500 karakter, tek satır (NUL/`\n` → 400 `invalid_query`); `limit` 1–1000; `case=false` (varsayılan) büyük/küçük harfe duyarsız. Motor `git grep --untracked --exclude-standard -I -z --column` (izlenen + izlenmeyen-ama-yok-sayılmayan; izlenen dosyalar ignore'da olsa da aranır, `check-ignore` ile tutarlı), sabit dize `-F`, `regex=true` → ERE `-E` (geçersiz ifade → 400 `invalid_query`); kalıp `-e` ile, yollar `--` sonrası `:(literal)`/`:(exclude)` pathspec'leriyle (seçenek enjeksiyonu yok). Repo değilse/git yoksa saf Python yürüyüşü (`engine=walk`, yalnız sabit dize; `regex=true` → 400 `regex_unsupported` "Regex search requires a git repository" — kesilemeyen ReDoS riski nedeniyle kullanıcı regex'i süreç içinde çalıştırılmaz; tek satır akış sınırını aşarsa kısmi sonuç + `truncated`; gizli adlar, >1 MiB, ikili, symlink atlanır; `.gitignore` uygulanamaz). 10 sn zaman aşımı ve `limit` aşımı kısmi sonuç + `truncated`; satır 400 karakterde kesilir; sütun karakter tabanlı. `path` kapsamı `parse_rel`/symlink/gizli kurallarına tabi.
- **P6b sertleştirme:** (1) `file`, `tree` ve `search` kapsamı gizli (`HIDDEN_NAMES`, `.aios/worktrees`, büyük/küçük harf duyarsız) veya `.gitignore` ile yok sayılan yolda **403 `path_hidden`** döner (`.env` türü dosyalar API'den okunamaz). (2) Yol, kök fd'sinden bileşen başına `lstat(dir_fd=)` + `O_NOFOLLOW` ile açılır; son dosya `O_NOFOLLOW|O_NONBLOCK` + `fstat` `S_ISREG`; liste `os.scandir(fd)` (TOCTOU kapalı). (3) `tree`: ad listesi d_type ile (stat yok), sıralanıp yalnız ilk 4×tavan aday stat/`check-ignore` görür; aşım `truncated`. (4) `ProjectInfo` zenginleştirmesi `git --no-optional-locks status` kullanır (`.git/index` yazılmaz) ve en çok 6 eşzamanlı.
- `ProjectInfo`'ya isteğe bağlı `branch`, `clean`, `gates` eklendi (yalnız `GET /api/projects[/{id}]`'te hesaplanır; hata → null).

### D8 — Kapsam dışı (K-11)
Gömülü terminal (alt panel sekmeleri yalnız **Olaylar** ve **Sorunlar**; terminal sekmesi hiç gösterilmez); dosya düzenleme; tema seçimi (yalnız koyu).

### D9 — Kısayollar
Modifikatör kuralı (D11): macOS'ta yalnız `Cmd`, diğerlerinde `Ctrl`; tuş `e.code`; Shift yalnız aşağıdaki Shift'li kısayollarda.
⌘K palet · ⌘B sol panel · ⌘J alt panel · ⌘L ajan paneli · ⌘N yeni oturum · ⌘I etkin koşunun Değişiklikler alt sekmesi ·
⇧⌘E Gezgin · ⇧⌘F Ara · **⇧⌘G Değişiklikler** (⌃⇧G değil) · F6 bölgeler arası odak.
**Sekme kapatma:** sekmedeki × düğmesi ve ⌘K komutu "Sekmeyi kapat"; **⌘W kullanılmaz** (Tauri'de menü aracılığıyla pencereyi gizler).
⌘L ve ⌘N masaüstünde çalışır; tarayıcıda tarayıcının kendi kısayoluyla çakışabileceğinden ⌘K paletinden de erişilir.

### D10 — Mod adları, boyutlandırma, ek kararlar
- **K-07:** Mod adları i18n ile: en Ask/Design/Build, tr Sor/Tasarla/İnşa; kod, enum ve ADR'lerdeki adlar (`ask|design|build`) değişmez.
- **K-08:** Panel genişliği sürükle-boyutlandır; bağımlılıksız (pointer olayları + CSSOM `style.setProperty('--x-w', …)`), kalıcı.
- **K-10:** Dosya görüntüleyici salt okunur.
- **Reddet = koşuyu iptal:** Birleştirme ekranındaki "Reddet" `POST /runs/{id}/abort` çağırır; ayrı bir reject ucu yoktur.
- **AST dilimi alt sekmesi:** daemon verisi yok; "yakında" boş durumu gösterir.
- **ProjectInfo genişlemesi:** daemon `ProjectInfo`'ya dal, temiz/kirli durumu ve algılanan kalite kapılarını ekler (ayrı daemon paketi).
- **UI metinleri:** tümü `ui/src/i18n` üzerinden (en + tr eşlik zorunlu; `noTurkishLiterals` bekçisi yeşil kalır).

### D11 — Durum modeli uyumluluğu (Aşama 1)
`ShellState`'e `activity`, `tabs`, `activeTabId`, `runSubTab`, `panelOpen`, `panelTab`, `agentOpen`, `sizes` eklenir; kalıcılık
`localStorage` (try/catch). Geçiş sürecinde eski `view` **türetilmiş uyumluluk alanı** olarak kalır ve `setView` ince bir sarmalayıcıdır
(`view` ↔ `activity` eşlemesi); `inspector*` alanları ve eylemleri Aşama 2'de `InspectorDrawer` silinene dek durur.

## Kapatılan sorular
K-07 Türkçe mod adları: i18n'de evet (kodda hayır) · K-08 sürükle-boyutlandır, bağımlılıksız · K-09 uçlar onaylandı: (a) tree+file, (b) search sonra ·
K-10 salt okunur · K-11 terminal yok (sekme de yok).

## Sonuçlar
- (+) Tanıdık düzen; ajanla konuşma ekran geçişlerinde kesilmez; koşu ayrıntıları tek ekranda toplanır.
- (−) Orta alan 1440px pencerede ~712px'e iner; Lab tabloları kaydırma ister.
- (−) Gezgin/Ara daemon'a yeni yüzey ekler (salt okunur da olsa güvenlik incelemesi gerekir).

## Uygulama durumu
- Aşama 0: tamam (2026-12-15). **Taban ölçüm:** 32 UI test dosyası / 483 test (`npm run test -- --run`); her aşama sonunda sayı ≥ 483.
- Aşama 1 (durum modeli): tamam; UI hâlâ eski düzende.
- Aşama 3 (ajan paneli): tamam. `SessionScreen` parçalandı (`SessionPicker`, `Composer`+`ModeSelector` ajan paneline taşındı, mod adları i18n: Ask/Design/Build · Sor/Tasarla/İnşa); bağlam önerisi (`ContextChip`, tıklanınca mesaja `@run:`/`@file:`/`@spec:` yazar, otomatik eklenmez); Karar Defteri/spec orta alanda `spec` türü ön izleme sekmesi (`SessionDocTab`, `ref.projectId` proje bağlıysa); BUILD isteği kutusu ajan panelinde (`BuildRequestPanel`; koşu sekmesi açar); kapalı ajan paneli DOM'da gizli+inert kalır (yazılan metin ve WebSocket korunur). UI testleri: 39 dosya / 554 test. Ertelenen: spec dosya içeriği için okuma ucu yok (spec sekmesi defterin `active_spec_markdown` ön izlemesini gösterir).
- Aşama 4A (P4, koşu/merge/proje ekranları): tamam; `RunScreen` (alt sekmeler), `MergeView` (reddet = koşuyu iptal), `ChangesPanel` (⇧⌘G, görev diff'lerinden), `ProjectOverview` (`ProjectInfo` branch/clean/gates için `meta` yuvası hazır, bağlanmadı); dar pencerede karar bekleyen BUILD koşusunda orta alan öne geçer. UI: 37 dosya / 551 test.
- Aşama 6 P6a: tamam — `tree`/`file` uçları ve `ProjectInfo` genişletmesi (daemon + üretilmiş tipler); `search` P6b'de.
- Aşama P3-F (entegrasyon): tamam; ajan paneli ile P4 birleşti (spec sekmesi koşu/merge/proje yönlendirmesinden önceliklidir; `ProjectOverview` istek yuvası "istek panelini aç" düğmesine döndü; kapalı ajan panelinde BUILD ipucu).
- Aşama 4 B (P5): tamam. Lab/Ayarlar bölümleri sol panelde (`labSection`/`settingsSection`, kabuk durumu), komut paleti gruplu, Yeni Proje ön izlemesi, Kurulum yeni görünüm; 900–1200px arası sol panel kaplama olarak açılır (aria-pressed gerçek görünürlüğü yansıtır). Lab süzgeci şimdilik orta alanda kalır.
- Aşama 5 + dosya UI (P7a): tamam. Alt panel Olaylar (etkin koşunun canlı akışı, düzey süzgeci, dibe sabitleme) ve Sorunlar (kapı hataları, bulgular, yükseltme nedenleri; dosya:satır → dosya sekmesi, aksi halde koşu alt sekmesi) + sayaç rozetleri; Gezgin'de tembel dosya ağacı (`role=tree`, klavye) ve `file` sekmesi için salt okunur `FileView` (ön izleme/kalıcı, ikili/kesik/hata durumları); `ProjectOverview` ve durum çubuğu `ProjectInfo.branch/clean/gates`'e bağlandı; kaplama düzeltmeleri (⇧⌘E/F/G, genişlikle sıfırlama). Ara paneli (P6b) hâlâ yer tutucu. UI: 48 dosya / 634 test.
- Aşama 6 P6b: tamam — `search` ucu (`git grep` + saf Python yedeği) ve `file`/`tree` sertleştirmesi (gizli/ignore → 403 `path_hidden`, dir_fd yürüyüşü, `--no-optional-locks`, eşzamanlılık sınırı, tree ön süzgeç tavanı).
- Aşama 5b (P7b, arama paneli UI): tamam. `SearchPanel` (300 ms bekletmeli arama, eski yanıt koruması, dosyaya göre gruplu sonuçlar, vurgu, hata/walk/kesik bildirimleri, klavye, ⇧⌘F odağı), sonuç tıklamasıyla satıra açılan dosya sekmesi, kaplamada dosya/sonuç seçince kapanış; P7a küçük düzeltmeleri (`RunView` bağlamı memo, FileTree girinti, FileView dil değişiminde yeniden çekmeme ve büyük dosyada "daha fazla").
- Aşama 7 (temizlik): bekliyor.

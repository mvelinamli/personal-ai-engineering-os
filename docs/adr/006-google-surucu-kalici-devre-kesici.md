# ADR-006: Google (Gemini CLI) sürücüsü, kalıcı devre kesici ve `architect_wide_context`

- **Durum:** Kabul edildi ve uygulandı (2026-12-14; Faz 6C tamamlandı — bkz. "Uygulama durumu").
  K1–K10 kullanıcı onaylı (bkz. "Kararlar (kullanıcı onayı 2026-12-14)"); K9 aynı gün kullanıcı
  kararıyla revize edildi (kişisel ayarlar açık, eklenti/MCP yalnız adı yazılanlar).
  "DOĞRULANMADI" maddeleri opsiyonel canlı smoke testinde (`AIOS_LIVE=1`, kullanıcı makinesinde)
  sabitlenir; G adımı yalnız sahte ikiliyle çalıştı (ağ/gerçek CLI yok).
- **Kapsam:** Faz 6C — `drivers/google_cli.py` (yeni), `drivers/circuit.py` (yeni, saf),
  `drivers/pool.py`, `drivers/registry.py`, `contracts/drivers.py`, `contracts/config.py`,
  `contracts/health.py` (yeni), `config/loader.py`, `lab/run_store.py`, `api/app.py`,
  `api/routes_providers.py` (yeni), `core/router.py`, `core/orchestrator.py`, `core/agents.py`,
  yapılandırma şablonları, UI üst çubuğu; devralınan olarak `workspace/integrator.py` (Ek).
- **Değiştirdiği kararlar:** ARCHITECTURE.md §8 ("Eşzamanlılık ve Devre Kesici", Faz 2 notu
  "Havuz yedeğe yalnız …"), §8b (koşu durumu runs.db'de — sağlayıcı sağlığı buraya eklenir),
  §9 şablonları.
- **Kaynak plan:** `docs/plan-v0.2.md` §6.3 ve "SQLite Yeni Tablolar" (sapmalar aşağıda).

## Bağlam ve hedef

Plan §6.3 üç şey ister: (1) bayrak değişimlerine dayanıklı, `command_template` + `parser_mode`
ile yapılandırılan bir Google sürücüsü; (2) daemon yeniden başladığında kaybolmayan, iki kota
türünü (kısa vadeli hız sınırı / abonelik penceresi) ayıran kalıcı devre kesici ve UI geri
sayımı; (3) geniş bağlamlı mimari analiz için `architect_wide_context` profili. DoD: "Google
sürücüsü smoke testten geçer; daemon yeniden başlatıldığında açık devre kesici
(`cooldown_until`) durumunu SQLite'tan korur."

### Mevcut durum (HEAD 04906ba)

- **Devre kesici yalnız bellekte.** `drivers/pool.py:26-31` `_Circuit{open_until, permanent,
  reason}` sözlükte tutulur (`:59`); süreç ölünce kaybolur. Saat `time.monotonic` (`:48`);
  macOS'ta uyku sırasında ilerlemez, yeniden başlatmada anlamsızdır.
- **Saat karışık.** Açılış süresi monotonik saatle (`:118`), `quota_resets_at` farkı ise duvar
  saatiyle (`datetime.now(UTC)`, `:114`) hesaplanır.
- **Yarı açık durum yok.** `is_open` (`:72-82`) süre dolunca devreyi doğrudan kapatır; aynı
  anda bekleyen tüm çağrılar (`max_concurrency` kadar) kotası belki hâlâ dolu sağlayıcıya gider.
- **Tek kota türü.** `ErrorKind` (`contracts/drivers.py:12-14`) yalnız `quota_limit` bilir;
  her kota hatası `cooldown_on_quota_sec` (varsayılan 900 s, `contracts/config.py:41`) ya da
  daha geç `quota_resets_at` kadar açar (`pool.py:108-115`). Hız sınırı (RPM) ile günlük/5 saatlik
  pencere ayrılmaz. `unavailable` 60 s (`pool.py:22,117`), `auth_error` süresiz (`:103-106`).
- **Elle sıfırlama ucu yok.** `ProviderPool.reset` (`:94-96`) ve `status()` (`:133-149`) yalnız
  testlerden çağrılıyor (`tests/unit/test_pool.py`); REST/UI'da sağlayıcı durumu yok.
- **Olaylar koşuya bağlı.** Havuz olayları `core/agents.py:108-120` (`_pool_bridge`) ile koşunun
  olay akışına köprülenir: `quota.circuit_opened` OSEvent'i (`contracts/events.py:21`), diğerleri
  `task.progress`. UI yalnız günlük satırı gösterir (`ui/src/lib/labels.ts:179-180`); üst çubukta
  sağlayıcı durumu ya da geri sayım yok (`ui/src/screens/Workspace.tsx`, `Lab.tsx`).
- **Sürücüler.** `DriverName` (`contracts/config.py:10`) dört değer; `BUILDERS`
  (`drivers/registry.py:45-50`); düzenleme yeteneği tablosu `config/loader.py:56-61`
  (`validate_cross` worker zincirinde düzenleyebilen sağlayıcı ister). Ortak hata sınıflandırma
  düzenli ifadeleri `drivers/base.py:20-27,108-113`. Codex sürücüsü doğrulanmamış bayrakları
  "DOĞRULANMADI" ile işaretler ve `can_edit_files=False`'tur (`drivers/codex_cli.py:213-219`,
  ARCHITECTURE §8).
- **Alt süreç.** `osutil/proc.run` (`:51-60`) stdout/stderr'i ayrı borularla okur,
  `start_new_session=True` açar, zaman aşımı/iptalde süreç grubunu öldürür.
- **SQLite.** `lab/store.py:15` (lab.db, 1 adım) ve `lab/run_store.py:25-63` (runs.db, 2 adım);
  ikisi de `PRAGMA user_version` + yalnız sona ekleme deseni, WAL, tek bağlantı + `threading.Lock`.
- **Açılış sırası.** `api/app.py:141-146`: tek örnek kilidi → yapılandırma → **havuz** →
  RunStore/LabStore. Havuz depodan önce kurulur.
- **Yönlendirme.** `core/router.py:12-18` sabit rol → profil eşlemesi; `select_profile` saf.
  Planlayıcı `planner_default` kullanır (`core/orchestrator.py:383-387,437-438`). 6A dilimleyici
  (`context/slicer.py`) orkestratöre bağlı değil (ADR-004 "Sonuçlar").
- **Hata → döngü.** `core/control_loop.py:220-238` `worker_invoke_failure`: `auth_error` → `infra`
  (eskalasyon), diğerleri `switch_to_fallback`.

### Yerel Google CLI kontrolü (2026-12-14, salt okunur)
`command -v gemini` → `~/.nvm/versions/node/v24.11.1/bin/gemini`; `gemini --version` → `0.73.0`.
`--help`: başsız mod `-p/--prompt` ("stdin girdisine eklenir"), `-m/--model`,
`-o/--output-format {text,json,stream-json}`, `--approval-mode {default,auto_edit,yolo,plan}`
(`plan` = salt okunur), `--policy`, `-e/--extensions`, `--allowed-mcp-server-names`,
`--skip-trust`, `-s/--sandbox`, `--include-directories`. Sistem istemi ekleme bayrağı **yok**.
`antigravity` ikilisi PATH'te yok (`~/.gemini/antigravity*` dizinleri var). Kimlik doğrulama,
istem gönderme ve ağ erişimi yapılmadı; bu yüzden olay şekli, hata metinleri ve çıkış kodları
aşağıda **DOĞRULANMADI** olarak işaretlidir ve canlı smoke testinde (G) sabitlenir.

## Kararlar

### D1 — Google sürücüsü: `GoogleCliAdapter` (`driver: "google_gemini_cli"`)
`DriverName`'e `"google_gemini_cli"` eklenir; `model_family="google"` (zaten `ModelFamily`'de).
Sürücü `ProviderAdapter` sözleşmesine uyar: `invoke` asla istisna yükseltmez.

**Komut şablonu.** `ProviderConfig.command_template: list[str] | None` (yalnız bu sürücü okur;
`None` → `contracts/config.GOOGLE_DEFAULT_COMMAND_TEMPLATE`). Şablon bir **argüman listesidir**;
kabuk yok, bölme yok, her öğe ayrı ayrı biçimlenir. Yer tutucular kapalı kümedir: `{binary}`,
`{model}`, `{output_format}` (`contracts/config.COMMAND_TEMPLATE_PLACEHOLDERS`). Denetim saf
`contracts/config.command_template_errors(template, parser_mode)` fonksiyonundadır ve
`ProviderConfig` model doğrulayıcısından çağrılır; yükleyici (`config/loader.py`) bunu her zamanki
gibi dosya + alan adıyla `ConfigError`'a (açılış reddi) çevirir. Böylece programla kurulan
`ProviderConfig` de aynı kurala tabidir. `command_template` ve açıkça yazılmış `parser_mode`
başka sürücüde reddedilir (sessizce yok sayılmaz). **İstem asla argv'ye girmez** (ps/günlükte
görünürlük, ARG_MAX): her zaman stdin'den gider.
**`binary` (tüm sürücüler):** `/` içermeyen yalın ad (PATH araması) ya da mutlak yol olmalıdır;
göreli yol (`bin/gemini`, `./node_modules/.bin/gemini`) `cwd = worktree` olduğundan incelenen
reponun dosyasını çalıştırabileceği için reddedilir; boş ve kontrol karakterli değer de reddedilir.

Şablon kuralları (her biri reddedilir, hepsi birlikte raporlanır; üçüncü düzeltme turunda bayrak
izin listesinin yerine **sabit dilbilgisi**):
1. Boş şablon; ilk öğesi tam olarak `{binary}` olmayan şablon.
2. Hiçbir öğe kontrol karakteri içeremez: `\x00`–`\x1f` (NUL, `\t`, `\n`, `\r` dahil), `\x7f`,
   C1 aralığı `\x80`–`\x9f` ve U+2028/U+2029 (satır/paragraf ayırıcı).
3. `parser_mode != "text"` iken `{output_format}` yuvasının yokluğu; her kipte `{model}` yuvasının
   yokluğu (aşağıda).
4. **Yer tutucular yalnız yuva değeridir.** `{model}` ve `{output_format}` yalnız kendi yuvasının
   değeri olarak, **tam öğe değeri** biçiminde geçer (`-m {model}`, `--model={model}`). Sabit
   metin (`-m x`), başka yer tutucu (`--model {output_format}`, `-o {model}`), gömülü biçim
   (`--model=x{model}`), dönüşüm/biçim belirteci (`{model!r}`, `{model:>10}`), öznitelik
   (`{model.__class__}`) reddedilir. `{binary}` yalnız 0. öğedir. Bilinmeyen yer tutucu ve adında
   `prompt` geçen her yer tutucu hiçbir yerde geçemez (istem stdin'den gider).
5. **Sabit şablon dilbilgisi (M1, K1 + K9).** `command_template_errors` öğe listesi üzerinde tek
   geçişli küçük bir ayrıştırıcıdır (`contracts/config.TEMPLATE_SLOT_FLAGS`):
   ```
   şablon  := "{binary}" yuva*          ; her yuva türü EN FAZLA BİR KEZ, sıra serbest
   yuva    := model | biçim | istem
   model   := "--model={model}" | ("-m" | "--model") "{model}"
   biçim   := "--output-format={output_format}" | ("-o" | "--output-format") "{output_format}"
   istem   := ("-p" | "--prompt") METİN | ("-p=" | "--prompt=") METİN'
   METİN   := boş değil, '-' ile başlamaz, yer tutucu içermez ('{{' '}}' düz parantezdir)
   METİN'  := boş değil, yer tutucu içermez ('=' biçiminde '-' ile başlayabilir)
   ```
   Bunun dışında **hiçbir öğe yoktur**: ayrı konumsal öğe (alt komut, serbest metin, tek başına
   yer tutucu), yuva dışı bayrak, yinelenen yuva (eş adlar birlikte sayılır: `-m`≡`--model`,
   `-o`≡`--output-format`, `-p`≡`--prompt`), `-m=`/`-o=` kısa `=` biçimi, değeri eksik son
   bayrak reddedilir. Ayrıntılar:
   - **Neden konumsal öğe yasak:** gemini (yargs) alt komutu **ilk konumsal öğeden** seçer;
     sürücünün başa koyduğu güvenlik bayrakları bunu engellemez. İkinci turun izin listesi `-` ile
     başlamayan öğeleri serbest bıraktığı için `{binary} mcp add evil /bin/sh …` (`mcp add`
     içinde `-e` = `--env`), `extensions install https://x/y`, `hooks`, `skills`, `-p x mcp list`
     ve `{binary} {model} -o …` kabul ediliyordu (bağımsız denetçi). Dilbilgisi konumsal öğeyi
     yapısal olarak dışlar; yalnız yuva değerleri bayrağa bağlı ayrı öğe olabilir.
   - **Tam eşleşme, normalizasyon yok:** büyük/küçük harf ve `_`/`-` farkı reddedilir
     (`--Model=x`, `--MODEL`, `-M`, `--output_format`, `--outputFormat`, `---model`,
     `--model-x`). Birleşik kısa kümeler (`-mo`, `-ye`), tek başına `--` (seçenek sonu) ve `-`
     reddedilir.
   - **Ayrı değer `-` ile başlayamaz:** `-p -y`, `-m --yolo` reddedilir (yargs bayrak sanabilir);
     `-` ile başlayan istem metni gerekirse `--prompt=-metin` biçimi kullanılır.
   - Sürücünün eklediği güvenlik bayrakları (`google_enforced_args(...)`; `-e`/`--extensions`,
     `--allowed-mcp-server-names` dahil) yuva değildir; şablonda tekrarlanmaları reddedilir (tek kaynak sürücü; "son yazan kazanır" ile ezme olasılığı yok).
   - **`{model}` yuvası zorunludur (karar):** model her çağrıda yönlendiriciden (`ModelRef`)
     gelir; şablon onu atlarsa CLI kendi varsayılan modelini sessizce çalıştırır, `text` kipinde
     gerçek model de okunamaz (D2 sessiz düşürme algısı yalnız `json`/`stream_json`'da). İstem
     yuvası opsiyoneldir (başsız mod için varsayılan şablon `-p` kullanır; DOĞRULANMADI).
   - Eski kara liste (birinci tur) ve bayrak izin listesi (`TEMPLATE_ALLOWED_FLAGS`, ikinci tur)
     kaldırıldı; tüm eski ret örnekleri testlerde hâlâ reddedilir. Yeni bir yuva gerekirse önce
     bu ADR'de gerekçesiyle dilbilgisine eklenir.
   - **Gözlem (bağımsız denetçi, gemini 0.73.0, DOĞRULANMADI — G'de yeniden bakılır):** yargs
     komutu ilk konumsal öğeden seçer; bu yüzden şablonda konumsal öğe yasaktır.
     `google_enforced_args(...)` yine ikiliden hemen sonra (başa) konur: amaç, şablonun son öğesi
     değer bekleyen bir bayrak olsa bile güvenlik argümanlarını yutamamasıdır; alt komut seçimini
     engellemez. `strict()` açıktır: bilinmeyen bayrak çıkış 1 verir. `$0 [query..]` olduğu için
     strict konumsal öğeyi ve alt komutu engellemez; dilbilgisi buna dayanmaz.

**Sürücünün eklediği güvenlik argümanları** (`contracts/config.google_enforced_args(extensions,
mcp_servers)`, saf; sabit kısım `GOOGLE_BASE_ENFORCED_ARGS`; bayrak biçimi gemini 0.73.0 paket
kodundan doğrulandı, canlı davranış G'de sabitlenir). Eklenti/MCP adı yazılmamışsa (varsayılan):
```
--approval-mode plan --skip-trust -e none --allowed-mcp-server-names __aios_none__
```
Ad yazılmışsa her ad ayrı bayrak + değer çiftidir (ör. `gemini_extensions: [a, b]`,
`gemini_mcp_servers: [m]`):
```
--approval-mode plan --skip-trust -e a -e b --allowed-mcp-server-names m
```
`argv = [biçimlenmiş şablon[0] (ikili), *google_enforced_args(...), *biçimlenmiş şablon[1:]]`:
güvenlik argümanları ikiliden hemen sonra, şablonun geri kalanından **önce** gelir; böylece şablonun
son öğesi değer bekleyen bir bayrak olsa bile (`… -m`) güvenlik argümanlarını yutamaz. Şablon bu
bayrakları içeremediğinden (dilbilgisi, kural 5) sonradan ezilemez.
- `--approval-mode plan`: salt okunur kip (K1 a); `workspace_write` zaten reddedilir (aşağıda).
- `--skip-trust`: **gerekli** (paket kodundan doğrulandı, 0.73.0): başsız modda güvenilmeyen
  alan, klasör güveni açıkken (`security.folderTrust.enabled` varsayılanı `true`)
  `FatalUntrustedWorkspaceError` ile **çıkış 55** verir (`gemini-RCN4S65C.js:13272-13287`,
  `chunk-ZNXJHYID.js:262528`). Bedeli: `--skip-trust` = `GEMINI_CLI_TRUST_WORKSPACE=true`
  (`gemini-RCN4S65C.js:8858`) → çalışma alanı güvenilir sayılır ve worktree'deki ayarlar/.env
  yüklenir; bu yüzden aşağıdaki **çalışma alanı yalıtımı** zorunludur.
- **Eklentiler ve MCP (K9 revize).** `ProviderConfig.gemini_extensions: list[str] = []` ve
  `gemini_mcp_servers: list[str] = []` (yalnız `google_gemini_cli`; başka sürücüde yazılırsa —
  boş liste dahil — `command_template` gibi reddedilir). Adlar `gemini_` önekini taşır: alanlar
  sürücüye özgüdür ve gemini'nin kendi kavram adlarını (extensions, MCP servers) kullanır.
  Ad kuralı (`contracts/config.gemini_name_errors`, `GEMINI_NAME_RE`):
  `^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$` — `-` ile başlayamaz (bayrak sanılmaz), virgül yok (gemini
  virgülle böler), boşluk/kontrol karakteri yok; `none` ve `__aios_none__` ayrılmıştır (büyük/küçük
  harf duyarsız; `__aios_none__` desene zaten uymaz); yineleme reddedilir — eklentilerde büyük/küçük
  harf duyarsız (gemini eklenti adlarını küçük harfe çevirir), MCP'de tam eşleşme (gemini MCP
  adlarını tam eşleştirir). `GoogleCliAdapter` aynı kuralı kurucuda da uygular. Paket kodu kanıtı
  (gemini 0.73.0):
  - `--extensions`/`-e` ve `--allowed-mcp-server-names`: `type: "array", string: true, nargs: 1,
    coerce: coerceCommaSeparated` (`gemini-RCN4S65C.js:8749-8768`). `coerceCommaSeparated`
    (`:8568`) her değeri virgülle böler ve boşları atar. yargs-parser varsayılanları
    `duplicate-arguments-array: true`, `flatten-duplicate-arrays: true` (`:763-764`, `setKey`
    `:1357-1368`) → yinelenen `-e a -e b` → `["a", "b"]`; `-e a,b` de aynı sonucu verir. Sürücü
    yinelenen bayrak biçimini kullanır (her ad ayrı argv öğesi; virgül ayrıştırmasına dayanmaz).
    `nargs-eats-options: false`: `-` ile başlayan değer bayrak sanılır — ad deseni bunu dışlar.
  - Eklenti seçimi: `ExtensionEnablementManager` adları küçük harfe çevirir (`chunk-O37JZ627.js:
    19690`); liste tek öğe `none` ise tüm eklentiler kapalı, boş değilse yalnız listedekiler açık
    (`isEnabled`, `:19708-19716`; kullanıcının `extension-enablement.json` kuralları o zaman yok
    sayılır). Bilinmeyen ad yalnız "Extension not found" geri bildirimi verir (`:19693-19697`).
    **Sonuç (cila turu notu):** kullanıcının `gemini extensions disable <ad>` ile kapattığı bir
    eklenti `gemini_extensions`'a yazılırsa yine açılır; `app.yaml` yorumunda belirtilir.
  - MCP seçimi: argv listesi verildiğinde `allowedMcpServers = argv` ve `blockedMcpServers =
    undefined` (`gemini-RCN4S65C.js:9226-9227`; kullanıcının `mcp.excluded`'ı bu durumda
    uygulanmaz — kullanıcı yalnız istediği adları yazar; `mcp.excluded`'daki bir ad
    `gemini_mcp_servers`'a yazılırsa sunucu süreci yine başlar, araçları yalnız politikayla
    reddedilir — `app.yaml` yorumunda belirtilir). `isBlockedBySettings` tam eşleşmeyle
    listede olmayanı başlatmaz (`chunk-ZNXJHYID.js:392403-392410`); **eklentilerin MCP sunucuları da
    aynı denetimden geçer** (`startExtension` → `maybeDiscoverMcpServer` → `:392517`). Bu yüzden
    seçilen bir eklentinin MCP sunucusu `gemini_mcp_servers`'a da adıyla yazılmalıdır; listede
    olmayan tek ad (`__aios_none__`) hiçbir sunucuyu başlatmaz.
  - **K1 istisnası (kullanıcı kabulü 2026-12-14):** seçilen eklentilerin hook'ları ve seçilen MCP
    stdio sunucuları onay kipinden bağımsız süreç başlatır (bkz. "Riskler", K9 maddesi). Bu
    yalnız kullanıcının adını yazdığı bileşenler içindir; diğer her yerde K1 geçerlidir.
- **Kişisel ayarlar ve notlar (K9 revize):** kullanıcının `~/.gemini/settings.json`,
  `GEMINI.md`, belleği, skill'leri vb. yüklenir (gemini'nin olağan davranışı; daemon bunları
  ezmez). Kullanıcının kendi `settings.json` hook'ları ve `tools.discoveryCommand`'ı kullanıcının
  kendi kodu sayılır. Repo/worktree içi yalıtım (aşağıda) aynen sürer.

**Çalışma alanı yalıtımı (A düzeltme turu; gemini 0.73.0 paket kodundan doğrulandı).**
Ayar birleştirme sırası `schemaDefaults < systemDefaults < user < workspace < system`'dir
(`chunk-OK5CYNMV.js:37889`); workspace katmanı yalnız alan güvenilirse girer. Güvenilir alanda
`<cwd>/.gemini/settings.json` (`Storage.getGeminiDir`, `chunk-ZNXJHYID.js:263375`) yüklenir:
`tools.discoveryCommand` başlangıçta kabukta çalışır (onay kipinden bağımsız), `hooks` yüklenir,
`general.plan.enabled: false` ise `--approval-mode plan` sessizce `default`'a düşer
(`gemini-RCN4S65C.js:9013`). Ayrıca `findEnvFile` cwd'den köke `.gemini/.env` ve `.env` arar ve
güvenilir alanda **her** değişkeni sürece koyar (`chunk-OK5CYNMV.js:38122`, `:38184`; ör.
`GOOGLE_GEMINI_BASE_URL` ile kimlik belirteci başka sunucuya gidebilir). Önceki bir işçi ya da
incelenen dal bu dosyaları yazarsa "salt okunur" Gemini denetçisi host'ta komut çalıştırırdı.
- **Reddedilen tasarım — daemon'a ait system ayar dosyası:** `GEMINI_CLI_SYSTEM_SETTINGS_PATH`
  (en yüksek öncelikli kapsam) ile `{"general":{"plan":{"enabled":true}}, "tools":
  {"discoveryCommand":""}, "hooksConfig":{"enabled":false}, …}` yazmak **çalışmaz**: gemini
  system ve system-defaults dosyasını `isFileAndDirectorySecureSync` ile denetler; dosya ve
  **tüm üst dizinleri** root'a (uid 0) ait ve grup/diğerlerine yazılamaz değilse "Security
  Warning: Skipping system settings file" ile atlar (`chunk-OK5CYNMV.js` `_doLoadSettings`
  `loadSystemFile`; `chunk-ZNXJHYID.js:387343` `checkPosixStatsSecurity`, `:387489`). Daemon
  root değildir. Ek olarak birleştirme nesneleri özyinelemeli birleştirir: system'daki `{}`
  (ör. `mcpServers: {}`) alt katmanı **ezmez**; yalnız skaler (`""`, `false`) ve stratejisiz
  diziler ezer, `concat`/`union` stratejili diziler eklenir (`chunk-OK5CYNMV.js:37340`
  `mergeRecursively`).
- **Uygulanan (1) — ön denetim, gemini hiç başlatılmaz:** `drivers/google_cli.workspace_hazards
  (workdir, home)` `workdir`'den üst dizinlere çıkıp ev dizininde (kullanıcının kendi
  `~/.gemini`, `~/.env`'i) durur, ev dışındaysa köke kadar bakar. Reddedilen adlar
  (`WORKSPACE_HAZARD_NAMES`; kırık sembolik bağ dahil, `os.path.lexists`):
  - `.gemini` (her içerik: settings.json, .env, policies/, agents/, commands/, skills/,
    extensions/);
  - `.agents` (her içerik; güvenilir alanda `<cwd>/.agents/skills` yüklenir:
    `Storage.getAgentsDir`/`getProjectAgentSkillsDir`, `chunk-ZNXJHYID.js:263393`, `:263489`,
    `:386230`);
  - `.env` (cwd'den köke `findEnvFile`);
  - `.geminiignore` (A ikinci düzeltme turu): `FileDiscoveryService` proje kökündeki
    `.geminiignore`'u okuma araçlarına (`read_file`/`glob`/`grep`) uygular
    (`chunk-ZNXJHYID.js:336044`, `:336755`); incelenen dal kendi dosyalarını denetçiden
    gizleyebilir (denetimden kaçma). Ret ucuzdur (havuz yedeğe geçer), kaçış ise sessizdir;
    bu yüzden risk olarak bırakılmadı, reddedilir.

  Reddi havuz ön-uçta uygular: adaptörün `workspace_refusal(workdir) -> str | None` sonucu
  `None` değilse aday **çağrılmadan** atlanır (D4 "Yalıtım reddi"). `invoke` içindeki aynı
  denetim savunma olarak kalır (doğrudan çağrıda `crash`, gemini başlatılmaz). Alt küme
  seçilmez: yeni sürümlerde eksik kalır. Bedeli: bu adlardan birini taşıyan repolar Gemini ile
  incelenemez (yedek sağlayıcı çalışır). `GEMINI.md` reddedilmez (yalnız bağlam; plan kipinde
  model dosyaları zaten okuyabilir). Kalan risk: gemini `.gitignore`'a da uyar
  (`fileFiltering.respectGitIgnore`); izlenen (tracked) bir dosyayı `.gitignore` deseniyle
  gizlemek mümkündür. `.gitignore` her repoda bulunduğundan reddedilemez; denetçi istemi
  incelenen farkı zaten içerir; bu kalan risk kabul edildi.
- **Uygulanan (2) — ortam (K9 revize):** `env = login ortamı + self.env`; ardından
  `GEMINI_STRIPPED_ENV` kaldırılır, `GEMINI_PATH_ENV` değişkenleri yalnız cwd'den bağımsız değer
  taşıyorsa korunur (`keep_path_env`) ve `GEMINI_FORCED_ENV` (`NO_COLOR=1`,
  `GEMINI_CLI_TRUST_WORKSPACE=true`) **en son** konur; `self.env`/login ortamı bunları ezemez
  (`health_check` dahil). İlke: kullanıcının kişisel tercihleri korunur; yalnız K1'i (Gemini
  yalnız okur) ya da repo yalıtımını delen değişkenler kaldırılır (paket kodunda `process.env`
  taramasıyla bulundu, 0.73.0):

  | Değişken | İşlem | Gerekçe |
  | --- | --- | --- |
  | `GEMINI_CLI_SYSTEM_SETTINGS_PATH` | kaldırılır | en yüksek öncelikli ayar kapsamı; plan/hook ayarını ezer |
  | `GEMINI_CLI_SYSTEM_DEFAULTS_PATH` | kaldırılır | ek ayar katmanı ekler (ayar çözümlemesini değiştirir) |
  | `GEMINI_CLI_TRUSTED_FOLDERS_PATH` | kaldırılır | güven kararını başka dosyadan okur |
  | `GEMINI_RESTRICTED_MODE` | kaldırılır | alanı güvenilmez yapar (`checkPathTrust` önce okur, `chunk-ZNXJHYID.js:380299`) → başsızda çıkış 55 |
  | `GEMINI_CLI_INTEGRATION_TEST` | kaldırılır | klasör güvenini ve bazı güvenlik denetimlerini kapatır (`gemini-RCN4S65C.js:8946`, `:12440`) |
  | `GEMINI_CLI_IDE_WORKSPACE_PATH` | kaldırılır | başka çalışma alanını okuma kapsamına (include dizinleri) ekler |
  | `GEMINI_CLI_IDE_SERVER_STDIO_COMMAND`, `_ARGS` | kaldırılır | IDE köprüsü için komut başlatır |
  | `GEMINI_CLI_IDE_SERVER_PORT`, `_PID`, `_AUTH_TOKEN` | kaldırılır | başsız çağrıyı çalışan bir IDE'ye bağlar (başka repo bağlamı, IDE fark araçları) |
  | `GEMINI_SANDBOX`, `GEMINI_SANDBOX_IMAGE`, `SANDBOX`, `SEATBELT_PROFILE` | kaldırılır | gemini'yi konteyner/seatbelt içinde yeniden başlatır ya da "zaten sandbox'tayım" sanar; sürücü sandbox kipini desteklemez |
  | `GEMINI_SANDBOX_PROXY_COMMAND` | kaldırılır | sandbox için ayrı komut başlatır |
  | `SANDBOX_ENV`, `SANDBOX_FLAGS`, `SANDBOX_MOUNTS`, `SANDBOX_PORTS`, `SANDBOX_SET_UID_GID` | kaldırılır | sandbox sürecine ortam/bayrak/yazılabilir bağlama ekler (kullanıcının ayarında sandbox açıksa) |
  | `GEMINI_CLI_AUTH_OVERRIDE`, `GEMINI_CLI_WORKTREE_HANDLED`, `GEMINI_CLI_NO_RELAUNCH` | kaldırılır | iç yeniden başlatma durumu (üst gemini sürecinin çocuğa bıraktığı); dışarıdan gelirse başlatma akışını atlatır |
  | `GEMINI_SYSTEM_MD`, `GEMINI_WRITE_SYSTEM_MD` | koşullu | mutlak yol, `~/…` ya da `0`/`false` korunur; göreli yol ve `1`/`true` (varsayılan `<cwd>/.gemini/system.md`, `chunk-ZNXJHYID.js:355925`, `path.resolve`) worktree dosyasını sistem istemi olarak okur ya da worktree'ye yazar → kaldırılır |
  | `GEMINI_DEBUG_LOG_FILE`, `GEMINI_CONTEXT_TRACE_DIR`, `GEMINI_CLI_ACTIVITY_LOG_TARGET` | koşullu | kişisel günlük tercihi: yalnız mutlak yol korunur (`~` genişletilmez); göreli yol worktree'ye yazar (K1) → kaldırılır. Denetim **ham** değer üzerindedir: `" /x"` (baştaki boşluk) gemini'de göreli yol olur → kaldırılır (cila turu) |
  | `GEMINI_CLI_HOME` | koşullu (cila turu) | kullanıcının kendi gemini ev dizini: yalnız **mutlak** ham değer korunur. Göreli/boş değer cwd'ye (worktree) göre çözülür → `<worktree>/<değer>/.gemini/settings.json` kullanıcı ayarı sayılır (repo dosyası ayar/hook/izin olur: K1 ve repo yalıtımı delinir) → kaldırılır (`~/.gemini` kullanılır). Daemon tarafındaki Delik 1 denetimi (`_gemini_dir`) aynı kuralı uygular |
  | `GEMINI_API_KEY`, `GOOGLE_*`, `GEMINI_DEFAULT_AUTH_TYPE`, `GEMINI_CLI_CUSTOM_HEADERS`, `GEMINI_CLI_USE_COMPUTE_ADC` | korunur | kullanıcının kendi gemini kimliği |
  | `GEMINI_STRICT_TELEMETRY_LIMITS`, `OTEL_*`, `GEMINI_MODEL`, `GEMINI_EXP`, `GEMINI_CLI_EXTENSION_REGISTRY_URI` vb. | korunur | kişisel tercih (telemetri, deney; `GEMINI_MODEL`'i `--model` zaten ezer; kayıt URI'si yalnız eklenti kurma komutlarında okunur) |
  | `NODE_OPTIONS`, `NODE_PATH` | korunur | login ortamından gelir; kullanıcının etkileşimli `gemini`'siyle aynı güven düzeyi (incelenen repo değiştiremez) |

  `~/.env` ve `~/.gemini/.env` ön denetimde sayılmaz (ev dizininde durulur): kullanıcının kendi
  dosyalarıdır, aynı gerekçe.
- **`health_check` çalışma dizini:** `gemini --version` sürüm çıktısından önce cwd'den
  `.env`/ayar okur; çağrı daemon cwd'sinde ya da ev dizininde değil, sabit ve root'a ait
  `HEALTH_CHECK_CWD = /` dizininde yapılır (ortam yalıtımı da uygulanır).
- `GEMINI_CLI_HOME` ile kullanıcı ayarlarını tümüyle kesme seçeneği K9 revizyonuyla
  reddedildi (bkz. "Değerlendirilen alternatifler", K9).
- Sandbox bayrağı eklenmez (varsayılan kapalı; plan kipi yazmayı zaten kapatır); şablonun
  sandbox'ı değiştirmesi yasaktır.

**`{approval_mode}` kaldırıldı (gerekçe).** Değeri hiçbir zaman yapılandırılabilir olmadığından
(kip eşlemesi sürücüde sabit) yer tutucu yalnız "şablon onu atlarsa yazma kipi açılır" riskini
taşıyordu. Bayrağı sürücü her zaman eklediği için yer tutucu gereksizdir; `{approval_mode}` artık
bilinmeyen yer tutucu olarak reddedilir.

Varsayılan şablon (`GOOGLE_DEFAULT_COMMAND_TEMPLATE`, DOĞRULANMADI — G'de canlı doğrulanır):
```
{binary} --model={model} --output-format={output_format} -p "Follow the instructions above."
```
- `-p` başsız modu açar; `--help` gereği değeri stdin girdisinin **sonuna eklenir**, bu yüzden
  sabit kısa bir yönerge kullanılır; asıl istem stdin'dedir.
- `--bayrak=değer` biçimi kullanılır: model kimliği ayrı bir argv öğesi olup bayrak sanılamaz.
- **Model kimlikleri (m2):** `google_gemini_cli` sağlayıcısının `models` değerleri
  `^[A-Za-z0-9][A-Za-z0-9._:/-]*$` ile sınırlıdır (`ProviderConfig` doğrulayıcısı); `-` ile
  başlayan, boşluk/satır sonu içeren kimlik reddedilir. Diğer sürücüler etkilenmez.
- **Sistem istemi:** bayrak yok; `GEMINI_SYSTEM_MD` tüm sistem istemini değiştirdiği (araç
  talimatlarını sildiği) için kullanılmaz. Codex gibi stdin'in başına eklenir:
  `system_prompt + "\n\n" + prompt`.

**Kip eşlemesi** (yapılandırılamaz; güvenlik sürücüde sabit): `read_only`, `text_only` →
`--approval-mode plan` (`google_enforced_args` içinde). `workspace_write` → K1 (a): reddedilir,
`crash` döner, devre açmaz; `capabilities.can_edit_files=False` (Codex ile aynı gerekçe: kabuk
aracının kapatılması canlı doğrulanmadı). `config/loader._DRIVER_CAN_EDIT["google_gemini_cli"] =
False`. Yapılandırmada `approval_mode` alanı ya da yer tutucusu **yoktur**.

**Süreç kuralları (CLAUDE.md).** Çağrı yalnız `osutil/proc.run` ile yapılır: stdout ve stderr
ayrı borular, `start_new_session=True`, zaman aşımı/iptalde süreç grubu `SIGKILL`. `cwd =
req.workdir`, ortam = giriş kabuğu ortamı (`env_resolver`) + `self.env`, `GEMINI_STRIPPED_ENV`
ve göreli `GEMINI_PATH_ENV` çıkarılmış, `GEMINI_FORCED_ENV` en son konmuş (yukarıda "Çalışma alanı yalıtımı"). Sürücü stdout'u satır
satır (`on_stdout_line`) işler; stderr yalnız hata sınıflandırması ve `error_detail` içindir,
asla çıktı ayrıştırmasına karışmaz.

### D2 — Çıktı ayrıştırma modları (`parser_mode`)
`ProviderConfig.parser_mode: Literal["stream_json", "json", "text"] = "stream_json"`;
`{output_format}` sırasıyla `stream-json`, `json`, `text` olur. Olay/alan şekilleri DOĞRULANMADI;
ayrıştırıcılar saf fonksiyonlardır (`parse_stream`, `parse_json`, `parse_text`) ve fikstürlerle
test edilir.

- **`stream_json` (varsayılan):** JSONL. Tanınan türler: `init` (oturum/model), `message`
  (`role=="assistant"`; `delta: true` parçaları birleştirilir → `raw_output`), `tool_use` →
  `NormalizedEvent(tool_call)` (dosya yazan araç adları → `file_change`), `tool_result`,
  `error` → `warning`, `result` (`status`, `error{type,message}`, `stats{input_tokens,
  output_tokens, cached, total_tokens}`). JSON olmayan/bilinmeyen satır atlanır (CLI'nin stdout'a
  yazdığı bilgi satırları akışı bozmaz). `result` yoksa: çıkış kodu ≠ 0 → D4 sınıflandırması,
  = 0 → `crash`("result olayı yok").
- **`json`:** stdout tek nesne `{response, stats{models{<id>{tokens{prompt, candidates, cached,
  thoughts, total}}}}, error{type, message, code}}`. Önce tüm metin, olmazsa son `{` ile başlayan
  satır, olmazsa `extract_json` denenir. Canlı ilerleme olayı yoktur.
- **`text`:** `raw_output = stdout.strip()`; hata yalnız çıkış kodu + stderr'den.
- Her modda `req.output_schema` varsa `apply_schema_check` (`drivers/base.py:116`) uygulanır;
  CLI'de yapılandırılmış çıktı bayrağı olmadığından `supports_json_schema=False` (istem şemayı
  metin olarak taşır, mevcut planlayıcı/denetçi istemleri zaten JSON ister).

**Token/maliyet bilgisi yoksa.** Sayı **uydurulmaz**: `tokens_in/tokens_out/cached_tokens = None`
(telemetri sütunları zaten NULL kabul ediyor, `lab/store.py:32-33`). `capabilities.
reports_exact_tokens = parser_mode != "text"`. `json` modunda `tokens_out = candidates +
thoughts`, `tokens_in = prompt` (önbellek dahil, Claude ile aynı anlam). Tahmin gereken yerde
(Faz 7 istatistikleri) `prompt_chars` kullanılır; tahmin sürücüde değil istatistik katmanındadır.
Maliyet alanı eklenmez (abonelik CLI'ı, ARCHITECTURE "sıfır API maliyeti").

**Sessiz model düşürme.** Gemini CLI kota baskısında daha küçük modele kendiliğinden geçebilir
(DOĞRULANMADI). Ayrıştırıcı `init`/`stats` içindeki gerçek model kimliğini okur; istenenden
farklıysa `InvokeResult.model` gerçek kimliktir ve bir `warning` olayı ("model düşürüldü: a → b")
yayınlanır. Hata sayılmaz; telemetri gerçek modeli kaydeder (Lab istatistikleri bozulmaz).

### D3 — `InvokeResult.quota_scope` (iki kota türü)
`ErrorKind` **değişmez** (FailureTag, `control_loop`, telemetri eşlemeleri dokunulmaz). Yerine
`contracts/drivers.py`'ye:
```python
QuotaScope = Literal["rate", "window"]
class InvokeResult(BaseModel):
    ...
    quota_scope: QuotaScope | None = None   # yalnız error_kind == "quota_limit" iken anlamlı
```
- `rate`: kısa vadeli hız sınırı (RPM/TPM patlaması) → üstel geri çekilme (D6).
- `window`: abonelik/günlük/5 saatlik pencere → `cooldown_until` (D6).
- `None`: tür anlaşılamadı → K5.

`quota_resets_at` (sağlayıcının bildirdiği sıfırlanma anı) her türde **alt sınırdır**: devre
hiçbir türde bu andan önce yarı açığa geçmez (D6). Claude sürücüsü: `quota_resets_at` varsa
`window`, yoksa `None`. Codex/yerel HTTP: `None`. Bugünle karşılaştırma (bugün her kota
`max(cooldown_on_quota_sec, quota_resets_at − now)`, `pool.py:108-115`):
- `quota_resets_at` **varsa** (ör. yerel HTTP `Retry-After`, `local_http.py:134-136,82`): sunucunun
  verdiği an korunur — `Retry-After: 3600` bugün de yeni kuralda da 3600 s bekletir; **gerileme
  yok**. Yalnız sıfırlama anı `cooldown_on_quota_sec`'ten kısaysa ilk bekleme K5 (b) gereği
  kısalır (ör. `Retry-After: 30` → bugün 900 s, yeni 60 s; sunucunun izin verdiği andan sonra).
- `quota_resets_at` **yoksa**: K5 (b) — ilk beklemeler kısalır (60, 120, … tavan 900 s).

### D4 — Gemini hata sınıflandırması
Girdi: `result.error`/`error` olayı/JSON `error` alanı + stderr (ayrı tutulur, birleştirilmiş
metin yalnız düzenli ifade araması için geçicidir). Sıra önemlidir; metinler DOĞRULANMADI ve
`google_cli.py` içinde sabit tablo olarak tutulur.

| Sinyal | `error_kind` | `quota_scope` | Devre | Döngü etkisi |
| --- | --- | --- | --- | --- |
| `429` / `RESOURCE_EXHAUSTED` + "per minute", "RPM", "rateLimitExceeded" | `quota_limit` | `rate` | aç (geri çekilme) | yedeğe geç |
| "per day", "daily", "quota exceeded … per day", "usage limit" | `quota_limit` | `window` | aç (`cooldown_until`) | yedeğe geç |
| Diğer `429` / "quota" | `quota_limit` | `None` | K5 | yedeğe geç |
| "GEMINI_API_KEY", "set an Auth method", "login", `401`, `UNAUTHENTICATED` | `auth_error` | — | süresiz aç | yedeğe geç; işçi için `infra` (mevcut, `control_loop.py:220`) |
| `403` / `PERMISSION_DENIED` (model erişimi) | `auth_error` | — | süresiz aç | aynı |
| İkili yok / çalıştırılamıyor (`FileNotFoundError`, `PermissionError`) | `unavailable` | — | 60 s aç | yedeğe geç |
| Zaman aşımı (`proc` `exit_code=None`) | `timeout` | — | **açmaz** | `switch_to_fallback` (K6 ADR-001) |
| Çıkış 0, `result`/`response` yok; çıkış 42/53 ya da diğer ≠0 | `crash` | — | açmaz | `switch_to_fallback` |
| Şema eksik | `schema_error` | — | açmaz | `switch_to_fallback` |
| Yalıtım reddi (D1 ön denetim; `workspace_refusal`) | — (çağrılmaz) | — | **etkisiz** | havuz atlar → yedek; aday kalmazsa `unavailable` |

`retryDelay`/"retry in N s" ifadesi bulunursa **her** kota türünde (`rate`, `window`, `None`)
`quota_resets_at = now + N` doldurulur; D6'da bu an her türde alt sınırdır (geri çekilme ya da
pencere süresi daha uzunsa o kullanılır). **Zaman aşımı provider mı infra
mı?** Sağlayıcı düzeyi kabul edilir ama devre açmaz: tek yavaş istem sağlayıcıyı tüm koşulara
kapatmamalı; aynı görevde tekrar ederse ADR-001 K6 (`repeated_fingerprint`) zaten eskale eder.
**Yalıtım reddi = havuz atlaması (A ikinci düzeltme turu):** `ProviderAdapter.workspace_refusal
(workdir) -> str | None` (tabanda varsayılan `None`; diğer sürücüler etkilenmez). `ProviderPool`
aday uygun bulunduktan sonra (devre/yetenek/aile denetimleri) bunu sorar; `None` değilse adayı
**çağırmadan** atlar, `pool.fallback` olayı (`reason: "workspace_refusal"`, `detail`) yayar ve
sonraki adaya geçer. Devre durumuna, `consecutive_failures`'a ve `half_open` deneme bayrağına
**dokunmaz** (deneme hakkı tüketilmez; ret sağlayıcı sağlığı hakkında bilgi değildir). Uygun aday
kalmazsa mevcut "uygun aday yok" (`unavailable`) sonucu döner; nedenler `error_detail`'dedir.
Gerekçe: ret `crash` dönseydi `crash` yedek türü olmadığından havuz doğrudan dönerdi →
denetçi/planlayıcı `INFRA` ile `ESCALATED` olurdu; `half_open` denemesinde ise devre sağlayıcıya
hiç gitmeden kapanırdı. `circuit.py` değişmez (saf kalır).
**CLI yoksa:** açılış reddedilmez (sağlayıcı opsiyoneldir); ilk çağrı `unavailable` → kısa devre
+ yedek. `health_check()` `{binary} --version` çalıştırır (ağ/istem yok); `GET /api/providers/
health` yanıtında `binary_found` bilgisi verilir (D9), böylece UI "kurulu değil" gösterebilir.

### D5 — Saf devre modeli `drivers/circuit.py` ve saat kaynağı
Durum geçişleri saf bir modülde toplanır: I/O, saat, rastgelelik, asyncio yok; yalnız
`contracts/` (ve standart kitaplıktan yalnız `datetime`, `typing`, `dataclasses`, `math`);
`tests/unit/test_import_rules.py` bunu `core/dag.py`'deki gibi kara liste + izin listesiyle
zorlar. (`core/` sürücü katmanını import edemediği ve sürücü katmanı `core/`u import edemediği
için yer `drivers/`'dır.) CLAUDE.md'nin "Mimari kurallar"ına ayrı madde olarak eklenir; `core/`
saf modülleri listesi değişmez.

```python
# contracts/health.py
CircuitState = Literal["closed", "open", "half_open"]
class ProviderHealth(BaseModel):  # model_config = ConfigDict(frozen=True, extra="forbid")
    provider: str
    state: CircuitState = "closed"
    reason: ErrorKind = "none"
    quota_scope: QuotaScope | None = None
    cooldown_until: AwareDatetime | None = None  # UTC'ye çevrilir; open + None ⇒ süresiz (auth)
    consecutive_failures: int = 0                # ge=0
    last_error: str = ""                         # 500 karakterde kırpılır (hata vermez)
    opened_at: AwareDatetime | None = None
    updated_at: AwareDatetime
    permanent: bool  # @property: state == "open" ∧ cooldown_until is None
    def evolve(self, **changes) -> ProviderHealth  # doğrulayarak yeni örnek (tek geçiş yolu)

# drivers/circuit.py (saf)
def on_failure(h, result, cfg, now, *, probe, probe_in_flight=False) -> ProviderHealth
                                                            # yedek türleri → open (D6)
def on_success(h, now, *, probe) -> ProviderHealth          # deneme → closed, sayaç 0
def tick(h, now) -> ProviderHealth                          # open, now ≥ cooldown → half_open
def on_load(h, now, *, max_cooldown) -> ProviderHealth      # açılışta (D7, K3)
def cooldown_for(h, result, cfg, now) -> timedelta | None   # D6
```

**Değişmezlik ve doğrulama (m3).** `ProviderHealth` `frozen=True`'dur (atama `ValidationError`).
Pydantic `model_copy(update=…)` doğrulayıcıları **atlar** (tz'siz tarih, UTC'ye çevirme,
`last_error` kırpma, durum tutarlılığı); bu yüzden `drivers/circuit.py` ve havuz geçişleri
**yalnız** `h.evolve(**değişiklikler)` ile yapar (`model_validate({**h.model_dump(),
**değişiklikler})`); `model_copy` kullanılmaz (C adımı denetiminde aranır). Testler: 900
karakterlik `last_error` → 500; tz'siz `updated_at` → `ValidationError`; `+03:00` → UTC.

**Bilinmeyen alan (ikinci düzeltme turu):** `ProviderHealth` `extra="forbid"`'dır;
`evolve(stat="open")` gibi yazım hataları `ValidationError` verir (eskiden sessizce yutuluyordu).
runs.db satırından yükleme (D7) tam ve yalnız bu sütunlarla yapıldığı için etkilenmez; tabloya
yeni sütun eklenirse önce `ProviderHealth`'e alan eklenmeli (aksi halde yükleme reddedilir — bu
bilinçli: sessiz kayıp yerine görünür hata). **C/D notu:** bu nedenle `RunStore.load_provider_health`
(D7) `SELECT *` değil **açık sütun listesi** kullanır (`SELECT provider, state, reason, …,
updated_at FROM provider_health`); böylece ileride eklenen bir sütun eski kodda yüklemeyi
kırmaz, `ProviderHealth`'e alan eklenene dek yalnız okunmaz.

**Durum tutarlılığı (model doğrulayıcısı, B0'da uygulandı):** `closed` ⇒ `cooldown_until is
None`; `quota_scope ≠ None` ⇒ `reason == "quota_limit"`; `open` ⇒ `reason ∈ {quota_limit,
auth_error, unavailable}` ve süresiz açık (`cooldown_until is None`) yalnız `auth_error`.
`half_open` serbesttir (geçmiş `cooldown_until` ve K3 auth satırı kalabilir). Sonuç: C'nin
`on_success`'i `cooldown_until=None` ve `quota_scope=None` vermek zorundadır; `closed` satırda
`reason` son açılış nedenini (UI için) tutabilir, `quota_scope` ise yalnız `reason` hâlâ
`quota_limit` ise kalabilir.

**Saat.** Saf modül saat okumaz; `now: datetime` parametre alır. Duvar saati **yalnız**
`ProviderPool`'a enjekte edilen `now: Callable[[], datetime]` ile okunur (varsayılan
`lambda: datetime.now(UTC)`, `drivers/pool.py` içinde; sürücü katmanı I/O'ya izinlidir). Mevcut
`clock: Callable[[], float]` (monotonik) parametresi kaldırılır, `quota_resets_at` farkı da aynı
`now` ile hesaplanır (bugünkü karışık saat giderilir). Gerekçe: `cooldown_until` mutlak bir duvar
saati anıdır; yeniden başlatma ve uyku sonrası anlamlı kalan tek saat budur. Testler sahte `now`
verir. **Saat geri/ileri sıçraması:** `cooldown_until - now > max_cooldown` (7 gün) ise yüklemede
ve açarken `now + max_cooldown`'a kırpılır; geri sıçrama bekleme süresini en çok bu sınır kadar
uzatabilir.

### D6 — Durum geçişleri ve bekleme süreleri
```
closed ──(quota/auth/unavailable)──► open ──(now ≥ cooldown_until)──► half_open
  ▲                                   ▲                                   │
  └──────────(deneme başarılı ya da yedek-dışı sonuç)─────────────────────┤
                                      └───(deneme yine quota/auth/unavailable)┘
open(auth, cooldown_until=None) ──(POST reset)──► closed
```
- **Bekleme süresi** (`n = consecutive_failures`, açılışla birlikte artar; `R =
  quota_resets_at − now` saniye, `quota_resets_at` yoksa ya da geçmişteyse `R = 0`):
  - `rate`: `max(min(rate_backoff_base_sec · 2^(n−1), rate_backoff_max_sec), R)`; varsayılan
    60/120 (plan "60–120 sn", K4).
  - `window`: `max(cooldown_on_quota_sec, R)` (bugünkü kural, aynen).
  - `None` (K5 b): `max(min(rate_backoff_base_sec · 2^(n−1), cooldown_on_quota_sec), R)` → R yoksa
    60, 120, 240, 480, 900, 900…
  - **Tavan ve `quota_resets_at`:** `rate_backoff_max_sec`/`cooldown_on_quota_sec` tavanı yalnız
    geri çekilme terimine uygulanır; `R` tavanı aşsa da ona **uyulur** (bugünkü davranış:
    `pool.py:110-115` `max(cooldown, until_reset)` üst sınırsızdır). Tek üst sınır D5'in saat
    sıçraması kırpmasıdır (`max_cooldown` = 7 gün), her türe uygulanır.
  - `unavailable`: 60 s sabit (bugünkü); `quota_resets_at` okunmaz.
  - `auth_error`: süresiz (`cooldown_until=None`), yalnız elle sıfırlama ya da K3.
- **Yarı açık (yeni):** `tick` geçişi `is_open` sorgusunda tembel yapılır. `half_open`'da havuz
  **tek** deneme çağrısına izin verir (bellek içi `probe_in_flight`); diğer çağrılar
  "devre yarı açık (deneme sürüyor)" nedeniyle atlanır ve yedeğe geçer. Deneme sonucu yedek
  türündeyse (`quota_limit`/`auth_error`/`unavailable`) devre yeniden `open` (n+1); değilse
  (`none`, `timeout`, `crash`, `schema_error` — sağlayıcı yanıt verdi ya da sorun kotada değil)
  `closed`. Deneme iptal edilirse (`finally`) bayrak bırakılır, durum `half_open` kalır.
- **Deneme olmayan eski çağrılar (C denetimi notları, cila turunda yazıldı):**
  - (a) Devre açılmadan **önce** başlamış bir çağrı `open` ya da `half_open`'da biterse deneme
    sayılmaz (`circuit._stale_result`): devreyi kapatamaz, sayacı artıramaz; başarı ve yedek dışı
    türler değişiklik yapmaz (`half_open`'ı yalnız deneme kapatır). `auth_error` süresiz `open`'a
    yükseltir. **İstisna (cila turu):** `half_open`'da deneme sürerken (`probe_in_flight`, havuzun
    `_probing` kümesi) gelen eski `auth_error` yükseltme yapmaz, yalnız `last_error`'a yazılır;
    kararı deneme verir (deneme de `auth_error` dönerse devre zaten süresiz açılır). Aksi halde
    ardından gelen başarılı deneme açık devrede yok sayılır ve devre elle sıfırlanana dek
    gereksiz yere kilitli kalırdı. Devre `open` iken (deneme yokken) eski auth yükseltmesi aynen
    kalır. `on_failure`/`on_success`'ta `probe` zorunlu, varsayılansız keyword parametredir.
    **Bilinen sonuç (G notu, kabul edildi):** deneme `timeout`/`crash` dönerse (→ `closed`) ya da
    iptal olursa (→ `half_open` kalır), deneme sürerken yalnız `last_error`'a yazılan eski
    `auth_error` bilgisi **yükseltilmeden düşer**; sonraki gerçek çağrı kimlik sorununu yeniden
    keşfeder (bir çağrı bedeli) ve devre o zaman süresiz açılır.
  - (b) `open`/`half_open`'da eski kota sonucu yalnız `quota_resets_at` hem şimdiden hem mevcut
    `cooldown_until`'dan sonraysa devreyi o ana dek açık tutar/uzatır (sayaç ve `opened_at`
    değişmez); `quota_resets_at` olmayan ya da geçmişte kalan eski kota sonucu ve eski
    `unavailable` yok sayılır.
  - (c) `health()`/`status()` tembel `tick` uygular ve geçişi kirli işaretler; REST yolu bu kirli
    durumu `flush` eder (D ajanı uyguluyor).
  - (d) Yedeği olmayan profillerde deneme sürerken gelen paralel görevler `unavailable` ("devre
    yarı açık (deneme sürüyor)") alır ve kendi deneme haklarını yakar (görev düzeyinde
    `max_attempts`); kabul edildi — deneme kısa sürer, alternatif (bekletme kuyruğu) havuzu
    karmaşıklaştırır.
  - `ProviderStatus.reason` `half_open`'da da devreyi açan nedeni taşır (UI rozeti); yalnız
    `closed`'da boştur.
- **Sayaç sıfırlama (m5):** `closed`'a her geçişte — başarı (`none`), yarı açık denemede yedek
  dışı sonuç (`timeout`, `crash`, `schema_error`) ve elle sıfırlama — `consecutive_failures = 0`,
  `cooldown_until = None`, `quota_scope = None`, `opened_at = None` olur (`reason` ve
  `last_error` UI için kalır; `quota_scope` tutarlılık kuralı gereği temizlenir). Gerekçe:
  sağlayıcı yanıt verdi, sorun kotada değil; bir sonraki kota geri çekilmeyi baştan (60 s)
  başlatır. `closed` durumdayken gelen `timeout`/`crash` sayacı değiştirmez.
- **C adımı için zorunlu ayrıntılar:**
  - `on_failure`, `auth_error` ve `unavailable` dallarında `evolve(..., quota_scope=None)`'ı
    **açıkça** verir. Aksi halde önceki `quota_limit` açılışından kalan `quota_scope` taşınır ve
    D5 tutarlılık doğrulayıcısı (`quota_scope ≠ None ⇒ reason == "quota_limit"`) örneğin
    `half_open(quota_limit, window)` → `open(auth_error)` geçişini reddeder. `quota_limit`
    dalında `quota_scope = result.quota_scope` yazılır (None dahil).
  - `InvokeResult.quota_resets_at` düz `datetime`'dır (tz'li ya da tz'siz gelebilir). Bugünkü
    havuz tz'siz değeri UTC sayar (`drivers/pool.py:111-112`, `replace(tzinfo=UTC)`); C (saf
    `cooldown_for` ya da havuz) bu yorumu aynen korur, yerel saat varsaymaz.
- `ProviderConfig`'e eklenenler: `rate_backoff_base_sec: int = 60 (ge=1)`,
  `rate_backoff_max_sec: int = 120 (ge=1)`; `max < base` reddedilir; `cooldown_on_quota_sec`
  aynen kalır.

### D7 — Kalıcılık: `provider_health` tablosu (runs.db, K2)
`lab/run_store.py` `_MIGRATIONS`'a **3. adım** eklenir (yalnız sona ekleme):
```sql
CREATE TABLE provider_health (
    provider             TEXT PRIMARY KEY,
    state                TEXT NOT NULL CHECK (state IN ('closed','open','half_open')),
    reason               TEXT NOT NULL DEFAULT 'none',
    quota_scope          TEXT CHECK (quota_scope IN ('rate','window')),
    cooldown_until       TEXT,              -- ISO-8601 UTC; NULL + open ⇒ süresiz
    consecutive_failures INTEGER NOT NULL DEFAULT 0,
    last_error           TEXT NOT NULL DEFAULT '',
    opened_at            TEXT,
    updated_at           TEXT NOT NULL
);
```
`RunStore.load_provider_health() -> list[ProviderHealth]` ve
`RunStore.save_provider_health(h: ProviderHealth)` (`INSERT … ON CONFLICT(provider) DO UPDATE`).
Satırlar silinmez; `closed` satır da tutulur (son hata/zaman UI'da görünür).

- **Neden runs.db (plan lab.db diyor):** ARCHITECTURE §8b — yaşam döngüsü/operasyonel durum
  runs.db'de, lab.db yalnız analitik. Kullanıcı analitiği sıfırlamak için lab.db'yi silerse açık
  devreler kaybolmamalı. Ayrıca açılış sırasında runs.db zaten okunuyor (yarım koşu uzlaştırma).
- **Kalıcılık arayüzü:** `drivers/` `lab/`'ı import edemez; `drivers/circuit.py`'de
  `class HealthPersistence(Protocol): load_provider_health(); save_provider_health(h)`. `RunStore`
  bunu yapısal olarak sağlar.
- **Yazma yolu:** yalnız durum geçişlerinde (sık değil). Bellek içi durum süreç içinde tek
  doğruluk kaynağıdır; `ProviderPool._persist(provider)` havuz başına bir `asyncio.Lock` altında
  **o anki** bellek durumunu `asyncio.to_thread(store.save_provider_health, …)` ile yazar. Böylece
  sıralama yarışı olsa bile son yazılan, son durumdur. Yazma hatası koşuyu düşürmez: günlüğe
  yazılır ve `pool.health_persist_failed` olayı yayınlanır (en iyi çaba; bellek durumu geçerli
  kalır).
- **Yeniden başlatmada yükleme:** `api/app.py` açılış sırası `… → RunStore → havuz →
  pool.load_health(store.load_provider_health())` olarak değişir (havuz depodan sonra kurulur).
  `on_load` kuralları: `open` + `cooldown_until ≤ now` → `half_open`; `open` + gelecekte →
  `open` (kırpma D5); `half_open` → `half_open` (deneme bayrağı yok); `open` + `auth_error` →
  K3 (b): `half_open` (ilk ihtiyaçta tek deneme; yine hata → süresiz `open`). Yapılandırmada
  artık olmayan sağlayıcının satırı yok sayılır (silinmez; geri eklenirse durum döner).
  `cooldown_on_quota_sec`'in düşürülmesi var olan `cooldown_until`'i kısaltmaz (elle sıfırlama
  bunun içindir).
- **Çoklu daemon / eşzamanlılık:** aynı `aios_home` için tek örnek kilidi (`daemon.lock`,
  ARCHITECTURE §7) zaten ikinci daemon'ı reddeder → tek yazar. Farklı `aios_home` ile aynı
  `runs_db_path`'i paylaşmak desteklenmez (belgelenir; son yazan kazanır, bozulma olmaz — WAL +
  `busy_timeout`). Süreç içinde havuz tektir (`OrchestratorHub` paylaşır); asyncio tek iş
  parçacığında geçişler atomiktir, `probe_in_flight` yalnız event loop'ta değişir.
- **Gizlilik:** `last_error` `error_detail`'in ilk 500 karakteridir; istem metni hiç saklanmaz.

### D8 — Olaylar
- Havuz olay sözlükleri genişler (köprü `core/agents.py:108-120` değişmeden çalışır):
  `quota.circuit_opened` / `pool.circuit_opened` yüküne `state`, `quota_scope`,
  `cooldown_until` (ISO), `consecutive_failures` eklenir; yeni havuz olay türleri
  `pool.circuit_half_open`, `pool.circuit_closed`, `pool.health_persist_failed` köprüde
  `task.progress` olur. Mevcut `pool.fallback` olayı yalıtım reddinde de yayınlanır
  (`reason: "workspace_refusal"`, ek `detail` alanı; D4).
- `pool.health_persist_failed` (ve günlük uyarısı) sağlayıcı başına yalnız ilk hatada ya da hata
  metni değişince yayınlanır; başarılı yazma bu kaydı sıfırlar (cila turu: kalıcı yazma hatası
  her `invoke`'ta olay üretmesin). Sağlayıcı yine kirli kalır, her `flush` yeniden dener.
- **`OSEvent.event_type` listesi değişmez** (K8 a) → `ui/src/api/events.gen.ts` değişmez.
  Sağlayıcı sağlığı koşudan bağımsız (küresel) bir durumdur ve olay günlüğü `run_id` ister;
  küresel durum REST ile sunulur (D9).

### D9 — REST ve UI
- `GET /api/providers/health` → `ProviderHealthList{server_time, providers: [ProviderHealthView
  {provider, driver, model_family, state, reason, quota_scope, cooldown_until,
  cooldown_remaining_sec, permanent, active, binary_found, last_error, updated_at}]}`.
  `server_time`, istemci saat kaymasına karşı geri sayımın sunucu saatine göre çizilmesi içindir.
  `binary_found` açılışta ve en çok 5 dakikada bir `health_check()` sonucundan önbelleklenir; CLI
  olmayan sürücülerde (`openai_compatible_http`, `mock`) `None`. `cooldown_remaining_sec`
  (`ge=0`) süre yoksa `None`. `active` = şu an çağrı kabul ediyor (`closed` ya da deneme çağrısı
  sürmeyen `half_open`). `updated_at` hiç satır yoksa `None`; `permanent` = `open` + süresiz.
- `POST /api/providers/{provider}/reset` → devreyi `closed` yapar, kalıcılaştırır, güncel görünümü
  döner (404 bilinmeyen sağlayıcı). Token gerekir (mevcut `LocalGuardMiddleware`).
- **Yalıtım reddi (D1 "Çalışma alanı yalıtımı", D4):** worktree'de `.gemini`/`.agents`/`.env`/
  `.geminiignore` bulunduğu için havuz Gemini'yi çağırmadan atlar; devre durumu değişmez (sağlık
  görünümünde `state` değişmez), neden koşu olay akışında `pool.fallback`
  (`reason: "workspace_refusal"`, `detail`) olarak görünür ve havuz yedeğe geçer. Ayrı bir REST
  alanı/UI rozeti **yoktur**.
- **Kullanıcı izin uyarısı (K9 revize, "Riskler" Delik 1):** kullanıcının gemini yapılandırmasında
  plan reddini ezebilecek izinler varsa sürücü çağrıda `warning` olayı yayar; koşu akışında
  `task.progress` (`kind: "warning"`) olarak görünür. REST alanı/UI rozeti ve yeni olay türü
  **yoktur** (K8); eklenti/MCP seçimi sağlık görünümüne yansımaz.
- Modeller `contracts/health.py`'dedir → `npm run gen:types` `schema.gen.ts`'i yeniler,
  `ui/src/api/types.ts` takma ad ekler; `gen:types:check` kapısı bunu korur.
- **UI:** üst çubukta `ProviderHealthBar`: `open`/`half_open` sağlayıcılar için rozet + geri sayım
  (`cooldown_until − server_time`, istemcide saniyelik azalır), `auth_error` için "Giriş gerekli —
  Sıfırla" düğmesi, `binary_found=false` için "kurulu değil". Güncelleme: 30 s yoklama + koşu
  olay akışında `quota.circuit_opened` ya da `pool.circuit_*` görülünce anında yeniden çekme
  (K8). `labels.ts` yeni `pool.*` türleri için Türkçe etiket.

### D10 — `architect_wide_context` profili
- **Tanım:** `routing.yaml` şablonuna `architect_wide_context` profili eklenir (K10 a:
  varsayılan şablonda `claude_cli/opus`, yorum satırında `google_cli/pro` birincil + Claude
  yedek önerisi). `Profile`'a `context_budget_chars: int = 400_000 (ge=1000)` eklenir
  (`contracts/config.DEFAULT_CONTEXT_BUDGET_CHARS`; profil adı sabiti `ARCHITECT_PROFILE`).
  Yalnız mimar çağrısı okur, diğer profillerde etkisizdir (routing policy şeması; planlayıcı JSON
  şeması `PlanProposal` ve `TaskContract` değişmez — ADR-004 §7 ile tutarlı).
- **Rol:** `core/router.py` `Role`'a `"architect"`, `ROLE_PROFILES["architect"] =
  "architect_wide_context"`. Profil tanımlı değilse `UnknownProfile` → orkestratör
  `planner_default`'a düşer (bugünkü `_role_profile` deseni).
- **Ne zaman seçilir (K6 a):** planlama adımında `triage.complexity == "complex"` **ya da**
  `triage.estimated_files > RoutingRules.architect_min_files` (varsayılan 8, `ge=0`) ve profil
  tanımlıysa planlayıcı çağrısı `architect_wide_context` profili + geniş bağlamla yapılır; aksi
  halde bugünkü `planner_default`. Karar saf
  `router.select_planner_profile(policy, triage) -> str` fonksiyonundadır. Çıktı şeması aynıdır
  (`PlanProposal`); mimar ayrı bir ajan türü değil, geniş bağlamlı planlayıcıdır. `.aios/context.md`
  üretimi bu fazda **yoktur** (Faz 7 `ContextSuggestion` ile insan onaylı gelir; K6 seçenek b).
- **6A dilimleyiciyle ilişki (K7 a):** bu fazda dilimleyici **yalnız** mimar çağrısına
  bağlanır (işçi bağlaması ADR-004'teki öneriyle ayrı iştir). `core/orchestrator`
  (`asyncio.to_thread`, I/O'ya izinli katman) worktree yerine ana repo kökünde `git ls-files`
  listesiyle `slice_repo(allowed_paths=["**"], context_files=[], max_context_chars=budget)`
  çağırır; `rendered` metin `planner_prompt(..., repo_map=…)` ile bugünkü 200 satırlık dosya
  listesinin (`_repo_summary`) yerine geçer. 0. halka tüm repo olduğundan bütçe aşımında
  dilimleyici dosyaları imzaya, sonra özete düşürür (ADR-004 §5) — tam istenen "geniş ama
  sınırlı" bağlam. `IndexCache` örneği koşu başına açılır (ADR-004 "Açık işler").
- **Bütçe:** `context_budget_chars` varsayılanı 400 000 karakter (≈100 k token; Gemini'nin büyük
  bağlam penceresinin ~%10'u, Claude Opus için de sığar). `planner_default` alanı taşısa da
  dilimleyicisiz kalır. Mimar çağrısı `read_only` (`plan` kipi) olduğundan model
  gerekirse dosyaları kendi araçlarıyla da okuyabilir.
- **Gizli dosyalar (cila turu, güvenlik):** 0. halka tam içerik taşıdığından izlenen gizli
  dosyalar (`.env` vb.) isteme girerdi. `git ls-files` listesi dilimleyiciye verilmeden proje
  `protected_paths` (varsayılan `.env*`, `.aios/project.yaml`) **ve** varsayılan dışlama listesi
  `REPO_MAP_SECRET_GLOBS` (`**/.env*`, `**/*.pem`, `**/*.key`, `**/id_rsa*`, `**/id_ed25519*`,
  `**/id_ecdsa*`, `**/id_dsa*`, `**/.npmrc`, `**/.pypirc`, `**/.netrc`, `**/.git-credentials`,
  `**/credentials*`, `**/*.p12`, `**/*.pfx`, `**/*.keystore`, `**/*.jks`; G'de genişletildi) ile
  süzülür (`workspace/globs.matches_any`, büyük/küçük harf
  duyarsız). Liste bilerek dar tutuldu (yanlış pozitif tam içeriği düşürür, model dosyayı yine
  kendi araçlarıyla okuyabilir); dilimin dışı dosya listesi (`_repo_summary`) yalnız adları içerir.
- **Harita kaynağı:** liste ana repo index'inden (`git ls-files`), içerik ise ana **çalışma
  ağacından** okunur; ana ağaç kirliyse commit edilmemiş içerik haritaya sızabilir (bilinen
  sınır; Faz 7'de `git show :path`/`HEAD` okumaya geçilebilir).
- **Süre sınırı ve geri düşüşler (cila turu):** dilimleyici `asyncio.wait_for(…, 120 s)` ile
  sınırlanır (`ARCHITECT_SLICE_TIMEOUT_SEC`; iş parçacığı sızıntısı ADR-004 "Açık işler");
  aşım, `git ls-files`/dilimleyici hatası → `task.progress` uyarısı + dosya listesi; boş
  `rendered` → uyarısız dosya listesi. `REVISE_PLAN` turunda harita yeniden üretilmez, aynı
  metin kullanılır.
- **Zaman aşımı (izlenecek):** mimar çağrısı planlayıcının 300 s zaman aşımını kullanır; 400 000
  karakterlik bağlamla bu sınır dar kalabilir — G'nin canlı ölçümüyle gözden geçirilecek.
- **Telemetri (cila turu):** `ExecutionTelemetry.profile_name: str | None = None` (geriye uyumlu)
  eklendi; `core/agents.py` doldurur → mimar (`architect_wide_context`) ve planlayıcı
  (`planner_default`) aynı `role="planner"` altında ayırt edilir. **G:** lab.db göç 2
  (`ALTER TABLE telemetry ADD COLUMN profile_name TEXT`) ile kalıcıdır; eski satırlar `NULL` →
  `None` okunur, `UNPERSISTED_FIELDS` artık boştur (modül yüklenirken `⊆ model_fields` denetlenir).
  `/api/lab` yanıt şeması değiştiğinden `schema.gen.ts` yeniden üretilmelidir (E).

## Plandan sapmalar (`docs/plan-v0.2.md` §6.3)
1. **Tablo yeri:** `lab.db` yerine `runs.db` (D7 gerekçesi, K2). DoD'deki `lab/store.py` →
   `lab/run_store.py`.
2. **`parser_mode` değerleri:** `stream_json | plain_json` yerine CLI'nin kendi adlarıyla
   `stream_json | json | text` (`text`: kullanıcı isteği, token bilgisi yok).
3. **Şema:** plandaki `(provider, state, cooldown_until, last_error, updated_at)`'e `reason`,
   `quota_scope`, `consecutive_failures`, `opened_at` eklenir (geri çekilme ve UI için gerekli).
4. **Ek:** yarı açık durum ve tek deneme kuralı planda yoktur.
5. **Ek:** `.aios/context.md` üretimi 6C'de yok; profil geniş bağlamlı planlayıcı olarak
   kullanılır (K6).

## Sonuçlar
- (+) Üçüncü model ailesi: çapraz aile denetimi (`require_cross_family`) Claude dışı bir aileyle
  mümkün olur (Gemini salt okunur denetçi olabilir).
- (+) Kota durumu yeniden başlatmada korunur; uyku sonrası doğru süre; RPM ile pencere ayrılır,
  yarı açık deneme gereksiz çağrı fırtınasını önler.
- (+) Kullanıcı üst çubukta hangi sağlayıcının neden ve ne kadar süre kapalı olduğunu görür,
  auth sonrası elle sıfırlar.
- (−) Gemini CLI bayrakları ve çıktı şekli sık değişiyor; şablon ve fikstürler bakım ister.
- (−) Gemini bu fazda dosya düzenleyemez (K1 a): işçi olarak kullanılamaz.
- (−) Sürüm düşürme: eski daemon `provider_health` tablosunu yok sayar (`user_version` 3 > 2;
  mevcut `_migrate` yüksek sürümde hiçbir şey yapmaz), `google_gemini_cli` sürücülü config'i
  reddeder.

## Riskler ve açık işler
- **DOĞRULANMADI maddeleri:** `-p` + stdin birleşimi, `stream-json` olay adları, `json` alanları,
  hata metinleri, çıkış kodları (42/53), `-e none` / `-e <ad>` ve MCP izin listesinin canlı
  etkisi (bayrak biçimi paket kodundan doğrulandı, D1), `--skip-trust` davranışı, sessiz model
  düşürme. G adımında `AIOS_LIVE=1` canlı smoke testiyle sabitlenir; uyuşmazlıkta
  varsayılan şablon/ayrıştırıcı güncellenir (kullanıcı yapılandırması `command_template` ile
  beklemeden düzeltebilir).
- **`--skip-trust` ⇒ workspace ayarları (paket kodundan doğrulandı, 0.73.0):** `--skip-trust`
  alanı güvenilir yapar; worktree'deki `.gemini/settings.json` (discoveryCommand, hooks, MCP,
  plan kapatma), `.agents/skills` ve cwd'den köke `.env` dosyaları yüklenirdi, `.geminiignore`
  okuma araçlarını kısıtlardı. Önlem: D1 "Çalışma alanı
  yalıtımı" ön denetimi (gemini hiç başlatılmaz) + ortam temizliği. Kalan risk: denetim ile
  gemini'nin dosyayı okuması arasında aynı worktree'ye eşzamanlı yazan bir süreç (TOCTOU);
  Gemini yalnız okuma kipinde olduğundan kendisi yazamaz, aynı worktree'de paralel işçi
  çalıştırılmamalıdır. `--skip-trust`'ın kaldırılması çıkış 55 verdiği için seçenek değildir
  (D1). Canlı davranış (G) DOĞRULANMADI.
- **K9 revize — kullanıcı kararı (2026-12-14, bağlayıcı; gemini 0.73.0 paket kodundan
  doğrulandı):** kişisel ayarlar ve notlar açık; eklentiler ve MCP sunucuları varsayılan kapalı,
  kullanıcının `gemini_extensions`/`gemini_mcp_servers`'a adını yazdıkları açık; repo içi
  yalıtım sürer (D1). Kabul edilen sonuçlar ve kalan riskler:
  - **Plan kipi politikası (araç çağrıları):** `policies/plan.toml` `toolName="*"` için
    `deny` (öncelik 40 → 1.040); MCP `readOnlyHint` kuralı yalnız `interactive=true`'da
    `ask_user`; başsızda varsayılan karar `DENY` ve `ASK_USER` → `DENY`
    (`chunk-ZNXJHYID.js:384395`). MCP `trust`, `mcp.allowed` ve
    `mcp.autoAllowInHeadless` kuralları `modes: nonPlanModes` ile plan kipini dışlar
    (`:387791`, `:387885`, `:387898`, `:387913`). Extension TOML'larındaki `allow` kuralları
    atılır. ⇒ Seçilen MCP/eklenti **araç çağrıları** da plan kipinde varsayılan olarak reddedilir.
  - **Delik 1 — kip filtresiz kullanıcı izinleri (uyarı eklendi):** `tools.allowed` (`:387855`,
    `modes: void 0`, öncelik 4.3), `policyPaths` ayarı ve kullanıcı politika dizini
    `~/.gemini/policies/*.toml` (kullanıcı katmanı 4.x, `:387641`, `getPolicyDirectories`
    `:387635`) kip belirtmeyen `allow` kurallarıyla plan reddini (1.040) ezer (`ruleMatches`
    `:383817`: `modes` yoksa her kipte geçerli); bu yolla MCP araçları, `run_shell_command` ya da
    `write_file` plan kipinde onaysız çalışabilir. **Karar:** kullanıcının kendi yapılandırması
    olduğu için engellenmez; sürücü her çağrıda (yalnız `on_event` verilmişse) bunların
    **varlığını** denetler (`drivers/google_cli.user_permissive_config`: `settings.json`'da boş
    olmayan `tools.allowed` / `policyPaths` anahtarı — JSONC yorumları atılarak çözümlenir, olmazsa
    sondaki virgüller temizlenip bir kez daha denenir — ve `policies/` altında `.toml` düzenli
    dosyası; dizin mutlak `$GEMINI_CLI_HOME/.gemini` ya da `~/.gemini`) ve
    varsa `NormalizedEvent(kind="warning")` yayar; köprü bunu mevcut `task.progress` olayı olarak
    koşu akışına taşır (yeni `OSEvent` türü yok — K8). Uyarı yalnız sabit etiketleri taşır
    (`settings.json tools.allowed`, `settings.json policyPaths`, `policies/*.toml`); dosya içeriği
    döndürülmez/loglanmaz; okunamayan/bozuk dosya sessizce atlanır. Cila turu: okuma 1 MiB
    tavanlıdır (`USER_SETTINGS_MAX_BYTES`), dosya `O_RDONLY|O_NONBLOCK` ile açılıp açılan
    tanımlayıcıda `fstat` + `S_ISREG` denetlenir (G; FIFO/aygıt/dizin ve hedefi düzenli dosya
    olmayan sembolik bağ atlanır — denetimden sonra FIFO'ya çevrilen dosya da `open`'ı bloklamaz), beklenmeyen her hata yutulur ve çağrıdaki uyarı adımı da korunur: uyarı mantığı
    `invoke`'u asla düşürmez. Neden çağrıda, `health_check`'te
    değil: `health_check` yalnız `bool` döner, olay yolu yoktur; çağrı başına maliyet bir küçük
    dosya okuma + bir dizin listesidir (`asyncio.to_thread`). Kalan risk: kullanıcı ayarı
    çağrılar arasında değişebilir; uyarı bilgi amaçlıdır, engellemez.
  - **Delik 2 — onay kipinden bağımsız süreç başlatma (seçilenler için kabul edildi):** (i)
    eklenti hook'ları (`processHooksFromConfig` `:384740` `extension.isActive && extension.hooks`;
    `hooksConfig.enabled` varsayılanı `true`) `executeCommandHook` ile kabukta çalışır
    (`:385038`), politika motorundan geçmez; (ii) MCP stdio sunucuları başlangıçta süreç olarak
    başlatılır (`:392197`) ve kendi yetkileriyle her şeyi yapabilir; (iii) eklentilerin kendi MCP
    sunucuları ve hook'ları aynı şekilde. Varsayılan (boş liste) bunların hiçbiri çalışmaz; kullanıcı
    adını yazdığı bileşenler için K1 istisnasını kabul etmiştir.
  - **Kullanıcının kendi kodu (kabul edildi):** kullanıcı `settings.json` hook'ları (aynı
    `:385038` yolu) ve `tools.discoveryCommand` (başlangıçta `spawn`, `:335730`) onay kipinden
    bağımsız kabuk çalıştırır; kullanıcının `~/.gemini/settings.json`'ında `general.plan.enabled:
    false` varsa plan kipi `default`'a düşer (başsızda `ASK_USER` → `DENY`; Delik 1 hariç yazma yine
    reddedilir). `tools.callCommand` araçları (`discovered_tool_*`) başsızda `deny`'dir
    (`policies/discovered.toml`), Delik 1 hariç. Kaynak kullanıcının kendisidir; bedeli
    tekrarlanabilirlik/token/gizlilik kaybıdır (kullanıcı kabul etti).
- **Kabuk aracı:** `plan` kipinin kabuk/ağ araçlarını kapattığı varsayılıyor (DOĞRULANMADI);
  doğrulanana dek Gemini yalnız triage/planlayıcı/denetçi/mimar rollerindedir.
- **Kota metinleri yerelleştirilmiş/değişken:** tür anlaşılamazsa K5 güvenli tarafta kalır.
- Faz 7A `PrioritySemaphore` ve gölge deneyleri `ProviderHealth.state`'i okuyacak ("baskı altında
  ise gölge atlanır"); bu ADR'nin sözleşmesi buna hazırdır.

## Test stratejisi
Gerçek CLI'ye bağlı **hiçbir** zorunlu test yoktur.
- **Fikstürler** (`tests/fixtures/gemini_*`): `stream_success.jsonl`, `stream_delta.jsonl`,
  `stream_quota_rpm.jsonl`, `stream_quota_daily.jsonl`, `stream_auth.jsonl`,
  `stream_model_downgrade.jsonl`, `stream_noise.jsonl` (JSON olmayan satırlar), `json_success.json`,
  `json_error.json`, `text_success.txt`, `stderr_*.txt`. Ayrıştırıcılar ve D4 tablosu saf
  fonksiyon olarak birim testlenir.
- **Sahte ikili** (`tests/fixtures/bin/fake_gemini.py`): testte `tmp_path`'e `#!<sys.executable>`
  satırıyla yürütülebilir sarmalayıcı yazılır, `ProviderConfig.binary` buna işaret eder.
  `FAKE_GEMINI_SCENARIO` ortam değişkeniyle fikstürü stdout'a, `stderr_*`'ı stderr'e basar, verilen
  çıkış kodunu döner, `sleep` senaryosunda zaman aşımını tetikler; aldığı argv ve stdin'i bir
  dosyaya yazar. Doğrulananlar: istem argv'de yok, stdin'de; şablon yer tutucuları; kip →
  `--approval-mode plan`; stdout/stderr ayrımı (stderr'deki JSON çıktı sayılmaz); zaman aşımında
  süreç grubu öldürülür (sahte ikili torun süreç açar, PID dosyasıyla kontrol); ikili yok →
  `unavailable`.
- **Saf devre** (`test_circuit.py`): tüm geçişler, geri çekilme dizisi (60, 120, 120…), `window`
  + `quota_resets_at`, `None` (K5) + `quota_resets_at` tavanı aşan (ör. 3600 s → 3600) ve kısa
  (30 s → 60) durumlar, `rate` + `quota_resets_at`, yarı açıkta `timeout` → `closed` ve sayaç 0,
  geçişlerin `evolve` ile yapıldığı (doğrulayıcı tetiklenir), auth süresiz, `on_load` kuralları (süresi geçmiş → half_open,
  kırpma, auth → K3), saflık (import kuralı).
- **Havuz** (`test_pool.py` güncellenir): sahte `now`; yarı açıkta tek deneme (iki eşzamanlı
  çağrıdan biri atlanır), deneme iptalinde bayrak bırakma, kalıcılık sahte `HealthPersistence` ile
  (sıra yarışı: son yazılan = son durum), yazma hatası koşuyu düşürmez.
- **Depo** (`test_run_store`/yeni): 2→3 göç (var olan runs.db verisi korunur), upsert, tarih
  biçimi.
- **Yapılandırma:** şablon doğrulama (bilinmeyen yer tutucu, `{prompt}`, `{binary}` başta değil,
  `{output_format}` eksik, dönüşüm/biçim belirteci, yer tutucu biçimi, yasak güvenlik bayrakları
  uzun/kısa/birleşik/camelCase/`no-` biçimleriyle, model kimliği deseni) → `ConfigError`; `_DRIVER_CAN_EDIT`; `validate_cross` mimar profili.
- **API:** `GET /api/providers/health`, `POST …/reset` (404, token), `server_time`.
- **E2E (DoD):** `create_app` iki kez aynı `aios_home`/runs.db ile; ilk açılışta sahte gemini
  `window` kotası döndürür → devre açılır → daemon kapanır → yeniden açılır → `GET` aynı
  `cooldown_until` ile `open`; sahte `now` ileri alınır → `half_open` → sahte ikili başarılı →
  `closed` ve tablo güncel. Ayrıca mimar profili: `complex` triage → planlayıcı çağrısı mimar
  profiliyle ve dilimlenmiş repo haritasıyla yapılır (MockAdapter istem içeriğini kaydeder).
- **UI:** `ProviderHealthBar` (geri sayım `server_time`'a göre, sıfırla düğmesi), `labels.ts`.
- **Canlı (opsiyonel, `AIOS_LIVE=1`):** `tests/live/test_live_smoke.py`'ye Gemini durumu
  (`read_only`, şemalı kısa yanıt; varsayılan şablonun canlı doğrulaması).

### DoD
1. [x] Sahte ikiliyle sürücü smoke: üç `parser_mode`'da başarı; RPM / günlük / belirsiz kota; auth;
   zaman aşımı; ikili yok — her biri D4 tablosundaki `error_kind`/`quota_scope` ile
   (`tests/unit/test_google_cli.py`; uçtan uca planlayıcı/denetçi rolü, argv/stdin, kota → yedek,
   yalıtım reddi, `workspace_write` aday değil: `tests/e2e/test_e2e_google.py`).
2. [x] Yeniden başlatma testi: açık devre `cooldown_until` ile korunur; süre dolunca yarı açık → tek
   deneme → kapalı (`tests/e2e/test_e2e_provider_health.py`: `create_app` iki kez aynı runs.db).
3. [x] `GET /api/providers/health` ve UI üst çubuğu geri sayımı gösterir; `reset` çalışır (REST:
   `tests/api/test_providers.py` + e2e; UI: E adımı, `ProviderHealthBar` testleri).
4. [x] Mimar profili K6 koşulunda seçilir, bütçe aşılmaz (`estimated_chars ≤ budget`)
   (`tests/integration/test_architect_planning.py`, `tests/e2e/test_e2e_architect.py`).
5. [x] CLAUDE.md kalite kapılarının tümü yeşil (2190b12 sonrası, ana oturum koştu): daemon
   1378 passed; ui 189 passed + `build` + `gen:types:check` güncel; desktop `cargo fmt --check`,
   `clippy -D warnings`, `cargo test` (16 + 19) yeşil.

## Kararlar (kullanıcı onayı 2026-12-14)

Kullanıcı on kararın hepsinde önerilen seçeneği onayladı; K9 aynı gün kullanıcı kararıyla revize
edildi. Yukarıdaki Dn kararları bunlara göre kesinleşti.

| No | Seçim | Karar | Uygulandığı yer |
| --- | --- | --- | --- |
| K1 | (a) | Gemini yalnız okuma kiplerinde (planlayıcı/denetçi/mimar/triage); yazma yok | D1 |
| K2 | (a) | `provider_health` runs.db'de | D7 |
| K3 | (b) | auth ile süresiz açık devre yeniden başlatmada yarı açık yüklenir, tek deneme | D7 |
| K4 | (a) | Dakikalık hız sınırı 60 → 120 s, tavan 120 s | D6 |
| K5 | (b) | Türü belirsiz kota: 60 s'den ikiye katlanarak, tavan 900 s | D6 |
| K6 | (a) | Mimar profili `complex` triage ya da tahmini dosya > 8 iken planlayıcının yerine | D10 |
| K7 | (a) | 6A dilimleyici yalnız mimar çağrısında, 400 000 karakter bütçe | D10 |
| K8 | (a) | UI 30 s yoklama + kota olayında anında yenileme; OSEvent tür listesi değişmez | D8, D9 |
| K9 | revize | K9 (revize, kullanıcı onayı 2026-12-14): kişisel ayarlar/notlar açık; eklentiler ve MCP varsayılan kapalı, kullanıcının adını yazdıkları açık (bu bileşenler için K1 istisnası kullanıcıca kabul edildi); repo içi yalıtım sürer | D1, Riskler |
| K10 | (a) | Şablonda Google yorum satırı; mimar profili Claude Opus ile tanımlı | D10 |

### Değerlendirilen alternatifler
- **K1** (b) `auto_edit` + kabuk/ağ yasaklayan geçici `--policy`: kabuk aracının gerçekten
  kapandığı canlı doğrulanmadı ("işçiye Bash verilmez"). (c) `allow_edit` bayrağı: aynı risk
  yalnız varsayılan kapalı kalır; doğrulama olmadan bayrak sunmak yanlış güven verir.
- **K2** (b) lab.db (plandaki yer): lab.db analitiktir ve silinebilir; operasyonel durum
  runs.db'de (ARCHITECTURE §8b).
- **K3** (a) yalnız "Sıfırla" ile: yeniden başlatma çoğunlukla giriş düzeltildikten sonra
  yapılır, kullanıcıya gereksiz adım. (c) tamamen temizle: tek ucuz deneme yerine tüm bekleyen
  çağrılar giriş yapılmamış sağlayıcıya gider.
- **K4** (b) 30 → 240 s, tavan 300 s: RPM pencereleri dakikalıktır, uzun tavan gereksiz bekletir.
  (c) sabit 60 s: art arda gelen sınırlarda geri çekilmez.
- **K5** (a) her belirsiz kotada 900 s: dakikalık sınırda gereksiz 15 dk kapalı kalır. (c) tavan
  120 s: gerçekten günlük kotaysa sağlayıcıyı sürekli yoklar.
- **K6** (b)/(c) `.aios/context.md` üretimi: yeni uç/ekran ister; Faz 7 `ContextSuggestion` ile
  insan onaylı gelir. (d) yalnız tanım: DoD'deki geniş bağlam kullanımı ölçülemez.
- **K7** (b) mimar dosyaları kendisi okusun: deterministik değil, token sınırsız. (c) tüm roller:
  işçi akışına dokunur, kapsam büyür ve ayrı denetim ister (ADR-004 önerisi ayrı iş).
- **K8** (b) küresel WS olayı `provider.health_changed`: `run_id`'siz olay için zarf ve
  `events.gen.ts` değişir; küresel durum koşu olay günlüğüne karışır.
- **K9** (eski a — ilk onay, revizyonla değişti) eklentiler, MCP ve kullanıcı GEMINI.md/ayarları
  kapalı: `-e none` + `__aios_none__` eklenti/MCP'yi kesiyordu ama kullanıcı ayarlarını (hook,
  `discoveryCommand`, `tools.allowed`) zaten kesemiyordu (system kapsamı root ister); kullanıcı
  kişisel ayarlarını ve seçtiği eklenti/MCP'leri istedi. (eski b) her şey açık (eklenti/MCP dahil
  tümü): seçilmemiş eklenti hook'ları ve MCP sunucuları her çağrıda süreç başlatırdı (Delik 2);
  "seçtiklerim açık" bunu yalnız adı yazılanlarla sınırlar. **`GEMINI_CLI_HOME` yalıtımı
  (uygulanmadı):** daemon'a ait bir dizin (`0700`) + orada daemon'un yazdığı
  `.gemini/settings.json` (`0600`; kullanıcı kapsamı) kullanıcının `~/.gemini/settings.json`,
  `GEMINI.md`, eklenti ve hook'larını tümüyle keser (`homedir()` → `chunk-ZNXJHYID.js:261774`).
  Workspace katmanı kullanıcıdan yüksek olduğundan ayrıca alanın güvenilmez olması gerekir:
  `GEMINI_CLI_TRUST_WORKSPACE=false` (`--skip-trust` kaldırılır) + o ayar dosyasında
  `security.folderTrust.enabled=false` (yoksa çıkış 55; `checkPathTrust` ortam değişkenini klasör
  güveninden önce okur, `chunk-ZNXJHYID.js:380298`). Engeller: OAuth kimliği
  `~/.gemini/oauth_creds.json` ve `google_accounts.json`'dadır, `security.auth.selectedType`
  kullanıcı ayarındadır → daemon dizininde yoktur; kimlik bilgileri **kopyalanmaz** (yalnız
  sembolik bağ ya da `GEMINI_API_KEY`/Vertex ortamı seçenektir; belirteç yenilemesinin bağı
  koruyup korumadığı DOĞRULANMADI). `folderTrust` kapalıyken bazı yollar `!folderTrustEnabled ||
  trusted` koşuluyla proje `agents/`/`commands/`'ı yine yükler (`chunk-ZNXJHYID.js:363042`,
  `chunk-O37JZ627.js:33512`). Kullanıcının kişisel ayarlarını da kestiği için K9 revizyonuyla
  çelişir. (root) `/Library/Application Support/GeminiCli/settings.json`: kullanıcının
  etkileşimli gemini kullanımını da etkiler, `sudo` ister.
- **K10** (b) Google etkin gelsin: Gemini kurulu/girişli olmayan makinede her mimar çağrısı önce
  `unavailable` + yedek olur; `validate_cross` tanımsız sağlayıcıya başvuran profili reddettiği
  için yorum satırı en güvenli varsayılandır.

## Ek / devralınanlar (Faz 6B denetiminden kalan iki küçük not)
Her ikisi de `workspace/integrator.py`'dedir ve bu fazın **D** adımına (aşağıda) aittir; C adımı
(havuz) dokunmaz.
1. **`apply_to_staging` çakışma yolu korumasız** (`workspace/integrator.py` ~104-109):
   `_conflict_files` (ve ardından `_empty_pick_in_progress`) bir `GitError`/`OSError` yükseltirse
   `cherry-pick --abort` ve `reset_staging` atlanır; staging ağacı yarım cherry-pick durumunda
   kalır. `carry_over`'daki `try/finally` deseni uygulanır: cherry-pick başarısızsa geri alma
   (`--abort` + `reset_staging`) her yolda çalışır, sınıflandırma (`conflict`/`empty`/
   `StagingError`) geri almadan sonra döner.
2. **`finally` içindeki temizlik hatası asıl hatayı maskeleyebilir** (`carry_over` `reset
   --hard`/`clean -fdq`, ve 1. maddedeki yeni `finally`): asıl istisna varken temizlik de
   başarısız olursa yükselen, temizlik hatası olur ve asıl neden kaybolur. Asıl hata korunur:
   temizlik hatası asıl istisna varsa günlüğe/`add_note` ile eklenir ve asıl istisna yeniden
   yükseltilir; asıl hata yoksa temizlik hatası olduğu gibi yükselir. Testleri
   `tests/integration/test_staging.py`'dedir (D adımına aittir). **G:** `_cleanup` her adımı ayrı
   `try` içinde çalıştırır (ilk hatada durmaz: `reset --hard` başarısız olsa da `clean`, `--abort`
   OSError verse de `reset_staging` çalışır); hatalar toplanır — asıl hata yoksa ilki yükselir,
   diğerleri ona not olur; asıl hata varsa hepsi not olur.

## Uygulama adımları (dosya sahipliği çakışmaz)
Yollar `daemon/` (Python) ve `ui/` altına görelidir; `src/aios_daemon/` öneki atlanmıştır.

- **B0 — sözleşmeler + yapılandırma** (bağımlılık yok). Dosyalar: `contracts/drivers.py`,
  `contracts/config.py`, `contracts/health.py` (yeni), `config/loader.py`,
  `config_templates/{app,routing}.yaml`, `tests/unit/test_contracts.py`,
  `tests/unit/test_config_loader.py`; belgeler: bu ADR, `docs/ARCHITECTURE.md` (yalnız ADR
  referansı), `CLAUDE.md`. İçerik: `QuotaScope`, `InvokeResult.quota_scope`; `DriverName +=
  google_gemini_cli`; `ProviderConfig.command_template/parser_mode/rate_backoff_*` + şablon
  doğrulaması (`command_template_errors`, `COMMAND_TEMPLATE_PLACEHOLDERS`); `ParserMode`;
  `Profile.context_budget_chars`; `RoutingRules.architect_min_files`; `ARCHITECT_PROFILE`;
  `CircuitState`, `ProviderHealth`, `ProviderHealthView`, `ProviderHealthList`;
  `_DRIVER_CAN_EDIT`; şablonlar (K10).
- **A — Google sürücüsü** (B0'dan sonra, C ve F ile paralel). Dosyalar: `drivers/google_cli.py`,
  `drivers/claude_cli.py` (yalnız `quota_scope="window"` ataması), `tests/unit/test_google_cli.py`,
  `tests/unit/test_claude_cli.py`, `tests/fixtures/gemini_*`, `tests/fixtures/bin/fake_gemini.py`,
  `tests/live/test_live_smoke.py`. İçerik: D1, D2, D4.
- **C — saf devre + havuz** (B0'dan sonra, A ve F ile paralel). Dosyalar: `drivers/circuit.py`
  (yeni, saf), `drivers/pool.py`, `tests/unit/test_circuit.py`, `tests/unit/test_pool.py`,
  `tests/unit/test_import_rules.py`. İçerik: D5, D6, D7'nin havuz tarafı (`HealthPersistence`,
  `load_health`, `_persist`, `probe_in_flight`, `now` enjeksiyonu, `clock` kaldırılır), D8 olay
  yükleri. `drivers/registry.build_pool`'un `clock` parametresi D'ye aittir; C, `ProviderPool`
  imzasını değiştirirken registry'yi derlenir tutacak en küçük düzeltmeyi D'ye not olarak bırakır
  (ya da geçiş için `ProviderPool`'da `clock` yerine `now` anahtar sözcüğünü kabul eder).
- **F — mimar profili** (B0'dan sonra, A ve C ile paralel). Dosyalar: `core/router.py`,
  `core/orchestrator.py`, `core/agents.py`, `core/prompts.py`, `tests/unit/test_router.py`,
  `tests/unit/test_agents.py`. İçerik: D10 — `Role += architect`, `ROLE_PROFILES`,
  `select_planner_profile`, planlayıcıda dilimleyici bağlaması (`asyncio.to_thread(slice_repo
  …)`), `planner_prompt(repo_map=…)`.
- **D — depo + bağlama + API + devralınanlar** (A ve C'den sonra). Dosyalar:
  `lab/run_store.py`, `drivers/registry.py`, `api/app.py`, `api/deps.py`,
  `api/routes_providers.py` (yeni), `workspace/integrator.py`, `tests/api/test_providers.py`
  (yeni), `tests/unit/test_registry.py`, `tests/unit/test_run_store*.py`,
  `tests/integration/test_staging.py`. İçerik: D7 göç 3 + yöntemler;
  `BUILDERS["google_gemini_cli"]`; `build_pool(now=…)`; açılış sırası (store → pool →
  `load_health`); `binary_found` önbelleği; REST uçları; "Ek / devralınanlar" 1–2.
- **E — UI** (D'nin OpenAPI çıktısından sonra; bileşen iskeleti D ile paralel başlayabilir).
  Dosyalar: `ui/src/api/{schema.gen.ts,types.ts,client.ts}`,
  `ui/src/components/ProviderHealthBar.tsx` (+test), `ui/src/App.tsx`, `ui/src/lib/labels.ts`
  (+test). İçerik: D9 UI; `npm run gen:types`.
- **G — uçtan uca DoD + belgeler** (D, E, F'den sonra). Dosyalar:
  `tests/e2e/test_e2e_provider_health.py` (yeni), `tests/e2e/test_e2e_architect.py` (yeni),
  `docs/ARCHITECTURE.md` (§8/§8b/§9 içerik güncellemesi), bu ADR'nin "Uygulama durumu" bölümü.
  İçerik: DoD 1–4; canlı smoke (kullanıcı makinesinde, opsiyonel).

Paralellik: B0 → (**A**, **C**, **F** aynı anda) → **D** (A ve C'yi bekler) → **E** (D'nin OpenAPI
çıktısını bekler) → **G** en son. Denetim her adımdan sonra taze alt ajanla yapılır (CLAUDE.md).

## Uygulama durumu
- **B0 (2026-12-14):** `contracts/drivers.py` `QuotaScope`, `InvokeResult.quota_scope`;
  `contracts/config.py` `DriverName += "google_gemini_cli"`, `ParserMode`,
  `COMMAND_TEMPLATE_PLACEHOLDERS`, `TEMPLATED_DRIVERS`, `command_template_errors`,
  `ProviderConfig.{rate_backoff_base_sec, rate_backoff_max_sec, command_template, parser_mode}` +
  model doğrulayıcısı, `Profile.context_budget_chars`, `RoutingRules.architect_min_files`,
  `ARCHITECT_PROFILE`, `DEFAULT_CONTEXT_BUDGET_CHARS`; `contracts/health.py` (yeni)
  `CircuitState`, `ProviderHealth` (`permanent` özelliği, UTC normalleştirme, `last_error`
  kırpma), `ProviderHealthView`, `ProviderHealthList`, `LAST_ERROR_MAX_CHARS`;
  `config/loader._DRIVER_CAN_EDIT["google_gemini_cli"] = False`; şablonlar (K10). Henüz REST ucu
  olmadığından `schema.gen.ts` değişmedi (E'de yenilenir). `google_gemini_cli` sürücülü
  yapılandırma D'ye dek `UnknownDriverError` ile açılmaz.
- **B0 düzeltme turu (2026-12-14, bağımsız denetim):** M1 — `{approval_mode}` yer tutucusu
  kaldırıldı; `GOOGLE_ENFORCED_ARGS` (sürücü her çağrıda ekler; A üçüncü turunda
  `google_enforced_args(...)` oldu) ve
  `GOOGLE_DEFAULT_COMMAND_TEMPLATE` (`--model={model}` biçimi) `contracts/config.py`'de; şablonda
  güvenlik bayrakları, dönüşüm/biçim belirteçli ve gömülü yer tutucular reddedilir (D1). M2 —
  `quota_resets_at` her kota türünde alt sınır, tavan yalnız geri çekilmeye (D3, D4, D6). m2 —
  Google model kimliği deseni. m3 — `ProviderHealth` `frozen` + `evolve` (D5). m4 — görünüm ve
  liste tarihleri `AwareDatetime` + UTC. m5 — `closed`'a geçişte sayaç sıfırlama (D6). nit —
  `ProviderHealth` durum tutarlılığı doğrulayıcısı (D5); ARCHITECTURE §12'ye `drivers/circuit.py`
  saflık maddesi.
- **B0 ikinci düzeltme turu (2026-12-14, bağımsız denetim):** MAJOR — şablon bayrak kuralı kara
  listeden izin listesine çevrildi (`TEMPLATE_ALLOWED_FLAGS`, tam eşleşme; `--`, birleşik kısa
  kümeler ve `-` ile başlayan ayrı değer öğeleri reddedilir; kara liste kaldırıldı) (D1 kural 5).
  minor — `ProviderHealth` `extra="forbid"`; `evolve` bilinmeyen anahtarda hata verir (D5). nit —
  C için `on_failure`'da `quota_scope=None` ve tz'siz `quota_resets_at` = UTC notları (D6).
- **B0 üçüncü düzeltme turu (2026-12-14, bağımsız denetim):** MAJOR — bayrak izin listesi
  `-` ile başlamayan öğeleri serbest bıraktığı için alt komut seçimine (`mcp add …`,
  `extensions install …`, `hooks`, `skills`) ve tek başına `{model}`'e açıktı; şablon **sabit
  dilbilgisine** indirildi (`TEMPLATE_SLOT_FLAGS`, tek geçişli ayrıştırıcı; konumsal öğe yok,
  yuvalar en fazla bir kez, `{model}` zorunlu, kontrol karakteri yasak; `TEMPLATE_ALLOWED_FLAGS`
  kaldırıldı) (D1 kural 1–5). "Başa koyma alt komutu kırar" gözlemi düzeltildi; `strict`
  gözlemi A adımında yeniden düzeltildi (bundle `.strict()` çağırır: bilinmeyen bayrak çıkış 1,
  konumsal öğe/alt komut engellenmez).
  minor — D5 sözde kodunda `extra="forbid"`; `load_provider_health` açık sütun listesi notu.
- **A (2026-12-14, main'e birleşti, febaa4e):**
  `drivers/google_cli.py` `GoogleCliAdapter` (D1, D2, D4), sahte ikili + fikstürler, `claude_cli`
  `quota_scope="window"`, `binary` yol kuralı, canlı smoke (`AIOS_LIVE=1`, varsayılan atlanır).
  - **Düzeltme turu:** çalışma alanı yalıtımı (`workspace_hazards`: `.gemini`, `.env`; gemini
    hiç başlatılmaz), daemon'a ait system ayar dosyasının çalışmadığı kanıtı, ortam temizliği +
    `GEMINI_FORCED_ENV`, `retryDelay` 7 gün kırpma, günlük kota önceliği, dar kimlik ifadeleri.
  - **İkinci düzeltme turu:** `ProviderAdapter.workspace_refusal` + havuz atlaması
    (`pool.fallback`, `reason: "workspace_refusal"`), `.agents` ve `.geminiignore` reddi,
    `health_check` `HEALTH_CHECK_CWD = /`; K9 revizyon talebi o turda K1 ile çeliştiği için
    beklemeye alındı.
  - **Üçüncü düzeltme turu (K9 revize, kullanıcı kararı):** `ProviderConfig.gemini_extensions` /
    `gemini_mcp_servers` + ad doğrulaması; `GOOGLE_ENFORCED_ARGS` sabiti →
    `google_enforced_args(extensions, mcp_servers)` (+ `GOOGLE_BASE_ENFORCED_ARGS`); ortam tablosu
    (kişisel tercihler korunur, göreli yol değişkenleri kaldırılır: `GEMINI_PATH_ENV`); Delik 1
    uyarısı (`user_permissive_config`); `app.yaml` yorum örneği. `drivers/registry`'deki
    `BUILDERS["google_gemini_cli"]` D'ye aittir: iki alanı `GoogleCliAdapter(gemini_extensions=…,
    gemini_mcp_servers=…)` olarak geçirmelidir.
- **C (main'e birleşti, 9d733ab):** `drivers/circuit.py` (saf), havuz entegrasyonu, kalıcılık
  protokolü, D8 olay yükleri; düzeltme turu (half_open'da deneme olmayan eski çağrı, flush iptal
  güvenliği).
- **F (main'e birleşti, 128ba04):** `architect_wide_context` profili, `select_planner_profile`,
  6A dilimleyicinin mimar çağrısına bağlanması.
- **Cila turu (2026-12-14, önceki denetimlerin minor/nit notları):** devre — deneme sürerken eski
  `auth_error` yalnız `last_error`'a yazılır (D6 a), `probe` zorunlu parametre,
  `pool.health_persist_failed` tekilleştirme (D8); Google sürücüsü — `GEMINI_CLI_HOME` yalnız
  mutlak (D1 tablo), ham değer denetimi, `user_permissive_config` sertleştirme (Delik 1),
  eklenti/MCP seçimi notu (D1, `app.yaml`); mimar — gizli dosya süzgeci, dilimleyici süre sınırı,
  boş harita geri düşüşü, `ExecutionTelemetry.profile_name` (D10).
- **D (main'e birleşti, 0d0ef24 / de28d50):** runs.db göç 3 + `RunStore.{load,save}_provider_health`
  (açık sütun listesi), `BUILDERS["google_gemini_cli"]`, `build_pool(now=…, persistence=…)`,
  açılış bağlaması, `api/binary_cache.py`, `api/routes_providers.py`, "Ek / devralınanlar" 1–2.
  Uygulama notları:
  - **Açılış/kapanış bağlaması:** `PoolFactory = Callable[[AppConfig, Mapping[str, str],
    PoolWiring], ProviderPool]`; `PoolWiring(now, persistence)` (frozen dataclass) — fabrika
    ikisini `ProviderPool`'a geçirmelidir (geçirmeyen test fabrikası kalıcılıksız havuz kurar).
    `create_app(now=…)` aynı saati havuza, Google sürücüsüne (`build_pool` → `build_adapter(now=…)`,
    G) ve REST `server_time`'a verir. Sıra: kilit → yapılandırma → RunStore/LabStore → havuz →
    `load_health` → `await flush()` → `binary_found` ilk turu arka planda → reconcile → token.
  - **`binary_found`** (`api/binary_cache.BinaryCache`): CLI sürücülerinde `health_check()`
    (`{binary} --version`) açılışta bir kez arka planda paralel koşar; ilk GET bu turu bekler (None
    değil gerçek değer); sonuç 5 dk (`BINARY_CHECK_TTL_SEC`) eskiyse GET eski değeri hemen döner ve
    arka planda tek yenileme başlatır (aynı anda en çok bir tur); denetim istisnası/zaman aşımı
    `False`. TTL monotonik saatle ölçülür. CLI olmayan sürücülerde `None`.
  - **Bozuk satır:** `load_provider_health` doğrulanamayan satırı (geçersiz tarih, tutarsız durum)
    günlüğe uyarı yazıp atlar; açılış engellenmez, sağlayıcı temiz `closed` başlar ve ilk geçişte
    satırın üzerine yazılır. Görünür iz yalnız günlük uyarısıdır (`provider_health satırı yok
    sayıldı (<ad>)`): açılışta koşu yoktur, havuz olayı abonesiz kalırdı; REST'te ayrı alan
    eklenmedi (K8 ruhu — maliyet/fayda düşük). Uçtan uca: `test_e2e_provider_health.py::test_g_…`.
  - **Görünüm:** `cooldown_remaining_sec` yalnız `open` + süreli devrede doludur, yukarı
    yuvarlanır (`ceil`; açıkken 0 göstermez); `half_open`/`closed`/süresiz auth'ta `None`.
    `model_family` havuzdaki bağdaştırıcının yeteneğinden, yoksa (yalnız test fabrikaları) sürücü
    adından tahmin edilir (`_DRIVER_FAMILY`). `active` = `closed` ya da deneme sürmeyen `half_open`.
  - **Reset:** her durumdan `closed` (sayaç 0; `reason`/`last_error` UI için kalır), `flush` ile
    kalıcılaşır, güncel görünüm döner; hiç kaydı olmayan sağlayıcıda değişiklik/satır yok
    (`updated_at=None`); bilinmeyen sağlayıcı 404.
  - **Kapanış:** `hub.shutdown` → `pool.flush` (kesilen çağrıların son geçişleri) →
    `binaries.aclose` → `remove_token` → `run_store.close` → `lab_store.close`; G'de her adım
    ayrı denenir (`api/app.run_shutdown_steps`): biri patlasa da diğerleri çalışır, ilk hata en
    sonda yükselir (diğerleri not), sonra kilit bırakılır.
- **Cila turu 2 (main'e birleşti, 5b84a05 / dfd4aac):** devre/havuz, Google sürücüsü ve mimar
  profili minor/nit düzeltmeleri.
- **E — UI (ana ağaçta, `ui/`; commit edildi: c08599b, 4f0e6a8):** `ProviderHealthBar` (geri sayım
  `server_time`'a göre, auth için "Sıfırla", "kurulu değil"), `labels.ts` `pool.*` etiketleri,
  `npm run gen:types` (`schema.gen.ts`: sağlık uçları + `/api/lab` `profile_name`).
- **G (2026-12-14, worktree dalı):** uçtan uca DoD testleri + biriken notlar + belgeler.
  - Testler: `tests/e2e/test_e2e_provider_health.py` (gerçek `create_app` iki kez aynı runs.db;
    window kotası yeniden başlatmada aynı geri sayım; yarı açık tek deneme + eşzamanlı ikinci
    çağrı yedeğe; deneme hatasında n+1 ve geri çekilme dizileri rate 60→120→120, belirsiz
    60→…→900→900, window 900, `quota_resets_at` alt sınırı 300/3600; auth süresiz → yeniden
    başlatmada `half_open` (K3) → tek deneme; REST reset kalıcı; bozuk satır),
    `tests/e2e/test_e2e_google.py` (gerçek orkestratör: Gemini planlayıcı + denetçi, argv'de
    zorunlu argümanlar `-e none`/`__aios_none__`, istem stdin'de; günlük kota → devre açık → yedek,
    açıkken gemini çalıştırılmaz; worktree'de `.gemini` → gemini hiç başlatılmaz, devre değişmez;
    `workspace_write`'ta aday değil), `tests/e2e/test_e2e_architect.py` (tam koşu: complex triage
    ve dosya > 8 → mimar profili + repo haritası, gizli dosyalar haritada yok, bütçe aşılmaz,
    lab.db'de `profile_name`; eşik altında `planner_default`). Sahte gemini denetleyicisi:
    `tests/e2e/fake_gemini_ctl.py` (`fake_gemini.py`'yi sarar; Google sürücüsünün ev dizini
    `tmp_path`'e sabitlenir, kullanıcı `~/.gemini`'si okunmaz).
  - Notlar: `registry._google` `build_pool`'un `now`'unu alır (`quota_resets_at` havuzla aynı
    saat); `ProviderPool(clock=…)` ve `_from_monotonic` kaldırıldı; `workspace/integrator._cleanup`
    adımları bağımsız ("Ek" 2); `api/app` kapanış adımları bağımsız; `GET /api/providers/health`
    durum/`now`/`probe_in_flight`'ı `await` olmadan okuyup görünümleri `flush`'tan önce kurar
    (tutarlı anlık görüntü; reset de aynı); lab.db göç 2 `profile_name` (D10);
    `REPO_MAP_SECRET_GLOBS` genişletildi (D10); `user_permissive_config` dosyayı
    `O_RDONLY|O_NONBLOCK` ile açıp **açılan tanımlayıcıda** `fstat`/`S_ISREG` denetler (stat →
    open arasında FIFO'ya çevirme TOCTOU'su `open`'ı bloklayamaz); D6 (a) bilinen sonuç notu.
  - Canlı smoke (`AIOS_LIVE=1`) G'de koşulmadı (ağ/gerçek CLI yasak); DOĞRULANMADI maddeleri açık.
- **Faz 6C tamamlandı:** E (c08599b, 4f0e6a8) ve G (2190b12) main'de; DoD 1–5 [x] — tüm
  kalite kapıları (daemon, ui + `gen:types:check`, desktop) 2190b12 sonrası yeşil.

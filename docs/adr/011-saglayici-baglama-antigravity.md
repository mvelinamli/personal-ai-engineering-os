# ADR-011: Sağlayıcı bağlama (katman dosyası), tespit uçları ve Antigravity CLI (`agy`) sürücüsü

- **Durum:** KABUL — uygulandı (2026-12-16).
- **Kapsam:** `daemon/src/aios_daemon/config/overlay.py`, `config/loader.py`, `osutil/fsperm.py`, `system/providers.py`,
  `system/doctor.py`, `drivers/antigravity_cli.py`, `drivers/registry.py`, `contracts/config.py`, `contracts/system.py`,
  `api/routes_system.py`, `api/runtime.py`, `api/app.py`; `ui/src/screens/system/ConnectionsPanel.tsx` (+ Kurulum/Ayarlar),
  `ui/src/i18n/messages/connections.*`; şablonlar (`system/templates/config.yaml`, `config_templates/app.yaml`).
- **Değiştirmediği:** ADR-006 (Gemini sürücüsü aynen çalışır; ücretli API anahtarı kullanıcıları için kalır), ADR-009 D8
  (kurulum modu), ADR-001 token kuralları, `core/`/`session/`/`lab/` saflık kuralları, `desktop/` kodu.
- **Kaynak:** Kullanıcı isteği (2026-12-16): yerel modelleri ve abonelikleri kolay bağlama; Gemini CLI kişisel hesaplara
  hizmet vermediği için Antigravity CLI'a bakma.

## Bağlam

1. Kurulum yalnız `claude_cli`'ı açık yazıyordu; Codex, Gemini ve yerel sunucu blokları yorum satırıydı ve elle
   düzenlenmesi gerekiyordu. Sağlayıcı ekleyen/test eden hiçbir uç yoktu.
2. Gemini CLI, 2026-06-18'den beri tüketici hesaplarına (ücretsiz / Google AI Pro / Ultra) hizmet vermiyor; ücretli API
   anahtarları ve Code Assist Standard/Enterprise çalışmaya devam ediyor. Halefi **Antigravity CLI**'dır (`agy`).
3. `config.yaml` kullanıcının elle yorumladığı bir dosyadır; bir arayüz eylemi onu yeniden serileştirirse yorumlar ve
   biçim yok olur.

## Kararlar

### D1 — Yapılandırma güvenli yazılır: daemon'un yönettiği katman dosyası
- Arayüzden eklenen sağlayıcılar `config.yaml` ile **aynı dizindeki** `providers.local.yaml`'a yazılır
  (`config/overlay.py`; varsayılan `~/.aios/providers.local.yaml`). `config.yaml` **hiçbir yolda yazılmaz**.
- Birleştirme `config.loader.load_app_config` içindedir (doctor, açılış, kurulum geçişi aynı yolu kullanır): ad
  çakışmasında **`config.yaml` kazanır**. `load_app_config(path, with_overlay=False)` yalnız config.yaml'ı verir.
- Yazım atomiktir ve özeldir: `osutil.fsperm.write_private_atomic` (aynı dizinde `O_EXCL` geçici dosya, 0600, `fsync`,
  `os.replace`; hedef sembolik bağsa reddedilir). Her girdi `ProviderConfig` ile (sürücü kuralları dahil) doğrulandıktan
  **sonra** yazılır; geçersiz istek hiçbir şey yazmaz (422).
- Bozuk katman girdisi daemon açılışını düşürmez: atlanır ve `GET /api/system/providers` içindeki `overlay_errors`'ta görünür
  (katman ikincil bir dosyadır; kullanıcının ana yapılandırması yüzünden açılışın durması istenmez). Bozuk `config.yaml` ise
  eskisi gibi açılışı reddeder.
- Arayüzde `config.yaml` girdileri salt okunur (not: "config.yaml içinde tanımlı"); silme yalnız katman girdileri içindir.
  Aynı adla `config.yaml` girdisi varsa POST/DELETE 409 `provider_in_config` döner.
- **Canlı uygulama yok:** yeni/silinen sağlayıcı havuza sıcak eklenmez (devre kesici durumu, eşzamanlılık semaforları, `binary_found`
  önbelleği, politika doğrulaması riskli olurdu). Normal modda yanıt `restart_required: true`, liste `restart_pending`
  (açılışta yüklenen katman özeti ≠ şimdiki) döner; arayüz "yeniden başlatma gerekiyor" bandı gösterir. Masaüstünde band
  `ui/src/desktop/bridge.ts`'teki `restartDaemon()`'u çağıran düğme taşır; tarayıcıda yönerge yazar. **Kurulum modunda**
  (`AppRuntime`) yazım `restart_required: false` döner: katman bootstrap sonrası süreç içi geçişte (`activate`) yüklenir.
- **Yönlendirme:** `routing_policy.yaml` insan onayıyla değişen bir politikadır (ADR-007: `core/` onu yazmaz). Yeni bir sağlayıcı
  hiçbir profilde yer almadıkça hiçbir rolde **kullanılmaz** ve bu zararsızdır. Sessiz düzenleme yapılmaz; bunun yerine yanıt
  `routing_snippet` taşır: sürücü sınıfına göre (okuma rolleri için agy/gemini: `architect_wide_context` yedeği ve
  `design_critic` adayı; yerel: `triage`/`err_compressor` yedeği; codex: `verifier_full` adayı) yorum satırı olarak
  yapıştırılabilir, o sağlayıcının gerçek takma adını içeren bir örnek. Kullanıcı bunu kendi dosyasına ekler; `validate_cross`
  açılışta yine doğrular. (Kapsam dışı bırakılan: yönlendirme dosyasını UI'dan yeniden yazan uç; yorumları bozar.)

### D2 — Yeni sürücü `google_antigravity_cli` (`drivers/antigravity_cli.py`), `google_cli.py` yeniden kullanılmaz ama paylaşılır
`google_cli.py` gemini'nin düzinelerce özel bayrağına/ortamına/olay biçimine sıkı bağlı (`--approval-mode plan`, `-e`,
`--allowed-mcp-server-names`, `GEMINI_CLI_*`); `agy` için bunların hiçbiri belgelenmemiş. Bu yüzden ayrı bir sürücü; ortak ve
genel parçalar `google_cli`'den import edilir (`classify_error`, `retry_delay_seconds`, `parse_json`, `usage_from_stats`,
`workspace_hazards`, `GEMINI_STRIPPED_ENV`/`GEMINI_PATH_ENV`). `google_gemini_cli` değişmeden çalışır (ücretli API anahtarı).
- **Roller:** `google_gemini_cli` ile aynı okuma rolleri (planner/verifier/architect/triage + ASK/DESIGN). `can_edit_files=False`,
  `workspace_write` → `crash` (devre açmaz). `supports_readonly_sandbox=True`: sandbox'ı agy değil sürücü sağlar.
- **Salt okunur garantisi sürücüdedir** (agy'nin belgelenmiş katı salt okunur kipi/cwd bayrağı yok; başsız `-p` kipinde
  onaylanmayan eylemler "yumuşak reddedilir", çıkış 0, stderr'de bildirim):
  - `text_only`: süreç cwd'si her çağrıda **taze boş geçici dizin** (`aios-agy-*`), çağrı sonrası silinir.
  - `read_only`: worktree'de çalışır; öncesi/sonrası anlık görüntü (`git status --porcelain -z -uall` + `git diff HEAD --binary` +
    izlenmeyen dosyaların boyut/mtime'ı; git yoksa dosya ağacı yürüyüşü) alınır; **fark varsa çağrı politika ihlali** olarak
    `crash` + `policy violation` ile başarısız sayılır. Ayrıca `google_cli`'nin çalışma alanı tehlike denetimi (`.gemini`,
    `.agents`, `.env`, `.geminiignore` + agy için tahmini `.antigravity`, `.agy`) uygulanır; tehlike varsa agy hiç başlatılmaz.
  - `--dangerously-skip-permissions` ya da herhangi bir "her zaman ilerle" kipi **asla** geçirilmez: komut şablonu dilbilgisi
    (`command_template_errors`) yalnız `-m/--model`, `-o/--output-format`, `-p/--prompt` yuvalarına izin verir, sürücü ek
    bayrak eklemez; `gemini_extensions`/`gemini_mcp_servers` agy için reddedilir.
- **Komut/çıktı yapılandırılabilir:** `command_template` (varsayılan: `{binary} --model={model} --output-format={output_format}
  -p "Follow the instructions above."`; istem stdin'den) ve `parser_mode` (`json` | `stream_json` | `text`; arayüz `json` yazar).
  JSON zarfı: `status`, `response`, `error`, `usage`; stream-json: son `result` olayı (+ `step_update` metinleri).
- **Hata sınıfları:** kota/hız (`quota_limit`, kapsam + `retryDelay` google_cli ile aynı), kimlik (`auth_error`, ayrıntıda
  "run `agy login`"), bilinmeyen model (`crash`, "list the valid ones with `agy models`"; devre açmaz), diğer `crash`;
  ikili yok → `unavailable`; zaman aşımı → `timeout`.
- Ortam: `GEMINI_STRIPPED_ENV` temizliği ve göreli `GEMINI_PATH_ENV` kaldırma uygulanır, `NO_COLOR=1` konur; `GEMINI_API_KEY`
  korunur (agy'nin API anahtarı yolu).

### D3 — Tespit ve denetim: 0 token, enjekte portlar (`system/providers.py`, IO modülü)
- CLI'lar: `claude`, `codex`, `agy`, `gemini` — `which` (login-shell PATH + GUI PATH + `~/.local/bin`, `~/.npm-global/bin`) ve
  `--version` (kısa zaman aşımı). `agy` için ayrıca `agy login --status` (çıkış 0 = açık, 1 = kapalı) ve oturum açıkken `agy models`
  (model kimlikleri; arayüz bunlardan seçtirir). Kurulum/oturum ipuçları: `curl -fsSL https://antigravity.google/cli/install.sh |
  bash` + `agy login`; Gemini için "kişisel hesaplar artık desteklenmiyor, agy kullanın" notu.
- Yerel sunucular: `http://127.0.0.1:11434/v1` (Ollama), `:1234/v1` (LM Studio), `:8080/v1` (llama.cpp) için `GET /models`
  (OpenAI `data[].id` ve Ollama `models[].name`), kısa zaman aşımı. Elle girilen adresler (`scan_url`) **yalnız loopback**
  olabilir (SSRF'e karşı); `POST` ile eklenen `base_url` de loopback olmalıdır.
- `system/` kuralları: alt süreç/HTTP/`which`/env yalnız `system/ports.py` portlarıyla; LLM çağrısı yok; `drivers/` import
  edilmez (CLI → sürücü eşlemesi `providers.py`'deki sabit tabloda, doctor'daki gibi). `system/providers.py`
  `SYSTEM_IO_MODULES`'a eklendi; `drivers/antigravity_cli.py` `CONCRETE_DRIVERS`'a eklendi.
- Doctor: `PROVIDER_BINARIES`'e `google_antigravity_cli → agy`, kurulum ipuçları `providers.INSTALL_HINTS`'ten (agy: curl kurulum +
  `agy login`; gemini ipucunda kişisel hesapların desteklenmediği not edilir).

### D4 — API (token + Origin + Host korumalı; kurulum modunda da açık)
| Uç | Anlam |
|---|---|
| `GET /api/system/providers/detect[?scan_url=…]` | tespit (CLI + yerel sunucu + elle taranan loopback adresler) |
| `GET /api/system/providers` | yapılandırılmış sağlayıcılar (`source: config\|overlay`, `removable`), `overlay_errors`, `restart_pending` |
| `POST /api/system/providers` | katmana ekle/güncelle (`kind: cli\|local`, `driver`, `name`, `models` ya da `model_ids`, `base_url`); 201 + `ProviderMutation` |
| `DELETE /api/system/providers/{ad}` | yalnız katman girdisi (config.yaml → 409) |
| `POST /api/system/providers/{ad}/check` | LLM'siz denetim: ikili `--version` / `agy login --status` / `agy models` / `GET /models` + model varlığı |

### D5 — Arayüz
`ConnectionsPanel` (Ayarlar > Sağlayıcılar'da `ProviderHealthBar` ile birlikte; `SetupScreen`'de bootstrap sonrası **atlanabilir** 2. adım).
Rozetler (kurulu değil / kurulu / oturum açık / oturum kapalı / bağlı), kopyalanabilir kurulum/oturum komutları, "Bağla", yerel
sunucu model onay kutuları + elle adres + "Tara", sağlayıcı başına "Denetle"/"Kaldır", yeniden başlatma bandı, yönlendirme örneği.
i18n anahtarları ayrı `connections.*` ad alanında (EN + TR). Kurulum akışı: bootstrap → sağlık yeniden denetimi → (yeni) bağlantı
adımı → "Devam et"; önceden bilgi yoksa doğrudan kabuğa geçen davranış bu adımla değişti (ilgili testler güncellendi).

## DOĞRULANMADI varsayımlar (resmi belge araştırması; canlı `agy` ile sınanmadı)
Hepsi `command_template`/`parser_mode`/`binary` ile geçersiz kılınabilir; sürücü bilinmeyen alanları atlar.
1. İkili adı `agy`; kurulum konumu (`~/.local/bin` varsayımı: tespit bu dizini de arar).
2. `agy --version` bayrağı (yoksa `health_check` `--help`'e düşer; tespitte sürüm boş kalabilir).
3. `agy login --status`: çıkış 0 = oturum açık, 1 = kapalı (diğer kodlar → "bilinmiyor"). `agy models` çıktısı: satır başına model
   kimliği; boş/başarısızsa varsayılan örnek kimlikler (`gemini-3-pro`, `gemini-3-flash`) kullanılır ve "Denetle" listede
   bulunamayanları uyarır.
4. `-p`'nin istemi stdin'den (ek bağlam olarak) okuması; okumazsa `command_template`'in `-p` değeri değiştirilmelidir
   (şablon dilbilgisi istemin argv'ye konmasına izin vermez; bu bilinçli: `ps`/`ARG_MAX`).
5. JSON zarfı alanları (`conversation_id`, `status`, `response`, `error`, `duration_seconds`, `num_turns`, `usage`) ve stream-json
   olayları (`init` — `cwd`, `permission_mode` —, `step_update`, `result`) ve `usage` anahtarlarının adları.
6. Hata metinleri (oturum/kota/bilinmeyen model eşleşmeleri) ve "bilinmeyen model → çıkış 1".
7. Başsız `-p` kipinde varsayılan izin modu (`request-review`/auto) ve yumuşak reddin gerçekten dosya yazmayı engellemesi:
   bu **varsayılmaz**; ihlal denetimi (D2) tam da bunun için vardır. İzinli bir araç dosya dışı yan etki (ağ, süreç) yapabilir:
   anlık görüntü yalnız çalışma dizinindeki değişikliği yakalar.
8. agy'nin cwd'den yüklediği proje dizin adları (`.antigravity`, `.agy`) — tahmin.

## Değişiklik 2026-12-16 — varsayılan doğrulayıcılar, agy istem teslimi ve gerçek model kimlikleri
Neden: gerçek bir BUILD, tek adaylı Gemini doğrulayıcısının kimlik hatasıyla kalıcı devre kesiciyi açması ve başka aday
kalmaması yüzünden `infra` ile yükseltildi. Karar:
- **Gemini artık varsayılan değildir** (şablonlar, örnekler, kod içi `design_critic` varsayılanı). Sürücü kodu korunur.
- **Zincirler** (`system/routing_defaults.py`, saf; şablondaki `aios:default-verifiers` bölgesi): `verifier_full` = codex,
  antigravity `pro`, claude `opus`; `verifier_light` = codex, antigravity `flash`, claude `haiku`; `architect_wide_context` =
  claude `opus` birincil + antigravity `pro` yedek (bağlıysa; mimar istemleri büyük, agy istemi argv'den alır). Codex önde: agy sürücüsü henüz uçtan uca
  sınanmadı. `design_critic` kod içi varsayılan: antigravity `pro`, codex `default` (yeni örtük aday), claude `sonnet`, en sonda `google_cli` (mevcut kullanıcılar sessizce değişmesin; kayıtlı olmayanlar süzülür).
- **Doğrulama değişmedi:** `validate_cross` bilinmeyen sağlayıcıyı hâlâ reddeder (yazım hatalarını yakalar). Bu yüzden zincir,
  aday listesi gevşetilerek değil **üretimde** (bootstrap) yalnız bağlanan sağlayıcılardan kurulur: `bootstrap(providers=...)`
  yalnız TAZE kurulumda (config.yaml + routing_policy.yaml birlikte yazılıyorsa) tespit edilen `codex_cli`/`antigravity_cli`'yi
  `providers.local.yaml`'a yazar ve bölgeyi buna göre üretir. Tespit (`detect_default_providers`, 0 token): codex ikilisi varsa;
  agy ikilisi varsa ve `login --status` "kapalı" değilse. Hiçbiri yoksa şablon yalnız Claude'dur. Sonradan bağlanan sağlayıcılar
  `routing_snippet` ile (verifier_full/light + mimar yedeği) elle eklenir.
- **Çapraz aile:** şablon varsayılanı `require_cross_family: false` (claude son çare). `true` iken ve işçi claude ise
  `core/agents.py` `verifier_exclusions` claude girdilerini süzer; etkin zincir codex sonra antigravity olur. Kural gevşetilmedi.
- **agy istem teslimi (agy 1.5.32 sınaması):** `agy -p` stdin'i YOK SAYAR. İstemin tamamı `-p` değeri olarak argv'ye girer
  (`command_template` `-p {prompt}`; grammar `prompt_arg` ile bu yer tutucuyu zorunlu kılar, sabit metin reddedilir; izin atlama
  bayrakları yine yasak). **Gizlilik:** istem yerel süreç listesinde (`ps`) başka yerel kullanıcılara görünür (agy stdin'i yok sayar);
  agy'ye sır göndermeyin. Sınır 100 000 bayt (Linux tek argüman sınırı 128 KiB altında); aşılırsa çağrı HİÇ yapılmaz, sessiz kesme yok:
  sürücü `crash` + `prompt too large for agy argv` döner (`contracts.drivers.PROMPT_TOO_LARGE_PREFIX`); havuz bunu sağlık bilgisi
  saymaz (devre açılmaz/kapanmaz, `unavailable`'ın 1 dk devresi tetiklenmez) ve zincirde sıradaki adaya geçer (`pool.fallback`,
  neden `prompt_too_large`). Aynı yol `design_critic` zincirinde de geçerlidir. `-` ile başlayan istemin başına `\n` eklenir.
- **Gerçek model kimlikleri:** `gemini-4-{neon,carbon,hydrogen}-{low,medium,high,xhigh}` (+ orkestratör varyantları ve agy
  üzerinden `claude-opus-5-5-*`/`claude-sonnet-5-5-*`). `gemini-3-pro/flash` yoktur; şablon takma adları: `pro` =
  `gemini-4-neon-high`, `flash` = `gemini-4-neon-low`.
- **Doğrulanan varsayımlar (yukarıdaki liste için):** 1 (`agy`), 2 (`--version`), 3 (`login --status`, `models`), 5 (JSON zarfı:
  `conversation_id`, `status=SUCCESS`, `response`, `duration_seconds`, `num_turns`, `usage{input_tokens,output_tokens}`).
  4 **yanlıştı** (stdin okunmaz; yukarıdaki düzeltme). agy'nin cwd bayrağı yoktur (`--add-dir`, `--mode plan`, `--sandbox` var);
  sürücünün boş-cwd/anlık görüntü korumaları bu yüzden korunur. 6-8 hâlâ doğrulanmadı.

## Sonuçlar
- (+) `config.yaml` korunur; geri alma = `providers.local.yaml`'ı silmek. (+) Kurulum tek ekranda; tespit LLM harcamaz.
- (−) Yeni bağlantı için yeniden başlatma gerekir (canlı yükleme bilinçli olarak yok). (−) agy sürücüsü doğrulanmamış varsayımlara
  dayanır; ilk gerçek kullanımda `command_template`/`parser_mode` ayarı gerekebilir. (−) read_only ihlal denetimi çağrıdan SONRA
  çalışır (zarar önlenmez, yakalanır); bu yüzden agy yalnız okuma rollerinde ve `text_only` tercih edilen yerlerde kullanılmalıdır.
  (−) read_only anlık görüntü sınırları: git'in yok saydığı dosyalardaki değişiklikler yalnız üst düzey `--ignored=matching` girdilerinin (ve dizinse doğrudan çocuklarının, en çok 200) boyut/mtime'ı kadar görülür; çalışma ağacı DIŞINA yazmalar algılanmaz; kullanıcının çağrı sürerken yaptığı eşzamanlı düzenleme yanlış `policy violation` tetikleyebilir. `git diff` çıktısı akışla özetlenir (bellekte tutulmaz); git zaman aşımına uğrar ya da `status` çıktısı 16 MiB sınırını aşarsa anlık görüntü GÜVENİLMEZ sayılır: ihlal bildirilmez, uyarı günlüğü yazılır ve `error_detail`'e not düşülür.
  (+) Güvenlik: arayüzden gelen `binary` çıplak komut adı (`^[A-Za-z0-9._-]+$`) ya da algılamanın döndürdüğü tam yol olmalıdır (aksi halde 400 `invalid_binary`); `base_url`/`scan_url` kullanıcı bilgisi ve ters bölü içeremez; bağlantı denetimi yalnız KAYITLI sağlayıcıların ikilisini çalıştırır; bozuk/çözülemeyen `providers.local.yaml` asla istisna fırlatmaz (`errors`'a `unreadable` yazılır).

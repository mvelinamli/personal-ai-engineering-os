# ADR-009: Sistem teşhisi, `aios init`, kurulum modu, soyut arayüz ve açık kaynak paketi (Faz 8)

- **Durum:** KABUL (2026-12-15); K1–K5 kullanıcı kararlarıyla kapatıldı. Uygulama: Ön adım + A1 + A2a + A2b + A2c tamam
  (sözleşmeler, saf modüller, I/O motoru, CLI, API, kurulum modu); 8B…8D bekliyor ("Uygulama durumu").
- **Kapsam:** `contracts/system.py` (yeni), `system/` (yeni paket), `cli.py` (yeni giriş katmanı),
  `api/routes_system.py` + `api/app.py` (kurulum modu), `api/__main__.py`, `daemon/pyproject.toml`
  (`[project.scripts]`, paket verisi), `daemon/src/aios_daemon/system/templates/` (paket verisi),
  `ui/src/` (tam yeniden yazım, 8B/8C), `README*.md`, `CONTRIBUTING*.md`, `LICENSE`, `examples/`,
  `test_import_rules.py`.
- **Değiştirdiği kararlar:** CLAUDE.md "Mimari kurallar" (yeni `system/` katmanı, `cli.py`), ARCHITECTURE.md
  §10 (hiyerarşi), `/api/health` gövdesi (`mode` alanı), config yokken daemon'un çıkma davranışı.
  **Değiştirmediği:** `core/`, `workspace/`, `drivers/`, `session/`, `lab/`, `context/` iş mantığı; ADR-001
  token kuralları; ADR-008 oturum davranışları; `desktop/` (Rust/Tauri) kodu.
- **Kaynak plan:** kullanıcının "Faz 8: Soyut Arayüz Yeniden Tasarımı & Açık Kaynak Paketi" belgesi. Niyet
  korunur; kodla çelişen yerler U-tablosunda düzeltilmiştir.

## Bağlam ve hedef

Çekirdek (Faz 0–7.5) tamam; ama yeni bir makinede `~/.aios/config.yaml` yoksa daemon çıkış kodu 2 ile
kapanır, kullanıcıya bir kurulum yolu sunulmaz; yeni bir repoyu tanıtmak elle `project.yaml` yazmayı
gerektirir; arayüz Faz 3–7.5 boyunca panel üstüne panel eklenerek büyüdü. Faz 8 üç iş yapar:
1. **Teşhis ve başlatma:** deterministik, 0 token `aios doctor` / `aios init` + aynı mantığı kullanan REST uçları.
2. **Kurulum modu:** config yokken daemon kısıtlı modda açılır; UI tek tıkla kurulum yapar.
3. **Arayüz ve paket:** UI'nın tasarım anayasasıyla yeniden yazımı; MIT lisanslı, iki dilli açık kaynak paketi.

## Plan ile kod tabanı arasındaki uyumsuzluklar (düzeltmeler)

| # | Plan | Kod tabanı | Bu ADR'deki düzeltme |
| - | ---- | ---------- | -------------------- |
| U1 | `GET /health` (`127.0.0.1:7337/health`) | Uç `GET /api/health` (`HealthResponse{status}`) | Daemon kalemi `/api/health`'i yoklar; gövdeye `mode` eklenir (D8) |
| U2 | `api/routes.py` | Yok; router'lar alan başına (`routes_runs`, `routes_sessions`, `projects`…) | Yeni uçlar `api/routes_system.py` (D9) |
| U3 | `ui/src/views/{WorkspaceView,LabView,SettingsView}.tsx` | `views/` yok; ekranlar `ui/src/screens/`, sekmeler `App.tsx`'te | Yeni UI `screens/` altında (+ `layout/`, `components/`); `views/` açılmaz (D11) |
| U4 | Doctor sürücüde `health_check()` ile "sürüm/oturum" okur | `ProviderAdapter.health_check()` yalnız `bool` döner, sürüm vermez | Doctor kendi `CommandRunner` portuyla `<binary> --version` çalıştırır; sürücü `health_check()` kullanılmaz (D3, D5) |
| U5 | Şablonlar `daemon/config_templates/` | Dizin wheel'e girmiyor (`packages = ["src/aios_daemon"]`) | Bootstrap şablonları paket verisi olarak `aios_daemon/system/templates/` altına taşınır ve `importlib.resources` ile okunur; `config_templates/` kopyası testle eşit tutulur (D8) |
| U6 | Yerel sunucu "ollama" (`local_ollama`) | Sürücü adı `openai_compatible_http`; "ollama" adı yok | Yerel kalem config'teki `openai_compatible_http` sağlayıcılarından üretilir; OpenAI uyumlu `GET {base_url}/models` ile denetlenir (D3) |
| U7 | `aios doctor` / `aios init` komutları | `[project.scripts]` yok; yalnız `python -m aios_daemon.api` | `aios_daemon/cli.py` + `[project.scripts] aios = "aios_daemon.cli:main"` (D2) |
| U8 | 8D "ilk görev koşusu" dokümandaki adımlarla | Gerçek LLM CLI gerektirir (token, abonelik, CI'da yok) | 8D doğrulaması mock sürücüyle; gerçek koşu elle duman listesinde (DoD 10) |
| U9 | CSP/UI yeniden yazımı serbest | CSP: satır içi stil yok, `font-src 'self'` (ADR-003); web fontu yüklenemez | Tasarım token'larındaki `Inter`/`JetBrains Mono` yalnız sistem yığını olarak yazılır (D11) |
| U10 | Login-shell PATH "GUI modunda ikili bulunabilirliği" | `config/env_resolver` login-shell ortamını çözer; doctor aynı çözücüyü kullanabilir | Kalem `core` kategorisinde, en fazla `warn` (D3) |

## Kullanıcı kararları (2026-12-15; K1–K5 kapatıldı)
- **K1 — Lisans:** MIT.
- **K2 — Config yokken:** daemon `config.yaml` yoksa çıkmak yerine **kurulum modu**nda açılır (D8).
- **K3 — UI:** tamamen yeniden yazılır (8B/8C); plan Bölüm 1 tasarım anayasası geçerli; mevcut davranışlar
  (onaylar, API çağrıları, token/CSP kuralları) korunur; eski testler yeni bileşenlere taşınır, kapsam düşmez (D11).
- **K4 — Dil:** README ve CONTRIBUTING iki dilli: İngilizce ana dosya + `README.tr.md` / `CONTRIBUTING.tr.md` (D12).
- **K5 — `aios init`:** dosya yazar, **commit etmez**; `overwrite=False` iken mevcut dosyaya asla yazmaz; UI
  yolunda projeyi `ProjectRegistry`'ye de ekler; `init_git_if_missing` yalnız `git init` yapar (D6).

## Kararlar

### D1 — Ayrım ve değişmezler
- Teşhis/başlatma **LLM çağırmaz** (0 token), deterministik sırada, kısa sabit zaman aşımlarıyla çalışır.
- Tüm dış dünya (alt süreç, HTTP, `which`, ortam, ev dizini, saat gerekiyorsa) **enjekte edilen portlarla**
  erişilir (`CommandRunner`, `HttpProbe`, `Which`; `system/ports.py`); testler gerçek makineye dokunmaz.
- `~/.aios`'a yazan tek kod yolu `bootstrap`'tır ve yalnız kullanıcı eylemiyle (CLI/REST) çalışır; doctor hiçbir
  şey yazmaz (yazma erişimini geçici dosya yerine `os.access` + dizin varlığıyla sınar, dosya bırakmaz).
- Hiçbir çıktı sır içermez: ortam değişkeni değerleri, token yolu içeriği, `Authorization` yazılmaz.

### D2 — Katman ve import yönü: `system/` `core/` ile kardeştir; `cli.py` en üsttür
`osutil/` ve `contracts/` en alt; `contracts/ ◄ config/, workspace/, drivers/, lab/, context/ ◄ core/ ◄ api/`;
`session/` ve `system/` `core/` ile kardeştir: `... ◄ system/ ◄ api/`.
- `system/` yalnız `contracts/`, `osutil/`, `config/`, `workspace/git`, `workspace/globs` import eder;
  `core/`, `session/`, `lab/`, `api/`, `context/`, **`drivers/` (tamamı)** ve `cli` **yasak**. Gerekçe: doctor
  sürücü nesnesi kurmaz/çağırmaz (U4); sağlayıcı → ikili eşlemesi `config.yaml`'daki sürücü türünden `doctor.py`
  içindeki sabit bir tablodan gelir (`claude_code_cli`→`claude`, `openai_codex_cli`→`codex`,
  `google_gemini_cli`→`gemini`), bu yüzden `drivers.base`/`pool`/`registry` gerekmez. Allowlist en dar hâlinde
  tutulur; ihtiyaç doğarsa ADR güncellenerek genişletilir.
- `core/`, `session/`, `lab/`, `drivers/`, `context/`, `config/` **hiçbir zaman** `system/` import etmez.
- `aios_daemon/cli.py` en üst giriş katmanıdır: `system/`, `config/`, `contracts/`, `osutil/` import eder;
  `api/`, `core/`, `session/` import etmez; **hiçbir modül `cli`'yi import etmez**. (`aios doctor/init` daemon
  gerektirmez; `aios serve` `python -m aios_daemon.api`'yi yalnız `subprocess` ya da `os.execv(sys.executable, [sys.executable,
  "-m", "aios_daemon.api", ...])` ile çağırır; `runpy` kullanılmaz, `api` import edilmez.)
- **Saf modüller** (I/O yok, saat/rastgelelik/asyncio yok; yalnız `contracts/` + saf kardeşler + stdlib
  `__future__`/`typing`/`collections`/`dataclasses`/`itertools`/`functools`/`re`/`enum`/`json`/`hashlib`/`math`;
  `pathlib` gerekmez, eklenmez): `system/report.py`, `system/detect.py`.
- **I/O modülleri:** `system/__init__.py`, `ports.py`, `doctor.py`, `initializer.py`, `bootstrap.py`. Kapalı dünya:
  `system/` altındaki her dosya iki listeden birinde olmalıdır (`test_import_rules.SYSTEM_PURE_MODULES` /
  `SYSTEM_IO_MODULES`). Saf-modül testi yalnız var olan dosyaları denetler; henüz yazılmamış IO modülleri
  listededir.

### D3 — Doctor: kalemler, durum ve toplama kuralı
Kalem kimlikleri `kategori.ad`; sıra sabit: `core` → `config` → `provider` → `local_llm` → `daemon`.
1. **core:** `git` (≥ 2.30, `git --version`), `uv`, Python (≥ 3.12; çalışan yorumlayıcı), login-shell PATH
   (`config/env_resolver` ile çözülen PATH'te `git`/`uv`/sürücü ikilileri bulunur; yoksa en fazla `warn`).
2. **config:** `~/.aios/` ve `worktrees/` varlık + yazılabilirlik, `lab.db` yolunun üst dizini yazılabilir,
   `config.yaml` ve `routing_policy.yaml` mevcut + Pydantic doğrulaması (`config/loader`). Dosya yoksa `fail`
   (`fix_hint`: `aios bootstrap` / UI Kurulum).
3. **provider:** `config.yaml`'daki her bulut CLI sağlayıcısı (`claude_code_cli`, `openai_codex_cli`,
   `google_gemini_cli`): ikili çözülür (`Which`), `<binary> --version` `CommandRunner` ile çalışır
   (zaman aşımı 5 sn, stdout/stderr ayrı, `start_new_session=True`; `osutil/proc.py` kullanılır). Yok →
   `warn` (hazır sürücü sayılmaz); bulunur ve sürüm okunur → `pass`.
4. **local_llm:** config'teki `openai_compatible_http` sağlayıcıları: `HttpProbe.get(base_url + "/models")`
   (zaman aşımı 3 sn). Sunucu yok/erişilemez → **`warn`** (fail değil); erişilir ama routing'in başvurduğu
   model yoksa `warn` + `fix_hint`; hepsi yüklüyse `pass`.
5. **daemon:** `HttpProbe.get("http://127.0.0.1:<port>/api/health")` (U1); kapalıysa `warn` ("daemon
   çalışmıyor, `aios serve`"); kurulum modunda (`mode=="setup"`) `warn`.
- Her kalem `pass | warn | fail` + tek satırlık, kopyalanabilir `fix_hint`. Doctor hata fırlatmaz: kalem
  denetimi istisna verirse o kalem `fail`/`warn` + `detail` olur (kırpılmış, sır içermeyen).
- **Toplama (`system/report.aggregate`, saf):**
  `overall_status` = `blocked` eğer `core` veya `config` kategorisinde herhangi bir `fail` **ya da** hiç
  hazır sürücü (`provider`/`local_llm` kalemi `pass`) yok; aksi hâlde herhangi `fail`/`warn` varsa `degraded`;
  hepsi `pass` ise `ready`. Boş kalem listesi `blocked`. **Hazır sürücü:** `provider` ya da `local_llm`
  kategorisinde `pass` olan herhangi bir kalem; yani yalnız yerel LLM (`local_llm`) `pass` ise ve bulut CLI yoksa
  da sürücü hazırdır (`ready`/`degraded` mümkün; `blocked` olmaz). `driver: mock` sağlayıcısı (yalnız deneme; D3-F) `provider` kalemi `pass` üretir ve hazır sürücü sayılır;
  `detail` gerçek LLM çağrılmadığını açıkça söyler.
- **Uzunluk sınırları:** `detail` en çok 500, `fix_hint` en çok 300 karakter; aşımda şema doğrulama hatası
  fırlatmaz, `…` ekleyerek **kırpar** (doctor hata fırlatmaz kuralıyla uyumlu). `fix_hint` tek satırdır: çok
  satırlı girdide yalnız ilk satır alınır; boş/yalnız boşluk ise `None` olur.
- **`aios doctor`:** renkli (TTY ise) okunur rapor; `--json` `DoctorReport`'u basar; çıkış kodu
  `ready=0, degraded=1, blocked=2`.

### D4 — Proje tespiti (`system/detect.py`, saf)
Girdi: kök dizin dosya adları kümesi + (gerekirse) `pyproject.toml`/`package.json` metni. Çıktı: `Detection`
(`language`, `gates: tuple[GateSpec]`, `autofix`, `markers`) — doğrudan `ProjectConfig`'e girer.
Öncelik: `pyproject.toml` > `package.json` > `Cargo.toml` > `go.mod` > `requirements.txt` > `setup.py`.
- Python+uv (`uv.lock`, `[tool.uv]` ya da `[dependency-groups]`): `uv run ruff check .`, `uv run pyright`,
  `uv run pytest -q`; autofix `uv run ruff check --fix .`/`uv run ruff format .`. uv yoksa yalnız pyproject'te
  geçen araçlar (ruff/pyright/pytest).
- Node/TS: yalnız `package.json` `scripts`'te olan `lint`/`typecheck`/`test` (`npm|pnpm|yarn run …`; test
  için `npm test`); `tsconfig.json` ya da `typescript` bağımlılığı → `typescript`, yoksa `javascript`.
- Rust: `cargo fmt --check` (lint), `cargo clippy --all-targets -- -D warnings` (typecheck), `cargo test`.
- Go: `go vet ./...` (lint), `go test ./...`. Bilinmiyor: `unknown`, boş kapı listesi (kullanıcı elle ekler).
- **Sezgisel sınır:** TOML ayrıştırılmaz; `pyproject.toml` metninde araç adı satır/sözcük düzeyinde aranır
  (`\bruff\b` biçiminde sözcük sınırı; `basedpyright`, `pyright-extras` `pyright` sayılmaz; `#` ile başlayan
  yorum satırları atlanır). **Bilinen yanlış pozitif:** satır içi yorum (`x = 1  # ruff`) ve string/çok satırlı
  string içinde geçen araç adı da eşleşir; TOML ayrıştırılmadığından kabul edilen sınırlamadır, `project.yaml` elle düzeltilir. Node'da tür denetimi betiği sırayla `typecheck`, `type-check`, `tsc`, `types`
  adlarından ilk bulunandır.
- **Monorepo sınırlaması:** yalnız kök dizin incelenir; alt paketler taranmaz. Birden çok işaret varsa öncelikte
  ilk eşleşen kazanır, diğerleri `markers`'ta kalır (kullanıcı kapıları elle ekler).
- Komutlar telemetriye/komut satırına girmeden `project.yaml`'a yazılır; `init` hiçbirini çalıştırmaz.

### D5 — Portlar (`system/ports.py`)
`CommandRunner` (argv, cwd, env, timeout → stdout/stderr/exit/zaman aşımı; ayrı akışlar,
`start_new_session=True`, `osutil/proc.py` üstünde), `HttpProbe` (GET, kısa zaman aşımı, yalnız
loopback/yapılandırılmış `base_url`), `Which` (ikili çözümü; login-shell PATH'ine duyarlı), `Environment`
(env + ev dizini). Gerçekleri `system/doctor.py` içinde (varsayılan), sahtesi testlerde. Sürücü
`health_check()` kullanılmaz (U4).

### D6 — `aios init` (`system/initializer.py`; K5)
- Hedef: mutlak, var olan dizin; `~/.aios`, ev dizininin kendisi ve kök yasak (ADR-008 D12/`validate_path`
  kuralları). Karşılaştırma yol metniyle değil **dosya sistemi kimliğiyle** (`st_dev`,`st_ino`) yapılır (APFS'te
  farklı harfli yol / sembolik bağ ev dizinini aşamaz); tüm reddetmeler (`forbidden_path`, `.aios` sembolik bağ/dizin
  değil) `git init`'ten ÖNCE yapılır, reddedilen çağrı yan etki bırakmaz. Çalışan olay döngüsünden doğrudan çağrı
  `InitError("init_failed")` verir (`asyncio.to_thread` ile çağırın). `init_git_if_missing=True` iken git deposu yoksa yalnız `git init` çalışır; **commit atılmaz**.
  Depoda ilk commit yoksa `hints`'e "ilk commit gerekli (`git commit --allow-empty -m init`)" eklenir.
- Yazılanlar: `.aios/project.yaml` (D4 çıktısı + `project_name` = dizin adı), `.aios/context.md` (iskelet),
  `.gitignore`'a idempotent `.aios/runs/` satırı (tekrar çalıştırmak çift satır eklemez; satır sonu yoksa korunur).
- `overwrite=False`: mevcut `project.yaml`/`context.md` **asla** yazılmaz (`skipped_files`'a girer); `overwrite=True`
  yalnız bu iki dosyayı değiştirir, `.gitignore` her durumda yalnız ekleme yapar.
- **Yazım ve yarış güvenliği:** yeni dosya yaratma `O_CREAT|O_EXCL` ile ya da geçici dosyaya yazıp
  `os.link(tmp, hedef)` ile yapılır (`FileExistsError`/`EEXIST` → `skipped_files`; geçici dosya her durumda silinir;
  `os.link` `EPERM`/`ENOTSUP`/`EXDEV` verirse doğrudan `O_CREAT|O_EXCL` yoluna düşülür);
  varlık-denetimi-sonra-yaz kalıbı kullanılmaz. `os.replace` **yalnız** `overwrite=True` iken, yalnız
  `project.yaml`/`context.md` için kullanılır. Süreç içi kilit (modül düzeyinde tek `threading.Lock`; API yolunda çağrılar
  `asyncio.to_thread` ile geldiğinden `asyncio.Lock` kullanılmaz) aynı süreçteki eşzamanlı `init`
  çağrılarını sıraya dizer; **süreçler arası koruma `O_EXCL`/`os.link`'tir** (kilit değil). Dosya modu 0644, dizin sembolik bağı izlenmez (symlink'li `.aios` reddedilir).
- **Şablon kullanımı:** `init` `project.yaml`'ı D4 `detect` çıktısından `ProjectConfig` kurarak üretir;
  `config_templates/project.yaml` yalnız biçim/yorum başvurusudur, `init` tarafından okunmaz ve pakete girmez.
- UI yolu (`POST /api/projects/init`): aynı motor + `ProjectRegistry.add` (yalnız `api/`'de, port ile);
  `registered=true`. CLI yolu kayıt yapmaz (daemon çalışmayabilir).
- **Kabul edilen sınırlama:** `.gitignore` ekleme süreçler arası kilitsizdir; iki süreç aynı anda eklerse `.aios/runs/`
  satırı yinelenebilir (zararsız).
- `ProjectInitResult.created_files` yalnız gerçekten yazılanları, `skipped_files` atlananları listeler.

### D7 — CLI (`aios_daemon/cli.py`)
`aios doctor [--json]`, `aios init [path] [--git] [--overwrite]`, `aios bootstrap` (eksik config'i üretir),
`aios serve` (daemon'u başlatır; D2). Giriş noktası `[project.scripts] aios = "aios_daemon.cli:main"` (U7).
Çıkış kodları: doctor D3'teki; init başarı 0, doğrulama/izin hatası 2. `main(argv) -> int` (testlenebilir).

### D8 — Bootstrap ve kurulum modu (K2)
- **Şablonlar:** `config.yaml` + `routing_policy.yaml` varsayılanları paket verisidir
  (`aios_daemon/system/templates/`, `importlib.resources`; hatch wheel'e dahil); `daemon/config_templates/`
  ile birebir aynı olduğu testle doğrulanır (U5). Şablonlar mevcut yorumlu örneklerdir; yalnız PATH'te bulunan
  sürücüler etkin gelir, bulunmayanlar yorum satırı kalır. Ad eşlemesi:
  `config_templates/app.yaml` → `~/.aios/config.yaml`, `config_templates/routing.yaml` →
  `~/.aios/routing_policy.yaml` (`project.yaml` şablonu bootstrap'e girmez; D6). **Var olan dosyaya yazılmaz**
  (`skipped_files`): yeni dosya `O_CREAT|O_EXCL` ya da geçici dosya + `os.link(tmp, hedef)` ile yaratılır
  (`EEXIST` → `skipped_files`); `os.replace` bootstrap'te kullanılmaz (yalnız açık `overwrite=True` isteyen
  yollar için, D6). Eşzamanlı iki bootstrap çağrısı süreç içi tek modül düzeyi `threading.Lock` ile
  sıralanır (API yolu `asyncio.to_thread` ile çağırır; süreçler arası koruma `O_EXCL`/`os.link`'tir); ikincisi dosyaları `skipped_files`'ta görür, hiçbir dosya ezilmez.
- **İzinler** (mevcut `osutil/fsperm` yaklaşımına atıfla: dizin 0700, dosya 0600): `~/.aios` yoksa 0700
  açılır; **varsa modu denetlenir ve grup/diğer biti açıksa 0700'e sıkılaştırılır** (`os.chmod`; başarısızsa
  `hints`'e uyarı). `~/.aios` sembolik bağ, dizin olmayan ya da başka kullanıcıya ait ise **hiçbir şey yazılmaz**
  (`hints`'e açıklama, boş `created_files`); dizin yaratılamaz/yazma `OSError` ise `hints`'e çevrilir, istisna fırlatılmaz. `config.yaml`, `routing_policy.yaml` ve token dosyası `0600` üretilir. A2'de bunun için
  `osutil/fsperm`'e küçük bir yardımcı (`ensure_private_dir`, `write_private_new`) eklenir; `osutil` en alt
  katman olduğundan `system/` onu import edebilir. `write_private_new` önce tam içeriği geçici dosyaya
  yazar, `os.link` ile yayımlar (hedef yarım içerikle görünmez), geçici dosyayı her durumda siler.
- **`restart_required`:** `bootstrap(running=…)` ile verilen çalışan ayarlar, yazılan/var olan `config.yaml`'dan
  yüklenenle karşılaştırılır; `host`, `port`, `token_path` ya da `aios_home` farklıysa `restart_required=true`,
  `mode="setup"` olur (ve `hints`'e açıklama). `BootstrapResult.hints` izin uyarılarını da taşır.
- **Kurulum modu:** `api/__main__` `config.yaml` yoksa çıkmak yerine `DaemonSettings()` varsayılanlarıyla
  (loopback, 7337, `~/.aios`) kısıtlı uygulamayı kurar: yalnız `GET /api/health` (`{"status":"ok","mode":
  "setup"|"normal"}`, `SystemHealth`) ve `/api/system/*` çalışır; diğer tüm uçlar ve WS **503
  `setup_required`** döner (güvenlik: token ve Origin kuralları aynen geçerli). Bozuk (var ama geçersiz)
  config **kurulum modu değildir**: eskisi gibi çıkış kodu 2.
- **Geçiş (karar):** bootstrap başarılı olunca **süreç içi yeniden kurulum** denenir: uygulama bir
  `AppRuntime` kabuğuyla kurulur; bootstrap sonrası kabuk `load_app_config` → mevcut `create_app` yoluyla tam
  uygulamayı (havuz, depolar, hub'lar) **aynı süreçte** kurar ve istekleri ona devreder, `mode` `normal` olur.
  `create_app`'in yaşam döngüsü (kilit, havuz, depo açılışı/kapanışı) tek bir yerde kaldığı için kabuk yalnız
  "ilk kez ya da bootstrap'ten sonra bir kez" `lifespan` mantığını çağırır; kurulum başarısız olursa kurulum
  modunda kalır ve `503 setup_failed` + sırsız `detail` döner (daemon düşmez). **Yedek (A2'de süreç içi
  geçiş testle kanıtlanamazsa):** bootstrap `mode="setup"` + `restart_required` döner ve UI/CLI
  "daemon'u yeniden başlat" der; masaüstü kabuğu zaten daemon'u health ile bekleyip yeniden başlatabilir
  (ADR-003); Rust'a orkestrasyon mantığı **yazılmaz**. Karar kriteri: A2'de `create_app` yaşam döngüsü
  parçalanmadan sarılabiliyorsa süreç içi, aksi hâlde yedek (gerekçe "Uygulama durumu"na yazılır).
- Kurulum modunda `api/security` token/Origin mantığı çalışır; token dosyası bootstrap öncesi de üretilir
  (UI token'ı okuyabilsin) — `~/.aios` `0700` açılır.
- **Güvenlik denetimi (mevcut durum, `api/security.py`):** `LocalGuard` her HTTP/WS isteğinde sırayla **Host
  başlığı beyaz listesi (DNS rebinding) → Origin beyaz listesi → token** denetler; Host denetimi zaten vardır.
  Kurulum modu aynı `LocalGuard`'ı kullanır (`DaemonSettings()` varsayılan host/port'tan beyaz listeyi
  türetir), bu yüzden kurulum modu **yeni açık oluşturmaz**: yalnız `GET /api/health` kimliksizdir ve o da
  Host/Origin denetiminden geçer. Kurulum modunun beyaz listesi varsayılan `127.0.0.1:7337`/`localhost:7337`
  içindir.
- **Host/port ve geçiş:** şablondaki `host`/`port` kurulum modu varsayılanlarıyla (`127.0.0.1:7337`) aynı kalır.
  Bootstrap sonrası yüklenen config farklı host/port içeriyorsa (kullanıcı elle değiştirmişse) süreç içi geçiş
  **yapılmaz** (dinleyici ve Host beyaz listesi çalışan sokete bağlıdır); bootstrap `mode="setup"` +
  `restart_required` yedeğine düşer ve "daemon'u yeniden başlat" der.

### D9 — REST uçları (`api/routes_system.py`; A2'de uygulanır)
- `GET /api/health` (kimliksiz; `SystemHealth`), `GET /api/system/doctor` (`DoctorReport`),
  `POST /api/system/bootstrap` (`BootstrapResult`), `POST /api/projects/init` (`ProjectInitRequest` →
  `ProjectInitResult`; normal modda, `ProjectRegistry` ile). `/api/system/*` kurulum modunda da açıktır; hepsi
  token + Origin korumalıdır (health hariç). Günlüklerde yol dışında içerik yok; hata gövdeleri sırsız.
- Doctor uç çağrısı event-loop'u bloklamaz (alt süreçler asyncio ile, toplam üst sınır ~15 sn).

### D10 — Telemetri ve token
Doctor/init/bootstrap hiçbir `ExecutionTelemetry`/`session_calls` yazmaz; `lab.db`/`runs.db`/`sessions.db`
şemaları değişmez.

### D11 — UI tasarım anayasası ve yeniden yazım (8B/8C; K3, U3, U9)
Plan Bölüm 1 aynen geçerlidir: 3 derinlik katmanı (sakin yüzey `220px` şerit + `max-width:780px` akış; akış
içi eylem kartları; isteğe bağlı sağ çekmece), tek tuvalde Ask·Design·Build, `Cmd+K` komut paleti (ikincil
düğmelerin ≥%60'ı oraya), renk yalnız sinyal (amber/kırmızı/yeşil), token'lar (`#0C0C0E`/`#131316`/`#18181C`,
`1px rgba(255,255,255,.07)`). Sabit sağ panel, çoklu kota rozeti, renkli model etiketi ve Lab mini
widget'ları kaldırılır. Kısıtlar: **satır içi stil yok; font-src 'self'** → `Inter`/`JetBrains Mono` yerine
sistem sans/mono yığını (U9); dosyalar `ui/src/{styles,layout,components,screens}` (U3); mevcut onay ve API
davranışları (plan onayı, merge onayı, ESCALATED müdahalesi, token akışı, WS yeniden bağlanma) korunur; eski
vitest testleri yeni bileşenlere **taşınır**, kapsam düşmez (test sayısı ve kapsam alt sınırı 8B başında
ölçülüp kaydedilir). **Kısayollar (B1'de uygulanan, ölçülebilir):** modifikatör yalnız macOS'ta `Cmd` (`metaKey` ve `ctrlKey`
değil), diğer platformlarda `Ctrl`; tuş `e.code` ile eşlenir (`KeyK`/`KeyB`/`KeyI`; klavye düzeninden bağımsız);
`Alt`/`Shift` ile birlikte ya da IME bileşimi/`repeat` sırasında yok sayılır. `Cmd+K` paleti açar/kapatır (yazı
alanında da çalışır); `Cmd+B` sol şeridi (220px) aç/kapa; `Cmd+I` sağ çekmeceyi (inspector) aç/kapa; `B`/`I` yazı
alanında (`input`/`textarea`/`contenteditable`) ya da palet açıkken **tetiklenmez** (tarayıcı/editör davranışı
korunur). Onboarding/Kurulum Kontrolü `mode=setup` ve doctor `blocked` durumlarında açılır.

> **ADR-010 ile değişti (2026-12-15):** 220px şerit + 780px akış + sağ çekmece düzeni beş bölgeli IDE ızgarasına, "sabit sağ panel kaldırılır" kalıcı ajan paneline, `Cmd+I` çekmece anlamı "etkin koşunun Değişiklikler alt sekmesi" anlamına dönüştü. Renk/CSP/modifikatör/korunan davranış kuralları geçerli kalır. Bkz. `docs/adr/010-ide-duzeni.md`.

### D12 — Açık kaynak paketi (8D; K1, K4)
`LICENSE` (MIT), `README.md` (İngilizce ana) + `README.tr.md`, `CONTRIBUTING.md` + `CONTRIBUTING.tr.md`
(her ikisi birbirine bağlanır), `examples/config.example.yaml`, `examples/routing_policy.example.yaml`
(yorumlu; paket şablonlarıyla aynı kaynak, testle eşit). Doğrulama (U8): geçici `HOME` ile sıfırdan kurulum →
`aios bootstrap` → `aios doctor` → `aios init` → mock sürücülü koşu, uçtan uca testle; gerçek LLM koşusu elle.

## Reddedilen seçenekler
- **Doctor'ı daemon içine gömüp yalnız REST'ten sunmak:** daemon kurulu değilken/çökmüşken çalışmaz.
- **Kurulum modunu ayrı bir küçük uygulama/süreç yapmak:** iki yaşam döngüsü, port devri yarışı; tek `create_app`
  yolu tercih edildi.
- **Rust tarafında bootstrap/yeniden başlatma mantığı:** ADR-003 "ince kabuk" kuralını bozar.
- **`init` ilk commit'i de atsın:** kullanıcının geçmişine izinsiz yazar (K5); yalnız ipucu.
- **Sürücü `health_check()`'ini sürüm döndürecek biçimde genişletmek:** `drivers/` değişir (Faz 8 sınırı dışı).
- **Web fontu gömmek:** CSP `font-src 'self'` ve paket boyutu; sistem yığını yeterli.

## İş paketleri (dosya sahipliği çakışmaz)
Her paket **taze** worktree'de; denetim taze alt ajanla; iş bitince `git worktree remove`.
- **Ön adım + A1 — katman, sözleşme, saf çekirdek** (**UYGULANDI**). `docs/adr/009…`, `CLAUDE.md`,
  `docs/ARCHITECTURE.md`, `contracts/system.py`, `system/{__init__,report,detect}.py`,
  `tests/unit/{test_contracts_system,test_system_report,test_system_detect,test_import_rules}.py`.
- **8A-A2 — I/O motoru, CLI, API** (A1'den sonra). `system/{ports,doctor,initializer,bootstrap}.py`,
  `system/templates/*` (+ `pyproject.toml` paket verisi/`[project.scripts]`), `cli.py`,
  `api/{routes_system,app,__main__}.py` (kurulum modu, D8), `contracts/api.py` (`HealthResponse` → `SystemHealth`
  uyumu; `gen:types` çıktısı), testler: `tests/unit/test_{system_doctor,system_init,system_bootstrap,cli}.py`,
  `tests/api/test_{system,setup_mode}.py`; Python+TS örnek repo fikstürleriyle `init`.
- **8B — UI kabuğu ve `Cmd+K`** (A2'nin OpenAPI çıktısından sonra). `ui/src/{styles/tokens.css,layout/AppShell,
  components/CommandPalette}`, eski sabit panellerin kaldırılması, testlerin taşınması.
- **8C — Akış kartları, çekmece, onboarding** (8B'den sonra). `ui/src/components/{InlineCards,InspectorDrawer,
  OnboardingModal}`, `ui/src/screens/{Workspace,Lab,Settings}`; ASK/DESIGN/BUILD yüzeyleri.
- **8D — Açık kaynak paketi ve uçtan uca** (8A–8C'den sonra). `README*.md`, `CONTRIBUTING*.md`, `LICENSE`,
  `examples/*`, `tests/e2e/test_e2e_onboarding.py`, ARCHITECTURE.md içerik güncellemesi, bu ADR "Uygulama durumu".
Sıra: Ö+A1 → A2 → 8B → 8C → 8D (8B bileşen iskeleti A2 ile paralel başlayabilir).

## DoD (testle doğrulanabilir)
Durum: **G** = doğrulandı, "G: bekliyor" = ilgili pakette doğrulanacak.
1. **Sözleşmeler:** `DoctorCheckItem/DoctorReport/ProjectInitRequest/ProjectInitResult/BootstrapResult/SystemHealth`
   şemaları, `extra="forbid"`, güvenli varsayılanlar — **G: tamam (Ö+A1)**.
2. **Toplama:** `aggregate` kuralları (core/config fail → blocked; sürücü yok → blocked; fail/warn → degraded;
   hepsi pass → ready; çıkış kodları 0/1/2) — **G: tamam (Ö+A1)**.
3. **Tespit:** Python+uv, Node/TS (scripts'e göre), Rust, Go, bilinmeyen; çıktı `ProjectConfig`'e uyar —
   **G: tamam (Ö+A1)**.
4. **Mimari:** `test_import_rules` `system/` allowlist, yasak yönler, saf modüller, kapalı dünya, `cli` kuralı —
   **G: tamam (Ö+A1)**; IO modülleri eklendikçe otomatik denetlenir (A2).
5. **Doctor:** sahte portlarla 5 kategori, zaman aşımı, sır içermeyen çıktı, `--json`, çıkış kodları —
   çekirdek (`run_doctor`, portlar, kategoriler, zaman aşımı, sır sızıntısı) **G: tamam (A2a)**;
   `--json`/çıkış kodu CLI bağlaması **G: tamam (A2c)**.
6. **Init:** `overwrite=False` mevcut dosyaya yazmaz; `.gitignore` idempotent; commit atılmaz; ilk commit yoksa
   ipucu; Python ve TS örnek repolarında doğru `project.yaml`; UI yolunda kayıt — **G: tamam (A2b motor; A2c API kaydı)**.
7. **Bootstrap + kurulum modu:** config yokken daemon açılır; yalnız health/`system` çalışır, diğerleri 503
   `setup_required`; bootstrap sonrası normal mod (süreç içi ya da yedek, D8); bozuk config hâlâ çıkış 2; şablonlar
   wheel'de (`importlib.resources`); **eşzamanlı çağrı testi:** iki eşzamanlı `bootstrap` ve iki eşzamanlı `init`
   (`overwrite=False`) hiçbir dosyayı ezmez, her hedef için tam olarak bir çağrı `created_files`'ta, diğeri
   `skipped_files`'ta görür; `~/.aios` modu gevşekse 0700'e sıkılaşır, config/token 0600 — **G: bootstrap/init eşzamanlılık, izin ve şablon testleri tamam (A2b); kurulum modu/503/süreç içi geçiş/`restart_required`/`setup_failed`/bozuk config çıkış 2 **G: tamam (A2c)**.
8. **API:** `/api/system/*`, `/api/projects/init` token/Origin korumalı; `/api/health` `mode` döner;
   `npm run gen:types:check` yeşil — **G: tamam (A2c)**.
9. **UI:** tasarım anayasası maddeleri (sabit sağ panel yok, `Cmd+K`, `Cmd+B`, çekmece), CSP/satır içi stil
   kuralı, taşınan testler, kapsam düşmedi — **G: bekliyor (8B/8C)**.
10. **Paket:** iki dilli README/CONTRIBUTING, MIT `LICENSE`, örnek config'ler; geçici `HOME`'da sıfırdan kurulum →
    doctor → init → mock koşu; elle duman: gerçek CLI ile ilk koşu — **G: kısmen (D3)**: geçici `HOME`'da `uv sync` → `bootstrap` (idempotent) →
    `doctor`/`--json` (çıkış 0) → `init` (3 dosya, commit yok, yeniden çalıştırma `Atlandı`) → `serve` + `/api/health`
    (`mode: normal`, tokensiz 401, tokenli 200) doğrulandı; `examples/config.mock.example.yaml` + README "LLM olmadan deneme" bölümü (geçici `HOME`: bootstrap → config kopyala →
    `doctor` ready/0 → `serve` → `/api/health`) uçtan uca doğrulandı (D3-F); mock koşu (run) belgelendi ve uçtan uca doğrulandı (E1): README curl adımları (`POST /api/projects/init` →
    `POST /api/runs` → snapshot) + `tests/e2e/test_e2e_onboarding.py`; varsayılan mock yalnız `{}` döner → koşu
    `ESCALATED/infra` ile biter (kod üretmez; boru hattının çalıştığının kanıtı, bilinçli sınır);
    elle duman (gerçek CLI) bekliyor.
11. **Dokunulmazlık:** `core/`, `workspace/`, `drivers/`, `session/`, `lab/`, `context/`, `desktop/` iş mantığı
    diff'te yok — **G: tamam (Ö+A1)**; her paket sonunda yeniden doğrulanır.
12. **Kapılar:** `ruff check`, `ruff format --check`, `pyright`, `pytest -q`; UI typecheck/test/build/
    gen:types:check; Rust `fmt/clippy/test` (kod değişmedi teyidi) + `cargo clean` — **Python kapıları: tamam
    (Ö+A1); UI/Rust: bekliyor**.

## Riskler ve açık işler
- D3 bulgusu (D3-F ile kapandı): belgede `mock` sağlayıcılı config yoktu → `examples/config.mock.example.yaml` eklendi
  (drift/doğrulama `test_examples.py`'de); doctor `mock` sürücüyü hazır sağlayıcı sayar. `aios serve` port bayrağı
  bilerek eklenmedi (`api/__main__` yalnız `--config` alır; port config'ten) — README bunu belgeler. Mock koşu E1 ile belgelendi
  (varsayılan mock kod üretmez; koşu `ESCALATED/infra`); `test_e2e_onboarding.py` eklendi.
- Süreç içi kurulum modu geçişi (D8) `create_app` yaşam döngüsünü sarmayı gerektirir; zor çıkarsa yedek
  (yeniden başlat) seçilir ve burada kayda geçer.
- Login-shell PATH çözümü GUI'de farklı olabilir; kalem yalnız `warn` verir.
- Yerel sunucu model adı eşlemesi (routing'deki ad ↔ `/models` kimliği) sağlayıcıya göre değişebilir; eşleşmeyen
  `warn` olur, engellemez.
- UI yeniden yazımı büyük bir yüzeydir; testlerin taşınması 8B başında sayılarla kaydedilir.
- `aios init` yazdığı `project.yaml` kapıları çalıştırarak doğrulamaz; yanlış komut ilk koşuda görünür.

## Uygulama durumu
- **Ön adım + A1 — tamam (2026-12-15):** bu ADR; `system/` katmanı ve import kuralları
  (`SYSTEM_PURE_MODULES`/`SYSTEM_IO_MODULES`, yasak yönler, `cli` kuralı); `contracts/system.py`;
  `system/report.py` (`aggregate`, `overall_status`, `exit_code`, `ready_providers`), `system/detect.py`
  (`detect_project`); testler. Hiçbir I/O modülü, CLI, API ya da UI değişikliği yok.
- **A2a — tamam (2026-12-15):** `system/ports.py` (`CommandRunner`/`HttpProbe`/`Which` Protocol'leri +
  `SubprocessRunner`, `HttpxProbe`, `ShutilWhich`; HTTP async, gövde 64 KB'ta kırpılır, yönlendirme izlenmez,
  bağlantı hatası `ProbeError`) ve `system/doctor.py` (`async run_doctor(*, home, env, runner, http, which,
  python_version=None, login_env_resolver=None) -> DoctorReport`; 13 kalem sabit sırada: git/uv/python/login_path,
  aios_home/worktrees/lab_db/app_config/routing_policy, her CLI sağlayıcı, her yerel sağlayıcı, daemon health;
  kalem istisnası fail/warn olur, sır değerleri ayıklanır). Testler: `test_system_doctor.py`,
  `test_system_ports.py`. `~/.aios` yazılmaz; CLI/API bağlaması A2b/A2c.
- **A2b — tamam (2026-12-15):** `osutil/fsperm.ensure_private_dir`/`write_private_new`; paket şablonları
  (`system/templates/`, `config_templates/` ile drift testi); `system/bootstrap.py` (`bootstrap`,
  `restart_required`); `system/initializer.py` (`init_project`, `InitError` kodları: `invalid_project`,
  `forbidden_path`, `not_git_repo`, `unsafe_target`, `init_failed`); `BootstrapResult.hints`/`restart_required`;
  `DoctorCheckItem.fix_hint` boş → `None`. API ve CLI bekliyor (A2c).
- **A2c — tamam (2026-12-15):** `cli.py` (`aios doctor [--json]` renkli tablo, NO_COLOR/tty duyarlı, çıkış 0/1/2; `init [path] [--git] [--overwrite] [--json]`, InitError → stderr + çıkış 2; `bootstrap [--json]`, blocked → 2; `serve` → `os.execv(sys.executable, [..., "-m", "aios_daemon.api", ...])`, argümanlar ayrıştırılmadan geçer); `[project.scripts] aios`, `aios-daemon`. `api/routes_system.py` (`GET /api/system/doctor`, `POST /api/system/bootstrap`, `POST /api/projects/init`; `create_app(doctor_factory=, token=)`; doctor kendi `/api/health`'ini ağa çıkmadan yanıtlar — `SelfAwareProbe`; olay döngüsünde kendine HTTP zaten kilitlenmez, httpx asenkron). Hata kodları: init `invalid_project`/`not_git_repo` 400, `forbidden_path`/`unsafe_target` 403, `init_failed` 500; bootstrap güvenlik reddi 409 `unsafe_home` (`BootstrapResult.blocked`); kısmi OSError 200 + hints; doctor zaman aşımı 504 `doctor_timeout`. `/api/projects/init` normal modda `ProjectRegistry`'ye kaydeder (`project_exists` hata değil → `registered=true`; başka kayıt reddi 200 + hint). `HealthResponse` = `SystemHealth` (`mode`). **Kurulum modu: SÜREÇ İÇİ geçiş uygulandı** (`api/runtime.py`, `AppRuntime`): `create_app`'in lifespan'ı parçalanmadı; tam uygulamanın `router.lifespan_context`'i tek bir arka plan görevinde girilip çıkılır (giriş/çıkış aynı görev → iptal kapsamı sorunu yok), token `create_app(token=…)` ile korunur, kapanışta (SIGTERM) önce tam uygulama kapanır. host/port/token_path/aios_home farkı → `restart_required` (geçiş yok); geçiş hatası → kurulum modunda kal, 503 `setup_failed` (sırsız, kırpılmış ayrıntı; `/api/system/*` açık, bootstrap yeniden denenebilir). Yedek yol (yalnız restart) gerekmedi. `api/__main__`: config yok → kurulum modu (kilit alınmaz; tam uygulama geçişte alır), var-bozuk → çıkış 2. Küçük düzeltmeler: bootstrap `_unsafe_root` izin hatası → ipucu; "root veya farklı kullanıcıyla çalıştırmayın" ipucu; initializer ölü terim kaldırıldı (gerekçe yorumda); doctor `::1` → `http://[::1]:port`. UI: `schema.gen.ts`, `ApiClient.systemDoctor/systemBootstrap/initProject`, tip takma adları. **A2c-F düzeltmeleri:** kurulum uygulaması da tam uygulamayla aynı `CORSMiddleware`'i taşır (LocalGuard önce, CORS en son eklenir → en dışta; ön uçuş token'sız CORS'ta cevaplanır, catch-all 503'ten etkilenmez); kurulum modu başlarken `daemon.lock` yalnız sınanır ve bırakılır — çalışan daemon varsa token ezilmez, `__main__` çıkış 3 / lifespan `startup.failed`; `POST /api/projects/init` yol/yasak/git-kökü doğrulamasını (tek `resolve`) dosya yazmadan ÖNCE yapar (init_git açıkken git şartı aranmaz); `aios doctor` toplam 30 sn zaman aşımı (çıkış 2). Kurulum modunda uvicorn ile gerçek soket testi yok (TestClient + AppRuntime).
- **C4 — tamam (2026-12-15):** `ui/src/screens/system/`: `SetupGate` (token sonrası `GET /api/health`; `mode:"setup"` → kabuk yerine `SetupScreen`, okunamazsa normal kabuk), `SetupScreen` (tek "Kurulumu başlat" → bootstrap → sağlık yeniden okunur → süreç içi normal kabuk; bilgi/ipucu yoksa otomatik, varsa özet + "Devam et"; 409 `unsafe_home` açık mesaj ve **otomatik yeniden deneme yok**, 503 `setup_failed`, `restart_required` → "daemon'u yeniden başlatın"; isteğe bağlı "Sistem sağlığını kontrol et"), `SettingsScreen` (açılışta doctor, "Yeniden çalıştır", kategoriye göre kontroller + kopyalanabilir `fix_hint`, 504 `doctor_timeout` sakin mesaj, idempotent bootstrap düğmesi, `ProviderHealthBar` buraya taşındı), `NewProjectDialog` (`ProjectInitRequest`: yol + `init_git_if_missing` + `overwrite`; sözleşmede ad alanı yok, ad klasörden türer; yazılan/atlanan dosyalar; "hiçbir şey commit edilmez"; `invalid_project`/`not_git_repo`/`forbidden_path`/`unsafe_target`/`init_failed` Türkçe; başarıda liste yenilenir ve yeni proje seçilir). Giriş noktaları: kenar çubuğu Projeler başlığında "+ Proje" (mevcut "+ Yeni" taslak davranışı korunur) ve Cmd+K "Yeni proje ekle" / "Sistem Sağlığı (Doctor) çalıştır" (`setNewProject`, `requestDoctor`). `ApiClient.health()`. C2 minörleri: `SessionScreen` `useProjects()` kullanır (çift istek yok); süzgeç seçili oturumu gizlerse seçicide "Seçili oturum (süzgeç dışında)" seçeneği; süzgeç testi aktif+arşiv URL'lerinde `project_id`/`drafts_only` doğrular. UI kapıları: typecheck/test/build/gen:types:check yeşil.
- **C4-F — tamam (2026-12-15):** `SetupScreen` yalnız sağlık `mode:"normal"` dönerse kabuğa geçer (bootstrap 200 + `mode:"setup"` ya da sağlık okunamazsa "Devam et" yok, "Yeniden kontrol et"/yeniden deneme açık); `SetupGate` sağlık okunamazsa 3 deneme (geri çekilmeli) sonra "Daemon'a ulaşılamadı" + "Yeniden dene" (kabuğa düşmez); `NewProjectDialog` yeni projeyi normalize yolla eşler, ad eşleşmesi yalnız tekse.
- **D3 — tamam (2026-12-15):** sıfır `HOME`'da README "Quick start" adım adım doğrulandı (DoD 10 kısmen, yukarıya
  bakın); README/README.tr düzeltmeleri: UI token'ı `sessionStorage`'da tutulur ("yalnız bellek" değil),
  `Cmd+Enter` ya da `Ctrl+Enter` her platformda gönderir. Kod değişikliği yok.
- **D3-F — tamam (2026-12-15):** mock örnek config + README/README.tr "LLM olmadan deneme" bölümü; doctor `mock` sürücüyü `pass` sayar (yalnız bu sürücü varken `ready`/0); `aios init` `base_branch`'i deponun geçerli dalından okur (`symbolic-ref`, commit yokken de; detached/okunamazsa `main`).
- **E1 — tamam (2026-12-15):** mock sürücüyle ilk koşu belgelendi (README/README.tr curl adımları, geçici `HOME` + 47391 portunda elle doğrulandı) ve `daemon/tests/e2e/test_e2e_onboarding.py` eklendi (bootstrap → mock config → init+kayıt → koşu → `ESCALATED/infra`, depo dokunulmaz). Üretim kodu değişmedi; varsayılan mock'u koşuyu tamamlar hale getirmek bilinçli yapılmadı (`drivers/` dokunulmaz).
- **E2 — tamam (2026-12-15):** (1) `daemon.lock` pid'i: yalnız `flock` alındıktan SONRA yazılır; `release_instance_lock` kilidi bırakmadan ÖNCE dosyayı boşaltır (başlangıç sınaması/probe ve temiz kapanış pid izi bırakmaz). Çökmede kalan eski pid kilidi tutmaz (OS kilidi düşer; "zaten çalışıyor"/çıkış 3 yalnız `flock` gerçekten tutuluyken, pid yalnız bilgi amaçlı okunur) ve sonraki `acquire` üzerine yazar. (2) `init_git_if_missing=True` + mevcut git deposunun ALT dizini: `init_project` `_git_state` içinde dosya/`git init` yazmadan `not_git_repo` ("git reposunun kök dizini olmalı") ile reddeder; API aynı kodu 400/422 döner, kayıt denenmez. Git dizininin içi (`.git` bileşeni, `.git/hooks`) ve çıplak (bare) depo da `git init`/yazma öncesinde `not_git_repo` ile reddedilir (`rev-parse --is-inside-git-dir`/`--is-bare-repository`; `validate_location` `.git` bileşenini reddeder): iç içe `.git/.git` ve git dizinine `.aios` yazılmaz. CLI `aios init` de aynı `init_project`'i kullanır, yani alt dizini de reddeder (kayıt iddiası olmasa da tek tutarlı kural: proje kökü = git kökü). Testler: `test_main_exit.py`, `test_system_initializer.py`, `test_system.py`.
- **I1 — tamam (2026-12-15):** UI i18n: varsayılan dil `en`, `tr` seçilebilir (Ayarlar'da dil düğmesi ve Cmd+K "Language: English" / "Dil: Türkçe"; seçim `localStorage` `aios.locale`, `<html lang>` ayarlanır). Bağımlılıksız küçük modül `ui/src/i18n/` (`en.ts` kaynak, `tr.ts` aynı anahtar kümesini tip düzeyinde zorunlu kılar; `t`/`tn`/`formatNumber`/`formatDateTime`; `I18nProvider` token kapısı ve kurulum ekranı dahil tüm ağacı sarar). Daemon'dan gelen metinler (doctor `detail`/`fix_hint`, hata `message`) olduğu gibi gösterilir; hata KODU eşlemeleri iki dilde. Testler: anahtar eşliği, varsayılan `en`, dil geçişi, İngilizce ekran dumanı ve i18n dışında Türkçe metin sabiti bulan sezgisel koruma (test varsayılanı `tr`). Daemon/desktop değişmedi.

# ADR-014: Windows desteği (masaüstü kabuğu + daemon)

- **Durum:** Kabul edildi (2026-12-18); uygulandı, Windows'ta gerçek çalıştırma CI'a bırakıldı (bkz. "Uygulama durumu")
- **Kapsam:** `desktop/src-tauri` (`src/platform/`, `daemon_boot.rs`, `tests/boot_windows.rs`),
  `daemon/src/aios_daemon/osutil/` (`proc.py`, `fsperm.py`, `filelock.py`), `api/app.py`,
  `api/project_files.py`, `api/project_search.py`, `config/env_resolver.py`, `system/providers.py`,
  `system/doctor.py`, `lab/policy_manager.py`, `.github/workflows/ci.yml`
- **İlgili:** ADR-003 (Tauri kabuğu; "Yalnız macOS arm64" kısıtı), ADR-002 (worktree), ADR-009 (doctor)

## Bağlam
Masaüstü kabuğu ve daemon bugün macOS/Unix varsayar: Rust'ta `setsid`/`killpg`/`$SHELL -lc`/0600 kipi,
Python'da `killpg`/`start_new_session`/`fcntl.flock`/`os.pread`/`dir_fd`/`O_NOFOLLOW`/POSIX kipleri.
Hedef: aynı sözleşmeyle (ADR-003 §5: yeni süreç grubu, zarif durdurma + 35 sn + zorla sonlandırma,
yetim bırakmama; CLAUDE.md "her alt süreç kendi grubunda, stdout/stderr ayrı") Windows'ta çalışmak.
Linux paketi ayrı iştir (ADR kapsamı dışı; Unix kodu Linux'ta da aynen geçerlidir).

**Değişmez kural:** macOS/Linux davranışı birebir aynı kalır. Rust'ta Unix kodu yalnız
`daemon_boot.rs`'ten `platform/unix.rs`'e taşındı (aynı çağrılar, aynı sıra); Python'da Unix dalları
önceki çağrıların aynısıdır.

## Envanter ve kararlar
Satır numaraları ADR öncesi `main` (f3c0d12) içindir.

### D1. Süreç başlatma ve süreç grubu (Rust)
| Unix noktası | Windows karşılığı |
|---|---|
| `daemon_boot.rs:13-14` `std::os::unix::{fs,process}` | `platform/` modülü: `#[cfg(unix)] unix.rs`, `#[cfg(windows)] windows.rs`; ortak yüzey `GroupId`, `spawn_daemon_process`, `request_stop`, `force_kill`, `group_alive`, `forget_group`, `to_group`, `describe_exit`, `home_dir`, `create_private_dir`, `open_private_append`. `daemon_boot.rs` yalnız bunları çağırır. |
| `:892-896` `login_shell()` (`$SHELL`, `/bin/zsh`) ve `:901-922` `sh -c "exec uv run …"` + `pre_exec(setsid)` | `cmd.exe /d /s /c "<komut>"` (`%COMSPEC%`), `raw_arg` ile; `CREATE_NEW_PROCESS_GROUP \| CREATE_NO_WINDOW`; stdin `NUL`; stdout/stderr ayrı dosyalar. Varsayılan komut `uv run --project "<dir>" python -m aios_daemon.api` (`exec` yok; `cmd` bekler, Job tüm ağacı kapsar). `AIOS_DAEMON_CMD` Windows'ta `cmd /c` dizgesidir (ADR-003 §4 "`$SHELL -lc`" yalnız Unix). Gerekçe: Windows'ta login kabuğu kavramı yok; `cmd` her makinede vardır, PATH uygulamadan miras kalır. |
| `:918` `libc::setsid` (pgid = pid) | `CREATE_NEW_PROCESS_GROUP` (grup kimliği = pid, `CTRL_BREAK` hedeflenebilir) + **Job Object** (`CreateJobObjectW`, `AssignProcessToJobObject`). Kimlik tablosu `GroupId (pid) → HANDLE`. |
| `:924-931` `group_alive` = `killpg(pgid, 0)` | `QueryInformationJobObject(BasicAccounting).ActiveProcesses > 0` (lider çıksa da torun yaşıyorsa `true`; Unix semantiğiyle aynı). Job yoksa `false`. |
| `:934-939` `signal_group(SIGTERM)` | `request_stop`: `FreeConsole` → `AttachConsole(pid)` → `GenerateConsoleCtrlEvent(CTRL_BREAK_EVENT, pid)` (kendi Ctrl işleyicimiz geçici kapatılır; süreç geneli olduğundan `Mutex` altında). Daemon'da uvicorn `SIGBREAK`'i (`server.py: HANDLED_SIGNALS`) temiz kapanışa çevirir; yürüyen merge 30 sn beklenir (ADR-003 §5 ile aynı). |
| `:934-939` `signal_group(SIGKILL)`, `:478` çıkış SIGKILL yedeği | `force_kill`: `TerminateJobObject(job, 1)`; Job yoksa `taskkill /PID <pid> /T /F`. |
| `:941-943` `to_pgid` (`> 1`) | `to_group`: `> 4` (Idle/System'e asla dokunma). |
| `:218,275,284` `libc::pid_t` | `platform::GroupId` (`i32` / `u32`). |
| `:760-766` `ExitStatusExt::signal` | `platform::describe_exit` (Windows'ta yalnız çıkış kodu). |
| Job yaşam döngüsü | `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`: uygulama çökerse/kapanırsa daemon yetim kalmaz; `forget_group` tanıtıcıyı kapatır (ADR-003 "yetim bırakmama" kuralının Windows karşılığı). |

Bağımlılık: `[target.'cfg(unix)'.dependencies] libc = "0.2"` (değişmedi, yalnız hedefe bağlandı) ve
`[target.'cfg(windows)'.dependencies] windows-sys = "=0.61.2"` (`Win32_Foundation`, `Win32_Security`,
`Win32_System_Console`, `Win32_System_IO`, `Win32_System_JobObjects`; sürüm Cargo.lock'ta tauri
bağımlılığı olarak zaten vardı, yeni crate indirmez).

### D2. Dosya yolları ve ev dizini (Rust)
`:118-122` `HOME` → Windows'ta `USERPROFILE` (yoksa `HOME`, `C:\`). Python `Path.home()` de
`USERPROFILE` kullanır; böylece token (`%USERPROFILE%\.aios\daemon.token`) ve günlükler iki taraftan
aynı yoldadır. `DEFAULT_DAEMON_DIR` (`concat!(CARGO_MANIFEST_DIR, "/../../daemon")`) karışık ayraçla
Windows'ta çalışır. `AIOS_DAEMON_DIR` Windows'ta da geçerlidir (daemon repodan `uv` ile çalışır).

### D3. Günlük/dizin izinleri (Rust)
`:864-889` 0700/0600 → Windows'ta POSIX kipi yoktur: `create_dir_all` + `OpenOptions::append`.
Gizlilik kullanıcı profili dizininin miras ACL'inden gelir (`%USERPROFILE%` diğer kullanıcılara kapalı).
Açık kabul: ACL elle sıkılaştırılmaz (kapsam dışı; ADR-003 §9 tehdit modeli "aynı kullanıcıdaki kötü
niyetli süreç"i zaten kapsam dışı bırakır).

### D4. Alt süreç soyutlaması (Python): `osutil/proc.py`
Çağıranlar tek API kullanır; platform kararı yalnız burada (`is_windows()`; testlerde `sys.platform`
yamalanır).
| Unix noktası | Windows karşılığı |
|---|---|
| `proc.py:36-38` `_kill_group` = `os.killpg(pid, SIGKILL)` | `kill_tree(pid)`: `taskkill /PID <pid> /T /F` (+ `os.kill` yedeği; hata yutulur) |
| `proc.py` `start_new_session=True`, `antigravity_cli.py:209` | `group_popen_kwargs()`: Unix `{"start_new_session": True}`, Windows `{"creationflags": CREATE_NEW_PROCESS_GROUP \| CREATE_NO_WINDOW}` |
| `antigravity_cli.py:227` `os.killpg(pid, 9)` | `proc.kill_tree(pid)` |
| `drivers/*_cli.py` `create_subprocess_exec("claude"…)` (CreateProcess `PATHEXT`/`.cmd` çözmez; npm `claude.cmd`, `codex.cmd`, `gemini.cmd`) | `resolve_executable(name, env)`: Windows'ta `shutil.which` (env'in `PATH`'i, büyük/küçük harf duyarsız) ile tam yol; bulunamazsa ad aynen (`FileNotFoundError` semantiği korunur). `.cmd` doğrudan `CreateProcess`'e verilebilir. Komut satırı özel karakterleri sürücülerde zaten argv listesiyle ve istem stdin'den verilir. |
| `config/env_resolver.py:39` `$SHELL -l -i -c env` (`/bin/zsh`) | Windows'ta login kabuğu yok: `os.environ` döner (GUI ve kabuk PATH'i Windows'ta aynı kayıt defteri kaynağından gelir) |
| `system/providers.py:53-61` kurulum ipuçları (`curl … \| bash`), `~/.local/bin` | `install_hints(windows)`: `agy` için bağlantı (DOĞRULANMADI, betik yok); `extra_bin_dirs`: `AppData/Roaming/npm` eklenir |
| `system/doctor.py:207,223` `chmod u+rwx` ipucu | Windows'ta `icacls … /grant` ipucu |

### D5. Tek örnek kilidi: `osutil/filelock.py`
`api/app.py:9,125-165` `fcntl.flock` + `os.pread/pwrite` Windows'ta yoktur (içe aktarma bile başarısız
olurdu: daemon hiç açılmazdı). Yeni `try_lock/unlock/read_at_start/write_at_start`: Unix `flock`
(aynı anlam), Windows `msvcrt.locking(LK_NBLCK, 1)`. Kilitli bayt dosya başında değil
`LOCK_OFFSET = 0x4000_0000`'dadır; böylece sahibin pid'i (dosya başı) kilitliyken de okunabilir (Windows
kilitli bölgeyi diğer süreçlere kapatır) ve "zaten çalışıyor (pid N)" iletisi korunur. Süreç ölünce
kilit işletim sistemince düşer (Unix ile aynı).

### D6. Dosya izinleri ve atomik yazma (Python)
`osutil/fsperm.py` (tümü), `app.py:132,181`, `lab/policy_manager.py:174,593,598`,
`context/ast_indexer.py:457`: `chmod_private` / `fchmod_private` Windows'ta no-op (kip anlamsız;
`0o444` dosyayı salt-okunur yapardı). `ensure_private_dir` Windows'ta yalnız oluşturur. Atomik yazma
(`O_EXCL` geçici dosya → `fsync` → `os.replace`/`os.link`) NTFS'te geçerlidir; `os.link` sabit bağ
desteklemeyen dosya sistemlerinde mevcut `O_EXCL` yedeğine düşer. `policy_manager._fsync_dir` Windows'ta
atlanır (dizin tanıtıcısı açılamaz). `O_NOFOLLOW`/`O_NONBLOCK` kullanan yerler
(`context/slicer.py:232`, `drivers/google_cli.py:212`, `policy_manager.py:596`, `app.py:207`)
`getattr(os, …, 0)` ile okunur: bayrak yoksa 0.

### D7. Sembolik bağ ve yol güvenliği (`api/project_files.py`, `project_search.py`)
`dir_fd` ve dizin `fd`'si Windows'ta yoktur. Unix'teki "fd zinciri + `O_NOFOLLOW`" (TOCTOU'suz,
ADR-010 P6b) aynen kalır. Windows'ta `DirRef = yol dizgesi`: her bileşen için `lstat`; symlink **ve**
yeniden-ayrıştırma noktası (junction/mount point; `st_file_attributes & 0x400`, `DirEntry.is_junction`)
→ `symlink_rejected`; listelerde görünmez. `parse_rel` Windows'ta `:` (sürücü/ADS: `C:x`, `a:ads`) ve
sonda nokta/boşluk içeren bileşenleri reddeder. **Kabul edilen fark:** Windows'ta denetim ile açma arası
yarış penceresi vardır (TOCTOU tamamen kapanmaz); salt-okunur uçlar ve aynı-kullanıcı tehdit modeli
(ADR-003 §9) için kabul edildi. `\` zaten reddedilir (`parse_rel`).
Worktree tarafı (`workspace/worktree.py`): sembolik bağ üretimi/okuması git'e bırakılmıştır;
`~/.aios/worktrees/` Windows'ta `%USERPROFILE%\.aios\worktrees\` olur (kısa yol: uzun yol sınırı
için `git config core.longpaths` kapsam dışı). Satır sonları: git `core.autocrlf` kullanıcı
ayarıdır; daemon `git`'i alt süreç olarak çağırır, çıktıyı `\r\n`'e dayanarak ayrıştırmaz
(`line_strip="\r\n"` zaten ayarlıdır).

### D8. Test stratejisi
- **Platformdan bağımsız mantık** `monkeypatch(sys.platform)` ile her platformda koşar:
  `daemon/tests/unit/test_windows_support.py` (kwargs, `taskkill` çağrısı, `which`/PATHEXT, kilit
  dalı sahte `msvcrt` ile, `chmod` no-op, yol tabanlı `project_files` yürüyüşü gerçek dizinde).
- **Gerçek Windows** (`skipif(sys.platform != "win32")`): alt süreç zaman aşımı ağaç sonlandırma, kilit.
- **POSIX'e bağlı modüller** (`#!` sahte CLI betikleri, `sh -c`, kip bitleri) Windows'ta
  `daemon/tests/conftest.py::POSIX_ONLY` ile atlanır; macOS/Linux'ta hiçbir test atlanmaz.
- **Rust:** `tests/boot.rs` `#![cfg(unix)]` (değişmedi); `tests/boot_windows.rs` `#![cfg(windows)]`
  (`cmd`/`ping`/`python`: ağaç sonlandırma, zaman aşımı, çıkış kodu 3, ayrı günlükler). Birim:
  `daemon_boot::tests::default_command_quotes_dir_for_cmd`.
- **CI** (`ci.yml`, mevcut Ubuntu işlerine dokunulmadı): `daemon-windows` (ruff + `test_windows_support`
  katı; pyright katı, tüm pytest paketi `continue-on-error`), `desktop-windows` (`clippy -D warnings` katı;
  `cargo test` `continue-on-error`). Bilgi amaçlı adımlar ilk yeşil koşudan sonra katılaştırılır.
- **Yerel (macOS):** `cargo check/clippy --target x86_64-pc-windows-msvc` (rustup hedefi + resource
  derleyicisi için `llvm-rc` yoksa yalnız `-FO` çıktısını üreten sahte betik; bağlama yok).

## Kapsam dışı
- Kod imzalama (SmartScreen/Authenticode), MSI/NSIS paketi ve Windows yayın iş akışı (`release.yml` ayrı).
- Daemon'un uygulamaya gömülmesi (sidecar): uygulama daemon'u yine **repodan `uv` ile** çalıştırır
  (ADR-003 §1); Windows'ta `AIOS_DAEMON_DIR` geçerlidir. `uv` PATH'te olmalıdır.
- Windows ACL sıkılaştırma (D3), uzun yol (`MAX_PATH`) desteği, WSL.
- Windows'ta POSIX'e bağlı sürücü testleri (sahte CLI ikilileri) için `.cmd` karşılıkları.
- Yürüyen oturum/servis olarak çalıştırma, otomatik başlatma.

## Uygulama durumu
- **Uygulandı:** D1–D8 yukarıdaki kapsamda. macOS'ta kapılar yeşil (daemon ruff/pyright/pytest, Rust
  fmt/clippy/test); Windows hedefi için `cargo check/clippy --target x86_64-pc-windows-msvc
  --all-targets -D warnings` temiz.
- **Doğrulanmayan (Windows'ta gerçek çalıştırma yok):** `CTRL_BREAK_EVENT` ile zarif durdurma
  (`AttachConsole` başarısızsa 35 sn sonra Job zorla sonlanır; yürüyen merge'i bekleme sözü bu yolda
  zayıflar), `uv`'nin Ctrl+Break'i `python`'a iletmesi, `cmd /s /c` tırnaklama kenar durumları,
  Job atamasından önce doğan torunlar (çok kısa pencere), asyncio Proactor döngüsü + uvicorn
  etkileşimi, `.cmd` sürücülerinin gerçek çağrıları, Defender/antivirüs kaynaklı gecikmeler.
  İlk Windows CI koşusu bu maddeler için gerçek veridir; bilgi amaçlı adımlar ona göre katılaştırılır.

## Ek: bağımsız denetim düzeltmeleri
- **NTFS 8.3 kısa adlar (D7):** Windows'ta `parse_rel`, `~<rakam>` içeren her bileşeni (`GIT~1`,
  `NODEMO~1`) reddeder; ad tabanlı `.git`/`HIDDEN_*` denetimi kısa adla aşılamaz. Gerçek ada çözme
  yerine ret seçildi (basit, yarışsız; bedeli `a~1` adlı meşru dosyaların reddi). `project_search`
  aynı `parse_rel`'i kullanır. Ayrılmış aygıt adları (`CON`, `NUL.txt`, `COM1-9`, `LPT1-9`) da reddedilir.
- **Job ataması (D1):** çocuk `CREATE_SUSPENDED` ile başlar, Job'a atandıktan sonra
  `CreateToolhelp32Snapshot` + `ResumeThread` ile sürdürülür (torun kaçışı penceresi kapandı).
  Job oluşturulamazsa `taskkill /T` yedeği kalır. Sürdürme başarısızsa çocuk öldürülür.
- **Komut tırnaklama:** `windows_quote_path` sondaki `\` dizisini ikiler (`CommandLineToArgvW`).
  `%` içeren proje yolları desteklenmez (cmd, tırnak içinde `%VAR%` genişletir).
- **CI:** `daemon-windows`'a `ruff format --check` eklendi. `continue-on-error` adımları (pyright, tüm
  testler, `cargo test`) ilk yeşil koşudan sonra kaldırılacaktır.
- **Sürüm:** `release.yml`'de Windows girişi, CI `desktop-windows` ve `daemon-windows` ilk kez yeşil
  olunca açılır.

## Güncelleme: pyright katılaştırıldı
- İlk Windows CI koşusunda pyright 64 hata, pytest 3 toplama hatası verdi (`os.geteuid` modül düzeyinde
  `skipif`; `fcntl`/`killpg`/`getuid` çağrıları `is_windows()` arkasında olduğu için pyright daraltamadı).
  Unix'e özgü çağrılar artık `sys.platform != "win32"` ile de korunur (çalışma zamanı davranışı aynı);
  testler `sys.platform == "win32"` kapısıyla atlanır. `pyright --pythonplatform Windows` 0 hata.
- CI: Windows işinde pyright adımı katı (`continue-on-error` kaldırıldı); Linux işine ucuz bir
  `pyright --pythonplatform Windows` adımı eklendi. Tam pytest adımı Windows'ta gerçek koşu görülene
  kadar `continue-on-error` kalır.

## Güncelleme: Windows test takımı durumu
- İlk tam koşu (CI 50275382709): 464 geçti, 39 kırıldı; `test_main_setup_mode_exits_3_when_daemon_running`
  20 dk asılı kaldı. **Kök neden gerçek bir kilit hatası değil, test düzeneği:** testler `HOME`'u
  `tmp_path` yapıyordu, ama Windows'ta `Path.expanduser()` `USERPROFILE`'ı okur; ikinci örnek gerçek
  kullanıcı dizininde (başka bir `daemon.lock`) çalıştı, "daemon çalışıyor" görülmedi ve uvicorn
  başladı. `msvcrt.locking` (1 bayt, `LOCK_OFFSET`, `LK_NBLCK`) aynı süreçte ayrı fd'ler arasında da
  çakışır; bu yüzden kilit kodu değişmedi (yalnız `O_BINARY` ile açılır, pid satırı CRLF'e çevrilmez).
  Düzeltme: `tests/conftest.py` `monkeypatch.setenv("HOME", ...)` çağrısında Windows'ta `USERPROFILE`'ı
  da ayarlar.
- Gerçek Windows hatası: `mask_paths` yalnız POSIX yollarını maskeliyordu; Windows yolları (`C:\...`,
  UNC, `~\...`) hata iletisinde istemciye sızıyordu. Maskeleme genişletildi (birim testli):
  `\\?\`/`\\.\` cihaz öneki, JSON/repr kaçışlı çift ters bölü, her kolda en az bir segment
  (`~/`, `a:/b`, `\d+` dokunulmaz; UNC en az sunucu+paylaşım), doğrusal zamanlı (ReDoS testli).
  **Bilinen sınır:** boşluklu Windows yolları (`C:\Users\x\My Docs\f.py`) yalnız son kısmıyla
  (`…/My Docs\f.py`) görünür; ev dizini önce `~`e kısaltıldığından kullanıcı adı sızmaz.
- Test düzeltmeleri: POSIX kip bitleri iddiaları Windows'ta atlanır (içerik/atomiklik iddiaları
  koşar); `.git` silmede salt okunur nesneler için `rmtree_force`; `/` yerine sürücü kökü; `:` içeren
  dosya adı atlanır; sahte `gemini` için `.cmd`; UTF-8/LF yazım; zamanlayıcı çözünürlüğüne dayanıklı
  bekleme.
- CI: `pytest-timeout` (yalnız dev). `thread` yöntemi takılmada TÜM pytest sürecini `os._exit` ile
  öldürür; bu yüzden Windows tam test adımı her `test_*.py` dosyasını ayrı süreçte koşturur
  (`daemon/scripts/ci_per_file_pytest.sh`) ve geçen/kırılan/zaman aşımı özet tablosu yazar.
  Hâlâ CI ayrıntısı beklenenler: `test_runs::test_reconcile_completes_run_merged_after_grace`,
  `test_lifecycle` abort testleri (worktree silme/PermissionError şüphesi), `test_project_files`
  `test_tree_prefilter_cap`, `test_project_search::test_fixed_string_case_insensitive_default`,
  `test_providers::test_reset_closes_and_persists` (düzeltme denendi), `test_lab_policy::...conflicts`
  ve `...masks_path` (maskeleme düzeltmesi sonrası yeniden bakılacak).

## Not (2026-12-18): Windows tam test paketi yeşil ve bağlayıcı
- Windows daemon tam test paketi (dosya başına ayrı süreç, `scripts/ci_per_file_pytest.sh`) yeşil;
  `.github/workflows/ci.yml` içindeki `continue-on-error` kaldırıldı, adım artık bağlayıcıdır.
- Son kalan hata `test_shadow_runner::test_preempted_by_primary_work` sabit 2 sn bekleme yüzündendi
  (Windows'ta worktree + alt süreç kapıları yavaş); koşula bağlı, 30 sn üst sınırlı beklemeye çevrildi.
- Windows paketleme için kalanlar: `release.yml` Windows matrisi hâlâ kapalı (Tauri/NSIS paketi,
  daemon sidecar derlemesi, imzalama); Rust `cargo test` adımı bilgi amaçlı (`continue-on-error`) kalıyor.

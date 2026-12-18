//! Daemon yaşam döngüsü: bağlan (external) ya da başlat (owned), durum yayını, durdurma.
//!
//! Sözleşme: `docs/adr/003-tauri-ince-kabuk.md`. Burada iş mantığı YOKTUR: koşu, proje, Git ya da
//! ajan bilgisi tutulmaz; yalnız süreç başlatma/durdurma ve health yoklaması yapılır.
//!
//! Tauri'den bağımsız çekirdek (`boot_blocking`, `restart_detached`, `shutdown_owned`) bir
//! `StatusEmitter` ile çalışır; `boot` / `restart` yayıcıyı `AppHandle::emit` olarak bağlar.
//! Böylece entegrasyon testleri (`tests/boot.rs`) Tauri çalışma zamanı olmadan koşar.

use std::fs::{self, File};
use std::io::{self, Read, Seek, SeekFrom, Write};
use std::net::{SocketAddr, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, ExitStatus};
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::{Duration, Instant};

use serde::Serialize;
use tauri::{AppHandle, Emitter};

use crate::platform::{self, GroupId};

/// Daemon portu sabittir (ARCHITECTURE.md §2).
pub const PORT: u16 = 7337;
/// Webview'un ve kabuğun kullandığı taban adres.
pub const BASE_URL: &str = "http://127.0.0.1:7337";
/// `python -m aios_daemon.api` çıkış kodu 3 = "aynı aios_home için daemon zaten çalışıyor".
pub const EXIT_ALREADY_RUNNING: i32 = 3;
/// `killpg(SIGTERM)` sonrası SIGKILL'den önce beklenen süre (daemon merge için 30 sn bekleyebilir).
pub const STOP_GRACE: Duration = Duration::from_secs(35);
/// Tek health yoklamasının bağlantı + okuma zaman aşımı.
pub const HEALTH_TIMEOUT: Duration = Duration::from_millis(800);
/// Başlatılan daemon'un health'e yanıt vermesi için tanınan süre (ilk `uv` eşitlemesi dahil).
pub const START_TIMEOUT: Duration = Duration::from_secs(120);
/// Çıkış kodu 3 sonrası diğer daemon'un health'ini yeniden deneme süresi.
pub const ALREADY_RUNNING_RETRY: Duration = Duration::from_secs(5);
/// Başlatma ve izleme döngülerinin yoklama aralığı.
const POLL_INTERVAL: Duration = Duration::from_millis(200);
/// `external` daemon'un health yoklama aralığı (varsayılan; `BootConfig::external_poll`).
pub const EXTERNAL_POLL: Duration = Duration::from_secs(5);
/// `external` daemon art arda bu kadar yoklamada yanıt vermezse `failed` yayınlanır.
const EXTERNAL_MISSES: u32 = 2;
/// `external` daemon health'i kaybolunca yayınlanan `failed` mesajı.
pub const EXTERNAL_LOST_MESSAGE: &str = "Dış daemon yanıt vermiyor";
/// `shutdown_*`: devam eden durdurmaları beklerken `grace`'e eklenen pay (SIGKILL + reap süresi).
const SHUTDOWN_EXTRA: Duration = Duration::from_secs(3);
/// Günlük dosyası bu boyutu aşınca döndürülür (`.1`).
pub const LOG_ROTATE_BYTES: u64 = 10 * 1024 * 1024;
/// stdout günlüğü (`log_dir` altında).
pub const OUT_LOG: &str = "daemon.out.log";
/// stderr günlüğü (`log_dir` altında). stdout ile ASLA birleştirilmez.
pub const ERR_LOG: &str = "daemon.err.log";
/// Hata mesajındaki stderr özetinin azami uzunluğu (karakter).
const SUMMARY_MAX_CHARS: usize = 300;

/// Olay: `DaemonStatus` yükü; her durum değişiminde yayınlanır.
pub const EVENT_DAEMON_STATUS: &str = "aios://daemon-status";
/// Olay: yük yok; tepsi "Çık" / Cmd+Q sonrası webview'dan onay istenir.
pub const EVENT_QUIT_REQUESTED: &str = "aios://quit-requested";

/// Derleme anında gömülen varsayılan daemon dizini (`<repo>/daemon`).
pub const DEFAULT_DAEMON_DIR: &str = concat!(env!("CARGO_MANIFEST_DIR"), "/../../daemon");

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum DaemonState {
    /// Uygulama daemon'u başlattı, health henüz yanıt vermedi.
    Starting,
    /// Uygulamanın başlattığı daemon health'e yanıt veriyor.
    Ready,
    /// Health zaten yanıt veriyordu: dışarıdan açılmış daemon'a bağlanıldı, ona dokunulmaz.
    External,
    /// Başlatılamadı ya da düştü (otomatik yeniden başlatma yok; banner "Yeniden başlat" gösterir).
    Failed,
    /// Uygulamanın başlattığı daemon durduruldu.
    Stopped,
}

/// `daemon_status` komutunun dönüşü ve `aios://daemon-status` olayının yükü.
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
pub struct DaemonStatus {
    pub state: DaemonState,
    pub base_url: String,
    pub message: Option<String>,
}

impl DaemonStatus {
    pub fn new(state: DaemonState, message: Option<String>) -> Self {
        Self {
            state,
            base_url: BASE_URL.to_string(),
            message,
        }
    }
}

/// Ortamdan okunan başlatma ayarları (yalnız geliştirme/test için değiştirilebilir).
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct BootConfig {
    /// `AIOS_DAEMON_CMD`: verilirse başlatma komutunu TÜMÜYLE değiştirir (`$SHELL -lc '<cmd>'`).
    pub daemon_cmd: Option<String>,
    /// `AIOS_DAEMON_DIR`: varsayılan `DEFAULT_DAEMON_DIR`.
    pub daemon_dir: PathBuf,
    /// `AIOS_TOKEN_PATH`: varsayılan `~/.aios/daemon.token`.
    pub token_path: PathBuf,
    /// `~/.aios/logs` (daemon.out.log, daemon.err.log; 0600).
    pub log_dir: PathBuf,
    /// Uygulamada her zaman `PORT`; yalnız testler farklı boş port verir.
    pub port: u16,
    /// Health'in yanıt vermesi için tanınan süre (varsayılan `START_TIMEOUT`).
    pub start_timeout: Duration,
    /// SIGTERM ile SIGKILL arası bekleme (varsayılan `STOP_GRACE`).
    pub stop_grace: Duration,
    /// `external` daemon'un health yoklama aralığı (varsayılan `EXTERNAL_POLL`).
    pub external_poll: Duration,
}

fn home_dir() -> PathBuf {
    platform::home_dir()
}

fn non_empty_env(key: &str) -> Option<String> {
    std::env::var(key).ok().filter(|v| !v.trim().is_empty())
}

impl BootConfig {
    pub fn from_env() -> Self {
        let home = home_dir();
        Self {
            daemon_cmd: non_empty_env("AIOS_DAEMON_CMD"),
            daemon_dir: non_empty_env("AIOS_DAEMON_DIR")
                .map(PathBuf::from)
                .unwrap_or_else(|| PathBuf::from(DEFAULT_DAEMON_DIR)),
            token_path: non_empty_env("AIOS_TOKEN_PATH")
                .map(PathBuf::from)
                .unwrap_or_else(|| home.join(".aios").join("daemon.token")),
            log_dir: home.join(".aios").join("logs"),
            port: PORT,
            start_timeout: START_TIMEOUT,
            stop_grace: STOP_GRACE,
            external_poll: EXTERNAL_POLL,
        }
    }

    /// `$SHELL -lc` ile çalıştırılacak komut dizgesi.
    /// Varsayılan: `exec uv run --project '<dir>' python -m aios_daemon.api`.
    pub fn shell_command(&self) -> String {
        match &self.daemon_cmd {
            Some(cmd) => cmd.clone(),
            None => default_daemon_command(&self.daemon_dir),
        }
    }

    pub fn out_log_path(&self) -> PathBuf {
        self.log_dir.join(OUT_LOG)
    }

    pub fn err_log_path(&self) -> PathBuf {
        self.log_dir.join(ERR_LOG)
    }
}

/// POSIX sh için tek tırnaklı alıntı.
pub fn shell_quote(s: &str) -> String {
    format!("'{}'", s.replace('\'', r"'\''"))
}

/// Varsayılan başlatma komutu (Unix: `$SHELL -lc` ile `exec`; ADR-003 §5).
#[cfg(unix)]
fn default_daemon_command(dir: &Path) -> String {
    format!(
        "exec uv run --project {} python -m aios_daemon.api",
        shell_quote(&dir.to_string_lossy())
    )
}

/// Windows komut satırı için çift tırnaklı yol (platformdan bağımsız, her platformda test edilir).
/// `CommandLineToArgvW` kapanış tırnağından önceki `\` dizisini kaçış sayar (`C:\x\"` → `"`):
/// sondaki ters eğik çizgiler iki katına çıkarılır. Windows yollarında `"` olamaz. Bilinen sınır:
/// `cmd.exe` tırnak içinde bile `%VAR%` genişletir ve bunu güvenle kaçırmanın yolu yoktur; `%`
/// içeren proje yolları desteklenmez (ADR-014).
#[cfg_attr(not(windows), allow(dead_code))]
pub fn windows_quote_path(path: &str) -> String {
    let trailing = path.len() - path.trim_end_matches('\\').len();
    format!("\"{path}{}\"", "\\".repeat(trailing))
}

/// Windows: `cmd.exe /d /s /c` altında çalışır; yol çift tırnaklıdır.
#[cfg(windows)]
fn default_daemon_command(dir: &Path) -> String {
    format!(
        "uv run --project {} python -m aios_daemon.api",
        windows_quote_path(&dir.to_string_lossy())
    )
}

/// `GET /api/health` (token'sız) — yalnız `std::net`; 200 ve `"status":"ok"` ise `true`.
pub fn probe_health(port: u16, timeout: Duration) -> bool {
    let addr = SocketAddr::from(([127, 0, 0, 1], port));
    let Ok(mut stream) = TcpStream::connect_timeout(&addr, timeout) else {
        return false;
    };
    if stream.set_read_timeout(Some(timeout)).is_err()
        || stream.set_write_timeout(Some(timeout)).is_err()
    {
        return false;
    }
    // Host beyaz listesi `127.0.0.1:<port>` ister (DNS rebinding koruması).
    let req =
        format!("GET /api/health HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n");
    if stream.write_all(req.as_bytes()).is_err() {
        return false;
    }
    let mut buf = Vec::with_capacity(512);
    if stream.take(8192).read_to_end(&mut buf).is_err() && buf.is_empty() {
        return false;
    }
    let text = String::from_utf8_lossy(&buf);
    let status_ok = text
        .lines()
        .next()
        .is_some_and(|l| l.starts_with("HTTP/1.1 200") || l.starts_with("HTTP/1.0 200"));
    status_ok && text.replace(' ', "").contains("\"status\":\"ok\"")
}

/// Durum yayıncısı: uygulamada `aios://daemon-status` olayı, testlerde kaydedici.
pub type StatusEmitter = Arc<dyn Fn(&DaemonStatus) + Send + Sync>;

#[derive(Debug)]
struct Inner {
    status: DaemonStatus,
    /// Yalnız uygulamanın başlattığı daemon (süreç grubu lideri; pgid == pid).
    child: Option<Child>,
    /// Her başlatma/durdurmada artar; eski başlatma ya da izleme iş parçacıkları bununla susar.
    generation: u64,
    /// Bir başlatma (boot/restart) sürerken `true`; eşzamanlı ikinci başlatmayı engeller.
    busy: bool,
    /// `shutdown_*` çağrıldı: yeni başlatma yapılmaz; yarışta doğan çocuk hemen durdurulur.
    shutting_down: bool,
    /// Şu an durdurulmakta olan süreç grupları (SIGTERM gönderildi, grup henüz boşalmadı).
    /// Çıkış bunların bitmesini bekler; süre dolarsa SIGKILL'i kendisi gönderir.
    stopping: Vec<GroupId>,
}

struct Shared {
    inner: Mutex<Inner>,
    emitter: Mutex<Option<StatusEmitter>>,
}

impl Shared {
    fn lock(&self) -> MutexGuard<'_, Inner> {
        // Zehirlenmiş kilit: durum yalnız veri; paniğe rağmen devam edilir.
        self.inner.lock().unwrap_or_else(|e| e.into_inner())
    }

    fn emit(&self, status: &DaemonStatus) {
        let emitter = self
            .emitter
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .clone();
        if let Some(f) = emitter {
            f(status);
        }
    }

    /// Durumu koşulsuz günceller ve yayınlar.
    fn set(&self, status: DaemonStatus) {
        self.lock().status = status.clone();
        self.emit(&status);
    }

    /// Yalnız `generation` hâlâ `gen` ise günceller (arada durdurma/yeniden başlatma olmadıysa).
    fn set_if_gen(&self, gen: u64, status: DaemonStatus) -> bool {
        {
            let mut g = self.lock();
            if g.generation != gen {
                return false;
            }
            g.status = status.clone();
        }
        self.emit(&status);
        true
    }

    fn gen_is(&self, gen: u64) -> bool {
        self.lock().generation == gen
    }

    fn is_shutting_down(&self) -> bool {
        self.lock().shutting_down
    }

    fn end_busy(&self) {
        self.lock().busy = false;
    }

    /// `pgid` durdurulurken `stopping` listesinde tutulur; bilet düşünce çıkarılır.
    fn track_stop(&self, pgid: GroupId) -> StopTicket<'_> {
        self.lock().stopping.push(pgid);
        StopTicket { shared: self, pgid }
    }
}

/// `Shared::track_stop` bileti: durdurma (her çıkış yolunda) bitince grubu listeden çıkarır.
struct StopTicket<'a> {
    shared: &'a Shared,
    pgid: GroupId,
}

impl Drop for StopTicket<'_> {
    fn drop(&mut self) {
        let mut g = self.shared.lock();
        if let Some(i) = g.stopping.iter().position(|p| *p == self.pgid) {
            g.stopping.swap_remove(i);
        }
    }
}

/// Tauri `manage()` ile kaydedilen tek durum nesnesi.
pub struct DaemonManager {
    config: BootConfig,
    shared: Arc<Shared>,
}

impl std::fmt::Debug for DaemonManager {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("DaemonManager")
            .field("config", &self.config)
            .field("status", &self.status())
            .finish()
    }
}

impl DaemonManager {
    pub fn new(config: BootConfig) -> Self {
        Self {
            config,
            shared: Arc::new(Shared {
                inner: Mutex::new(Inner {
                    status: DaemonStatus::new(DaemonState::Starting, None),
                    child: None,
                    generation: 0,
                    busy: false,
                    shutting_down: false,
                    stopping: Vec::new(),
                }),
                emitter: Mutex::new(None),
            }),
        }
    }

    pub fn status(&self) -> DaemonStatus {
        self.shared.lock().status.clone()
    }

    /// Durum yayıncısını bağlar (uygulamada `boot`/`restart` bunu `AppHandle` ile yapar).
    pub fn set_emitter(&self, emitter: StatusEmitter) {
        *self
            .shared
            .emitter
            .lock()
            .unwrap_or_else(|e| e.into_inner()) = Some(emitter);
    }

    fn bind_app(&self, app: &AppHandle) {
        let app = app.clone();
        self.set_emitter(Arc::new(move |s: &DaemonStatus| {
            let _ = app.emit(EVENT_DAEMON_STATUS, s.clone());
        }));
    }

    /// Uygulama daemon'u kendisi mi başlattı (ve süreç hâlâ elde mi)?
    pub fn owns_daemon(&self) -> bool {
        self.shared.lock().child.is_some()
    }

    /// Sahip olunan daemon'un pid'i (= süreç grubu kimliği). Yalnız tanılama/test içindir.
    pub fn owned_pid(&self) -> Option<u32> {
        self.shared.lock().child.as_ref().map(Child::id)
    }

    /// Token: yalnız health yanıt verdiyse dosyadan okunur; ÖNBELLEĞE ALINMAZ
    /// (daemon her açılışta yeni token üretir). Token hiçbir yere yazılmaz/loglanmaz.
    /// Bloklar (health yoklaması + dosya okuma): ana iş parçacığından çağırmayın.
    pub fn token(&self) -> Result<String, String> {
        if !probe_health(self.config.port, HEALTH_TIMEOUT) {
            return Err("daemon yanıt vermiyor".to_string());
        }
        let raw = std::fs::read_to_string(&self.config.token_path).map_err(|e| {
            format!(
                "token dosyası okunamadı ({}): {e}",
                self.config.token_path.display()
            )
        })?;
        let token = raw.trim();
        if token.is_empty() {
            return Err("token dosyası boş".to_string());
        }
        Ok(token.to_string())
    }

    /// Açılış (arka plan iş parçacığında çağrılır, bloklayabilir).
    pub fn boot(&self, app: &AppHandle) {
        self.bind_app(app);
        self.boot_blocking();
    }

    /// Tauri'den bağımsız açılış. Health yanıt veriyorsa → `External` (+ hafif health izleyici);
    /// değilse `$SHELL -lc '<shell_command>'` ile `pre_exec(setsid)`, stdout/stderr ayrı
    /// dosyalara → `Starting` → health → `Ready` (+ izleme iş parçacığı); çıkış kodu
    /// `EXIT_ALREADY_RUNNING` → health yeniden denenir (`External`/`Failed`); diğer çıkışlar ve
    /// zaman aşımı → `Failed`. Başka bir başlatma sürüyorsa ya da kapanılıyorsa hiçbir şey yapmaz.
    pub fn boot_blocking(&self) {
        if !self.try_begin() {
            return;
        }
        run_boot(&self.shared, &self.config);
    }

    /// Yalnız uygulamanın başlattığı ya da düşmüş (`Failed`/`Stopped`) daemon için; `External`
    /// iken health hâlâ yanıt veriyorsa `Err` (yanıt vermiyorsa başlatmaya izin verilir).
    pub fn restart(&self, app: &AppHandle) -> Result<(), String> {
        self.bind_app(app);
        self.restart_detached()
    }

    /// Tauri'den bağımsız yeniden başlatma: koşulları denetler, sahip olunan daemon'u durdurur
    /// (bloklayabilir, en çok `stop_grace`), sonra açılışı arka plan iş parçacığında başlatır.
    /// Sonuç `aios://daemon-status` ile gelir. Sinyal yalnız sahip olunan gruba gider; `External`
    /// durumunda çocuk yoktur, hiçbir sürece sinyal gönderilmez.
    pub fn restart_detached(&self) -> Result<(), String> {
        if self.status().state == DaemonState::External
            && probe_health(self.config.port, HEALTH_TIMEOUT)
        {
            return Err(
                "dışarıdan başlatılmış daemon'a dokunulmaz; yeniden başlatılamaz".to_string(),
            );
        }
        {
            let mut g = self.shared.lock();
            if g.shutting_down {
                return Err("uygulama kapanıyor".to_string());
            }
            if g.busy {
                return Err("daemon zaten başlatılıyor".to_string());
            }
            if g.status.state == DaemonState::External {
                // Yanıtsız dış daemon: health izleyicisi sussun; açılış yeniden yoklar.
                g.generation += 1;
            }
            g.busy = true;
        }
        stop_owned(&self.shared, self.config.stop_grace);
        let shared = Arc::clone(&self.shared);
        let config = self.config.clone();
        let spawned = std::thread::Builder::new()
            .name("daemon-restart".into())
            .spawn(move || run_boot(&shared, &config));
        if let Err(e) = spawned {
            self.shared.end_busy();
            return Err(format!("yeniden başlatma iş parçacığı açılamadı: {e}"));
        }
        Ok(())
    }

    /// Çıkış için: `shutdown_within(stop_grace)`.
    pub fn shutdown_owned(&self) {
        self.shutdown_within(self.config.stop_grace);
    }

    /// Çıkış için, kalıcıdır (sonrasında başlatma/yeniden başlatma yapılmaz). Uygulamanın
    /// başlattığı daemon'u durdurur: `killpg(SIGTERM)`, `grace` bekle, `killpg(SIGKILL)`, reap.
    /// Devam eden başlatma ya da durdurma (ör. `restart_detached`) varsa en çok
    /// `grace + SHUTDOWN_EXTRA` bekler; süre dolarsa durdurulmakta olan gruplara SIGKILL'i kendisi
    /// gönderir: süreç çıksa da yetim kalmaz. External daemon'a ASLA sinyal göndermez.
    /// Daemon zaten durdurulduysa (ör. `quit_now` sonrası `RunEvent::Exit`) hemen döner.
    pub fn shutdown_within(&self, grace: Duration) {
        let child = {
            let mut g = self.shared.lock();
            g.shutting_down = true;
            // Başlatma, izleme ve external izleyici iş parçacıkları bu nesli görünce susar.
            g.generation += 1;
            g.child.take()
        };
        if let Some(child) = child {
            terminate_group(&self.shared, child, grace);
            self.shared
                .set(DaemonStatus::new(DaemonState::Stopped, None));
        }
        let deadline = Instant::now() + grace + SHUTDOWN_EXTRA;
        loop {
            let pending = {
                let g = self.shared.lock();
                if !g.busy && g.stopping.is_empty() {
                    return;
                }
                g.stopping.clone()
            };
            if Instant::now() >= deadline {
                for pgid in pending {
                    platform::force_kill(pgid);
                }
                return;
            }
            std::thread::sleep(Duration::from_millis(50));
        }
    }

    fn try_begin(&self) -> bool {
        let mut g = self.shared.lock();
        if g.busy || g.shutting_down {
            return false;
        }
        g.busy = true;
        true
    }
}

/// Sahip olunan çocuğu alır, süreç grubunu durdurur, durumu `Stopped` yapar.
/// Çocuk yoksa (external, failed) hiçbir şey yapmaz; durum değişmez.
fn stop_owned(shared: &Shared, grace: Duration) {
    let child = {
        let mut g = shared.lock();
        let child = g.child.take();
        if child.is_some() {
            // Başlatma/izleme iş parçacıkları bu nesli görünce susar.
            g.generation += 1;
        }
        child
    };
    if let Some(child) = child {
        terminate_group(shared, child, grace);
        shared.set(DaemonStatus::new(DaemonState::Stopped, None));
    }
}

/// `busy` bayrağını her çıkış yolunda indirir.
struct BusyGuard<'a>(&'a Shared);

impl Drop for BusyGuard<'_> {
    fn drop(&mut self) {
        self.0.end_busy();
    }
}

/// `External`'a geçer (nesil artar) ve hafif health izleyicisini başlatır. `expect_gen` verilirse
/// yalnız nesil hâlâ oysa geçer. Kapanılıyorsa hiçbir şey yapmaz.
fn enter_external(shared: &Arc<Shared>, config: &BootConfig, expect_gen: Option<u64>) {
    let status = DaemonStatus::new(DaemonState::External, None);
    let gen = {
        let mut g = shared.lock();
        if g.shutting_down || expect_gen.is_some_and(|e| e != g.generation) {
            return;
        }
        g.generation += 1;
        g.status = status.clone();
        g.generation
    };
    shared.emit(&status);
    spawn_external_monitor(Arc::clone(shared), config.clone(), gen);
}

/// External daemon'a dokunmadan yalnız health'ini yoklar; art arda `EXTERNAL_MISSES` yoklamada
/// yanıt yoksa `Failed` + `EXTERNAL_LOST_MESSAGE` (banner "Yeniden başlat" gösterir).
fn spawn_external_monitor(shared: Arc<Shared>, config: BootConfig, gen: u64) {
    let _ = std::thread::Builder::new()
        .name("daemon-external-monitor".into())
        .spawn(move || {
            let mut misses = 0;
            loop {
                // Nesil değişince (yeniden başlatma/çıkış) hemen sussun diye dilimli uyku.
                let wake = Instant::now() + config.external_poll;
                while Instant::now() < wake {
                    std::thread::sleep(POLL_INTERVAL.min(config.external_poll));
                    if !shared.gen_is(gen) {
                        return;
                    }
                }
                if probe_health(config.port, HEALTH_TIMEOUT) {
                    misses = 0;
                    continue;
                }
                misses += 1;
                if misses >= EXTERNAL_MISSES {
                    shared.set_if_gen(
                        gen,
                        DaemonStatus::new(
                            DaemonState::Failed,
                            Some(EXTERNAL_LOST_MESSAGE.to_string()),
                        ),
                    );
                    return;
                }
            }
        });
}

/// Açılış akışı. Çağıran `busy` bayrağını kaldırmış olmalı; burada indirilir.
fn run_boot(shared: &Arc<Shared>, config: &BootConfig) {
    let _busy = BusyGuard(shared);

    if shared.is_shutting_down() {
        return;
    }
    if probe_health(config.port, HEALTH_TIMEOUT) {
        enter_external(shared, config, None);
        return;
    }
    if shared.is_shutting_down() {
        return;
    }
    shared.set(DaemonStatus::new(DaemonState::Starting, None));

    let (child, err_offset) = match spawn_daemon(config) {
        Ok(v) => v,
        Err(e) => {
            shared.set(DaemonStatus::new(
                DaemonState::Failed,
                Some(format!("daemon başlatılamadı: {e}")),
            ));
            return;
        }
    };
    // Çocuk, kapanma bayrağı ile AYNI kilit altında kaydedilir: `shutdown_*` ya önce gelip
    // bayrağı kaldırmıştır (çocuk burada hemen durdurulur) ya da sonra gelip çocuğu alır.
    let registered = {
        let mut g = shared.lock();
        if g.shutting_down {
            Err(child)
        } else {
            g.generation += 1;
            g.child = Some(child);
            Ok(g.generation)
        }
    };
    let gen = match registered {
        Ok(gen) => gen,
        Err(child) => {
            // `busy` hâlâ kalkık: `shutdown_*` bu durdurmanın bitmesini bekler.
            terminate_group(shared, child, config.stop_grace);
            shared.set(DaemonStatus::new(DaemonState::Stopped, None));
            return;
        }
    };

    let deadline = Instant::now() + config.start_timeout;
    loop {
        std::thread::sleep(POLL_INTERVAL);
        let exited = {
            let mut g = shared.lock();
            if g.generation != gen {
                return; // arada durduruldu (çıkış/yeniden başlatma)
            }
            let Some(child) = g.child.as_mut() else {
                return;
            };
            match child.try_wait() {
                Ok(Some(st)) => {
                    let pgid = child.id();
                    g.child = None; // reap edildi
                    Some((st, pgid))
                }
                _ => None,
            }
        };
        if let Some((st, pgid)) = exited {
            reap_group_remnants(shared, pgid, config.stop_grace);
            handle_early_exit(shared, config, gen, st, err_offset);
            return;
        }
        if probe_health(config.port, HEALTH_TIMEOUT) {
            if shared.set_if_gen(gen, DaemonStatus::new(DaemonState::Ready, None)) {
                spawn_monitor(Arc::clone(shared), config.clone(), gen, err_offset);
            }
            return;
        }
        if Instant::now() >= deadline {
            let child = {
                let mut g = shared.lock();
                if g.generation != gen {
                    return;
                }
                g.generation += 1;
                g.child.take()
            };
            if let Some(child) = child {
                terminate_group(shared, child, config.stop_grace);
            }
            shared.set(DaemonStatus::new(
                DaemonState::Failed,
                Some(format!(
                    "daemon {} sn içinde health'e yanıt vermedi; durduruldu (ayrıntı: {})",
                    config.start_timeout.as_secs(),
                    config.err_log_path().display()
                )),
            ));
            return;
        }
    }
}

fn handle_early_exit(
    shared: &Arc<Shared>,
    config: &BootConfig,
    gen: u64,
    st: ExitStatus,
    err_offset: u64,
) {
    if st.code() == Some(EXIT_ALREADY_RUNNING) {
        let deadline = Instant::now() + ALREADY_RUNNING_RETRY;
        loop {
            if !shared.gen_is(gen) {
                return; // arada durduruldu (çıkış/yeniden başlatma)
            }
            if probe_health(config.port, HEALTH_TIMEOUT) {
                enter_external(shared, config, Some(gen));
                return;
            }
            if Instant::now() >= deadline {
                break;
            }
            std::thread::sleep(POLL_INTERVAL);
        }
        shared.set_if_gen(
            gen,
            DaemonStatus::new(
                DaemonState::Failed,
                Some(
                    "başka bir daemon çalışıyor (çıkış kodu 3) ama health yanıt vermiyor"
                        .to_string(),
                ),
            ),
        );
        return;
    }
    let msg = failure_message("daemon başlatılamadı", st, config, err_offset);
    shared.set_if_gen(gen, DaemonStatus::new(DaemonState::Failed, Some(msg)));
}

/// Çalışırken düşmeyi izler: düşerse `Failed` (otomatik yeniden başlatma YOK).
fn spawn_monitor(shared: Arc<Shared>, config: BootConfig, gen: u64, err_offset: u64) {
    let _ = std::thread::Builder::new()
        .name("daemon-monitor".into())
        .spawn(move || loop {
            std::thread::sleep(POLL_INTERVAL);
            let exited = {
                let mut g = shared.lock();
                if g.generation != gen {
                    return;
                }
                let Some(child) = g.child.as_mut() else {
                    return;
                };
                let pgid = child.id();
                match child.try_wait() {
                    Ok(Some(st)) => {
                        g.child = None;
                        Some((st, pgid))
                    }
                    _ => None,
                }
            };
            if let Some((st, pgid)) = exited {
                // Lider öldü; grupta kalan üye varsa yetim bırakma.
                reap_group_remnants(&shared, pgid, config.stop_grace);
                if st.code() == Some(EXIT_ALREADY_RUNNING) {
                    // Health başka bir daemon'dan geldiyse bizimki 3 ile çıkar → external.
                    handle_early_exit(&shared, &config, gen, st, err_offset);
                } else {
                    let msg = failure_message(
                        "daemon beklenmedik şekilde durdu",
                        st,
                        &config,
                        err_offset,
                    );
                    shared.set_if_gen(gen, DaemonStatus::new(DaemonState::Failed, Some(msg)));
                }
                return;
            }
        });
}

fn describe_exit(st: ExitStatus) -> String {
    platform::describe_exit(st)
}

fn failure_message(prefix: &str, st: ExitStatus, config: &BootConfig, err_offset: u64) -> String {
    let token = fs::read_to_string(&config.token_path)
        .ok()
        .map(|t| t.trim().to_string())
        .filter(|t| !t.is_empty());
    let summary = err_log_summary(&config.err_log_path(), err_offset, token.as_deref());
    match summary {
        Some(s) => format!("{prefix} ({}): {s}", describe_exit(st)),
        None => format!(
            "{prefix} ({}); ayrıntı: {}",
            describe_exit(st),
            config.err_log_path().display()
        ),
    }
}

/// stderr günlüğünün bu açılıştan sonra yazılan son satırlarından kısa, token'sız özet.
fn err_log_summary(path: &Path, offset: u64, token: Option<&str>) -> Option<String> {
    let mut f = File::open(path).ok()?;
    let len = f.metadata().ok()?.len();
    let start = offset.max(len.saturating_sub(8192)).min(len);
    f.seek(SeekFrom::Start(start)).ok()?;
    let mut buf = Vec::new();
    f.read_to_end(&mut buf).ok()?;
    let text = String::from_utf8_lossy(&buf);
    let lines: Vec<&str> = text
        .lines()
        .map(str::trim)
        .filter(|l| !l.is_empty())
        .collect();
    if lines.is_empty() {
        return None;
    }
    let tail = lines[lines.len().saturating_sub(3)..].join(" | ");
    let redacted = redact(&tail, token);
    Some(truncate_chars(&redacted, SUMMARY_MAX_CHARS))
}

/// Token sızıntısını önler: bilinen token, `token=`/`token:` değerleri ve uzun
/// (≥ 32) token benzeri karakter dizileri `***` olur.
pub fn redact(text: &str, token: Option<&str>) -> String {
    let mut s = text.to_string();
    if let Some(t) = token.filter(|t| !t.is_empty()) {
        s = s.replace(t, "***");
    }
    let words: Vec<String> = s
        .split(' ')
        .map(|w| {
            // ASCII küçültme bayt uzunluğunu korur: `pos` orijinal dizgede de geçerli bir char
            // sınırıdır (`to_lowercase` ile K/ẞ gibi karakterler uzunluğu değiştirip panik ettirirdi).
            let lower = w.to_ascii_lowercase();
            if let Some(pos) = lower.find("token") {
                if let Some(sep) = w[pos..].find(['=', ':']) {
                    let cut = pos + sep + 1;
                    if cut < w.len() {
                        return format!("{}***", &w[..cut]);
                    }
                }
            }
            w.to_string()
        })
        .collect();
    let s = words.join(" ");
    let mut out = String::with_capacity(s.len());
    let mut run = String::new();
    let flush = |run: &mut String, out: &mut String| {
        if run.chars().count() >= 32 {
            out.push_str("***");
        } else {
            out.push_str(run);
        }
        run.clear();
    };
    for c in s.chars() {
        if c.is_ascii_alphanumeric() || c == '_' || c == '-' {
            run.push(c);
        } else {
            flush(&mut run, &mut out);
            out.push(c);
        }
    }
    flush(&mut run, &mut out);
    out
}

fn truncate_chars(s: &str, max: usize) -> String {
    if s.chars().count() <= max {
        return s.to_string();
    }
    let mut t: String = s.chars().take(max).collect();
    t.push('…');
    t
}

/// Günlük dizinini (0700) ve dosyaları (0600, ekleme kipi) hazırlar; açılışta
/// `LOG_ROTATE_BYTES`'ı aşan dosyayı `.1`'e döndürür.
pub fn open_logs(log_dir: &Path) -> io::Result<(File, File)> {
    platform::create_private_dir(log_dir)?;
    let out = open_log_file(&log_dir.join(OUT_LOG))?;
    let err = open_log_file(&log_dir.join(ERR_LOG))?;
    Ok((out, err))
}

fn open_log_file(path: &Path) -> io::Result<File> {
    if let Ok(meta) = fs::metadata(path) {
        if meta.len() > LOG_ROTATE_BYTES {
            let mut rotated = path.as_os_str().to_owned();
            rotated.push(".1");
            fs::rename(path, &rotated)?;
        }
    }
    platform::open_private_append(path)
}

/// Platform kabuğuyla, yeni süreç grubunda başlatır (bkz. `platform`); stdin boş, stdout/stderr
/// ayrı dosyalar. Dönüş: çocuk ve stderr günlüğünün başlangıç ofseti.
fn spawn_daemon(config: &BootConfig) -> io::Result<(Child, u64)> {
    let (out, err) = open_logs(&config.log_dir)?;
    let err_offset = err.metadata()?.len();
    let child = platform::spawn_daemon_process(config, out, err)?;
    Ok((child, err_offset))
}

fn group_alive(pgid: GroupId) -> bool {
    platform::group_alive(pgid)
}

fn to_pgid(id: u32) -> Option<GroupId> {
    platform::to_group(id)
}

/// Zarif durdurma → `grace` boyunca lider reap + grup boşalmasını bekle → zorla sonlandırma →
/// reap. Zombi ya da yetim bırakmaz. Durdurma süresince grup `Shared::stopping` listesindedir
/// (çıkış bekler / zorla sonlandırır). Unix: `killpg(SIGTERM)` → `killpg(SIGKILL)`.
fn terminate_group(shared: &Shared, mut child: Child, grace: Duration) {
    let Some(pgid) = to_pgid(child.id()) else {
        let _ = child.kill();
        let _ = child.wait();
        return;
    };
    let _ticket = shared.track_stop(pgid);
    drain_group(pgid, Some(&mut child), grace);
}

/// Lider zaten reap edildikten sonra grupta kalan üyeleri (yetimleri) durdurur.
fn reap_group_remnants(shared: &Shared, leader_pid: u32, grace: Duration) {
    if let Some(pgid) = to_pgid(leader_pid) {
        if group_alive(pgid) {
            let _ticket = shared.track_stop(pgid);
            drain_group(pgid, None, grace);
        } else {
            platform::forget_group(pgid);
        }
    }
}

fn drain_group(pgid: GroupId, mut child: Option<&mut Child>, grace: Duration) {
    platform::request_stop(pgid);
    let deadline = Instant::now() + grace;
    let mut reaped = child.is_none();
    loop {
        if !reaped {
            if let Some(c) = child.as_mut() {
                reaped = matches!(c.try_wait(), Ok(Some(_)));
            }
        }
        if reaped && !group_alive(pgid) {
            platform::forget_group(pgid);
            return;
        }
        if Instant::now() >= deadline {
            break;
        }
        std::thread::sleep(Duration::from_millis(50));
    }
    platform::force_kill(pgid);
    if !reaped {
        if let Some(c) = child.as_mut() {
            let _ = c.wait();
        }
    }
    // Yetimler init/launchd tarafından reap edilir; kısa süre grubun boşalmasını bekle.
    let deadline = Instant::now() + Duration::from_secs(2);
    while group_alive(pgid) && Instant::now() < deadline {
        std::thread::sleep(Duration::from_millis(50));
    }
    platform::forget_group(pgid);
}

#[cfg(test)]
mod tests {
    use super::*;

    fn cfg() -> BootConfig {
        BootConfig {
            daemon_cmd: None,
            daemon_dir: PathBuf::from("/a b/it's"),
            token_path: PathBuf::from("/t"),
            log_dir: PathBuf::from("/l"),
            port: PORT,
            start_timeout: START_TIMEOUT,
            stop_grace: STOP_GRACE,
            external_poll: EXTERNAL_POLL,
        }
    }

    #[test]
    fn status_serializes_lowercase_state() {
        let s = DaemonStatus::new(DaemonState::External, None);
        let v = serde_json::to_value(&s).unwrap();
        assert_eq!(
            v,
            serde_json::json!({"state": "external", "base_url": BASE_URL, "message": null})
        );
    }

    #[test]
    fn windows_quote_path_doubles_trailing_backslashes() {
        assert_eq!(windows_quote_path(r"C:\a b\d"), r#""C:\a b\d""#);
        assert_eq!(windows_quote_path(r"C:\a b\d\"), r#""C:\a b\d\\""#);
        assert_eq!(windows_quote_path(r"C:\"), r#""C:\\""#);
        assert_eq!(windows_quote_path(r"C:\x\\"), r#""C:\x\\\\""#);
    }

    #[cfg(windows)]
    #[test]
    fn default_command_quotes_dir_for_cmd() {
        let cfg = BootConfig {
            daemon_dir: PathBuf::from(r"C:\Users\a b\aios\daemon"),
            ..cfg()
        };
        assert_eq!(
            cfg.shell_command(),
            r#"uv run --project "C:\Users\a b\aios\daemon" python -m aios_daemon.api"#
        );
        let custom = BootConfig {
            daemon_cmd: Some("timeout /t 1".into()),
            ..cfg
        };
        assert_eq!(custom.shell_command(), "timeout /t 1");
    }

    #[cfg(unix)]
    #[test]
    fn default_shell_command_quotes_dir() {
        let cfg = cfg();
        assert_eq!(
            cfg.shell_command(),
            r"exec uv run --project '/a b/it'\''s' python -m aios_daemon.api"
        );
        let custom = BootConfig {
            daemon_cmd: Some("sleep 1".into()),
            ..cfg
        };
        assert_eq!(custom.shell_command(), "sleep 1");
    }

    #[test]
    fn probe_health_false_when_nothing_listens() {
        let l = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
        let port = l.local_addr().unwrap().port();
        drop(l);
        assert!(!probe_health(port, Duration::from_millis(200)));
    }

    #[test]
    fn redact_hides_tokens() {
        let tok = "AbCdEfGhIjKlMnOpQrStUvWxYz0123456789_-abcd";
        let s = redact(&format!("x {tok} y token=abc Token: z"), Some(tok));
        assert!(!s.contains(tok));
        assert!(s.contains("token=***"));
        let anon = redact("key AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA end", None);
        assert_eq!(anon, "key *** end");
        assert_eq!(
            redact("short words/path.py:12", None),
            "short words/path.py:12"
        );
    }

    #[test]
    fn redact_is_unicode_safe() {
        // Kelvin işareti (K, 3 bayt → küçültmede 1 bayt) ve ẞ (3 → 2 bayt) eskiden paniğe yol açardı.
        assert_eq!(
            redact("\u{212A}\u{212A}token=abcdef", None),
            "\u{212A}\u{212A}token=***"
        );
        assert_eq!(redact("ẞtoken=x", None), "ẞtoken=***");
        assert_eq!(redact("İİtoken=secretvalue", None), "İİtoken=***");
        assert_eq!(redact("ȺȺtoken=abcdefgh x", None), "ȺȺtoken=*** x");
        assert_eq!(redact("TOKEN:ab", None), "TOKEN:***");
        assert_eq!(redact("ToKeN=", None), "ToKeN=");
        assert_eq!(redact("ŞİĞ token çalıştı", None), "ŞİĞ token çalıştı");
    }

    #[test]
    fn redact_never_panics_on_random_unicode() {
        // Deterministik sözde rastgele (xorshift): BMP + astral karakterler, "token", ayraçlar.
        let pool: Vec<char> = "\u{212A}ẞİȺⱥßσΣçğüşÇĞÜŞ🙂\u{0130}\u{1E9E}aAkK0_-=: tTokenN"
            .chars()
            .collect();
        let mut x: u64 = 0x9E37_79B9_7F4A_7C15;
        for _ in 0..20_000 {
            let mut s = String::new();
            for _ in 0..(x % 24) {
                x ^= x << 13;
                x ^= x >> 7;
                x ^= x << 17;
                if x.is_multiple_of(5) {
                    s.push_str("token");
                } else {
                    s.push(pool[(x % pool.len() as u64) as usize]);
                }
            }
            x ^= x << 13;
            x ^= x >> 7;
            x ^= x << 17;
            let out = redact(&s, None);
            assert!(!out.contains('\u{FFFD}'), "{s:?} -> {out:?}");
        }
    }

    #[test]
    fn truncate_is_char_safe() {
        assert_eq!(truncate_chars("çğüş", 2), "çğ…");
        assert_eq!(truncate_chars("ab", 2), "ab");
    }
}

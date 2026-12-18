#![cfg(unix)] // Windows karşılığı: tests/boot_windows.rs (ADR-014)
//! `DaemonManager` entegrasyon testleri: sahte daemon komutlarıyla (sh + küçük Python HTTP
//! health sunucusu) Tauri çalışma zamanı olmadan. Her test kendi geçici dizinini ve boş portunu
//! kullanır; gerçek `~/.aios`'a YAZILMAZ.

use std::fs;
use std::io::{Read, Write};
use std::net::TcpListener;
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use aios_desktop_lib::daemon_boot::{
    probe_health, shell_quote, BootConfig, DaemonManager, DaemonState, DaemonStatus, ERR_LOG,
    EXTERNAL_LOST_MESSAGE, LOG_ROTATE_BYTES, OUT_LOG,
};

const FAKE_DAEMON: &str = r#"
import http.server, sys
port = int(sys.argv[1])
print("OUT-LINE", flush=True)
print("ERR-LINE", file=sys.stderr, flush=True)
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/api/health":
            b = b'{"status":"ok"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)
        else:
            self.send_response(404)
            self.end_headers()
    def log_message(self, *a):
        pass
http.server.HTTPServer(("127.0.0.1", port), H).serve_forever()
"#;

/// Geçici test dizini; düşerken silinir.
struct TempDir(PathBuf);

impl TempDir {
    fn new(tag: &str) -> Self {
        static N: AtomicU64 = AtomicU64::new(0);
        let p = std::env::temp_dir().join(format!(
            "aios-desktop-test-{}-{}-{tag}",
            std::process::id(),
            N.fetch_add(1, Ordering::SeqCst)
        ));
        fs::create_dir_all(&p).unwrap();
        Self(p)
    }
    fn path(&self) -> &Path {
        &self.0
    }
}

impl Drop for TempDir {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

fn free_port() -> u16 {
    let l = TcpListener::bind("127.0.0.1:0").unwrap();
    l.local_addr().unwrap().port()
}

fn python3() -> String {
    std::env::var_os("PATH")
        .and_then(|paths| {
            std::env::split_paths(&paths)
                .map(|d| d.join("python3"))
                .find(|p| p.is_file())
        })
        .map(|p| p.to_string_lossy().into_owned())
        .unwrap_or_else(|| "python3".to_string())
}

fn config(dir: &TempDir, port: u16, cmd: String) -> BootConfig {
    BootConfig {
        daemon_cmd: Some(cmd),
        daemon_dir: dir.path().to_path_buf(),
        token_path: dir.path().join("daemon.token"),
        log_dir: dir.path().join("logs"),
        port,
        start_timeout: Duration::from_secs(20),
        stop_grace: Duration::from_secs(5),
        external_poll: Duration::from_millis(200),
    }
}

/// Sahte daemon'u çalıştıran komut; `prefix` öncesinde koşar (ör. arka plan süreci).
fn fake_daemon_cmd(dir: &TempDir, port: u16, prefix: &str) -> String {
    let script = dir.path().join("fake_daemon.py");
    fs::write(&script, FAKE_DAEMON).unwrap();
    format!(
        "{prefix}{} {} {port}",
        shell_quote(&python3()),
        shell_quote(&script.to_string_lossy())
    )
}

type Recorded = Arc<Mutex<Vec<DaemonStatus>>>;

fn manager(cfg: BootConfig) -> (DaemonManager, Recorded) {
    let m = DaemonManager::new(cfg);
    let rec: Recorded = Arc::new(Mutex::new(Vec::new()));
    let r = Arc::clone(&rec);
    m.set_emitter(Arc::new(move |s: &DaemonStatus| {
        r.lock().unwrap().push(s.clone())
    }));
    (m, rec)
}

fn states(rec: &Recorded) -> Vec<DaemonState> {
    rec.lock().unwrap().iter().map(|s| s.state).collect()
}

fn wait_state(m: &DaemonManager, want: DaemonState, timeout: Duration) -> DaemonStatus {
    let deadline = Instant::now() + timeout;
    loop {
        let s = m.status();
        if s.state == want {
            return s;
        }
        assert!(
            Instant::now() < deadline,
            "{want:?} beklenirken durum {s:?}"
        );
        std::thread::sleep(Duration::from_millis(50));
    }
}

fn pid_alive(pid: i32) -> bool {
    // SAFETY: sinyal 0 yalnız varlık denetimidir.
    unsafe { libc::kill(pid, 0) == 0 }
}

fn wait_dead(pid: i32, timeout: Duration) -> bool {
    let deadline = Instant::now() + timeout;
    while Instant::now() < deadline {
        if !pid_alive(pid) {
            return true;
        }
        std::thread::sleep(Duration::from_millis(50));
    }
    !pid_alive(pid)
}

fn read_pid(path: &Path) -> i32 {
    let deadline = Instant::now() + Duration::from_secs(5);
    loop {
        if let Ok(s) = fs::read_to_string(path) {
            if let Ok(p) = s.trim().parse() {
                return p;
            }
        }
        assert!(Instant::now() < deadline, "pid dosyası yazılmadı");
        std::thread::sleep(Duration::from_millis(50));
    }
}

fn mode(p: &Path) -> u32 {
    fs::metadata(p).unwrap().permissions().mode() & 0o777
}

/// Rust içinde minimal health sunucusu (external daemon taklidi). Süreç sonuna kadar yaşar.
fn serve_health(listener: TcpListener) {
    std::thread::spawn(move || {
        for stream in listener.incoming() {
            let Ok(mut s) = stream else { continue };
            let mut buf = [0u8; 1024];
            let _ = s.read(&mut buf);
            let body = r#"{"status":"ok"}"#;
            let _ = write!(
                s,
                "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
                body.len()
            );
        }
    });
}

/// Durdurulabilir health sunucusu: `stop` kalkınca dinleyiciyi kapatır (external daemon ölümü).
fn serve_health_until(listener: TcpListener, stop: Arc<AtomicBool>) -> std::thread::JoinHandle<()> {
    listener.set_nonblocking(true).unwrap();
    std::thread::spawn(move || {
        while !stop.load(Ordering::SeqCst) {
            match listener.accept() {
                Ok((mut s, _)) => {
                    s.set_nonblocking(false).unwrap();
                    let mut buf = [0u8; 1024];
                    let _ = s.read(&mut buf);
                    let body = r#"{"status":"ok"}"#;
                    let _ = write!(
                        s,
                        "HTTP/1.1 200 OK\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
                        body.len()
                    );
                }
                Err(_) => std::thread::sleep(Duration::from_millis(10)),
            }
        }
    })
}

/// Bağlantıyı kabul edip hiç yanıt vermeyen dinleyici: her health yoklaması `HEALTH_TIMEOUT`
/// kadar sürer ve `false` döner (açılışın yoklama aşamasını uzatır).
fn serve_silent(listener: TcpListener) {
    std::thread::spawn(move || {
        let mut held = Vec::new();
        for s in listener.incoming().flatten() {
            held.push(s);
        }
    });
}

/// Komut satırında `needle` geçen süreç kalmadı mı (en çok `timeout` bekler)?
fn no_process_matching(needle: &str, timeout: Duration) -> bool {
    let deadline = Instant::now() + timeout;
    loop {
        let out = std::process::Command::new("pgrep")
            .args(["-f", needle])
            .output()
            .unwrap();
        if out.stdout.is_empty() {
            return true;
        }
        if Instant::now() >= deadline {
            return false;
        }
        std::thread::sleep(Duration::from_millis(50));
    }
}

#[test]
fn boot_ready_then_shutdown_kills_whole_group() {
    let dir = TempDir::new("ready");
    let port = free_port();
    let pidfile = dir.path().join("bg.pid");
    let prefix = format!(
        "sleep 300 & echo $! > {}; ",
        shell_quote(&pidfile.to_string_lossy())
    );
    let (m, rec) = manager(config(&dir, port, fake_daemon_cmd(&dir, port, &prefix)));

    m.boot_blocking();
    assert_eq!(m.status().state, DaemonState::Ready);
    assert!(m.owns_daemon());
    let leader = m.owned_pid().unwrap() as i32;
    let bg = read_pid(&pidfile);
    // Yeni süreç grubu: pgid == lider pid; arka plan süreci de aynı grupta.
    assert_eq!(unsafe { libc::getpgid(leader) }, leader);
    assert_eq!(unsafe { libc::getpgid(bg) }, leader);

    m.shutdown_owned();
    assert_eq!(m.status().state, DaemonState::Stopped);
    assert!(!m.owns_daemon());
    assert!(wait_dead(leader, Duration::from_secs(3)), "lider yaşıyor");
    assert!(wait_dead(bg, Duration::from_secs(3)), "yetim kaldı");
    // `quit_now` sonrası `RunEvent::Exit` yolu: ikinci çağrı beklemeden döner.
    let t = Instant::now();
    m.shutdown_owned();
    assert!(
        t.elapsed() < Duration::from_millis(300),
        "{:?}",
        t.elapsed()
    );
    // Kapanış kalıcıdır: yeniden başlatma/açılış yok.
    assert!(m.restart_detached().is_err());
    m.boot_blocking();
    assert!(!m.owns_daemon());
    assert_eq!(
        states(&rec),
        vec![
            DaemonState::Starting,
            DaemonState::Ready,
            DaemonState::Stopped
        ]
    );
}

/// Kendi durdurma akışımızda daemon SIGTERM'i yakalayıp 143 ile (ya da sinyalle, -15) temiz
/// çıkarsa bu bir hata değildir: durum `Stopped` olur, izleme iş parçacığı `Failed` yayınlamaz.
#[test]
fn own_sigterm_exit_143_is_stopped_not_failed() {
    let dir = TempDir::new("exit143");
    let port = free_port();
    let script = dir.path().join("fake_daemon.py");
    fs::write(&script, FAKE_DAEMON).unwrap();
    let cmd = format!(
        "trap 'sleep 0.3; exit 143' TERM; {} {} {port} & wait $!; wait $!",
        shell_quote(&python3()),
        shell_quote(&script.to_string_lossy())
    );
    let (m, rec) = manager(config(&dir, port, cmd));
    m.boot_blocking();
    assert_eq!(m.status().state, DaemonState::Ready);
    let leader = m.owned_pid().unwrap() as i32;

    m.shutdown_owned();
    assert!(wait_dead(leader, Duration::from_secs(3)), "lider yaşıyor");
    // İzleme iş parçacığı (POLL_INTERVAL) bir şey yayınlayacaksa bu sürede yayınlardı.
    std::thread::sleep(Duration::from_millis(800));
    assert_eq!(m.status().state, DaemonState::Stopped);
    assert_eq!(
        states(&rec),
        vec![
            DaemonState::Starting,
            DaemonState::Ready,
            DaemonState::Stopped
        ]
    );
}

#[test]
fn logs_are_separate_and_private() {
    let dir = TempDir::new("logs");
    let port = free_port();
    let cfg = config(&dir, port, fake_daemon_cmd(&dir, port, ""));
    let (m, _rec) = manager(cfg.clone());
    m.boot_blocking();
    assert_eq!(m.status().state, DaemonState::Ready);
    m.shutdown_owned();

    let out = fs::read_to_string(cfg.out_log_path()).unwrap();
    let err = fs::read_to_string(cfg.err_log_path()).unwrap();
    assert!(
        out.contains("OUT-LINE") && !out.contains("ERR-LINE"),
        "{out}"
    );
    assert!(
        err.contains("ERR-LINE") && !err.contains("OUT-LINE"),
        "{err}"
    );
    assert_eq!(mode(&cfg.out_log_path()), 0o600);
    assert_eq!(mode(&cfg.err_log_path()), 0o600);
    assert_eq!(mode(&cfg.log_dir), 0o700);
}

#[test]
fn log_rotation_on_open() {
    let dir = TempDir::new("rotate");
    let port = free_port();
    let cfg = config(&dir, port, "echo yeni >&2; exit 1".to_string());
    fs::create_dir_all(&cfg.log_dir).unwrap();
    // Seyrek dosya: diskte yer kaplamaz.
    let big = fs::File::create(cfg.err_log_path()).unwrap();
    big.set_len(LOG_ROTATE_BYTES + 1).unwrap();
    drop(big);
    fs::write(cfg.out_log_path(), "eski-out\n").unwrap();

    let (m, _rec) = manager(cfg.clone());
    m.boot_blocking();
    assert_eq!(m.status().state, DaemonState::Failed);

    let rotated = cfg.log_dir.join(format!("{ERR_LOG}.1"));
    assert_eq!(fs::metadata(&rotated).unwrap().len(), LOG_ROTATE_BYTES + 1);
    assert_eq!(fs::read_to_string(cfg.err_log_path()).unwrap(), "yeni\n");
    // Küçük dosya döndürülmez, ekleme kipinde kalır.
    assert!(!cfg.log_dir.join(format!("{OUT_LOG}.1")).exists());
    assert!(fs::read_to_string(cfg.out_log_path())
        .unwrap()
        .starts_with("eski-out\n"));
    assert_eq!(mode(&cfg.err_log_path()), 0o600);
}

#[test]
fn external_when_health_already_answers() {
    let dir = TempDir::new("external");
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();
    serve_health(listener);
    let marker = dir.path().join("spawned");
    let cmd = format!("touch {}", shell_quote(&marker.to_string_lossy()));
    let (m, rec) = manager(config(&dir, port, cmd));

    m.boot_blocking();
    assert_eq!(m.status().state, DaemonState::External);
    assert!(!m.owns_daemon());
    std::thread::sleep(Duration::from_millis(300));
    assert!(!marker.exists(), "external varken daemon başlatılmamalı");

    // External'a dokunulmaz: shutdown no-op, restart Err.
    m.shutdown_owned();
    assert_eq!(m.status().state, DaemonState::External);
    assert!(m.restart_detached().is_err());
    assert_eq!(states(&rec), vec![DaemonState::External]);
}

#[test]
fn exit_code_3_with_health_becomes_external() {
    let dir = TempDir::new("exit3");
    let port = free_port();
    let marker = dir.path().join("started");
    let cmd = format!(
        "touch {}; sleep 0.3; exit 3",
        shell_quote(&marker.to_string_lossy())
    );
    // "Diğer daemon" süreç 3 ile çıkmadan hemen önce health'e yanıt vermeye başlar.
    let marker2 = marker.clone();
    std::thread::spawn(move || {
        while !marker2.exists() {
            std::thread::sleep(Duration::from_millis(20));
        }
        serve_health(TcpListener::bind(("127.0.0.1", port)).unwrap());
    });
    let (m, rec) = manager(config(&dir, port, cmd));
    m.boot_blocking();
    // Health, süreç 3 ile çıkmadan önce yanıt verirse önce `Ready` görülebilir; izleyici
    // çıkış kodu 3'ü görünce health'i yeniden dener ve `External` yayınlar (Failed değil).
    wait_state(&m, DaemonState::External, Duration::from_secs(10));
    assert!(!m.owns_daemon());
    let st = states(&rec);
    assert_eq!(st.first(), Some(&DaemonState::Starting));
    assert_eq!(st.last(), Some(&DaemonState::External));
    assert!(!st.contains(&DaemonState::Failed), "{st:?}");
    // External'a geçildikten sonra yeniden başlatma reddedilir.
    assert!(m.restart_detached().is_err());
}

#[test]
fn exit_code_3_without_health_fails() {
    let dir = TempDir::new("exit3-nohealth");
    let port = free_port();
    let (m, _rec) = manager(config(&dir, port, "exit 3".to_string()));
    m.boot_blocking();
    let s = m.status();
    assert_eq!(s.state, DaemonState::Failed);
    assert!(s.message.unwrap().contains("3"));
}

#[test]
fn early_exit_fails_with_redacted_summary() {
    let dir = TempDir::new("exit1");
    let port = free_port();
    let token = "AbCdEfGhIjKlMnOpQrStUvWxYz0123456789_-abcde";
    let cfg = config(
        &dir,
        port,
        format!("echo onceki-satir >&2; echo \"hata: token={token} gizli {token}\" >&2; exit 1"),
    );
    fs::write(&cfg.token_path, format!("{token}\n")).unwrap();
    // Önceki açılıştan kalan satırlar özete girmemeli.
    fs::create_dir_all(&cfg.log_dir).unwrap();
    fs::write(cfg.err_log_path(), "ESKI-HATA\n").unwrap();

    let (m, rec) = manager(cfg);
    m.boot_blocking();
    let s = m.status();
    assert_eq!(s.state, DaemonState::Failed);
    let msg = s.message.unwrap();
    assert!(msg.contains("çıkış kodu 1"), "{msg}");
    assert!(msg.contains("onceki-satir"), "{msg}");
    assert!(!msg.contains(token), "token sızdı: {msg}");
    assert!(!msg.contains("ESKI-HATA"), "{msg}");
    assert!(!m.owns_daemon());
    assert_eq!(
        states(&rec),
        vec![DaemonState::Starting, DaemonState::Failed]
    );
}

#[test]
fn crash_while_running_reports_failed_then_restart_recovers() {
    let dir = TempDir::new("crash");
    let port = free_port();
    let (m, rec) = manager(config(&dir, port, fake_daemon_cmd(&dir, port, "exec ")));
    m.boot_blocking();
    assert_eq!(m.status().state, DaemonState::Ready);
    let pid = m.owned_pid().unwrap() as i32;
    unsafe { libc::kill(pid, libc::SIGKILL) };

    let s = wait_state(&m, DaemonState::Failed, Duration::from_secs(5));
    assert!(s.message.unwrap().contains("sinyal 9"));
    assert!(!m.owns_daemon());
    // Otomatik yeniden başlatma yok.
    std::thread::sleep(Duration::from_millis(500));
    assert_eq!(m.status().state, DaemonState::Failed);

    m.restart_detached().unwrap();
    wait_state(&m, DaemonState::Ready, Duration::from_secs(20));
    assert!(m.owns_daemon());

    // Kendi başlattığı çalışan daemon da yeniden başlatılabilir.
    let old = m.owned_pid().unwrap() as i32;
    m.restart_detached().unwrap();
    wait_state(&m, DaemonState::Ready, Duration::from_secs(20));
    assert!(wait_dead(old, Duration::from_secs(3)));
    assert_ne!(m.owned_pid().unwrap() as i32, old);

    m.shutdown_owned();
    assert_eq!(m.status().state, DaemonState::Stopped);
    let st = states(&rec);
    assert_eq!(
        &st[..3],
        &[
            DaemonState::Starting,
            DaemonState::Ready,
            DaemonState::Failed
        ]
    );
    assert_eq!(st.last(), Some(&DaemonState::Stopped));
}

#[test]
fn start_timeout_fails_and_kills_group() {
    let dir = TempDir::new("timeout");
    let port = free_port();
    let pidfile = dir.path().join("bg.pid");
    let cmd = format!(
        "sleep 300 & echo $! > {}; sleep 300",
        shell_quote(&pidfile.to_string_lossy())
    );
    let mut cfg = config(&dir, port, cmd);
    cfg.start_timeout = Duration::from_secs(1);
    let (m, _rec) = manager(cfg);
    m.boot_blocking();
    let s = m.status();
    assert_eq!(s.state, DaemonState::Failed);
    assert!(s.message.unwrap().contains("yanıt vermedi"));
    assert!(!m.owns_daemon());
    assert!(wait_dead(read_pid(&pidfile), Duration::from_secs(3)));
}

#[test]
fn sigterm_ignored_falls_back_to_sigkill() {
    let dir = TempDir::new("sigkill");
    let port = free_port();
    let pidfile = dir.path().join("bg.pid");
    let prefix = format!(
        "trap '' TERM; sleep 300 & echo $! > {}; ",
        shell_quote(&pidfile.to_string_lossy())
    );
    let mut cfg = config(&dir, port, fake_daemon_cmd(&dir, port, &prefix));
    cfg.stop_grace = Duration::from_secs(1);
    let (m, _rec) = manager(cfg);
    m.boot_blocking();
    assert_eq!(m.status().state, DaemonState::Ready);
    let leader = m.owned_pid().unwrap() as i32;
    let bg = read_pid(&pidfile);

    let t = Instant::now();
    m.shutdown_owned();
    assert!(t.elapsed() >= Duration::from_secs(1), "SIGKILL erken geldi");
    assert!(wait_dead(leader, Duration::from_secs(3)));
    assert!(wait_dead(bg, Duration::from_secs(3)));
    assert_eq!(m.status().state, DaemonState::Stopped);
}

#[test]
fn token_requires_health_and_is_not_cached() {
    let dir = TempDir::new("token");
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();
    let cfg = config(&dir, port, "exit 1".to_string());
    fs::write(&cfg.token_path, "birinci\n").unwrap();
    let m = DaemonManager::new(cfg.clone());
    assert!(m.token().is_err(), "health yokken token okunmamalı");

    serve_health(listener);
    assert_eq!(m.token().unwrap(), "birinci");
    fs::write(&cfg.token_path, "ikinci\n").unwrap();
    assert_eq!(m.token().unwrap(), "ikinci");
    fs::write(&cfg.token_path, "  \n").unwrap();
    assert!(m.token().is_err());
}

#[test]
fn from_env_reads_overrides() {
    // Ortamı değiştiren tek test (diğerleri `from_env` çağırmaz).
    std::env::set_var("AIOS_DAEMON_CMD", "exit 7");
    std::env::set_var("AIOS_TOKEN_PATH", "/tmp/aios-test-token");
    let cfg = BootConfig::from_env();
    std::env::remove_var("AIOS_DAEMON_CMD");
    std::env::remove_var("AIOS_TOKEN_PATH");
    assert_eq!(cfg.shell_command(), "exit 7");
    assert_eq!(cfg.token_path, PathBuf::from("/tmp/aios-test-token"));
    assert_eq!(cfg.port, aios_desktop_lib::daemon_boot::PORT);
    assert!(cfg.log_dir.ends_with(".aios/logs"));
}

/// Açılış health yoklamasındayken (çocuk henüz kaydedilmemiş) gelen çıkış: açılış sürecini
/// beklenir, daemon başlatılmaz ya da başlatıldıysa hemen durdurulur; yetim kalmaz.
#[test]
fn shutdown_during_boot_probe_spawns_nothing() {
    let dir = TempDir::new("quit-probe");
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();
    serve_silent(listener);
    let marker = dir.path().join("spawned");
    let cmd = format!(
        "touch {}; sleep 3163 & sleep 3163",
        shell_quote(&marker.to_string_lossy())
    );
    let (m, rec) = manager(config(&dir, port, cmd));
    let m = Arc::new(m);
    let m2 = Arc::clone(&m);
    let boot = std::thread::spawn(move || m2.boot_blocking());
    std::thread::sleep(Duration::from_millis(250));

    let t = Instant::now();
    m.shutdown_owned();
    assert!(t.elapsed() < Duration::from_secs(4), "{:?}", t.elapsed());
    assert!(boot.is_finished(), "shutdown açılışın bitmesini beklemeli");
    boot.join().unwrap();
    assert!(!m.owns_daemon());
    assert!(!marker.exists(), "kapanırken daemon başlatıldı");
    assert!(no_process_matching("sleep 3163", Duration::from_secs(3)));
    assert!(!states(&rec).contains(&DaemonState::Ready));
}

/// Yarış penceresinin her iki yanı: açılış ile çıkış arasına değişen gecikmeler konur. Hangi
/// anda gelirse gelsin, `shutdown_owned` döndüğünde süreç grubu ölü olmalı (yetim yok).
#[test]
fn shutdown_racing_boot_never_leaves_orphans() {
    let dir = TempDir::new("quit-race");
    for i in 0..12u64 {
        let port = free_port();
        let cmd = "sleep 3167 & sleep 3167".to_string();
        let (m, _rec) = manager(config(&dir, port, cmd));
        let m = Arc::new(m);
        let m2 = Arc::clone(&m);
        let boot = std::thread::spawn(move || m2.boot_blocking());
        std::thread::sleep(Duration::from_millis(i * 15));
        m.shutdown_owned();
        boot.join().unwrap();
        assert!(!m.owns_daemon(), "deneme {i}");
        assert!(
            no_process_matching("sleep 3167", Duration::from_secs(3)),
            "deneme {i}: yetim kaldı"
        );
    }
}

/// `restart_detached` SIGTERM'i yok sayan daemon'u durdururken (grace sürerken) çıkış gelirse:
/// çıkış o durdurmanın (SIGKILL yedeği dahil) bitmesini bekler; yeni daemon başlatılmaz.
#[test]
fn shutdown_waits_for_inflight_restart_stop() {
    let dir = TempDir::new("quit-restart");
    let port = free_port();
    let pidfile = dir.path().join("bg.pid");
    let prefix = format!(
        "trap '' TERM; sleep 300 & echo $! > {}; ",
        shell_quote(&pidfile.to_string_lossy())
    );
    let mut cfg = config(&dir, port, fake_daemon_cmd(&dir, port, &prefix));
    cfg.stop_grace = Duration::from_secs(2);
    let (m, _rec) = manager(cfg);
    m.boot_blocking();
    assert_eq!(m.status().state, DaemonState::Ready);
    let leader = m.owned_pid().unwrap() as i32;
    let bg = read_pid(&pidfile);

    let m = Arc::new(m);
    let m2 = Arc::clone(&m);
    let restart = std::thread::spawn(move || m2.restart_detached());
    std::thread::sleep(Duration::from_millis(300));
    assert!(!m.owns_daemon(), "restart çocuğu almış olmalı");

    let t = Instant::now();
    m.shutdown_owned();
    assert!(
        t.elapsed() >= Duration::from_millis(1200),
        "süren durdurma beklenmedi: {:?}",
        t.elapsed()
    );
    assert!(wait_dead(leader, Duration::from_secs(1)), "lider yaşıyor");
    assert!(wait_dead(bg, Duration::from_secs(1)), "yetim kaldı");
    let _ = restart.join().unwrap();
    std::thread::sleep(Duration::from_millis(500));
    assert!(!m.owns_daemon(), "kapanırken yeni daemon başlatıldı");
    assert!(!probe_health(port, Duration::from_millis(300)));
    assert_eq!(m.status().state, DaemonState::Stopped);
}

/// Çıkış kendi süresini aşan bir durdurmayı (uzun grace'li restart) beklemez: süre dolunca
/// SIGKILL'i kendisi gönderir.
#[test]
fn shutdown_within_kills_slow_inflight_stop() {
    let dir = TempDir::new("quit-fallback");
    let port = free_port();
    let pidfile = dir.path().join("bg.pid");
    let prefix = format!(
        "trap '' TERM; sleep 300 & echo $! > {}; ",
        shell_quote(&pidfile.to_string_lossy())
    );
    let mut cfg = config(&dir, port, fake_daemon_cmd(&dir, port, &prefix));
    cfg.stop_grace = Duration::from_secs(60);
    let (m, _rec) = manager(cfg);
    m.boot_blocking();
    assert_eq!(m.status().state, DaemonState::Ready);
    let leader = m.owned_pid().unwrap() as i32;
    let bg = read_pid(&pidfile);

    let m = Arc::new(m);
    let m2 = Arc::clone(&m);
    let restart = std::thread::spawn(move || m2.restart_detached());
    std::thread::sleep(Duration::from_millis(300));

    let t = Instant::now();
    m.shutdown_within(Duration::from_millis(500));
    assert!(t.elapsed() < Duration::from_secs(6), "{:?}", t.elapsed());
    assert!(wait_dead(leader, Duration::from_secs(2)), "lider yaşıyor");
    assert!(wait_dead(bg, Duration::from_secs(2)), "yetim kaldı");
    // Restart'ın durdurması grubun boşaldığını görüp biter; yeni daemon başlatılmaz.
    let _ = restart.join().unwrap();
    std::thread::sleep(Duration::from_millis(500));
    assert!(!m.owns_daemon());
}

/// External daemon ölürse: hafif izleyici `failed` + mesaj yayınlar; `restart_daemon` artık
/// izinlidir ve uygulamanın kendi daemon'unu başlatır.
#[test]
fn external_lost_becomes_failed_and_restart_starts_own() {
    let dir = TempDir::new("external-lost");
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();
    let stop = Arc::new(AtomicBool::new(false));
    let server = serve_health_until(listener, Arc::clone(&stop));
    let (m, rec) = manager(config(&dir, port, fake_daemon_cmd(&dir, port, "exec ")));

    m.boot_blocking();
    assert_eq!(m.status().state, DaemonState::External);
    // Yaşayan external'a dokunulmaz.
    std::thread::sleep(Duration::from_millis(600));
    assert_eq!(m.status().state, DaemonState::External);
    assert!(m.restart_detached().is_err());

    stop.store(true, Ordering::SeqCst);
    server.join().unwrap();
    let s = wait_state(&m, DaemonState::Failed, Duration::from_secs(5));
    assert_eq!(s.message.as_deref(), Some(EXTERNAL_LOST_MESSAGE));
    assert!(!m.owns_daemon());

    m.restart_detached().unwrap();
    wait_state(&m, DaemonState::Ready, Duration::from_secs(20));
    assert!(m.owns_daemon());
    let pid = m.owned_pid().unwrap() as i32;
    m.shutdown_owned();
    assert!(wait_dead(pid, Duration::from_secs(3)));
    let st = states(&rec);
    assert_eq!(
        &st[..2],
        &[DaemonState::External, DaemonState::Failed],
        "{st:?}"
    );
    assert_eq!(st.last(), Some(&DaemonState::Stopped));
}

/// External durumundan çıkınca (yeniden başlatma) eski izleyici susar: sonradan `failed` yazmaz.
#[test]
fn external_monitor_silenced_by_shutdown() {
    let dir = TempDir::new("external-quiet");
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();
    let stop = Arc::new(AtomicBool::new(false));
    let server = serve_health_until(listener, Arc::clone(&stop));
    let (m, rec) = manager(config(&dir, port, "exit 1".to_string()));
    m.boot_blocking();
    assert_eq!(m.status().state, DaemonState::External);
    m.shutdown_owned();
    stop.store(true, Ordering::SeqCst);
    server.join().unwrap();
    std::thread::sleep(Duration::from_millis(1200));
    assert_eq!(m.status().state, DaemonState::External);
    assert_eq!(states(&rec), vec![DaemonState::External]);
}

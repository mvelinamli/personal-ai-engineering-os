#![cfg(windows)]
//! Windows karşılığı (ADR-014 D1–D3): `cmd.exe /d /s /c` ile başlatma, Job Object ile ağaç
//! sonlandırma, çıkış kodu 3 ve zaman aşımı. Unix testleri (`tests/boot.rs`) `sh`/`libc`
//! gerektirir; burada yalnız `cmd`, `ping` ve `python` (CI'da kurulu) kullanılır.
//! Her test kendi geçici dizinini ve boş portunu kullanır; gerçek `%USERPROFILE%\.aios`'a YAZILMAZ.

use std::fs;
use std::net::TcpListener;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::{Duration, Instant};

use aios_desktop_lib::daemon_boot::{probe_health, BootConfig, DaemonManager, DaemonState};

const FAKE_DAEMON: &str = r#"
import http.server, sys
port = int(sys.argv[1])
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        b = b'{"status":"ok"}'
        self.send_response(200)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)
    def log_message(self, *a):
        pass
http.server.HTTPServer(("127.0.0.1", port), H).serve_forever()
"#;

struct TempDir(PathBuf);

impl TempDir {
    fn new(tag: &str) -> Self {
        static N: AtomicU64 = AtomicU64::new(0);
        let p = std::env::temp_dir().join(format!(
            "aios-desktop-wtest-{}-{}-{tag}",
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
    TcpListener::bind("127.0.0.1:0")
        .unwrap()
        .local_addr()
        .unwrap()
        .port()
}

fn config(dir: &TempDir, port: u16, cmd: String) -> BootConfig {
    BootConfig {
        daemon_cmd: Some(cmd),
        daemon_dir: dir.path().to_path_buf(),
        token_path: dir.path().join("daemon.token"),
        log_dir: dir.path().join("logs"),
        port,
        start_timeout: Duration::from_secs(30),
        stop_grace: Duration::from_secs(3),
        external_poll: Duration::from_millis(200),
    }
}

fn wait_until(timeout: Duration, mut f: impl FnMut() -> bool) -> bool {
    let deadline = Instant::now() + timeout;
    while Instant::now() < deadline {
        if f() {
            return true;
        }
        std::thread::sleep(Duration::from_millis(100));
    }
    f()
}

#[test]
fn boot_ready_then_shutdown_kills_whole_tree() {
    let dir = TempDir::new("ready");
    let port = free_port();
    let script = dir.path().join("fake_daemon.py");
    fs::write(&script, FAKE_DAEMON).unwrap();
    // cmd → python: python torunu (cmd'nin çocuğu); Job Object ikisini de kapsar.
    let cmd = format!("python \"{}\" {port}", script.display());
    let m = DaemonManager::new(config(&dir, port, cmd));

    m.boot_blocking();
    assert_eq!(m.status().state, DaemonState::Ready);
    assert!(m.owns_daemon());
    assert!(probe_health(port, Duration::from_millis(800)));

    m.shutdown_owned();
    assert_eq!(m.status().state, DaemonState::Stopped);
    assert!(!m.owns_daemon());
    // Ağaç ölmüşse port artık yanıt vermez (python torunuu da sonlandı).
    assert!(wait_until(Duration::from_secs(5), || !probe_health(
        port,
        Duration::from_millis(300)
    )));
}

#[test]
fn start_timeout_fails_and_kills_tree() {
    let dir = TempDir::new("timeout");
    let port = free_port();
    let mut cfg = config(&dir, port, "ping -n 300 127.0.0.1 >nul".to_string());
    cfg.start_timeout = Duration::from_secs(2);
    let m = DaemonManager::new(cfg);
    m.boot_blocking();
    let st = m.status();
    assert_eq!(st.state, DaemonState::Failed, "{st:?}");
    assert!(!m.owns_daemon());
}

#[test]
fn exit_code_3_without_health_fails() {
    let dir = TempDir::new("exit3");
    let port = free_port();
    let m = DaemonManager::new(config(&dir, port, "exit /b 3".to_string()));
    m.boot_blocking();
    assert_eq!(m.status().state, DaemonState::Failed);
}

#[test]
fn early_exit_reports_exit_code_and_logs_are_separate() {
    let dir = TempDir::new("early");
    let port = free_port();
    let m = DaemonManager::new(config(
        &dir,
        port,
        "echo OUT-LINE & echo ERR-LINE 1>&2 & exit /b 7".to_string(),
    ));
    m.boot_blocking();
    let st = m.status();
    assert_eq!(st.state, DaemonState::Failed);
    assert!(st.message.unwrap_or_default().contains("çıkış kodu 7"));
    let out = fs::read_to_string(dir.path().join("logs").join("daemon.out.log")).unwrap();
    let err = fs::read_to_string(dir.path().join("logs").join("daemon.err.log")).unwrap();
    assert!(out.contains("OUT-LINE") && !out.contains("ERR-LINE"));
    assert!(err.contains("ERR-LINE") && !err.contains("OUT-LINE"));
}

//! Unix (macOS + Linux): `setsid` ile yeni oturum/süreç grubu, `killpg` ile grup sinyali.
//! Davranış ADR-003 §5 ile aynıdır; ADR-014 yalnız bu kodu `daemon_boot.rs`'ten buraya taşır.

use std::fs::{self, File, OpenOptions};
use std::io;
use std::os::unix::fs::{DirBuilderExt, OpenOptionsExt, PermissionsExt};
use std::os::unix::process::{CommandExt, ExitStatusExt};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, ExitStatus, Stdio};

use crate::daemon_boot::BootConfig;

/// Süreç grubu kimliği (pgid == lider pid).
pub type GroupId = libc::pid_t;

pub fn home_dir() -> PathBuf {
    std::env::var_os("HOME")
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from("/"))
}

/// Dizini (üst dizinleriyle) 0700 açar ve kipi sıkılaştırır.
pub fn create_private_dir(dir: &Path) -> io::Result<()> {
    fs::DirBuilder::new()
        .recursive(true)
        .mode(0o700)
        .create(dir)?;
    fs::set_permissions(dir, fs::Permissions::from_mode(0o700))
}

/// Dosyayı (yoksa 0600 yaratıp) ekleme kipinde açar; kipi 0600'e sıkılaştırır.
pub fn open_private_append(path: &Path) -> io::Result<File> {
    let f = OpenOptions::new()
        .create(true)
        .append(true)
        .mode(0o600)
        .open(path)?;
    f.set_permissions(fs::Permissions::from_mode(0o600))?;
    Ok(f)
}

fn login_shell() -> PathBuf {
    std::env::var_os("SHELL")
        .filter(|s| !s.is_empty())
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from("/bin/zsh"))
}

/// `$SHELL -lc '<cmd>'`, yeni oturum/süreç grubu (`setsid`), stdin `/dev/null`,
/// stdout/stderr ayrı dosyalar.
pub fn spawn_daemon_process(config: &BootConfig, out: File, err: File) -> io::Result<Child> {
    let mut cmd = Command::new(login_shell());
    cmd.arg("-lc")
        .arg(config.shell_command())
        .stdin(Stdio::null())
        .stdout(Stdio::from(out))
        .stderr(Stdio::from(err));
    // SAFETY: `setsid` async-signal-safe'tir; fork sonrası yalnız o çağrılır.
    unsafe {
        cmd.pre_exec(|| {
            if libc::setsid() == -1 {
                return Err(io::Error::last_os_error());
            }
            Ok(())
        });
    }
    cmd.spawn()
}

/// `pid` → grup kimliği; asla 0/1'e sinyal gönderme.
pub fn to_group(id: u32) -> Option<GroupId> {
    GroupId::try_from(id).ok().filter(|p| *p > 1)
}

/// Grupta yaşayan (ya da reap edilmemiş) süreç var mı?
pub fn group_alive(pgid: GroupId) -> bool {
    // SAFETY: yalnız sinyal 0 (varlık denetimi) gönderilir.
    let rc = unsafe { libc::killpg(pgid, 0) };
    // EPERM: grup artık bizim değil (pid yeniden kullanılmış) → bizim için yok.
    rc == 0
}

/// Zarif durdurma isteği (SIGTERM).
pub fn request_stop(pgid: GroupId) {
    signal_group(pgid, libc::SIGTERM);
}

/// Zorla sonlandırma (SIGKILL).
pub fn force_kill(pgid: GroupId) {
    signal_group(pgid, libc::SIGKILL);
}

fn signal_group(pgid: GroupId, sig: libc::c_int) {
    // SAFETY: pgid, `setsid` ile açtığımız çocuğun pid'idir (pgid == pid).
    unsafe {
        libc::killpg(pgid, sig);
    }
}

/// Grupla ilgili kalıcı kaynakları bırakır (Unix'te yok).
pub fn forget_group(_pgid: GroupId) {}

pub fn describe_exit(st: ExitStatus) -> String {
    match (st.code(), st.signal()) {
        (Some(c), _) => format!("çıkış kodu {c}"),
        (None, Some(s)) => format!("sinyal {s}"),
        _ => "bilinmeyen çıkış".to_string(),
    }
}

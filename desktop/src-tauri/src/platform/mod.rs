//! Platforma özgü süreç/dosya işlemleri (ADR-014). Rust katmanında iş mantığı YOKTUR; burada
//! yalnız "daemon'u kendi süreç grubunda başlat / durdur / var mı" ve gizli günlük dosyası vardır.
//!
//! Ortak yüzey (her iki modül aynı imzaları sağlar; `daemon_boot` yalnız bunları çağırır):
//! `GroupId`, `home_dir`, `create_private_dir`, `open_private_append`, `spawn_daemon_process`,
//! `to_group`, `group_alive`, `request_stop`, `force_kill`, `forget_group`, `describe_exit`.
//!
//! - `unix` (macOS + Linux): ADR-003 §5 davranışı BİREBİR: `setsid`, `killpg`.
//! - `windows`: Job Object (ağaç sonlandırma), `CREATE_NEW_PROCESS_GROUP` + `CTRL_BREAK_EVENT`
//!   (zarif durdurma), `cmd.exe /d /s /c`.

#[cfg(unix)]
mod unix;
#[cfg(unix)]
pub use unix::*;

#[cfg(windows)]
mod windows;
#[cfg(windows)]
pub use windows::*;

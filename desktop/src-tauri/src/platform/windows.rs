//! Windows: süreç ağacı bir Job Object'te tutulur (`TerminateJobObject` = ağaç sonlandırma,
//! `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` = uygulama çökerse daemon yetim kalmaz). Zarif durdurma
//! `CTRL_BREAK_EVENT` ile (SIGTERM karşılığı; daemon tarafında uvicorn `SIGBREAK`'i işler).
//! Ayrıntı ve gerekçe: `docs/adr/014-windows-destegi.md` D1–D3.
//!
//! Bu dosya macOS'ta yalnız `cargo check --target x86_64-pc-windows-msvc` ile derleme doğrulaması
//! görmüştür; gerçek çalıştırma Windows CI'ındadır.

use std::collections::HashMap;
use std::fs::{self, File, OpenOptions};
use std::io;
use std::os::windows::io::AsRawHandle;
use std::os::windows::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, ExitStatus, Stdio};
use std::sync::{Mutex, OnceLock};

use windows_sys::Win32::Foundation::{CloseHandle, HANDLE};
use windows_sys::Win32::System::Console::{
    AttachConsole, FreeConsole, GenerateConsoleCtrlEvent, SetConsoleCtrlHandler, CTRL_BREAK_EVENT,
};
use windows_sys::Win32::System::Diagnostics::ToolHelp::{
    CreateToolhelp32Snapshot, Thread32First, Thread32Next, TH32CS_SNAPTHREAD, THREADENTRY32,
};
use windows_sys::Win32::System::JobObjects::{
    AssignProcessToJobObject, CreateJobObjectW, JobObjectBasicAccountingInformation,
    JobObjectExtendedLimitInformation, QueryInformationJobObject, SetInformationJobObject,
    TerminateJobObject, JOBOBJECT_BASIC_ACCOUNTING_INFORMATION,
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION, JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
};
use windows_sys::Win32::System::Threading::{OpenThread, ResumeThread, THREAD_SUSPEND_RESUME};

use crate::daemon_boot::BootConfig;

/// Grup kimliği = lider pid (`CREATE_NEW_PROCESS_GROUP` ile grup kimliği pid'dir).
pub type GroupId = u32;

const CREATE_NEW_PROCESS_GROUP: u32 = 0x0000_0200;
const CREATE_NO_WINDOW: u32 = 0x0800_0000;
const CREATE_SUSPENDED: u32 = 0x0000_0004;

/// `GroupId` → Job Object tanıtıcısı (`HANDLE` tamsayı olarak; iş parçacıkları arası güvenli).
fn jobs() -> &'static Mutex<HashMap<GroupId, isize>> {
    static JOBS: OnceLock<Mutex<HashMap<GroupId, isize>>> = OnceLock::new();
    JOBS.get_or_init(|| Mutex::new(HashMap::new()))
}

/// Konsola bağlanma/ayrılma süreç geneli durumdur; aynı anda tek iş parçacığı yapabilir.
fn console_lock() -> &'static Mutex<()> {
    static LOCK: OnceLock<Mutex<()>> = OnceLock::new();
    LOCK.get_or_init(|| Mutex::new(()))
}

pub fn home_dir() -> PathBuf {
    std::env::var_os("USERPROFILE")
        .or_else(|| std::env::var_os("HOME"))
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from(r"C:\"))
}

/// Windows'ta POSIX kipi yoktur: dizin kullanıcı profilinin miras ACL'iyle korunur (ADR-014 D6).
pub fn create_private_dir(dir: &Path) -> io::Result<()> {
    fs::create_dir_all(dir)
}

pub fn open_private_append(path: &Path) -> io::Result<File> {
    OpenOptions::new().create(true).append(true).open(path)
}

fn comspec() -> PathBuf {
    std::env::var_os("COMSPEC")
        .filter(|s| !s.is_empty())
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from("cmd.exe"))
}

/// `cmd.exe /d /s /c "<cmd>"` (`/d` AutoRun'ı atlar, `/s` dış tırnakları soyar), yeni süreç grubu,
/// konsol penceresi yok, stdin NUL, stdout/stderr ayrı dosyalar. Çocuk `CREATE_SUSPENDED` ile
/// başlar, Job Object'e atanır, ancak ondan sonra sürdürülür: böylece atamadan önce torun
/// doğurup Job'un dışına kaçamaz. `std::process::Child` iş parçacığı tanıtıcısını vermediği için
/// ana iş parçacığı `CreateToolhelp32Snapshot` ile pid'ye göre bulunur (askıdaki süreçte tek iş
/// parçacığı vardır; `NtResumeProcess` belgelenmemiş ntdll API'sidir, bu yüzden seçilmedi).
pub fn spawn_daemon_process(config: &BootConfig, out: File, err: File) -> io::Result<Child> {
    let mut cmd = Command::new(comspec());
    cmd.raw_arg(format!("/d /s /c \"{}\"", config.shell_command()))
        .stdin(Stdio::null())
        .stdout(Stdio::from(out))
        .stderr(Stdio::from(err))
        .creation_flags(CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW | CREATE_SUSPENDED);
    let mut child = cmd.spawn()?;
    // Job atanamasa bile (yedek: `taskkill /T`) süreç sürdürülür.
    attach_job(&child);
    if let Err(e) = resume_main_thread(child.id()) {
        let _ = child.kill();
        let _ = child.wait();
        return Err(e);
    }
    Ok(child)
}

/// Askıdaki sürecin iş parçacıklarını sürdürür (yalnız ana iş parçacığı vardır).
fn resume_main_thread(pid: u32) -> io::Result<()> {
    // SAFETY: Toolhelp anlık görüntüsü ve iş parçacığı tanıtıcıları; hepsi kapatılır.
    unsafe {
        let snap = CreateToolhelp32Snapshot(TH32CS_SNAPTHREAD, 0);
        if snap == windows_sys::Win32::Foundation::INVALID_HANDLE_VALUE {
            return Err(io::Error::last_os_error());
        }
        let mut entry: THREADENTRY32 = std::mem::zeroed();
        entry.dwSize = std::mem::size_of::<THREADENTRY32>() as u32;
        let mut resumed = false;
        let mut more = Thread32First(snap, &mut entry) != 0;
        while more {
            if entry.th32OwnerProcessID == pid {
                let th = OpenThread(THREAD_SUSPEND_RESUME, 0, entry.th32ThreadID);
                if !th.is_null() {
                    if ResumeThread(th) != u32::MAX {
                        resumed = true;
                    }
                    CloseHandle(th);
                }
            }
            more = Thread32Next(snap, &mut entry) != 0;
        }
        CloseHandle(snap);
        if resumed {
            Ok(())
        } else {
            Err(io::Error::other("askıdaki çocuk süreç sürdürülemedi"))
        }
    }
}

/// En iyi çaba: job oluşturulamazsa `force_kill` `taskkill /T`'ye düşer.
fn attach_job(child: &Child) {
    // SAFETY: Win32 çağrıları; geçerli tanıtıcılar verilir, sonuçlar denetlenir.
    unsafe {
        let job: HANDLE = CreateJobObjectW(std::ptr::null(), std::ptr::null());
        if job.is_null() {
            return;
        }
        let mut info: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = std::mem::zeroed();
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        let ok = SetInformationJobObject(
            job,
            JobObjectExtendedLimitInformation,
            std::ptr::addr_of!(info).cast(),
            std::mem::size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32,
        );
        if ok == 0 || AssignProcessToJobObject(job, child.as_raw_handle() as HANDLE) == 0 {
            CloseHandle(job);
            return;
        }
        jobs()
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .insert(child.id(), job as isize);
    }
}

fn job_of(id: GroupId) -> Option<HANDLE> {
    jobs()
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .get(&id)
        .map(|h| *h as HANDLE)
}

/// Asla 0/4'e (Idle/System) dokunma.
pub fn to_group(id: u32) -> Option<GroupId> {
    Some(id).filter(|p| *p > 4)
}

/// Job içinde yaşayan süreç var mı? Job yoksa (oluşturulamadı / bırakıldı) `false`.
pub fn group_alive(id: GroupId) -> bool {
    let Some(job) = job_of(id) else {
        return false;
    };
    // SAFETY: `job` geçerli bir Job Object tanıtıcısı; çıktı tamponu doğru boyutta.
    unsafe {
        let mut info: JOBOBJECT_BASIC_ACCOUNTING_INFORMATION = std::mem::zeroed();
        let ok = QueryInformationJobObject(
            job,
            JobObjectBasicAccountingInformation,
            std::ptr::addr_of_mut!(info).cast(),
            std::mem::size_of::<JOBOBJECT_BASIC_ACCOUNTING_INFORMATION>() as u32,
            std::ptr::null_mut(),
        );
        ok != 0 && info.ActiveProcesses > 0
    }
}

/// Zarif durdurma (SIGTERM karşılığı): çocuğun (gizli) konsoluna bağlanıp o süreç grubuna
/// `CTRL_BREAK_EVENT` gönderir. Daemon `uvicorn`'u SIGBREAK'te temiz kapanır (merge'i bekler).
/// Süreç geneli konsol durumu `console_lock` ile korunur; bağlanma başarısızsa sessizce geçilir
/// (zaman aşımında `force_kill` yine ağacı öldürür).
pub fn request_stop(id: GroupId) {
    let _guard = console_lock().lock().unwrap_or_else(|e| e.into_inner());
    // SAFETY: konsol API'leri; kendi Ctrl işleyicimizi geçici olarak yok sayar, sonra geri alırız.
    unsafe {
        FreeConsole();
        if AttachConsole(id) != 0 {
            // `SetConsoleCtrlHandler(None, 1)` yalnız CTRL+C'yi bu süreçte yok sayar. CTRL_BREAK
            // yok sayılmaz; ama olay yalnız `id` grubuna (çocuğun `CREATE_NEW_PROCESS_GROUP`'u)
            // gider, bizim sürecimiz o grupta değildir. Bağlı olduğumuz konsolun diğer ortak
            // alıcıları için CTRL+C bastırması ek güvencedir.
            SetConsoleCtrlHandler(None, 1);
            GenerateConsoleCtrlEvent(CTRL_BREAK_EVENT, id);
            // Olayın dağıtılması için kısa pay; kendi sürecimiz yok sayar.
            std::thread::sleep(std::time::Duration::from_millis(100));
            FreeConsole();
            SetConsoleCtrlHandler(None, 0);
        }
    }
}

/// Zorla sonlandırma (SIGKILL karşılığı): tüm Job'u sonlandırır; job yoksa `taskkill /T /F`.
pub fn force_kill(id: GroupId) {
    if let Some(job) = job_of(id) {
        // SAFETY: geçerli job tanıtıcısı.
        unsafe {
            TerminateJobObject(job, 1);
        }
        return;
    }
    let _ = Command::new("taskkill")
        .args(["/PID", &id.to_string(), "/T", "/F"])
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .creation_flags(CREATE_NO_WINDOW)
        .status();
}

/// Job tanıtıcısını kapatır (KILL_ON_JOB_CLOSE: kalan süreç varsa sonlanır) ve kaydı siler.
pub fn forget_group(id: GroupId) {
    let removed = jobs().lock().unwrap_or_else(|e| e.into_inner()).remove(&id);
    if let Some(h) = removed {
        // SAFETY: bu tanıtıcıyı biz açtık ve kayıttan yalnız bir kez çıkarıldı.
        unsafe {
            CloseHandle(h as HANDLE);
        }
    }
}

pub fn describe_exit(st: ExitStatus) -> String {
    match st.code() {
        Some(c) => format!("çıkış kodu {c}"),
        None => "bilinmeyen çıkış".to_string(),
    }
}

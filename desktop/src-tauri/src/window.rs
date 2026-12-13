//! Pencere ve uygulama yaşam döngüsü: kapatma = gizle, Dock'tan yeniden açma, çıkış onayı.
//!
//! Çıkış akışı: tepsi "Çık" / Cmd+Q → `request_quit` (pencereyi gösterir,
//! `aios://quit-requested` yayınlar) → webview (QuitGuard) etkin koşu varsa uyarır →
//! `confirm_quit` komutu → `quit_now` (sahip olunan daemon durdurulur, `app.exit(0)`).
//!
//! Ack kuralı: webview olayı alır almaz `ack_quit_request` çağırır. Ack gelen istek asla
//! kendiliğinden çıkmaz (kullanıcı uyarıyı okurken ya da "Vazgeç"ten sonra koşular kesilmez);
//! sonraki "Çık" istekleri yine webview'a sorulur. Ack `QUIT_ACK_TIMEOUT` (10 sn) içinde gelmezse
//! (webview ölü/yüklenmemiş) "Çık" boşa düşmesin diye `quit_now` (bkz. `QuitState`).
//!
//! macOS notu: tao `applicationShouldTerminate:`'ı uygulamaz; varsayılan menünün "Quit" öğesi
//! (`terminate:`) ve dış `quit` Apple olayı `ExitRequested` üretmeden doğrudan sonlandırır
//! (`RunEvent::Exit`). Bu yüzden (1) uygulama menüsü kendimiz kurulur ve Cmd+Q özel bir öğeye
//! (`APP_MENU_QUIT`) bağlanır → `request_quit`; (2) yine de `terminate:` gelirse (Dock "Çık",
//! oturum kapatma) `RunEvent::Exit`'te sahip olunan daemon durdurulur: yetim daemon kalmaz.

use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Mutex;
use std::time::{Duration, Instant};

use tauri::menu::{Menu, MenuEvent, MenuItemBuilder, PredefinedMenuItem, Submenu};
use tauri::{AppHandle, Emitter, Manager, RunEvent, Runtime, Window, WindowEvent};

use crate::daemon_boot::{DaemonManager, EVENT_QUIT_REQUESTED};

pub const MAIN_WINDOW: &str = "main";
/// Uygulama menüsündeki Cmd+Q öğesi (tepsideki `tray::MENU_QUIT`'ten ayrı kimlik).
pub const APP_MENU_QUIT: &str = "app-quit";

/// Tauri'nin macOS varsayılan menüsünün eşi; tek fark "Quit" (`terminate:`) yerine Cmd+Q'lu
/// özel öğe: çıkış her zaman webview onayından (QuitGuard) geçer.
pub fn app_menu<R: Runtime>(app: &AppHandle<R>) -> tauri::Result<Menu<R>> {
    let name = app.package_info().name.clone();
    let quit = MenuItemBuilder::with_id(APP_MENU_QUIT, format!("{name}'tan Çık"))
        .accelerator("CmdOrCtrl+Q")
        .build(app)?;
    let app_sub = Submenu::with_items(
        app,
        &name,
        true,
        &[
            &PredefinedMenuItem::about(app, None, None)?,
            &PredefinedMenuItem::separator(app)?,
            &PredefinedMenuItem::services(app, None)?,
            &PredefinedMenuItem::separator(app)?,
            &PredefinedMenuItem::hide(app, None)?,
            &PredefinedMenuItem::hide_others(app, None)?,
            &PredefinedMenuItem::show_all(app, None)?,
            &PredefinedMenuItem::separator(app)?,
            &quit,
        ],
    )?;
    let edit = Submenu::with_items(
        app,
        "Düzen",
        true,
        &[
            &PredefinedMenuItem::undo(app, None)?,
            &PredefinedMenuItem::redo(app, None)?,
            &PredefinedMenuItem::separator(app)?,
            &PredefinedMenuItem::cut(app, None)?,
            &PredefinedMenuItem::copy(app, None)?,
            &PredefinedMenuItem::paste(app, None)?,
            &PredefinedMenuItem::select_all(app, None)?,
        ],
    )?;
    let window = Submenu::with_items(
        app,
        "Pencere",
        true,
        &[
            &PredefinedMenuItem::minimize(app, None)?,
            &PredefinedMenuItem::separator(app)?,
            // Cmd+W → CloseRequested → gizle (uygulama tepside kalır).
            &PredefinedMenuItem::close_window(app, None)?,
        ],
    )?;
    Menu::with_items(app, &[&app_sub, &edit, &window])
}

/// Küresel menü olayları (tepsi olayları da buraya gelir; yalnız `APP_MENU_QUIT` işlenir).
pub fn on_menu_event<R: Runtime>(app: &AppHandle<R>, event: MenuEvent) {
    if event.id().as_ref() == APP_MENU_QUIT {
        request_quit(app);
    }
}

/// Webview `aios://quit-requested`'i bu süre içinde `ack_quit_request` ile almazsa (UI ölü ya da
/// yüklenmemiş) uygulama onaysız `quit_now` yapar.
pub const QUIT_ACK_TIMEOUT: Duration = Duration::from_secs(10);

/// Bir çıkış isteğine (`request_quit`) verilecek karşılık.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum QuitAction {
    /// `quit_now` zaten sürüyor: yalnız pencere gösterilir.
    AlreadyQuitting,
    /// `aios://quit-requested` yayınla; onayı webview (QuitGuard) verir. `arm_fallback` doğruysa
    /// bu istek (`id`) için `QUIT_ACK_TIMEOUT` sonra `on_fallback_check` çağrılmalıdır.
    AskWebview { id: u64, arm_fallback: bool },
}

/// Webview'a sorulmuş en son çıkış isteği.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
struct PendingQuit {
    id: u64,
    at: Instant,
    acked: bool,
}

#[derive(Debug, Default)]
struct QuitInner {
    next_id: u64,
    pending: Option<PendingQuit>,
}

/// Çıkış isteklerinin durumu. Kural (ADR-003 §6): her "Çık" isteği webview'a sorulur; webview
/// olayı aldığını `ack_quit_request` ile bildirir. Ack gelen istek **asla** kendiliğinden çıkmaz
/// (kullanıcı uyarıyı okurken ya da "Vazgeç" dedikten sonra koşular kesilmez). Ack
/// `QUIT_ACK_TIMEOUT` içinde gelmezse webview ölü/yüklenmemiş sayılır ve `quit_now` yapılır.
/// `quit_now` başladıktan sonra `ExitRequested` engellenmez.
#[derive(Debug, Default)]
pub struct QuitState {
    quitting: AtomicBool,
    inner: Mutex<QuitInner>,
}

impl QuitState {
    pub fn is_quitting(&self) -> bool {
        self.quitting.load(Ordering::SeqCst)
    }

    pub fn mark_quitting(&self) {
        self.quitting.store(true, Ordering::SeqCst);
    }

    fn lock(&self) -> std::sync::MutexGuard<'_, QuitInner> {
        self.inner.lock().unwrap_or_else(|e| e.into_inner())
    }

    /// Saf karar (saat dışarıdan). Ack'siz bekleyen bir istek varsa o sürdürülür (aynı kimlik,
    /// ilk zaman korunur; yeni zamanlayıcı kurulmaz: art arda tıklamak çıkışı ertelemez). Aksi
    /// halde (ilk istek ya da önceki ack'lendi, ör. "Vazgeç" sonrası) yeni kimlik + zamanlayıcı.
    pub fn on_quit_request(&self, now: Instant) -> QuitAction {
        if self.is_quitting() {
            return QuitAction::AlreadyQuitting;
        }
        let mut g = self.lock();
        if let Some(p) = g.pending {
            if !p.acked {
                return QuitAction::AskWebview {
                    id: p.id,
                    arm_fallback: false,
                };
            }
        }
        g.next_id += 1;
        let id = g.next_id;
        g.pending = Some(PendingQuit {
            id,
            at: now,
            acked: false,
        });
        QuitAction::AskWebview {
            id,
            arm_fallback: true,
        }
    }

    /// Webview `aios://quit-requested`'i aldı (`ack_quit_request`): bekleyen istek bir daha
    /// kendiliğinden çıkmaz. Yalnız `id` bekleyen isteğin kimliğiyse ack'ler; eski/bilinmeyen
    /// kimlik (geç gelen ack) ve bekleyen istek yokken etkisizdir.
    pub fn on_ack(&self, id: u64) {
        if let Some(p) = self.lock().pending.as_mut() {
            if p.id == id {
                p.acked = true;
            }
        }
    }

    /// Saf karar: `id` hâlâ en son istekse, ack almadıysa, çıkış başlamadıysa ve
    /// `QUIT_ACK_TIMEOUT` dolduysa `true` (onaysız `quit_now`).
    pub fn on_fallback_check(&self, id: u64, now: Instant) -> bool {
        if self.is_quitting() {
            return false;
        }
        self.lock().pending.is_some_and(|p| {
            p.id == id && !p.acked && now.saturating_duration_since(p.at) >= QUIT_ACK_TIMEOUT
        })
    }
}

fn is_quitting<R: Runtime>(app: &AppHandle<R>) -> bool {
    app.try_state::<QuitState>()
        .is_some_and(|q| q.is_quitting())
}

/// Ana pencereyi gösterir, simge durumundan çıkarır ve odaklar.
pub fn show_main<R: Runtime>(app: &AppHandle<R>) {
    // macOS: pencere gizliyken uygulama arka planda kalır; önce uygulamayı öne al.
    #[cfg(target_os = "macos")]
    let _ = app.show();
    if let Some(w) = app.get_webview_window(MAIN_WINDOW) {
        let _ = w.unminimize();
        let _ = w.show();
        let _ = w.set_focus();
    }
}

/// Pencere olayları: `CloseRequested` → `prevent_close` + gizle (uygulama tepside kalır).
pub fn on_window_event(window: &Window, event: &WindowEvent) {
    if let WindowEvent::CloseRequested { api, .. } = event {
        if window.label() == MAIN_WINDOW && !is_quitting(window.app_handle()) {
            api.prevent_close();
            let _ = window.hide();
        }
    }
}

/// Uygulama olayları: `ExitRequested` (quitting değilse) → engelle + `request_quit`;
/// `Exit` (onaysız sonlandırma, ör. `terminate:`) → sahip olunan daemon'u durdur;
/// macOS `Reopen` → `show_main`.
pub fn on_run_event(app: &AppHandle, event: &RunEvent) {
    match event {
        RunEvent::ExitRequested { api, .. } => {
            if !is_quitting(app) {
                api.prevent_exit();
                request_quit(app);
            }
        }
        RunEvent::Exit => {
            // `quit_now` zaten durdurduysa çocuk, süren başlatma/durdurma yoktur: hemen döner
            // (ana iş parçacığı yeniden beklemez). Aksi halde onaysız çıkış (`terminate:`):
            // daemon yetim kalmasın (yarım koşular sonraki açılışta INTERRUPTED olur). Bu yolda
            // tam `STOP_GRACE` korunur: daemon yürüyen merge'i 30 sn'ye kadar bekleyebilir; erken
            // SIGKILL hedef repoda yarım merge bırakabilir.
            if let Some(m) = app.try_state::<DaemonManager>() {
                m.shutdown_owned();
            }
        }
        #[cfg(target_os = "macos")]
        RunEvent::Reopen { .. } => show_main(app),
        _ => {}
    }
}

/// Pencereyi gösterir ve `aios://quit-requested` yayınlar (onayı webview verir). Yeni istekte
/// `QUIT_ACK_TIMEOUT` sonra bakan bir yedek iş parçacığı kurulur: webview `ack_quit_request`
/// göndermediyse (ölü/yüklenmemiş) `quit_now`.
pub fn request_quit<R: Runtime>(app: &AppHandle<R>) {
    show_main(app);
    let Some(state) = app.try_state::<QuitState>() else {
        let _ = app.emit(EVENT_QUIT_REQUESTED, serde_json::json!({ "id": 0u64 }));
        return;
    };
    match state.on_quit_request(Instant::now()) {
        QuitAction::AlreadyQuitting => {}
        QuitAction::AskWebview { id, arm_fallback } => {
            // Yük: `{ "id": <u64> }`; webview aynı kimlikle `ack_quit_request(id)` çağırır.
            let _ = app.emit(EVENT_QUIT_REQUESTED, serde_json::json!({ "id": id }));
            if arm_fallback {
                let app = app.clone();
                // `quit_now` bloklar; menü olayı ana iş parçacığında gelir.
                let _ = std::thread::Builder::new()
                    .name("quit-ack-fallback".into())
                    .spawn(move || {
                        std::thread::sleep(QUIT_ACK_TIMEOUT);
                        let due = app
                            .try_state::<QuitState>()
                            .is_some_and(|q| q.on_fallback_check(id, Instant::now()));
                        if due {
                            quit_now(&app);
                        }
                    });
            }
        }
    }
}

/// `ack_quit_request` komutu: webview çıkış isteğini aldı.
pub fn ack_quit_request<R: Runtime>(app: &AppHandle<R>, id: u64) {
    if let Some(q) = app.try_state::<QuitState>() {
        q.on_ack(id);
    }
}

/// Onaylanmış çıkış: `QuitState::mark_quitting`, `DaemonManager::shutdown_owned`, `app.exit(0)`.
/// Bloklayabilir (en çok `STOP_GRACE`); ana iş parçacığından çağırmayın.
pub fn quit_now<R: Runtime>(app: &AppHandle<R>) {
    if let Some(q) = app.try_state::<QuitState>() {
        q.mark_quitting();
    }
    if let Some(m) = app.try_state::<DaemonManager>() {
        m.shutdown_owned();
    }
    app.exit(0);
}

#[cfg(test)]
mod tests {
    use super::*;

    fn ask(q: &QuitState, now: Instant) -> (u64, bool) {
        match q.on_quit_request(now) {
            QuitAction::AskWebview { id, arm_fallback } => (id, arm_fallback),
            other => panic!("AskWebview bekleniyordu: {other:?}"),
        }
    }

    #[test]
    fn acked_request_never_quits_by_itself() {
        let q = QuitState::default();
        let t0 = Instant::now();
        let (id, arm) = ask(&q, t0);
        assert!(arm);
        q.on_ack(id);
        for s in [0, 10, 11, 120, 3600] {
            assert!(!q.on_fallback_check(id, t0 + Duration::from_secs(s)));
        }
    }

    #[test]
    fn unacked_request_quits_after_timeout() {
        let q = QuitState::default();
        let t0 = Instant::now();
        let (id, _) = ask(&q, t0);
        assert!(!q.on_fallback_check(id, t0 + QUIT_ACK_TIMEOUT - Duration::from_millis(1)));
        assert!(q.on_fallback_check(id, t0 + QUIT_ACK_TIMEOUT));
    }

    #[test]
    fn repeat_while_unacked_keeps_first_deadline() {
        let q = QuitState::default();
        let t0 = Instant::now();
        let (id, _) = ask(&q, t0);
        // Ack gelmeden tekrar (çift tık): aynı istek, yeni zamanlayıcı yok, süre uzamaz.
        assert_eq!(ask(&q, t0 + Duration::from_secs(5)), (id, false));
        assert!(q.on_fallback_check(id, t0 + QUIT_ACK_TIMEOUT));
    }

    #[test]
    fn new_request_after_cancel_is_asked_again() {
        let q = QuitState::default();
        let t0 = Instant::now();
        let (id1, _) = ask(&q, t0);
        q.on_ack(id1); // uyarı gösterildi, kullanıcı "Vazgeç" dedi
                       // Eskiden 10–120 sn içindeki ikinci "Çık" onaysız çıkıyordu; artık yeniden sorulur.
        let t1 = t0 + Duration::from_secs(30);
        let (id2, arm) = ask(&q, t1);
        assert_ne!(id1, id2);
        assert!(arm);
        assert!(!q.on_fallback_check(id1, t1 + QUIT_ACK_TIMEOUT));
        q.on_ack(id2);
        assert!(!q.on_fallback_check(id2, t1 + QUIT_ACK_TIMEOUT));
        assert!(!q.on_fallback_check(id2, t1 + Duration::from_secs(600)));
    }

    #[test]
    fn new_request_after_cancel_without_ack_falls_back() {
        // Webview ilk isteği aldıktan sonra öldüyse sonraki istek yine yedekle çıkar.
        let q = QuitState::default();
        let t0 = Instant::now();
        let (id1, _) = ask(&q, t0);
        q.on_ack(id1);
        let t1 = t0 + Duration::from_secs(30);
        let (id2, _) = ask(&q, t1);
        assert!(q.on_fallback_check(id2, t1 + QUIT_ACK_TIMEOUT));
    }

    #[test]
    fn ack_without_request_is_noop() {
        let q = QuitState::default();
        q.on_ack(1);
        let t0 = Instant::now();
        let (id, arm) = ask(&q, t0);
        assert!(arm);
        assert!(q.on_fallback_check(id, t0 + QUIT_ACK_TIMEOUT));
    }

    #[test]
    fn quitting_only_shows_window_and_disarms_fallback() {
        let q = QuitState::default();
        let t0 = Instant::now();
        let (id, _) = ask(&q, t0);
        q.mark_quitting();
        assert_eq!(q.on_quit_request(t0), QuitAction::AlreadyQuitting);
        assert!(!q.on_fallback_check(id, t0 + QUIT_ACK_TIMEOUT));
    }

    #[test]
    fn late_ack_with_old_id_does_not_ack_new_request() {
        let q = QuitState::default();
        let t0 = Instant::now();
        let (id1, _) = ask(&q, t0);
        q.on_ack(id1); // "Vazgeç"
        let t1 = t0 + Duration::from_secs(30);
        let (id2, arm) = ask(&q, t1);
        assert!(arm);
        q.on_ack(id1); // eski isteğin geç ack'i
        q.on_ack(id2 + 100); // bilinmeyen kimlik
        assert!(!q.on_fallback_check(id2, t1 + QUIT_ACK_TIMEOUT - Duration::from_millis(1)));
        assert!(q.on_fallback_check(id2, t1 + QUIT_ACK_TIMEOUT));
    }

    #[test]
    fn matching_ack_acks_current_request() {
        let q = QuitState::default();
        let t0 = Instant::now();
        let (id, _) = ask(&q, t0);
        q.on_ack(id);
        assert!(!q.on_fallback_check(id, t0 + QUIT_ACK_TIMEOUT));
    }
}

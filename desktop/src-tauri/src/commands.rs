//! `invoke` komutları (yalnız `main` penceresine açık; bkz. `capabilities/default.json`).
//! Hepsi ince iletimdir: iş `DaemonManager` / `window` içindedir.
//! Bloklayabilen komutlar `async`tır: Tauri senkron komutları ana iş parçacığında koşturur.

use tauri::{AppHandle, State};

use crate::daemon_boot::{DaemonManager, DaemonStatus};
use crate::window;

#[tauri::command]
pub fn daemon_status(manager: State<'_, DaemonManager>) -> DaemonStatus {
    manager.status()
}

/// Yalnız health yanıt verdiyse token dosyasını okur; önbelleğe almaz.
/// Health yoklaması ve dosya okuma bloklar: async çalışma zamanını tutmasın diye
/// `spawn_blocking` içinde koşar.
#[tauri::command]
pub async fn daemon_token(app: AppHandle) -> Result<String, String> {
    tauri::async_runtime::spawn_blocking(move || {
        use tauri::Manager;
        app.state::<DaemonManager>().token()
    })
    .await
    .map_err(|e| format!("token görevi çöktü: {e}"))?
}

/// Yalnız uygulamanın başlattığı ya da düşmüş daemon için.
#[tauri::command]
pub async fn restart_daemon(app: AppHandle) -> Result<(), String> {
    tauri::async_runtime::spawn_blocking(move || {
        use tauri::Manager;
        app.state::<DaemonManager>().restart(&app)
    })
    .await
    .map_err(|e| format!("yeniden başlatma görevi çöktü: {e}"))?
}

/// Webview `aios://quit-requested`'i aldı: bu istek artık kendiliğinden çıkmaz (ADR-003 §6).
/// `id`: `aios://quit-requested` yükündeki kimlik; eski/bilinmeyen kimlik yok sayılır.
/// Yalnız bir bayrak çevirir; senkron olması pencereyi dondurmaz.
#[tauri::command]
pub fn ack_quit_request(app: AppHandle, id: u64) {
    window::ack_quit_request(&app, id);
}

/// Webview onayından sonra: uygulamanın başlattığı daemon'u durdurur ve çıkar.
#[tauri::command]
pub async fn confirm_quit(app: AppHandle) {
    let _ = tauri::async_runtime::spawn_blocking(move || window::quit_now(&app)).await;
}

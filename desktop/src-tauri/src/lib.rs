//! aios masaüstü kabuğu. Rust'ta iş mantığı YOKTUR (ADR-003): pencere, tepsi,
//! bildirim/dialog eklentileri ve daemon sürecinin başlatılması/durdurulması dışında hiçbir şey yapılmaz.
//! Orkestrasyon, Git ve ajan mantığı Python daemon'dadır; UI daemon ile HTTP/WS üzerinden konuşur.

mod commands;
pub mod daemon_boot;
pub mod platform;
pub mod tray;
pub mod window;

use tauri::Manager;

use daemon_boot::{BootConfig, DaemonManager};

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let app = tauri::Builder::default()
        // İlk eklenti olmalı: ikinci örnek açılırsa mevcut pencere öne gelir.
        .plugin(tauri_plugin_single_instance::init(|app, _argv, _cwd| {
            window::show_main(app);
        }))
        .plugin(tauri_plugin_notification::init())
        .plugin(tauri_plugin_dialog::init())
        .manage(DaemonManager::new(BootConfig::from_env()))
        .manage(window::QuitState::default())
        // macOS: Cmd+Q `terminate:` yerine onaylı çıkışa gider (bkz. window.rs).
        .menu(window::app_menu)
        .on_menu_event(window::on_menu_event)
        .invoke_handler(tauri::generate_handler![
            commands::daemon_status,
            commands::daemon_token,
            commands::restart_daemon,
            commands::ack_quit_request,
            commands::confirm_quit,
        ])
        .setup(|app| {
            tray::build(app.handle())?;
            let handle = app.handle().clone();
            std::thread::Builder::new()
                .name("daemon-boot".into())
                .spawn(move || handle.state::<DaemonManager>().boot(&handle))?;
            Ok(())
        })
        .on_window_event(window::on_window_event)
        .build(tauri::generate_context!())
        .expect("tauri uygulaması kurulamadı");
    app.run(|app, event| window::on_run_event(app, &event));
}

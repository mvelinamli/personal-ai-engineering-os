//! Sistem tepsisi (macOS menü çubuğu): "Göster" ve "Çık" menüsü; simgeye sol tıklayınca pencere
//! gösterilir. "Çık" doğrudan çıkmaz: `window::request_quit` webview'dan onay ister.

use tauri::image::Image;
use tauri::menu::{MenuBuilder, MenuItemBuilder};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::AppHandle;

use crate::window;

pub const TRAY_ID: &str = "main-tray";
pub const MENU_SHOW: &str = "show";
pub const MENU_QUIT: &str = "quit";

/// Menü çubuğu için tek renkli şablon simge (macOS açık/koyu temaya göre boyar).
const TRAY_ICON: Image<'static> = tauri::include_image!("icons/tray-template.png");

/// `setup` içinde bir kez çağrılır.
pub fn build(app: &AppHandle) -> tauri::Result<()> {
    let show = MenuItemBuilder::with_id(MENU_SHOW, "Göster").build(app)?;
    let quit = MenuItemBuilder::with_id(MENU_QUIT, "Çık").build(app)?;
    let menu = MenuBuilder::new(app)
        .item(&show)
        .separator()
        .item(&quit)
        .build()?;

    TrayIconBuilder::with_id(TRAY_ID)
        .icon_templated(TRAY_ICON)
        .tooltip("AI Engineering OS")
        .menu(&menu)
        // Sol tık pencereyi gösterir; menü sağ tıkla açılır.
        .show_menu_on_left_click(false)
        .on_menu_event(|app, event| match event.id().as_ref() {
            MENU_SHOW => window::show_main(app),
            MENU_QUIT => window::request_quit(app),
            _ => {}
        })
        .on_tray_icon_event(|tray, event| {
            if let TrayIconEvent::Click {
                button: MouseButton::Left,
                button_state: MouseButtonState::Up,
                ..
            } = event
            {
                window::show_main(tray.app_handle());
            }
        })
        .build(app)?;
    Ok(())
}

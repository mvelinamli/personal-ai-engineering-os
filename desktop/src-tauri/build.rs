// Uygulama komutları manifestte listelenir: böylece her komut bir izin (`allow-<komut>`) ister ve
// yalnız `capabilities/default.json` içindeki pencereye (main) açılır.
fn main() {
    tauri_build::try_build(tauri_build::Attributes::new().app_manifest(
        tauri_build::AppManifest::new().commands(&[
            "daemon_status",
            "daemon_token",
            "restart_daemon",
            "ack_quit_request",
            "confirm_quit",
        ]),
    ))
    .expect("tauri-build başarısız");
}

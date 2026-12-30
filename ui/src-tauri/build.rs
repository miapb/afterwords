fn main() {
    // Listing the commands makes each one need an explicit `allow-*` grant in a capability.
    let manifest = tauri_build::AppManifest::new().commands(&[
        "connection",
        "service_status",
        "restart_service",
        "restart_to_restore",
        "notes_flushed",
        "pick_folder",
        "pick_audio_file",
        "open_main",
        "fit_question",
        "fit_widget",
        "open_page",
        "check_for_update",
        "pending_update",
        "install_update",
        "test_versions",
        "set_test_versions",
    ]);
    if let Err(e) = tauri_build::try_build(tauri_build::Attributes::new().app_manifest(manifest)) {
        panic!("tauri build step failed: {e:#}");
    }
}

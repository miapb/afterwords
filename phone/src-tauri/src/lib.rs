#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_recorder::init())
        .plugin(tauri_plugin_service::init())
        .build(tauri::generate_context!())
        .expect("the app could not start")
        .run(on_event);
}

#[cfg_attr(not(mobile), allow(unused_variables))]
fn on_event(app: &tauri::AppHandle, event: tauri::RunEvent) {
    #[cfg(mobile)]
    match event {
        // The phone may remove the window in the background to save memory, and on Android swiping the app away removes
        // it. Tauri then ends the app, and a recording would end with it.
        tauri::RunEvent::ExitRequested { api, .. } => api.prevent_exit(),
        // The person came back after that. The new page asks the recorder what it is doing.
        #[cfg(target_os = "ios")]
        tauri::RunEvent::SceneRequested { .. } => open_again(app, |window| window),
        #[cfg(target_os = "android")]
        tauri::RunEvent::ActivityRequested { activity_id, .. } => {
            open_again(app, |window| window.activity_id(activity_id));
        }
        _ => {}
    }
}

#[cfg(mobile)]
type Window<'a> = tauri::WebviewWindowBuilder<'a, tauri::Wry, tauri::AppHandle>;

#[cfg(mobile)]
fn open_again<'a>(app: &'a tauri::AppHandle, place: impl FnOnce(Window<'a>) -> Window<'a>) {
    let Some(config) = app.config().app.windows.first() else { return };
    let window = tauri::WebviewWindowBuilder::from_config(app, config).and_then(|window| place(window).build());
    if let Err(error) = window {
        eprintln!("could not open the window again: {error}");
    }
}

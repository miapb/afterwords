mod api;
#[cfg(target_os = "linux")]
mod appimage;
mod config;
mod dialog;
mod job;
mod known_pages;
mod lifecycle;
mod pages;
mod question;
mod service;
mod service_log;
mod token;
mod tray;
mod update;
mod watch;
mod widget;

use std::fs;
use std::io::ErrorKind;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::mpsc::{self, Sender};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::Duration;

use serde::Serialize;
use tauri::webview::NewWindowResponse;
use tauri::{
    AppHandle, Emitter, Manager, PhysicalPosition, PhysicalSize, RunEvent, State, Url, WebviewUrl,
    WebviewWindowBuilder, WindowEvent, Wry,
};
use tauri_plugin_dialog::DialogExt;
use tauri_plugin_log::{RotationStrategy, Target, TargetKind};
use tauri_plugin_notification::NotificationExt;

use api::{Api, CallQuestion};
use lifecycle::{Confirm, Flush};
use service::{Connection, Service, Status};

const MAIN: &str = "main";
/// Short: somebody who joins a call waits this long on top of the time it takes to notice it.
const POLL: Duration = Duration::from_millis(500);
const FLUSH_WAIT: Duration = Duration::from_secs(15);
/// Short, so Quit never looks dead; stopping a recording gets the long one.
const CHECK_TIMEOUT: Duration = Duration::from_secs(5);
const STOP_RECORDING_TIMEOUT: Duration = Duration::from_secs(60);
const DEV_URL: &str = "http://127.0.0.1:5173";
#[cfg(debug_assertions)]
const DEBUG_QUIT_ARG: &str = "--debug-quit";

struct Shell {
    service: Arc<Service>,
    /// The id of the flush request being waited for, and where its answer goes.
    flush_reply: Mutex<Option<(u64, Sender<bool>)>>,
    flush_seq: AtomicU64,
    quitting: AtomicBool,
    /// An update is being downloaded; the app goes on as usual meanwhile.
    updating: AtomicBool,
    recording_busy: AtomicBool,
    /// As last heard from the service.
    recording: AtomicBool,
    /// Where the widget was dragged to, in logical pixels; held while it is opened or closed.
    widget_at: Mutex<Option<(f64, f64)>>,
    state_file: PathBuf,
}

#[tauri::command]
fn connection(shell: State<'_, Shell>) -> Result<Connection, String> {
    shell
        .service
        .connection()
        .ok_or_else(|| "The service is not running.".to_string())
}

#[tauri::command]
fn service_status(shell: State<'_, Shell>) -> Status {
    shell.service.status()
}

#[tauri::command]
fn restart_service(shell: State<'_, Shell>) {
    if matches!(shell.service.status(), Status::Failed { .. }) {
        shell.service.start();
    }
}

/// Starts the service again, which puts a restore that is ready in place before it opens the database.
#[tauri::command]
fn restart_to_restore(shell: State<'_, Shell>) -> Result<(), String> {
    if shell.recording.load(Ordering::SeqCst) {
        return Err("A meeting is being recorded. Stop the recording first.".to_string());
    }
    if shell.quitting.load(Ordering::SeqCst) {
        return Err("AfterWords is closing. The restore finishes at the next start.".to_string());
    }
    shell.service.start();
    Ok(())
}

/// The folder picked in the Windows folder dialog, or nothing when it was cancelled. The page gets
/// this one question, not the dialog plugin itself.
#[tauri::command]
async fn pick_folder(window: tauri::WebviewWindow, start: Option<String>) -> Option<String> {
    let mut dialog = window.dialog().file().set_parent(&window);
    if let Some(dir) = start.filter(|d| std::path::Path::new(d).is_dir()) {
        dialog = dialog.set_directory(dir);
    }
    let picked = dialog.blocking_pick_folder()?.into_path().ok()?;
    Some(picked.to_string_lossy().into_owned())
}

/// The audio file picked in the Windows file dialog, or nothing when it was cancelled.
#[tauri::command]
async fn pick_audio_file(window: tauri::WebviewWindow) -> Option<String> {
    let picked = window
        .dialog()
        .file()
        .set_parent(&window)
        .add_filter("Audio", &["wav", "mp3", "flac", "ogg", "m4a", "mp4"])
        .blocking_pick_file()?
        .into_path()
        .ok()?;
    Some(picked.to_string_lossy().into_owned())
}

#[tauri::command]
fn open_main(app: AppHandle) {
    show_main(&app);
}

/// The page of the question says how high it is, in physical pixels.
#[tauri::command]
fn fit_question(window: tauri::WebviewWindow, height: f64) -> Result<(), String> {
    let fitted = || -> tauri::Result<()> {
        let (at, size) = (window.outer_position()?, window.outer_size()?);
        if let Some((top, height)) =
            question::fit(at.y, size.height, height, window.scale_factor()?)
        {
            window.set_size(PhysicalSize::new(size.width, height))?;
            window.set_position(PhysicalPosition::new(at.x, top))?;
        }
        clear_question(window.app_handle())?;
        Ok(())
    };
    fitted().map_err(|e| e.to_string())
}

/// The page of the recording widget says at what scale it is drawn: the pixels of the screen for each of its own.
#[tauri::command]
fn fit_widget(window: tauri::WebviewWindow, scale: f64) -> Result<(), String> {
    let fitted = || -> tauri::Result<()> {
        let (at, size) = (window.outer_position()?, window.outer_size()?);
        if let Some((left, top, width, height)) = widget::fit(
            (at.x, at.y),
            (size.width, size.height),
            scale,
            window.scale_factor()?,
            widget::MOST,
        ) {
            let (left, top) = match window.current_monitor()? {
                Some(monitor) => widget::on_screen((left, top), (width, height), work_of(&monitor)),
                None => (left, top),
            };
            window.set_size(PhysicalSize::new(width, height))?;
            window.set_position(PhysicalPosition::new(left, top))?;
        }
        clear_question(window.app_handle())?;
        Ok(())
    };
    fitted().map_err(|e| e.to_string())
}

/// Moves the question about a call away from the recording widget. Both ask for it once their pages know how large
/// they are, so it does not matter which of them comes first.
fn clear_question(app: &AppHandle) -> tauri::Result<()> {
    let (Some(question), Some(widget)) = (
        app.get_webview_window(question::LABEL),
        app.get_webview_window(widget::LABEL),
    ) else {
        return Ok(());
    };
    let place = |window: &tauri::WebviewWindow| -> tauri::Result<_> {
        let (at, size) = (window.outer_position()?, window.outer_size()?);
        Ok((at.x, at.y, size.width, size.height))
    };
    let at = place(&question)?;
    let ceiling = question
        .current_monitor()?
        .map_or(0.0, |monitor| work_of(&monitor).1);
    if let Some(top) = question::clear_of(at, place(&widget)?, ceiling, question.scale_factor()?) {
        question.set_position(PhysicalPosition::new(at.0, top))?;
    }
    Ok(())
}

/// Opens a page of a known service in the person's browser; the window itself goes nowhere.
#[tauri::command]
async fn open_page(page: String) -> Result<(), String> {
    pages::open(&page)
}

/// Looks for a newer release on GitHub now.
#[tauri::command]
async fn check_for_update(app: AppHandle) -> Result<update::UpdateInfo, String> {
    // A development build is never replaced by a release.
    if cfg!(debug_assertions) {
        return Err("A development build does not update itself.".to_string());
    }
    update::check(&app).await
}

#[derive(Serialize)]
struct TestVersions {
    on: bool,
    current: String,
}

/// Whether the person also gets test versions, and the version they have.
#[tauri::command]
fn test_versions(app: AppHandle) -> TestVersions {
    TestVersions {
        on: wants_test_versions(&app),
        current: app.package_info().version.to_string(),
    }
}

/// Saves the choice. Gives the update that is still waiting: a test version no longer is when it is turned off.
#[tauri::command]
fn set_test_versions(app: AppHandle, on: bool) -> Result<Option<update::UpdateInfo>, String> {
    let shell = app.state::<Shell>();
    if shell.updating.load(Ordering::SeqCst) {
        return Err(
            "An update is on its way. Change this when AfterWords has opened again.".to_string(),
        );
    }
    let mut state = lifecycle::load_state(&shell.state_file);
    state.test_versions = on;
    lifecycle::save_state(&shell.state_file, &state).map_err(|e| {
        log::warn!("could not save the shell state: {e}");
        "The choice could not be saved. Check that the disk is not full, and try again.".to_string()
    })?;
    log::info!("test versions: {}", if on { "on" } else { "off" });
    let updates = app.state::<update::Updates>();
    if !on {
        update::drop_test(&updates);
    }
    Ok(update::pending(&updates)
        .as_ref()
        .map(update::UpdateInfo::of))
}

fn wants_test_versions(app: &AppHandle) -> bool {
    app.try_state::<Shell>()
        .is_some_and(|shell| lifecycle::load_state(&shell.state_file).test_versions)
}

/// The update the last look found, which the page shows when it opens after that look.
#[tauri::command]
fn pending_update(updates: State<'_, update::Updates>) -> Option<update::UpdateInfo> {
    update::pending(&updates)
        .as_ref()
        .map(update::UpdateInfo::of)
}

/// Downloads the update, closes the app as Quit does, and starts the installer.
#[tauri::command]
fn install_update(app: AppHandle) {
    thread::spawn(move || update_and_restart(&app));
}

#[tauri::command]
fn notes_flushed(shell: State<'_, Shell>, id: u64, ok: bool) {
    let mut waiting = shell.flush_reply.lock().unwrap_or_else(|p| p.into_inner());
    if waiting.as_ref().is_some_and(|(want, _)| *want == id)
        && let Some((_, reply)) = waiting.take()
    {
        let _ = reply.send(ok);
    } else {
        log::warn!("ignored a late answer to notes flush request {id}");
    }
}

pub fn run() {
    if !cfg!(debug_assertions) && tauri::is_dev() {
        // A release build without the custom-protocol feature would load the dev server URL and
        // hand the token to whatever listens there.
        dialog::fatal(
            "This build of AfterWords is incomplete: it was built without the bundled interface. Build it with `npm run tauri:build`.",
        );
        std::process::exit(1);
    }
    let result = tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(on_second_start))
        .plugin(log_plugin())
        .plugin(tauri_plugin_notification::init())
        // The plugin also swaps window.alert and window.confirm for async versions the page has no permission for.
        .plugin(tauri_plugin_dialog::init())
        // Only for the shell's own commands below: no capability gives the page the plugin's commands.
        .plugin(tauri_plugin_updater::Builder::new().build())
        .manage(update::Updates::default())
        .invoke_handler(tauri::generate_handler![
            connection,
            service_status,
            restart_service,
            restart_to_restore,
            notes_flushed,
            pick_folder,
            pick_audio_file,
            open_main,
            fit_question,
            fit_widget,
            open_page,
            check_for_update,
            pending_update,
            install_update,
            test_versions,
            set_test_versions
        ])
        .setup(|app| {
            install_panic_hook();
            setup(app.handle())?;
            Ok(())
        })
        .on_window_event(|window, event| match (window.label(), event) {
            (MAIN, WindowEvent::CloseRequested { api, .. }) => {
                api.prevent_close();
                close_main(window.app_handle());
            }
            (MAIN, WindowEvent::Focused(true)) => {
                // Windows are closed off the event loop's own thread.
                let app = window.app_handle().clone();
                thread::spawn(move || sync_widget(&app));
            }
            (widget::LABEL, WindowEvent::Moved(at)) => {
                if let Some(shell) = window.try_state::<Shell>()
                    && let (Ok(scale), Ok(size)) = (window.scale_factor(), window.outer_size())
                    && let Ok(mut kept) = shell.widget_at.try_lock()
                {
                    *kept = Some(widget::kept((at.x, at.y), (size.width, size.height), scale));
                }
            }
            _ => {}
        })
        .build(tauri::generate_context!());
    let app = match result {
        Ok(app) => app,
        Err(e) => {
            log::error!("the app could not start: {e}");
            std::process::exit(1);
        }
    };
    app.run(|app, event| match event {
        // Hiding the window must not end the app; only Quit does.
        RunEvent::ExitRequested {
            code: None, api, ..
        } => api.prevent_exit(),
        // Also reached at Windows shutdown or sign-out (tao handles WM_ENDSESSION).
        RunEvent::Exit => {
            if let Some(shell) = app.try_state::<Shell>() {
                shell.service.stop(service::STOP_WAIT);
            }
        }
        _ => {}
    });
}

fn install_panic_hook() {
    let previous = std::panic::take_hook();
    std::panic::set_hook(Box::new(move |info| {
        log::error!("panic: {info}");
        log::logger().flush();
        previous(info);
    }));
}

fn on_second_start(app: &AppHandle, args: Vec<String>, _cwd: String) {
    #[cfg(debug_assertions)]
    if args.iter().any(|a| a == DEBUG_QUIT_ARG) {
        // Debug builds only: the same path as Quit in the tray menu, for testing.
        let app = app.clone();
        thread::spawn(move || quit(&app));
        return;
    }
    let _ = args;
    show_main(app);
}

fn log_plugin() -> tauri::plugin::TauriPlugin<tauri::Wry> {
    let mut targets = vec![Target::new(TargetKind::LogDir {
        file_name: Some("meetingnotes".into()),
    })];
    if cfg!(debug_assertions) {
        targets.push(Target::new(TargetKind::Stdout));
    }
    tauri_plugin_log::Builder::new()
        .clear_targets()
        .targets(targets)
        .level(log::LevelFilter::Info)
        .level_for("tao", log::LevelFilter::Warn)
        .level_for("wry", log::LevelFilter::Warn)
        .max_file_size(1_000_000)
        .rotation_strategy(RotationStrategy::KeepSome(3))
        .build()
}

fn setup(app: &AppHandle) -> Result<(), Box<dyn std::error::Error>> {
    let config_dir = app.path().app_config_dir()?;
    let log_dir = app.path().app_log_dir()?;
    let handle = app.clone();
    let service = Service::new(
        service::Paths {
            config_file: config_dir.join(config::CONFIG_FILE),
            log_dir,
            resource_dir: app.path().resource_dir().ok(),
        },
        Box::new(move |status| on_status(&handle, status)),
    );
    app.manage(Shell {
        service: Arc::clone(&service),
        flush_reply: Mutex::new(None),
        flush_seq: AtomicU64::new(0),
        quitting: AtomicBool::new(false),
        updating: AtomicBool::new(false),
        recording_busy: AtomicBool::new(false),
        recording: AtomicBool::new(false),
        widget_at: Mutex::new(None),
        state_file: config_dir.join("shell-state.json"),
    });
    drop_page_cache(&app.path().app_local_data_dir()?);
    build_window(app)?;
    let tray = tray::build(app, on_menu, show_main)?;
    app.manage(tray);
    service.start();
    let handle = app.clone();
    thread::spawn(move || watch_loop(handle));
    // A development build is never replaced by a release.
    if !cfg!(debug_assertions) {
        let handle = app.clone();
        thread::spawn(move || update_loop(handle));
    }
    Ok(())
}

fn update_loop(app: AppHandle) {
    thread::sleep(update::FIRST_CHECK_AFTER);
    loop {
        // A failed look is logged; the next one is tomorrow.
        if let Ok(info) = tauri::async_runtime::block_on(update::check(&app)) {
            update::announce(&app, &info, |title, body| notify(&app, title, body));
        }
        thread::sleep(update::CHECK_EVERY);
    }
}

fn update_and_restart(app: &AppHandle) {
    let Some(shell) = app.try_state::<Shell>() else {
        return;
    };
    let Some(pending) = update::pending(&app.state::<update::Updates>()) else {
        update::show_progress(app, None);
        dialog::error(
            app,
            "No update is waiting. Look for updates again in Settings.",
        );
        return;
    };
    if shell.updating.swap(true, Ordering::SeqCst) {
        return;
    }
    let give_up = |message: Option<&str>| {
        update::show_progress(app, None);
        busy(app, None);
        shell.quitting.store(false, Ordering::SeqCst);
        shell.updating.store(false, Ordering::SeqCst);
        if let Some(message) = message {
            dialog::error(app, message);
        }
    };
    // Downloaded first, while the app goes on as usual, so a failed download never leaves it closed.
    log::info!("downloading update {}", pending.version);
    let show = |percent| {
        update::show_progress(app, Some(update::Progress::Downloading { percent }));
    };
    show(None);
    let download = update::download(&pending, |percent| show(Some(percent)));
    let bytes = match tauri::async_runtime::block_on(download) {
        Ok(bytes) => bytes,
        Err(message) => return give_up(Some(&message)),
    };
    log::info!("downloaded update {}", pending.version);
    // From here on as Quit in the tray menu.
    if shell.quitting.swap(true, Ordering::SeqCst) {
        update::show_progress(app, None);
        shell.updating.store(false, Ordering::SeqCst);
        return;
    }
    update::show_progress(app, Some(update::Progress::Closing));
    if !try_quit(app, &shell) {
        log::info!("update cancelled");
        return give_up(None);
    }
    log::info!("installing update {}", pending.version);
    busy(
        app,
        Some("Installing the update. AfterWords closes now and opens again by itself."),
    );
    // As Quit: the service ends on its own, so the installer never has to stop it.
    shell.service.stop(service::STOP_WAIT);
    // The installer ends the app with process::exit, past Tauri's own exit.
    let tray = app.try_state::<tray::Tray>();
    if let Some(tray) = &tray {
        tray.set_visible(false);
    }
    log::logger().flush();
    match update::install(&pending, &bytes) {
        // Reached only where the installer does not end the app itself (not on Windows).
        Ok(()) => {
            #[cfg(target_os = "linux")]
            if appimage::start_after_exit() {
                app.exit(0);
                return;
            }
            app.restart()
        }
        Err(message) => {
            if let Some(tray) = &tray {
                tray.set_visible(true);
            }
            shell.service.start();
            give_up(Some(&message));
        }
    }
}

/// Removes what the window has kept on the disk of the service's answers and of what was typed, since a
/// meeting may be deleted by now. Its settings are beside these and stay.
fn drop_page_cache(window_data: &Path) {
    let windows = window_data.join("EBWebView").join("Default");
    let removed = [
        fs::remove_dir_all(windows.join("Cache")),
        fs::remove_file(windows.join("Web Data")),
        fs::remove_file(windows.join("Web Data-journal")),
        // The page's addresses have the words searched for, and these two keep them.
        fs::remove_file(windows.join("History")),
        fs::remove_file(windows.join("History-journal")),
        fs::remove_file(windows.join("Favicons")),
        fs::remove_file(windows.join("Favicons-journal")),
        fs::remove_dir_all(window_data.join("WebKitCache")), // on Linux
    ];
    for error in removed.into_iter().filter_map(Result::err) {
        if error.kind() != ErrorKind::NotFound {
            log::warn!("the window's cache was not removed: {}", error.kind());
        }
    }
}

fn build_window(app: &AppHandle) -> tauri::Result<()> {
    app_window(app, MAIN)
        .inner_size(1280.0, 820.0)
        .min_inner_size(720.0, 600.0)
        .build()?;
    Ok(())
}

/// A window of the app's own page, which draws its own top bar and cannot leave the app.
fn app_window<'a>(app: &'a AppHandle, label: &str) -> WebviewWindowBuilder<'a, Wry, AppHandle> {
    WebviewWindowBuilder::new(app, label, WebviewUrl::App("index.html".into()))
        .title("AfterWords")
        .decorations(false)
        // On Windows it would remember what is typed, such as titles and names of people.
        .general_autofill_enabled(false)
        .on_navigation(|url| {
            let allowed = is_app_url(url, tauri::is_dev());
            if !allowed {
                log::warn!(
                    "blocked navigation to {}://{}",
                    url.scheme(),
                    url.host_str().unwrap_or("")
                );
            }
            allowed
        })
        .on_new_window(|url, _| {
            log::warn!(
                "blocked a new window for {}://{}",
                url.scheme(),
                url.host_str().unwrap_or("")
            );
            NewWindowResponse::Deny
        })
}

/// Opens or closes the recording widget to match the recording and the main window.
fn sync_widget(app: &AppHandle) {
    let Some(shell) = app.try_state::<Shell>() else {
        return;
    };
    let mut at = shell.widget_at.lock().unwrap_or_else(|p| p.into_inner());
    let main_in_use = app.get_webview_window(MAIN).is_some_and(|w| {
        w.is_visible().unwrap_or(false)
            && !w.is_minimized().unwrap_or(false)
            && (w.is_focused().unwrap_or(false) || bar_in_view(&w))
    });
    let wanted = widget::wanted(shell.recording.load(Ordering::SeqCst), main_in_use)
        && !shell.quitting.load(Ordering::SeqCst);
    match (wanted, app.get_webview_window(widget::LABEL)) {
        (true, None) => {
            let (x, y) = at.or_else(|| widget_corner(app)).unwrap_or((40.0, 40.0));
            let built = small_window(app, widget::LABEL)
                .inner_size(widget::WIDTH, widget::HEIGHT)
                .min_inner_size(widget::WIDTH, widget::HEIGHT)
                .max_inner_size(
                    widget::WIDTH * widget::MOST,
                    (widget::HEIGHT * widget::MOST).ceil(),
                )
                .position(x, y)
                .build();
            match built {
                Ok(_) => *at = Some((x, y)),
                Err(e) => log::warn!("could not open the recording widget: {e}"),
            }
        }
        (false, Some(window)) => {
            if let Err(e) = window.destroy() {
                log::warn!("could not close the recording widget: {e}");
            }
        }
        _ => {}
    }
}

/// Opens or closes the question about a call. It comes also while the main window is in use: it is asked nowhere else.
fn sync_question(app: &AppHandle, asked: Option<&CallQuestion>) {
    let Some(shell) = app.try_state::<Shell>() else {
        return;
    };
    let asked = asked.filter(|_| !shell.quitting.load(Ordering::SeqCst));
    match (asked, app.get_webview_window(question::LABEL)) {
        (Some(asked), None) => {
            let (title, above) = question::look(&asked.kind);
            let (x, y) = work_area(app)
                .map(|(work, scale)| question::corner(work, scale, above))
                .unwrap_or((40.0, 40.0));
            let built = small_window(app, question::LABEL)
                .title(title)
                .inner_size(question::WIDTH, question::FIRST_HEIGHT)
                .min_inner_size(question::WIDTH, question::MIN_HEIGHT)
                .max_inner_size(question::WIDTH, question::MAX_HEIGHT)
                // It can have the title of a meeting, which is not for those the person shares a screen with.
                .content_protected(true)
                // Some Linux desktops leave what is not in the taskbar out of Alt+Tab, the way to it by keyboard.
                .skip_taskbar(cfg!(windows))
                .position(x, y)
                .build();
            if let Err(e) = built {
                log::warn!("could not open the question about a call: {e}");
            }
        }
        (None, Some(window)) => {
            if let Err(e) = window.destroy() {
                log::warn!("could not close the question about a call: {e}");
            }
        }
        _ => {}
    }
}

/// On top of other apps and without taking the keyboard from the one the person is in.
fn small_window<'a>(app: &'a AppHandle, label: &str) -> WebviewWindowBuilder<'a, Wry, AppHandle> {
    app_window(app, label)
        // GTK makes a window that cannot be resized at least 200 high. The smallest and largest size keep it as it is.
        .resizable(cfg!(target_os = "linux"))
        .maximizable(false)
        .minimizable(false)
        .always_on_top(true)
        .skip_taskbar(true)
        // The page draws a shape of its own; the window around it shows nothing.
        .transparent(true)
        .shadow(false)
        .focused(false)
}

/// Whether the main window is what the screen shows where its own recording bar sits, so that
/// another window in front of it brings the widget back.
#[cfg(windows)]
fn bar_in_view(main: &tauri::WebviewWindow) -> bool {
    use windows_sys::Win32::Foundation::POINT;
    use windows_sys::Win32::UI::WindowsAndMessaging::{GA_ROOT, GetAncestor, WindowFromPoint};
    let (Ok(at), Ok(size), Ok(scale), Ok(hwnd)) = (
        main.outer_position(),
        main.outer_size(),
        main.scale_factor(),
        main.hwnd(),
    ) else {
        return false;
    };
    let point = POINT {
        x: at.x + (size.width / 2) as i32,
        y: at.y + size.height as i32 - (widget::BAR_FROM_BOTTOM * scale) as i32,
    };
    // SAFETY: both calls take plain values and return a window handle or null.
    let top = unsafe { GetAncestor(WindowFromPoint(point), GA_ROOT) };
    top == hwnd.0.cast()
}

#[cfg(not(windows))]
fn bar_in_view(_main: &tauri::WebviewWindow) -> bool {
    false
}

fn widget_corner(app: &AppHandle) -> Option<(f64, f64)> {
    work_area(app).map(|(work, scale)| widget::corner(work, scale))
}

/// The main screen without its taskbar, in physical pixels (x, y, width, height), and its scale.
fn work_area(app: &AppHandle) -> Option<((f64, f64, f64, f64), f64)> {
    let monitor = app.primary_monitor().ok()??;
    Some((work_of(&monitor), monitor.scale_factor()))
}

/// The part of a screen that no taskbar covers, in physical pixels: x, y, width, height.
fn work_of(monitor: &tauri::Monitor) -> (f64, f64, f64, f64) {
    let area = monitor.work_area();
    (
        f64::from(area.position.x),
        f64::from(area.position.y),
        f64::from(area.size.width),
        f64::from(area.size.height),
    )
}

/// The app's own pages only: the bundled assets, or the Vite dev server under `tauri dev`.
fn is_app_url(url: &Url, dev: bool) -> bool {
    match url.scheme() {
        "tauri" => url.host_str() == Some("localhost"),
        "http" | "https" if url.host_str() == Some("tauri.localhost") => url.port().is_none(),
        "http" if dev => Url::parse(DEV_URL).is_ok_and(|dev_url| dev_url.origin() == url.origin()),
        _ => false,
    }
}

fn on_status(app: &AppHandle, status: &Status) {
    if let Err(e) = app.emit_to(MAIN, "service-status", status) {
        log::warn!("could not tell the window about the service: {e}");
    }
    tray::update(app, matches!(status, Status::Running), None);
    let quitting = app
        .try_state::<Shell>()
        .is_some_and(|s| s.quitting.load(Ordering::SeqCst));
    let hidden = app
        .get_webview_window(MAIN)
        .is_some_and(|w| !w.is_visible().unwrap_or(true));
    if hidden && !quitting && matches!(status, Status::Failed { .. }) {
        notify(
            app,
            "The meeting notes service stopped",
            "Open the app to see why and to start it again.",
        );
    }
}

fn show_main(app: &AppHandle) {
    if let Some(window) = app.get_webview_window(MAIN) {
        let _ = window.unminimize();
        let _ = window.show();
        let _ = window.set_focus();
    }
}

fn hide_main(app: &AppHandle) {
    if let Some(window) = app.get_webview_window(MAIN)
        && let Err(e) = window.hide()
    {
        log::warn!("could not hide the window: {e}");
    }
}

/// A "please wait" screen in the window while quitting takes time; None removes it.
fn busy(app: &AppHandle, message: Option<&str>) {
    let _ = app.emit_to(MAIN, "shell-busy", message);
    tray::set_busy(app, message);
}

/// Closing the window hides it to the tray. Some Linux desktops show no tray icons: a hidden app
/// could then not be ended, so there closing means Quit.
fn close_main(app: &AppHandle) {
    #[cfg(target_os = "linux")]
    {
        let app = app.clone();
        thread::spawn(move || {
            if tray::desktop_shows_icons() {
                hide_to_tray(&app);
            } else {
                quit(&app);
            }
        });
    }
    #[cfg(not(target_os = "linux"))]
    hide_to_tray(app);
}

fn hide_to_tray(app: &AppHandle) {
    let Some(shell) = app.try_state::<Shell>() else {
        return;
    };
    let mut state = lifecycle::load_state(&shell.state_file);
    let action = lifecycle::on_close(state.told_about_tray);
    if action.hide {
        hide_main(app);
    }
    if action.tell_user {
        notify(
            app,
            "AfterWords is still running",
            "Recording and processing go on in the background. Use the tray icon to open the app or quit.",
        );
        state.told_about_tray = true;
        if let Err(e) = lifecycle::save_state(&shell.state_file, &state) {
            log::warn!("could not save the shell state: {e}");
        }
    }
}

fn notify(app: &AppHandle, title: &str, body: &str) {
    if let Err(e) = app.notification().builder().title(title).body(body).show() {
        log::warn!("notification failed: {e}");
    }
}

fn on_menu(app: &AppHandle, id: &str) {
    match id {
        tray::OPEN => show_main(app),
        tray::RECORD => {
            let app = app.clone();
            thread::spawn(move || toggle_recording(&app));
        }
        tray::QUIT => {
            let app = app.clone();
            thread::spawn(move || quit(&app));
        }
        _ => {}
    }
}

fn api(app: &AppHandle, timeout: Duration) -> Option<Api> {
    let shell = app.try_state::<Shell>()?;
    shell
        .service
        .connection()
        .map(|connection| Api::new(connection, timeout))
}

fn toggle_recording(app: &AppHandle) {
    let Some(shell) = app.try_state::<Shell>() else {
        return;
    };
    if shell.recording_busy.swap(true, Ordering::SeqCst) {
        return;
    }
    if let Some(api) = api(app, STOP_RECORDING_TIMEOUT) {
        let result = api.recording().and_then(|rec| {
            if rec.active {
                api.stop_recording()
            } else {
                api.start_recording()
            }
        });
        if let Err(e) = result {
            log::warn!("recording from the tray failed: {e}");
            notify(app, "Could not change the recording", &e);
        }
    }
    shell.recording_busy.store(false, Ordering::SeqCst);
}

fn watch_loop(app: AppHandle) {
    let mut prev: Option<(String, api::Snapshot)> = None;
    loop {
        thread::sleep(POLL);
        let Some(shell) = app.try_state::<Shell>() else {
            continue;
        };
        if shell.quitting.load(Ordering::SeqCst) {
            continue;
        }
        let Some(connection) = shell.service.connection() else {
            prev = None;
            shell.recording.store(false, Ordering::SeqCst);
            sync_widget(&app);
            sync_question(&app, None);
            continue;
        };
        let api = Api::new(connection.clone(), CHECK_TIMEOUT);
        let Ok(next) = api.state() else {
            tray::update(&app, true, None);
            continue;
        };
        tray::update(&app, true, Some(next.recording.active));
        shell
            .recording
            .store(next.recording.active, Ordering::SeqCst);
        sync_widget(&app);
        sync_question(&app, next.call_question.as_ref());
        if let Some((token, before)) = &prev
            && *token == connection.token
        {
            for change in watch::changes(before, &next) {
                let meeting = watch::meeting_of(&change).and_then(|id| api.meeting(id).ok());
                if let Some((title, body)) = watch::notice(&change, meeting.as_ref()) {
                    notify(&app, &title, &body);
                }
            }
        }
        prev = Some((connection.token, next));
    }
}

fn quit(app: &AppHandle) {
    let Some(shell) = app.try_state::<Shell>() else {
        return;
    };
    if shell.quitting.swap(true, Ordering::SeqCst) {
        return;
    }
    if try_quit(app, &shell) {
        log::info!("quitting");
        // Notes are saved and every question is answered: the window goes at once, and the service
        // stops behind it. The message is for a window opened again meanwhile.
        hide_main(app);
        busy(app, Some("Closing AfterWords…"));
        shell.service.stop(service::STOP_WAIT);
        app.exit(0);
    } else {
        log::info!("quit cancelled");
        busy(app, None);
        shell.quitting.store(false, Ordering::SeqCst);
    }
}

fn try_quit(app: &AppHandle, shell: &Shell) -> bool {
    // Record must not be pressed while the app closes. A cancelled quit brings the question back.
    sync_question(app, None);
    let flush = flush_notes(app, shell);
    log::info!("notes flush before quit: {flush:?}");
    let (state, backup) = match api(app, CHECK_TIMEOUT).map(|api| api.state()) {
        None => (Some((false, 0)), false),
        Some(Ok(s)) => (Some((s.recording.active, s.jobs.len())), s.backup),
        Some(Err(_)) => (None, false),
    };
    for confirm in lifecycle::quit_confirmations(flush, lifecycle::service_check(state), backup) {
        show_main(app);
        if !dialog::ask(app, lifecycle::question(confirm)) {
            return false;
        }
        if confirm == Confirm::StopRecording && !stop_recording(app) {
            return false;
        }
    }
    true
}

/// False when it could not be finished and the person wants to stay.
fn stop_recording(app: &AppHandle) -> bool {
    let Some(api) = api(app, STOP_RECORDING_TIMEOUT) else {
        return true;
    };
    busy(app, Some("Stopping the recording…"));
    match api.stop_recording() {
        Ok(()) => true,
        Err(e) => {
            log::warn!("the recording could not be finished before quitting");
            let now = self::api(app, CHECK_TIMEOUT).and_then(|api| api.recording().ok());
            // It can have ended by itself while the question was open, such as after a long silence.
            if now.as_ref().is_some_and(|recording| !recording.active) {
                return true;
            }
            let stopped = now.is_some_and(|recording| recording.state == "stopped");
            busy(app, None);
            dialog::ask(app, &lifecycle::not_finished(stopped, &e))
        }
    }
}

/// Asks the page to save typed notes (`window.meetingNotes.flushNotes()`) and waits for its answer.
fn flush_notes(app: &AppHandle, shell: &Shell) -> Flush {
    let id = shell.flush_seq.fetch_add(1, Ordering::SeqCst) + 1;
    let (tx, rx) = mpsc::channel();
    *shell.flush_reply.lock().unwrap_or_else(|p| p.into_inner()) = Some((id, tx));
    if app.emit_to(MAIN, "flush-notes", id).is_err() {
        return Flush::NoAnswer;
    }
    let outcome = match rx.recv_timeout(FLUSH_WAIT) {
        Ok(true) => Flush::Saved,
        Ok(false) => Flush::Failed,
        Err(_) => Flush::NoAnswer,
    };
    shell
        .flush_reply
        .lock()
        .unwrap_or_else(|p| p.into_inner())
        .take();
    outcome
}

#[cfg(test)]
mod tests {
    use super::*;

    fn url(s: &str) -> Url {
        Url::parse(s).unwrap()
    }

    #[test]
    fn allows_only_the_app_pages() {
        assert!(is_app_url(&url("http://tauri.localhost/index.html"), false));
        assert!(is_app_url(
            &url("https://tauri.localhost/#/meetings/3"),
            false
        ));
        assert!(is_app_url(&url("tauri://localhost/"), false));
        assert!(!is_app_url(&url("https://example.com/"), false));
        assert!(!is_app_url(
            &url("http://tauri.localhost.example.com/"),
            false
        ));
        assert!(!is_app_url(&url("http://tauri.localhost:8080/"), false));
        assert!(!is_app_url(&url("http://127.0.0.1:47615/meetings"), false));
        assert!(!is_app_url(&url("file:///C:/Windows/"), false));
    }

    #[test]
    fn drops_the_page_cache_and_keeps_the_settings_beside_it() {
        let dir = std::env::temp_dir().join(format!("afterwords-cache-{}", std::process::id()));
        let caches = [
            "EBWebView/Default/Cache/Cache_Data",
            "WebKitCache/Version 17",
        ];
        let settings = dir.join("EBWebView/Default/Local Storage");
        fs::create_dir_all(&settings).unwrap();
        for cache in caches {
            fs::create_dir_all(dir.join(cache)).unwrap();
            fs::write(dir.join(cache).join("f_000001"), "an answer").unwrap();
        }
        let typed = ["Web Data", "History", "Favicons"]
            .map(|file| dir.join("EBWebView/Default").join(file));
        for file in &typed {
            fs::write(file, "a title").unwrap();
        }
        drop_page_cache(&dir);
        drop_page_cache(&dir); // nothing there
        assert!(typed.iter().all(|file| !file.exists()));
        assert!(caches.iter().all(|cache| !dir.join(cache).exists()));
        assert!(settings.exists());
        fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn allows_the_dev_server_in_dev_only() {
        assert!(is_app_url(&url("http://127.0.0.1:5173/"), true));
        assert!(!is_app_url(&url("http://127.0.0.1:5173/"), false));
        assert!(!is_app_url(&url("http://127.0.0.1:5174/"), true));
    }

    /// Without a line in build.rs and in a capability, a command only answers that it is not allowed, and only in
    /// the real app.
    #[test]
    fn every_command_is_allowed_in_a_window() {
        let handler = include_str!("lib.rs")
            .split_once("generate_handler![")
            .and_then(|(_, rest)| rest.split_once(']'))
            .map(|(names, _)| names)
            .unwrap();
        let build = include_str!("../build.rs");
        let windows = concat!(
            include_str!("../capabilities/default.json"),
            include_str!("../capabilities/question.json"),
            include_str!("../capabilities/widget.json")
        );
        let names: Vec<_> = handler
            .split(',')
            .map(str::trim)
            .filter(|n| !n.is_empty())
            .collect();
        assert!(names.contains(&"test_versions"), "{names:?}");
        for name in names {
            assert!(build.contains(&format!("\"{name}\"")), "{name} in build.rs");
            let grant = format!("\"allow-{}\"", name.replace('_', "-"));
            assert!(windows.contains(&grant), "{grant} in a capability");
        }
    }
}

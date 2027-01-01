//! The recorder as the interface sees it. The sound comes from the phone's own code: Swift in `ios/`
//! through `ffi`, Kotlin in `android/` through `android.rs`. `recorder-core` writes it.

#[cfg(target_os = "android")]
mod android;
mod commands;
#[cfg(not(target_os = "android"))]
mod ffi;
/// The list of the PC app, so that the two can't drift apart.
#[path = "../../../ui/src-tauri/src/known_pages.rs"]
mod known_pages;
mod native;
pub mod work;

use std::sync::{Arc, OnceLock};

use recorder_core::{End, Engine, Log, Notice, Push};
use tauri::plugin::{Builder, TauriPlugin};
use tauri::{Manager, Wry};

/// The phone's code calls in from its own threads, without the app at hand, so the engine is reachable from anywhere.
static ENGINE: OnceLock<Engine> = OnceLock::new();

/// Set before the interface can call a command.
fn engine() -> &'static Engine {
    ENGINE.get().expect("the recorder was not set up")
}

/// The same numbers as `Notice` in `ios/Sources/Core.swift` and `android/.../Core.kt`.
fn code(push: Push) -> i32 {
    match push {
        Push::Taken => 0,
        Push::Tell(Notice::MicSilent) => 1,
        Push::Tell(Notice::LowDisk) => 2,
        Push::Tell(Notice::Ended(End::DiskFull)) => 3,
        Push::Tell(Notice::Ended(End::TimeLimit)) => 4,
        Push::Tell(Notice::Ended(_)) => 5,
        Push::NotRecording => 6,
    }
}

pub fn init() -> TauriPlugin<Wry> {
    Builder::new("recorder")
        .invoke_handler(tauri::generate_handler![
            commands::status,
            commands::prepare,
            commands::start,
            commands::resume,
            commands::stop,
            commands::list,
            commands::remove,
            commands::share,
            commands::share_log,
            commands::play,
            commands::stop_playing,
            commands::player,
            commands::open_settings,
            commands::open_page,
            commands::room_below,
        ])
        .setup(|app, api| {
            let data = app.path().app_data_dir()?;
            std::fs::create_dir_all(&data)?;
            let log = Arc::new(Log::new(data.join("recorder.txt")));
            log.line("the app opened");
            let engine = Engine::new(data.join("recordings"), log)?;
            ENGINE.set(engine).map_err(|_| "the recorder was set up twice")?;
            app.manage(native::Native::new(&api)?);
            Ok(())
        })
        .build()
}

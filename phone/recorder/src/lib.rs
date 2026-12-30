//! The recorder as the interface sees it. The sound comes from the phone's own code: Swift in `ios/`
//! through `ffi`, Kotlin in `android/` through `android.rs`. `recorder-core` writes it.

#[cfg(target_os = "android")]
mod android;
mod commands;
#[cfg(not(target_os = "android"))]
mod ffi;
mod native;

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
        ])
        .setup(|app, api| {
            let data = app.path().app_data_dir()?;
            std::fs::create_dir_all(&data)?;
            let log = Arc::new(Log::new(data.join("recorder.txt")));
            log.line("the app opened");
            let engine = Engine::new(data.join("recordings"), log)?;
            ENGINE.set(engine).map_err(|_| "the recorder was set up twice")?;
            app.manage(native::Native::new(&api)?);
            commands::forget_shared(app);
            #[cfg(feature = "selftest")]
            selftest(app);
            Ok(())
        })
        .build()
}

/// Starts to record without anyone pressing a button, for `scripts/simulator-test.sh` and `scripts/emulator-test.sh`.
#[cfg(feature = "selftest")]
fn selftest(app: &tauri::AppHandle) {
    // Android can't start an app with a variable, so there it records when nothing is recorded yet.
    let record = if cfg!(target_os = "android") {
        engine().list().is_ok_and(|all| all.is_empty())
    } else {
        std::env::var("AW_SELFTEST").as_deref() == Ok("record")
    };
    if record {
        let app = app.clone();
        std::thread::spawn(move || {
            // Until the first page is there, as for a person.
            std::thread::sleep(std::time::Duration::from_secs(2));
            if let Err(error) = commands::start(app.state::<native::Native>()) {
                engine().log().line(&format!("the test could not start: {error}"));
            }
        });
    }
}

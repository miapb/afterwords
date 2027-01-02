//! The recorder as the interface sees it. The sound comes from the phone's own code (`ios/`) through `ffi`,
//! and `recorder-core` writes it.

mod commands;
mod ffi;
mod native;

use std::sync::{Arc, OnceLock};

use recorder_core::{Engine, Log};
use tauri::plugin::{Builder, TauriPlugin};
use tauri::{Manager, Wry};

/// The phone's code calls in from its own threads, without the app at hand, so the engine is reachable from anywhere.
static ENGINE: OnceLock<Engine> = OnceLock::new();

/// Set before the interface can call a command.
fn engine() -> &'static Engine {
    ENGINE.get().expect("the recorder was not set up")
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
            #[cfg(feature = "selftest")]
            selftest(app);
            Ok(())
        })
        .build()
}

/// Starts to record without anyone pressing a button, for `scripts/simulator-test.sh`.
#[cfg(feature = "selftest")]
fn selftest(app: &tauri::AppHandle) {
    if std::env::var("AW_SELFTEST").as_deref() == Ok("record") {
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

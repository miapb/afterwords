//! Writes down on the phone what a recording says. A trial of issue 726: it also tells how long that took and
//! how much memory, because that decides whether the app can work without the PC.

mod commands;
mod engine;
mod model;

use std::sync::Mutex;

use tauri::plugin::{Builder, TauriPlugin};
use tauri::{Manager, Wry};

pub fn init() -> TauriPlugin<Wry> {
    Builder::new("speech")
        .invoke_handler(tauri::generate_handler![
            commands::state,
            commands::download,
            commands::write
        ])
        .setup(|app, _| {
            let data = app.path().app_data_dir()?;
            // An iPhone puts everything in its backup but the cache. It may empty that when it is full, and then
            // the model is fetched again. Android leaves all of the app out of the backup.
            let models = if cfg!(target_os = "ios") {
                app.path().app_cache_dir()?.join("models")
            } else {
                data.join("models")
            };
            std::fs::create_dir_all(&models)?;
            // Small enough to come with the app.
            std::fs::write(
                models.join(commands::VOICES),
                include_bytes!("../whisper.cpp/models/for-tests-silero-v6.2.0-ggml.bin"),
            )?;
            app.manage(commands::Trial {
                data,
                models,
                now: Mutex::default(),
            });
            Ok(())
        })
        .build()
}

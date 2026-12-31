//! Writes down on the phone what a recording says, by itself, one recording at a time. A trial of issue 726: it also
//! keeps how long that took and how much memory, because that decides whether the app can work without the PC.

mod commands;
mod engine;
mod model;
mod text;
mod worker;

use tauri::plugin::{Builder, TauriPlugin};
use tauri::{Manager, Wry};

/// Comes after the recorder's plugin, which it asks for the recordings.
pub fn init() -> TauriPlugin<Wry> {
    Builder::new("speech")
        .invoke_handler(tauri::generate_handler![
            commands::state,
            commands::download,
            commands::transcript,
            commands::again
        ])
        .setup(|app, _| {
            // An iPhone puts everything in its backup but the cache. It may empty that when it is full, and then
            // the model is fetched again. Android leaves all of the app out of the backup.
            let models = if cfg!(target_os = "ios") {
                app.path().app_cache_dir()?.join("models")
            } else {
                app.path().app_data_dir()?.join("models")
            };
            std::fs::create_dir_all(&models)?;
            // Small enough to come with the app.
            std::fs::write(
                models.join(worker::VOICES),
                include_bytes!("../whisper.cpp/models/for-tests-silero-v6.2.0-ggml.bin"),
            )?;
            worker::Worker::start(app, models);
            Ok(())
        })
        .build()
}

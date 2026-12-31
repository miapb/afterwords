//! Fetches the speech model when the person asked for it. A download that was cut off, also by an iPhone that closed
//! the app, goes on when the app is opened.

use std::path::Path;
use std::sync::{Mutex, MutexGuard, PoisonError};
use std::thread;

use serde::Serialize;
use speech::model;
use tauri::AppHandle;
use tauri_plugin_recorder::work::{self, Kind};

pub struct Download(Mutex<Now>);

struct Now {
    running: bool,
    /// It was cut off and goes on by itself.
    again: bool,
    part: f64,
    error: Option<&'static str>,
}

/// As the service's own `DownloadState`.
#[derive(Serialize)]
pub struct State {
    running: bool,
    progress: Option<f64>,
    error: Option<&'static str>,
}

impl Download {
    pub const fn new() -> Self {
        Self(Mutex::new(Now { running: false, again: false, part: 0.0, error: None }))
    }

    fn now(&self) -> MutexGuard<'_, Now> {
        self.0.lock().unwrap_or_else(PoisonError::into_inner)
    }

    pub fn state(&self) -> State {
        let now = self.now();
        let running = now.running || now.again;
        State { running, progress: running.then_some(now.part), error: now.error }
    }

    /// The app was opened, for the first time or again.
    pub fn go_on(&'static self, app: &AppHandle, models: &Path) {
        if self.now().again || (!model::is_here(models) && model::is_begun(models)) {
            self.start(app, models);
        }
    }

    pub fn start(&'static self, app: &AppHandle, models: &Path) {
        {
            let mut now = self.now();
            now.again = !work::is_open();
            now.error = None;
            if now.running || now.again {
                return;
            }
            now.running = true;
            now.part = 0.0;
        }
        let (app, models) = (app.clone(), models.to_owned());
        thread::spawn(move || {
            let closed = work::times_closed();
            work::begins(&app, Kind::Download);
            let result = model::fetch(&models, |bytes| {
                let part = bytes as f64 / model::BYTES as f64;
                self.now().part = part;
                work::progress(Kind::Download, part);
            });
            work::finished(&app);
            let how = result.as_ref().err().map_or("done", String::as_str);
            work::recordings().log().line(&format!("speech model: {how}"));
            // Closing the app cuts it off. That is no fault.
            let cut_off = result.is_err() && work::times_closed() != closed;
            {
                let mut now = self.now();
                now.running = false;
                now.again = cut_off;
                now.error = result.err().filter(|_| !cut_off).map(|word| sentence(&word));
            }
            if cut_off && work::is_open() {
                self.go_on(&app, &models);
            }
            crate::look();
        });
    }
}

fn sentence(word: &str) -> &'static str {
    match word {
        "no-network" => "The download stopped. Check the connection and try again. It goes on where it was.",
        "disk-full" => "There is not enough room on the phone. Free about 600 MB and try again.",
        "model-damaged" => "The speech model arrived damaged. Try again.",
        _ => "The speech model could not be saved. Try again.",
    }
}

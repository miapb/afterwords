//! AfterWords' own service, the one of the PC app, inside the phone app. It is written in Python. The interface asks it
//! through the command `request`, so there is no port that another app could reach.

mod commands;
mod download;
mod keys;
mod native;
mod python;

use std::path::{Path, PathBuf};
use std::sync::{Condvar, Mutex, MutexGuard, PoisonError};
use std::thread;

use tauri::plugin::{Builder, TauriPlugin};
use tauri::{AppHandle, Manager, Wry};
use tauri_plugin_recorder::work;

use download::Download;
use python::Places;

/// Python goes deep into the service's models when it starts.
const STACK: usize = 16 << 20;

static DOWNLOAD: Download = Download::new();
/// None until the service has started, then whether it did.
static STARTED: (Mutex<Option<bool>>, Condvar) = (Mutex::new(None), Condvar::new());
static LOOK: (Mutex<bool>, Condvar) = (Mutex::new(false), Condvar::new());

fn lock<T>(what: &Mutex<T>) -> MutexGuard<'_, T> {
    what.lock().unwrap_or_else(PoisonError::into_inner)
}

/// Something changed, so the service looks again whether there is work. Never waits: an iPhone gives an app that is
/// closed no time.
fn look() {
    *lock(&LOOK.0) = true;
    LOOK.1.notify_all();
}

extern "C" fn stops() -> bool {
    !work::may_write()
}

/// Waits until the service has started. False when it could not.
fn started() -> bool {
    let started = STARTED.1.wait_while(lock(&STARTED.0), |started| started.is_none());
    started.unwrap_or_else(PoisonError::into_inner).unwrap_or(false)
}

/// Comes after the recorder's plugin, which it asks for the recordings.
pub fn init() -> TauriPlugin<Wry> {
    Builder::new("service")
        .invoke_handler(tauri::generate_handler![commands::request])
        .setup(|app, _| {
            // An iPhone puts everything in its backup but the cache. It may empty that when it is full, and then
            // the model is fetched again. Android leaves all of the app out of the backup.
            let models = if cfg!(target_os = "ios") {
                app.path().app_cache_dir()?.join("models")
            } else {
                app.path().app_data_dir()?.join("models")
            };
            std::fs::create_dir_all(&models)?;
            let data = app.path().app_data_dir()?;
            speech::stop_when(stops);
            work::on_change(look);
            let app = app.clone();
            thread::Builder::new().name("python".into()).stack_size(STACK).spawn(move || run(&app, &data, &models))?;
            Ok(())
        })
        .build()
}

fn run(app: &AppHandle, data: &Path, models: &Path) {
    let log = work::recordings().log();
    let phone = native::Phone {
        app: app.clone(),
        models: models.to_owned(),
        keys: keys::Keys { folder: data.join("keys") },
        download: &DOWNLOAD,
    };
    let begun = std::time::Instant::now();
    let result = places(app, data)
        .map_err(|error| error.to_string())
        .and_then(|places| {
            let phone = |py: pyo3::Python<'_>| Ok(pyo3::Py::new(py, phone)?.into_any());
            python::start(&places, &data.join("service"), phone).map_err(|error| error.to_string())
        });
    match &result {
        Ok(()) => log.line(&format!("the service started in {} ms", begun.elapsed().as_millis())),
        Err(error) => log.line(&format!("the service did not start: {error}")),
    }
    #[cfg(feature = "selftest")]
    selftest(data);
    *lock(&STARTED.0) = Some(result.is_ok());
    STARTED.1.notify_all();
    if result.is_err() {
        return;
    }
    #[cfg(feature = "selftest")]
    record();
    loop {
        if work::is_open() {
            DOWNLOAD.go_on(app, models);
        }
        if let Err(error) = python::changed() {
            log.line(&format!("the service did not look: {error}"));
        }
        let changed = LOOK.1.wait_while(lock(&LOOK.0), |changed| !*changed);
        *changed.unwrap_or_else(PoisonError::into_inner) = false;
    }
}

/// What only a phone can show, for `scripts/simulator-test.sh` and `scripts/emulator-test.sh`: that the phone keeps a
/// key, and that its encryption reaches the internet.
#[cfg(feature = "selftest")]
fn selftest(data: &Path) {
    let log = work::recordings().log();
    let keys = keys::Keys { folder: data.join("keys") };
    let kept = keys.set("test", "invented").and_then(|()| keys.get("test"));
    let removed = keys.delete("test").and_then(|()| keys.get("test"));
    match (&kept, &removed) {
        (Ok(Some(key)), Ok(None)) if key == "invented" => log.line("the key was kept and removed"),
        _ => log.line(&format!("the key: {kept:?}, then {removed:?}")),
    }
    let wait = std::time::Duration::from_secs(20);
    match web::ask("GET", "https://github.com/robots.txt", &[], Vec::new(), wait) {
        Ok(answer) => log.line(&format!("a request over the internet: {}", answer.status)),
        Err(fault) => log.line(&format!("a request over the internet: {fault:?}")),
    }
}

/// Starts to record without anyone pressing a button.
#[cfg(feature = "selftest")]
fn record() {
    // Android can't start an app with a variable, so there it records when it has no meeting yet.
    let wanted = if cfg!(target_os = "android") {
        python::request("GET", "/meetings", Vec::new(), &[]).is_ok_and(|answer| answer.body == b"[]")
    } else {
        std::env::var("AW_SELFTEST").as_deref() == Ok("record")
    };
    if wanted {
        // Until the first page is there, as for a person.
        thread::sleep(std::time::Duration::from_secs(2));
        let answer = python::request("POST", "/recording/start", Vec::new(), &[]);
        let said = answer.map_or_else(|error| error.to_string(), |answer| answer.status.to_string());
        work::recordings().log().line(&format!("the test starts to record: {said}"));
    }
}

/// An iPhone has the files beside the app, see `src-tauri/ios-project.yml`.
#[cfg(target_os = "ios")]
fn places(app: &AppHandle, _data: &Path) -> Result<Places, Box<dyn std::error::Error>> {
    let _ = app;
    let program = std::env::current_exe()?;
    let home = program.parent().ok_or("the app has no folder")?.join("python");
    Ok(Places { app: home.join("app"), home })
}

/// Android has no folder with the app's files, so they come in one file and are unpacked once for each version.
#[cfg(target_os = "android")]
fn places(_app: &AppHandle, data: &Path) -> Result<Places, Box<dyn std::error::Error>> {
    const FILES: &[u8] = include_bytes!(concat!(env!("CARGO_MANIFEST_DIR"), "/../python/home.tar.gz"));
    const NAME: &str = include_str!(concat!(env!("CARGO_MANIFEST_DIR"), "/../python/home.txt"));
    let all = data.join("python");
    let home = all.join(NAME);
    if !home.is_dir() {
        // What an older version had, and what was cut off.
        let _ = std::fs::remove_dir_all(&all);
        let half = all.join("half");
        std::fs::create_dir_all(&half)?;
        tar::Archive::new(flate2::read::GzDecoder::new(FILES)).unpack(&half)?;
        std::fs::rename(&half, &home)?;
    }
    Ok(Places { app: home.join("app"), home })
}

#[cfg(not(mobile))]
fn places(_app: &AppHandle, _data: &Path) -> Result<Places, Box<dyn std::error::Error>> {
    Ok(on_this_computer())
}

#[cfg(not(mobile))]
fn on_this_computer() -> Places {
    let python = PathBuf::from(concat!(env!("CARGO_MANIFEST_DIR"), "/../python"));
    Places { home: include_str!("../../python/home.txt").into(), app: python.join("app") }
}

//! What the phone must know about work that is no recording: a transcript that is written, and its speech model that is
//! fetched. `speech/` does that work and calls this.

use std::sync::atomic::{AtomicBool, AtomicI32, AtomicU32, Ordering::SeqCst};
use std::sync::{Condvar, Mutex, OnceLock, PoisonError};

use recorder_core::{Engine, Meta, State};
use tauri::{AppHandle, Manager};

use crate::native::Native;
#[cfg(target_os = "android")]
pub use crate::android::{seal, unseal};
use crate::{commands, engine};

#[derive(Clone, Copy)]
pub enum Kind {
    Write = 1,
    Download = 2,
}

/// An iPhone that is locked or shows another app forbids work on its graphics chip. Android never says that it is closed.
static OPEN: AtomicBool = AtomicBool::new(true);
/// Goes up each time the app is closed.
static CLOSED: AtomicU32 = AtomicU32::new(0);
/// `Kind` times 1000 and the percentage, or 0.
static NOW: AtomicI32 = AtomicI32::new(0);
static CHANGED: OnceLock<fn()> = OnceLock::new();
static MODEL: Mutex<bool> = Mutex::new(false);
static MODEL_GONE: Condvar = Condvar::new();

/// The recordings.
pub fn recordings() -> &'static Engine {
    engine()
}

/// The error of these three is a fixed word, as in `recorder_core::Error`.
pub fn start(app: &AppHandle) -> Result<String, String> {
    commands::start(app.state::<Native>())
}

pub fn resume(app: &AppHandle) -> Result<(), String> {
    commands::resume(app.state::<Native>())
}

pub fn stop(app: &AppHandle) -> Result<Meta, String> {
    commands::stop(app.state::<Native>())
}

/// What Apple's model on this phone says about itself. An error where there is none.
pub fn model_state(app: &AppHandle) -> Result<serde_json::Value, String> {
    app.state::<Native>().call("modelState", ())
}

/// Asks Apple's model and waits for its answer.
pub fn ask_model(app: &AppHandle, instructions: &str, text: &str) -> Result<serde_json::Value, String> {
    app.state::<Native>().call("askModel", serde_json::json!({ "instructions": instructions, "text": text }))
}

/// Opens the phone's Share screen for a file of the service.
pub fn share(app: &AppHandle, file: &std::path::Path, name: &str) -> Result<(), String> {
    commands::share_as(app, &app.state::<Native>(), file, "service", name)
}

/// Calls `tell` when a recording starts or ends, and when an iPhone opens or closes the app.
pub fn on_change(tell: fn()) {
    let _ = CHANGED.set(tell);
    engine().on_change(tell);
}

pub fn is_open() -> bool {
    OPEN.load(SeqCst)
}

pub fn times_closed() -> u32 {
    CLOSED.load(SeqCst)
}

/// Whether the speech model may run. Not beside a recording: that needs the phone's memory and battery more.
pub fn may_write() -> bool {
    is_open() && engine().status().state == State::Idle
}

/// Whether the speech model is in memory.
pub fn model_is_loaded(loaded: bool) {
    *MODEL.lock().unwrap_or_else(PoisonError::into_inner) = loaded;
    MODEL_GONE.notify_all();
}

pub fn progress(kind: Kind, part: f64) {
    NOW.store(kind as i32 * 1000 + (part.clamp(0.0, 1.0) * 100.0) as i32, SeqCst);
}

/// Lets the phone stay awake for the work, until `finished`.
pub fn begins(app: &AppHandle, kind: Kind) {
    progress(kind, 0.0);
    awake(app, true);
}

pub fn finished(app: &AppHandle) {
    NOW.store(0, SeqCst);
    awake(app, false);
}

#[cfg_attr(not(target_os = "ios"), allow(unused_variables))]
fn awake(app: &AppHandle, on: bool) {
    #[cfg(target_os = "ios")]
    {
        #[derive(serde::Serialize)]
        struct Awake {
            on: bool,
        }
        let _ = app.state::<Native>().call::<()>("stayAwake", Awake { on });
    }
    // The service there asks `now` and ends by itself.
    #[cfg(target_os = "android")]
    if on {
        crate::android::start_work();
    }
}

#[cfg(target_os = "android")]
pub(crate) fn now() -> i32 {
    NOW.load(SeqCst)
}

/// The app was opened or closed. When it closes, this waits until the model has let the graphics chip go: iOS ends what
/// still runs there.
#[cfg_attr(target_os = "android", allow(dead_code))]
pub(crate) fn open(open: bool) {
    OPEN.store(open, SeqCst);
    if !open {
        CLOSED.fetch_add(1, SeqCst);
    }
    if let Some(tell) = CHANGED.get() {
        tell();
    }
    if !open {
        let loaded = MODEL.lock().unwrap_or_else(PoisonError::into_inner);
        // iOS ends an app that takes about five seconds here.
        let limit = std::time::Duration::from_secs(3);
        let _ = MODEL_GONE.wait_timeout_while(loaded, limit, |loaded| *loaded);
    }
}

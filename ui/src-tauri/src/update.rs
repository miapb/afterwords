//! Updates from GitHub releases with Tauri's updater: the release has a `latest.json` that names the
//! installer and its minisign signature, which is checked against the public key in tauri.conf.json
//! before anything runs.
//!
//! The page never gets the updater plugin itself, only these three commands. Installing goes the same
//! way as Quit in the tray menu (typed notes saved, a recording or queued work confirmed, the service
//! stopped cleanly) and only then starts the installer, which closes the app.

use std::sync::Mutex;
use std::time::Duration;

use serde::Serialize;
use tauri::{AppHandle, Emitter, Manager, State};
use tauri_plugin_updater::{Error, Update, UpdaterExt};

/// The first look waits until the app has settled; later looks come once a day.
pub const FIRST_CHECK_AFTER: Duration = Duration::from_secs(60);
pub const CHECK_EVERY: Duration = Duration::from_secs(24 * 60 * 60);
const CHECK_TIMEOUT: Duration = Duration::from_secs(30);
/// For the whole download: long enough for a slow line, short enough that a stalled one ends.
const DOWNLOAD_TIMEOUT: Duration = Duration::from_secs(30 * 60);
pub const EVENT: &str = "update-available";
pub const PROGRESS_EVENT: &str = "update-progress";

#[derive(Default)]
pub struct Updates {
    pending: Mutex<Option<Update>>,
    /// The version a notification was shown for, so a daily look does not repeat it.
    told: Mutex<Option<String>>,
}

#[derive(Clone, Debug, Serialize, PartialEq, Eq)]
#[serde(tag = "state", rename_all = "snake_case")]
pub enum UpdateInfo {
    UpToDate {
        current: String,
    },
    Available {
        current: String,
        version: String,
        notes: Option<String>,
    },
}

/// How far an update that the person asked for has come.
#[derive(Clone, Copy, Debug, Serialize, PartialEq, Eq)]
#[serde(tag = "state", rename_all = "snake_case")]
pub enum Progress {
    /// `percent` is null while GitHub has not said how big the file is.
    Downloading { percent: Option<u8> },
    /// Downloaded: notes are saved and questions asked before the app closes.
    Closing,
}

impl UpdateInfo {
    pub fn of(update: &Update) -> Self {
        UpdateInfo::Available {
            current: update.current_version.clone(),
            version: update.version.clone(),
            notes: update.body.clone().filter(|n| !n.trim().is_empty()),
        }
    }
}

/// Asks GitHub for the latest release. Err is a sentence for the person.
pub async fn check(app: &AppHandle) -> Result<UpdateInfo, String> {
    let current = app.package_info().version.to_string();
    let updater = app
        .updater_builder()
        .timeout(CHECK_TIMEOUT)
        .build()
        .map_err(|e| {
            log::warn!("updater not set up: {e}");
            "Updates are not set up in this build.".to_string()
        })?;
    let found = updater.check().await.map_err(|e| {
        log::warn!("update check failed: {e}");
        match e {
            // A release can come without the Linux app.
            Error::TargetNotFound(_) | Error::TargetsNotFound(_) => {
                "The newest version is not available for this system yet."
            }
            _ => "Could not reach GitHub to look for updates. Check the internet connection and try again.",
        }
        .to_string()
    })?;
    let updates = app.state::<Updates>();
    let info = match &found {
        Some(update) => UpdateInfo::of(update),
        None => UpdateInfo::UpToDate { current },
    };
    *lock(&updates.pending) = found;
    if let UpdateInfo::Available { version, .. } = &info {
        log::info!("update available: {version}");
    }
    Ok(info)
}

/// After a look in the background: tells the page, and once per version Windows.
pub fn announce(app: &AppHandle, info: &UpdateInfo, notify: impl Fn(&str, &str)) {
    let UpdateInfo::Available { version, .. } = info else {
        return;
    };
    let _ = app.emit(EVENT, info);
    let updates = app.state::<Updates>();
    let mut told = lock(&updates.told);
    if told.as_deref() != Some(version.as_str()) {
        notify(
            &format!("AfterWords {version} is ready"),
            "Open AfterWords and choose Restart and update when it suits you.",
        );
        *told = Some(version.clone());
    }
}

/// The update found by the last look, if any.
pub fn pending(updates: &State<'_, Updates>) -> Option<Update> {
    lock(&updates.pending).clone()
}

/// Tells the window how far the update has come; None when it was given up.
pub fn show_progress(app: &AppHandle, progress: Option<Progress>) {
    let _ = app.emit_to(crate::MAIN, PROGRESS_EVENT, progress);
}

/// Adds up the pieces of a download, and gives the percentage each time it has changed.
#[derive(Default)]
struct Counter {
    received: u64,
    shown: Option<u8>,
}

impl Counter {
    fn add(&mut self, piece: usize, total: Option<u64>) -> Option<u8> {
        self.received = self.received.saturating_add(piece as u64);
        let total = total.filter(|t| *t > 0)?;
        let percent = (u128::from(self.received) * 100 / u128::from(total)).min(100) as u8;
        (self.shown.replace(percent) != Some(percent)).then_some(percent)
    }
}

/// Downloads the update and checks its signature, and tells `progress` each new percentage. Err is a sentence
/// for the person.
pub async fn download(update: &Update, progress: impl Fn(u8)) -> Result<Vec<u8>, String> {
    let mut update = update.clone();
    // The check's timeout does not carry over to the download.
    update.timeout = Some(DOWNLOAD_TIMEOUT);
    let mut counter = Counter::default();
    let on_piece = |piece, total| {
        if let Some(percent) = counter.add(piece, total) {
            progress(percent);
        }
    };
    update.download(on_piece, || {}).await.map_err(|e| {
        log::warn!("update download failed: {e}");
        if refused(&e) {
            REFUSED.to_string()
        } else {
            "The update could not be downloaded. Check the internet connection and try again."
                .to_string()
        }
    })
}

const REFUSED: &str = "The update was refused because its signature does not match this app. Nothing was installed. Download the new version from GitHub instead.";

/// A signature that does not match the app's public key or the announced version.
fn refused(e: &Error) -> bool {
    matches!(
        e,
        Error::Minisign(_)
            | Error::Base64(_)
            | Error::SignatureUtf8(_)
            | Error::SignedVersionMismatch { .. }
            | Error::MissingSignedVersion
    )
}

/// Checks the signature and starts the installer; on Windows this ends the app. Err is a sentence.
pub fn install(update: &Update, bytes: &[u8]) -> Result<(), String> {
    update.install(bytes).map_err(|e| {
        log::error!("update not installed: {e}");
        if refused(&e) {
            REFUSED.to_string()
        } else {
            format!("The update could not be installed: {e}")
        }
    })
}

fn lock<T>(m: &Mutex<T>) -> std::sync::MutexGuard<'_, T> {
    m.lock().unwrap_or_else(|p| p.into_inner())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn info_is_tagged_for_the_page() {
        let info = UpdateInfo::Available {
            current: "0.1.1".into(),
            version: "0.1.2".into(),
            notes: None,
        };
        assert_eq!(
            serde_json::to_value(&info).unwrap(),
            serde_json::json!({"state": "available", "current": "0.1.1", "version": "0.1.2", "notes": null})
        );
        assert_eq!(
            serde_json::to_value(UpdateInfo::UpToDate {
                current: "0.1.1".into()
            })
            .unwrap(),
            serde_json::json!({"state": "up_to_date", "current": "0.1.1"})
        );
    }

    #[test]
    fn progress_is_tagged_for_the_page() {
        assert_eq!(
            serde_json::to_value(Progress::Downloading { percent: Some(42) }).unwrap(),
            serde_json::json!({"state": "downloading", "percent": 42})
        );
        assert_eq!(
            serde_json::to_value(Progress::Closing).unwrap(),
            serde_json::json!({"state": "closing"})
        );
    }

    #[test]
    fn a_download_gives_each_percentage_once() {
        let mut counter = Counter::default();
        let told: Vec<u8> = (0..1000)
            .filter_map(|_| counter.add(1, Some(1000)))
            .collect();
        assert_eq!(told, (0..=100).collect::<Vec<u8>>());
        // More than was promised, and a size that is not known.
        assert_eq!(counter.add(500, Some(1000)), None);
        assert_eq!(Counter::default().add(10, None), None);
        assert_eq!(Counter::default().add(10, Some(0)), None);
    }
}

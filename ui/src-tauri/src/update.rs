//! Updates from GitHub releases with Tauri's updater: the release has a `latest.json` that names the
//! installer and its minisign signature, which is checked against the public key in tauri.conf.json
//! before anything runs.
//!
//! Test versions are pre-releases with a `latest-test.json` instead. Only an app where the person chose "Also get
//! test versions" looks for them, beside its look for releases, and takes the higher of the two.
//!
//! The page never gets the updater plugin itself, only the commands in lib.rs. Installing goes the same
//! way as Quit in the tray menu (typed notes saved, a recording or queued work confirmed, the service
//! stopped cleanly) and only then starts the installer, which closes the app.

use std::sync::Mutex;
use std::time::Duration;

use semver::Version;
use serde::Serialize;
use tauri::{AppHandle, Emitter, Manager, State, Url};
use tauri_plugin_updater::{Error, Update, UpdaterExt};

/// The first look waits until the app has settled; later looks come once a day.
pub const FIRST_CHECK_AFTER: Duration = Duration::from_secs(60);
pub const CHECK_EVERY: Duration = Duration::from_secs(24 * 60 * 60);
const CHECK_TIMEOUT: Duration = Duration::from_secs(30);
/// For the whole download: long enough for a slow line, short enough that a stalled one ends.
const DOWNLOAD_TIMEOUT: Duration = Duration::from_secs(30 * 60);
pub const EVENT: &str = "update-available";
pub const PROGRESS_EVENT: &str = "update-progress";
const REPOSITORY: &str = "miapb/afterwords";
/// What names a test version's files and signatures. A release has a latest.json, which this must never be.
const TEST_FILE: &str = "latest-test.json";
/// What each release and test version starts with in GitHub's feed; its number in GitHub and its tag follow. The
/// feed and not the API, which answers an address 60 times an hour, and everyone in an office can share one.
const FEED_ENTRY: &str = "<id>tag:github.com,2008:Repository/";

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

/// Asks GitHub for the latest release, and for the newest test version when the person chose to get those.
/// Err is a sentence for the person.
pub async fn check(app: &AppHandle) -> Result<UpdateInfo, String> {
    let release = look(app, None, false).await.map_err(|e| {
        log::warn!("update check failed: {e}");
        match e {
            // A release can come without the Linux app.
            Error::TargetNotFound(_) | Error::TargetsNotFound(_) => {
                "The newest version is not available for this system yet."
            }
            Error::EmptyEndpoints => "Updates are not set up in this build.",
            _ => "Could not reach GitHub to look for updates. Check the internet connection and try again.",
        }
        .to_string()
    });
    let test = if crate::wants_test_versions(app) {
        look_for_test(app).await.map_err(|e| {
            log::warn!("check for test versions failed: {e}");
            "Could not reach GitHub to look for test versions. Check the internet connection and try again."
                .to_string()
        })
    } else {
        Ok(None)
    };
    let found = pick(release, test, |update: &Update| {
        Version::parse(&update.version).ok()
    })?
    // The choice may have been turned off meanwhile.
    .filter(|update| !is_test(&update.version) || crate::wants_test_versions(app));
    let updates = app.state::<Updates>();
    let info = match &found {
        Some(update) => UpdateInfo::of(update),
        None => UpdateInfo::UpToDate {
            current: app.package_info().version.to_string(),
        },
    };
    *lock(&updates.pending) = found;
    if let UpdateInfo::Available { version, .. } = &info {
        log::info!("update available: {version}");
    }
    Ok(info)
}

/// Asks one address, the one in tauri.conf.json unless `endpoint` is given, for a release or for a test version.
async fn look(app: &AppHandle, endpoint: Option<Url>, test: bool) -> Result<Option<Update>, Error> {
    let mut builder = app
        .updater_builder()
        .timeout(CHECK_TIMEOUT)
        .version_comparator(move |current, release| offered(&current, &release.version, test));
    if let Some(url) = endpoint {
        builder = builder.endpoints(vec![url])?;
    }
    builder.build()?.check().await
}

/// The newest test version that is higher than this app and that this system can install.
async fn look_for_test(app: &AppHandle) -> Result<Option<Update>, Error> {
    let client = reqwest::Client::builder()
        .timeout(CHECK_TIMEOUT)
        // GitHub answers no program without a name.
        .user_agent("AfterWords")
        .build()?;
    let feed = client
        .get(format!("https://github.com/{REPOSITORY}/releases.atom"))
        .send()
        .await?
        .error_for_status()?
        .text()
        .await?;
    if !feed.contains(FEED_ENTRY) {
        return Err(Error::ReleaseNotFound);
    }
    let current = &app.package_info().version;
    for version in test_versions(&feed)
        .iter()
        .filter(|v| offered(current, v, true))
    {
        let url =
            format!("https://github.com/{REPOSITORY}/releases/download/v{version}/{TEST_FILE}");
        match look(app, Some(url.parse()?), true).await {
            // One can come without the Linux app, or have been taken back. The one before it is then the newest.
            Err(
                e @ (Error::TargetNotFound(_) | Error::TargetsNotFound(_) | Error::ReleaseNotFound),
            ) => {
                log::warn!("test version {version} cannot be installed here: {e}");
            }
            found => return found,
        }
    }
    Ok(None)
}

/// The test versions in GitHub's feed, the highest first.
fn test_versions(feed: &str) -> Vec<Version> {
    let mut found: Vec<_> = feed
        .split(FEED_ENTRY)
        .skip(1)
        .filter_map(|entry| {
            let (id, _) = entry.split_once("</id>")?;
            let (_, tag) = id.split_once('/')?;
            Version::parse(tag.strip_prefix('v')?).ok()
        })
        .filter(|version| !version.pre.is_empty())
        .collect();
    found.sort_by(|a, b| b.cmp(a));
    found
}

/// Whether a look for a test version, or for a release, may offer this one to an app of version `current`.
fn offered(current: &Version, version: &Version, test: bool) -> bool {
    version.pre.is_empty() != test && version > current
}

/// Whether this is the number of a test version, such as 0.5.0-beta.1.
fn is_test(version: &str) -> bool {
    version.contains('-')
}

/// The higher of what the two looks found. One that failed only counts when the other found nothing.
fn pick<T>(
    release: Result<Option<T>, String>,
    test: Result<Option<T>, String>,
    version: impl Fn(&T) -> Option<Version>,
) -> Result<Option<T>, String> {
    match (release, test) {
        (Ok(Some(release)), Ok(Some(test))) => Ok(Some(if version(&test) > version(&release) {
            test
        } else {
            release
        })),
        (Ok(Some(found)), _) | (_, Ok(Some(found))) => Ok(Some(found)),
        (Err(e), _) | (_, Err(e)) => Err(e),
        (Ok(None), Ok(None)) => Ok(None),
    }
}

/// Forgets a test version that waits to be installed.
pub fn drop_test(updates: &State<'_, Updates>) {
    let mut pending = lock(&updates.pending);
    if pending.as_ref().is_some_and(|u| is_test(&u.version)) {
        *pending = None;
    }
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
            &if is_test(version) {
                format!("AfterWords test version {version} is ready")
            } else {
                format!("AfterWords {version} is ready")
            },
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

    fn version(text: &str) -> Version {
        Version::parse(text).unwrap()
    }

    #[test]
    fn a_release_look_never_offers_a_test_version() {
        let current = version("0.5.0");
        assert!(offered(&current, &version("0.5.1"), false));
        assert!(!offered(&current, &version("0.6.0-beta.1"), false));
        assert!(!offered(&current, &version("0.5.0"), false));
        assert!(offered(&current, &version("0.6.0-beta.1"), true));
        assert!(!offered(&current, &version("0.6.0"), true));
        assert!(!offered(&current, &version("0.5.0-beta.9"), true));
    }

    #[test]
    fn a_tester_gets_the_next_test_version_and_then_the_release() {
        let current = version("0.6.0-beta.9");
        assert!(offered(&current, &version("0.6.0-beta.10"), true));
        assert!(offered(&current, &version("0.6.0"), false));
        assert!(!offered(&current, &version("0.5.1"), false));
    }

    #[test]
    fn finds_the_test_versions_that_are_out() {
        let feed = |tags: &[&str]| {
            let entries = tags.iter().map(|tag| {
                format!(
                    "<entry>\n<id>tag:github.com,2008:Repository/1/{tag}</id>\n<title>x</title>\n\
                     <content type=\"html\">&lt;id&gt; v9.0.0-beta.1</content></entry>"
                )
            });
            format!(
                "<feed><id>tag:github.com,2008:https://github.com/miapb/afterwords/releases</id>{}</feed>",
                entries.collect::<String>()
            )
        };
        assert_eq!(
            test_versions(&feed(&[
                "v0.6.0-beta.9",
                "v0.6.0-beta.10",
                "nightly",
                "v0.9.0",
                "0.8.0-beta.1",
                "v0.5.0"
            ])),
            [version("0.6.0-beta.10"), version("0.6.0-beta.9")]
        );
        assert!(test_versions(&feed(&["v0.5.0"])).is_empty());
        assert!(!feed(&[]).contains(FEED_ENTRY));
    }

    #[test]
    fn picks_the_higher_and_forgives_one_failed_look() {
        let pick = |release, test| pick(release, test, |v: &&str| Version::parse(v).ok());
        let failed = |text: &str| Err(text.to_string());
        assert_eq!(
            pick(Ok(Some("0.6.0")), Ok(Some("0.6.0-beta.2"))),
            Ok(Some("0.6.0"))
        );
        assert_eq!(
            pick(Ok(Some("0.5.1")), Ok(Some("0.6.0-beta.2"))),
            Ok(Some("0.6.0-beta.2"))
        );
        assert_eq!(pick(Ok(Some("0.5.1")), failed("t")), Ok(Some("0.5.1")));
        assert_eq!(
            pick(failed("r"), Ok(Some("0.6.0-beta.2"))),
            Ok(Some("0.6.0-beta.2"))
        );
        assert_eq!(pick(Ok(None), failed("t")), failed("t"));
        assert_eq!(pick(failed("r"), Ok(None)), failed("r"));
        assert_eq!(pick(Ok(None), Ok(None)), Ok(None));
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

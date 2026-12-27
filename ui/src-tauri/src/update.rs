//! Updates from GitHub releases with Tauri's updater: the release has a `latest.json` that names the
//! installer and its minisign signature, which is checked against the public key in tauri.conf.json
//! before anything runs.
//!
//! Test versions are pre-releases with a `latest-test.json` instead. Only an app where the person chose "Also get
//! test versions" looks for them, beside its look for releases, and takes the higher of the two.
//!
//! The page never gets the updater plugin itself, only these three commands. Installing goes the same
//! way as Quit in the tray menu (typed notes saved, a recording or queued work confirmed, the service
//! stopped cleanly) and only then starts the installer, which closes the app.

use std::sync::Mutex;
use std::time::Duration;

use semver::Version;
use serde::{Deserialize, Serialize};
use tauri::{AppHandle, Emitter, Manager, State, Url};
use tauri_plugin_updater::{Error, Update, UpdaterExt};

/// The first look waits until the app has settled; later looks come once a day.
pub const FIRST_CHECK_AFTER: Duration = Duration::from_secs(60);
pub const CHECK_EVERY: Duration = Duration::from_secs(24 * 60 * 60);
const CHECK_TIMEOUT: Duration = Duration::from_secs(30);
/// For the whole download: long enough for a slow line, short enough that a stalled one ends.
const DOWNLOAD_TIMEOUT: Duration = Duration::from_secs(30 * 60);
pub const EVENT: &str = "update-available";
const REPOSITORY: &str = "miapb/afterwords";
/// What names a test version's files and signatures. A release has a latest.json, which this must never be.
const TEST_FILE: &str = "latest-test.json";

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

/// The newest test version, when it is higher than this app and there is one for this system.
async fn look_for_test(app: &AppHandle) -> Result<Option<Update>, Error> {
    let client = reqwest::Client::builder()
        .timeout(CHECK_TIMEOUT)
        // GitHub answers no program without a name.
        .user_agent("AfterWords")
        .build()?;
    let releases: Vec<Release> = client
        .get(format!(
            "https://api.github.com/repos/{REPOSITORY}/releases?per_page=30"
        ))
        .send()
        .await?
        .error_for_status()?
        .json()
        .await?;
    let Some(version) = newest_test(&releases)
        .filter(|version| offered(&app.package_info().version, version, true))
    else {
        return Ok(None);
    };
    let url = format!("https://github.com/{REPOSITORY}/releases/download/v{version}/{TEST_FILE}");
    match look(app, Some(url.parse()?), true).await {
        // A test version can come without the Linux app.
        Err(Error::TargetNotFound(_) | Error::TargetsNotFound(_)) => Ok(None),
        found => found,
    }
}

/// What the app needs from GitHub's list of releases.
#[derive(Deserialize)]
struct Release {
    tag_name: String,
    draft: bool,
    prerelease: bool,
    assets: Vec<Asset>,
}

#[derive(Deserialize)]
struct Asset {
    name: String,
}

fn newest_test(releases: &[Release]) -> Option<Version> {
    releases
        .iter()
        .filter(|r| r.prerelease && !r.draft && r.assets.iter().any(|a| a.name == TEST_FILE))
        .filter_map(|r| Version::parse(r.tag_name.strip_prefix('v')?).ok())
        .filter(|version| !version.pre.is_empty())
        .max()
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

/// Downloads the update and checks its signature. Err is a sentence for the person.
pub async fn download(update: &Update) -> Result<Vec<u8>, String> {
    let mut update = update.clone();
    // The check's timeout does not carry over to the download.
    update.timeout = Some(DOWNLOAD_TIMEOUT);
    update.download(|_, _| {}, || {}).await.map_err(|e| {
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
    fn finds_the_newest_test_version_that_is_out() {
        let list = r#"[
            {"tag_name": "v0.9.0-beta.1", "draft": true, "prerelease": true, "assets": [{"name": "latest-test.json"}]},
            {"tag_name": "v0.8.0-beta.1", "draft": false, "prerelease": false, "assets": [{"name": "latest-test.json"}]},
            {"tag_name": "v0.7.0-beta.1", "draft": false, "prerelease": true, "assets": [{"name": "latest.json"}]},
            {"tag_name": "v0.6.0-beta.9", "draft": false, "prerelease": true, "assets": [{"name": "latest-test.json"}]},
            {"tag_name": "v0.6.0-beta.10", "draft": false, "prerelease": true, "name": "x", "assets": [{"name": "a.exe"}, {"name": "latest-test.json"}]},
            {"tag_name": "v0.9.0", "draft": false, "prerelease": true, "assets": [{"name": "latest-test.json"}]},
            {"tag_name": "nightly", "draft": false, "prerelease": true, "assets": [{"name": "latest-test.json"}]},
            {"tag_name": "v0.5.0", "draft": false, "prerelease": false, "assets": [{"name": "latest.json"}]}
        ]"#;
        let releases: Vec<Release> = serde_json::from_str(list).unwrap();
        assert_eq!(newest_test(&releases), Some(version("0.6.0-beta.10")));
        assert_eq!(newest_test(&releases[..3]), None);
        assert_eq!(newest_test(&[]), None);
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
}

use std::fs;
use std::path::{Path, PathBuf};

use recorder_core::{Error, Meta, State as Recording, Status};
use serde::{Deserialize, Serialize};
use tauri::{AppHandle, Manager, State, command};

use crate::engine;
use crate::known_pages::known;
use crate::native::Native;

type Answer<T> = Result<T, String>;

fn word(error: Error) -> String {
    if let Error::File(_) = error {
        engine().log().line(&error.to_string());
    }
    error.code().to_owned()
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct Start<'a> {
    folder: &'a Path,
    /// A built-in beep in place of the microphone.
    beep: bool,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct Play {
    path: PathBuf,
    id: String,
    from_ms: u64,
}

#[derive(Serialize)]
struct Share {
    path: PathBuf,
}

#[derive(Serialize, Deserialize)]
pub struct Allowed {
    microphone: bool,
    notifications: bool,
}

#[derive(Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Player {
    /// Empty when nothing plays.
    id: Option<String>,
    position_ms: u64,
}

#[command]
pub fn status() -> Status {
    engine().status()
}

/// Asks for the microphone and for notifications, the first time.
#[command(async)]
pub fn prepare(native: State<'_, Native>) -> Answer<Allowed> {
    if cfg!(feature = "selftest") {
        return Ok(Allowed { microphone: true, notifications: true });
    }
    native.call("prepare", ())
}

#[command(async)]
pub fn start(native: State<'_, Native>) -> Answer<String> {
    let engine = engine();
    let id = engine.begin().map_err(word)?;
    let started = native.call::<()>("startRecording", Start { folder: engine.dir(), beep: cfg!(feature = "selftest") });
    if let Err(error) = started {
        // Nothing was recorded, so this removes the empty file.
        let _ = engine.stop();
        return Err(error);
    }
    Ok(id)
}

/// Tries to go on after a call or an alarm.
#[command(async)]
pub fn resume(native: State<'_, Native>) -> Answer<()> {
    native.call("resumeRecording", ())
}

#[command(async)]
pub fn stop(native: State<'_, Native>) -> Answer<Meta> {
    // The microphone first, so that its last sound is still written. A failure there must not keep the file open.
    let _ = native.call::<()>("stopRecording", ());
    engine().stop().map_err(word)
}

#[command(async)]
pub fn list() -> Answer<Vec<Meta>> {
    engine().list().map_err(word)
}

#[command(async)]
pub fn remove(app: AppHandle, native: State<'_, Native>, id: String) -> Answer<()> {
    let _ = native.call::<()>("stopPlaying", ());
    engine().remove(&id).map_err(word)?;
    // The copy that was shared, so that the recording is really gone.
    if let Some(folder) = share_folder(&app) {
        let _ = fs::remove_dir_all(folder.join(id));
    }
    Ok(())
}

/// Opens the phone's own Share screen. `name` is what the other app will call the file.
#[command(async)]
pub fn share(app: AppHandle, native: State<'_, Native>, id: String, name: String) -> Answer<()> {
    let file = engine().file(&id).map_err(word)?;
    share_as(&app, &native, &file, &id, &format!("{name}.wav"))
}

#[command(async)]
pub fn share_log(app: AppHandle, native: State<'_, Native>) -> Answer<()> {
    share_as(&app, &native, engine().log().path(), "log", "AfterWords log.txt")
}

pub(crate) fn share_as(app: &AppHandle, native: &Native, file: &Path, part: &str, name: &str) -> Answer<()> {
    let folder = share_folder(app).ok_or("phone")?;
    let path = named(file, &folder, part, name).map_err(|error| word(error.into()))?;
    native.call("share", Share { path })
}

/// The only folder that Android lets other apps read from, and only the file that is shared.
fn share_folder(app: &AppHandle) -> Option<PathBuf> {
    app.path().app_cache_dir().ok().map(|cache| cache.join("share"))
}

#[command(async)]
pub fn play(native: State<'_, Native>, id: String, from_ms: u64) -> Answer<()> {
    // Playing would end up in the recording.
    if engine().status().state != Recording::Idle {
        return Err(word(Error::AlreadyRecording));
    }
    let path = engine().file(&id).map_err(word)?;
    native.call("play", Play { path, id, from_ms })
}

#[command(async)]
pub fn stop_playing(native: State<'_, Native>) -> Answer<()> {
    native.call("stopPlaying", ())
}

#[command(async)]
pub fn player(native: State<'_, Native>) -> Answer<Player> {
    native.call("player", ())
}

/// The phone's settings for this app, where the microphone is switched on.
#[command(async)]
pub fn open_settings(native: State<'_, Native>) -> Answer<()> {
    native.call("openSettings", ())
}

#[derive(Serialize)]
struct Page {
    url: String,
}

/// Opens a page of a known service in the person's browser, such as where they get a key.
#[command(async)]
pub fn open_page(native: State<'_, Native>, url: String) -> Answer<()> {
    let page = known(&url).ok_or("not-known")?;
    native.call("openPage", Page { url: page.into() })
}

#[derive(Deserialize)]
pub struct Room {
    below: f64,
}

/// How much of the page lies under Android's own bar at the bottom, in the page's pixels. An Android page isn't told,
/// and an iPhone's page knows it by itself.
#[command(async)]
pub fn room_below(native: State<'_, Native>) -> Answer<f64> {
    if cfg!(target_os = "android") { native.call("roomBelow", ()).map(|room: Room| room.below) } else { Ok(0.0) }
}

/// The same file as `<folder>/<part>/<name>`, without copying it where the phone allows that. What was shared before is
/// removed.
fn named(file: &Path, folder: &Path, part: &str, name: &str) -> std::io::Result<PathBuf> {
    let (name, kind) = name.rsplit_once('.').unwrap_or((name, "wav"));
    let safe: String =
        name.chars().take(80).map(|c| if c.is_alphanumeric() || " -_".contains(c) { c } else { '.' }).collect();
    let safe = safe.trim_matches(['.', ' ']);
    if folder.exists() {
        fs::remove_dir_all(folder)?;
    }
    let folder = folder.join(part);
    fs::create_dir_all(&folder)?;
    let path = folder.join(format!("{}.{kind}", if safe.is_empty() { "Recording" } else { safe }));
    if fs::hard_link(file, &path).is_err() {
        fs::copy(file, &path)?;
    }
    Ok(path)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_shared_file_gets_a_safe_name() {
        let dir = tempfile::tempdir().unwrap();
        let file = dir.path().join("1.wav");
        fs::write(&file, "sound").unwrap();
        let share = dir.path().join("share");
        for (name, expected) in [
            ("AfterWords 30 Dec 2026 19:38", "AfterWords 30 Dec 2026 19.38.wav"),
            ("../../møte", "møte.wav"),
            ("..", "Recording.wav"),
        ] {
            let path = named(&file, &share, "1", &format!("{name}.wav")).unwrap();
            assert_eq!(path, share.join("1").join(expected));
            assert_eq!(fs::read(&path).unwrap(), b"sound");
            assert_eq!(fs::read_dir(share.join("1")).unwrap().count(), 1, "older names must be gone");
        }
        named(&file, &share, "log", "AfterWords log.txt").unwrap();
        assert!(share.join("log/AfterWords log.txt").exists());
        assert!(!share.join("1").exists());
        assert!(file.exists());
    }
}

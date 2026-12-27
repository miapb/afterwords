//! What closing the window and quitting do. The decisions are pure; lib.rs carries them out.

use std::path::Path;

use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Flush {
    Saved,
    Failed,
    /// The page did not answer in time (still loading, or hung).
    NoAnswer,
}

/// What the service is busy with, from its live state.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ServiceCheck {
    Idle,
    Processing,
    Recording,
    /// The service is running but did not answer in time.
    Unknown,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Confirm {
    UnsavedNotes,
    NotesUnknown,
    StopBackup,
    StopRecording,
    ProcessingContinues,
    StateUnknown,
}

/// The questions to ask before quitting, in order. Any "No" cancels the quit. "Yes" to the one about a recording
/// stops it at once, so that one is the last.
pub fn quit_confirmations(flush: Flush, service: ServiceCheck, backup: bool) -> Vec<Confirm> {
    let mut out = Vec::new();
    match flush {
        Flush::Saved => {}
        Flush::Failed => out.push(Confirm::UnsavedNotes),
        Flush::NoAnswer => out.push(Confirm::NotesUnknown),
    }
    if backup {
        out.push(Confirm::StopBackup);
    }
    match service {
        ServiceCheck::Idle => {}
        // The recording question already says the meeting is processed later.
        ServiceCheck::Recording => out.push(Confirm::StopRecording),
        ServiceCheck::Processing => out.push(Confirm::ProcessingContinues),
        ServiceCheck::Unknown => out.push(Confirm::StateUnknown),
    }
    out
}

pub fn question(confirm: Confirm) -> &'static str {
    match confirm {
        Confirm::UnsavedNotes => {
            "Some of your text could not be saved. If you quit now, the unsaved changes are lost.\n\nQuit anyway?"
        }
        Confirm::NotesUnknown => {
            "The window did not confirm that your text is saved. If you quit now, unsaved changes may be lost.\n\nQuit anyway?"
        }
        Confirm::StopBackup => {
            "A backup is being made. Quitting stops it, and nothing of this backup is kept. The backups you already have stay.\n\nStop the backup and quit?"
        }
        Confirm::StopRecording => {
            "A recording is running. Quitting stops it; what was recorded is kept and processed.\n\nStop the recording and quit?"
        }
        Confirm::ProcessingContinues => {
            "A meeting is still being processed. It continues next time you start the app.\n\nQuit anyway?"
        }
        Confirm::StateUnknown => {
            "Could not check whether AfterWords is busy. Quitting stops what it is doing. What was recorded is kept, and is processed next time you start the app; a stopped backup is not kept.\n\nQuit anyway?"
        }
    }
}

/// When "Yes" to stopping the recording did not work out, such as on a full disk. The next start finishes what a
/// recording left behind, so there is a normal way to quit all the same.
pub fn not_finished(stopped: bool, why: &str) -> String {
    let what = if stopped {
        "The recording has stopped, but could not be finished."
    } else {
        "The recording could not be finished."
    };
    // Only what the service says in a sentence: a status number helps nobody.
    let why = if why.ends_with('.') {
        format!(" {why}")
    } else {
        String::new()
    };
    format!(
        "{what}{why}\n\nWhat was recorded is kept, and AfterWords tries again the next time you start it.\n\nQuit anyway?"
    )
}

/// `state` is (recording active, number of queued or running jobs), or None when the service did not answer.
pub fn service_check(state: Option<(bool, usize)>) -> ServiceCheck {
    match state {
        None => ServiceCheck::Unknown,
        Some((true, _)) => ServiceCheck::Recording,
        Some((false, 0)) => ServiceCheck::Idle,
        Some((false, _)) => ServiceCheck::Processing,
    }
}

#[derive(Debug, PartialEq, Eq)]
pub struct CloseAction {
    pub hide: bool,
    pub tell_user: bool,
}

/// Closing the window only hides it, so recording and processing go on; the first time, say so.
pub fn on_close(already_told: bool) -> CloseAction {
    CloseAction {
        hide: true,
        tell_user: !already_told,
    }
}

#[derive(Debug, Default, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ShellState {
    #[serde(default)]
    pub told_about_tray: bool,
    /// "Get test versions" in Settings > Updates.
    #[serde(default)]
    pub test_versions: bool,
}

pub fn load_state(path: &Path) -> ShellState {
    std::fs::read_to_string(path)
        .ok()
        .and_then(|text| serde_json::from_str(&text).ok())
        .unwrap_or_default()
}

pub fn save_state(path: &Path, state: &ShellState) -> Result<(), String> {
    if let Some(dir) = path.parent() {
        std::fs::create_dir_all(dir).map_err(|e| e.to_string())?;
    }
    let text = serde_json::to_string_pretty(state).map_err(|e| e.to_string())?;
    std::fs::write(path, text).map_err(|e| e.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn quits_without_questions_when_all_is_saved_and_idle() {
        assert!(quit_confirmations(Flush::Saved, ServiceCheck::Idle, false).is_empty());
    }

    #[test]
    fn asks_about_notes_before_the_recording() {
        assert_eq!(
            quit_confirmations(Flush::Failed, ServiceCheck::Recording, false),
            vec![Confirm::UnsavedNotes, Confirm::StopRecording]
        );
        assert_eq!(
            quit_confirmations(Flush::NoAnswer, ServiceCheck::Unknown, false),
            vec![Confirm::NotesUnknown, Confirm::StateUnknown]
        );
    }

    #[test]
    fn an_active_recording_always_asks() {
        assert_eq!(
            quit_confirmations(Flush::Saved, ServiceCheck::Recording, false),
            vec![Confirm::StopRecording]
        );
    }

    #[test]
    fn asks_before_it_stops_a_backup_and_before_it_stops_a_recording() {
        assert_eq!(
            quit_confirmations(Flush::Saved, ServiceCheck::Idle, true),
            vec![Confirm::StopBackup]
        );
        assert_eq!(
            quit_confirmations(Flush::Failed, ServiceCheck::Recording, true),
            vec![
                Confirm::UnsavedNotes,
                Confirm::StopBackup,
                Confirm::StopRecording
            ]
        );
        assert!(question(Confirm::StopBackup).contains("nothing of this backup is kept"));
    }

    #[test]
    fn a_recording_that_cannot_be_finished_leaves_a_way_to_quit() {
        let full = "This could not be saved because the disk is full. Free up some space.";
        let question = not_finished(true, full);
        assert!(question.starts_with("The recording has stopped, but could not be finished. This"));
        assert!(question.contains(full));
        assert!(question.contains("What was recorded is kept"));
        assert!(question.ends_with("Quit anyway?"));
        let unknown = not_finished(false, "the service answered 500");
        assert!(unknown.starts_with("The recording could not be finished.\n"));
    }

    #[test]
    fn warns_that_processing_continues_next_time() {
        assert_eq!(
            quit_confirmations(Flush::Saved, ServiceCheck::Processing, false),
            vec![Confirm::ProcessingContinues]
        );
        assert_eq!(service_check(Some((false, 1))), ServiceCheck::Processing);
        assert_eq!(service_check(Some((true, 1))), ServiceCheck::Recording);
        assert_eq!(service_check(Some((false, 0))), ServiceCheck::Idle);
        assert_eq!(service_check(None), ServiceCheck::Unknown);
    }

    #[test]
    fn close_hides_and_tells_once() {
        assert_eq!(
            on_close(false),
            CloseAction {
                hide: true,
                tell_user: true
            }
        );
        assert_eq!(
            on_close(true),
            CloseAction {
                hide: true,
                tell_user: false
            }
        );
    }

    #[test]
    fn state_round_trips_and_tolerates_a_bad_file() {
        let dir = std::env::temp_dir().join(format!("mn-shell-test-{}", std::process::id()));
        let path = dir.join("shell-state.json");
        assert!(!load_state(&path).told_about_tray);
        save_state(
            &path,
            &ShellState {
                told_about_tray: true,
                test_versions: true,
            },
        )
        .unwrap();
        let state = load_state(&path);
        assert!(state.told_about_tray && state.test_versions);
        // As written by a version that did not have the choice.
        std::fs::write(&path, r#"{"toldAboutTray": true}"#).unwrap();
        let state = load_state(&path);
        assert!(state.told_about_tray && !state.test_versions);
        std::fs::write(&path, "garbage").unwrap();
        assert!(!load_state(&path).told_about_tray);
        let _ = std::fs::remove_dir_all(dir);
    }
}

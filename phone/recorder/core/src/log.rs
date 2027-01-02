use std::fs::{self, File, OpenOptions};
use std::io::Write;
use std::path::{Path, PathBuf};
use std::sync::Mutex;

use crate::system::unix_ms;

const MAX_BYTES: u64 = 512 * 1024;

/// What the recorder did and when, for finding faults. It never holds sound, names or the name of a recording.
pub struct Log {
    path: PathBuf,
    file: Mutex<Option<File>>,
}

impl Log {
    pub fn new(path: PathBuf) -> Self {
        Self { path, file: Mutex::new(None) }
    }

    pub fn path(&self) -> &Path {
        &self.path
    }

    /// Failing to write a line must never disturb a recording.
    pub fn line(&self, text: &str) {
        let mut file = self.file.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
        if file.as_ref().and_then(|file| file.metadata().ok()).is_some_and(|meta| meta.len() > MAX_BYTES) {
            *file = None;
            let _ = fs::rename(&self.path, self.path.with_extension("old.txt"));
        }
        if file.is_none() {
            *file = OpenOptions::new().create(true).append(true).open(&self.path).ok();
        }
        if let Some(file) = file.as_mut() {
            let _ = writeln!(file, "{} {}", utc(unix_ms()), text.replace(['\n', '\r'], " "));
        }
    }
}

/// `2026-12-30 18:38:05Z`, from milliseconds since 1970.
fn utc(ms: u64) -> String {
    let seconds = ms / 1000;
    let (hour, minute, second) = (seconds / 3600 % 24, seconds / 60 % 60, seconds % 60);
    // Days to a date, counting years from March so that a leap day comes last.
    let days = seconds / 86_400 + 719_468;
    let era = days / 146_097;
    let day_of_era = days % 146_097;
    let year_of_era = (day_of_era - day_of_era / 1460 + day_of_era / 36_524 - day_of_era / 146_096) / 365;
    let day_of_year = day_of_era - (365 * year_of_era + year_of_era / 4 - year_of_era / 100);
    let march_month = (5 * day_of_year + 2) / 153;
    let day = day_of_year - (153 * march_month + 2) / 5 + 1;
    let month = if march_month < 10 { march_month + 3 } else { march_month - 9 };
    let year = year_of_era + era * 400 + u64::from(month <= 2);
    format!("{year}-{month:02}-{day:02} {hour:02}:{minute:02}:{second:02}Z")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn writes_the_date() {
        assert_eq!(utc(0), "1970-01-01 00:00:00Z");
        assert_eq!(utc(1_709_164_800_000), "2024-02-29 00:00:00Z");
        assert_eq!(utc(1_798_655_885_000), "2026-12-30 18:38:05Z");
    }

    #[test]
    fn starts_over_when_it_is_long() {
        let dir = tempfile::tempdir().unwrap();
        let log = Log::new(dir.path().join("recorder.txt"));
        log.line(&"x".repeat(MAX_BYTES as usize));
        log.line("after\nthat");
        assert!(fs::read_to_string(log.path()).unwrap().ends_with("Z after that\n"));
        assert!(fs::metadata(log.path()).unwrap().len() < 100);
        assert!(dir.path().join("recorder.old.txt").exists());
    }
}

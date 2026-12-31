use std::fs::{self, File};
use std::io::{self, Write};
use std::path::{Path, PathBuf};

use serde::{Deserialize, Serialize};

use crate::RATE;

/// Gaps after this many are only counted in `lost_ms`, so that the file stays small.
const MAX_GAPS: usize = 1000;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "kebab-case")]
pub enum End {
    /// The person pressed Stop.
    Stopped,
    DiskFull,
    TimeLimit,
    /// The file could no longer be written.
    FileError,
    /// The app went away while it recorded.
    Closed,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "kebab-case")]
pub enum GapKind {
    /// Sound that should have been there.
    Lost,
    /// The phone took the microphone for a call, an alarm or another app.
    Paused,
}

/// A part filled with silence, so that everything after it stands at the right time.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Gap {
    pub at_ms: u64,
    pub ms: u64,
    pub kind: GapKind,
}

/// What is known about a recording besides its sound: `<id>.json`, next to `<id>.wav`.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Meta {
    pub version: u32,
    pub id: String,
    /// Milliseconds since 1970.
    pub started_at: u64,
    pub samples: u64,
    pub lost_ms: u64,
    /// How far the sound card's clock went from the phone's; not corrected. Positive: the sound is too short.
    pub drift_ms: i64,
    pub gaps: Vec<Gap>,
    /// Empty while it records, and after the app was closed in the middle.
    pub end: Option<End>,
}

impl Meta {
    pub fn new(id: String) -> Self {
        let started_at = started_at(&id).unwrap_or(0);
        Self { version: 1, id, started_at, samples: 0, lost_ms: 0, drift_ms: 0, gaps: Vec::new(), end: None }
    }

    pub fn duration_ms(&self) -> u64 {
        self.samples * 1000 / RATE
    }

    pub fn add_gap(&mut self, ms: u64, kind: GapKind) {
        if kind == GapKind::Lost {
            self.lost_ms += ms;
        }
        if self.gaps.len() < MAX_GAPS {
            self.gaps.push(Gap { at_ms: self.duration_ms(), ms, kind });
        }
    }

    pub fn load(dir: &Path, id: &str) -> Option<Self> {
        let meta: Self = serde_json::from_slice(&fs::read(json_path(dir, id)).ok()?).ok()?;
        (meta.id == id && meta.version == 1).then_some(meta)
    }

    /// Replaces the file in one go, so that it is never half-written.
    pub fn save(&self, dir: &Path) -> io::Result<()> {
        let path = json_path(dir, &self.id);
        let half = path.with_extension("json.new");
        let mut file = File::create(&half)?;
        file.write_all(&serde_json::to_vec(self)?)?;
        file.sync_all()?;
        fs::rename(half, path)
    }
}

pub fn wav_path(dir: &Path, id: &str) -> PathBuf {
    dir.join(format!("{id}.wav"))
}

pub fn json_path(dir: &Path, id: &str) -> PathBuf {
    dir.join(format!("{id}.json"))
}

/// What was said: written by `speech/`, and kept here so that it goes away with the recording.
pub fn text_path(dir: &Path, id: &str) -> PathBuf {
    dir.join(format!("{id}.text.json"))
}

/// The same while it is being saved.
pub fn half_text_path(dir: &Path, id: &str) -> PathBuf {
    dir.join(format!("{id}.text.json.new"))
}

/// The start time and a random part, so that the time is known even when the JSON file is gone.
pub fn new_id(started_at: u64) -> io::Result<String> {
    let mut random = [0; 4];
    getrandom::fill(&mut random).map_err(io::Error::other)?;
    Ok(format!("{started_at:013}-{:08x}", u32::from_le_bytes(random)))
}

/// Ids come back from the interface and become file names, so nothing else is let through.
pub fn valid_id(id: &str) -> bool {
    id.split_once('-').is_some_and(|(time, random)| {
        time.len() == 13
            && time.bytes().all(|byte| byte.is_ascii_digit())
            && random.len() == 8
            && random.bytes().all(|byte| matches!(byte, b'0'..=b'9' | b'a'..=b'f'))
    })
}

fn started_at(id: &str) -> Option<u64> {
    id.split_once('-')?.0.parse().ok()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn an_id_is_never_a_path() {
        let id = new_id(1_798_655_885_000).unwrap();
        assert!(valid_id(&id), "{id}");
        assert_eq!(Meta::new(id).started_at, 1_798_655_885_000);
        for bad in ["", "-", "../1798655885000-00000000", "1798655885000-0000000/", "1798655885000-0000000G", "1798655885000-00000000.wav"] {
            assert!(!valid_id(bad), "{bad}");
        }
    }
}

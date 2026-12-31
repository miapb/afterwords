//! What was said in a recording, in a file beside it. It is saved after each stretch, so that it goes on where it was.

use std::fs;
use std::io;
use std::path::Path;
use std::time::Instant;

use recorder_core::{half_text_path, text_path, wav_path};
use serde::{Deserialize, Serialize};

use crate::engine::{Fault, RATE};

/// After so many ends of the app in the same stretch, it is that stretch which ends the app.
const TRIES: u32 = 3;

#[derive(Clone, Default, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Text {
    pub lines: Vec<Line>,
    /// Where somebody talks, in samples. Empty before anyone looked.
    stretches: Option<Vec<(usize, usize)>>,
    /// The first stretch that is not written.
    next: usize,
    /// How often this stretch was begun.
    tries: u32,
    recording_s: f64,
    /// How much of it somebody talks in.
    speech_s: f64,
    took_s: f64,
    /// The most memory the app has had since it opened.
    memory_mb: u64,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Line {
    pub at_s: f64,
    pub text: String,
}

/// The models, or what stands for them in a test.
pub trait Hear {
    /// How many samples the recording has, and where somebody talks.
    fn find(&mut self) -> Result<(usize, Vec<(usize, usize)>), Fault>;
    fn write(&mut self, start: usize, end: usize) -> Result<Vec<(f32, String)>, Fault>;
}

impl Text {
    pub fn load(dir: &Path, id: &str) -> Option<Self> {
        serde_json::from_slice(&fs::read(text_path(dir, id)).ok()?).ok()
    }

    pub fn is_done(&self) -> bool {
        self.stretches
            .as_ref()
            .is_some_and(|all| self.next >= all.len())
    }

    /// Replaces the file in one go. A recording that was deleted meanwhile must not leave its words behind.
    fn save(&self, dir: &Path, id: &str) -> io::Result<()> {
        let path = text_path(dir, id);
        let half = half_text_path(dir, id);
        let saved =
            fs::write(&half, serde_json::to_vec(self)?).and_then(|()| fs::rename(&half, &path));
        if saved.is_err() {
            let _ = fs::remove_file(&half);
        }
        saved?;
        if !wav_path(dir, id).is_file() {
            fs::remove_file(path)?;
            return Err(io::ErrorKind::NotFound.into());
        }
        Ok(())
    }

    /// Begins again after the person asked for it: from the start when it was done, else where it was.
    pub fn again(dir: &Path, id: &str) -> io::Result<()> {
        match Self::load(dir, id) {
            Some(text) if !text.is_done() => Self { tries: 0, ..text }.save(dir, id),
            Some(_) => fs::remove_file(text_path(dir, id)),
            None => Ok(()),
        }
    }
}

/// Writes what is not written yet, until it is done or something stops it.
pub fn write(
    dir: &Path,
    id: &str,
    hear: &mut dyn Hear,
    memory_mb: fn() -> u64,
    tell: impl Fn(f64),
) -> Result<(), Fault> {
    let mut text = Text::load(dir, id).unwrap_or_default();
    if text.is_done() {
        return Ok(());
    }
    if text.tries >= TRIES {
        return Err(Fault::Run);
    }
    text.tries += 1;
    text.save(dir, id)?;
    let result = go_on(&mut text, dir, id, hear, memory_mb, tell);
    if result.is_err() {
        // The app did not end, so this stretch is not to blame.
        text.tries = 0;
        let _ = text.save(dir, id);
    }
    result
}

fn go_on(
    text: &mut Text,
    dir: &Path,
    id: &str,
    hear: &mut dyn Hear,
    memory_mb: fn() -> u64,
    tell: impl Fn(f64),
) -> Result<(), Fault> {
    let mut began = Instant::now();
    if text.stretches.is_none() {
        let (samples, found) = hear.find()?;
        let talk: usize = found.iter().map(|(start, end)| end - start).sum();
        text.recording_s = samples as f64 / RATE as f64;
        text.speech_s = talk as f64 / RATE as f64;
        text.stretches = Some(found);
        text.tries = 1;
    }
    let stretches = text.stretches.clone().unwrap_or_default();
    let samples = text.recording_s * RATE as f64;
    loop {
        let sample = stretches
            .get(text.next)
            .map_or(samples, |stretch| stretch.0 as f64);
        tell(sample / samples.max(1.0));
        text.took_s += began.elapsed().as_secs_f64();
        text.memory_mb = memory_mb();
        text.save(dir, id)?;
        began = Instant::now();
        let Some(&(start, end)) = stretches.get(text.next) else {
            return Ok(());
        };
        let from = start as f64 / RATE as f64;
        let said = hear.write(start, end)?;
        text.lines.extend(said.into_iter().map(|(at, text)| Line {
            at_s: from + f64::from(at),
            text,
        }));
        text.next += 1;
        // Only now: a stretch that ends the app must be counted each time.
        text.tries = 1;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const ID: &str = "1798655885000-00000001";

    /// Three stretches of a second. Stops before the one that `stops_at` names.
    struct Says {
        stops_at: usize,
        looked: usize,
    }

    impl Hear for Says {
        fn find(&mut self) -> Result<(usize, Vec<(usize, usize)>), Fault> {
            self.looked += 1;
            Ok((
                3 * RATE,
                (0..3).map(|i| (i * RATE, (i + 1) * RATE)).collect(),
            ))
        }

        fn write(&mut self, start: usize, _: usize) -> Result<Vec<(f32, String)>, Fault> {
            if start / RATE == self.stops_at {
                return Err(Fault::Stopped);
            }
            Ok(vec![(0.5, format!("line {}", start / RATE))])
        }
    }

    fn folder() -> tempfile::TempDir {
        let dir = tempfile::tempdir().unwrap();
        fs::write(wav_path(dir.path(), ID), "sound").unwrap();
        dir
    }

    fn run(dir: &Path, stops_at: usize) -> (Result<(), Fault>, usize) {
        let mut says = Says {
            stops_at,
            looked: 0,
        };
        (write(dir, ID, &mut says, || 1, |_| {}), says.looked)
    }

    #[test]
    fn it_goes_on_where_it_was_stopped() {
        let dir = folder();
        assert_eq!(run(dir.path(), 1), (Err(Fault::Stopped), 1));
        let half = Text::load(dir.path(), ID).unwrap();
        assert!(!half.is_done());
        assert_eq!(half.lines.len(), 1);

        assert_eq!(run(dir.path(), 9), (Ok(()), 0));
        let whole = Text::load(dir.path(), ID).unwrap();
        assert!(whole.is_done());
        let said: Vec<_> = whole
            .lines
            .iter()
            .map(|line| (line.at_s, line.text.as_str()))
            .collect();
        assert_eq!(said, [(0.5, "line 0"), (1.5, "line 1"), (2.5, "line 2")]);
    }

    /// Says one line, then ends the app.
    struct Ends;

    impl Hear for Ends {
        fn find(&mut self) -> Result<(usize, Vec<(usize, usize)>), Fault> {
            Says {
                stops_at: 9,
                looked: 0,
            }
            .find()
        }

        fn write(&mut self, start: usize, end: usize) -> Result<Vec<(f32, String)>, Fault> {
            assert!(start / RATE < 1, "the app ends here");
            Says {
                stops_at: 9,
                looked: 0,
            }
            .write(start, end)
        }
    }

    #[test]
    fn a_stretch_that_ends_the_app_each_time_is_left_until_the_person_asks() {
        let dir = folder();
        for _ in 0..TRIES {
            let ended = std::panic::catch_unwind(|| write(dir.path(), ID, &mut Ends, || 1, |_| {}));
            assert!(ended.is_err());
        }
        assert_eq!(run(dir.path(), 9).0, Err(Fault::Run));
        assert_eq!(Text::load(dir.path(), ID).unwrap().lines.len(), 1);

        Text::again(dir.path(), ID).unwrap();
        assert_eq!(run(dir.path(), 9).0, Ok(()));
        assert_eq!(Text::load(dir.path(), ID).unwrap().lines.len(), 3);
    }

    #[test]
    fn being_stopped_often_is_no_fault() {
        let dir = folder();
        for _ in 0..5 {
            assert_eq!(run(dir.path(), 0).0, Err(Fault::Stopped));
        }
        assert_eq!(run(dir.path(), 9).0, Ok(()));
    }

    #[test]
    fn a_deleted_recording_leaves_no_words_behind() {
        let dir = folder();
        let text = Text::default();
        fs::remove_file(wav_path(dir.path(), ID)).unwrap();
        assert!(text.save(dir.path(), ID).is_err());
        assert_eq!(fs::read_dir(dir.path()).unwrap().count(), 0);
    }
}

//! whisper.cpp through `native/phone_speech.c`.

use std::ffi::{CStr, CString, c_char, c_int, c_void};
use std::fmt;
use std::fs::File;
use std::io::{self, Read, Seek, SeekFrom};
use std::path::Path;

pub const RATE: usize = 16_000;
/// One probability of speech for each.
const FRAME: usize = 512;
/// The model hears 30 seconds at a time.
const LONGEST: usize = 28 * RATE;
/// Quiet moments shorter than this stay inside a stretch.
const PAUSE_FRAMES: usize = RATE / FRAME;
const AROUND: usize = RATE * 2 / 5;
/// How much is looked at in one go, so that hours of sound never have to fit in memory. A whole number of frames.
const PIECE: usize = 9_375 * FRAME;

unsafe extern "C" {
    fn phone_quiet();
    fn phone_stop_when(asked: Option<extern "C" fn() -> bool>);
    fn phone_open(path: *const c_char, gpu: bool, heads: c_int) -> *mut c_void;
    fn phone_run(
        model: *mut c_void,
        sound: *const f32,
        samples: c_int,
        threads: c_int,
        language: *const c_char,
        words: *const c_char,
        on_pass: Option<extern "C" fn() -> bool>,
    ) -> c_int;
    fn phone_open_voices(path: *const c_char, threads: c_int) -> *mut c_void;
    fn whisper_free(model: *mut c_void);
    fn whisper_full_n_segments(model: *mut c_void) -> c_int;
    fn whisper_full_get_segment_t0(model: *mut c_void, segment: c_int) -> i64;
    fn whisper_full_get_segment_text(model: *mut c_void, segment: c_int) -> *const c_char;
    fn whisper_vad_detect_speech(voices: *mut c_void, sound: *const f32, samples: c_int) -> bool;
    fn whisper_vad_n_probs(voices: *mut c_void) -> c_int;
    fn whisper_vad_probs(voices: *mut c_void) -> *const f32;
    fn whisper_vad_free(voices: *mut c_void);
}

#[derive(Debug, PartialEq)]
pub enum Fault {
    Model,
    Voices,
    Run,
    File,
    /// It was asked to stop.
    Stopped,
}

impl From<io::Error> for Fault {
    fn from(_: io::Error) -> Self {
        Fault::File
    }
}

impl fmt::Display for Fault {
    fn fmt(&self, f: &mut fmt::Formatter) -> fmt::Result {
        f.write_str(match self {
            Fault::Model => "model",
            Fault::Voices => "voices",
            Fault::Run => "run",
            Fault::File => "file-error",
            Fault::Stopped => "stopped",
        })
    }
}

/// Every run of a model asks this between its steps, and ends when it says yes.
pub fn stop_when(asked: extern "C" fn() -> bool) {
    // SAFETY: a plain function, that stays.
    unsafe { phone_stop_when(Some(asked)) };
}

fn c_path(path: &Path) -> Option<CString> {
    CString::new(path.to_str()?).ok()
}

pub struct Model(*mut c_void);

impl Model {
    pub fn open(path: &Path) -> Result<Self, Fault> {
        let path = c_path(path).ok_or(Fault::Model)?;
        // SAFETY: the path lives through the call, and what comes back is checked and freed once, in `drop`.
        let model = unsafe {
            phone_quiet();
            phone_open(path.as_ptr(), true, 0)
        };
        if model.is_null() {
            Err(Fault::Model)
        } else {
            Ok(Self(model))
        }
    }

    /// The lines in the sound, each with where it begins, in seconds.
    pub fn write(
        &mut self,
        sound: &[f32],
        threads: usize,
        language: &str,
    ) -> Result<Vec<(f32, String)>, Fault> {
        let language = CString::new(language).map_err(|_| Fault::Run)?;
        let samples = c_int::try_from(sound.len()).map_err(|_| Fault::Run)?;
        // SAFETY: the sound and the language live through the call, and only this thread uses the model.
        let answer = unsafe {
            phone_run(
                self.0,
                sound.as_ptr(),
                samples,
                threads as c_int,
                language.as_ptr(),
                std::ptr::null(),
                None,
            )
        };
        if answer != 0 {
            return Err(Fault::Run);
        }
        // SAFETY: the texts belong to the model, stay until its next run and are copied here.
        let lines = unsafe {
            (0..whisper_full_n_segments(self.0))
                .map(|i| {
                    let text = CStr::from_ptr(whisper_full_get_segment_text(self.0, i));
                    (
                        whisper_full_get_segment_t0(self.0, i) as f32 / 100.0,
                        text.to_string_lossy().trim().to_owned(),
                    )
                })
                .filter(|(_, text)| !text.is_empty())
                .collect()
        };
        Ok(lines)
    }
}

impl Drop for Model {
    fn drop(&mut self) {
        // SAFETY: made by `phone_open` and not freed before.
        unsafe { whisper_free(self.0) };
    }
}

struct Voices(*mut c_void);

impl Voices {
    fn open(path: &Path) -> Result<Self, Fault> {
        let path = c_path(path).ok_or(Fault::Voices)?;
        // SAFETY: the path lives through the call, and what comes back is checked and freed once, in `drop`.
        let voices = unsafe {
            phone_quiet();
            // One thread: the pieces are so small that more only wait for each other, and on a busy phone for minutes.
            phone_open_voices(path.as_ptr(), 1)
        };
        if voices.is_null() {
            Err(Fault::Voices)
        } else {
            Ok(Self(voices))
        }
    }

    /// The chance that somebody talks, for each frame.
    fn chances(&mut self, sound: &[f32]) -> Result<Vec<f32>, Fault> {
        let samples = c_int::try_from(sound.len()).map_err(|_| Fault::Voices)?;
        // SAFETY: only this thread uses it, and the numbers are copied before its next run.
        unsafe {
            if !whisper_vad_detect_speech(self.0, sound.as_ptr(), samples) {
                return Err(Fault::Voices);
            }
            let count = whisper_vad_n_probs(self.0) as usize;
            Ok(std::slice::from_raw_parts(whisper_vad_probs(self.0), count).to_vec())
        }
    }
}

impl Drop for Voices {
    fn drop(&mut self) {
        // SAFETY: made by `phone_open_voices` and not freed before.
        unsafe { whisper_vad_free(self.0) };
    }
}

/// Where somebody talks, in samples, in stretches that the model hears in one go.
pub fn speech(
    voices: &Path,
    sound: &mut Sound,
    stop: impl Fn() -> bool,
) -> Result<Vec<(usize, usize)>, Fault> {
    let mut voices = Voices::open(voices)?;
    let mut chances = Vec::new();
    for start in (0..sound.samples).step_by(PIECE) {
        if stop() {
            return Err(Fault::Stopped);
        }
        let end = (start + PIECE).min(sound.samples);
        chances.extend(voices.chances(&sound.read(start, end)?)?);
    }
    Ok(stretches(&chances, sound.samples))
}

fn stretches(chances: &[f32], samples: usize) -> Vec<(usize, usize)> {
    let mut found: Vec<(usize, usize)> = Vec::new();
    for (i, _) in chances
        .iter()
        .enumerate()
        .filter(|(_, chance)| **chance >= 0.5)
    {
        match found.last_mut() {
            Some(last) if i - last.1 <= PAUSE_FRAMES => last.1 = i + 1,
            _ => found.push((i, i + 1)),
        }
    }
    let mut out: Vec<(usize, usize)> = Vec::new();
    for (first, end) in found {
        let mut start = (first * FRAME).saturating_sub(AROUND);
        let end = (end * FRAME + AROUND).min(samples);
        if let Some(last) = out.last_mut() {
            start = start.max(last.1);
            // Together in one go when they fit: the model takes as long for a word as for half a minute.
            if end - last.0 <= LONGEST {
                last.1 = end;
                continue;
            }
        }
        while end - start > LONGEST {
            out.push((start, start + LONGEST));
            start += LONGEST;
        }
        out.push((start, end));
    }
    out
}

/// A recording: 16-bit, one channel, after a header of 44 bytes.
pub struct Sound {
    file: File,
    pub samples: usize,
}

impl Sound {
    pub fn open(path: &Path) -> io::Result<Self> {
        let file = File::open(path)?;
        let samples = (file.metadata()?.len().saturating_sub(44) / 2) as usize;
        Ok(Self { file, samples })
    }

    pub fn read(&mut self, start: usize, end: usize) -> io::Result<Vec<f32>> {
        let mut bytes = vec![0; (end - start) * 2];
        self.file.seek(SeekFrom::Start(44 + 2 * start as u64))?;
        self.file.read_exact(&mut bytes)?;
        let samples = bytes.as_chunks().0.iter();
        Ok(samples
            .map(|&sample| f32::from(i16::from_le_bytes(sample)) / 32_768.0)
            .collect())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const VOICES: &str = concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/whisper.cpp/models/for-tests-silero-v6.2.0-ggml.bin"
    );
    const SECOND: usize = RATE / FRAME;

    fn talk(parts: &[(usize, bool)]) -> Vec<f32> {
        parts
            .iter()
            .flat_map(|&(seconds, on)| vec![if on { 0.9 } else { 0.1 }; seconds * SECOND])
            .collect()
    }

    #[test]
    fn silence_is_left_out() {
        assert_eq!(stretches(&talk(&[(60, false)]), 60 * RATE), []);
    }

    #[test]
    fn short_stretches_share_a_go_and_long_ones_are_cut() {
        let near = stretches(&talk(&[(5, true), (3, false), (5, true)]), 13 * RATE);
        assert_eq!(near.len(), 1);
        let long = stretches(&talk(&[(70, true)]), 70 * RATE);
        assert_eq!(long.len(), 3);
        assert!(long.iter().all(|(start, end)| end - start <= LONGEST));
        assert!(long.windows(2).all(|two| two[0].1 <= two[1].0));
    }

    #[test]
    fn a_model_that_is_not_there_is_a_fault() {
        assert_eq!(
            Model::open(Path::new("/nothing/here.bin")).err(),
            Some(Fault::Model)
        );
    }

    #[test]
    fn a_long_recording_is_looked_at_in_pieces() {
        let dir = tempfile::tempdir().unwrap();
        let path = dir.path().join("silence.wav");
        std::fs::write(&path, vec![0; 44 + 2 * (PIECE + RATE)]).unwrap();
        let mut sound = Sound::open(&path).unwrap();
        assert_eq!(sound.samples, PIECE + RATE);
        let voices = Path::new(VOICES);
        assert_eq!(speech(voices, &mut sound, || false), Ok(vec![]));
        assert_eq!(speech(voices, &mut sound, || true), Err(Fault::Stopped));
    }

    /// With PHONE_SPEECH_MODEL and PHONE_SPEECH_SOUND: a 16 kHz WAV in which somebody talks.
    #[test]
    fn a_real_model_writes_what_was_said() {
        let (Ok(model), Ok(sound)) = (
            std::env::var("PHONE_SPEECH_MODEL"),
            std::env::var("PHONE_SPEECH_SOUND"),
        ) else {
            return;
        };
        let mut sound = Sound::open(Path::new(&sound)).unwrap();
        let found = speech(Path::new(VOICES), &mut sound, || false).unwrap();
        assert!(!found.is_empty());
        let mut model = Model::open(Path::new(&model)).unwrap();
        for (start, end) in found {
            let lines = model
                .write(&sound.read(start, end).unwrap(), 4, "auto")
                .unwrap();
            println!("{lines:?}");
            assert!(!lines.is_empty());
        }
        extern "C" fn at_once() -> bool {
            true
        }
        stop_when(at_once);
        let some = sound.read(0, RATE).unwrap();
        assert_eq!(model.write(&some, 4, "auto"), Err(Fault::Run));
    }
}

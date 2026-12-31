//! whisper.cpp through `native/phone_speech.c`.

use std::ffi::{CStr, CString, c_char, c_int, c_void};
use std::fmt;
use std::path::Path;

pub const RATE: usize = 16_000;
/// One probability of speech for each.
const FRAME: usize = 512;
/// The model hears 30 seconds at a time.
const LONGEST: usize = 28 * RATE;
/// Quiet moments shorter than this stay inside a stretch.
const PAUSE_FRAMES: usize = RATE / FRAME;
const AROUND: usize = RATE * 2 / 5;

unsafe extern "C" {
    fn phone_quiet();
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
}

impl fmt::Display for Fault {
    fn fmt(&self, f: &mut fmt::Formatter) -> fmt::Result {
        f.write_str(match self {
            Fault::Model => "model",
            Fault::Voices => "voices",
            Fault::Run => "run",
        })
    }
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

/// Where somebody talks, in samples, in stretches that the model hears in one go.
pub fn speech(voices: &Path, sound: &[f32], threads: usize) -> Result<Vec<(usize, usize)>, Fault> {
    let path = c_path(voices).ok_or(Fault::Voices)?;
    let samples = c_int::try_from(sound.len()).map_err(|_| Fault::Voices)?;
    // SAFETY: opened, used and freed here; the numbers are copied before that.
    let chances = unsafe {
        phone_quiet();
        let voices = phone_open_voices(path.as_ptr(), threads as c_int);
        if voices.is_null() {
            return Err(Fault::Voices);
        }
        let heard = whisper_vad_detect_speech(voices, sound.as_ptr(), samples).then(|| {
            std::slice::from_raw_parts(
                whisper_vad_probs(voices),
                whisper_vad_n_probs(voices) as usize,
            )
            .to_vec()
        });
        whisper_vad_free(voices);
        heard.ok_or(Fault::Voices)?
    };
    Ok(stretches(&chances, sound.len()))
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

/// The samples of a recording: 16-bit, one channel, after a header of 44 bytes.
pub fn read(path: &Path) -> std::io::Result<Vec<f32>> {
    let bytes = std::fs::read(path)?;
    let sound = bytes.get(44..).unwrap_or_default();
    Ok(sound
        .as_chunks()
        .0
        .iter()
        .map(|&sample| f32::from(i16::from_le_bytes(sample)) / 32_768.0)
        .collect())
}

#[cfg(test)]
mod tests {
    use super::*;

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

    /// With PHONE_SPEECH_MODEL and PHONE_SPEECH_SOUND: a 16 kHz WAV in which somebody talks.
    #[test]
    fn a_real_model_writes_what_was_said() {
        let (Ok(model), Ok(sound)) = (
            std::env::var("PHONE_SPEECH_MODEL"),
            std::env::var("PHONE_SPEECH_SOUND"),
        ) else {
            return;
        };
        let sound = read(Path::new(&sound)).unwrap();
        let voices = concat!(
            env!("CARGO_MANIFEST_DIR"),
            "/whisper.cpp/models/for-tests-silero-v6.2.0-ggml.bin"
        );
        let found = speech(Path::new(voices), &sound, 4).unwrap();
        assert!(!found.is_empty());
        let mut model = Model::open(Path::new(&model)).unwrap();
        for (start, end) in found {
            let lines = model.write(&sound[start..end], 4, "auto").unwrap();
            println!("{lines:?}");
            assert!(!lines.is_empty());
        }
    }
}

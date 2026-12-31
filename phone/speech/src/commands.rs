use std::path::PathBuf;
use std::sync::{Mutex, MutexGuard, PoisonError};
use std::time::Instant;

use recorder_core::{valid_id, wav_path};
use serde::Serialize;
use tauri::{AppHandle, Manager, State, command};

use crate::engine::{Model, RATE, read, speech};
use crate::model;

pub const VOICES: &str = "voices.bin";
/// A phone has a few fast cores. With more threads those wait for the slow ones.
const THREADS: usize = 4;

pub struct Trial {
    pub data: PathBuf,
    pub now: Mutex<Now>,
}

#[derive(Clone, Default, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Now {
    /// Empty when nothing is going on.
    doing: Option<Doing>,
    /// From 0 to 1.
    progress: f64,
    error: Option<String>,
    written: Option<Written>,
}

#[derive(Clone, Copy, PartialEq, Serialize)]
#[serde(rename_all = "kebab-case")]
pub enum Doing {
    Download,
    Write,
}

#[derive(Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Written {
    id: String,
    lines: Vec<Line>,
    recording_s: f64,
    /// How much of it somebody talks in.
    speech_s: f64,
    load_s: f64,
    took_s: f64,
    /// The most memory the app has had since it opened.
    memory_mb: u64,
}

#[derive(Clone, Serialize)]
#[serde(rename_all = "camelCase")]
struct Line {
    at_s: f64,
    text: String,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Answer {
    model_here: bool,
    model_bytes: u64,
    #[serde(flatten)]
    now: Now,
}

impl Trial {
    fn now(&self) -> MutexGuard<'_, Now> {
        self.now.lock().unwrap_or_else(PoisonError::into_inner)
    }

    fn begin(&self, doing: Doing) -> Result<(), String> {
        let mut now = self.now();
        if now.doing.is_some() {
            return Err("busy".into());
        }
        *now = Now {
            doing: Some(doing),
            written: now.written.take(),
            ..Now::default()
        };
        Ok(())
    }

    fn end(&self, result: Result<Option<Written>, String>) {
        let mut now = self.now();
        now.doing = None;
        match result {
            Ok(Some(written)) => now.written = Some(written),
            Ok(None) => {}
            Err(error) => now.error = Some(error),
        }
    }
}

#[command]
pub fn state(trial: State<Trial>) -> Answer {
    let model_here = model::is_here(&trial.data.join("models"));
    Answer {
        model_here,
        model_bytes: model::BYTES,
        now: trial.now().clone(),
    }
}

/// Both go on by themselves. The interface asks `state` how far they are.
#[command]
pub fn download(app: AppHandle, trial: State<Trial>) -> Result<(), String> {
    trial.begin(Doing::Download)?;
    std::thread::spawn(move || {
        let trial = app.state::<Trial>();
        let folder = trial.data.join("models");
        let result = model::fetch(&folder, |bytes| {
            trial.now().progress = bytes as f64 / model::BYTES as f64
        });
        trial.end(result.map(|()| None));
    });
    Ok(())
}

#[command]
pub fn write(app: AppHandle, trial: State<Trial>, id: String) -> Result<(), String> {
    if !valid_id(&id) {
        return Err("unknown".into());
    }
    trial.begin(Doing::Write)?;
    std::thread::spawn(move || {
        let trial = app.state::<Trial>();
        trial.end(written(&trial, id).map(Some));
    });
    Ok(())
}

fn written(trial: &Trial, id: String) -> Result<Written, String> {
    let models = trial.data.join("models");
    let sound = read(&wav_path(&trial.data.join("recordings"), &id)).map_err(|_| "file-error")?;
    let began = Instant::now();
    let found = speech(&models.join(VOICES), &sound, THREADS).map_err(|fault| fault.to_string())?;
    let talk: usize = found.iter().map(|(start, end)| end - start).sum();

    let loading = Instant::now();
    let mut model = Model::open(&models.join(model::NAME)).map_err(|fault| fault.to_string())?;
    let load_s = loading.elapsed().as_secs_f64();

    let mut lines = Vec::new();
    for &(start, end) in &found {
        let said = model
            .write(&sound[start..end], THREADS, "auto")
            .map_err(|fault| fault.to_string())?;
        let from = start as f64 / RATE as f64;
        lines.extend(said.into_iter().map(|(at, text)| Line {
            at_s: from + f64::from(at),
            text,
        }));
        trial.now().progress = end as f64 / sound.len() as f64;
    }
    Ok(Written {
        id,
        lines,
        recording_s: sound.len() as f64 / RATE as f64,
        speech_s: talk as f64 / RATE as f64,
        load_s,
        took_s: began.elapsed().as_secs_f64(),
        memory_mb: memory_mb(),
    })
}

#[cfg(unix)]
fn memory_mb() -> u64 {
    // SAFETY: the system fills in the whole of it, and zeros are a valid start.
    let most = unsafe {
        let mut usage: libc::rusage = std::mem::zeroed();
        libc::getrusage(libc::RUSAGE_SELF, &mut usage);
        usage.ru_maxrss as u64
    };
    // Apple counts bytes, the others count KB.
    if cfg!(target_vendor = "apple") {
        most >> 20
    } else {
        most >> 10
    }
}

#[cfg(not(unix))]
fn memory_mb() -> u64 {
    0
}

//! Does one thing at a time, by itself: fetches the speech model when the person asked for it, then writes the
//! transcript of each recording that has none, the newest first. It waits while something is recorded, and on an iPhone
//! while the app is closed, because iOS lets no app use the graphics chip then.

use std::collections::{BTreeMap, BTreeSet};
use std::path::{Path, PathBuf};
use std::sync::{Condvar, Mutex, MutexGuard, PoisonError};
use std::thread;

use recorder_core::wav_path;
use tauri::{AppHandle, Manager};
use tauri_plugin_recorder::work::{self, Kind};

use crate::engine::{self, Fault, Model, Sound};
use crate::model;
use crate::text::{self, Hear, Text};

pub const VOICES: &str = "voices.bin";
/// A phone has a few fast cores. With more threads those wait for the slow ones.
const THREADS: usize = 4;

pub struct Worker {
    pub models: PathBuf,
    now: Mutex<Now>,
}

#[derive(Clone, Default)]
pub struct Now {
    pub doing: Option<Job>,
    /// From 0 to 1.
    pub progress: f64,
    /// The person asked for the speech model.
    wanted: bool,
    pub download_error: Option<String>,
    pub written: BTreeSet<String>,
    pub failed: BTreeMap<String, String>,
    /// The one that the person asked for goes before the others.
    first: Option<String>,
}

#[derive(Clone, Debug, PartialEq)]
pub enum Job {
    Download,
    Write(String),
}

/// Something changed, so look again whether there is work.
static LOOK: (Mutex<bool>, Condvar) = (Mutex::new(false), Condvar::new());

fn lock<T>(what: &Mutex<T>) -> MutexGuard<'_, T> {
    what.lock().unwrap_or_else(PoisonError::into_inner)
}

pub fn look() {
    *lock(&LOOK.0) = true;
    LOOK.1.notify_all();
}

fn wait() {
    let changed = LOOK.1.wait_while(lock(&LOOK.0), |changed| !*changed);
    *changed.unwrap_or_else(PoisonError::into_inner) = false;
}

extern "C" fn stops() -> bool {
    !work::may_write()
}

impl Worker {
    /// Starts the work. A download that was cut off goes on.
    pub fn start(app: &AppHandle, models: PathBuf) {
        let wanted = !model::is_here(&models) && model::is_begun(&models);
        app.manage(Self {
            models,
            now: Mutex::new(Now {
                wanted,
                ..Now::default()
            }),
        });
        engine::stop_when(stops);
        work::on_change(look);
        let app = app.clone();
        thread::spawn(move || {
            let worker = app.state::<Worker>();
            loop {
                if let Some(job) = worker.next() {
                    worker.run(&app, job);
                } else {
                    wait();
                }
            }
        });
    }

    pub fn now(&self) -> MutexGuard<'_, Now> {
        lock(&self.now)
    }

    pub fn model_is_here(&self) -> bool {
        cfg!(feature = "selftest") || model::is_here(&self.models)
    }

    pub fn download(&self) {
        let mut now = self.now();
        now.wanted = true;
        now.download_error = None;
        drop(now);
        look();
    }

    /// Writes it again, or tries again after a fault.
    pub fn again(&self, id: String) -> Result<(), Fault> {
        let mut now = self.now();
        if now.doing == Some(Job::Write(id.clone())) {
            return Ok(());
        }
        Text::again(work::recordings().dir(), &id)?;
        now.failed.remove(&id);
        now.written.remove(&id);
        now.first = Some(id);
        drop(now);
        look();
        Ok(())
    }

    fn next(&self) -> Option<Job> {
        if !self.model_is_here() {
            return (self.now().wanted && work::is_open()).then_some(Job::Download);
        }
        if !work::may_write() {
            return None;
        }
        // Newest first.
        let recordings = work::recordings();
        let all = recordings.list().ok()?;
        let mut ids: Vec<String> = all.into_iter().map(|recording| recording.id).collect();
        let (written, failed, first) = {
            let mut now = self.now();
            let first = now.first.take();
            (now.written.clone(), now.failed.clone(), first)
        };
        if let Some(first) = first.filter(|first| ids.contains(first)) {
            ids.insert(0, first);
        }
        let mut found = Vec::new();
        // Without the lock, because the interface asks for it all the time.
        let is_done =
            |id: &str| Text::load(recordings.dir(), id).is_some_and(|text| text.is_done());
        let next = ids.into_iter().find(|id| {
            if written.contains(id) || failed.contains_key(id) {
                return false;
            }
            let done = is_done(id);
            if done {
                found.push(id.clone());
            }
            !done
        });
        let mut now = self.now();
        // The person may just have asked for one of them again.
        found.retain(|id| now.first.as_ref() != Some(id));
        now.written.extend(found);
        next.map(Job::Write)
    }

    fn run(&self, app: &AppHandle, job: Job) {
        let kind = match job {
            Job::Download => Kind::Download,
            Job::Write(_) => Kind::Write,
        };
        let closed = work::times_closed();
        {
            let mut now = self.now();
            now.doing = Some(job.clone());
            now.progress = 0.0;
        }
        work::begins(app, kind);
        let tell = |part| {
            self.now().progress = part;
            work::progress(kind, part);
        };
        let result = match &job {
            Job::Download => model::fetch(&self.models, |bytes| {
                tell(bytes as f64 / model::BYTES as f64)
            }),
            Job::Write(id) => self.write(id, tell).map_err(|fault| fault.to_string()),
        };
        // Never the name of the recording or what was said.
        let how = result.as_ref().err().map_or("done", String::as_str);
        let what = match kind {
            Kind::Download => "speech model",
            Kind::Write => "transcript",
        };
        let log = work::recordings().log();
        log.line(&format!("{what}: {how}, {} MB of memory", memory_mb()));
        // Closing the app cuts both off. That is no fault: they go on when it is opened.
        let cut_off = work::times_closed() != closed;
        let mut now = self.now();
        now.doing = None;
        match (job, result) {
            (Job::Download, Ok(())) => now.wanted = false,
            (Job::Write(id), Ok(())) => {
                now.written.insert(id);
            }
            (_, Err(_)) if cut_off => {}
            (Job::Download, Err(word)) => {
                now.wanted = false;
                now.download_error = Some(word);
            }
            // A recording began, or this one was deleted.
            (Job::Write(id), Err(word)) => {
                let gone = !wav_path(work::recordings().dir(), &id).is_file();
                if word != Fault::Stopped.to_string() && !gone {
                    now.failed.insert(id, word);
                }
            }
        }
        drop(now);
        work::finished(app);
    }

    fn write(&self, id: &str, tell: impl Fn(f64)) -> Result<(), Fault> {
        let dir = work::recordings().dir();
        let mut hear = Models {
            folder: &self.models,
            sound: Sound::open(&wav_path(dir, id))?,
            model: None,
        };
        text::write(dir, id, &mut hear, memory_mb, tell)
    }
}

struct Models<'a> {
    folder: &'a Path,
    sound: Sound,
    /// Opened when somebody talks.
    model: Option<Loaded>,
}

struct Loaded(Option<Model>);

impl Drop for Loaded {
    fn drop(&mut self) {
        // First out of memory, then said.
        self.0 = None;
        work::model_is_loaded(false);
    }
}

impl Models<'_> {
    fn said(&mut self, sound: &[f32]) -> Result<Vec<(f32, String)>, Fault> {
        if self.model.is_none() {
            // Said before it is asked, so that an app that closes just now either is seen here or waits.
            work::model_is_loaded(true);
            let mut loaded = Loaded(None);
            if stops() {
                return Err(Fault::Stopped);
            }
            loaded.0 = Some(Model::open(&self.folder.join(model::NAME))?);
            // Opening takes a while.
            if stops() {
                return Err(Fault::Stopped);
            }
            self.model = Some(loaded);
        }
        let model = self.model.as_mut().and_then(|loaded| loaded.0.as_mut());
        model.ok_or(Fault::Model)?.write(sound, THREADS, "auto")
    }
}

impl Hear for Models<'_> {
    fn find(&mut self) -> Result<(usize, Vec<(usize, usize)>), Fault> {
        let found = engine::speech(&self.folder.join(VOICES), &mut self.sound, THREADS, || {
            stops()
        })?;
        Ok((self.sound.samples, found))
    }

    fn write(&mut self, start: usize, end: usize) -> Result<Vec<(f32, String)>, Fault> {
        if stops() {
            return Err(Fault::Stopped);
        }
        let sound = self.sound.read(start, end)?;
        // A run that is stopped answers with a fault of its own.
        self.said(&sound)
            .map_err(|fault| if stops() { Fault::Stopped } else { fault })
    }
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

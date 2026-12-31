use std::collections::VecDeque;
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::mpsc::{Receiver, Sender, channel};
use std::sync::{Arc, Mutex, MutexGuard, OnceLock, PoisonError};
use std::thread;

use serde::Serialize;

use crate::meta::{End, Meta, new_id, valid_id, wav_path};
use crate::take::{FreeBytes, Notice, Take};
use crate::{Error, Log, repair, system};

#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize)]
#[serde(rename_all = "kebab-case")]
pub enum State {
    #[default]
    Idle,
    Recording,
    Paused,
}

#[derive(Debug, Clone, Default, Serialize)]
pub struct Status {
    pub state: State,
    pub id: Option<String>,
    pub duration_ms: u64,
    /// From 0 to 1, for a moving bar.
    pub level: f32,
    pub lost_ms: u64,
    pub mic_silent: bool,
    pub low_disk: bool,
}

/// What the phone's own code learns when it hands over sound.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Push {
    Taken,
    Tell(Notice),
    /// Nothing records, so the microphone can be let go.
    NotRecording,
}

enum Message {
    Sound { samples: Vec<i16>, at: u64, duration: u64 },
    Pause { at: u64 },
    Stop,
}

#[derive(Default)]
struct Shared {
    status: Status,
    notices: VecDeque<Notice>,
    sender: Option<Sender<Message>>,
    result: Option<Receiver<Result<Meta, Error>>>,
}

/// Holds the one recording that can run. Its own thread writes the file, so a slow disk never holds up the sound.
pub struct Engine {
    dir: PathBuf,
    log: Arc<Log>,
    free_bytes: FreeBytes,
    shared: Arc<Mutex<Shared>>,
    /// Two at once would repair the same file.
    listing: Mutex<()>,
    changed: Arc<OnceLock<Box<dyn Fn() + Send + Sync>>>,
}

impl Engine {
    pub fn new(dir: PathBuf, log: Arc<Log>) -> Result<Self, Error> {
        Self::with_disk(dir, log, system::free_bytes)
    }

    fn with_disk(dir: PathBuf, log: Arc<Log>, free_bytes: FreeBytes) -> Result<Self, Error> {
        fs::create_dir_all(&dir)?;
        Ok(Self { dir, log, free_bytes, shared: Arc::default(), listing: Mutex::default(), changed: Arc::default() })
    }

    pub fn dir(&self) -> &Path {
        &self.dir
    }

    pub fn log(&self) -> &Arc<Log> {
        &self.log
    }

    pub fn status(&self) -> Status {
        lock(&self.shared).status.clone()
    }

    /// Calls `tell` after each start, and after each end, whatever ended it. Only the first `tell` counts.
    pub fn on_change(&self, tell: impl Fn() + Send + Sync + 'static) {
        let _ = self.changed.set(Box::new(tell));
    }

    pub fn begin(&self) -> Result<String, Error> {
        let mut shared = lock(&self.shared);
        if shared.status.id.is_some() {
            return Err(Error::AlreadyRecording);
        }
        let id = new_id(system::unix_ms())?;
        // `list` leaves this id alone from now on, so it must be set before the file exists.
        shared.status = Status { state: State::Recording, id: Some(id.clone()), ..Status::default() };
        shared.notices.clear();
        let take = match Take::start(&self.dir, id.clone(), self.free_bytes) {
            Ok(take) => take,
            Err(error) => {
                shared.status = Status::default();
                let _ = repair::remove(&self.dir, &id);
                self.log.line(&format!("could not start: {error}"));
                return Err(error.into());
            }
        };
        shared.status.low_disk = take.low_disk;
        if take.low_disk {
            shared.notices.push_back(Notice::LowDisk);
        }
        let (sender, receiver) = channel();
        let (done, result) = channel();
        shared.sender = Some(sender);
        shared.result = Some(result);
        self.log.line("started");
        drop(shared);
        let (state, log, dir, changed) = (self.shared.clone(), self.log.clone(), self.dir.clone(), self.changed.clone());
        let tell = move || {
            if let Some(changed) = changed.get() {
                changed();
            }
        };
        tell();
        thread::spawn(move || {
            let result = write(take, &dir, &receiver, &state, &log);
            {
                let mut shared = lock(&state);
                shared.sender = None;
                shared.status = Status::default();
            }
            // Last, so that whoever waits for it finds the recording in the list.
            let _ = done.send(result);
            tell();
        });
        Ok(id)
    }

    pub fn push(&self, samples: Vec<i16>, at: u64, duration: u64) -> Push {
        let mut shared = lock(&self.shared);
        if let Some(notice) = shared.notices.pop_front() {
            if let Some(sender) = &shared.sender {
                let _ = sender.send(Message::Sound { samples, at, duration });
            }
            return Push::Tell(notice);
        }
        match &shared.sender {
            Some(sender) if sender.send(Message::Sound { samples, at, duration }).is_ok() => Push::Taken,
            _ => Push::NotRecording,
        }
    }

    /// The news that `push` would give, for a pause, when there is no sound to hand over.
    pub fn news(&self) -> Push {
        let mut shared = lock(&self.shared);
        match shared.notices.pop_front() {
            Some(notice) => Push::Tell(notice),
            None if shared.sender.is_some() => Push::Taken,
            None => Push::NotRecording,
        }
    }

    pub fn pause(&self, at: u64) {
        let shared = lock(&self.shared);
        if let Some(sender) = &shared.sender {
            let _ = sender.send(Message::Pause { at });
        }
    }

    /// Ends the recording. Also gives the result when it ended by itself just before.
    pub fn stop(&self) -> Result<Meta, Error> {
        let result = {
            let mut shared = lock(&self.shared);
            if let Some(sender) = shared.sender.take() {
                let _ = sender.send(Message::Stop);
            }
            shared.result.take()
        };
        result.ok_or(Error::NotRecording)?.recv().unwrap_or(Err(Error::NotRecording))
    }

    /// Every recording, newest first. One that was cut off is repaired on the way.
    pub fn list(&self) -> Result<Vec<Meta>, Error> {
        let _alone = self.listing.lock().unwrap_or_else(PoisonError::into_inner);
        let mut ids = Vec::new();
        for entry in fs::read_dir(&self.dir)? {
            let name = entry?.file_name();
            if let Some(id) = name.to_str().and_then(|name| name.strip_suffix(".wav")).filter(|id| valid_id(id)) {
                ids.push(id.to_owned());
            }
        }
        // Asked after the folder was read: a recording that is in `ids` and still runs is known here by now.
        let running = self.status().id;
        ids.retain(|id| running.as_ref() != Some(id));
        ids.sort_unstable_by(|a, b| b.cmp(a));
        let mut all = Vec::new();
        for id in ids {
            match Meta::load(&self.dir, &id).filter(|meta| meta.end.is_some()) {
                Some(meta) => all.push(meta),
                None => match repair::repair(&self.dir, &id) {
                    Ok(meta) => {
                        self.log.line(if meta.is_some() { "repaired a cut-off recording" } else { "removed an empty recording" });
                        all.extend(meta);
                    }
                    // One file that can't be repaired must not hide the others.
                    Err(error) => {
                        self.log.line(&format!("could not repair: {error}"));
                        let mut meta = Meta::load(&self.dir, &id).unwrap_or_else(|| Meta::new(id));
                        meta.end = Some(End::FileError);
                        all.push(meta);
                    }
                },
            }
        }
        Ok(all)
    }

    /// The sound file of a finished recording.
    pub fn file(&self, id: &str) -> Result<PathBuf, Error> {
        let path = wav_path(&self.dir, id);
        if !valid_id(id) || !path.is_file() {
            return Err(Error::NotFound);
        }
        if self.status().id.as_deref() == Some(id) {
            return Err(Error::AlreadyRecording);
        }
        Ok(path)
    }

    /// The sound was moved to its meeting, so nothing about it stays here.
    pub fn forget(&self, id: &str) -> Result<(), Error> {
        if !valid_id(id) || wav_path(&self.dir, id).exists() {
            return Err(Error::NotFound);
        }
        Ok(repair::forget(&self.dir, id)?)
    }

    pub fn remove(&self, id: &str) -> Result<(), Error> {
        self.file(id)?;
        repair::remove(&self.dir, id)?;
        self.log.line("removed a recording");
        Ok(())
    }
}

fn lock(shared: &Mutex<Shared>) -> MutexGuard<'_, Shared> {
    shared.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
}

/// Writes until something ends the recording, and gives the finished one.
fn write(mut take: Take, dir: &Path, messages: &Receiver<Message>, shared: &Mutex<Shared>, log: &Log) -> Result<Meta, Error> {
    let id = take.meta.id.clone();
    let mut gaps = 0;
    let end = loop {
        let mut level = None;
        let done = match messages.recv() {
            Ok(Message::Sound { samples, at, duration }) => {
                level = Some(loudness(&samples));
                take.sound(&samples, at, duration)
            }
            Ok(Message::Pause { at }) => {
                log.line("paused");
                take.pause(at).map(|()| Vec::new())
            }
            Ok(Message::Stop) | Err(_) => break End::Stopped,
        };
        let notices = match done {
            Ok(notices) => notices,
            Err(error) => {
                log.line(&format!("could not write: {error}"));
                break if error.kind() == std::io::ErrorKind::StorageFull { End::DiskFull } else { End::FileError };
            }
        };
        for gap in take.meta.gaps.iter().skip(gaps) {
            log.line(&format!("{:?} for {} ms at {} ms", gap.kind, gap.ms, gap.at_ms));
        }
        gaps = take.meta.gaps.len();
        let ended = notices.iter().find_map(|notice| if let Notice::Ended(end) = notice { Some(*end) } else { None });
        let mut shared = lock(shared);
        shared.status.state = if take.paused() { State::Paused } else { State::Recording };
        shared.status.level = if take.paused() { 0.0 } else { level.unwrap_or(shared.status.level) };
        shared.status.duration_ms = take.meta.duration_ms();
        shared.status.lost_ms = take.meta.lost_ms;
        shared.status.mic_silent = take.mic_silent;
        shared.status.low_disk = take.low_disk;
        shared.notices.extend(notices.into_iter().filter(|notice| !matches!(notice, Notice::Ended(_))));
        if let Some(end) = ended {
            break end;
        }
    };
    let meta = take.finish(end).map_err(Error::from);
    if end != End::Stopped {
        lock(shared).notices.push_back(Notice::Ended(end));
    }
    let result = match meta {
        Ok(meta) if meta.samples == 0 => {
            let _ = repair::remove(dir, &id);
            Err(Error::NoSound)
        }
        other => other,
    };
    match &result {
        Ok(meta) => log.line(&format!(
            "ended ({end:?}) after {} ms, lost {} ms, drift {} ms",
            meta.duration_ms(),
            meta.lost_ms,
            meta.drift_ms
        )),
        // The next `list` repairs it.
        Err(error) => log.line(&format!("ended ({end:?}), not finished: {error}")),
    }
    result
}

/// The loudest sample on a scale of decibels: 0 at -60 dB and below, 1 at the top.
fn loudness(samples: &[i16]) -> f32 {
    let peak = samples.iter().map(|sample| sample.unsigned_abs()).max().unwrap_or(0);
    if peak == 0 {
        return 0.0;
    }
    (1.0 + 20.0 * (f32::from(peak) / 32_768.0).log10() / 60.0).clamp(0.0, 1.0)
}

#[cfg(test)]
#[path = "tests.rs"]
mod tests;

use std::fs::{File, OpenOptions};
use std::io::{self, Seek, SeekFrom, Write};
use std::path::{Path, PathBuf};

use crate::meta::{End, GapKind, Meta, wav_path};
use crate::{RATE, wav};

/// The PC refuses files longer than 8 hours. Ten seconds less leaves room for rounding.
pub const MAX_SAMPLES: u64 = (8 * 3600 - 10) * RATE;
/// Sound is forced to the disk this often, so this is the most a sudden stop can cost.
const SAVE_EVERY: u64 = 5 * RATE;
/// Smaller jumps come from rounding, not from lost sound.
const SMALLEST_GAP_NS: u64 = 20_000_000;
/// The sound of a call's first moment stops a little before the phone tells about it.
const PAUSE_NEWS_NS: u64 = 1_000_000_000;
/// A working microphone is never quite silent, so zeros for this long mean that it is switched off.
const SILENT_AFTER: u64 = 5 * RATE;
pub const LOW_DISK: u64 = 500 * 1024 * 1024;
pub const FULL_DISK: u64 = 50 * 1024 * 1024;

pub type FreeBytes = fn(&Path) -> io::Result<u64>;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Notice {
    MicSilent,
    LowDisk,
    Ended(End),
}

/// One recording while it runs.
pub struct Take {
    dir: PathBuf,
    file: File,
    pub meta: Meta,
    free_bytes: FreeBytes,
    first_at: Option<u64>,
    /// When the last sound ended, on the phone's clock.
    sound_until: u64,
    paused_at: Option<u64>,
    saved: u64,
    zeros: u64,
    pub mic_silent: bool,
    pub low_disk: bool,
}

impl Take {
    pub fn start(dir: &Path, id: String, free_bytes: FreeBytes) -> io::Result<Self> {
        let mut file = OpenOptions::new().write(true).create_new(true).open(wav_path(dir, &id))?;
        file.write_all(&wav::header(0))?;
        file.sync_all()?;
        let meta = Meta::new(id);
        meta.save(dir)?;
        let mut take = Self {
            dir: dir.to_owned(),
            file,
            meta,
            free_bytes,
            first_at: None,
            sound_until: 0,
            paused_at: None,
            saved: 0,
            zeros: 0,
            mic_silent: false,
            low_disk: false,
        };
        take.check_disk()?;
        Ok(take)
    }

    pub fn paused(&self) -> bool {
        self.paused_at.is_some()
    }

    /// The phone took the microphone away. The next sound ends the pause.
    pub fn pause(&mut self, at: u64) -> io::Result<()> {
        if self.paused_at.is_none() {
            self.paused_at = Some(at);
            self.zeros = 0;
            self.mic_silent = false;
            self.save()?;
        }
        Ok(())
    }

    /// Adds sound that the microphone started to capture at `at` and that lasted `duration`, both in nanoseconds.
    /// The caller must end the recording when this fails or when a notice says that it ended.
    pub fn sound(&mut self, samples: &[i16], at: u64, duration: u64) -> io::Result<Vec<Notice>> {
        let mut notices = Vec::new();
        if !self.fill_gap(at)? {
            notices.push(Notice::Ended(End::TimeLimit));
            return Ok(notices);
        }
        self.sound_until = self.sound_until.max(at + duration);

        let room = usize::try_from(MAX_SAMPLES - self.meta.samples).unwrap_or(usize::MAX);
        let fits = &samples[..samples.len().min(room)];
        let bytes: Vec<u8> = fits.iter().flat_map(|sample| sample.to_le_bytes()).collect();
        self.file.write_all(&bytes)?;
        self.meta.samples += fits.len() as u64;
        self.note_drift();

        if fits.iter().all(|&sample| sample == 0) {
            self.zeros += fits.len() as u64;
        } else {
            self.zeros = 0;
            self.mic_silent = false;
        }
        if self.zeros >= SILENT_AFTER && !self.mic_silent {
            self.mic_silent = true;
            notices.push(Notice::MicSilent);
        }

        if self.meta.samples - self.saved >= SAVE_EVERY {
            self.save()?;
            if self.check_disk()? {
                notices.push(Notice::LowDisk);
            }
        }
        if self.meta.samples >= MAX_SAMPLES {
            notices.push(Notice::Ended(End::TimeLimit));
        }
        Ok(notices)
    }

    /// Ends the recording and leaves a whole file, also after a failed write.
    pub fn finish(mut self, end: End) -> io::Result<Meta> {
        self.file.set_len(wav::file_len(self.meta.samples))?;
        self.write_header()?;
        self.meta.end = Some(end);
        self.meta.save(&self.dir)?;
        Ok(self.meta)
    }

    /// Fills the time without sound with silence. False when that would make the recording too long.
    fn fill_gap(&mut self, at: u64) -> io::Result<bool> {
        let first = self.first_at.is_none();
        if first {
            self.first_at = Some(at);
            self.sound_until = at;
        }
        let kind = match self.paused_at {
            // Sound from before the pause that only arrives now.
            Some(paused_at) if at < paused_at => return Ok(true),
            Some(paused_at) => {
                if first {
                    self.first_at = Some(paused_at);
                    self.sound_until = paused_at;
                }
                // When the sound stopped long before the phone said that it paused, that part is lost sound.
                if paused_at.saturating_sub(self.sound_until) >= PAUSE_NEWS_NS {
                    if !self.fill(paused_at, GapKind::Lost)? {
                        return Ok(false);
                    }
                    self.sound_until = paused_at;
                }
                GapKind::Paused
            }
            None => GapKind::Lost,
        };
        if kind == GapKind::Lost && at.saturating_sub(self.sound_until) < SMALLEST_GAP_NS {
            return Ok(true);
        }
        if !self.fill(at, kind)? {
            return Ok(false);
        }
        self.paused_at = None;
        Ok(true)
    }

    /// Writes silence from the last sound until `at`. False when that would make the recording too long.
    fn fill(&mut self, at: u64, kind: GapKind) -> io::Result<bool> {
        let gap = at.saturating_sub(self.sound_until);
        let missing = gap * (RATE / 1000) / 1_000_000;
        if self.meta.samples + missing >= MAX_SAMPLES {
            return Ok(false);
        }
        self.meta.add_gap(gap / 1_000_000, kind);
        self.meta.samples += missing;
        // Making the file longer gives zeros without writing them.
        let end = wav::file_len(self.meta.samples);
        self.file.set_len(end)?;
        self.file.seek(SeekFrom::Start(end))?;
        Ok(true)
    }

    fn note_drift(&mut self) {
        let clock_ms = (self.sound_until - self.first_at.unwrap_or(self.sound_until)) / 1_000_000;
        self.meta.drift_ms = clock_ms as i64 - self.meta.duration_ms() as i64;
    }

    fn save(&mut self) -> io::Result<()> {
        self.write_header()?;
        self.meta.save(&self.dir)?;
        self.saved = self.meta.samples;
        Ok(())
    }

    /// With the right sizes in the header, the file can be played even if it is never repaired.
    fn write_header(&mut self) -> io::Result<()> {
        self.file.seek(SeekFrom::Start(0))?;
        self.file.write_all(&wav::header(self.meta.samples))?;
        self.file.seek(SeekFrom::Start(wav::file_len(self.meta.samples)))?;
        self.file.sync_all()
    }

    /// True when the disk has just become low. A phone that doesn't answer is no reason to stop.
    fn check_disk(&mut self) -> io::Result<bool> {
        let Ok(free) = (self.free_bytes)(&self.dir) else { return Ok(false) };
        if free < FULL_DISK {
            return Err(io::ErrorKind::StorageFull.into());
        }
        let was_low = self.low_disk;
        self.low_disk = free < LOW_DISK;
        Ok(self.low_disk && !was_low)
    }
}

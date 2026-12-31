//! The parts of the recorder that are the same on both phones: the WAV file, the clock, the gaps and the repair.
//! The phone's own code only hands over sound with the time it was captured.

mod engine;
mod log;
mod meta;
mod reads;
mod repair;
mod system;
mod take;
mod wav;

pub use engine::{Engine, Push, State, Status};
pub use log::Log;
pub use meta::{End, Gap, GapKind, Meta, half_text_path, text_path, valid_id, wav_path};
pub use reads::{Reads, nanoseconds};
pub use system::now_ns;
pub use take::Notice;

use std::fmt;

/// Samples a second, one channel, 16 bits: what the PC stores too.
pub const RATE: u64 = 16_000;

#[derive(Debug)]
pub enum Error {
    AlreadyRecording,
    NotRecording,
    DiskFull,
    /// Nothing reached the file, so there is nothing to keep.
    NoSound,
    NotFound,
    File(std::io::Error),
}

impl Error {
    /// A fixed word that the interface turns into a sentence.
    pub fn code(&self) -> &'static str {
        match self {
            Self::AlreadyRecording => "already-recording",
            Self::NotRecording => "not-recording",
            Self::DiskFull => "disk-full",
            Self::NoSound => "no-sound",
            Self::NotFound => "not-found",
            Self::File(_) => "file",
        }
    }
}

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::File(error) => write!(f, "file: {error}"),
            other => f.write_str(other.code()),
        }
    }
}

impl std::error::Error for Error {}

impl From<std::io::Error> for Error {
    fn from(error: std::io::Error) -> Self {
        if error.kind() == std::io::ErrorKind::StorageFull { Self::DiskFull } else { Self::File(error) }
    }
}

use std::fs::{self, OpenOptions};
use std::io::{self, Write};
use std::path::Path;

use crate::meta::{End, Meta, half_text_path, json_path, text_path, wav_path};
use crate::wav;

/// Makes a whole file of a recording that was never finished. None when it holds no sound; it is then removed.
pub fn repair(dir: &Path, id: &str) -> io::Result<Option<Meta>> {
    let path = wav_path(dir, id);
    let samples = wav::samples_in(fs::metadata(&path)?.len());
    if samples == 0 {
        remove(dir, id)?;
        return Ok(None);
    }
    let mut file = OpenOptions::new().write(true).open(&path)?;
    file.write_all(&wav::header(samples))?;
    file.set_len(wav::file_len(samples))?;
    file.sync_all()?;

    let mut meta = Meta::load(dir, id).unwrap_or_else(|| Meta::new(id.to_owned()));
    meta.samples = samples;
    meta.end = Some(End::Closed);
    meta.save(dir)?;
    Ok(Some(meta))
}

/// The sound goes first: the other files are never shown without it.
pub fn remove(dir: &Path, id: &str) -> io::Result<()> {
    fs::remove_file(wav_path(dir, id))?;
    forget(dir, id)
}

/// Removes what lies beside a recording.
pub fn forget(dir: &Path, id: &str) -> io::Result<()> {
    for path in [half_text_path(dir, id), text_path(dir, id), json_path(dir, id)] {
        match fs::remove_file(path) {
            Err(error) if error.kind() != io::ErrorKind::NotFound => return Err(error),
            _ => {}
        }
    }
    Ok(())
}

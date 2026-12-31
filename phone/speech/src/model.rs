//! Fetches the speech model, 574 MB. A download that stopped goes on where it was.

use std::fs::{self, File, OpenOptions};
use std::io::{self, Read, Write};
use std::path::Path;
use std::time::Duration;

use sha2::{Digest, Sha256};
use ureq::Agent;
use ureq::tls::{RootCerts, TlsConfig, TlsProvider};

const URL: &str = "https://huggingface.co/ggerganov/whisper.cpp/resolve/5359861c739e955e79d9a303bcbc70fb988958b1/ggml-large-v3-turbo-q5_0.bin";
const SUM: &str = "394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2";
pub const BYTES: u64 = 574_041_195;
const PART: &str = "part";
pub const NAME: &str = "ggml-large-v3-turbo-q5_0.bin";

pub fn is_here(folder: &Path) -> bool {
    fs::metadata(folder.join(NAME)).is_ok_and(|file| file.len() == BYTES)
}

/// A download was begun and is not done.
pub fn is_begun(folder: &Path) -> bool {
    folder.join(PART).is_file()
}

pub fn fetch(folder: &Path, tell: impl Fn(u64)) -> Result<(), String> {
    let part = folder.join(PART);
    let have = fs::metadata(&part).map_or(0, |file| file.len());
    if have < BYTES {
        let request = agent().get(URL).header("Range", format!("bytes={have}-"));
        let mut answer = request.call().map_err(|_| "no-network")?;
        // An answer with the whole file, and not the rest of it, starts again.
        let goes_on = answer.status() == 206;
        let mut file = OpenOptions::new()
            .create(true)
            .write(true)
            .append(goes_on)
            .truncate(!goes_on)
            .open(&part)
            .map_err(|_| "file-error")?;
        let mut done = if goes_on { have } else { 0 };
        let mut reader = answer.body_mut().with_config().limit(BYTES + 1).reader();
        let mut block = vec![0; 1 << 18];
        loop {
            let read = reader.read(&mut block).map_err(|_| "no-network")?;
            if read == 0 {
                break;
            }
            file.write_all(&block[..read]).map_err(|error| {
                if error.kind() == io::ErrorKind::StorageFull {
                    "disk-full"
                } else {
                    "file-error"
                }
            })?;
            done += read as u64;
            tell(done);
        }
    }
    if sum(&part).map_err(|_| "file-error")? != SUM {
        // Not for a download that is only cut short: that one goes on.
        if fs::metadata(&part).is_ok_and(|file| file.len() < BYTES) {
            return Err("no-network".into());
        }
        let _ = fs::remove_file(&part);
        return Err("model-damaged".into());
    }
    fs::rename(&part, folder.join(NAME)).map_err(|_| "file-error".into())
}

fn agent() -> Agent {
    let tls = TlsConfig::builder();
    let tls = if cfg!(target_vendor = "apple") {
        tls.provider(TlsProvider::NativeTls)
            .root_certs(RootCerts::PlatformVerifier)
    } else {
        tls
    };
    // A connection that went away without a word would hold up the download for ever.
    let wait = Some(Duration::from_secs(30));
    let config = Agent::config_builder()
        .https_only(true)
        .timeout_connect(wait)
        .timeout_per_read(wait);
    config.tls_config(tls.build()).build().into()
}

fn sum(path: &Path) -> io::Result<String> {
    let mut hash = Sha256::new();
    let mut file = File::open(path)?;
    let mut block = vec![0; 1 << 20];
    loop {
        let read = file.read(&mut block)?;
        if read == 0 {
            break;
        }
        hash.update(&block[..read]);
    }
    Ok(hash
        .finalize()
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect())
}

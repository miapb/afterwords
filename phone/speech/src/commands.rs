use std::collections::{BTreeMap, BTreeSet};

use recorder_core::valid_id;
use serde::Serialize;
use tauri::{State, command};
use tauri_plugin_recorder::work;

use crate::model;
use crate::text::Text;
use crate::worker::{Job, Worker};

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Answer {
    model_here: bool,
    model_bytes: u64,
    downloading: bool,
    download_error: Option<String>,
    /// The recording that is written now.
    writing: Option<String>,
    /// Of the download or the transcript, from 0 to 1.
    progress: f64,
    /// The recordings whose transcript is done.
    written: BTreeSet<String>,
    /// The recordings whose transcript failed, each with a fixed word.
    failed: BTreeMap<String, String>,
}

#[derive(Serialize)]
pub struct Transcript {
    done: bool,
    #[serde(flatten)]
    text: Text,
}

#[command]
pub fn state(worker: State<Worker>) -> Answer {
    let model_here = worker.model_is_here();
    let now = worker.now().clone();
    Answer {
        model_here,
        model_bytes: model::BYTES,
        downloading: now.doing == Some(Job::Download),
        download_error: now.download_error,
        writing: match now.doing {
            Some(Job::Write(id)) => Some(id),
            _ => None,
        },
        progress: now.progress,
        written: now.written,
        failed: now.failed,
    }
}

/// Goes on by itself. The interface asks `state` how far it is.
#[command]
pub fn download(worker: State<Worker>) {
    worker.download();
}

/// What is written so far. Empty when nothing is.
#[command(async)]
pub fn transcript(id: String) -> Result<Option<Transcript>, String> {
    if !valid_id(&id) {
        return Err("not-found".into());
    }
    let text = Text::load(work::recordings().dir(), &id);
    Ok(text.map(|text| Transcript {
        done: text.is_done(),
        text,
    }))
}

/// Writes a transcript once more, or tries again after a fault.
#[command(async)]
pub fn again(worker: State<'_, Worker>, id: String) -> Result<(), String> {
    if !valid_id(&id) {
        return Err("not-found".into());
    }
    worker.again(id).map_err(|fault| fault.to_string())
}

//! The few service calls the shell makes itself: they must work while the window is hidden.

use std::time::Duration;

use serde::Deserialize;
use serde::de::DeserializeOwned;

use crate::service::Connection;

#[derive(Debug, Clone, Deserialize, PartialEq, Eq)]
pub struct Snapshot {
    pub recording: Recording,
    pub jobs: Vec<JobRef>,
    /// Missing from a service older than this shell.
    #[serde(default)]
    pub silence_stop: Option<SilenceStop>,
    /// A backup is being made.
    #[serde(default)]
    pub backup: bool,
    #[serde(default)]
    pub call_question: Option<CallQuestion>,
}

/// Its window asks the service for the rest.
#[derive(Debug, Clone, Deserialize, PartialEq, Eq)]
pub struct CallQuestion {
    /// "record", "stop" or "meeting".
    pub kind: String,
}

#[derive(Debug, Clone, Deserialize, PartialEq, Eq)]
pub struct SilenceStop {
    pub meeting_id: i64,
    pub minutes: i64,
}

#[derive(Debug, Clone, Deserialize, PartialEq, Eq)]
pub struct Recording {
    pub active: bool,
    pub meeting_id: Option<i64>,
    /// "stopped" while an ended recording waits to be saved.
    #[serde(default)]
    pub state: String,
    /// About how many minutes fit when the disk was low on space at the start.
    #[serde(default)]
    pub low_space_min: Option<i64>,
}

#[derive(Debug, Clone, Deserialize, PartialEq, Eq)]
pub struct JobRef {
    pub id: i64,
    pub meeting_id: i64,
}

#[derive(Debug, Clone, Deserialize)]
pub struct Meeting {
    pub title: String,
    pub job: Option<JobInfo>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct JobInfo {
    pub id: i64,
    pub kind: String,
    pub state: String,
}

#[derive(Deserialize)]
struct Problem {
    detail: serde_json::Value,
}

pub struct Api {
    agent: ureq::Agent,
    connection: Connection,
}

impl Api {
    pub fn new(connection: Connection, timeout: Duration) -> Api {
        let config = ureq::config::Config::builder()
            // The service is on 127.0.0.1: never send the token through a proxy from the environment.
            .proxy(None)
            .timeout_global(Some(timeout))
            .http_status_as_error(false)
            .max_redirects(0)
            .build();
        Api {
            agent: ureq::Agent::new_with_config(config),
            connection,
        }
    }

    pub fn state(&self) -> Result<Snapshot, String> {
        self.get("/events/state")
    }

    pub fn recording(&self) -> Result<Recording, String> {
        self.get("/recording/status")
    }

    pub fn meeting(&self, id: i64) -> Result<Meeting, String> {
        self.get(&format!("/meetings/{id}"))
    }

    pub fn start_recording(&self) -> Result<(), String> {
        self.post("/recording/start")
    }

    pub fn stop_recording(&self) -> Result<(), String> {
        self.post("/recording/stop")
    }

    fn url(&self, path: &str) -> String {
        format!("{}{path}", self.connection.base_url)
    }

    fn auth(&self) -> String {
        format!("Bearer {}", self.connection.token)
    }

    fn get<T: DeserializeOwned>(&self, path: &str) -> Result<T, String> {
        let response = self
            .agent
            .get(&self.url(path))
            .header("Authorization", &self.auth())
            .call();
        let body = read(response)?;
        serde_json::from_str(&body).map_err(|_| format!("unexpected answer from {path}"))
    }

    fn post(&self, path: &str) -> Result<(), String> {
        let response = self
            .agent
            .post(&self.url(path))
            .header("Authorization", &self.auth())
            .send_empty();
        read(response).map(|_| ())
    }
}

fn read(response: Result<ureq::http::Response<ureq::Body>, ureq::Error>) -> Result<String, String> {
    let mut response = response.map_err(|e| format!("the service did not answer ({e})"))?;
    let status = response.status().as_u16();
    let body = response
        .body_mut()
        .read_to_string()
        .map_err(|e| format!("could not read the answer ({e})"))?;
    if (200..300).contains(&status) {
        Ok(body)
    } else {
        Err(problem_text(status, &body))
    }
}

/// The service's errors hold no meeting text, but keep only a plain `detail` string to be sure.
pub fn problem_text(status: u16, body: &str) -> String {
    match serde_json::from_str::<Problem>(body) {
        Ok(Problem {
            detail: serde_json::Value::String(text),
        }) => text,
        _ => format!("the service answered {status}"),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn problem_text_takes_a_string_detail_only() {
        assert_eq!(
            problem_text(409, r#"{"detail": "meeting 4 is already recording"}"#),
            "meeting 4 is already recording"
        );
        assert_eq!(
            problem_text(422, r#"{"detail": [{"loc": ["body"]}]}"#),
            "the service answered 422"
        );
        assert_eq!(problem_text(500, "oops"), "the service answered 500");
    }

    #[test]
    fn snapshot_ignores_extra_fields() {
        let json = r#"{"revision": 3, "worker": true,
            "recording": {"active": true, "meeting_id": 7, "state": "recording", "elapsed_ms": 1,
                          "mic_active": true, "system_active": false},
            "jobs": [{"id": 2, "meeting_id": 5, "step": "transcribe", "progress": 0.5}]}"#;
        let snap: Snapshot = serde_json::from_str(json).unwrap();
        assert!(snap.recording.active);
        assert_eq!(snap.recording.state, "recording");
        assert_eq!(snap.silence_stop, None);
        // A service older than this shell says nothing of a backup.
        assert!(!snap.backup);
        let newer = json.replace(r#""worker": true"#, r#""worker": true, "backup": true"#);
        assert!(serde_json::from_str::<Snapshot>(&newer).unwrap().backup);
        assert_eq!(snap.call_question, None);
        assert_eq!(
            snap.jobs,
            vec![JobRef {
                id: 2,
                meeting_id: 5
            }]
        );
    }
}

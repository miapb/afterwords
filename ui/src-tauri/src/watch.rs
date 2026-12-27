//! Polls the service's live state for the tray and the notifications.

use std::collections::HashMap;

use crate::api::{Meeting, Snapshot};

#[derive(Debug, PartialEq, Eq)]
pub enum Change {
    RecordingStarted {
        meeting_id: Option<i64>,
        low_space_min: Option<i64>,
    },
    RecordingStopped(Option<i64>),
    /// The service stopped it itself: the computer audio was silent for this many minutes.
    StoppedAfterSilence {
        meeting_id: i64,
        minutes: i64,
    },
    /// A job left the queue: it finished or failed.
    JobEnded {
        job_id: i64,
        meeting_id: i64,
    },
}

pub fn changes(prev: &Snapshot, next: &Snapshot) -> Vec<Change> {
    let mut out = Vec::new();
    match (prev.recording.active, next.recording.active) {
        (false, true) => out.push(Change::RecordingStarted {
            meeting_id: next.recording.meeting_id,
            low_space_min: next.recording.low_space_min,
        }),
        (true, false) => {
            let stopped = prev.recording.meeting_id;
            match &next.silence_stop {
                Some(silence) if Some(silence.meeting_id) == stopped => {
                    out.push(Change::StoppedAfterSilence {
                        meeting_id: silence.meeting_id,
                        minutes: silence.minutes,
                    })
                }
                _ => out.push(Change::RecordingStopped(stopped)),
            }
        }
        _ => {}
    }
    let still: HashMap<i64, i64> = next.jobs.iter().map(|j| (j.id, j.meeting_id)).collect();
    for job in &prev.jobs {
        if !still.contains_key(&job.id) {
            out.push(Change::JobEnded {
                job_id: job.id,
                meeting_id: job.meeting_id,
            });
        }
    }
    out
}

/// Title and body of a notification. Only the meeting title is shown, never its content.
pub fn notice(change: &Change, meeting: Option<&Meeting>) -> Option<(String, String)> {
    let title = meeting
        .map(|m| m.title.clone())
        .unwrap_or_else(|| "Meeting".into());
    match change {
        Change::RecordingStarted {
            low_space_min: Some(minutes),
            ..
        } => Some((
            "Recording started, disk almost full".into(),
            format!("Room for {}: {title}", room(*minutes)),
        )),
        Change::RecordingStarted { .. } => Some(("Recording started".into(), title)),
        Change::RecordingStopped(_) => Some(("Recording stopped".into(), title)),
        Change::StoppedAfterSilence { minutes, .. } => Some((
            format!("Recording stopped after {minutes} minutes of silence"),
            title,
        )),
        Change::JobEnded { job_id, .. } => {
            let job = meeting?.job.as_ref().filter(|j| j.id == *job_id)?;
            let heading = match (job.kind.as_str(), job.state.as_str()) {
                ("redo", "done") => "New summary ready",
                ("redo", "failed") => "New summary failed",
                (_, "done") => "Meeting processed",
                (_, "failed") => "Processing failed",
                _ => return None,
            };
            Some((heading.into(), title))
        }
    }
}

fn room(minutes: i64) -> String {
    match minutes {
        ..1 => "less than a minute".into(),
        1 => "about 1 minute".into(),
        _ => format!("about {minutes} minutes"),
    }
}

pub fn meeting_of(change: &Change) -> Option<i64> {
    match change {
        Change::RecordingStarted { meeting_id, .. } | Change::RecordingStopped(meeting_id) => {
            *meeting_id
        }
        Change::JobEnded { meeting_id, .. } | Change::StoppedAfterSilence { meeting_id, .. } => {
            Some(*meeting_id)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::api::{JobInfo, JobRef, Recording, SilenceStop};

    fn snap(active: bool, meeting: Option<i64>, jobs: &[(i64, i64)]) -> Snapshot {
        Snapshot {
            recording: Recording {
                active,
                meeting_id: meeting,
                state: String::new(),
                low_space_min: None,
            },
            jobs: jobs
                .iter()
                .map(|&(id, meeting_id)| JobRef { id, meeting_id })
                .collect(),
            silence_stop: None,
            backup: false,
            call_question: None,
        }
    }

    fn meeting(job: Option<(i64, &str, &str)>) -> Meeting {
        Meeting {
            title: "Weekly sync".into(),
            job: job.map(|(id, kind, state)| JobInfo {
                id,
                kind: kind.into(),
                state: state.into(),
            }),
        }
    }

    #[test]
    fn sees_recording_start_and_stop() {
        let idle = snap(false, None, &[]);
        let rec = snap(true, Some(3), &[]);
        assert_eq!(
            changes(&idle, &rec),
            vec![Change::RecordingStarted {
                meeting_id: Some(3),
                low_space_min: None,
            }]
        );
        assert_eq!(
            changes(&rec, &idle),
            vec![Change::RecordingStopped(Some(3))]
        );
        assert!(changes(&rec, &rec).is_empty());
    }

    #[test]
    fn a_start_on_an_almost_full_disk_says_how_much_fits() {
        let idle = snap(false, None, &[]);
        let body = |minutes| {
            let mut rec = snap(true, Some(3), &[]);
            rec.recording.low_space_min = Some(minutes);
            let (heading, body) =
                notice(&changes(&idle, &rec)[0], Some(&meeting(None))).expect("a notice");
            assert_eq!(heading, "Recording started, disk almost full");
            body
        };
        assert_eq!(body(40), "Room for about 40 minutes: Weekly sync");
        assert_eq!(body(1), "Room for about 1 minute: Weekly sync");
        assert_eq!(body(0), "Room for less than a minute: Weekly sync");
        let plain = &changes(&idle, &snap(true, Some(3), &[]))[0];
        assert_eq!(
            notice(plain, Some(&meeting(None))),
            Some(("Recording started".into(), "Weekly sync".into()))
        );
    }

    #[test]
    fn a_stop_after_silence_says_so_only_for_that_meeting() {
        let rec = snap(true, Some(3), &[]);
        let mut idle = snap(false, None, &[]);
        idle.silence_stop = Some(SilenceStop {
            meeting_id: 3,
            minutes: 10,
        });
        let change = Change::StoppedAfterSilence {
            meeting_id: 3,
            minutes: 10,
        };
        assert_eq!(changes(&rec, &idle), vec![change]);
        assert_eq!(
            notice(&changes(&rec, &idle)[0], Some(&meeting(None))),
            Some((
                "Recording stopped after 10 minutes of silence".into(),
                "Weekly sync".into()
            ))
        );
        // A later recording stopped by hand, while the service still names the earlier one.
        let later = snap(true, Some(4), &[]);
        assert_eq!(
            changes(&later, &idle),
            vec![Change::RecordingStopped(Some(4))]
        );
    }

    #[test]
    fn sees_a_job_leaving_the_queue() {
        let before = snap(false, None, &[(1, 10), (2, 11)]);
        let after = snap(false, None, &[(2, 11), (3, 12)]);
        assert_eq!(
            changes(&before, &after),
            vec![Change::JobEnded {
                job_id: 1,
                meeting_id: 10
            }]
        );
    }

    #[test]
    fn notice_names_the_outcome_and_only_the_title() {
        let ended = Change::JobEnded {
            job_id: 1,
            meeting_id: 10,
        };
        let done = meeting(Some((1, "process", "done")));
        assert_eq!(
            notice(&ended, Some(&done)),
            Some(("Meeting processed".into(), "Weekly sync".into()))
        );
        let failed = meeting(Some((1, "redo", "failed")));
        assert_eq!(
            notice(&ended, Some(&failed)).unwrap().0,
            "New summary failed"
        );
    }

    #[test]
    fn no_notice_for_a_job_that_is_not_the_latest_or_not_finished() {
        let ended = Change::JobEnded {
            job_id: 1,
            meeting_id: 10,
        };
        assert_eq!(
            notice(&ended, Some(&meeting(Some((2, "process", "done"))))),
            None
        );
        assert_eq!(
            notice(&ended, Some(&meeting(Some((1, "process", "queued"))))),
            None
        );
        assert_eq!(notice(&ended, None), None);
    }
}

//! Which lines of the service's stderr reach the log file. Log records are kept as they are; a
//! traceback can hold values from exception messages, so it becomes one marker with the class name.

/// Successful state polls come several times a second and would fill the size cap.
fn is_poll(line: &str) -> bool {
    line.contains("\"GET /events/state ") && line.ends_with(" 200")
}

/// The service's log format starts every record with `YYYY-MM-DD HH:MM:SS`.
fn is_record_start(line: &str) -> bool {
    let b = line.as_bytes();
    let digits = |r: std::ops::Range<usize>| {
        r.into_iter()
            .all(|i| b.get(i).is_some_and(u8::is_ascii_digit))
    };
    b.len() >= 19
        && digits(0..4)
        && b[4] == b'-'
        && digits(5..7)
        && b[7] == b'-'
        && digits(8..10)
        && b[10] == b' '
        && digits(11..13)
        && b[13] == b':'
}

fn exception_class(line: &str) -> String {
    let name = line.split(':').next().unwrap_or("").trim();
    let plain = !name.is_empty()
        && name
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || c == '_' || c == '.');
    if plain { name.into() } else { "unknown".into() }
}

#[derive(Default)]
struct Traceback {
    after_frames: bool,
    class: Option<String>,
}

#[derive(Default)]
pub struct Filter {
    traceback: Option<Traceback>,
}

impl Filter {
    /// The lines to log for one line of stderr.
    pub fn feed(&mut self, line: &str) -> Vec<String> {
        if is_record_start(line) {
            let mut out: Vec<String> = self.finish().into_iter().collect();
            if !is_poll(line) {
                out.push(line.to_string());
            }
            return out;
        }
        if line.starts_with("Traceback (most recent call last)") {
            let tb = self.traceback.get_or_insert_with(Traceback::default);
            tb.after_frames = false;
            return Vec::new();
        }
        match &mut self.traceback {
            // Not part of a traceback: output such as uv's or the CLI's own error line.
            None => vec![line.to_string()],
            Some(tb) => {
                let indented = line.starts_with(' ') || line.starts_with('\t');
                if indented {
                    tb.after_frames = true;
                } else if tb.after_frames {
                    // The first line after the frames is "Class: message"; chained ones follow later.
                    tb.class = Some(exception_class(line));
                    tb.after_frames = false;
                }
                Vec::new()
            }
        }
    }

    /// The marker for a traceback still open, at the next record or at the end of the output.
    pub fn finish(&mut self) -> Option<String> {
        self.traceback.take().map(|tb| {
            format!(
                "[traceback not logged; exception {}]",
                tb.class.as_deref().unwrap_or("unknown")
            )
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn run(lines: &[&str]) -> Vec<String> {
        let mut f = Filter::default();
        let mut out: Vec<String> = lines.iter().flat_map(|l| f.feed(l)).collect();
        out.extend(f.finish());
        out
    }

    #[test]
    fn keeps_records_and_drops_state_polls() {
        let out = run(&[
            r#"2026-12-02 12:25:30,227 INFO uvicorn.access: 127.0.0.1:5 - "POST /tags HTTP/1.1" 201"#,
            r#"2026-12-02 12:25:31,000 INFO uvicorn.access: 127.0.0.1:5 - "GET /events/state HTTP/1.1" 200"#,
            r#"2026-12-02 12:25:31,001 INFO uvicorn.access: 127.0.0.1:5 - "GET /events/state HTTP/1.1" 500"#,
        ]);
        assert_eq!(out.len(), 2);
        assert!(out[1].ends_with(" 500"));
    }

    #[test]
    fn a_traceback_becomes_a_marker_with_the_last_class_only() {
        let out = run(&[
            "2026-12-02 12:00:00,000 ERROR uvicorn.error: Exception in ASGI application",
            "Traceback (most recent call last):",
            "  File \"x.py\", line 3, in f",
            "    raise KeyError(secret)",
            "KeyError: 'private meeting words'",
            "",
            "During handling of the above exception, another exception occurred:",
            "",
            "Traceback (most recent call last):",
            "  File \"y.py\", line 9, in g",
            "pydantic_core.ValidationError: 1 validation error",
            "field",
            "  Input should be text [input_value='private note']",
            "2026-12-02 12:00:01,000 INFO meetingnotes.app: next",
        ]);
        assert_eq!(
            out,
            vec![
                "2026-12-02 12:00:00,000 ERROR uvicorn.error: Exception in ASGI application",
                "[traceback not logged; exception pydantic_core.ValidationError]",
                "2026-12-02 12:00:01,000 INFO meetingnotes.app: next",
            ]
        );
        assert!(!out.concat().contains("private"));
    }

    #[test]
    fn a_traceback_at_the_end_is_closed_by_finish() {
        let out = run(&[
            "Traceback (most recent call last):",
            "  File \"z\"",
            "OSError: [Errno 5] x",
        ]);
        assert_eq!(out, vec!["[traceback not logged; exception OSError]"]);
    }

    #[test]
    fn other_lines_are_kept() {
        let out = run(&["Error: [WinError 10048] Only one usage of each socket address"]);
        assert_eq!(out.len(), 1);
    }
}

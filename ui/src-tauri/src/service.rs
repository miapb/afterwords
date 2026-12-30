//! Starts `meetingnotes serve` as a child process, watches it, and stops it with its whole tree.

use std::collections::VecDeque;
use std::io::{BufRead, BufReader, Read};
use std::path::PathBuf;
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{self, RecvTimeoutError};
use std::sync::{Arc, Mutex, MutexGuard};
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};

use serde::{Deserialize, Serialize};

use crate::config::{self, ServiceCommand};
use crate::job::{Job, spawn_in_job};
use crate::{service_log, token};

/// The service is asked for these ports in order; the CSP in tauri.conf.json allows exactly these.
pub const PORTS: [u16; 5] = [47615, 47616, 47617, 47618, 47619];
pub const TOKEN_ENV: &str = "MEETINGNOTES_TOKEN";
/// The app's version, by which the service knows that it is a test version.
pub const VERSION_ENV: &str = "MEETINGNOTES_APP_VERSION";
/// `uv run` installs packages on a first start, which can take minutes.
const STARTUP_TIMEOUT: Duration = Duration::from_secs(300);
const STDERR_TAIL: usize = 8;
const DEV_ORIGIN: &str = "http://127.0.0.1:5173";
/// Covers uvicorn's 5 s graceful shutdown, 5 s for a sound server that does not answer, the worker's 10 s
/// stop limit and the last 3 s, in which the text of a meeting deleted just before is removed.
pub const STOP_WAIT: Duration = Duration::from_secs(25);

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
#[serde(tag = "state", rename_all = "camelCase")]
pub enum Status {
    Starting,
    Running,
    #[serde(rename_all = "camelCase")]
    Failed {
        message: String,
        log_dir: String,
    },
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Connection {
    pub base_url: String,
    pub token: String,
}

pub type Listener = Box<dyn Fn(&Status) + Send + Sync>;

pub struct Paths {
    pub config_file: PathBuf,
    pub log_dir: PathBuf,
    /// Where the installer put the bundled runtime; None when Tauri cannot say.
    pub resource_dir: Option<PathBuf>,
}

struct Inner {
    generation: u64,
    status: Status,
    connection: Option<Connection>,
    running: Option<Running>,
}

/// A started service. Closing `stdin` asks it to shut down; the job is the backstop.
struct Running {
    job: Job,
    stdin: Option<ChildStdin>,
    exited: Arc<AtomicBool>,
}

pub struct Service {
    inner: Mutex<Inner>,
    paths: Paths,
    listener: Listener,
}

struct Started {
    child: Child,
    job: Job,
    port: u16,
    tail: Tail,
}

enum Failure {
    PortBusy(String),
    Fatal(String),
}

type Tail = Arc<Mutex<VecDeque<String>>>;

fn lock<T>(m: &Mutex<T>) -> MutexGuard<'_, T> {
    m.lock().unwrap_or_else(|poisoned| poisoned.into_inner())
}

impl Service {
    pub fn new(paths: Paths, listener: Listener) -> Arc<Service> {
        Arc::new(Service {
            inner: Mutex::new(Inner {
                generation: 0,
                status: Status::Starting,
                connection: None,
                running: None,
            }),
            paths,
            listener,
        })
    }

    pub fn status(&self) -> Status {
        lock(&self.inner).status.clone()
    }

    pub fn connection(&self) -> Option<Connection> {
        lock(&self.inner).connection.clone()
    }

    /// Starts the service, or restarts it (with a clean stop first) when one is running.
    pub fn start(self: &Arc<Self>) {
        let (generation, previous) = {
            let mut inner = lock(&self.inner);
            inner.generation += 1;
            inner.connection = None;
            inner.status = Status::Starting;
            (inner.generation, inner.running.take())
        };
        (self.listener)(&Status::Starting);
        let this = Arc::clone(self);
        thread::spawn(move || {
            if let Some(previous) = previous {
                stop_cleanly(previous, STOP_WAIT);
            }
            this.launch(generation)
        });
    }

    /// Asks the service to shut down (it stops a recording and the worker itself), waits up to
    /// `wait`, then ends whatever is left of its process tree.
    pub fn stop(&self, wait: Duration) {
        let previous = {
            let mut inner = lock(&self.inner);
            inner.generation += 1;
            inner.connection = None;
            inner.running.take()
        };
        if let Some(previous) = previous {
            stop_cleanly(previous, wait);
        }
    }

    fn launch(self: Arc<Self>, generation: u64) {
        let result = config::resolve(
            std::env::var_os(config::CONFIG_ENV).map(PathBuf::from),
            &self.paths.config_file,
            config::built_in(self.paths.resource_dir.as_deref()),
            config::read_if_exists,
        )
        .and_then(|command| {
            let token = token::new_token()?;
            Ok((command, token))
        });
        let (command, token) = match result {
            Ok(v) => v,
            Err(message) => return self.fail(generation, message),
        };
        log::info!("starting the service from {}", command.source);
        for (i, port) in PORTS.iter().enumerate() {
            match try_port(&command, &token, *port) {
                Ok(started) => return self.install(generation, started, token),
                Err(Failure::PortBusy(message)) if i + 1 < PORTS.len() => {
                    log::warn!("port {port} is not available: {message}");
                }
                Err(Failure::PortBusy(message)) | Err(Failure::Fatal(message)) => {
                    return self.fail(generation, message);
                }
            }
        }
    }

    fn install(self: Arc<Self>, generation: u64, started: Started, token: String) {
        let Started {
            mut child,
            job,
            port,
            tail,
        } = started;
        let exited = Arc::new(AtomicBool::new(false));
        {
            let mut inner = lock(&self.inner);
            if inner.generation != generation {
                job.terminate();
                return;
            }
            inner.running = Some(Running {
                job,
                stdin: child.stdin.take(),
                exited: Arc::clone(&exited),
            });
            inner.connection = Some(Connection {
                base_url: format!("http://127.0.0.1:{port}"),
                token,
            });
            inner.status = Status::Running;
        }
        log::info!("service is ready on port {port}");
        (self.listener)(&Status::Running);
        thread::spawn(move || {
            let code = child.wait().ok().and_then(|s| s.code());
            exited.store(true, Ordering::SeqCst);
            let message = format!(
                "The service stopped unexpectedly (exit code {}).{}",
                code.map_or("unknown".into(), |c| c.to_string()),
                last_words(&tail)
            );
            self.fail(generation, message);
        });
    }

    fn fail(&self, generation: u64, message: String) {
        let status = {
            let mut inner = lock(&self.inner);
            if inner.generation != generation {
                return;
            }
            stop_job(&mut inner);
            inner.status = Status::Failed {
                message: message.clone(),
                log_dir: self.paths.log_dir.display().to_string(),
            };
            inner.status.clone()
        };
        log::error!("{message}");
        (self.listener)(&status);
    }
}

fn stop_job(inner: &mut Inner) {
    inner.connection = None;
    if let Some(running) = inner.running.take() {
        running.job.terminate();
    }
}

fn stop_cleanly(mut running: Running, wait: Duration) {
    let started = Instant::now();
    drop(running.stdin.take());
    while !running.exited.load(Ordering::SeqCst) && started.elapsed() < wait {
        thread::sleep(Duration::from_millis(100));
    }
    if running.exited.load(Ordering::SeqCst) {
        log::info!(
            "service stopped cleanly in {:.1} s",
            started.elapsed().as_secs_f32()
        );
    } else {
        log::warn!(
            "service did not stop within {} s; ending its processes",
            wait.as_secs()
        );
    }
    running.job.terminate();
}

fn try_port(command: &ServiceCommand, token: &str, port: u16) -> Result<Started, Failure> {
    let mut cmd = Command::new(&command.program);
    #[cfg(target_os = "linux")]
    crate::appimage::clean_environment(&mut cmd);
    cmd.args(&command.args)
        .arg("--port")
        .arg(port.to_string())
        .arg("--exit-on-stdin-eof")
        .env(TOKEN_ENV, token)
        .env(VERSION_ENV, env!("CARGO_PKG_VERSION"))
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    if tauri::is_dev() {
        cmd.arg("--dev-origin").arg(DEV_ORIGIN);
    }
    let (mut child, job) = spawn_in_job(&mut cmd).map_err(|e| {
        Failure::Fatal(format!(
            "Could not run `{}` (from {}): {e}",
            command.program, command.source
        ))
    })?;
    let tail: Tail = Arc::default();
    let stderr = child
        .stderr
        .take()
        .map(|s| log_stderr(s, token.to_string(), Arc::clone(&tail)));
    let (tx, rx) = mpsc::channel();
    if let Some(stdout) = child.stdout.take() {
        thread::spawn(move || read_first_line(stdout, tx));
    }
    let failed_early = |child: &mut Child, job: Job, stderr: Option<JoinHandle<()>>| {
        let code = exit_code_within(child, Duration::from_secs(3));
        job.terminate();
        let _ = child.wait();
        if let Some(handle) = stderr {
            let _ = handle.join();
        }
        let lines: Vec<String> = lock(&tail).iter().cloned().collect();
        let message = format!(
            "The service stopped before it was ready (exit code {}).{}",
            code.map_or("unknown".into(), |c| c.to_string()),
            last_words(&tail)
        );
        if is_port_busy(&lines) {
            Failure::PortBusy(message)
        } else {
            Failure::Fatal(message)
        }
    };
    match rx.recv_timeout(STARTUP_TIMEOUT) {
        Ok(line) => match parse_ready_line(&line, token) {
            Ok(reported) if reported == port => Ok(Started {
                child,
                job,
                port,
                tail,
            }),
            Ok(reported) => {
                job.terminate();
                Err(Failure::Fatal(format!(
                    "The service listens on port {reported} instead of {port}."
                )))
            }
            Err(message) => {
                job.terminate();
                Err(Failure::Fatal(message))
            }
        },
        Err(RecvTimeoutError::Timeout) => {
            job.terminate();
            Err(Failure::Fatal(format!(
                "The service did not start within {} seconds.{}",
                STARTUP_TIMEOUT.as_secs(),
                last_words(&tail)
            )))
        }
        Err(RecvTimeoutError::Disconnected) => Err(failed_early(&mut child, job, stderr)),
    }
}

fn exit_code_within(child: &mut Child, limit: Duration) -> Option<i32> {
    let step = Duration::from_millis(100);
    let mut waited = Duration::ZERO;
    while waited < limit {
        match child.try_wait() {
            Ok(Some(status)) => return status.code(),
            Ok(None) => thread::sleep(step),
            Err(_) => return None,
        }
        waited += step;
    }
    None
}

/// Sends the first stdout line (it holds the token, so it is never logged), then drains the rest.
fn read_first_line(stdout: impl Read, tx: mpsc::Sender<String>) {
    let mut reader = BufReader::new(stdout);
    let mut line = String::new();
    if matches!(reader.read_line(&mut line), Ok(n) if n > 0) {
        let _ = tx.send(line);
    }
    drop(tx);
    let _ = std::io::copy(&mut reader, &mut std::io::sink());
}

fn log_stderr(stderr: impl Read + Send + 'static, token: String, tail: Tail) -> JoinHandle<()> {
    thread::spawn(move || {
        let mut reader = BufReader::new(stderr);
        let mut filter = service_log::Filter::default();
        let mut buf = Vec::new();
        loop {
            buf.clear();
            let lines = match reader.read_until(b'\n', &mut buf) {
                Ok(0) | Err(_) => break,
                Ok(_) => {
                    let line = String::from_utf8_lossy(&buf);
                    filter.feed(&token::scrub(line.trim_end(), &token))
                }
            };
            for line in lines {
                keep(line, &tail);
            }
        }
        if let Some(marker) = filter.finish() {
            keep(marker, &tail);
        }
    })
}

fn keep(line: String, tail: &Tail) {
    if line.is_empty() {
        return;
    }
    log::info!(target: "service", "{line}");
    let mut tail = lock(tail);
    if tail.len() == STDERR_TAIL {
        tail.pop_front();
    }
    tail.push_back(line);
}

fn last_words(tail: &Tail) -> String {
    match lock(tail).back() {
        Some(line) => format!(" Last message: {line}"),
        None => String::new(),
    }
}

#[derive(Deserialize)]
struct ReadyLine {
    port: u16,
    token: String,
}

/// The first stdout line of `meetingnotes serve`: `{"port": ..., "token": ...}`.
pub fn parse_ready_line(line: &str, expected_token: &str) -> Result<u16, String> {
    let ready: ReadyLine = serde_json::from_str(line.trim())
        .map_err(|_| "The service's first output line is not the expected JSON.".to_string())?;
    if ready.token != expected_token {
        return Err("The service did not take the token it was given.".into());
    }
    if ready.port == 0 {
        return Err("The service reported port 0.".into());
    }
    Ok(ready.port)
}

/// WSAEADDRINUSE (10048), or WSAEACCES (10013) for a port Windows has reserved.
pub fn is_port_busy(stderr: &[String]) -> bool {
    stderr.iter().any(|line| {
        let line = line.to_ascii_lowercase();
        line.contains("10048")
            || line.contains("10013")
            || line.contains("address already in use")
            || line.contains("only one usage of each socket address")
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_the_ready_line() {
        let line = "{\"port\": 47615, \"token\": \"abc\"}\r\n";
        assert_eq!(parse_ready_line(line, "abc"), Ok(47615));
    }

    #[test]
    fn rejects_a_foreign_token_bad_json_and_port_zero() {
        assert!(parse_ready_line(r#"{"port": 1, "token": "x"}"#, "abc").is_err());
        assert!(parse_ready_line("INFO starting", "abc").is_err());
        assert!(parse_ready_line(r#"{"port": 0, "token": "abc"}"#, "abc").is_err());
        assert!(parse_ready_line(r#"{"port": 70000, "token": "abc"}"#, "abc").is_err());
    }

    #[test]
    fn errors_never_echo_the_line() {
        let err = parse_ready_line(r#"{"port": "secret-token-here"}"#, "abc").unwrap_err();
        assert!(!err.contains("secret"));
    }

    #[test]
    fn recognises_a_busy_port() {
        let busy = vec![
            "Error: [WinError 10048] Only one usage of each socket address is normally permitted"
                .to_string(),
        ];
        assert!(is_port_busy(&busy));
        assert!(is_port_busy(&["[WinError 10013] forbidden".to_string()]));
        assert!(!is_port_busy(&["ModuleNotFoundError: x".to_string()]));
    }

    #[test]
    fn csp_allows_exactly_the_service_ports() {
        let conf: serde_json::Value =
            serde_json::from_str(include_str!("../tauri.conf.json")).unwrap();
        let csp = conf["app"]["security"]["csp"]["connect-src"]
            .as_str()
            .unwrap();
        let allowed: Vec<&str> = csp
            .split_whitespace()
            .filter(|s| s.starts_with("http://127.0.0.1:"))
            .collect();
        let expected: Vec<String> = PORTS
            .iter()
            .map(|p| format!("http://127.0.0.1:{p}"))
            .collect();
        assert_eq!(allowed, expected);
    }
}

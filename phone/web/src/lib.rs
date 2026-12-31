//! Requests to the internet. Only over https.

use std::io;
use std::time::Duration;

pub use ureq;
use ureq::tls::{RootCerts, TlsConfig, TlsProvider};
use ureq::{Agent, Error, RequestExt, http};

/// More than any answer that the app asks for.
const LONGEST: u64 = 100 << 20;

pub struct Answer {
    pub status: u16,
    pub headers: Vec<(String, String)>,
    pub body: Vec<u8>,
}

#[derive(Debug, PartialEq)]
pub enum Fault {
    /// No answer in time.
    Late,
    NotReached,
}

fn config() -> ureq::config::ConfigBuilder<ureq::typestate::AgentScope> {
    let tls = TlsConfig::builder();
    let tls = if cfg!(target_vendor = "apple") {
        tls.provider(TlsProvider::NativeTls).root_certs(RootCerts::PlatformVerifier)
    } else {
        tls
    };
    // A connection that went away without a word would hold up the work for ever.
    Agent::config_builder().https_only(true).timeout_connect(Some(Duration::from_secs(30))).tls_config(tls.build())
}

/// For something big, that is read bit by bit.
pub fn download() -> Agent {
    config().timeout_per_read(Some(Duration::from_secs(30))).build().into()
}

/// Asks once and gives whatever the service answers, also an error or the address of another page.
pub fn ask(method: &str, url: &str, headers: &[(String, String)], body: Vec<u8>, wait: Duration) -> Result<Answer, Fault> {
    let agent: Agent =
        config().timeout_global(Some(wait)).http_status_as_error(false).max_redirects(0).build().into();
    let mut request = http::Request::builder().method(method).uri(url);
    for (name, value) in headers {
        // These belong to the connection, which is made here. Nothing here unpacks an answer.
        if !["host", "connection", "content-length", "accept-encoding"].contains(&name.to_ascii_lowercase().as_str()) {
            request = request.header(name, value);
        }
    }
    let answer = if body.is_empty() && matches!(method, "GET" | "HEAD" | "DELETE") {
        agent.run(request.body(()).map_err(|_| Fault::NotReached)?)
    } else {
        request.body(body).map_err(|_| Fault::NotReached)?.with_agent(&agent).run()
    };
    let mut answer = answer.map_err(|error| fault(&error))?;
    let headers = answer
        .headers()
        .iter()
        .filter_map(|(name, value)| Some((name.as_str().to_owned(), value.to_str().ok()?.to_owned())))
        .collect();
    let body = answer.body_mut().with_config().limit(LONGEST).read_to_vec().map_err(|error| fault(&error))?;
    Ok(Answer { status: answer.status().as_u16(), headers, body })
}

fn fault(error: &Error) -> Fault {
    match error {
        Error::Timeout(_) => Fault::Late,
        Error::Io(error) if error.kind() == io::ErrorKind::TimedOut => Fault::Late,
        _ => Fault::NotReached,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn nothing_goes_out_without_encryption() {
        let answer = ask("GET", "http://127.0.0.1:9/", &[], Vec::new(), Duration::from_secs(1));
        assert_eq!(answer.err(), Some(Fault::NotReached));
    }
}

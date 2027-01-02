//! Opens the pages where a person gets a key for a service, and those of this project, in their own
//! browser. The page asks for one by address, so only https addresses on these hosts are opened.

use tauri::Url;

/// The hosts of the links in ui/src/lib/services.ts.
const HOSTS: [&str; 10] = [
    "admin.mistral.ai",
    "claude.ai",
    "console.groq.com",
    "console.mistral.ai",
    "console.soniox.com",
    "lmstudio.ai",
    "ollama.com",
    "openrouter.ai",
    "platform.claude.com",
    "platform.openai.com",
];

/// This project on GitHub, for the guide of a test version.
const PROJECT: &str = "/miapb/afterwords/";

pub fn open(page: &str) -> Result<(), String> {
    let Some(url) = known(page) else {
        log::warn!("refused to open a page that is not on the list");
        return Err("This page cannot be opened from here.".to_string());
    };
    if launch(url.as_str()) {
        Ok(())
    } else {
        log::warn!("the browser did not open");
        Err("The browser did not open.".to_string())
    }
}

fn known(page: &str) -> Option<Url> {
    let url = Url::parse(page).ok()?;
    let plain = url.username().is_empty() && url.password().is_none() && url.port().is_none();
    let host = url.host_str()?;
    let listed = HOSTS.contains(&host) || (host == "github.com" && url.path().starts_with(PROJECT));
    (url.scheme() == "https" && plain && listed).then_some(url)
}

#[cfg(windows)]
fn launch(url: &str) -> bool {
    use std::ptr::{null, null_mut};
    use windows_sys::Win32::UI::Shell::ShellExecuteW;
    use windows_sys::Win32::UI::WindowsAndMessaging::SW_SHOWNORMAL;

    let wide = |text: &str| -> Vec<u16> { text.encode_utf16().chain(Some(0)).collect() };
    let (verb, target) = (wide("open"), wide(url));
    // SAFETY: both strings end in a zero and outlive the call; the other pointers may be null.
    let result = unsafe {
        ShellExecuteW(
            null_mut(),
            verb.as_ptr(),
            target.as_ptr(),
            null(),
            null(),
            SW_SHOWNORMAL,
        )
    };
    // Above 32 means it worked, as the function documents.
    result as isize > 32
}

#[cfg(not(windows))]
fn launch(url: &str) -> bool {
    let opener = if cfg!(target_os = "macos") {
        "open"
    } else {
        "xdg-open"
    };
    let mut command = std::process::Command::new(opener);
    command.arg(url);
    #[cfg(target_os = "linux")]
    crate::appimage::clean_environment(&mut command);
    started(command)
}

/// Starts the command, and says no when it fails within a moment. It can go on for as long as the
/// browser is open, so it is not waited for longer than that.
#[cfg(not(windows))]
fn started(mut command: std::process::Command) -> bool {
    use std::sync::mpsc;
    use std::time::Duration;

    let Ok(mut child) = command.stdin(std::process::Stdio::null()).spawn() else {
        return false;
    };
    let (tx, rx) = mpsc::channel();
    // Waits to the end, so no ended process is left behind.
    std::thread::spawn(move || {
        let _ = tx.send(child.wait().is_ok_and(|status| status.success()));
    });
    rx.recv_timeout(Duration::from_secs(2)).unwrap_or(true)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn opens_only_https_pages_of_the_listed_hosts() {
        assert!(known("https://platform.claude.com/keys/api-keys").is_some());
        assert!(
            known("https://github.com/miapb/afterwords/blob/v0.5.0-beta.1/GUIDE.md#x").is_some()
        );
        for page in [
            "http://platform.claude.com/",
            "https://example.com/",
            "https://platform.claude.com.example.com/",
            "https://github.com/example/afterwords/blob/main/GUIDE.md",
            "https://github.com/miapb/afterwords/../../example/",
            "https://platform.claude.com@example.com/",
            "https://user@platform.claude.com/",
            "https://platform.claude.com:8443/",
            "file:///C:/Windows/System32/calc.exe",
            "calc.exe",
            "",
        ] {
            assert!(known(page).is_none(), "{page}");
        }
    }

    #[cfg(not(windows))]
    #[test]
    fn says_whether_the_browser_was_started() {
        use std::process::Command;
        assert!(started(Command::new("true")));
        assert!(!started(Command::new("false")));
        assert!(!started(Command::new("no-such-program-anywhere")));
    }

    #[test]
    fn every_link_of_the_page_is_on_the_list() {
        let links: Vec<&str> = include_str!("../../src/lib/services.ts")
            .split('\'')
            .filter(|text| text.starts_with("https://") && !text.ends_with("/v1"))
            .collect();
        assert!(links.len() > 10);
        for link in links {
            assert!(known(link).is_some(), "{link}");
        }
    }
}

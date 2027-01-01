//! The pages that may open in the person's browser. The app on a phone has the same list (`phone/recorder`).

use tauri::Url;

/// The hosts of the links in ui/src/lib/services.ts.
const HOSTS: [&str; 9] = [
    "admin.mistral.ai",
    "claude.ai",
    "console.groq.com",
    "console.mistral.ai",
    "lmstudio.ai",
    "ollama.com",
    "openrouter.ai",
    "platform.claude.com",
    "platform.openai.com",
];

/// This project on GitHub, for the guide of a test version.
const PROJECT: &str = "/miapb/afterwords/";

pub fn known(page: &str) -> Option<Url> {
    let url = Url::parse(page).ok()?;
    let plain = url.username().is_empty() && url.password().is_none() && url.port().is_none();
    let host = url.host_str()?;
    let listed = HOSTS.contains(&host) || (host == "github.com" && url.path().starts_with(PROJECT));
    (url.scheme() == "https" && plain && listed).then_some(url)
}

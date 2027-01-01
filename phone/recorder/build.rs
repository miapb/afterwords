const COMMANDS: &[&str] = &[
    "status",
    "prepare",
    "start",
    "resume",
    "stop",
    "list",
    "remove",
    "share",
    "share_log",
    "play",
    "stop_playing",
    "player",
    "open_settings",
    "open_page",
    "room_below",
];

fn main() {
    tauri_plugin::Builder::new(COMMANDS).ios_path("ios").android_path("android").build();
}

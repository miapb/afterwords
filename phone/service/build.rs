const COMMANDS: &[&str] = &["request"];

fn main() {
    tauri_plugin::Builder::new(COMMANDS).build();
    // Python lies elsewhere on this computer than where the system looks. The app on a phone has it beside itself.
    let system = std::env::var("CARGO_CFG_TARGET_OS").unwrap_or_default();
    let on_computer = system == "linux" || system == "macos";
    if let (true, Ok(home)) = (on_computer, std::fs::read_to_string("../python/home.txt")) {
        println!("cargo:rustc-link-arg=-Wl,-rpath,{home}/lib");
    }
    println!("cargo:rerun-if-changed=../python/home.txt");
}

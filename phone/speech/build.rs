use std::env;
use std::path::{Path, PathBuf};

const COMMANDS: &[&str] = &["state", "download", "transcript", "again"];

fn main() {
    tauri_plugin::Builder::new(COMMANDS).build();

    let source = PathBuf::from(env::var("CARGO_MANIFEST_DIR").unwrap()).join("whisper.cpp");
    println!("cargo:rerun-if-changed=native");
    println!(
        "cargo:rerun-if-changed={}",
        source.join("CMakeLists.txt").display()
    );
    assert!(
        source.join("CMakeLists.txt").is_file(),
        "run scripts/get-whisper.sh first"
    );

    let system = env::var("CARGO_CFG_TARGET_OS").unwrap();
    let arm = env::var("CARGO_CFG_TARGET_ARCH").unwrap() == "aarch64";
    let mut build = cmake::Config::new(&source);
    // Always fast: a slow build says nothing about how long a phone takes.
    build.profile("Release").pic(true);
    for (name, value) in [
        ("BUILD_SHARED_LIBS", "OFF"),
        ("WHISPER_BUILD_TESTS", "OFF"),
        ("WHISPER_BUILD_EXAMPLES", "OFF"),
        ("WHISPER_BUILD_SERVER", "OFF"),
        ("GGML_NATIVE", "OFF"),
        ("GGML_OPENMP", "OFF"),
        ("GGML_BLAS", "OFF"),
        ("GGML_METAL", if system == "ios" { "ON" } else { "OFF" }),
        ("GGML_METAL_EMBED_LIBRARY", "ON"),
    ] {
        build.define(name, value);
    }
    if system == "android" {
        let ndk = env::var("NDK_HOME").expect("NDK_HOME is the folder of the Android NDK");
        build.define(
            "CMAKE_TOOLCHAIN_FILE",
            Path::new(&ndk).join("build/cmake/android.toolchain.cmake"),
        );
        build.define("ANDROID_ABI", if arm { "arm64-v8a" } else { "x86_64" });
        build.define("ANDROID_PLATFORM", "android-29");
        if arm {
            // Every phone since about 2019 has these, and without them the model takes several times as long.
            build.define("GGML_CPU_ARM_ARCH", "armv8.2-a+dotprod+fp16");
        }
    }
    let built = build.build();

    cc::Build::new()
        .file("native/phone_speech.c")
        .include(source.join("include"))
        .include(source.join("ggml/include"))
        .warnings_into_errors(true)
        .compile("phone_speech");

    for folder in ["lib", "lib64"] {
        println!(
            "cargo:rustc-link-search=native={}",
            built.join(folder).display()
        );
    }
    let mut parts = vec!["whisper", "ggml", "ggml-cpu"];
    if system == "ios" {
        parts.push("ggml-metal");
        for framework in ["Accelerate", "Foundation", "Metal", "MetalKit"] {
            println!("cargo:rustc-link-lib=framework={framework}");
        }
    }
    parts.push("ggml-base");
    for part in parts {
        println!("cargo:rustc-link-lib=static={part}");
    }
    println!(
        "cargo:rustc-link-lib=dylib={}",
        match system.as_str() {
            "ios" | "macos" => "c++",
            "android" => "c++_static",
            _ => "stdc++",
        }
    );
    // Both are archives in the NDK. Asked for in this way, the linker finds them by itself.
    if system == "android" {
        println!("cargo:rustc-link-lib=dylib=c++abi");
    }
}

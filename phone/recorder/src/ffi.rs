//! What the phone's own code calls. It must be quick: it runs between two pieces of sound.

use std::ffi::{CStr, c_char};

use recorder_core::{End, Notice, Push};

use crate::ENGINE;

/// The same numbers as `Notice` in `ios/Sources/Core.swift`.
fn code(push: Push) -> i32 {
    match push {
        Push::Taken => 0,
        Push::Tell(Notice::MicSilent) => 1,
        Push::Tell(Notice::LowDisk) => 2,
        Push::Tell(Notice::Ended(End::DiskFull)) => 3,
        Push::Tell(Notice::Ended(End::TimeLimit)) => 4,
        Push::Tell(Notice::Ended(_)) => 5,
        Push::NotRecording => 6,
    }
}

/// Hands over sound at 16 kHz that the microphone started to capture at `at`, for `duration` (both in nanoseconds).
///
/// # Safety
/// `samples` must point to `count` samples.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn aw_recorder_push(samples: *const i16, count: usize, at: u64, duration: u64) -> i32 {
    let Some(engine) = ENGINE.get() else { return code(Push::NotRecording) };
    let samples = if samples.is_null() || count == 0 {
        Vec::new()
    } else {
        // SAFETY: the caller promises `count` samples.
        unsafe { std::slice::from_raw_parts(samples, count) }.to_vec()
    };
    code(engine.push(samples, at, duration))
}

/// The phone took the microphone away. The next sound ends the pause.
#[unsafe(no_mangle)]
pub extern "C" fn aw_recorder_pause(at: u64) {
    if let Some(engine) = ENGINE.get() {
        engine.pause(at);
    }
}

/// The clock that `at` is on.
#[unsafe(no_mangle)]
pub extern "C" fn aw_recorder_now() -> u64 {
    recorder_core::now_ns()
}

/// Adds a line to the log. Never pass sound, names or the name of a recording.
///
/// # Safety
/// `text` must be a string that ends in a zero byte.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn aw_recorder_log(text: *const c_char) {
    if let Some(engine) = ENGINE.get() {
        // SAFETY: the caller promises a whole string.
        engine.log().line(&unsafe { CStr::from_ptr(text) }.to_string_lossy());
    }
}

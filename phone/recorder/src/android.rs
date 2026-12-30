//! What the Kotlin code in `android/` calls, through its `Core` object. It must be quick: it runs between two pieces
//! of sound.

use std::sync::{Mutex, MutexGuard, PoisonError};

use jni::JNIEnv;
use jni::objects::{JClass, JShortArray, JString};
use jni::sys::jint;
use recorder_core::{Push, Reads, nanoseconds, now_ns};

use crate::{ENGINE, code};

static READS: Mutex<Option<Reads>> = Mutex::new(None);

fn reads() -> MutexGuard<'static, Option<Reads>> {
    READS.lock().unwrap_or_else(PoisonError::into_inner)
}

/// The microphone was opened, so the next sound is its first.
#[unsafe(no_mangle)]
pub extern "system" fn Java_app_afterwords_recorder_Core_opened(_env: JNIEnv, _class: JClass) {
    *reads() = Some(Reads::default());
}

/// Hands over the next sound from the microphone, at 16 kHz.
#[unsafe(no_mangle)]
pub extern "system" fn Java_app_afterwords_recorder_Core_push(
    env: JNIEnv,
    _class: JClass,
    samples: JShortArray,
    count: jint,
) -> jint {
    let mut sound = vec![0; usize::try_from(count).unwrap_or(0)];
    // Fails only when `count` is more than the array holds. Kotlin then sees an error of its own.
    if env.get_short_array_region(&samples, 0, &mut sound).is_err() {
        return code(Push::Taken);
    }
    let at = reads().get_or_insert_default().read(sound.len(), now_ns());
    let duration = nanoseconds(sound.len() as u64);
    code(ENGINE.get().map_or(Push::NotRecording, |engine| engine.push(sound, at, duration)))
}

/// Gives the news that `push` would give, for a pause, when there is no sound to hand over.
#[unsafe(no_mangle)]
pub extern "system" fn Java_app_afterwords_recorder_Core_check(_env: JNIEnv, _class: JClass) -> jint {
    let Some(engine) = ENGINE.get() else { return code(Push::NotRecording) };
    // While it runs, a push would end the pause.
    if engine.status().id.is_some() { code(Push::Taken) } else { code(engine.push(Vec::new(), 0, 0)) }
}

/// Passes over sound that is not the microphone's: the phone gives zeros while a call has it.
#[unsafe(no_mangle)]
pub extern "system" fn Java_app_afterwords_recorder_Core_skip(_env: JNIEnv, _class: JClass, count: jint) {
    reads().get_or_insert_default().read(usize::try_from(count).unwrap_or(0), now_ns());
}

/// The phone took the microphone away. The next sound ends the pause.
#[unsafe(no_mangle)]
pub extern "system" fn Java_app_afterwords_recorder_Core_pause(_env: JNIEnv, _class: JClass) {
    if let Some(engine) = ENGINE.get() {
        engine.pause(now_ns());
    }
}

/// Ends the recording without the interface, for Stop in the notification. The interface sees it when it asks.
#[unsafe(no_mangle)]
pub extern "system" fn Java_app_afterwords_recorder_Core_finish(_env: JNIEnv, _class: JClass) {
    if let Some(engine) = ENGINE.get() {
        let _ = engine.stop();
    }
}

/// Adds a line to the log. Never pass sound, names or the name of a recording.
#[unsafe(no_mangle)]
pub extern "system" fn Java_app_afterwords_recorder_Core_log(mut env: JNIEnv, _class: JClass, text: JString) {
    if let (Some(engine), Ok(text)) = (ENGINE.get(), env.get_string(&text)) {
        engine.log().line(&String::from(text));
    }
}

//! What the Kotlin code in `android/` calls, through its `Core` object. It must be quick: it runs between two pieces
//! of sound.

use std::sync::{Mutex, MutexGuard, OnceLock, PoisonError};

use jni::objects::{GlobalRef, JByteArray, JClass, JShortArray, JString, JValue};
use jni::{JNIEnv, JavaVM};
use jni::sys::jint;
use recorder_core::{Push, Reads, nanoseconds, now_ns};

use crate::{ENGINE, code};

static READS: Mutex<Option<Reads>> = Mutex::new(None);

/// The way back to Kotlin. It doesn't go through Tauri, whose way ends when the app is swiped away.
static CORE: OnceLock<(JavaVM, GlobalRef)> = OnceLock::new();

/// The app opened, so `Core` can be called from now on.
#[unsafe(no_mangle)]
pub extern "system" fn Java_app_afterwords_recorder_Core_ready(env: JNIEnv, class: JClass) {
    if let (Ok(java), Ok(class)) = (env.get_java_vm(), env.new_global_ref(class)) {
        let _ = CORE.set((java, class));
    }
}

/// What goes on besides a recording, as `work::NOW` has it.
#[unsafe(no_mangle)]
pub extern "system" fn Java_app_afterwords_recorder_Core_work(_env: JNIEnv, _class: JClass) -> jint {
    crate::work::now()
}

/// Asks for the service that keeps the phone awake. Without it the work goes on when the app is opened.
pub fn start_work() {
    let Some((java, core)) = CORE.get() else { return };
    let Ok(mut env) = java.attach_current_thread() else { return };
    let class: &JClass = core.as_obj().into();
    if env.call_static_method(class, "startWork", "()V", &[]).is_err() {
        // One that stays would end the app at the next call.
        let _ = env.exception_clear();
    }
}

/// Locks a text with a key that never leaves the phone's own key store.
pub fn seal(text: &[u8]) -> Result<Vec<u8>, String> {
    change("seal", text)
}

pub fn unseal(sealed: &[u8]) -> Result<Vec<u8>, String> {
    change("unseal", sealed)
}

/// Calls a function in Kotlin that takes bytes and gives bytes, or null when the phone could not.
fn change(name: &str, bytes: &[u8]) -> Result<Vec<u8>, String> {
    let (java, core) = CORE.get().ok_or("the app is not ready")?;
    let mut env = java.attach_current_thread().map_err(|_| "java")?;
    let class: &JClass = core.as_obj().into();
    let changed = env.byte_array_from_slice(bytes).and_then(|bytes| {
        let answer = env.call_static_method(class, name, "([B)[B", &[JValue::Object(&bytes)])?.l()?;
        if answer.is_null() { Ok(None) } else { env.convert_byte_array(JByteArray::from(answer)).map(Some) }
    });
    if changed.is_err() {
        // One that stays would end the app at the next call.
        let _ = env.exception_clear();
    }
    changed.ok().flatten().ok_or_else(|| "the phone's key store".to_owned())
}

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
    code(ENGINE.get().map_or(Push::NotRecording, |engine| engine.news()))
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

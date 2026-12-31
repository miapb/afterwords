//! The speech model on the phone: whisper.cpp through `native/phone_speech.c`, and the download of the model. The
//! service (`engine/speech/phone_speech.py`) calls the functions itself, so here are only their addresses.

pub mod model;

use std::ffi::c_void;

unsafe extern "C" {
    fn phone_stop_when(asked: Option<extern "C" fn() -> bool>);
}

/// Every run of the model asks this between its steps, and ends when it says yes.
pub fn stop_when(asked: extern "C" fn() -> bool) {
    // SAFETY: a plain function, that stays.
    unsafe { phone_stop_when(Some(asked)) };
}

macro_rules! addresses {
    ($($name:ident)*) => {{
        unsafe extern "C" {
            // What they take and give stands in `phone_speech.py`, which is the only one that calls them.
            $(fn $name();)*
        }
        [$((stringify!($name), $name as *const c_void as usize)),*]
    }};
}

/// Each function that the service calls, by its name.
pub fn calls() -> Vec<(&'static str, usize)> {
    addresses!(
        phone_quiet phone_open phone_heads phone_run phone_language phone_token_at whisper_free whisper_lang_str
        whisper_token_eot whisper_token_count whisper_full_lang_id whisper_full_n_segments
        whisper_full_get_segment_t0 whisper_full_get_segment_t1 whisper_full_n_tokens whisper_full_get_token_id
        whisper_full_get_token_text
    )
    .to_vec()
}

#[cfg(test)]
mod tests {
    /// One that is missing here would first be seen on a phone.
    #[test]
    fn the_service_finds_every_function() {
        let python = include_str!("../../engine/speech/phone_speech.py");
        let table = python.split("calls: dict").nth(1).unwrap().split("\n    }\n").next().unwrap();
        let mut asked: Vec<&str> =
            table.lines().filter_map(|line| line.trim().strip_prefix('"')?.split('"').next()).collect();
        let mut given: Vec<&str> = super::calls().into_iter().map(|(name, _)| name).collect();
        asked.sort_unstable();
        given.sort_unstable();
        assert_eq!(asked, given);
    }
}

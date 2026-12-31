use std::fs;
use std::io;
use std::path::Path;
use std::sync::Arc;
use std::time::{Duration, Instant};

use super::*;
use crate::meta::{GapKind, json_path};
use crate::take::{FULL_DISK, LOW_DISK, MAX_SAMPLES};
use crate::{RATE, wav};

const MS: u64 = 1_000_000;
/// Any moment on the phone's clock.
const START: u64 = 5_000_000 * MS;

fn plenty(_: &Path) -> io::Result<u64> {
    Ok(LOW_DISK * 10)
}
fn low(_: &Path) -> io::Result<u64> {
    Ok(LOW_DISK - 1)
}
fn full(_: &Path) -> io::Result<u64> {
    Ok(FULL_DISK - 1)
}

/// 100 ms of a loud square wave.
fn sound() -> Vec<i16> {
    (0..RATE / 10).map(|i| if i % 16 < 8 { 8000 } else { -8000 }).collect()
}

fn take(dir: &Path) -> Take {
    Take::start(dir, new_id(1_798_655_885_000).unwrap(), plenty).unwrap()
}

/// Adds sound for the time from `from_ms` to `to_ms` after the start.
fn hear(take: &mut Take, from_ms: u64, to_ms: u64) -> Vec<Notice> {
    let mut notices = Vec::new();
    for at in (from_ms..to_ms).step_by(100) {
        notices.extend(take.sound(&sound(), START + at * MS, 100 * MS).unwrap());
    }
    notices
}

fn read(dir: &Path, meta: &Meta) -> Vec<i16> {
    let bytes = fs::read(wav_path(dir, &meta.id)).unwrap();
    assert_eq!(bytes[..44], wav::header(meta.samples), "the header must fit the sound");
    assert_eq!(bytes.len() as u64, wav::file_len(meta.samples));
    bytes[44..].as_chunks::<2>().0.iter().map(|pair| i16::from_le_bytes(*pair)).collect()
}

fn silent(samples: &[i16]) -> bool {
    samples.iter().all(|&sample| sample == 0)
}

fn ms(at: u64) -> usize {
    (at * RATE / 1000) as usize
}

#[test]
fn keeps_every_sample() {
    let dir = tempfile::tempdir().unwrap();
    let mut take = take(dir.path());
    assert_eq!(hear(&mut take, 0, 12_000), []);
    let meta = take.finish(End::Stopped).unwrap();
    assert_eq!(read(dir.path(), &meta), sound().repeat(120));
    assert_eq!((meta.duration_ms(), meta.lost_ms, meta.drift_ms), (12_000, 0, 0));
    assert_eq!(meta.gaps, []);
    assert_eq!(Meta::load(dir.path(), &meta.id), Some(meta));
}

#[test]
fn lost_sound_becomes_silence_and_is_counted() {
    let dir = tempfile::tempdir().unwrap();
    let mut take = take(dir.path());
    hear(&mut take, 0, 1000);
    hear(&mut take, 1400, 2000);
    let meta = take.finish(End::Stopped).unwrap();
    let samples = read(dir.path(), &meta);
    assert!(silent(&samples[ms(1000)..ms(1400)]));
    assert_eq!(samples[ms(1400)..], sound().repeat(6), "sound after the gap must stand at its own time");
    assert_eq!((meta.duration_ms(), meta.lost_ms), (2000, 400));
    assert_eq!(meta.gaps, [crate::Gap { at_ms: 1000, ms: 400, kind: GapKind::Lost }]);
}

#[test]
fn small_jumps_are_not_lost_sound() {
    let dir = tempfile::tempdir().unwrap();
    let mut take = take(dir.path());
    for i in 0..100 {
        take.sound(&sound(), START + i * 101 * MS, 100 * MS).unwrap();
    }
    let meta = take.finish(End::Stopped).unwrap();
    assert_eq!((meta.lost_ms, meta.duration_ms(), meta.drift_ms), (0, 10_000, 99));
}

#[test]
fn a_call_is_a_pause_and_not_lost_sound() {
    let dir = tempfile::tempdir().unwrap();
    let mut take = take(dir.path());
    hear(&mut take, 0, 1000);
    take.pause(START + 1050 * MS).unwrap();
    // Sound from before the pause can still arrive after it.
    take.sound(&sound(), START + 1000 * MS, 100 * MS).unwrap();
    assert!(take.paused());
    hear(&mut take, 61_100, 62_000);
    assert!(!take.paused());
    let meta = take.finish(End::Stopped).unwrap();
    assert!(silent(&read(dir.path(), &meta)[ms(1100)..ms(61_100)]));
    assert_eq!((meta.duration_ms(), meta.lost_ms), (62_000, 0));
    assert_eq!(meta.gaps, [crate::Gap { at_ms: 1100, ms: 60_000, kind: GapKind::Paused }]);
}

#[test]
fn sound_that_was_missing_before_the_pause_is_lost() {
    let dir = tempfile::tempdir().unwrap();
    let mut take = take(dir.path());
    hear(&mut take, 0, 1000);
    take.pause(START + 11_000 * MS).unwrap();
    hear(&mut take, 31_000, 32_000);
    let meta = take.finish(End::Stopped).unwrap();
    assert_eq!((meta.duration_ms(), meta.lost_ms), (32_000, 10_000));
    assert_eq!(
        meta.gaps,
        [
            crate::Gap { at_ms: 1000, ms: 10_000, kind: GapKind::Lost },
            crate::Gap { at_ms: 11_000, ms: 20_000, kind: GapKind::Paused },
        ]
    );
}

#[test]
fn a_pause_that_never_ends_adds_no_silence() {
    let dir = tempfile::tempdir().unwrap();
    let mut take = take(dir.path());
    hear(&mut take, 0, 1000);
    take.pause(START + 1000 * MS).unwrap();
    assert_eq!(take.finish(End::Stopped).unwrap().duration_ms(), 1000);
}

#[test]
fn stops_just_before_the_longest_the_pc_accepts() {
    let dir = tempfile::tempdir().unwrap();
    let mut take = take(dir.path());
    let limit_ms = MAX_SAMPLES * 1000 / RATE;
    assert!(limit_ms < 8 * 3600 * 1000);
    hear(&mut take, 0, 1000);
    take.pause(START + 1000 * MS).unwrap();
    assert_eq!(hear(&mut take, limit_ms - 200, limit_ms), [Notice::Ended(End::TimeLimit)]);
    assert_eq!(take.finish(End::TimeLimit).unwrap().samples, MAX_SAMPLES);
}

#[test]
fn a_pause_past_the_limit_ends_the_recording_where_the_sound_ended() {
    let dir = tempfile::tempdir().unwrap();
    let mut take = take(dir.path());
    hear(&mut take, 0, 1000);
    take.pause(START + 1000 * MS).unwrap();
    let late = MAX_SAMPLES * 1000 / RATE + 1000;
    assert_eq!(hear(&mut take, late, late + 100), [Notice::Ended(End::TimeLimit)]);
    assert_eq!(take.finish(End::TimeLimit).unwrap().duration_ms(), 1000);
}

#[test]
fn a_switched_off_microphone_is_noticed_once() {
    let dir = tempfile::tempdir().unwrap();
    let mut take = take(dir.path());
    hear(&mut take, 0, 1000);
    let mut notices = Vec::new();
    for i in 10..80 {
        notices.push(take.sound(&[0; 1600], START + i * 100 * MS, 100 * MS).unwrap());
    }
    assert_eq!(notices.iter().position(|found| !found.is_empty()), Some(49), "after 5 seconds");
    assert_eq!(notices.concat(), [Notice::MicSilent]);
    assert!(take.mic_silent);
    hear(&mut take, 8000, 8100);
    assert!(!take.mic_silent);
}

#[test]
fn repairs_a_file_that_was_cut_anywhere() {
    let dir = tempfile::tempdir().unwrap();
    let mut running = take(dir.path());
    let id = running.meta.id.clone();
    hear(&mut running, 0, 300);
    drop(running);
    let whole = fs::read(wav_path(dir.path(), &id)).unwrap();
    let json = fs::read(json_path(dir.path(), &id)).unwrap();
    for cut in (0..100).chain([whole.len() - 1, whole.len()]) {
        for json in [Some(&json[..]), Some(&json[..json.len() / 2]), None] {
            fs::write(wav_path(dir.path(), &id), &whole[..cut]).unwrap();
            match json {
                Some(json) => fs::write(json_path(dir.path(), &id), json).unwrap(),
                None => drop(fs::remove_file(json_path(dir.path(), &id))),
            }
            let meta = repair::repair(dir.path(), &id).unwrap();
            if cut < 46 {
                assert_eq!(meta, None);
                assert_eq!(fs::read_dir(dir.path()).unwrap().count(), 0);
                continue;
            }
            let meta = meta.unwrap();
            assert_eq!(meta.samples as usize, (cut - 44) / 2);
            assert_eq!((meta.end, meta.started_at), (Some(End::Closed), 1_798_655_885_000));
            assert_eq!(read(dir.path(), &meta)[..], sound().repeat(3)[..meta.samples as usize]);
        }
    }
}

#[test]
fn the_file_can_be_played_before_it_is_finished() {
    let dir = tempfile::tempdir().unwrap();
    let mut running = take(dir.path());
    hear(&mut running, 0, 5000);
    let file = fs::read(wav_path(dir.path(), &running.meta.id)).unwrap();
    assert_eq!(file[..44], wav::header(5 * RATE));
    assert_eq!(Meta::load(dir.path(), &running.meta.id).unwrap().samples, 5 * RATE);
}

fn engine(dir: &Path, free_bytes: FreeBytes) -> Engine {
    let log = Arc::new(Log::new(dir.join("recorder.txt")));
    Engine::with_disk(dir.join("recordings"), log, free_bytes).unwrap()
}

/// Waits for the writing thread.
fn until(what: impl Fn() -> bool) {
    let start = Instant::now();
    while !what() {
        assert!(start.elapsed() < Duration::from_secs(20), "it never happened");
        thread::sleep(Duration::from_millis(1));
    }
}

fn push(engine: &Engine, from_ms: u64, to_ms: u64) -> Vec<Push> {
    (from_ms..to_ms).step_by(100).map(|at| engine.push(sound(), START + at * MS, 100 * MS)).collect()
}

#[test]
fn records_and_lists() {
    let dir = tempfile::tempdir().unwrap();
    let engine = engine(dir.path(), plenty);
    assert!(matches!(engine.stop(), Err(Error::NotRecording)));
    assert_eq!(engine.push(sound(), START, 100 * MS), Push::NotRecording);

    let id = engine.begin().unwrap();
    assert!(matches!(engine.begin(), Err(Error::AlreadyRecording)));
    push(&engine, 0, 1000);
    until(|| engine.status().duration_ms == 1000);
    let status = engine.status();
    assert_eq!((status.state, status.id.as_ref()), (State::Recording, Some(&id)));
    assert!(status.level > 0.5 && status.level < 1.0);
    assert!(engine.list().unwrap().is_empty(), "a running recording must not be repaired");
    assert!(matches!(engine.file(&id), Err(Error::AlreadyRecording)));
    assert!(engine.remove(&id).is_err());

    engine.pause(START + 1000 * MS);
    until(|| engine.status().state == State::Paused);
    assert!(engine.status().level.abs() < f32::EPSILON);

    let meta = engine.stop().unwrap();
    assert_eq!((meta.duration_ms(), meta.end), (1000, Some(End::Stopped)));
    assert_eq!(engine.status().state, State::Idle);
    assert_eq!(engine.list().unwrap(), [meta]);
    engine.remove(&id).unwrap();
    assert!(engine.list().unwrap().is_empty());
    assert!(matches!(engine.file("../recorder"), Err(Error::NotFound)));

    let log = fs::read_to_string(engine.log().path()).unwrap();
    assert!(log.contains("ended (Stopped) after 1000 ms"));
    assert!(!log.contains(&id), "the log must not name a recording");
}

#[test]
fn a_recording_that_was_cut_off_is_repaired_at_the_next_start() {
    let dir = tempfile::tempdir().unwrap();
    let before = engine(dir.path(), plenty);
    let id = before.begin().unwrap();
    push(&before, 0, 7000);
    until(|| before.status().duration_ms == 7000);
    // Another engine on the same folder: the app after it was closed in the middle.
    let after = engine(dir.path(), plenty).list().unwrap();
    assert_eq!(after.len(), 1);
    assert_eq!((after[0].id.as_str(), after[0].end, after[0].duration_ms()), (id.as_str(), Some(End::Closed), 7000));
}

#[test]
fn asking_for_news_during_a_pause_does_not_end_it() {
    let dir = tempfile::tempdir().unwrap();
    let engine = engine(dir.path(), plenty);
    assert_eq!(engine.news(), Push::NotRecording);
    engine.begin().unwrap();
    push(&engine, 0, 500);
    engine.pause(START + 500 * MS);
    until(|| engine.status().state == State::Paused);
    assert_eq!(engine.news(), Push::Taken);
    push(&engine, 2000, 2500);
    let meta = engine.stop().unwrap();
    assert_eq!((meta.duration_ms(), meta.lost_ms, meta.gaps.len()), (2500, 0, 1));
    assert_eq!(engine.news(), Push::NotRecording);
}

#[test]
fn a_recording_without_sound_leaves_nothing() {
    let dir = tempfile::tempdir().unwrap();
    let engine = engine(dir.path(), plenty);
    engine.begin().unwrap();
    assert!(matches!(engine.stop(), Err(Error::NoSound)));
    assert_eq!(fs::read_dir(engine.dir()).unwrap().count(), 0);
}

#[test]
fn does_not_start_on_a_full_disk() {
    let dir = tempfile::tempdir().unwrap();
    let engine = engine(dir.path(), full);
    assert!(matches!(engine.begin(), Err(Error::DiskFull)));
    assert_eq!(engine.status().state, State::Idle);
    assert_eq!(fs::read_dir(engine.dir()).unwrap().count(), 0);
}

#[test]
fn tells_about_a_low_disk() {
    let dir = tempfile::tempdir().unwrap();
    let engine = engine(dir.path(), low);
    engine.begin().unwrap();
    assert!(engine.status().low_disk);
    assert_eq!(engine.push(sound(), START, 100 * MS), Push::Tell(Notice::LowDisk));
    assert_eq!(engine.push(sound(), START + 100 * MS, 100 * MS), Push::Taken);
    assert_eq!(engine.stop().unwrap().duration_ms(), 200, "telling must not cost sound");
}

#[test]
fn a_disk_that_fills_up_ends_the_recording_and_keeps_it() {
    use std::sync::atomic::{AtomicU64, Ordering};
    static FREE: AtomicU64 = AtomicU64::new(u64::MAX);
    let dir = tempfile::tempdir().unwrap();
    let engine = engine(dir.path(), |_| Ok(FREE.load(Ordering::SeqCst)));
    engine.begin().unwrap();
    push(&engine, 0, 1000);
    until(|| engine.status().duration_ms == 1000);
    FREE.store(FULL_DISK - 1, Ordering::SeqCst);
    push(&engine, 1000, 5000);
    until(|| engine.status().state == State::Idle);
    assert_eq!(engine.push(sound(), START + 5000 * MS, 100 * MS), Push::Tell(Notice::Ended(End::DiskFull)));
    assert_eq!(engine.push(sound(), START + 5100 * MS, 100 * MS), Push::NotRecording);
    let all = engine.list().unwrap();
    assert_eq!((all[0].end, all[0].duration_ms()), (Some(End::DiskFull), 5000));
    assert_eq!(engine.stop().unwrap(), all[0], "Stop pressed just after it ended");
    FREE.store(u64::MAX, Ordering::SeqCst);
    engine.begin().unwrap();
    assert_eq!(engine.push(sound(), START, 100 * MS), Push::Taken);
}

#[test]
fn tells_when_a_recording_starts_and_when_it_has_ended() {
    let dir = tempfile::tempdir().unwrap();
    let engine = Engine::with_disk(dir.path().join("recordings"), Arc::new(Log::new(dir.path().join("log.txt"))), plenty).unwrap();
    let (tell, told) = channel();
    let shared = engine.shared.clone();
    // Asks for the state, as the speech model does, so this hangs if it is told too early.
    engine.on_change(move || tell.send(lock(&shared).status.state).unwrap());
    engine.begin().unwrap();
    assert_eq!(told.recv_timeout(Duration::from_secs(5)), Ok(State::Recording));
    engine.push(sound(), START, 100 * MS);
    engine.stop().unwrap();
    assert_eq!(told.recv_timeout(Duration::from_secs(5)), Ok(State::Idle));
}

#[test]
fn what_was_said_goes_away_with_the_recording() {
    let dir = tempfile::tempdir().unwrap();
    let mut take = take(dir.path());
    hear(&mut take, 0, 1000);
    let id = take.finish(End::Stopped).unwrap().id;
    fs::write(crate::text_path(dir.path(), &id), "{}").unwrap();
    // The app ended while it saved.
    fs::write(crate::half_text_path(dir.path(), &id), "{").unwrap();
    repair::remove(dir.path(), &id).unwrap();
    assert_eq!(fs::read_dir(dir.path()).unwrap().count(), 0);
}

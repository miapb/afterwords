import gc
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf

from fakes import FakeClock, FakeSource
from meetingnotes.config import Settings
from meetingnotes.recorder import Recorder, RecorderStateError, TrackWriter, core, wasapi
from meetingnotes.recorder.core import SLACK_S, TARGET_RATE, LinearResampler
from meetingnotes.recorder.wasapi import find_device, list_devices, open_sources

STEP_S = 0.05
SLACK = int(SLACK_S * TARGET_RATE)


def make(tmp_path, mic=None, system=None):
    clock = FakeClock()
    mic = mic or FakeSource(value=0.5)
    system = system or FakeSource(value=-0.25)
    rec = Recorder(tmp_path / "rec", mic, system, clock=clock, poll_interval=None)
    return rec, clock, mic, system


def run(rec, clock, seconds, *sources):
    for _ in range(round(seconds / STEP_S)):
        clock.t += STEP_S
        for source in sources:
            source.feed(STEP_S)
        rec.step()


def read(path):
    data, rate = sf.read(path, dtype="float32")
    assert rate == TARGET_RATE
    return data


def test_both_tracks_have_equal_length_matching_the_clock(tmp_path):
    rec, clock, mic, system = make(tmp_path)
    rec.start()
    run(rec, clock, 2.0, mic, system)
    result = rec.stop()

    mic_data, sys_data = read(result.mic_path), read(result.system_path)
    assert len(mic_data) == len(sys_data)
    assert abs(len(mic_data) - 2 * TARGET_RATE) <= SLACK
    assert abs(result.duration_ms - 2000) <= 100
    assert result.mic_path.name == "mic.wav" and result.system_path.name == "system.wav"
    assert np.allclose(mic_data[:30000], 0.5, atol=1e-3)
    assert np.allclose(sys_data[:30000], -0.25, atol=1e-3)


def test_silent_system_source_is_padded_so_later_audio_lands_at_its_clock_time(tmp_path):
    rec, clock, mic, system = make(tmp_path)
    rec.start()
    run(rec, clock, 1.0, mic)
    run(rec, clock, 1.0, mic, system)
    result = rec.stop()

    sys_data = read(result.system_path)
    first_sound = int(np.argmax(np.abs(sys_data) > 0.01))
    assert abs(first_sound - TARGET_RATE) <= 2
    assert np.all(sys_data[: TARGET_RATE - SLACK] == 0)
    assert len(sys_data) == len(read(result.mic_path))


def test_after_silence_the_computers_sound_does_not_come_after_its_echo_in_the_microphone(tmp_path):
    """The clock of the sound card is slow, so both tracks lag the PC's clock a little more all the time."""
    rec, clock, mic, system = make(tmp_path)
    slow = 0.97
    rec.start()
    for step in range(60):
        clock.t += STEP_S
        mic.feed(STEP_S * slow)
        if step >= 40:
            system.feed(STEP_S * slow)
        rec.step()
    result = rec.stop()

    played = int(np.argmax(np.abs(read(result.system_path)) > 0.01))
    # The microphone has that moment 60 ms before the clock's 2 seconds, and so must the computer's track.
    assert abs(played - 40 * STEP_S * slow * TARGET_RATE) <= 0.005 * TARGET_RATE


def test_sound_that_arrives_a_moment_late_leaves_no_hole_and_moves_nothing(tmp_path):
    rec, clock, mic, system = make(tmp_path)
    rec.start()
    for step in range(60):
        clock.t += STEP_S
        for source, late in ((mic, 35), (system, 20)):
            # Nothing, then the late part, and one poll later the rest too.
            source.feed({late: 0, late + 2: 2 * STEP_S}.get(step, STEP_S))
        rec.step()
    result = rec.stop()

    for path in (result.mic_path, result.system_path):
        assert np.all(read(path)[: 3 * TARGET_RATE - SLACK] != 0)


def tone(first, count, rate=TARGET_RATE):
    """A sound that is never the same twice, so that every moment of it can be found again."""
    at = np.arange(first, first + count) / rate
    return (0.4 * np.sin(2 * np.pi * (200 * at + 40 * at**2))).astype(np.float32)


class HeldBackSource:
    """Hears a sound all the time. `arrives` holds it back: a list of (time, delivered up to then), where None
    is everything. After a quarter of a second it delivers `lag` later, as when its clock is slow."""

    def __init__(self, clock, arrives=(), rate=TARGET_RATE, starts=0.0, lag=0.0):
        self.clock, self.arrives, self.rate, self.lag = clock, arrives, rate, lag
        self.began = clock.t
        self.sent = round(starts * rate)

    def open(self):
        return self.rate

    def close(self):
        pass

    def read(self):
        now = self.clock.t - self.began
        everything = heard = now - self.lag if now > 0.25 else now
        for time_, up_to in self.arrives:
            if now >= time_ - 1e-6:
                heard = everything if up_to is None else up_to
        upto = max(self.sent, round(heard * self.rate))
        block = tone(self.sent, upto - self.sent, self.rate)
        self.sent = upto
        return block


def record_held_back(tmp_path, seconds=6.0, mic=None, system=None):
    clock = FakeClock()
    sources = [HeldBackSource(clock, **(options or {})) for options in (mic, system)]
    rec = Recorder(tmp_path / "rec", *sources, clock=clock, poll_interval=None)
    rec.start()
    for _ in range(round(seconds / STEP_S)):
        clock.t += STEP_S
        rec.step()
    result = rec.stop()
    return read(result.mic_path), read(result.system_path)


def assert_heard(track, first_s, last_s):
    first, last = round(first_s * TARGET_RATE), round(last_s * TARGET_RATE)
    assert np.allclose(track[first:last], tone(first, last - first), atol=0.01)


@pytest.mark.parametrize("rate", [TARGET_RATE, 44_100, 48_000])
@pytest.mark.parametrize("lag", [0.0, 0.06])
@pytest.mark.parametrize("stall", [0.1, 0.15, 0.2, 0.3, 0.5, 1.0, 2.0, 3.5])
@pytest.mark.parametrize("track", ["mic", "system"])
def test_sound_held_back_by_a_stall_is_kept_at_its_own_time(tmp_path, track, stall, lag, rate):
    held = {"arrives": [(1.5, 1.5 - lag), (1.5 + stall, None)], "lag": lag, "rate": rate}
    other = {"lag": lag, "rate": rate}
    tracks = record_held_back(tmp_path, **{"mic": other, "system": other} | {track: held})
    assert len(tracks[0]) == len(tracks[1])
    # A little of the last moment is still in the device and the filter when the recording stops.
    for samples in tracks:
        assert_heard(samples, 0.0, 5.8)


@pytest.mark.parametrize(
    "parts",
    [
        [(3.0, 1.9), (3.05, 2.4), (3.1, None)],  # in three large parts
        [(2.2, 1.6), (2.6, 1.7), (3.0, None)],  # a little now and then, silence between them
        [(3.0 + n * STEP_S, 1.0 + n * 0.1) for n in range(40)] + [(5.0, None)],  # twice as fast
    ],
)
@pytest.mark.parametrize("track", ["mic", "system"])
def test_sound_held_back_can_come_in_parts(tmp_path, track, parts):
    tracks = record_held_back(tmp_path, **{track: {"arrives": [(1.0, 1.0), *parts]}})
    for samples in tracks:
        assert_heard(samples, 0.0, 5.8)


def test_the_computers_sound_can_be_held_back_after_silence(tmp_path):
    # Nothing plays before 2 s. The device stalls half a second into the sound.
    held = {"arrives": [(2.5, 2.5), (3.5, None)], "starts": 2.0}
    mic, system = record_held_back(tmp_path, system=held)
    assert not system[: 2 * TARGET_RATE - 1].any()
    assert_heard(system, 2.0, 5.8)
    assert_heard(mic, 0.0, 5.8)


def test_two_stalls_shortly_after_each_other_lose_nothing(tmp_path):
    held = {"arrives": [(1.0, 1.0), (2.0, None), (2.5, 2.5), (3.2, None)]}
    for samples in record_held_back(tmp_path, mic=held, system=held):
        assert_heard(samples, 0.0, 5.8)


def test_sound_a_device_lost_in_a_stall_stays_silence_and_the_rest_keeps_its_time(tmp_path):
    rec, clock, mic, system = make(tmp_path)
    rec.start()
    run(rec, clock, 1.0, mic, system)
    run(rec, clock, 1.0, mic)
    # Of the second of the stall, the device kept the last 0.4 s.
    system.feed(0.4 - STEP_S)
    run(rec, clock, 1.0, mic, system)
    result = rec.stop()
    heard = read(result.system_path)
    begins = 2.0 + STEP_S - 0.4
    assert np.all(heard[: TARGET_RATE - SLACK] != 0)
    assert not heard[TARGET_RATE + SLACK : round((begins - SLACK_S) * TARGET_RATE)].any()
    assert np.all(heard[round((begins + 0.01) * TARGET_RATE) : 3 * TARGET_RATE - SLACK] != 0)


def test_sound_of_a_pause_that_comes_late_is_not_put_before_it(tmp_path):
    rec, clock, mic, system = make(tmp_path)
    rec.start()
    run(rec, clock, 1.0, mic, system)
    run(rec, clock, 0.5, system)
    rec.pause()
    run(rec, clock, 2.0, system)
    rec.resume()
    run(rec, clock, 0.5, system)
    # The microphone held back 3 s: half a second before the pause, the pause, and half a second after it.
    mic.feed(3.0)
    run(rec, clock, 1.0, mic, system)
    result = rec.stop()

    heard = read(result.mic_path)
    assert not heard[TARGET_RATE + SLACK : round(1.5 * TARGET_RATE)].any()
    assert np.all(heard[round(1.5 * TARGET_RATE) : round(3.0 * TARGET_RATE) - SLACK] != 0)


def test_sound_after_a_short_quiet_spell_gets_no_hole(tmp_path):
    rec, clock, mic, system = make(tmp_path)
    rec.start()
    run(rec, clock, 1.0, mic, system)
    # From here on both lag the clock by 80 ms. The computer plays nothing from 2.00 to 2.09.
    for step in range(20, 80):
        clock.t += STEP_S
        mic.feed({20: 0.0, 21: 0.02}.get(step, STEP_S))
        system.feed({20: 0.0, 21: 0.02, 41: 0.03, 42: 0.0, 43: 0.03}.get(step, STEP_S))
        rec.step()
    heard = read(rec.stop().system_path)
    quiet = np.flatnonzero(heard[: 4 * TARGET_RATE - 2 * SLACK] == 0)
    # Only the quiet spell itself may be silent.
    assert np.all(np.diff(quiet) == 1)
    assert abs(quiet[0] - 2.0 * TARGET_RATE) <= 0.01 * TARGET_RATE
    assert abs(quiet[-1] - 2.09 * TARGET_RATE) <= 0.01 * TARGET_RATE


def test_a_read_that_takes_long_moves_nothing_that_is_in_its_place(tmp_path):
    rec, clock, mic, system = make(tmp_path)
    rec.start()
    run(rec, clock, 1.0, mic)
    run(rec, clock, 1.0, mic, system)
    take = system.read

    def slow_read():
        clock.t += 0.3
        for source in (mic, system):
            source.feed(0.3)
        system.read = take
        return take()

    system.read = slow_read
    run(rec, clock, 1.0, mic, system)
    result = rec.stop()

    heard = read(result.system_path)
    assert len(heard) == len(read(result.mic_path))
    assert abs(int(np.argmax(heard != 0)) - TARGET_RATE) <= 2
    assert np.all(heard[TARGET_RATE + 2 : round(3.3 * TARGET_RATE) - SLACK] != 0)


@pytest.mark.parametrize("end", ["pause", "stop"])
def test_a_read_that_takes_long_at_the_end_keeps_its_sound(tmp_path, end):
    rec, clock, mic, system = make(tmp_path)
    rec.start()
    run(rec, clock, 1.0, mic, system)
    take = mic.read

    def slow_read():
        clock.t += 0.5
        for source in (mic, system):
            source.feed(0.5)
        mic.read = take
        return take()

    mic.read = slow_read
    if end == "pause":
        rec.pause()
        rec.resume()
        run(rec, clock, 1.0, mic, system)
    result = rec.stop()

    seconds = 2.5 if end == "pause" else 1.5
    assert result.duration_ms == pytest.approx(seconds * 1000, abs=100)
    for path in (result.mic_path, result.system_path):
        assert np.all(read(path)[: round(seconds * TARGET_RATE) - SLACK] != 0)


def test_sound_from_after_the_pc_slept_moves_nothing_from_before(tmp_path):
    rec, clock, mic, system = make(tmp_path)
    rec.start()
    run(rec, clock, 1.0, mic)
    run(rec, clock, 2.0, mic, system)
    clock.t += 3600
    system.feed(0.8)
    run(rec, clock, 1.0, mic, system)
    heard = read(rec.stop().system_path)
    assert abs(int(np.argmax(heard != 0)) - TARGET_RATE) <= 2


@pytest.mark.parametrize(
    "parts",
    [
        [(2.2, 2.12)],  # one short sound, while the microphone stalls
        [(3.0, None)],
        [(2.5, 2.3), (2.55, None)],
    ],
)
@pytest.mark.parametrize("mic_stalls", [False, True])
def test_the_computers_sound_never_comes_after_its_echo_when_devices_stall(tmp_path, parts, mic_stalls):
    # Both lag by 80 ms. The computer is quiet for 2 s, and its first sound is held back.
    mic = {"lag": 0.08, "arrives": [(1.8, 1.72), (2.4, None)] if mic_stalls else []}
    system = {"lag": 0.08, "starts": 2.0, "arrives": [(0.0, 2.0), *parts]}
    heard, played = record_held_back(tmp_path, mic=mic, system=system)
    assert_heard(heard, 0.0, 5.8)
    began = int(np.argmax(np.abs(played) > 0.01))
    assert -SLACK - 5 <= began - 2 * TARGET_RATE <= 0.005 * TARGET_RATE


@pytest.mark.parametrize("partial", [0, 7])
def test_late_sound_that_cannot_be_saved_leaves_the_sound_before_it_as_it_was(tmp_path, partial):
    rec, clock, mic, system = make(tmp_path)
    rec.start()
    run(rec, clock, 1.0, mic, system)
    run(rec, clock, 1.0, system)
    # A second stall just before, so that there is more silence that late sound could go into.
    run(rec, clock, 0.3, mic, system)
    run(rec, clock, 0.5, system)
    restore = fail_writes(rec, 0, partial=partial)
    mic.feed(0.5)
    run(rec, clock, STEP_S, mic, system)
    assert rec.status().save_problem == "other"
    restore()
    mic.feed(0.4)
    run(rec, clock, 1.0, mic, system)
    assert rec.status().save_problem is None
    result = rec.stop()

    heard = read(result.mic_path)
    assert len(heard) == len(read(result.system_path))
    assert np.allclose(heard[: TARGET_RATE - SLACK], 0.5, atol=1e-3)
    assert np.all(heard[round(2.02 * TARGET_RATE) : round(2.3 * TARGET_RATE) - SLACK] > 0.4)
    # Nothing was put into the gap of the stall that could not be saved.
    assert not heard[round(2.31 * TARGET_RATE) : round(2.7 * TARGET_RATE)].any()
    assert np.allclose(heard[-TARGET_RATE + 2 * SLACK : -SLACK], 0.5, atol=1e-3)


@pytest.mark.parametrize("drift", [-0.002, -0.0002, 0.0002, 0.002])
def test_a_stall_of_a_device_with_a_clock_of_its_own_loses_nothing(tmp_path, drift):
    rec, clock, mic, system = make(tmp_path)
    rec.start()
    for step in range(2400):
        clock.t += STEP_S
        mic.feed(STEP_S * (1 + drift))
        if step == 2320:
            system.feed(21 * STEP_S)
        elif not 2300 <= step < 2320:
            system.feed(STEP_S * (1 + drift))
        rec.step()
    result = rec.stop()
    mic_data, sys_data = read(result.mic_path), read(result.system_path)
    assert abs(len(sys_data) - 120 * TARGET_RATE) <= SLACK
    stalled = slice(round(114.5 * TARGET_RATE), round(116.5 * TARGET_RATE))
    # What is missing, a slow clock has not delivered: 0.2 percent of a second or two.
    for samples in (mic_data, sys_data):
        assert np.sum(samples[stalled] == 0) <= 0.005 * TARGET_RATE


def test_system_that_never_delivers_still_gets_a_full_length_silent_track(tmp_path):
    rec, clock, mic, system = make(tmp_path)
    rec.start()
    run(rec, clock, 3.0, mic)
    result = rec.stop()

    sys_data = read(result.system_path)
    assert len(sys_data) == len(read(result.mic_path)) >= 3 * TARGET_RATE - SLACK
    assert not sys_data.any()


def test_paused_time_is_cut_from_both_tracks_and_audio_meanwhile_is_dropped(tmp_path):
    rec, clock, mic, system = make(tmp_path)
    rec.start()
    run(rec, clock, 1.0, mic, system)
    rec.pause()
    paused_at = rec.status().elapsed_ms
    run(rec, clock, 5.0, mic, system)
    assert rec.status().state == "paused"
    assert rec.status().elapsed_ms == paused_at
    rec.resume()
    run(rec, clock, 1.0, mic, system)
    result = rec.stop()

    mic_data, sys_data = read(result.mic_path), read(result.system_path)
    assert len(mic_data) == len(sys_data)
    assert abs(len(mic_data) - 2 * TARGET_RATE) <= SLACK
    assert abs(result.duration_ms - 2000) <= 100


def test_stop_while_paused_keeps_only_recorded_time(tmp_path):
    rec, clock, mic, system = make(tmp_path)
    rec.start()
    run(rec, clock, 1.0, mic, system)
    rec.pause()
    clock.t += 30
    result = rec.stop()
    assert abs(result.duration_ms - 1000) <= 100


def test_lost_system_device_is_padded_and_reopened_while_mic_continues(tmp_path):
    rec, clock, mic, system = make(tmp_path)
    rec.start()
    run(rec, clock, 1.0, mic, system)

    system.lost = True
    system.failing_opens = 2
    run(rec, clock, 0.2, mic, system)
    status = rec.status()
    assert status.mic_active and not status.system_active

    run(rec, clock, 3.0, mic, system)
    assert rec.status().system_active
    assert system.opens == 2 and system.closes == 1
    result = rec.stop()

    mic_data, sys_data = read(result.mic_path), read(result.system_path)
    assert len(mic_data) == len(sys_data)
    assert np.allclose(mic_data[: 4 * TARGET_RATE - SLACK], 0.5, atol=1e-3)
    gap = sys_data[int(1.1 * TARGET_RATE) : int(1.5 * TARGET_RATE)]
    assert not gap.any()
    assert np.allclose(sys_data[-TARGET_RATE // 2 - SLACK : -SLACK], -0.25, atol=1e-3)


def test_retries_back_off_instead_of_reopening_every_poll(tmp_path):
    rec, clock, mic, system = make(tmp_path)
    system.failing_opens = 1000
    rec.start()
    run(rec, clock, 10.0, mic)
    attempts = 1000 - system.failing_opens
    # 0.5, 1, 2, 4, 5, 5 ... seconds apart, so about six tries in ten seconds, not two hundred
    assert 4 <= attempts <= 8
    assert not rec.status().system_active
    result = rec.stop()
    assert len(read(result.system_path)) == len(read(result.mic_path))


def test_mic_unavailable_at_start_records_system_and_recovers(tmp_path):
    rec, clock, mic, system = make(tmp_path)
    mic.failing_opens = 1
    rec.start()
    assert not rec.status().mic_active and rec.status().system_active
    run(rec, clock, 2.0, mic, system)
    assert rec.status().mic_active
    result = rec.stop()
    mic_data = read(result.mic_path)
    assert not mic_data[: int(0.45 * TARGET_RATE)].any()
    assert np.allclose(mic_data[int(0.6 * TARGET_RATE) : int(1.8 * TARGET_RATE)], 0.5, atol=1e-3)


def test_track_running_ahead_of_the_clock_is_capped(tmp_path):
    rec, clock, mic, system = make(tmp_path)
    rec.start()
    for _ in range(40):
        clock.t += STEP_S
        mic.feed(STEP_S * 1.1)
        system.feed(STEP_S)
        rec.step()
    result = rec.stop()
    assert len(read(result.mic_path)) == len(read(result.system_path)) <= 2 * TARGET_RATE + SLACK


def test_device_rate_and_channels_are_converted(tmp_path):
    mic = FakeSource(rate=48_000, channels=2, value=0.5)
    system = FakeSource(rate=44_100, channels=6, value=0.3)
    rec, clock, mic, system = make(tmp_path, mic, system)
    rec.start()
    run(rec, clock, 1.0, mic, system)
    result = rec.stop()
    assert len(read(result.mic_path)) == len(read(result.system_path))
    assert np.allclose(read(result.system_path)[100:15000], 0.3, atol=1e-3)


def test_resampling_48k_stereo_to_16k_mono_keeps_length_and_signal(tmp_path):
    t = np.arange(48_000) / 48_000
    tone = 0.5 * np.sin(2 * np.pi * 440 * t)
    stereo = np.stack([tone, np.zeros_like(tone)], axis=1).astype(np.float32)
    writer = TrackWriter(tmp_path / "x.wav")
    for start in range(0, len(stereo), 1013):
        writer.write(stereo[start : start + 1013], 48_000)
    writer.close()

    data = read(tmp_path / "x.wav")
    assert abs(len(data) - TARGET_RATE) <= 1
    expected = 0.25 * np.sin(2 * np.pi * 440 * np.arange(len(data)) / TARGET_RATE)
    assert np.max(np.abs(data - expected)) < 0.01


def converted(path, samples, rate, block=None):
    writer = TrackWriter(path)
    for start in range(0, len(samples), block or len(samples)):
        writer.write(samples[start : start + (block or len(samples))], rate)
    writer.close()
    return read(path)


def loudness_db(samples, tone):
    middle = samples[1000:-1000]
    # Nothing at all would be minus infinity.
    return 20 * np.log10(max(np.sqrt(np.mean(middle**2)), 1e-9) / np.sqrt(np.mean(tone**2)))


@pytest.mark.parametrize("rate", [22_050, 24_000, 44_100, 48_000, 96_000])
def test_tones_the_lower_rate_cannot_hold_do_not_fold_back(tmp_path, rate):
    at = np.arange(rate) / rate
    for hertz in (8_100, 8_500, *range(9_000, rate // 2, 1_000)):
        tone = (0.5 * np.sin(2 * np.pi * hertz * at)).astype(np.float32)
        assert loudness_db(converted(tmp_path / "x.wav", tone, rate), tone) < -40, hertz


@pytest.mark.parametrize("rate", [22_050, 24_000, 44_100, 48_000, 96_000])
def test_speech_stays_as_loud_at_a_lower_rate(tmp_path, rate):
    at = np.arange(rate) / rate
    # Drawing straight lines between samples dulls the top a little when there are few of them.
    for hertz in (100, 300, 1_000, 3_000) if rate < 44_100 else (100, 300, 1_000, 3_000, 6_000):
        tone = (0.5 * np.sin(2 * np.pi * hertz * at)).astype(np.float32)
        assert abs(loudness_db(converted(tmp_path / "x.wav", tone, rate), tone)) < 1, hertz


@pytest.mark.parametrize("rate", [44_100, 48_000])
@pytest.mark.parametrize("block", [1, 7, 97, 480, 2_401])
def test_small_blocks_give_the_same_sound_as_one(tmp_path, rate, block):
    noise = np.random.default_rng(1).normal(0, 0.1, rate // 4).astype(np.float32)
    whole = converted(tmp_path / "whole.wav", noise, rate)
    parts = converted(tmp_path / "parts.wav", noise, rate, block)
    assert len(whole) == len(parts) == TARGET_RATE // 4
    assert np.max(np.abs(whole - parts)) < 1e-4


@pytest.mark.parametrize("quiet_first", [False, True])
def test_tracks_from_devices_with_different_rates_stay_in_step(tmp_path, quiet_first):
    # The same click reaches a 16 kHz microphone and the computer's sound at 48 kHz.
    tracks = []
    for rate in (16_000, 48_000):
        writer = TrackWriter(tmp_path / f"{rate}.wav")
        sound = np.zeros(rate, dtype=np.float32)
        sound[rate // 2 : rate // 2 + rate // 1000] = 0.5
        for start in range(0, rate, rate // 20):
            end_at = round((start / rate + 0.05) * TARGET_RATE)
            # After a quiet spell the recorder says where the first block ends.
            placed = end_at if quiet_first and start == rate // 20 * 9 else None
            if not quiet_first or end_at >= TARGET_RATE // 2:
                writer.write(sound[start : start + rate // 20], rate, end_at=placed, limit=end_at + 1600)
        writer.pad_to(TARGET_RATE)
        writer.close()
        tracks.append(read(tmp_path / f"{rate}.wav"))
    low, high = tracks
    assert len(low) == len(high) == TARGET_RATE
    assert abs(int(np.argmax(np.correlate(high, low, "full"))) - (TARGET_RATE - 1)) <= 1


def test_a_file_whose_rate_changes_keeps_all_its_sound(tmp_path):
    writer = TrackWriter(tmp_path / "x.wav")
    writer.write(np.full(24_000, 0.5, dtype=np.float32), 48_000)
    writer.write(np.full(22_050, 0.5, dtype=np.float32), 44_100)
    writer.close()
    assert abs(len(read(tmp_path / "x.wav")) - TARGET_RATE) <= 1


def test_a_recording_is_not_longer_than_its_clock(tmp_path):
    writer = TrackWriter(tmp_path / "x.wav")
    writer.write(np.full(4_800, 0.5, dtype=np.float32), 48_000, limit=TARGET_RATE)
    before = writer.frames
    writer.close()
    assert len(read(tmp_path / "x.wav")) == before


def test_resampler_at_target_rate_passes_samples_through():
    block = np.linspace(-1, 1, 1000, dtype=np.float32)
    resampler = LinearResampler(TARGET_RATE)
    out = np.concatenate([resampler.process(block[:333]), resampler.process(block[333:])])
    assert np.allclose(out, block)


def test_resampler_handles_blocks_shorter_than_one_output_step():
    resampler = LinearResampler(48_000)
    out = [resampler.process(np.ones(1, dtype=np.float32)) for _ in range(300)]
    assert sum(len(o) for o in out) == 100


def test_invalid_state_transitions_raise(tmp_path):
    rec, clock, mic, system = make(tmp_path)
    for action in (rec.pause, rec.resume, rec.stop):
        with pytest.raises(RecorderStateError, match="idle"):
            action()
    rec.start()
    with pytest.raises(RecorderStateError):
        rec.start()
    with pytest.raises(RecorderStateError):
        rec.resume()
    rec.pause()
    with pytest.raises(RecorderStateError):
        rec.pause()
    rec.stop()
    for action in (rec.start, rec.pause, rec.resume, rec.stop):
        with pytest.raises(RecorderStateError, match="stopped"):
            action()


def test_status_reports_state_elapsed_and_sources(tmp_path):
    rec, clock, mic, system = make(tmp_path)
    assert rec.status().state == "idle"
    assert not rec.status().mic_active
    rec.start()
    run(rec, clock, 1.5, mic, system)
    status = rec.status()
    assert status.state == "recording" and status.elapsed_ms == 1500
    assert status.mic_active and status.system_active
    rec.stop()
    status = rec.status()
    assert status.state == "stopped" and not status.mic_active and not status.system_active


def test_stop_closes_files_and_sources_so_they_can_be_deleted(tmp_path):
    rec, clock, mic, system = make(tmp_path)
    rec.start()
    run(rec, clock, 0.5, mic, system)
    result = rec.stop()

    info = sf.info(result.mic_path)
    assert (info.samplerate, info.channels, info.subtype) == (TARGET_RATE, 1, "PCM_16")
    assert not mic.is_open and not system.is_open
    result.mic_path.unlink()
    result.system_path.unlink()
    assert not any((tmp_path / "rec").iterdir())


def test_threaded_poll_is_off_when_poll_interval_is_none(tmp_path):
    rec, clock, mic, system = make(tmp_path)
    rec.start()
    assert rec._thread is None
    rec.stop()


def test_find_device_prefers_exact_name_then_case_insensitive_part():
    devices = [{"name": "Headset Microphone (USB)"}, {"name": "Microphone"}]
    assert find_device(devices, "Microphone") is devices[1]
    assert find_device(devices, "headset") is devices[0]
    assert find_device(devices, "Webcam") is None


def test_levels_follow_the_loudness_of_each_source_and_fall_after_it(tmp_path):
    rec, clock, mic, system = make(tmp_path, system=FakeSource(value=0.001))
    assert rec.levels() is None
    rec.start()
    run(rec, clock, 0.5, mic, system)
    levels = rec.levels()
    assert levels.mic.level == pytest.approx(1 + 20 * np.log10(0.5) / 60, abs=0.01)
    assert levels.system.level == pytest.approx(1 + 20 * np.log10(0.001) / 60, abs=0.01)
    assert levels.mic.signal and levels.system.signal

    run(rec, clock, 0.2)
    assert levels.mic.level - 0.35 < rec.levels().mic.level < levels.mic.level
    run(rec, clock, 1.0)
    assert rec.levels().mic.level == 0.0
    rec.stop()
    assert rec.levels() is None


def test_a_source_without_sound_for_five_seconds_has_no_signal(tmp_path):
    rec, clock, mic, system = make(tmp_path, mic=FakeSource(value=0.0))
    rec.start()
    run(rec, clock, 4.0, mic, system)
    assert rec.levels().mic.signal
    run(rec, clock, 1.5, mic, system)
    levels = rec.levels()
    assert not levels.mic.signal and levels.mic.level == 0.0
    assert levels.system.signal


def test_a_lost_source_has_no_signal_and_a_paused_recording_shows_quiet_meters(tmp_path):
    rec, clock, mic, system = make(tmp_path)
    rec.start()
    run(rec, clock, 1.0, mic, system)
    system.lost = True
    system.failing_opens = 1000
    run(rec, clock, 10.0, mic, system)
    assert rec.levels().system.signal
    run(rec, clock, 6.0, mic, system)
    assert not rec.levels().system.signal and rec.levels().mic.signal

    rec.pause()
    paused = rec.levels()
    assert (paused.mic.level, paused.mic.signal, paused.system.signal) == (0.0, True, True)
    run(rec, clock, 10.0, mic)
    rec.resume()
    # Time in the pause does not count as silence.
    assert rec.levels().mic.signal
    rec.stop()


def test_call_quiet_counts_from_the_last_computer_audio_once_a_call_was_heard(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "CALL_SOUND_S", 2.0)
    rec, clock, mic, system = make(tmp_path)
    assert rec.call_quiet_s() is None
    rec.start()
    # A short sound is not a call, however long the silence after it.
    run(rec, clock, 1.0, mic, system)
    run(rec, clock, 30.0, mic)
    assert rec.call_quiet_s() is None
    run(rec, clock, 1.5, mic, system)
    assert rec.call_quiet_s() == pytest.approx(0.0, abs=0.2)
    run(rec, clock, 20.0, mic)
    assert rec.call_quiet_s() == pytest.approx(20.0, abs=0.2)

    rec.pause()
    assert rec.call_quiet_s() is None
    run(rec, clock, 60.0, mic)
    rec.resume()
    # Time in the pause does not count.
    assert rec.call_quiet_s() == pytest.approx(0.0, abs=0.2)
    system.lost = True
    system.failing_opens = 1000
    run(rec, clock, 10.0, mic)
    assert rec.call_quiet_s() is None
    # Nor does the time the device was lost.
    system.failing_opens = 0
    run(rec, clock, 6.0, mic)
    assert rec.call_quiet_s() < 6.0
    rec.stop()
    assert rec.call_quiet_s() is None


def test_the_time_the_pc_slept_is_no_quiet_time_in_a_call(tmp_path, monkeypatch):
    """Or waking the PC would stop a recording that ends after some quiet minutes."""
    monkeypatch.setattr(core, "CALL_SOUND_S", 2.0)
    rec, clock, mic, system = make(tmp_path)
    rec.start()
    run(rec, clock, 3.0, mic, system)
    run(rec, clock, 4.0, mic)
    clock.t += 3600
    # Asked before the recorder has looked again, and after.
    assert rec.call_quiet_s() == pytest.approx(4.0, abs=0.2)
    rec.step()
    assert rec.call_quiet_s() == pytest.approx(4.0, abs=0.2)
    run(rec, clock, 2.0, mic)
    assert rec.call_quiet_s() == pytest.approx(6.0, abs=0.2)
    assert rec.levels().system.signal
    rec.stop()


def fail_writes(rec, track, *, partial=0):
    """Makes the track's file refuse blocks, after taking `partial` samples of each, until undone."""
    file = rec._tracks[track].writer._file
    real = file.write

    def refuse(data):
        if partial:
            real(data[:partial])
        raise OSError(28, "No space left on device")

    file.write = refuse
    return lambda: setattr(file, "write", real)


@pytest.mark.parametrize("partial", [0, 7])
def test_a_failed_save_is_reported_and_recording_goes_on_in_time(tmp_path, partial):
    rec, clock, mic, system = make(tmp_path)
    rec.start()
    run(rec, clock, 1.0, mic, system)
    restore = fail_writes(rec, 0, partial=partial)
    run(rec, clock, 1.0, mic, system)
    assert rec.status().save_problem == "other"
    assert rec.status().state == "recording"
    restore()
    run(rec, clock, 1.0, mic, system)
    assert rec.status().save_problem is None
    result = rec.stop()

    mic_data, sys_data = read(result.mic_path), read(result.system_path)
    assert len(mic_data) == len(sys_data)
    assert abs(len(mic_data) - 3 * TARGET_RATE) <= SLACK
    assert np.allclose(mic_data[: TARGET_RATE - SLACK], 0.5, atol=1e-3)
    assert not mic_data[TARGET_RATE + SLACK : 2 * TARGET_RATE - SLACK].any()
    assert np.allclose(mic_data[2 * TARGET_RATE + SLACK : 3 * TARGET_RATE - SLACK], 0.5, atol=1e-3)
    # The track that could be saved has no gap.
    assert np.allclose(sys_data[: 3 * TARGET_RATE - SLACK], -0.25, atol=1e-3)


def test_a_failed_save_on_a_full_disk_says_so_and_is_logged_once(tmp_path, monkeypatch, caplog):
    rec, clock, mic, system = make(tmp_path)
    rec.start()
    monkeypatch.setattr(core.shutil, "disk_usage", lambda path: core.shutil._ntuple_diskusage(10, 10, 0))
    fail_writes(rec, 0)
    run(rec, clock, 1.0, mic, system)
    assert rec.status().save_problem == "disk_full"
    assert sum("not being saved" in r.getMessage() for r in caplog.records) == 1


@pytest.mark.parametrize("pause_first", [False, True])
def test_stop_keeps_what_was_saved_when_the_disk_stays_full(tmp_path, pause_first):
    rec, clock, mic, system = make(tmp_path)
    rec.start()
    run(rec, clock, 1.0, mic, system)
    fail_writes(rec, 0)
    fail_writes(rec, 1)
    run(rec, clock, 1.0, mic, system)
    if pause_first:
        rec.pause()
        assert rec.status().state == "paused"
    result = rec.stop()
    assert rec.status().state == "stopped" and rec.status().save_problem is None
    assert abs(result.duration_ms - 1000) <= 100
    assert abs(len(read(result.mic_path)) - TARGET_RATE) <= SLACK


def test_an_unexpected_error_does_not_end_the_recording_thread(tmp_path, monkeypatch):
    rec = Recorder(tmp_path / "rec", FakeSource(), FakeSource(), poll_interval=0.001)
    calls = []
    recovered = threading.Event()

    def poll(now):
        calls.append(now)
        if len(calls) == 1:
            raise RuntimeError("boom")
        recovered.set()

    monkeypatch.setattr(rec, "_poll", poll)
    rec.start()
    assert recovered.wait(5)
    rec.stop()


def test_the_garbage_collector_does_not_hold_up_a_recording(tmp_path):
    """It goes through everything that exists, and no sound is taken in meanwhile (#576)."""
    existing = [[] for _ in range(1000)]

    def seen():
        return {id(o) for o in existing} & {id(o) for o in gc.get_objects()}

    for name in ("first", "second"):
        rec = Recorder(tmp_path / name, FakeSource(), FakeSource(), poll_interval=0.001)
        polled = threading.Event()
        rec._poll = lambda now, polled=polled: polled.set()
        rec.start()
        try:
            assert polled.wait(5)
            assert not seen()
        finally:
            rec.stop()
        assert len(seen()) == len(existing)


def test_time_the_pc_slept_is_left_out_of_the_recording(tmp_path):
    rec, clock, mic, system = make(tmp_path)
    rec.start()
    run(rec, clock, 1.0, mic, system)
    clock.t += 8 * 3600
    run(rec, clock, 1.0, mic, system)
    result = rec.stop()
    assert result.duration_ms == pytest.approx(2000, abs=100)
    assert len(read(result.mic_path)) == len(read(result.system_path)) <= 2.1 * TARGET_RATE
    (slept,) = rec.sleeps()
    assert slept.at_ms == pytest.approx(1000, abs=100)
    assert slept.slept_ms == pytest.approx(8 * 3600_000, abs=100)
    assert (datetime.now(UTC) - slept.began).total_seconds() == pytest.approx(8 * 3600, abs=30)


@pytest.mark.skipif(sys.platform != "linux", reason="elsewhere the ordinary clock counts")
def test_the_recorders_clock_goes_on_while_the_pc_sleeps(tmp_path, monkeypatch):
    monkeypatch.setattr(core.time, "clock_gettime", {time.CLOCK_BOOTTIME: 1234.5}.get)
    assert core.pc_clock() == 1234.5
    assert Recorder(tmp_path, FakeSource(), FakeSource())._clock is core.pc_clock


def test_a_stall_shorter_than_sleep_is_still_padded(tmp_path):
    rec, clock, mic, system = make(tmp_path)
    rec.start()
    run(rec, clock, 1.0, mic, system)
    clock.t += core.ASLEEP_S - 1
    rec.step()
    assert rec.stop().duration_ms == pytest.approx((core.ASLEEP_S) * 1000, abs=100)


def test_a_long_pause_does_not_count_as_sleep_after_resuming(tmp_path):
    rec, clock, mic, system = make(tmp_path)
    rec.start()
    run(rec, clock, 1.0, mic, system)
    rec.pause()
    clock.t += 3600
    rec.resume()
    run(rec, clock, 1.0, mic, system)
    assert rec.stop().duration_ms == pytest.approx(2000, abs=100)
    assert rec.sleeps() == ()


def test_a_slow_reopen_of_one_source_cuts_nothing_from_the_other(tmp_path):
    rec, clock, mic, system = make(tmp_path)
    rec.start()
    run(rec, clock, 1.0, mic, system)
    mic.lost = True

    def slow_open():
        # The system goes on delivering while the microphone does not answer.
        clock.t += 1.0
        system.feed(1.0)
        raise core.DeviceLost("no answer")

    mic.open = slow_open
    run(rec, clock, 2.0, system)
    result = rec.stop()

    heard = read(result.system_path)
    assert len(heard) >= 3 * TARGET_RATE
    assert np.allclose(heard[:-SLACK], -0.25, atol=1e-3)


def test_a_slow_close_of_one_source_cuts_nothing_from_the_other(tmp_path):
    rec, clock, mic, system = make(tmp_path)
    rec.start()
    run(rec, clock, 1.0, mic, system)
    mic.lost = True
    mic.failing_opens = 99

    def slow_close():
        clock.t += 2.0
        system.feed(2.0)

    mic.close = slow_close
    run(rec, clock, 1.0, system)
    result = rec.stop()

    heard = read(result.system_path)
    assert len(heard) >= 4 * TARGET_RATE
    assert np.allclose(heard[:-SLACK], -0.25, atol=1e-3)


@pytest.mark.parametrize("slow", ["close", "open"])
def test_a_slow_device_at_a_pause_cuts_nothing_after_it(tmp_path, slow):
    rec, clock, mic, system = make(tmp_path)
    rec.start()
    run(rec, clock, 1.0, mic, system)
    mic.lost = True

    def answer_slowly():
        clock.t += 2.0
        raise core.DeviceLost("no answer")

    if slow == "open":
        # Lost and closed, and due to be opened again at the pause.
        run(rec, clock, core.RETRY_FIRST_S, system)
        clock.t += 2 * STEP_S
        system.feed(2 * STEP_S)
    setattr(mic, slow, answer_slowly)
    rec.pause()
    before = rec.status().elapsed_ms
    setattr(mic, slow, lambda: TARGET_RATE)
    rec.resume()
    run(rec, clock, 2.0, system)
    result = rec.stop()

    heard = read(result.system_path)
    assert result.duration_ms == pytest.approx(before + 2000, abs=100)
    assert np.allclose(heard[:-SLACK], -0.25, atol=1e-3)


def test_the_pc_sleeps_while_a_lost_source_is_closed(tmp_path):
    rec, clock, mic, system = make(tmp_path)
    rec.start()
    run(rec, clock, 1.0, mic, system)
    mic.lost = True
    mic.failing_opens = 99

    def sleep():
        clock.t += 3600

    mic.close = sleep
    run(rec, clock, 2.0, system)
    result = rec.stop()
    assert result.duration_ms == pytest.approx(3000, abs=100)
    assert np.allclose(read(result.system_path)[:-SLACK], -0.25, atol=1e-3)


class FakePyAudio:
    """PortAudio with one microphone and one output, which fails when two threads use it at once."""

    in_use = threading.Lock()
    mic = {"name": "Mic", "index": 0, "maxInputChannels": 1, "maxOutputChannels": 0}
    output = {"name": "Speakers", "index": 1, "maxInputChannels": 0, "maxOutputChannels": 2}

    def __init__(self):
        self.call()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.terminate()

    def call(self):
        assert self.in_use.acquire(blocking=False), "PortAudio was used by two threads at once"
        time.sleep(0.005)
        self.in_use.release()

    def terminate(self):
        self.call()

    def open(self, **options):
        self.call()
        return SimpleNamespace(close=self.call)

    def get_default_wasapi_device(self, d_in):
        return self.mic | {"defaultSampleRate": 48000}

    def get_default_wasapi_loopback(self):
        return self.output | {"maxInputChannels": 2, "defaultSampleRate": 48000}

    def get_device_info_generator_by_host_api(self, host_api_type):
        self.call()
        return [device | {"isLoopbackDevice": False} for device in (self.mic, self.output)]


def test_a_recording_can_start_while_the_devices_are_listed(monkeypatch):
    module = SimpleNamespace(PyAudio=FakePyAudio, paFloat32=1, paWASAPI=13)
    monkeypatch.setitem(sys.modules, "pyaudiowpatch", module)

    def record():
        sources = open_sources(Settings())
        for source in sources:
            source.open()
        for source in sources:
            source.close()

    with ThreadPoolExecutor(2) as threads:
        for job in [threads.submit(job) for _ in range(20) for job in (list_devices, record)]:
            job.result()


class PluggedDevices(FakePyAudio):
    """Windows with devices that come and go. As in PortAudio, the list is as old as its first instance."""

    outputs = ["Speakers"]
    default = "Speakers"
    broken = ()

    def __init__(self):
        self.names = list(type(self).outputs)
        self.first = type(self).default

    def described(self, name):
        rates = {"maxInputChannels": 0, "maxOutputChannels": 2, "defaultSampleRate": 48000}
        return {"name": name, "index": self.names.index(name)} | rates

    def get_device_info_generator_by_host_api(self, host_api_type):
        return [self.described(name) | {"isLoopbackDevice": False} for name in self.names]

    def get_default_wasapi_loopback(self):
        return self.described(self.first) | {"maxInputChannels": 2}

    def get_wasapi_loopback_analogue_by_dict(self, device):
        return device | {"maxInputChannels": 2}

    def open(self, input_device_index, **options):
        if self.names[input_device_index] in type(self).broken:
            raise OSError("cannot be opened")
        opened.append(self.names[input_device_index])
        return SimpleNamespace(is_active=lambda: True, close=lambda: None)


opened = []


@pytest.fixture
def headset_away(monkeypatch):
    """The others are recorded from the speakers, because the chosen headset is away."""

    class Devices(PluggedDevices):
        pass

    clock = [100.0]
    monkeypatch.setitem(
        sys.modules, "pyaudiowpatch", SimpleNamespace(PyAudio=Devices, paFloat32=1, paWASAPI=13)
    )
    monkeypatch.setattr(wasapi.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(wasapi, "_default_endpoint_id", lambda capture: Devices.default)
    monkeypatch.setattr(wasapi, "_active_endpoint_ids", lambda capture: frozenset(Devices.outputs))
    opened.clear()
    _, system = open_sources(Settings(system_device="Headset"))
    system.open()

    def read_later():
        clock[0] += wasapi.DEFAULT_CHECK_S
        return system.read()

    assert opened == ["Speakers"]
    assert len(read_later()) == 0
    return Devices, system, read_later


def test_a_chosen_device_is_used_again_when_it_is_put_back(headset_away):
    devices, system, read_later = headset_away
    devices.outputs = ["Speakers", "Headset"]
    with pytest.raises(core.DeviceLost, match="back"):
        read_later()
    system.close()
    system.open()
    assert opened == ["Speakers", "Headset"]
    devices.default = "Headset"
    read_later()


def test_the_default_device_is_followed_while_the_chosen_one_is_away(headset_away):
    devices, system, read_later = headset_away
    devices.outputs = ["Speakers", "Screen"]
    devices.default = "Screen"
    with pytest.raises(core.DeviceLost, match="default"):
        read_later()
    system.close()
    system.open()
    assert opened == ["Speakers", "Screen"]
    read_later()


def test_a_chosen_device_that_leaves_again_at_once_does_not_stop_the_track(headset_away):
    devices, system, read_later = headset_away
    devices.outputs, devices.broken = ["Speakers", "Headset"], ("Headset",)
    with pytest.raises(core.DeviceLost, match="back"):
        read_later()
    system.close()
    with pytest.raises(OSError):
        system.open()
    devices.outputs = ["Speakers"]
    system.open()
    assert opened == ["Speakers", "Speakers"]


def test_a_chosen_device_is_found_while_the_default_cannot_be_opened(headset_away):
    devices, system, read_later = headset_away
    devices.broken = ("Speakers",)
    system.close()
    with pytest.raises(OSError):
        system.open()
    devices.outputs = ["Speakers", "Headset"]
    system.open()
    assert opened == ["Speakers", "Headset"]


@pytest.mark.skipif(sys.platform != "win32", reason="asks Windows")
def test_windows_tells_which_devices_can_be_used():
    for capture in (True, False):
        default = wasapi._default_endpoint_id(capture)
        assert default is None or default in wasapi._active_endpoint_ids(capture)

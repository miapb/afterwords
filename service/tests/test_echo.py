"""Taking the call out of the microphone, with made-up sounds that rise and fall like speech."""
from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf

from meetingnotes import diarize_nemotron, diarize_sherpa
from meetingnotes.core.echo import SAMPLE_RATE, find_delay, find_steps, last_delay, own_moments, without_echo
from meetingnotes.core.speech_level import quiet_gain
from meetingnotes.live import read_own
from meetingnotes.transcribe import load_audio, load_rest, load_track


def voice(seed: int, seconds: float) -> np.ndarray:
    """Noise in syllables of its own rhythm, each with its own colour, and pauses between phrases."""
    rng = np.random.default_rng(seed)
    count = round(seconds * SAMPLE_RATE)
    out = np.zeros(count, dtype=np.float32)
    at = rng.integers(0, 4000)
    while at < count:
        length = int(rng.integers(1200, 4000))
        spectrum = np.fft.rfft(rng.normal(0, 1, length))
        hz = np.fft.rfftfreq(length, 1 / SAMPLE_RATE)
        tops = rng.uniform((200, 900, 2200), (800, 2000, 3800))
        spectrum *= sum(np.exp(-(((hz - top) / 150) ** 2)) for top in tops) + 0.01
        sound = np.fft.irfft(spectrum, length) * np.hanning(length)
        sound *= rng.uniform(0.05, 0.2) / np.abs(sound).max()
        out[at : at + length] += sound[: count - at]
        at += length + int(rng.integers(0, 1500) if rng.random() < 0.8 else rng.integers(4000, 12000))
    return out


def in_room(call: np.ndarray, *, late_s: float = 0.04, gain: float = 0.3) -> np.ndarray:
    """What a microphone hears of call: later, quieter, and with the echo of a room."""
    rng = np.random.default_rng(7)
    decay = np.arange(3200)
    room = rng.normal(0, 0.1, 3200) * np.exp(-decay / 700)
    room[0] = 1
    heard = np.fft.irfft(np.fft.rfft(call, 1 << 20) * np.fft.rfft(room, 1 << 20), 1 << 20)[: len(call)]
    late = round(late_s * SAMPLE_RATE)
    return np.concatenate([np.zeros(late), heard])[: len(call)].astype(np.float32) * np.float32(gain)


def hiss(count: int) -> np.ndarray:
    return np.random.default_rng(3).normal(0, 0.0003, count).astype(np.float32)


def level(audio: np.ndarray) -> float:
    """In decibels."""
    return float(10 * np.log10(np.mean(np.square(audio, dtype=np.float64)) + 1e-12))


def loudest(audio: np.ndarray) -> float:
    """The level of the loudest tenth of a second, in decibels."""
    pieces = audio[: len(audio) // 1600 * 1600].reshape(-1, 1600)
    return max(map(level, pieces))


def at(audio: np.ndarray, start_s: float, end_s: float) -> np.ndarray:
    return audio[round(start_s * SAMPLE_RATE) : round(end_s * SAMPLE_RATE)]


@pytest.mark.parametrize("seconds", [30.2, 31, 40])
def test_a_headset_that_leaks_nothing_leaves_the_microphone_as_it_was(seconds):
    mic, call = voice(1, seconds), voice(2, seconds)
    assert without_echo(mic, call) is mic


@pytest.mark.parametrize(("late_s", "gain"), [(0.0, 0.3), (0.04, 1.0), (0.04, 0.03), (0.18, 0.3), (0.6, 0.3)])
def test_the_call_on_loudspeakers_is_taken_out(late_s, gain):
    call = voice(2, 40)
    noise = hiss(len(call))
    mic = in_room(call, late_s=late_s, gain=gain) + noise
    assert level(without_echo(mic, call)) < max(level(mic) - 20, level(noise))


def test_the_person_is_kept_while_the_others_talk():
    call, own = voice(2, 40), voice(1, 40)
    mic = own + in_room(call) + hiss(len(call))
    heard = without_echo(mic, call)
    assert np.corrcoef(heard, own)[0, 1] > 0.95
    assert level(heard) == pytest.approx(level(own), abs=1)


def test_a_cheap_loudspeaker_is_taken_out_too():
    call, own = voice(2, 40), voice(1, 40)
    own[: 30 * SAMPLE_RATE] = 0
    # It cannot follow the loud parts, which adds sound that the computer never played.
    played = np.tanh(call * 25) / 25
    mic = own + in_room(played) + hiss(len(call))
    heard = without_echo(mic, call)
    assert level(at(heard, 0, 29.5)) < level(at(mic, 0, 29.5)) - 25
    assert np.corrcoef(at(heard, 30, 40), at(own, 30, 40))[0, 1] > 0.9


def test_a_faint_echo_under_a_loud_person_is_found():
    call, own = voice(2, 30), voice(1, 30)
    own[: 10 * SAMPLE_RATE] = own[20 * SAMPLE_RATE :] = 0
    heard = without_echo(own + in_room(call, gain=0.01) + hiss(len(call)) / 10, call)
    assert level(at(heard, 0, 9.5)) < level(at(in_room(call, gain=0.01), 0, 9.5)) - 15


def test_sound_in_the_room_that_never_pauses_is_kept_whole_over_a_faint_call():
    call, own = voice(2, 30), hiss(30 * SAMPLE_RATE) * 60
    heard = without_echo(own + in_room(call, gain=0.05), call)
    assert level(heard - own) < level(own) - 6


def test_a_person_who_talks_only_now_and_then_is_kept():
    call, own = voice(2, 60), voice(1, 60)
    own[: 20 * SAMPLE_RATE] = own[25 * SAMPLE_RATE :] = 0
    heard = without_echo(own + in_room(call) + hiss(len(call)), call)
    assert np.corrcoef(at(heard, 20, 25), at(own, 20, 25))[0, 1] > 0.95
    assert level(at(heard, 0, 19.5)) < level(at(own, 20, 25)) - 30
    assert level(at(heard, 25.5, 60)) < level(at(own, 20, 25)) - 30


def test_the_sound_is_as_recorded_while_the_computer_plays_nothing():
    call, own = voice(2, 60), voice(1, 60)
    call[20 * SAMPLE_RATE : 40 * SAMPLE_RATE] = 0
    mic = own + in_room(call) + hiss(len(call))
    assert at(without_echo(mic, call), 21, 39) == pytest.approx(at(mic, 21, 39), abs=1e-5)


@pytest.mark.parametrize("noise", [0, 1, 3])
def test_a_quiet_person_is_kept_when_the_loud_call_has_gone_silent(noise):
    call, own = voice(2, 30), voice(1, 30) * np.float32(0.05)
    call[4 * SAMPLE_RATE :] = 0
    # Somebody's open microphone in the call.
    call += noise * hiss(len(call))
    own[: 5 * SAMPLE_RATE] = 0
    mic = in_room(call, gain=0.8) + own
    heard = without_echo(mic, call)
    assert not at(heard, 0, 4).any()
    assert abs(level(at(heard, 5, 30)) - level(at(own, 5, 30))) < 2


def test_the_delay_may_change_during_the_meeting():
    call = voice(2, 60)
    early, late = in_room(call, late_s=0.03), in_room(call, late_s=0.12)
    middle = 36 * SAMPLE_RATE
    mic = np.concatenate([early[:middle], late[middle:]]) + hiss(len(call))
    assert level(without_echo(mic, call)) < level(mic) - 15


@pytest.mark.parametrize("late_s", [0.05, 0.2])
def test_the_persons_own_voice_coming_back_from_the_computer_is_kept(late_s):
    own = voice(1, 40)
    call = in_room(own, late_s=late_s)
    assert without_echo(own, call) is own


def test_a_stretch_where_only_the_call_is_heard_becomes_silent():
    call = voice(2, 60)
    mic = in_room(call) + hiss(len(call))
    mic[40 * SAMPLE_RATE :] += voice(1, 20) * np.float32(0.1)
    heard = without_echo(mic, call)
    assert not at(heard, 0, 30).any()
    assert level(at(heard, 40, 60) - voice(1, 20) * 0.1) < level(voice(1, 20) * 0.1) - 3


def test_a_stretch_becomes_silent_also_when_the_person_talks_right_after_it():
    call = voice(2, 60)
    mic = in_room(call) + hiss(len(call))
    mic[round(30.2 * SAMPLE_RATE) :] += voice(1, 29.8)
    assert not at(without_echo(mic, call), 0, 30).any()


def drifted() -> tuple[np.ndarray, np.ndarray]:
    """The clock of the loudspeaker is slower than the microphone's: in the end the echo comes first."""
    own, call = voice(1, 120), voice(2, 120)
    room = np.concatenate([in_room(half, late_s=0) for half in np.split(call, 2)])
    late = np.zeros_like(call)
    for i, late_s in enumerate((0, 0.02, 0.04, 0.06)):
        late[at_s(30 * i)] = np.concatenate([np.zeros(round(late_s * SAMPLE_RATE)), call])[at_s(30 * i)]
    own[: 95 * SAMPLE_RATE] = own[110 * SAMPLE_RATE :] = 0
    return room + own + hiss(len(own)), late


def at_s(start_s: float) -> slice:
    return slice(start_s * SAMPLE_RATE, (start_s + 30) * SAMPLE_RATE)


def test_an_echo_that_slowly_drifts_before_the_call_is_still_taken_out(tmp_path):
    mic, call = drifted()
    heard = without_echo(mic, call)
    assert level(at(heard, 0, 94)) < level(at(mic, 0, 94)) - 20
    assert level(at(heard, 112, 120)) < level(at(mic, 112, 120)) - 15

    for name, sound in (("mic", mic), ("system", call)):
        sf.write(tmp_path / f"{name}.wav", sound, SAMPLE_RATE, subtype="PCM_16")
    paths = {track: tmp_path / f"{track}.wav" for track in ("mic", "system")}
    # The rest after the live text, and the live text itself, know the delay from the sound before.
    delay = last_delay(at(mic, 0, 90), at(call, 0, 90))
    for rest in (load_rest(paths["mic"], 112)[0], read_own(paths, "mic", 112, delay)[0]):
        assert level(rest) < level(at(mic, 112, 120)) - 15
    assert read_own(paths, "mic", 112)[1] is None


def test_a_known_echo_moves_no_further_than_the_recorder_lets_the_tracks_slip():
    own = voice(1, 30)
    call = in_room(own, late_s=0.25)
    assert find_delay(own, call, last=round(-0.18 * SAMPLE_RATE)).peak == 0
    assert find_delay(own, in_room(own, late_s=0.15), last=round(-0.1 * SAMPLE_RATE)).peak > 10


def test_the_call_is_still_taken_out_after_the_microphone_lost_a_moment():
    call = voice(2, 60)
    mic = in_room(call, late_s=0) + hiss(len(call))
    lost = 32 * SAMPLE_RATE
    moment = round(0.06 * SAMPLE_RATE)
    mic = np.concatenate([mic[:lost], mic[lost + moment :], np.zeros(moment, dtype=np.float32)])
    assert level(at(without_echo(mic, call), 35, 59)) < level(at(mic, 35, 59)) - 20


def slipped(track: np.ndarray, at_s: float, by_s: float) -> np.ndarray:
    """The track with a moment of silence put in, or with a moment lost when by_s is below 0."""
    at, by = round(at_s * SAMPLE_RATE), round(by_s * SAMPLE_RATE)
    silence = np.zeros(abs(by), dtype=np.float32)
    if by > 0:
        return np.concatenate([track[:at], silence, track[at:-by]])
    return np.concatenate([track[:at], track[at - by :], silence])


@pytest.mark.parametrize(
    ("of", "at_s", "by_s"),
    [
        ("mic", 1.5, 0.06),
        ("mic", 3.3, -0.1),
        ("mic", 21, 0.005),
        ("call", 1.5, -0.1),
        ("call", 3.3, 0.1),
        ("call", 8, -0.02),
        ("call", 29.5, 0.1),
        ("call", 30.3, -0.06),
    ],
)
def test_no_moment_of_the_call_is_left_when_a_track_slips(of, at_s, by_s):
    call, own = voice(2, 62), voice(1, 62)
    own[: 33 * SAMPLE_RATE] = 0
    mic = in_room(call, late_s=0) + own + hiss(len(call))
    if of == "mic":
        mic = slipped(mic, at_s, by_s)
    else:
        call = slipped(call, at_s, by_s)
    left, before = (loudest(at(track, 0, 32)) for track in (without_echo(mic, call), mic))
    # Where the call's own track lost a moment ("call", 1.5), nothing tells what the microphone heard then.
    assert left < before - 12


def test_the_person_is_kept_when_a_track_slips_while_both_talk():
    call, own = voice(2, 30), voice(1, 30)
    mic = in_room(call) + own + hiss(len(call))
    call = slipped(call, 12, 0.08)
    assert level(without_echo(mic, call) - own) < level(own) - 8


def test_more_than_one_slip_in_half_a_minute_is_followed():
    call = voice(2, 30)
    mic = in_room(call, late_s=0) + hiss(len(call))
    for at_s, by_s in ((6, 0.05), (12, -0.08), (20, 0.03)):
        call = slipped(call, at_s, by_s)
    found = find_steps(mic, call)
    assert [round(step.samples / SAMPLE_RATE, 2) for step in found] == [0, -0.05, 0.03, 0]
    assert [round(step.start / SAMPLE_RATE) for step in found] == [0, 6, 12, 20]


def test_the_persons_own_voice_coming_back_is_kept_after_an_echo_too():
    own, call = voice(1, 60), voice(2, 60)
    own[: 30 * SAMPLE_RATE] = 0
    call[30 * SAMPLE_RATE :] = 0
    mic = in_room(call) + own
    heard = without_echo(mic, call + in_room(own, late_s=0.1))
    assert not np.array_equal(at(heard, 0, 30), at(mic, 0, 30))
    assert np.array_equal(at(heard, 31, 60), at(mic, 31, 60))


@pytest.mark.parametrize("seconds", [30, 45])
def test_one_short_word_is_kept_when_nothing_else_is_said(seconds):
    call, word = voice(2, seconds), np.zeros(seconds * SAMPLE_RATE, dtype=np.float32)
    start = (seconds - 5) * SAMPLE_RATE
    word[start : start + 3200] = 0.05 * np.hanning(3200) * np.sin(np.arange(3200) * 0.3)
    heard = without_echo(in_room(call) + word, call)
    spoken = slice(start, start + 3200)
    assert level(heard[spoken]) > level(word[spoken]) - 3


@pytest.mark.parametrize("seconds", [0, 0.01, 0.5, 31])
def test_any_length_works_and_stays_the_same(seconds):
    call = voice(2, 32)[: round(seconds * SAMPLE_RATE)]
    mic = in_room(voice(2, 32))[: len(call)]
    assert len(without_echo(mic, call)) == len(mic)


def test_a_call_track_that_ends_early_or_goes_on_is_no_problem():
    call = voice(2, 40)
    mic = in_room(call) + hiss(len(call))
    assert level(at(without_echo(mic, at(call, 0, 20)), 0, 19)) < level(at(mic, 0, 19)) - 20
    assert level(without_echo(at(mic, 0, 20), call)) < level(at(mic, 0, 20)) - 20


def test_the_given_sound_is_not_changed():
    call = voice(2, 40)
    mic = in_room(call)
    before = mic.copy()
    assert without_echo(mic, call) is not mic
    assert np.array_equal(mic, before)


def test_the_delay_is_found_whatever_the_level():
    call = voice(2, 30)
    found = find_delay(in_room(call, late_s=0.1, gain=0.02), call)
    assert found.samples == pytest.approx(1600, abs=2)
    assert find_delay(call, np.zeros_like(call)).peak == 0


def test_own_moments_are_those_without_a_call():
    mic = np.arange(4 * SAMPLE_RATE, dtype=np.float32)
    call = np.zeros(3 * SAMPLE_RATE, dtype=np.float32)
    assert np.array_equal(own_moments(mic, call), mic)
    call[SAMPLE_RATE] = 0.5
    # The half second with the sound, and the one after it.
    left = np.concatenate([mic[:SAMPLE_RATE], mic[2 * SAMPLE_RATE :]])
    assert np.array_equal(own_moments(mic, call), left)
    # From a hundredth of the samples, as 16-bit numbers.
    few = (call[::100] * 32767).astype(np.int16)
    assert np.array_equal(own_moments(mic[::100], few, SAMPLE_RATE // 100), left[::100])


def test_sound_that_is_no_number_is_left_alone():
    call = voice(2, 31)
    mic = in_room(call)
    mic[5 * SAMPLE_RATE] = np.nan
    assert np.array_equal(at(without_echo(mic, call), 0, 30), at(mic, 0, 30), equal_nan=True)


def test_the_call_may_be_16_bit_samples():
    call = voice(2, 31)
    mic = in_room(call) + hiss(len(call))
    whole = (call * 32768).astype(np.int16)
    assert level(without_echo(mic, whole)) < level(mic) - 20


# In the app: the transcriber, the voice labels and live text all hear the microphone this way


@pytest.fixture
def meeting(tmp_path):
    """The tracks of a call on loudspeakers in which the person talks from 32 to 38 s."""
    call, own = voice(2, 45), voice(1, 45)
    own[: 32 * SAMPLE_RATE] = own[38 * SAMPLE_RATE :] = 0
    for name, sound in (("mic", own + in_room(call) + hiss(len(call))), ("system", call)):
        sf.write(tmp_path / f"{name}.wav", sound, SAMPLE_RATE, subtype="PCM_16")
    return tmp_path


def test_the_microphones_track_is_loaded_without_the_call(meeting):
    mic = load_track(meeting / "mic.wav")
    assert level(at(mic, 0, 31.5)) < level(at(mic, 32, 38)) - 30
    assert np.array_equal(load_track(meeting / "system.wav"), load_audio(meeting / "system.wav"))


def test_a_track_of_its_own_is_loaded_as_it_is(meeting):
    alone = (meeting / "mic.wav").rename(meeting / "import.wav")
    assert np.array_equal(load_track(alone), load_audio(alone))
    alone = alone.rename(meeting / "mic.wav")
    (meeting / "system.wav").unlink()
    assert np.array_equal(load_track(alone), load_audio(alone))


def test_the_rest_of_a_track_is_without_the_call_too(meeting):
    rest, _ = load_rest(meeting / "mic.wav", 31)
    assert rest == pytest.approx(at(load_track(meeting / "mic.wav"), 31, 45), abs=0.02)
    assert level(at(rest, 7.5, 14)) < level(at(rest, 1, 7)) - 25
    whole, _ = load_rest(meeting / "system.wav", 31)
    assert len(whole) == 14 * SAMPLE_RATE


def test_a_quiet_person_is_raised_by_their_own_level(tmp_path):
    call, own = voice(2, 45), voice(1, 45) * np.float32(0.025)
    sf.write(tmp_path / "system.wav", call, SAMPLE_RATE, subtype="PCM_16")

    def gain(mic, start_s=31):
        sf.write(tmp_path / "mic.wav", mic, SAMPLE_RATE, subtype="PCM_16")
        return load_rest(tmp_path / "mic.wav", start_s)[1]

    # A headset: all of the track counts, though the call hardly ever pauses.
    assert gain(own) == quiet_gain(load_audio(tmp_path / "mic.wav")) > 10
    # On loudspeakers the call is far louder than the person, and does not count.
    assert gain(own + in_room(call, gain=0.1)) > 10
    # Not even when the others have stopped before the rest.
    call, own = np.pad(call[: 20 * SAMPLE_RATE], (0, 40 * SAMPLE_RATE)), voice(1, 60) * np.float32(0.025)
    sf.write(tmp_path / "system.wav", call, SAMPLE_RATE, subtype="PCM_16")
    assert gain(own + in_room(call), 55) > 10


def test_a_failure_leaves_the_track_as_it_was(meeting, monkeypatch, caplog):
    monkeypatch.setattr("meetingnotes.core.echo._matches", lambda *_: 1 / 0)
    recorded = load_audio(meeting / "mic.wav")
    assert np.array_equal(load_track(meeting / "mic.wav"), recorded)
    assert np.array_equal(load_rest(meeting / "mic.wav", 31)[0], at(recorded, 31, 45))
    paths = {track: meeting / f"{track}.wav" for track in ("mic", "system")}
    assert np.array_equal(read_own(paths, "mic", 31)[0], at(recorded, 31, 45))
    assert "ZeroDivisionError" in caplog.text


def test_live_text_hears_what_the_saved_transcript_does(meeting):
    paths = {track: meeting / f"{track}.wav" for track in ("mic", "system")}
    saved = load_track(paths["mic"])
    for start_s in (0, 31):
        live = read_own(paths, "mic", start_s)[0]
        assert level(live - saved[-len(live) :]) < level(at(saved, 32, 38)) - 15
    assert np.array_equal(read_own(paths, "system", 31)[0], at(load_audio(paths["system"]), 31, 45))


def test_live_text_waits_for_the_last_moment_of_the_call(meeting):
    call = load_audio(meeting / "system.wav")
    paths = {track: meeting / f"{track}.wav" for track in ("mic", "system")}
    sf.write(paths["system"], call[: -SAMPLE_RATE // 2], SAMPLE_RATE, subtype="PCM_16")
    assert len(read_own(paths, "mic", 31)[0]) == 13.5 * SAMPLE_RATE
    # A track that is not written any more is not waited for.
    sf.write(paths["system"], call[: -3 * SAMPLE_RATE], SAMPLE_RATE, subtype="PCM_16")
    assert len(read_own(paths, "mic", 31)[0]) == 14 * SAMPLE_RATE


def test_a_voice_from_the_loudspeakers_is_not_looked_for_in_the_room(meeting, monkeypatch):
    heard = []
    monkeypatch.setattr(diarize_sherpa, "run_engine", lambda engine, audio, report: heard.append(audio) or [])
    diarizer = diarize_sherpa.SherpaDiarizer(
        meeting, make_engine=lambda *_: SimpleNamespace(set_config=lambda config: None)
    )
    monkeypatch.setattr(diarizer, "_load", lambda report: diarizer._make_engine())
    diarizer.diarize(meeting / "mic.wav")
    assert np.array_equal(heard[0], load_track(meeting / "mic.wav"))


def test_the_voice_model_does_not_hear_the_loudspeakers_either(meeting, monkeypatch):
    heard = []

    def voices(self, audio, report):
        heard.append(audio)
        return np.zeros((0, 1), np.float32)

    monkeypatch.setattr(diarize_nemotron.NemotronDiarizer, "_get_files", lambda self, report: None)
    monkeypatch.setattr(diarize_nemotron.NemotronDiarizer, "_voices", voices)
    diarize_nemotron.NemotronDiarizer(meeting, told_count=None).diarize(meeting / "mic.wav")
    assert np.array_equal(heard[0], load_track(meeting / "mic.wav"))

import numpy as np
import pytest

from meetingnotes.core.gaps import LONGEST, SHORTEST, SIDE, drop_long_silences, fill_silent_gaps, silent_gaps

RATE = 16_000


def sound(seconds=2.0):
    time = np.arange(int(seconds * RATE)) / RATE
    noise = np.random.default_rng(1).normal(0, 0.02, len(time))
    return (0.2 * np.sin(2 * np.pi * 200 * time) + noise + 0.001).astype(np.float32)


def with_gaps(*gaps):
    audio = sound()
    # Not by chance silent on the sides, so that the places are exact.
    for start, end in gaps:
        audio[[start - 1, end]] = 0.1
        audio[start:end] = 0.0
    return audio


@pytest.mark.parametrize("length", [SHORTEST, 200, 800, LONGEST])
@pytest.mark.parametrize("start", [8000, 8001, 8079])
def test_a_short_silence_between_sound_is_a_gap(start, length):
    assert silent_gaps(with_gaps((start, start + length))) == [(start, start + length)]


@pytest.mark.parametrize("length", [SHORTEST - 1, LONGEST + 1])
def test_a_moment_or_a_pause_is_no_gap(length):
    assert silent_gaps(with_gaps((8000, 8000 + length))) == []


def test_the_last_step_of_16_bits_is_silence_too():
    audio = with_gaps((8000, 8800))
    audio[8000:8800:2] = 1 / 32768
    assert silent_gaps(audio) == [(8000, 8800)]


def test_silence_at_the_ends_is_no_gap():
    audio = sound()
    audio[:800] = audio[-800:] = 0.0
    assert silent_gaps(audio) == []
    assert silent_gaps(np.zeros(RATE, dtype=np.float32)) == silent_gaps(np.zeros(0, dtype=np.float32)) == []


def test_a_gap_is_filled_with_sound_as_loud_as_what_is_around_it():
    gaps = [(8000, 8800), (9000, 9200), (20_000, 26_000)]
    audio = with_gaps(*gaps)
    before = audio.copy()
    assert fill_silent_gaps(audio) == len(gaps)
    assert silent_gaps(audio) == []
    level = np.sqrt(np.mean(sound() ** 2))
    for start, end in gaps:
        assert np.sqrt(np.mean(audio[start:end] ** 2)) == pytest.approx(level, rel=0.4)
        # It begins and ends where the sound around it left off.
        assert audio[start] == pytest.approx(audio[start - 1]) and abs(audio[end - 1] - audio[end]) < 0.02
        audio[start:end] = 0.0
    assert np.array_equal(audio, before)


def test_a_gap_right_after_the_start_is_filled_with_the_little_there_is():
    audio = with_gaps((SIDE // 4, 1000))
    assert fill_silent_gaps(audio) == 1 and silent_gaps(audio) == []


def test_sound_without_gaps_stays_as_it_is():
    audio = sound()
    before = audio.copy()
    assert fill_silent_gaps(audio) == 0 and np.array_equal(audio, before)


def silences(*parts):
    """A recording of a hiss, with louder speech in it every other second, and silences of so many seconds."""
    hiss = np.random.default_rng(2).normal(0, 0.003, 8 * RATE).astype(np.float32)
    hiss[(np.arange(len(hiss)) // RATE) % 2 == 1] *= 50
    pieces = [np.zeros(int(p * RATE), np.float32) if isinstance(p, float) else hiss.copy() for p in parts]
    return np.concatenate(pieces)


def level(audio):
    return float(np.sqrt(np.mean(audio**2)))


@pytest.mark.parametrize("seconds", [0.1, 0.2, 0.5, 3.0, 60.0])
@pytest.mark.parametrize("noise", [0.0, 0.0001])
def test_the_silence_before_a_call_is_left_out(seconds, noise):
    audio = silences(seconds, "call")
    start = int(seconds * RATE)
    audio[:start] = np.random.default_rng(3).normal(0, noise, start)
    before = audio.copy()
    assert drop_long_silences(audio) == (start, len(audio), 0)
    assert np.array_equal(audio, before)


@pytest.mark.parametrize("samples", [160, 1440, 1599, 1601, 3199, 24_000, 960_000])
def test_silence_before_and_after_all_sound_is_left_out_to_the_hundredth_of_a_second(samples):
    """What is left of the first can change the name of an early line, the second of a late one (#542)."""
    call = silences("call")
    silence = np.zeros(samples, np.float32)
    start, end, filled = drop_long_silences(np.concatenate([silence, call, silence]))
    assert abs(start - samples) < 160 and abs(end - samples - len(call)) < 160 and filled == 0


@pytest.mark.parametrize(
    ("samples", "where", "ends"),
    [
        (16_000, (4800, 6400), (4800, 6400)),  # in one block
        (16_000, (5000, 5100), (4960, 5120)),  # shorter than a hundredth of a second
        (1000, (300, 700), (0, 1000)),  # no whole block at all
        (2400, (1700, 2300), (0, 2400)),  # only after the last whole block
        (17_500, (4800, 17_000), (4800, 17_120)),  # until after the last whole block
    ],
)
def test_a_recording_with_little_sound_keeps_all_of_it(samples, where, ends):
    audio = np.zeros(samples, np.float32)
    audio[slice(*where)] = 0.1
    assert drop_long_silences(audio) == (*ends, 0)


def test_a_faint_click_at_the_very_end_is_no_sound():
    """As when a recording stops: the silence before it still comes after the call."""
    audio = np.concatenate([silences("call", 2.0), np.zeros(800, np.float32)])
    audio[-500] = 0.01
    start, end, filled = drop_long_silences(audio)
    assert (start, filled) == (0, 0) and end == 8 * RATE


def test_a_silence_in_the_middle_does_not_move_the_ends():
    audio = silences(1.25, "call", 2.0, "call", 3.0)
    assert drop_long_silences(audio) == (1.25 * RATE, 19.25 * RATE, 1)


def test_a_later_silence_gets_the_noise_of_the_quiet_moments():
    audio = silences(1.0, "beep", 2.0, "call", 0.5, "call", 1.0)
    before = audio.copy()
    assert drop_long_silences(audio) == (RATE, 27.5 * RATE, 2)
    silent = before == 0
    silent[:RATE] = silent[-RATE:] = False
    assert np.array_equal(audio[~silent], before[~silent])
    for start, seconds in ((9, 2), (19, 0.5)):
        filled = audio[int(start * RATE) : int((start + seconds) * RATE)]
        assert level(filled) == pytest.approx(0.003, rel=0.2)


@pytest.mark.parametrize("after_a_block", [0, 1, 800, 1599])
def test_half_a_second_of_silence_is_found_wherever_it_begins(after_a_block):
    audio = silences("call")
    start = 4 * RATE + 1600 + after_a_block
    audio[start : start + LONGEST + 1] = 0
    assert drop_long_silences(audio) == (0, len(audio), 1)
    # What is left at its ends is a short gap.
    fill_silent_gaps(audio)
    assert np.count_nonzero(audio[start : start + LONGEST + 1] == 0) < SHORTEST


@pytest.mark.parametrize(("pauses", "filled"), [(4, 4), (5, 0), (6, 0)])
def test_silence_that_most_pauses_have_stays(pauses, filled):
    """As a program that removes noise makes them (#549)."""
    audio = silences("call", "call")
    for second in range(2, 2 + 2 * pauses, 2):
        # A moment of the hiss is left before each, so that none is at the very start.
        audio[second % 16 * RATE + 1600 : (second % 16 + 1) * RATE] = 0
    before = audio.copy()
    assert drop_long_silences(audio) == (0, len(audio), filled)
    assert np.array_equal(audio, before) == (filled == 0)


def test_silence_is_not_filled_with_sound_that_somebody_would_hear():
    """As where a call app sends nothing at all while nobody talks."""
    audio = silences(1.0, "call")
    # Only the louder seconds are left of it.
    for second in range(1, 9, 2):
        audio[second * RATE : (second + 1) * RATE] = 0
    before = audio.copy()
    assert drop_long_silences(audio) == (2 * RATE, len(audio), 0)
    assert np.array_equal(audio, before)


def test_silence_is_not_filled_with_the_ends_of_words():
    """The recording has no noise of its own, only somebody far away who says short things."""
    audio = silences("call")
    for second in range(0, 8, 2):
        quiet = audio[second * RATE : (second + 1) * RATE]
        quiet[:8000] = quiet[12_800:] = 0
    before = audio.copy()
    assert drop_long_silences(audio) == (8000, len(audio), 0)
    assert np.array_equal(audio, before)


@pytest.mark.parametrize("audio", [silences("call"), silences("call", 0.3, "call"), np.zeros(0, np.float32)])
def test_a_recording_without_long_silences_stays_as_it_is(audio):
    before = audio.copy()
    assert drop_long_silences(audio) == (0, len(audio), 0) and np.array_equal(audio, before)


def test_a_silence_longer_than_the_noise_is_filled_to_the_end():
    audio = silences("call", 100.0, "call")
    assert drop_long_silences(audio) == (0, len(audio), 1)
    seconds = audio[8 * RATE : 108 * RATE].reshape(-1, RATE)
    assert np.sqrt(np.mean(seconds**2, axis=1)) == pytest.approx(0.003, rel=0.1)


def test_a_silent_recording_stays_as_it_is():
    assert drop_long_silences(np.zeros(RATE, dtype=np.float32)) == (0, RATE, 0)

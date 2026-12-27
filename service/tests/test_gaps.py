import numpy as np
import pytest

from meetingnotes.core.gaps import LONGEST, SHORTEST, SIDE, fill_silent_gaps, silent_gaps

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

import numpy as np
import pytest

from meetingnotes.core.speech_bass import AROUND, PIECE, SAMPLE_RATE, with_bass


def overtones(n):
    """What a phone leaves of a voice that hums at 125 Hz: 500, 625 and 750 Hz."""
    t = np.arange(n) / SAMPLE_RATE
    return sum(0.1 * np.sin(2 * np.pi * hz * t) for hz in (500, 625, 750)).astype(np.float32)


def level(sound, hz):
    """How loud one tone is in the sound."""
    turn = np.exp(-2j * np.pi * hz * np.arange(len(sound)) / SAMPLE_RATE)
    return 2 * abs(np.mean(sound * turn))


def test_the_hum_that_is_missing_comes_back():
    sound = overtones(SAMPLE_RATE)
    bass = with_bass(sound)
    assert level(sound, 125) < 0.001 and level(bass, 125) > 0.05
    # The rest stays as it is, and so does the sound that came in.
    assert all(level(bass, hz) == pytest.approx(level(sound, hz), abs=0.002) for hz in (500, 625, 750))
    assert np.array_equal(sound, overtones(SAMPLE_RATE))


def test_the_pieces_of_a_long_track_fit_together():
    sound = overtones(3 * PIECE + 1000)
    shift = PIECE // 2 + 128
    whole, later = with_bass(sound), with_bass(sound[shift:])
    assert len(whole) == len(sound) and whole.dtype == np.float32
    inside = slice(AROUND, len(later) - AROUND)
    assert np.abs(whole[shift:][inside] - later[inside]).max() < 0.005


def test_a_quieter_sound_gets_the_same_bass_quieter():
    sound = overtones(SAMPLE_RATE)
    assert with_bass(0.1 * sound) == pytest.approx(0.1 * with_bass(sound), abs=1e-5)


@pytest.mark.parametrize("n", [0, 1, 600])
def test_a_track_that_is_silent_or_has_almost_nothing(n):
    assert np.array_equal(with_bass(np.zeros(n, dtype=np.float32)), np.zeros(n, dtype=np.float32))

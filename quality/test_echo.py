import numpy as np
import pytest
import soundfile as sf

from echo import RATE, Call, calls, count, tracks, with_slips
from score import Line


def test_only_devices_with_all_three_recordings_count(tmp_path):
    for name in ("a_farend_singletalk_mic", "a_farend_singletalk_lpb", "a_nearend_singletalk_mic"):
        sf.write(tmp_path / f"{name}.flac", np.zeros(RATE if "lpb" in name else 2 * RATE), RATE)
    sf.write(tmp_path / "b_farend_singletalk_mic.flac", np.zeros(RATE), RATE)
    [call] = calls(tmp_path)
    assert call.device == "a"
    assert len(call.heard) == len(call.played) == len(call.own) == RATE


def test_the_person_talks_in_the_second_half_only():
    call = Call("a", *(np.full(2 * RATE, value, dtype=np.float32) for value in (0.1, 0.5, 0.2)))
    mic, system, both_from_s = tracks(call)
    assert both_from_s == 3.5
    assert (mic[0], mic[-1]) == pytest.approx((0.1, 0.3))
    assert len(mic) == len(system) == 7 * RATE


def test_a_slip_moves_the_sound_after_it_and_keeps_the_length():
    call = Call("a", *(np.zeros(5 * RATE, dtype=np.float32) for _ in range(3)))
    system = np.ones(13 * RATE, dtype=np.float32)
    slipped = with_slips(system, call, np.random.default_rng(1))
    assert len(slipped) == len(system)
    moved = np.flatnonzero(slipped == 0)
    assert 0 < len(moved) <= 0.2 * RATE
    assert moved.min() > RATE


def test_words_from_before_the_person_talks_are_the_others():
    lines = [Line(0, 2, "we need rye"), Line(4, 6, "I will call")]
    result = count(["i", "will", "call", "them"], lines, 3.5)
    assert (result.said, result.from_others, result.wrong) == (4, 3, 1)
    assert (result + result).wrong == 2

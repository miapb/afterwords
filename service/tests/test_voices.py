"""What goes into the voice model, the memory of earlier voices, and turns from its answers."""

import numpy as np
import pytest

from meetingnotes.core import voices
from meetingnotes.core.voices import (
    EMBEDDING,
    MAX_VOICES,
    MEMORY_STEPS,
    RECENT_STEPS,
    VoiceMemory,
    compress,
    input_frames,
    join_voices,
    step_count,
    voice_turns,
)
from meetingnotes.ports import SpeakerTurn

RATE = 16_000


def tone(seconds, hz=440.0, level=0.1):
    t = np.arange(round(seconds * RATE)) / RATE
    return (level * np.sin(2 * np.pi * hz * t)).astype(np.float32)


# Input frames


def test_the_frames_match_the_models_own_feature_code():
    # Made with librosa's mel filters and the settings in the model's preprocessor_config.json.
    frames = input_frames(tone(1.0) + tone(1.0, 3000.0, 0.02), 0, 13)
    assert frames.shape == (104, 128)
    expected = {
        (0, 20): -4.6829,
        (1, 64): -15.9984,
        (50, 14): -9.6836,
        (50, 90): -14.0687,
        (99, 14): -9.1637,
        (99, 90): -11.7322,
    }
    for (frame, mel), value in expected.items():
        assert frames[frame, mel] == pytest.approx(value, abs=2e-3)


def test_a_stretch_in_the_middle_is_the_same_as_cut_from_the_whole():
    audio = np.random.default_rng(0).normal(0, 0.1, 3 * RATE + 77).astype(np.float32)
    total = step_count(len(audio))
    whole = input_frames(audio, 0, total)
    parts = [input_frames(audio, a, min(a + 7, total)) for a in range(0, total, 7)]
    assert np.allclose(np.concatenate(parts), whole, atol=1e-4)


def test_frames_after_the_end_are_empty():
    audio = tone(0.05)
    frames = input_frames(audio, 0, 2)
    assert frames.shape == (16, 128)
    assert frames[:5].any(axis=1).all() and not frames[5:].any()
    assert not input_frames(audio, 1, 2).any()


@pytest.mark.parametrize("samples, steps", [(0, 0), (159, 0), (160, 1), (1280, 1), (1440, 2)])
def test_steps_cover_all_whole_frames(samples, steps):
    assert step_count(samples) == steps


# Memory


def heard(voice, count, sure=0.95):
    """count steps in which only this voice speaks; its number is written into the embedding."""
    likely = np.full((count, MAX_VOICES), 0.02, dtype=np.float32)
    likely[:, voice] = sure
    return np.full((count, EMBEDDING), voice + 1, dtype=np.float32), likely


SILENCE = np.zeros(EMBEDDING, dtype=np.float32)


def feed(memory, *stretches):
    known = {0: np.zeros(MAX_VOICES, dtype=np.float32)}
    for voice in range(MAX_VOICES):
        known[voice + 1] = heard(voice, 1)[1][0]
    for new, likely in stretches:
        before = np.array([known[int(step[0])] for step in memory.steps]).reshape(-1, MAX_VOICES)
        memory.add(new, np.concatenate([before, likely]).astype(np.float32), SILENCE)


def test_new_steps_wait_until_there_are_enough():
    memory = VoiceMemory()
    feed(memory, heard(0, RECENT_STEPS))
    assert len(memory.steps) == RECENT_STEPS
    feed(memory, heard(1, 10))
    assert len(memory.steps) == RECENT_STEPS + 10
    assert [int(s[0]) for s in memory.steps] == [1] * RECENT_STEPS + [2] * 10


def test_the_memory_stops_growing_and_keeps_a_voice_that_spoke_early_and_little():
    memory = VoiceMemory()
    feed(memory, heard(0, 340), heard(1, 30), *[heard(0, 340)] * 6)
    assert len(memory.steps) <= MEMORY_STEPS + RECENT_STEPS + 340
    assert (memory.steps[:MEMORY_STEPS, 0] == 2).sum() >= 20


def test_compress_groups_by_voice_and_fills_up_with_silence():
    first, second = heard(0, 200), heard(3, 100)
    steps, likely = compress(
        np.concatenate([second[0], first[0]]), np.concatenate([second[1], first[1]]), SILENCE
    )
    assert steps.shape == (MEMORY_STEPS, EMBEDDING) and likely.shape == (MEMORY_STEPS, MAX_VOICES)
    order = [int(s[0]) for s in steps]
    assert set(order) == {0, 1, 4}
    spoken = [voice for voice in order if voice]
    assert spoken == sorted(spoken)
    assert not likely[np.array(order) == 0].any()


# Turns


def likely(*spans, seconds=10.0):
    """(voice, start, end, probability) in seconds."""
    out = np.zeros((round(seconds * 100), MAX_VOICES), dtype=np.float32)
    for voice, start, end, sure in spans:
        out[round(start * 100) : round(end * 100), voice] = sure
    return out


def test_turns_join_over_short_pauses_and_leave_out_short_sounds():
    turns = voice_turns(
        likely((0, 0, 1, 0.9), (0, 1.4, 2, 0.9), (0, 2.5, 3, 0.9), (1, 0.5, 1.5, 0.6), (2, 5, 5.2, 0.9))
    )
    assert turns == [
        SpeakerTurn(0, 2000, "SPEAKER_00"),
        SpeakerTurn(500, 1500, "SPEAKER_01"),
        SpeakerTurn(2500, 3000, "SPEAKER_00"),
    ]


def test_a_turn_can_reach_the_end():
    assert voice_turns(likely((4, 9, 10, 0.9))) == [SpeakerTurn(9000, 10_000, "SPEAKER_04")]
    assert voice_turns(np.zeros((0, MAX_VOICES))) == []


def test_extra_voices_go_to_the_likeliest_of_those_kept():
    found = likely((0, 0, 4, 0.9), (1, 4, 8, 0.9), (2, 8, 9, 0.8), (1, 8, 9, 0.3), (0, 8, 9, 0.1))
    turns = voice_turns(join_voices(found, 2))
    assert turns == [SpeakerTurn(0, 4000, "SPEAKER_00"), SpeakerTurn(4000, 9000, "SPEAKER_01")]
    assert voice_turns(found) != turns, "the answers given in are left as they were"


def test_nothing_is_joined_when_no_more_were_found_than_asked_for():
    found = likely((0, 0, 4, 0.9), (1, 4, 8, 0.9))
    assert join_voices(found, 2) is found
    assert join_voices(found, 5) is found
    assert {t.label for t in voice_turns(join_voices(found, 1))} == {"SPEAKER_00"}


def test_the_filters_are_the_usual_128_triangles():
    filters = voices._mel_filters()
    assert filters.shape == (128, 257)
    assert (filters.max(axis=1) > 0).all()

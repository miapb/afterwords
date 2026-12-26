import numpy as np

from meetingnotes.core.speech_timestamps import (
    CONTEXT_SAMPLES,
    FRAME_SAMPLES,
    SpeechOptions,
    model_frames,
    speech_timestamps,
)

RATE = 16_000
F = FRAME_SAMPLES
NO_PAD = SpeechOptions(speech_pad_ms=0, min_silence_ms=0)


def probs(*runs):
    """(value, frames) runs, joined."""
    return np.concatenate([np.full(n, v, dtype=np.float32) for v, n in runs])


def test_no_speech_gives_no_stretches():
    assert speech_timestamps(probs((0.1, 100)), 100 * F, SpeechOptions()) == []


def test_one_stretch_is_padded_on_both_sides():
    p = probs((0.0, 50), (0.9, 30), (0.0, 120))
    pad = 6400
    assert speech_timestamps(p, 200 * F, SpeechOptions()) == [(50 * F - pad, 80 * F + pad)]


def test_padding_stays_inside_the_audio():
    p = probs((0.9, 10), (0.0, 80))
    assert speech_timestamps(p, 90 * F, SpeechOptions(speech_pad_ms=1000, min_silence_ms=0)) == [
        (0, 10 * F + 16_000)
    ]


def test_speech_to_the_end_runs_to_the_last_sample():
    p = probs((0.0, 10), (0.9, 10))
    assert speech_timestamps(p, 20 * F - 100, NO_PAD) == [(10 * F, 20 * F - 100)]


def test_a_short_pause_stays_inside_and_a_long_one_splits():
    options = SpeechOptions(speech_pad_ms=0, min_silence_ms=1000)
    short = probs((0.9, 10), (0.0, 20), (0.9, 10), (0.0, 100))
    assert speech_timestamps(short, 140 * F, options) == [(0, 40 * F)]
    long = probs((0.9, 10), (0.0, 40), (0.9, 10), (0.0, 100))
    assert speech_timestamps(long, 160 * F, options) == [(0, 10 * F), (50 * F, 60 * F)]


def test_a_gap_shorter_than_two_pads_is_shared():
    options = SpeechOptions(speech_pad_ms=400, min_silence_ms=0)
    p = probs((0.0, 50), (0.9, 10), (0.0, 10), (0.9, 10), (0.0, 50))
    first_end, second_start = 60 * F, 70 * F
    half = (second_start - first_end) // 2
    assert speech_timestamps(p, 130 * F, options) == [
        (50 * F - 6400, first_end + half),
        (second_start - half, 80 * F + 6400),
    ]


def test_values_between_the_thresholds_continue_speech_but_do_not_start_it():
    options = SpeechOptions(threshold=0.5, speech_pad_ms=0, min_silence_ms=0)
    p = probs((0.4, 10), (0.9, 5), (0.4, 10), (0.1, 5))
    assert speech_timestamps(p, 30 * F, options) == [(10 * F, 25 * F)]


def test_short_stretches_are_dropped():
    options = SpeechOptions(min_speech_ms=500, speech_pad_ms=0, min_silence_ms=0)
    p = probs((0.9, 5), (0.0, 20), (0.9, 30), (0.0, 20))
    assert speech_timestamps(p, 75 * F, options) == [(25 * F, 55 * F)]


def test_a_long_stretch_is_cut_at_its_last_pause():
    options = SpeechOptions(max_speech_s=1.0, speech_pad_ms=0, min_silence_ms=2000)
    p = probs((0.9, 15), (0.0, 5), (0.9, 30), (0.0, 100))
    stretches = speech_timestamps(p, 150 * F, options)
    assert stretches[0] == (0, 15 * F)
    assert stretches[1][0] == 20 * F


def test_a_long_stretch_without_a_pause_is_cut_at_the_limit():
    options = SpeechOptions(max_speech_s=1.0, speech_pad_ms=0, min_silence_ms=0)
    p = probs((0.9, 100), (0.0, 10))
    stretches = speech_timestamps(p, 110 * F, options)
    assert len(stretches) > 1
    assert all(end - start <= RATE for start, end in stretches)


def test_model_frames_carry_the_previous_frames_tail():
    audio = np.arange(3 * F - 10, dtype=np.float32)
    frames = model_frames(audio)
    assert frames.shape == (3, CONTEXT_SAMPLES + F)
    assert not frames[0, :CONTEXT_SAMPLES].any()
    assert np.array_equal(frames[1, :CONTEXT_SAMPLES], audio[F - CONTEXT_SAMPLES : F])
    assert np.array_equal(frames[1, CONTEXT_SAMPLES:], audio[F : 2 * F])
    # The last frame: the sound that is left, but silence where the next frame's context would be.
    assert np.array_equal(frames[2, :CONTEXT_SAMPLES], audio[2 * F - CONTEXT_SAMPLES : 2 * F])
    assert np.array_equal(frames[2, CONTEXT_SAMPLES:F], audio[2 * F : 3 * F - CONTEXT_SAMPLES])
    assert not frames[2, F:].any()


def test_audio_of_whole_frames_gets_one_frame_more():
    assert model_frames(np.zeros(2 * F, dtype=np.float32)).shape[0] == 3

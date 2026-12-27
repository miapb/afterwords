"""Speech stretches from Silero voice detection: the model's input frames, and its speech probabilities
(one per frame) turned into sample positions.

Ported from faster-whisper's vad.py (MIT, see THIRD_PARTY.md), so the stretches match what that
library found with the same options.
"""
from dataclasses import dataclass

import numpy as np

FRAME_SAMPLES = 512
CONTEXT_SAMPLES = 64
# A pause this long is a place to cut a stretch that grows past max_speech_s.
CUT_SILENCE_MS = 98

Stretch = tuple[int, int]


@dataclass(frozen=True)
class SpeechOptions:
    threshold: float = 0.5
    # Below this a frame is silence; between it and threshold a frame continues the speech around it.
    neg_threshold: float | None = None
    min_speech_ms: int = 0
    max_speech_s: float = float("inf")
    min_silence_ms: int = 2000
    speech_pad_ms: int = 400


def model_frames(audio: np.ndarray) -> np.ndarray:
    """Frames of FRAME_SAMPLES, each after the last CONTEXT_SAMPLES of the frame before it."""
    # Written straight into one array: a long track is large, and voice detection holds two copies of it.
    whole, rest = divmod(len(audio), FRAME_SAMPLES)
    frames = np.zeros((whole + 1, CONTEXT_SAMPLES + FRAME_SAMPLES), dtype=np.float32)
    frames[:whole, CONTEXT_SAMPLES:] = np.reshape(audio[: whole * FRAME_SAMPLES], (whole, FRAME_SAMPLES))
    frames[whole, CONTEXT_SAMPLES : CONTEXT_SAMPLES + rest] = audio[whole * FRAME_SAMPLES :]
    frames[1:, :CONTEXT_SAMPLES] = frames[:-1, -CONTEXT_SAMPLES:]
    # faster-whisper zeroes this too (its context is a view of the audio); kept so the results match.
    frames[-1, -CONTEXT_SAMPLES:] = 0
    return frames


def speech_timestamps(
    probs: np.ndarray, n_samples: int, options: SpeechOptions, sample_rate: int = 16_000
) -> list[Stretch]:
    """(start, end) sample positions of each speech stretch, padded and inside the audio."""
    probs = np.asarray(probs, dtype=np.float32).ravel()
    neg_threshold = options.neg_threshold
    if neg_threshold is None:
        neg_threshold = max(options.threshold - 0.15, 0.01)
    # Compared in float32 like the original, so a probability right at a threshold falls the same way.
    speech = (probs >= np.float32(options.threshold)).tolist()
    silence = (probs < np.float32(neg_threshold)).tolist()

    min_speech = sample_rate * options.min_speech_ms / 1000
    pad = sample_rate * options.speech_pad_ms / 1000
    max_speech = sample_rate * options.max_speech_s - FRAME_SAMPLES - 2 * pad
    min_silence = sample_rate * options.min_silence_ms / 1000
    cut_silence = sample_rate * CUT_SILENCE_MS / 1000

    triggered = False
    stretches: list[list[int]] = []
    start = 0
    temp_end = prev_end = next_start = 0
    for i, (is_speech, is_silence) in enumerate(zip(speech, silence, strict=True)):
        pos = FRAME_SAMPLES * i
        if is_speech and temp_end:
            temp_end = 0
            if next_start < prev_end:
                next_start = pos
        if is_speech and not triggered:
            triggered = True
            start = pos
            continue
        if triggered and pos - start > max_speech:
            if prev_end:
                stretches.append([start, prev_end])
                if next_start < prev_end:
                    triggered = False
                else:
                    start = next_start
                prev_end = next_start = temp_end = 0
            else:
                stretches.append([start, pos])
                prev_end = next_start = temp_end = 0
                triggered = False
                continue
        if is_silence and triggered:
            if not temp_end:
                temp_end = pos
            if pos - temp_end > cut_silence:
                prev_end = temp_end
            if pos - temp_end < min_silence:
                continue
            if temp_end - start > min_speech:
                stretches.append([start, temp_end])
            prev_end = next_start = temp_end = 0
            triggered = False
    if triggered and n_samples - start > min_speech:
        stretches.append([start, n_samples])
    return _padded(stretches, pad, n_samples)


def _padded(stretches: list[list[int]], pad: float, n_samples: int) -> list[Stretch]:
    """Each side widened by pad; a gap shorter than two pads is shared between its neighbours."""
    for i, stretch in enumerate(stretches):
        if i == 0:
            stretch[0] = int(max(0, stretch[0] - pad))
        if i == len(stretches) - 1:
            stretch[1] = int(min(n_samples, stretch[1] + pad))
            continue
        after = stretches[i + 1]
        gap = after[0] - stretch[1]
        if gap < 2 * pad:
            stretch[1] += int(gap // 2)
            after[0] = int(max(0, after[0] - gap // 2))
        else:
            stretch[1] = int(min(n_samples, stretch[1] + pad))
            after[0] = int(max(0, after[0] - pad))
    return [(s, e) for s, e in stretches]

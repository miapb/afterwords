"""Short moments of silence inside speech, as a headset, a busy PC or a program that removes noise
can leave them. The voice model can take two people for one when there are many, so before it listens they are
filled with the sound around them, as call apps fill what gets lost on the way. The files and the speech
model keep them."""

import numpy as np

from meetingnotes.core.speech_level import loud_level

SHORTEST = 160
# A longer silence, half a second or more, ends what somebody says (core/voices.py), and stays.
LONGEST = 8000
# Silence is the last step of 16 bits, or what is so many times quieter (57 dB) than the loud parts of the
# recording, and also so many times quieter (12 dB) than its quiet moments: every microphone and every line
# has some noise of its own, and that is no gap.
SILENT = 1.5 / 32768
QUIETER_THAN_LOUD = 700
QUIETER_THAN_QUIET = 4
QUIET_PERCENTILE = 10
# The sound is looked at in blocks of so many samples. Each gap has a whole one in it.
BLOCK = SHORTEST // 2
# So much of the sound on each side fills the gap.
SIDE = 320


def silent_gaps(audio: np.ndarray) -> list[tuple[int, int]]:
    """The first sample of each short gap, and the first one after it."""
    blocks = audio[: len(audio) // BLOCK * BLOCK].reshape(-1, BLOCK)
    if not len(blocks):
        return []
    peaks = np.maximum(blocks.max(axis=1), -blocks.min(axis=1))
    sound = peaks[peaks >= SILENT]
    if not len(sound):
        return []
    quiet = float(np.percentile(sound, QUIET_PERCENTILE))
    limit = max(SILENT, min(quiet / QUIETER_THAN_QUIET, loud_level(audio) / QUIETER_THAN_LOUD))
    silent = np.concatenate([[False], peaks < limit, [False]])
    edges = np.flatnonzero(silent[1:] != silent[:-1])
    gaps = []
    for first, after in zip(edges[::2].tolist(), edges[1::2].tolist(), strict=True):
        # Not at the ends of the recording: a gap has sound on both sides.
        if first == 0 or after == len(blocks) or (after - first) * BLOCK > LONGEST:
            continue
        # It begins and ends within the blocks beside it, which are not silent.
        before = np.abs(audio[(first - 1) * BLOCK : first * BLOCK]) >= limit
        behind = np.abs(audio[after * BLOCK : (after + 1) * BLOCK]) >= limit
        start = first * BLOCK - int(np.argmax(before[::-1]))
        end = after * BLOCK + int(np.argmax(behind))
        if SHORTEST <= end - start <= LONGEST:
            gaps.append((start, end))
    return gaps


def fill_silent_gaps(audio: np.ndarray) -> int:
    """Fills the short gaps in place, and returns how many there were. A gap gets the last moment before it
    and the first one after it, back and forth, one fading into the other."""
    gaps = silent_gaps(audio)
    for start, end in gaps:
        length = end - start
        before = _on_and_on(audio[max(0, start - SIDE) : start][::-1], length)
        after = _on_and_on(audio[end : end + SIDE], length)[::-1]
        fade = np.arange(length, dtype=np.float32) / length
        audio[start:end] = before * np.sqrt(1 - fade) + after * np.sqrt(fade)
    return len(gaps)


def _on_and_on(sound: np.ndarray, length: int) -> np.ndarray:
    """The sound, then the same backwards, and so on, so that no step in it can be heard as a click."""
    return np.resize(np.concatenate([sound, sound[::-1]]), length)

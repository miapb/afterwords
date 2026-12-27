"""Short moments of complete silence inside speech, as a headset, a busy PC or a program that removes noise
can leave them. The voice model can take two people for one when there are many, so before it listens they are
filled with the sound around them, as call apps fill what gets lost on the way. The files and the speech
model keep them."""

import numpy as np

# Not louder than the last step of 16 bits.
SILENT = 1.5 / 32768
SHORTEST = 160
# A longer silence, half a second or more, ends what somebody says (core/voices.py), and stays.
LONGEST = 8000
# So much of the sound on each side fills the gap.
SIDE = 320


def silent_gaps(audio: np.ndarray) -> list[tuple[int, int]]:
    """The first sample of each short gap, and the first one after it."""
    # Each gap has two samples of this grid or more, so most of the sound needs no closer look.
    step = SHORTEST // 2
    silent = np.concatenate([[False], np.abs(audio[::step]) < SILENT, [False]])
    edges = np.flatnonzero(silent[1:] != silent[:-1])
    gaps = []
    for first, after in zip(edges[::2].tolist(), edges[1::2].tolist(), strict=True):
        # Not at the ends of the recording: a gap has sound on both sides.
        if first == 0 or after * step >= len(audio) or not 2 <= after - first <= LONGEST // step + 1:
            continue
        before = (first - 1) * step
        sound = np.flatnonzero(np.abs(audio[before : after * step + 1]) >= SILENT) + before
        start = int(sound[sound < first * step][-1]) + 1
        end = int(sound[sound > first * step][0])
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

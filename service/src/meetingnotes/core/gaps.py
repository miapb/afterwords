"""Silence that no microphone and no phone line gives, which confuses the voice model. Only that model
hears the sound without it: the files and the speech model keep it.

Short moments of silence inside speech come from a headset, a busy PC or a program that removes noise. The
model can take two people for one when there are many, so they are filled with the sound around them, as call
apps fill what gets lost on the way.

Long ones come before a call begins, or between its first beep and the first word. After such a silence the
model gives somebody who says little in the first half minute the name of whoever spoke before. One after the
call can do the same to its last lines. Those before and after all sound are left out, and the others are
filled with the longest quiet moment of the recording itself. But when more pauses are silent than not, as
after a program that removes noise, silence is what a pause sounds like in that recording. Then it stays: with
noise in it, lines of one person get the other one's name.
"""

import numpy as np

from meetingnotes.core.speech_level import loud_level

SHORTEST = 160
# A longer silence, half a second or more, is a pause between turns (core/voices.py): see drop_long_silences.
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

# Long silences are looked for in blocks of 100 ms. One of half a second has four whole ones in it, wherever
# it begins.
LONG_BLOCK = 1600
LONG_BLOCKS = LONGEST // LONG_BLOCK - 1
# The silence before and after all sound is left out in steps of 10 ms, as the model hears: 90 ms of it can
# already do the harm.
STEP = 160
# Here a block's level is that of all its samples together, not of its loudest one. A long silence is so many
# times quieter than the loud parts (52 dB), and than the quiet moments (18 dB).
LONG_QUIETER_THAN_LOUD = 400
LONG_QUIETER_THAN_QUIET = 8
# Quiet moments that are not so many times quieter than the loud parts (30 dB) are no noise, but sound that
# somebody would hear. Silence is not filled with it.
NOISE_QUIETER_THAN_LOUD = 32
# The noise is the longest stretch no louder than this many times the quiet moments, 20 seconds at most. Below
# half a second it can as well be the end of a word.
AS_QUIET = 1.5
FEWEST_NOISE_BLOCKS = 5
NOISE_BLOCKS = 200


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


def drop_long_silences(audio: np.ndarray) -> tuple[int, int, int]:
    """Fills the long silences in place with the noise of the quiet moments, but for those at the start and at
    the end. Returns the first and the last sample between those two, and how many silences were filled."""
    blocks = audio[: len(audio) // LONG_BLOCK * LONG_BLOCK].reshape(-1, LONG_BLOCK)
    levels = _levels(blocks)
    loud = loud_level(audio)
    limit = max(SILENT, loud / LONG_QUIETER_THAN_LOUD)
    sound = levels[levels >= limit]
    if not len(sound):
        return 0, len(audio), 0
    quiet = float(np.percentile(sound, QUIET_PERCENTILE))
    limit = max(SILENT, min(limit, quiet / LONG_QUIETER_THAN_QUIET))
    start, end = _ends(audio, np.flatnonzero(levels >= limit), limit)
    silences = [
        (at * LONG_BLOCK, (at + length) * LONG_BLOCK)
        for at, length in zip(*(a.tolist() for a in _stretches(levels < limit)), strict=True)
        if start < at * LONG_BLOCK < end and length >= LONG_BLOCKS
    ]
    if not silences or quiet > loud / NOISE_QUIETER_THAN_LOUD:
        return start, end, 0
    begins, lengths = _stretches((levels >= limit) & (levels <= quiet * AS_QUIET))
    longest = int(np.argmax(lengths))
    if lengths[longest] < FEWEST_NOISE_BLOCKS:
        return start, end, 0
    # More pauses are silent than not.
    if len(silences) > np.count_nonzero(lengths >= LONG_BLOCKS):
        return start, end, 0
    # Noise that is only made to be like it does not help the model.
    noise = blocks[begins[longest] :][: min(lengths[longest], NOISE_BLOCKS)].reshape(-1)
    noise = np.concatenate([noise, noise[::-1]])
    for first, after in silences:
        # Piece by piece, as a recording that was left running can have hours of silence.
        for at in range(first, after, len(noise)):
            count = min(len(noise), after - at)
            audio[at : at + count] = noise[:count]
    return start, end, len(silences)


def _levels(pieces: np.ndarray) -> np.ndarray:
    # Without a copy of the sound: a long meeting is hundreds of MB.
    return np.sqrt(np.einsum("ij,ij->i", pieces, pieces) / pieces.shape[1])


def _ends(audio: np.ndarray, sounding: np.ndarray, limit: float) -> tuple[int, int]:
    """Where the sound begins and ends, from the blocks that are not silent."""
    first, last = (int(block) * LONG_BLOCK for block in sounding[[0, -1]])
    steps = _levels(audio[first : first + LONG_BLOCK].reshape(-1, STEP)) >= limit
    start = first + int(np.argmax(steps)) * STEP
    stop, whole = last + LONG_BLOCK, len(audio) // STEP * STEP
    # What is left after the last whole block has to be as loud as a block to count.
    rest = audio[len(audio) // LONG_BLOCK * LONG_BLOCK :]
    if np.sqrt(np.dot(rest, rest) / LONG_BLOCK) >= limit:
        stop = whole
    steps = _levels(audio[last:stop].reshape(-1, STEP)) >= limit
    end = stop - int(np.argmax(steps[::-1])) * STEP
    return start, len(audio) if end == whole else end


def _stretches(such: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Where each stretch of such blocks begins, and how many it has."""
    edges = np.flatnonzero(np.diff(np.concatenate([[False], such, [False]])))
    return edges[::2], edges[1::2] - edges[::2]


def _on_and_on(sound: np.ndarray, length: int) -> np.ndarray:
    """The sound, then the same backwards, and so on, so that no step in it can be heard as a click."""
    return np.resize(np.concatenate([sound, sound[::-1]]), length)

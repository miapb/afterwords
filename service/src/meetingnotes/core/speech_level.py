"""How much to raise a quiet track before looking for speech in it.

Voice detection misses quiet speech: in tests, a meeting recorded 30 dB too low lost nearly half of its
words before the speech model saw them, and 6 % once raised (quality/).
"""

import numpy as np

# The level the loud parts of a track should reach. Ordinary recordings are above it and stay as they are.
TARGET_LEVEL = 0.05
# The loud parts, without the clicks and knocks that would hide how quiet the speech is.
LOUD_PERCENTILE = 99.5
# About 30 dB. More would raise what is only the room.
MAX_GAIN = 32.0
# Every 16th sample is enough for a level, and keeps a long track fast.
STEP = 16


def quiet_gain(audio: np.ndarray) -> float:
    """1.0 for a track that is loud enough, more for a quiet one."""
    return gain_for(loud_level(audio))


def loud_level(audio: np.ndarray) -> float:
    return level_of(audio[::STEP])


def level_of(samples: np.ndarray) -> float:
    """loud_level of every STEP-th sample of a track."""
    return float(np.percentile(np.abs(samples), LOUD_PERCENTILE)) if samples.size else 0.0


def gain_for(level: float) -> float:
    if level <= 0.0:
        return 1.0
    return min(MAX_GAIN, max(1.0, TARGET_LEVEL / level))

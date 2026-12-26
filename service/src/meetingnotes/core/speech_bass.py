"""The bass that a phone or a small headset leaves out, made again for voice detection.

Voice detection goes by the hum of a voice, below 300 Hz. In tests with only 300 to 3,400 Hz, as on a phone,
it found less than half of the speech, in every language. The overtones of a voice beat in time with its hum,
so the size of the sound wave still has it. Noise and most music have no such beat, and are not taken for
speech more often (quality/RESULTS.md).
"""

import numpy as np

SAMPLE_RATE = 16_000
# From a deep voice to a high one.
HUM_HZ = (70.0, 300.0)
# How loud the hum is made, against the size of the sound wave.
STRENGTH = 2.0
# Done in pieces, so that a long track needs little memory. A piece is worked out with the sound around it, so
# that the pieces fit together.
PIECE = 1 << 16
AROUND = 1 << 12


def with_bass(audio: np.ndarray) -> np.ndarray:
    """A copy of 16 kHz sound for voice detection only. It is not for the speech model."""
    out = np.array(audio, dtype=np.float32)
    size = PIECE + 2 * AROUND
    hz = np.fft.rfftfreq(size, 1 / SAMPLE_RATE)
    other = (hz < HUM_HZ[0]) | (hz > HUM_HZ[1])
    for start in range(0, len(out), PIECE):
        first = max(0, start - AROUND)
        spectrum = np.fft.rfft(np.abs(audio[first : start + PIECE + AROUND]), size)
        spectrum[other] = 0
        piece = out[start : start + PIECE]
        piece += STRENGTH * np.fft.irfft(spectrum, size)[start - first :][: len(piece)].astype(np.float32)
    return out

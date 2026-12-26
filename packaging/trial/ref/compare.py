"""How the sound of a film read by Windows differs from the same film read by ffmpeg."""
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

for name, number in (("teams", 1), ("phone", 2)):
    a, _ = sf.read(Path(__file__).with_name(f"{name}.wav"), dtype="float64")
    b, _ = sf.read(Path(sys.argv[1]) / "audio" / str(number) / "system.wav", dtype="float64")
    n = 1 << (len(a) + len(b)).bit_length()
    lag = int(np.argmax(np.fft.irfft(np.fft.rfft(b, n) * np.conj(np.fft.rfft(a, n)), n)))
    lag = lag - n if lag > n // 2 else lag
    x, y = (a, b[lag:]) if lag >= 0 else (a[-lag:], b)
    m = min(len(x), len(y))
    x, y = x[:m], y[:m]
    gain = float(x @ y / (x @ x))
    rest = 10 * np.log10(((y - gain * x) ** 2).sum() / (y**2).sum())
    print(name, "samples", len(a), len(b), "lag", lag, "gain", round(gain, 4), "difference dB", round(rest, 1), flush=True)

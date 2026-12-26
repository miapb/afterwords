"""Cuts the two phone recordings after the talk's end (139 s), writes them down and tells the people apart.
AfterWords' own Python: python.exe -I -X utf8 mic_people.py <folder with the two files>. All on this PC; the
voice model (120 MB, Hugging Face) goes into a scratch folder."""

import sys
import tempfile
import wave
from pathlib import Path

import numpy as np
from meetingnotes.app import make_diarizer
from meetingnotes.config import Settings
from meetingnotes.transcribe_openvino import OpenVinoTranscriber

folder, scratch = Path(sys.argv[1]), Path(tempfile.mkdtemp())
print("scratch folder:", scratch)
writer, people = OpenVinoTranscriber(Settings(), cache_dir=scratch / "cache"), make_diarizer(Settings(), scratch)
for name in ("normal", "untouched"):
    with wave.open(str(folder / f"microphone-{name}.wav")) as f:
        rate = f.getframerate()
        sound = np.frombuffer(f.readframes(139 * rate), "<i2").astype(np.float64)
    # From 48 to 16 kHz, without what is above 8 kHz.
    parts = np.fft.rfft(sound)
    size = len(sound) * 16_000 // rate
    small = np.fft.irfft(parts[: size // 2 + 1], size) * size / len(sound)
    cut = scratch / f"{name}.wav"
    with wave.open(str(cut), "wb") as f:
        f.setnchannels(1), f.setsampwidth(2), f.setframerate(16_000)
        f.writeframes(np.clip(small, -32768, 32767).astype("<i2").tobytes())
    print("==", name, "words")
    print(" ".join(line.text for line in writer.transcribe(cut, "system", language="no").segments))
    print("==", name, "people")
    print(" ".join(f"{t.label[-2:]}:{t.start_ms / 1000:.0f}-{t.end_ms / 1000:.0f}" for t in people.diarize(cut)))

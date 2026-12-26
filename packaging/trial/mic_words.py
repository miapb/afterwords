"""Writes down microphone-normal.wav and microphone-untouched.wav with the installed AfterWords' own speech model and
voice model, on this PC only. Run by AfterWords' own Python:

    <AfterWords>\\...\\python.exe -I -X utf8 mic_words.py <folder with the two files> <talk.wav>

Opens nothing of the person's: no meetings, no database, no key. Nothing is sent."""

import sys
import tempfile
import time
import wave
from pathlib import Path

import numpy as np
from meetingnotes.config import Settings
from meetingnotes.transcribe_openvino import OpenVinoTranscriber


def to_16k(source: Path, target: Path) -> None:
    with wave.open(str(source)) as f:
        rate, sound = f.getframerate(), np.frombuffer(f.readframes(f.getnframes()), "<i2").astype(np.float64)
    if rate != 16_000:
        # Everything above 8 kHz goes first, as it would come back as false tones.
        half = np.fft.rfft(sound)
        half[int(len(half) * 16_000 / rate) :] = 0
        sound = np.fft.irfft(half, len(sound))
        sound = np.interp(np.arange(0, len(sound), rate / 16_000), np.arange(len(sound)), sound)
    with wave.open(str(target), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(16_000)
        f.writeframes(np.clip(sound, -32768, 32767).astype("<i2").tobytes())


def main() -> None:
    folder, talk = Path(sys.argv[1]), Path(sys.argv[2])
    scratch = Path(tempfile.mkdtemp())
    transcriber = OpenVinoTranscriber(Settings(), cache_dir=scratch / "cache")
    for name, source in (("the file itself", talk), ("normal", folder / "microphone-normal.wav"),
                         ("untouched", folder / "microphone-untouched.wav")):  # fmt: skip
        if not source.exists():
            print(f"== {name}: no file")
            continue
        sound = scratch / f"{source.stem}-16k.wav"
        to_16k(source, sound)
        for track in ("system",):
            began = time.perf_counter()
            result = transcriber.transcribe(sound, track, language="no")
            print(f"== {name} ({transcriber.device}, {time.perf_counter() - began:.0f} s)")
            for line in result.segments:
                print(f"{line.start_ms / 1000:.1f}\t{line.text}", flush=True)


if __name__ == "__main__":
    main()

"""Counts how often the app finds the right language by itself.

  uv run python languages.py                    every sample
  uv run python languages.py --only de_fl nl    samples with these starts of their names
  uv run python languages.py --set openvino_model=OpenVINO/whisper-small-int8-ov \\
      --set openvino_model_revision=            the faster model, at its latest version

Each sample is a meeting of its own, as after a recording. Each stretch of LIVE_S seconds of it is also the
start of a meeting, as the live transcript hears it: that has to choose from much less talk.
"""

import argparse
from collections import Counter
from pathlib import Path

import soundfile as sf
from meetingnotes.config import Settings
from meetingnotes.live import DETECT_SPEECH_S
from meetingnotes.transcribe_openvino import OpenVinoTranscriber

from run import DATA, OUT, setting

# Enough to hold DETECT_SPEECH_S of speech with pauses in it.
LIVE_S = 20
RATE = 16_000


def stretches(samples: int, every: int = 1) -> list[tuple[int, int]]:
    """Where each whole stretch starts and ends, in sound samples."""
    step = LIVE_S * RATE
    return [(at, at + step) for at in range(0, samples - step + 1, step * every)]


def table(found: dict[str, Counter[str]]) -> str:
    """One line per language: how many were right, and what the others were taken for."""
    lines = []
    for language, answers in found.items():
        wrong = [f"{n} {code}" for code, n in answers.most_common() if code != language]
        right = f"{language}: {answers[language]} of {answers.total()} right"
        lines.append(f"{right}, others: {', '.join(wrong)}" if wrong else right)
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--only", nargs="*", default=[], metavar="START")
    parser.add_argument("--every", type=int, default=1, help="take one of so many stretches")
    parser.add_argument("--set", action="append", type=setting, default=[], metavar="KEY=VALUE")
    args = parser.parse_args()

    by_language: dict[str, list[Path]] = {}
    for sample in sorted(DATA.glob("*.wav")):
        if not args.only or sample.stem.startswith(tuple(args.only)):
            by_language.setdefault(sample.stem.split("_")[0], []).append(sample)
    if not by_language:
        parser.error(f"no such sample in {DATA}, see README.md")
    transcriber = OpenVinoTranscriber(Settings(**dict(args.set)), cache_dir=OUT / "model-cache")
    meetings: dict[str, Counter[str]] = {}
    starts: dict[str, Counter[str]] = {}
    # Stretches with too little speech, where the app waits for more of it.
    waits: Counter[str] = Counter()
    for language, samples in by_language.items():
        meetings[language], starts[language] = Counter(), Counter()
        for sample in samples:
            meetings[language][transcriber.detect_meeting_language([sample])] += 1
            audio, rate = sf.read(sample, dtype="float32")
            if rate != RATE:
                raise SystemExit(f"{sample.name}: expected {RATE} Hz, got {rate}")
            for start, end in stretches(len(audio), args.every):
                answer = transcriber.live_language([(audio[start:end], 1.0)], DETECT_SPEECH_S)
                if answer is None:
                    waits[language] += 1
                else:
                    starts[language][answer] += 1
        print(table({language: meetings[language]}), "|", table({language: starts[language]}), flush=True)
    print(f"\nAfter the recording\n{table(meetings)}\n\nLive\n{table(starts)}")
    print("Too little speech, not counted:", ", ".join(f"{waits[code]} {code}" for code in starts))


if __name__ == "__main__":
    main()

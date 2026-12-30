"""Checks a recording of a beep at every whole second: is each one there, and at the right time?
Every tenth beep is longer, so that a recording that is whole seconds too short shows too.

For the 3-hour test on a phone, play a file with such beeps on the PC (`--make beeps.wav --hours 3`), record it with the
phone, share the recording and give its path. The first beep sets the time that the others are measured from.
"""

import argparse
import array
import json
import math
import sys
import wave
from pathlib import Path

RATE = 16_000
STEP = RATE // 100  # Looks at 10 ms at a time.


def make(path: Path, hours: float) -> None:
    tone = [int(12_000 * math.sin(2 * math.pi * 1000 * i / RATE)) for i in range(RATE)]
    short, long = (array.array("h", tone[: RATE * tenths // 10] + [0] * (RATE - RATE * tenths // 10)).tobytes() for tenths in (1, 3))
    with wave.open(str(path), "wb") as out:
        out.setparams((1, 2, RATE, 0, "NONE", ""))
        for second in range(round(hours * 3600)):
            out.writeframes(short if second % 10 else long)


def beeps(path: Path) -> tuple[list[tuple[float, bool]], float]:
    """When each beep starts and whether it is a long one, and how long the file is, in seconds."""
    with wave.open(str(path)) as sound:
        if (sound.getframerate(), sound.getnchannels(), sound.getsampwidth()) != (RATE, 1, 2):
            sys.exit("not a 16 kHz recording in one channel with 16 bits")
        length = sound.getnframes() / RATE
        # How much of the 1 kHz tone each piece holds, so that voices and steps count for little.
        wave_sin = [math.sin(2 * math.pi * 1000 * i / RATE) for i in range(STEP)]
        wave_cos = [math.cos(2 * math.pi * 1000 * i / RATE) for i in range(STEP)]
        tone = []
        while len(data := sound.readframes(STEP)) == STEP * 2:
            piece = array.array("h", data)
            tone.append(math.hypot(sum(map(float.__mul__, wave_sin, map(float, piece))), sum(map(float.__mul__, wave_cos, map(float, piece)))))
    loud = sorted(tone)[int(len(tone) * 0.95)] / 3
    starts = [i for i in range(len(tone)) if tone[i] > loud and all(tone[k] <= loud for k in range(max(0, i - 20), i))]
    # A short one ends after 10 pieces; an echo makes it a little longer.
    return [(start / 100, sum(piece > loud for piece in tone[start : start + 30]) > 20) for start in starts], length


def check(path: Path, end: str | None, at_least: float, pauses: int | None = None) -> str:
    found, length = beeps(path)
    if length < at_least:
        sys.exit(f"only {length:.1f} seconds long, expected at least {at_least:.0f}")
    if not found:
        sys.exit("no beeps")
    first = found[0][0]
    long = {round(at - first) % 10 for at, is_long in found if is_long and at + 0.3 < length}
    if len(long) > 1:
        sys.exit("the long beeps moved, so whole seconds are missing or added")
    found = [at for at, _ in found]
    seen = {round(at - first) for at in found}
    missing = [second for second in range(int(length - first)) if second not in seen]
    worst = max(abs(at - first - round(at - first)) for at in found)
    drift = found[-1] - first - round(found[-1] - first)
    lost = "unknown"
    paused = []
    beside = path.with_suffix(".json")
    if beside.exists():
        meta = json.loads(beside.read_text())
        lost = f"{meta['lost_ms']} ms"
        if end and meta["end"] != end:
            sys.exit(f"it ended with {meta['end']}, expected {end}")
        if meta["lost_ms"] >= 1000:
            sys.exit(f"the app counted {lost} of lost sound")
        paused = [(gap["at_ms"] / 1000, (gap["at_ms"] + gap["ms"]) / 1000) for gap in meta["gaps"] if gap["kind"] == "paused"]
        if pauses is not None and len(paused) != pauses:
            sys.exit(f"the app counted {len(paused)} pauses, expected {pauses}")
    # A call may take beeps, but only while the app says that it paused. The phone tells about it up to a second late.
    missing = [second for second in missing if not any(start - 1 < second + first < stop for start, stop in paused)]
    if missing:
        sys.exit(f"{len(missing)} of {int(length - first)} beeps are missing, the first at {missing[0] + first:.0f} seconds")
    return (
        f"{len(found)} beeps in {length:.1f} seconds, none missing{' outside pauses' if paused else ''}, at most {worst * 1000:.0f} ms from its place "
        f"({drift * 1000:+.0f} ms at the end), lost sound {lost}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("path", type=Path, help="a WAV file, or a folder with one")
    parser.add_argument("--make", action="store_true", help="write the test sound to this path instead")
    parser.add_argument("--hours", type=float, default=3)
    parser.add_argument("--end", help="how the app must say that it ended")
    parser.add_argument("--pauses", type=int, help="how many the app must have counted")
    parser.add_argument("--at-least", type=float, default=1, help="seconds")
    args = parser.parse_args()
    if args.make:
        return make(args.path, args.hours)
    files = sorted(args.path.glob("*.wav")) if args.path.is_dir() else [args.path]
    if len(files) != 1:
        sys.exit(f"{len(files)} recordings, expected one")
    print(check(files[0], args.end, args.at_least, args.pauses))


if __name__ == "__main__":
    main()

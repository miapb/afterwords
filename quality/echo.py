"""How much of the others' words ends up as the person's own, on real loudspeakers and microphones.

  uv run python echo.py                every device in data/aec/
  uv run python echo.py --every 10     each tenth one, which takes a tenth of the time
  uv run python echo.py --slips        the two tracks slip against each other twice, by up to 0.1 s each

Reads the <device>_<what>_<mic|lpb>.flac files of the AEC Challenge (see README.md). For each device it
makes a short call: first only the others, on loudspeakers, then the person at the same time as the others.
The app's own speech code writes down the microphone, once as the app does it and once as if there were no
track of the call beside it. Nothing is sent anywhere.
"""

import argparse
import tempfile
from collections.abc import Iterator
from dataclasses import astuple, dataclass
from pathlib import Path

import numpy as np
import soundfile as sf
from meetingnotes.config import Settings
from meetingnotes.transcribe_openvino import OpenVinoTranscriber

from score import Line, Word, compare, line_words, words_of

SOURCE = Path(__file__).parent / "data" / "aec"
RATE = 16_000
PAUSE_S = 3.0
MOST_S = 0.1
OTHERS, OWN = "farend_singletalk", "nearend_singletalk"


@dataclass(frozen=True)
class Call:
    device: str
    # On loudspeakers, as the computer played it, and the person, each by itself.
    heard: np.ndarray
    played: np.ndarray
    own: np.ndarray


@dataclass(frozen=True)
class Counts:
    said: int = 0
    # The others' words, or words nobody said, while only the others talked.
    from_others: int = 0
    # The person's words that were wrong, left out or added while both talked.
    wrong: int = 0

    def __add__(self, other: "Counts") -> "Counts":
        return Counts(*(a + b for a, b in zip(astuple(self), astuple(other), strict=True)))


def calls(folder: Path) -> Iterator[Call]:
    for path in sorted(folder.rglob(f"*_{OTHERS}_mic.flac")):
        device = path.name.removesuffix(f"_{OTHERS}_mic.flac")
        others = path.name.replace("_mic.", "_lpb.")
        files = path, path.with_name(others), path.with_name(f"{device}_{OWN}_mic.flac")
        if all(file.is_file() for file in files):
            sounds = [sf.read(file, dtype="float32")[0] for file in files]
            length = min(map(len, sounds))
            yield Call(device, *(sound[:length] for sound in sounds))


def tracks(call: Call) -> tuple[np.ndarray, np.ndarray, float]:
    """The microphone, the computer's sound, and the second from which the person talks too."""
    pause = np.zeros(round(PAUSE_S * RATE), dtype=np.float32)
    mic = np.concatenate([call.heard, pause, call.heard + call.own])
    system = np.concatenate([call.played, pause, call.played])
    return mic, system, (len(call.heard) + len(pause) / 2) / RATE


def with_slips(system: np.ndarray, call: Call, chance: np.random.Generator) -> np.ndarray:
    """One slip while only the others talk and one while both do, as when the recorder sets the computer's
    track to the clock again."""
    alone_s = len(call.heard) / RATE
    for from_s, to_s in ((1, alone_s - 1), (alone_s + PAUSE_S + 1, 2 * alone_s + PAUSE_S - 1)):
        at, by = round(chance.uniform(from_s, to_s) * RATE), round(chance.uniform(-MOST_S, MOST_S) * RATE)
        silence = np.zeros(abs(by), dtype=np.float32)
        later = [silence, system[at:-by]] if by > 0 else [system[at - by :], silence]
        system = np.concatenate([system[:at], *later])
    return system


def written(transcriber: OpenVinoTranscriber, mic: np.ndarray, system: np.ndarray | None) -> list[Line]:
    with tempfile.TemporaryDirectory() as name:
        folder = Path(name)
        sf.write(folder / "mic.wav", np.clip(mic, -1, 1), RATE, subtype="PCM_16")
        if system is not None:
            sf.write(folder / "system.wav", system, RATE, subtype="PCM_16")
        segments = transcriber.transcribe(folder / "mic.wav", "mic", language="en").segments
    return [Line(s.start_ms / 1000, s.end_ms / 1000, s.text) for s in segments]


def count(said: list[str], lines: list[Line], both_from_s: float) -> Counts:
    words = line_words(lines)
    late = [word for word in words if word.start >= both_from_s]
    result = compare([Word(word) for word in said], [Line(w.start, w.end, w.text) for w in late])
    return Counts(result.said, len(words) - len(late), result.wrong)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--every", type=int, default=1)
    parser.add_argument("--slips", action="store_true")
    args = parser.parse_args()
    chance = np.random.default_rng(1)
    transcriber = OpenVinoTranscriber(Settings(openvino_device="CPU"))
    before = after = Counts()
    print("device: words of the others, then the person's wrong words; without and with the call's track")
    for call in list(calls(SOURCE))[:: args.every]:
        said = words_of(" ".join(line.text for line in written(transcriber, call.own, None)))
        # Some recordings hold no speech.
        if len(said) < 8:
            continue
        mic, system, both_from_s = tracks(call)
        if args.slips:
            system = with_slips(system, call, chance)
        without = count(said, written(transcriber, mic, None), both_from_s)
        with_call = count(said, written(transcriber, mic, system), both_from_s)
        before, after = before + without, after + with_call
        print(
            f"{call.device[:8]}: {without.from_others} > {with_call.from_others}, "
            f"{without.wrong} > {with_call.wrong} of {len(said)}",
            flush=True,
        )
    if not before.said:
        raise SystemExit(f"no recordings in {SOURCE}, see README.md")
    print(f"words of the others written as the person's: {before.from_others} > {after.from_others}")
    print(f"the person's words wrong: {before.wrong / before.said:.1%} > {after.wrong / after.said:.1%}")


if __name__ == "__main__":
    main()

"""How well the app tells voices apart: the number of people it finds, and the lines with the right one.

  uv run python voices.py                      as the app ships, without a number of people
  uv run python voices.py --given              with the right number filled in
  uv run python voices.py --earlier            the model used before Nemotron, still there for some numbers
  uv run python voices.py --only "two people"  only the kinds with this in their name

Run prepare_voices.py first. Each answer is kept in out/, so a run that was stopped goes on where it was.
Answers from another OpenVINO version or model are made again; after a change of the code, give the run
another --name. The models are downloaded into data/ the first time.
"""

import argparse
import hashlib
import itertools
import json
import time
from collections import defaultdict
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path

import soundfile as sf
from meetingnotes import diarize_nemotron
from meetingnotes.app import make_diarizer
from meetingnotes.config import Settings
from meetingnotes.core.speakers import assign_speakers, drop_minor_speakers, fill_gaps
from meetingnotes.diarize_sherpa import SherpaDiarizer
from meetingnotes.models import Segment
from meetingnotes.ports import SpeakerTurn

HERE = Path(__file__).parent
DATA = HERE / "data"
VOICES = DATA / "voices"
OUT = HERE / "out"
# Lines as long as the app's own: a person's speech goes on over a short pause, up to about 8 seconds.
PAUSE_S = 0.5
LINE_S = 8
SHORTEST_LINE_S = 0.4


@dataclass(frozen=True)
class Line:
    start: float
    end: float
    who: str


@dataclass(frozen=True)
class Outcome:
    people: int
    found: int
    right: float


def spoken_lines(turns: list[tuple[float, float, str]]) -> list[Line]:
    by_person = defaultdict(list)
    for start, end, who in turns:
        mine = by_person[who]
        if mine and start - mine[-1][1] < PAUSE_S:
            mine[-1][1] = max(end, mine[-1][1])
        else:
            mine.append([start, end])
    lines = []
    for who, stretches in by_person.items():
        for start, end in stretches:
            count = max(1, -int(-(end - start) // LINE_S))
            size = (end - start) / count
            if size >= SHORTEST_LINE_S:
                lines += [Line(start + i * size, start + (i + 1) * size, who) for i in range(count)]
    return sorted(lines, key=lambda line: (line.start, line.end, line.who))


def judge(turns: list[tuple[float, float, str]], found: list[SpeakerTurn], given: bool) -> Outcome:
    """What the app would show for lines like these, with its own rules, against who really spoke."""
    lines = spoken_lines(turns)
    segments = [
        Segment(track="system", start_ms=round(a.start * 1000), end_ms=round(a.end * 1000), text="")
        for a in lines
    ]
    weights = [s.end_ms - s.start_ms for s in segments]
    labels = assign_speakers(segments, found)
    if not given:
        labels = drop_minor_speakers(labels, weights)
    labels = fill_gaps(labels)
    shared: dict[tuple[str, str], int] = defaultdict(int)
    for line, label, weight in zip(lines, labels, weights, strict=True):
        if label is not None:
            shared[(line.who, label)] += weight
    people = sorted({line.who for line in lines})
    voices = sorted({label for label in labels if label is not None})
    return Outcome(len(people), len(voices), best_match(people, voices, shared) / sum(weights))


def best_match(people: list[str], voices: list[str], shared: dict[tuple[str, str], int]) -> int:
    """The most time that is right when each voice stands for one person."""
    if len(people) <= len(voices):
        options = (zip(people, chosen, strict=True) for chosen in itertools.permutations(voices, len(people)))
    else:
        options = (zip(chosen, voices, strict=True) for chosen in itertools.permutations(people, len(voices)))
    return max((sum(shared.get(pair, 0) for pair in option) for option in options), default=0)


def made_with() -> str:
    graph = hashlib.sha256(diarize_nemotron.GRAPH_PATH.read_bytes()).hexdigest()[:12]
    weights = diarize_nemotron.MODEL_FILES[0].sha256[:12]
    return f"openvino {version('openvino')}, graph {graph}, weights {weights}"


def report(outcomes: dict[str, list[Outcome]]) -> str:
    rows = ["| Recordings | Right number of people | Too few | Too many | Right person | Worst |"]
    rows.append("| --- | --- | --- | --- | --- | --- |")
    for kind, all_of in sorted(outcomes.items()):
        few = sum(o.found < o.people for o in all_of)
        many = sum(o.found > o.people for o in all_of)
        right = sum(o.right for o in all_of) / len(all_of)
        rows.append(
            f"| {kind} | {len(all_of) - few - many} of {len(all_of)} | {few} | {many} "
            f"| {right:.1%} | {min(o.right for o in all_of):.0%} |"
        )
    return "\n".join(rows)


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--given", action="store_true")
    parser.add_argument("--earlier", action="store_true")
    parser.add_argument("--only", default="")
    parser.add_argument("--name", default="app")
    args = parser.parse_args()

    samples = json.loads((VOICES / "voices.json").read_text(encoding="utf-8"))
    samples = [s for s in samples if args.only in s["kind"]]
    name = "-".join([args.name] + ["earlier"] * args.earlier + ["given"] * args.given)
    kept = OUT / f"voices-{name}.jsonl"
    OUT.mkdir(exist_ok=True)
    answers = {}
    if kept.is_file():
        old = map(json.loads, kept.read_text(encoding="utf-8").splitlines())
        answers = {a["name"]: a for a in old if a["made_with"] == made_with()}
    diarizer = SherpaDiarizer(DATA) if args.earlier else make_diarizer(Settings(), DATA)
    outcomes = defaultdict(list)
    audio_s = run_s = 0.0
    for sample in samples:
        path = VOICES / f"{sample['name']}.wav"
        if sample["name"] not in answers:
            began = time.perf_counter()
            turns = diarizer.diarize(path, speakers=sample["people"] if args.given else None)
            answer = {
                "name": sample["name"],
                "made_with": made_with(),
                "run_s": time.perf_counter() - began,
                "turns": [(t.start_ms, t.end_ms, t.label) for t in turns],
            }
            answers[sample["name"]] = answer
            with kept.open("a", encoding="utf-8") as file:
                file.write(json.dumps(answer) + "\n")
        answer = answers[sample["name"]]
        found = [SpeakerTurn(*t) for t in answer["turns"]]
        outcomes[sample["kind"]].append(judge(sample["turns"], found, args.given))
        audio_s += sf.info(str(path)).duration
        run_s += answer["run_s"]
    print(report(outcomes))
    speed = f"{audio_s / run_s:.0f}x real time"
    print(f"\n{audio_s / 60:.0f} minutes of sound in {run_s / 60:.1f} minutes, {speed}")


if __name__ == "__main__":
    main()

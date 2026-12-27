"""Recordings with one, two or more people, and who really spoke when. For voices.py.

  uv run python prepare_voices.py

Reads two public sets from data/ (see README.md) and writes data/voices/*.wav with voices.json. English:
AMI meetings from one microphone on the table. Norwegian: talk shows and podcasts, one person at a time.
"""

import io
import itertools
import json
import random
import tarfile
from collections import Counter, defaultdict
from collections.abc import Iterable
from pathlib import Path

import numpy as np
import soundfile as sf

DATA = Path(__file__).parent / "data"
VOICES = DATA / "voices"
RATE = 16_000
STEPS_PER_S = 100
SHORT_S = 120
# Someone who says less than this, or than this share of the other, is not a fair test of a pair.
MIN_SPOKEN_S = 10
MIN_SHARE = 0.1

# (start, end, person) in seconds
Turns = list[tuple[float, float, str]]


def spoken(turns: Turns) -> Counter[str]:
    total: Counter[str] = Counter()
    for start, end, who in turns:
        total[who] += end - start
    return total


def is_fair_pair(turns: Turns) -> bool:
    said = spoken(turns).values()
    return len(said) == 2 and min(said) >= max(MIN_SPOKEN_S, MIN_SHARE * max(said))


def runs(on: np.ndarray) -> list[tuple[int, int]]:
    edges = np.flatnonzero(np.diff(np.concatenate([[0], on.astype(int), [0]])))
    return list(zip(edges[::2].tolist(), edges[1::2].tolist(), strict=True))


def only(audio: np.ndarray, turns: Turns, keep: Iterable[str], limit_s: float) -> tuple[np.ndarray, Turns]:
    """The moments in which nobody but `keep` speaks, with pauses of at most a second."""
    steps = len(audio) * STEPS_PER_S // RATE
    speaks = {who: np.zeros(steps, bool) for _, _, who in turns}
    for start, end, who in turns:
        speaks[who][int(start * STEPS_PER_S) : int(end * STEPS_PER_S)] = True
    keep = list(keep)
    wanted = np.any([speaks[who] for who in keep], axis=0)
    nobody = np.zeros(steps, bool)
    others = np.any([nobody, *(on for who, on in speaks.items() if who not in keep)], axis=0)
    # A little wider, so that none of it is heard.
    others = np.convolve(others, np.ones(21), "same") > 0
    use = np.zeros(steps, bool)
    pause = 0
    for i in np.flatnonzero(~others):
        pause = 0 if wanted[i] else pause + 1
        use[i] = pause <= STEPS_PER_S
    for start, end in runs(use):
        if end - start < STEPS_PER_S // 2 or not wanted[start:end].any():
            use[start:end] = False
    kept = np.flatnonzero(use)[: int(limit_s * STEPS_PER_S)]
    size = RATE // STEPS_PER_S
    sound = audio[(kept[:, None] * size + np.arange(size)).ravel()]
    placed = [(a / STEPS_PER_S, b / STEPS_PER_S, who) for who in keep for a, b in runs(speaks[who][kept])]
    return sound, sorted(placed)


def shorter(audio: np.ndarray, turns: Turns) -> tuple[np.ndarray, Turns]:
    return audio[: SHORT_S * RATE], [(a, min(b, SHORT_S), who) for a, b, who in turns if a < SHORT_S]


def far_away(audio: np.ndarray, turns: Turns, rng: np.random.Generator) -> np.ndarray:
    """The person who says least, 12 dB quieter and with the echo of a room, as if across the table."""
    t = np.arange(RATE // 2) / RATE
    room = rng.normal(size=len(t)) * 10 ** (-3 * t / 0.5)
    room *= 0.7 / np.sqrt((room**2).sum())
    room[0] += 0.7
    size = len(audio) + len(room)
    echo = np.fft.irfft(np.fft.rfft(audio, size) * np.fft.rfft(room, size), size)[: len(audio)]
    who = spoken(turns).most_common()[-1][0]
    theirs = np.zeros(len(audio), bool)
    for start, end, speaker in turns:
        if speaker == who:
            theirs[int(start * RATE) : int(end * RATE)] = True
    return np.where(theirs, echo * 10 ** (-12 / 20), audio) + rng.normal(size=len(audio)) * 3e-4


class Set:
    def __init__(self) -> None:
        self.samples: list[dict] = []
        VOICES.mkdir(parents=True, exist_ok=True)

    def add(self, name: str, kind: str, audio: np.ndarray, turns: Turns) -> None:
        sf.write(VOICES / f"{name}.wav", audio.astype(np.float32), RATE, subtype="PCM_16")
        turns = [(round(a, 3), round(b, 3), who) for a, b, who in turns if b - a > 0.02]
        self.samples.append({"name": name, "kind": kind, "people": len(spoken(turns)), "turns": turns})

    def add_pair(self, name: str, language: str, audio: np.ndarray, turns: Turns, far: bool) -> None:
        if not is_fair_pair(turns):
            return
        self.add(name, f"{language}, two people", audio, turns)
        short, short_turns = shorter(audio, turns)
        if len(audio) > SHORT_S * RATE and is_fair_pair(short_turns):
            self.add(f"{name}_short", f"{language}, two people, 2 min", short, short_turns)
        if far and is_fair_pair(short_turns):
            sound = far_away(short, short_turns, np.random.default_rng(0))
            self.add(f"{name}_far", f"{language}, two people, one far away, 2 min", sound, short_turns)


def add_english(out: Set) -> None:
    import pyarrow.parquet as pq

    chance = random.Random(1)
    files = sorted((DATA / "ami-sdm").glob("*.parquet"))
    meetings = itertools.chain.from_iterable(pq.read_table(path).to_pylist() for path in files)
    for i, row in enumerate(meetings):
        audio, _ = sf.read(io.BytesIO(row["audio"]["bytes"]), dtype="float32")
        turns = list(zip(row["timestamps_start"], row["timestamps_end"], row["speakers"], strict=True))
        people = sorted(set(row["speakers"]))
        # Ten minutes from the third, when everyone has sat down.
        first, last = 180, 780
        inside = [
            (max(a, first) - first, min(b, last) - first, who)
            for a, b, who in turns
            if a < last and b > first
        ]
        out.add(f"en{i:02d}_all", "English, group", audio[first * RATE : last * RATE], inside)
        pairs = list(itertools.combinations(people, 2))
        for j, pair in enumerate(chance.sample(pairs, 2)):
            out.add_pair(f"en{i:02d}_two{j}", "English", *only(audio, turns, pair, 300), far=False)
        for j, who in enumerate(chance.sample(people, 2)):
            sound, placed = only(audio, turns, [who], 180)
            if len(sound) >= 60 * RATE:
                out.add(f"en{i:02d}_one{j}", "English, one person", sound, placed)


def add_norwegian(out: Set) -> None:
    folder = DATA / "nb_samtale"
    sounds: dict[str, np.ndarray] = {}
    for path in sorted(folder.glob("test_*.tar.gz")):
        with tarfile.open(path) as archive:
            for member in archive:
                file = archive.extractfile(member) if member.name.endswith(".wav") else None
                if file:
                    sounds[Path(member.name).name] = sf.read(io.BytesIO(file.read()), dtype="float32")[0]
    sources = defaultdict(list)
    for line in (folder / "test_metadata.jsonl").read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if not row["overlap_previous"] and not row["overlap_next"] and Path(row["file_name"]).name in sounds:
            sources[row["source_file_id"]].append(row)
    rng = np.random.default_rng(0)

    def joined(rows: list[dict], people: Iterable[str], limit_s: float) -> tuple[np.ndarray, Turns]:
        parts, turns, at = [], [], 0.0
        for row in sorted(rows, key=lambda r: int(r["segment_id"].split("-")[0])):
            if row["speaker_id"] not in people or at > limit_s:
                continue
            sound = sounds[Path(row["file_name"]).name]
            sound = sound if sound.ndim == 1 else sound.mean(axis=1)
            parts += [sound, rng.normal(0, 1e-4, int(0.4 * RATE))]
            turns.append((at, at + len(sound) / RATE, row["speaker_id"]))
            at += len(sound) / RATE + 0.4
        return np.concatenate(parts), turns

    for source, rows in sorted(sources.items()):
        said = Counter()
        for row in rows:
            said[row["speaker_id"]] += row["duration"]
        people = [who for who, seconds in said.most_common() if seconds >= 12]
        if len(people) >= 3:
            out.add(f"no_{source}_all", "Norwegian, group", *joined(rows, people, 600))
        for j, pair in enumerate(list(itertools.combinations(people, 2))[:3]):
            out.add_pair(f"no_{source}_two{j}", "Norwegian", *joined(rows, pair, 300), far=True)
        for who in people[:2]:
            if said[who] >= 60:
                out.add(f"no_{source}_one{who}", "Norwegian, one person", *joined(rows, [who], 180))


def main() -> None:
    out = Set()
    add_english(out)
    add_norwegian(out)
    (VOICES / "voices.json").write_text(json.dumps(out.samples), encoding="utf-8")
    for kind, count in sorted(Counter(s["kind"] for s in out.samples).items()):
        print(f"{kind}: {count}")


if __name__ == "__main__":
    main()

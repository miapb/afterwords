"""Read sentences from FLEURS joined into samples, the same way for each language.

  uv run python prepare_fleurs.py               every language below
  uv run python prepare_fleurs.py de_de nl_nl   these ones
  uv run python prepare_fleurs.py --level fr_fr   each sentence made equally loud, as fr_level1.wav and so on

Reads <language>.tsv and <language>.tar.gz, the test part, from data/fleurs/ (see README.md). Each sentence
is used once, although FLEURS has up to three people reading it.
"""

import argparse
import csv
import io
import json
import random
import tarfile
from pathlib import Path

import numpy as np
import soundfile as sf

from prepare_npsc import timed_words

DATA = Path(__file__).parent / "data"
SOURCE = DATA / "fleurs"
# FLEURS's name for the language, and the speech model's.
LANGUAGES = {
    "nb_no": "no",
    "en_us": "en",
    "de_de": "de",
    "fr_fr": "fr",
    "nl_nl": "nl",
    "sv_se": "sv",
    "da_dk": "da",
}
SAMPLES = 4
SECONDS = 300
PAUSE_S = 0.5
RATE = 16_000
# How loud --level makes a sentence: about as loud as the Norwegian ones are.
LEVEL_DB = -25.0
Clip = tuple[str, str, float]


def pick(rows: list[list[str]], seed: int = 218) -> list[Clip]:
    """One reading of each sentence, in a mixed order that is the same each time: file, text and seconds."""
    rows = sorted(rows, key=lambda row: row[1])
    random.Random(seed).shuffle(rows)
    first = {row[0]: row for row in reversed(rows)}
    return [(row[1], row[2], int(row[5]) / RATE) for row in rows if first[row[0]] is row]


def share_out(clips: list[Clip]) -> list[list[Clip]]:
    """The clips of each sample. No clip is cut, so a sample is a little shorter than SECONDS."""
    samples: list[list[Clip]] = [[]]
    filled = 0.0
    for clip in clips:
        length = clip[2] + PAUSE_S
        if filled + length > SECONDS:
            if len(samples) == SAMPLES:
                return samples
            samples.append([])
            filled = 0.0
        samples[-1].append(clip)
        filled += length
    raise SystemExit("not enough sentences: is the whole test part there?")


def levelled(clip: np.ndarray) -> np.ndarray:
    gain = 10 ** (LEVEL_DB / 20) / max(float(np.sqrt(np.mean(clip**2))), 1e-9)
    return np.clip(clip * np.float32(gain), -1.0, 1.0)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("languages", nargs="*", metavar="LANGUAGE", help=", ".join(LANGUAGES))
    parser.add_argument("--level", action="store_true", help="make each sentence equally loud")
    args = parser.parse_args()
    for name in args.languages or LANGUAGES:
        with (SOURCE / f"{name}.tsv").open(encoding="utf-8", newline="") as file:
            samples = share_out(pick(list(csv.reader(file, delimiter="\t", quoting=csv.QUOTE_NONE))))
        wanted = {clip[0] for sample in samples for clip in sample}
        sound: dict[str, np.ndarray] = {}
        with tarfile.open(SOURCE / f"{name}.tar.gz") as archive:
            for member in archive:
                file_name = Path(member.name).name
                if file_name in wanted:
                    clip, rate = sf.read(io.BytesIO(archive.extractfile(member).read()), dtype="float32")
                    if rate != RATE:
                        raise SystemExit(f"{file_name}: expected {RATE} Hz, got {rate}")
                    sound[file_name] = levelled(clip) if args.level else clip
        for number, clips in enumerate(samples, start=1):
            words: list[dict] = []
            pieces: list[np.ndarray] = []
            at = 0.0
            for file_name, text, _ in clips:
                length = len(sound[file_name]) / RATE
                # Nobody knows who read what, so the sentence stands for the speaker.
                words += timed_words(text, at, length, file_name)
                pieces += [sound[file_name], np.zeros(round(PAUSE_S * RATE), dtype="float32")]
                at += length + PAUSE_S
            sample = DATA / f"{LANGUAGES[name]}_{'level' if args.level else 'fleurs'}{number}"
            sf.write(sample.with_suffix(".wav"), np.concatenate(pieces), RATE)
            sample.with_suffix(".ref.json").write_text(
                json.dumps(words, ensure_ascii=False), encoding="utf-8"
            )
            print(f"{sample.name}: {len(words)} words, {len(clips)} sentences, {at:.0f} s")


if __name__ == "__main__":
    main()

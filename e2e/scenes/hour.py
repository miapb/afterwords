"""Speaks a meeting of a full hour: python hour.py <language> <folder with the voices> <folder>

Writes mic.flac (what the microphone hears), system.flac (what the computer plays) and said.json, as scene.py
does. What is said is in hour/<language>.json: the start, then one shop after the other, with a break in the
middle, and the end. An hour of sound is too big for the repository, so the computer that runs the test makes
it. Get the voices as make_speech.py says, then:
  uv run --no-project --with piper-tts==1.9.2 --with soundfile --with numpy hour.py ...
Swedish and Danish have no such voices: make_hour.py spoke their lines, which are in speech/hour-<language>.
`--shops 1` makes a short one, to try the test itself."""

import argparse
import json
from collections.abc import Callable
from hashlib import sha256
from pathlib import Path

import numpy as np
import soundfile as sf

HERE = Path(__file__).parent
RATE = 48_000
# The voice of each person, of those that differ clearly and that the speech model writes with full stops.
VOICES = {
    "en": ("en_GB-vctk-medium", {"me": 9, "kari": 44, "ola": 16, "eva": 61}, {"length_scale": 1.2}),
    "no": (
        "no_NO-nvcc-medium",
        {"me": 6, "kari": 9, "ola": 2, "eva": 4},
        {"length_scale": 1.3, "noise_scale": 0.35, "noise_w_scale": 0.4},
    ),
}
HOUR_S, BREAK_S, SHOPS = 3600.0, 120.0, 20
# People think before they answer, and look for the next page between two shops. How long, against each other.
NEXT_SHOP = 3.0


def meeting(language: str, shops: int) -> list[tuple[str, str, int, float]]:
    """Who says each line, what, in which part of the meeting, and how long it is quiet before it: a number of
    pauses, or for the break its seconds below zero. The shops are numbered from 1."""
    talk = json.loads((HERE / "hour" / f"{language}.json").read_text(encoding="utf-8"))
    rng = np.random.default_rng(6)
    said = [(person, text, 0, rng.uniform(0.4, 1.6)) for person, text in talk["start"]]
    for n, shop in enumerate(talk["places"][:shops], 1):
        for i, (person, text) in enumerate(talk["topics"][n % len(talk["topics"])]):
            pause = NEXT_SHOP if i == 0 else rng.uniform(0.4, 1.6)
            said.append((person.format(**shop), text.format(**shop), n, pause))
        if n == shops // 2:
            (person, before), (back, after) = talk["break"]
            said += [(person, before, n, NEXT_SHOP), (back, after, n, -BREAK_S)]
    return said + [(person, text, shops + 1, rng.uniform(0.4, 1.6)) for person, text in talk["end"]]


def spoken(language: str, person: str, text: str) -> Path:
    """The file of a line that make_hour.py spoke. A line that changes gets another name."""
    name = sha256(f"{person}: {text}".encode()).hexdigest()[:10]
    return HERE / "speech" / f"hour-{language}" / f"{name}.ogg"


def voices(language: str, folder: Path) -> Callable[[str, str], tuple[np.ndarray, int]]:
    if language not in VOICES:
        return lambda person, text: sf.read(spoken(language, person, text), dtype="float32")
    from piper_tts import PiperVoice, SynthesisConfig

    name, people, how = VOICES[language]
    voice = PiperVoice.load(folder / f"{name}.onnx")

    def says(person: str, text: str) -> tuple[np.ndarray, int]:
        pieces = list(voice.synthesize(text, SynthesisConfig(speaker_id=people[person], **how)))
        return np.concatenate([piece.audio_float_array for piece in pieces]), pieces[0].sample_rate

    return says


class Speaker:
    def __init__(self, language: str, folder: Path) -> None:
        self._voices = voices(language, folder)
        self._spoken: dict[tuple[str, str], np.ndarray] = {}

    def says(self, person: str, text: str) -> np.ndarray:
        """A line that is said in every shop sounds the same in each."""
        if (person, text) not in self._spoken:
            sound, rate = self._voices(person, text)
            loud = np.flatnonzero(np.abs(sound) > 0.01 * np.abs(sound).max())
            sound = 0.5 * sound[loud[0] : loud[-1] + 1] / np.abs(sound).max()
            at = np.arange(0, len(sound), rate / RATE)
            self._spoken[person, text] = np.interp(at, np.arange(len(sound)), sound).astype(np.float32)
        return self._spoken[person, text]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("language", choices=[file.stem for file in (HERE / "hour").iterdir()])
    parser.add_argument("voices", type=Path)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--shops", type=int, help="a short meeting with so many, to try the test itself")
    asked = parser.parse_args()
    speaker = Speaker(asked.language, asked.voices)
    # As many shops as an hour has room for, and the rest of it for the pauses.
    for shops in [asked.shops] if asked.shops else range(SHOPS, 0, -1):
        lines = meeting(asked.language, shops)
        spoken_s = sum(len(speaker.says(person, text)) for person, text, _, _ in lines) / RATE
        quiet_s = BREAK_S * any(pause < 0 for *_, pause in lines)
        pause_s = (HOUR_S - spoken_s - quiet_s) / sum(pause for *_, pause in lines if pause > 0)
        if asked.shops or pause_s >= 0.8:
            break
    pause_s = 1.2 if asked.shops else pause_s
    asked.folder.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(1)
    said, at = [], 0
    with (
        sf.SoundFile(asked.folder / "mic.flac", "w", RATE, 1, "PCM_16") as mic,
        sf.SoundFile(asked.folder / "system.flac", "w", RATE, 1, "PCM_16") as system,
    ):

        def play(sound: np.ndarray, person: str) -> None:
            nonlocal at
            hiss = rng.normal(0, 10 ** (-62 / 20), len(sound)).astype(np.float32)
            mic.write(sound + hiss if person == "me" else hiss)
            system.write(np.zeros_like(sound) if person == "me" else sound)
            at += len(sound)

        for person, text, shop, pause in lines:
            play(np.zeros(round(RATE * (pause * pause_s if pause > 0 else -pause)), np.float32), "me")
            start = at / RATE
            play(speaker.says(person, text), person)
            what = {"person": person, "track": "mic" if person == "me" else "system"}
            when = {"shop": shop, "start": start, "end": at / RATE}
            said.append(what | {"language": asked.language, "text": text} | when)
    (asked.folder / "said.json").write_text(json.dumps(said, ensure_ascii=False), encoding="utf-8")
    words = sum(len(line["text"].split()) for line in said)
    print(f"{at / RATE / 60:.1f} minutes, {shops} shops, {len(said)} lines, {words} words, {pause_s:.1f} s")


if __name__ == "__main__":
    main()

"""Mixes one invented meeting out of the lines in speech/: python scene.py <scene> <folder>

Writes mic.wav (what the microphone hears), system.wav (what the computer plays) and said.json: each line with
its person, its track and when it is said."""

import json
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

HERE = Path(__file__).parent
CLEANED = HERE / "cleaned" / "one-room-far.ogg"
RATE = 48_000
CALL = ["me-1", "kari-1", "me-2", "ola-1", "me-3", "kari-2", "ola-2", "me-4", "kari-3", "ola-3", "me-5",
        "kari-4", "ola-4", "me-6"]  # fmt: skip
LISTENING = ["kari-1", "ola-1", "me-2", "kari-2", "ola-2", "kari-3", "ola-3", "kari-4", "ola-4", "me-6"]
PAUSE_S = 0.7


def db(value: float) -> float:
    return 10 ** (value / 20)


def filtered(sound: np.ndarray, response: np.ndarray) -> np.ndarray:
    size = len(sound) + len(response) - 1
    return np.fft.irfft(np.fft.rfft(sound, size) * np.fft.rfft(response, size), size)[: len(sound)].astype(
        np.float32
    )


def room(rng: np.random.Generator, metres: float, direct: float) -> np.ndarray:
    """How a room answers a click `metres` away: the sound itself, and an echo that dies out in 0.4 s.
    `direct` is how much stronger the sound itself is than all of the echo."""
    time = np.arange(int(0.4 * RATE)) / RATE
    echo = rng.normal(size=len(time)) * 10 ** (-3 * time / 0.4)
    # Walls and furniture take the high notes first.
    echo = np.convolve(echo, np.ones(8) / 8, "same")
    echo /= np.sqrt((echo**2).sum())
    response = np.concatenate([np.zeros(int(metres / 343 * RATE)), echo])
    response[int(metres / 343 * RATE)] += direct
    return response / np.sqrt((response**2).sum())


def load(file: Path) -> np.ndarray:
    sound, rate = sf.read(file, dtype="float32")
    at = np.arange(0, len(sound), rate / RATE)
    return np.interp(at, np.arange(len(sound)), sound).astype(np.float32)


class Scene:
    def __init__(
        self,
        lines: list[str],
        mic: tuple[str, ...] = ("me",),
        over: dict[str, float] | None = None,
        pause: float = PAUSE_S,
    ):
        """The lines one after the other, `pause` seconds between them, those of the people in `mic` into the
        microphone. The lines in `over` begin that many seconds before the one before them ends."""
        texts = json.loads((HERE / "talk.json").read_text(encoding="utf-8"))
        sounds = {line: load(HERE / "speech" / f"{line}.ogg") for line in lines}
        length = sum(len(s) for s in sounds.values()) / RATE + (len(lines) + 1) * pause
        self.mic, self.system = (np.zeros(int(length * RATE), np.float32) for _ in range(2))
        self.people: dict[str, np.ndarray] = {}
        self.said = []
        start = pause
        for line in lines:
            person, text = texts[line]
            if over and line in over:
                start -= pause + over[line]
            track = "mic" if person in mic else "system"
            own = self.people.setdefault(person, np.zeros_like(self.mic))
            at = int(start * RATE)
            own[at : at + len(sounds[line])] = sounds[line]
            end = start + len(sounds[line]) / RATE
            self.said.append({"person": person, "track": track, "text": text, "start": start, "end": end})
            start = max(end, self.said[-2]["end"] if len(self.said) > 1 else 0) + pause
        for person, sound in self.people.items():
            if person in mic:
                self.mic += sound
            else:
                self.system += sound

    def noise(self, level: float) -> None:
        """The hiss of a microphone in a quiet office."""
        self.mic += np.random.default_rng(1).normal(0, db(level), len(self.mic)).astype(np.float32)

    def ventilation(self, level: float) -> None:
        """The air in a room: the deeper, the louder, down to 50 Hz."""
        notes = np.fft.rfft(np.random.default_rng(4).normal(size=len(self.mic)))
        notes /= np.sqrt(np.maximum(np.fft.rfftfreq(len(self.mic), 1 / RATE), 50))
        air = np.fft.irfft(notes, len(self.mic))
        self.mic += (db(level) * air / np.sqrt((air**2).mean())).astype(np.float32)


def call() -> Scene:
    scene = Scene(CALL)
    scene.noise(-62)
    return scene


def quiet_microphone() -> Scene:
    scene = Scene(CALL)
    scene.noise(-62)
    scene.mic *= db(-30)
    return scene


def mostly_listening() -> Scene:
    """A headset that lets a little of the others through, before the person has said anything. With shorter
    pauses and a little noise the voice model now and then takes Kari and Ola for one, which is not what this
    is about."""
    scene = Scene(LISTENING, pause=1.5)
    scene.mic += db(-38) * scene.system
    scene.noise(-62)
    return scene


def loudspeakers(over: dict[str, float] | None = None) -> Scene:
    """No headset: the microphone hears the others from the loudspeakers, through the room."""
    scene = Scene(CALL, over=over)
    rng = np.random.default_rng(2)
    scene.mic = filtered(scene.mic, room(rng, 0.5, 3)) + db(-10) * filtered(scene.system, room(rng, 0.8, 1.5))
    scene.noise(-60)
    return scene


def both_at_once() -> Scene:
    """On loudspeakers, and people begin before the others have finished."""
    return loudspeakers({"me-2": 1.5, "me-3": 2.0, "kari-2": 1.0, "me-4": 2.5, "me-5": 1.5, "me-6": 2.0})


def one_room() -> Scene:
    """Kari sits in the same room and shares the microphone; Ola is on the call, with headsets."""
    scene = Scene(CALL, mic=("me", "kari"))
    rng = np.random.default_rng(3)
    near, far = room(rng, 0.5, 3), room(rng, 1.8, 1)
    scene.mic = filtered(scene.people["me"], near) + db(-8) * filtered(scene.people["kari"], far)
    scene.noise(-60)
    return scene


def one_room_far() -> Scene:
    """Two people in one room and nobody on the call. Kari sits at the other end, much weaker than the person
    at the microphone, and the ventilation is on. After a change here, run make_cleaned.py."""
    scene = Scene([f"norsk-{n}" for n in (*range(1, 7), *range(9, 17), 7, 8)], mic=("me", "kari"))
    rng = np.random.default_rng(3)
    near, far = room(rng, 0.6, 3), room(rng, 2.5, 1)
    scene.mic = filtered(scene.people["me"], near) + db(-15) * filtered(scene.people["kari"], far)
    scene.ventilation(-46)
    scene.noise(-66)
    return scene


def one_room_far_cleaned() -> Scene:
    """The same meeting on a PC that removes noise. It takes Kari's weak voice for noise too and cuts holes
    in it."""
    scene = one_room_far()
    cleaned = load(CLEANED)
    if len(cleaned) != len(scene.mic):
        raise SystemExit("one-room-far has changed: run make_cleaned.py again")
    scene.mic = cleaned
    return scene


def one_after_the_other() -> Scene:
    """The speech model writes these voices without full stops, and puts two people in one line."""
    scene = Scene(["me-1", "joined-1", "joined-2", "me-4", "joined-3", "joined-4", "me-5", "joined-5", "joined-6",
                   "me-6"])  # fmt: skip
    scene.noise(-62)
    return scene


def norwegian() -> Scene:
    scene = Scene([f"norsk-{n}" for n in range(1, 9)])
    scene.noise(-62)
    return scene


SCENES = {
    f.__name__.replace("_", "-"): f
    for f in (call, quiet_microphone, mostly_listening, loudspeakers, both_at_once, one_room, one_room_far,
              one_room_far_cleaned, one_after_the_other, norwegian)
}


if __name__ == "__main__":
    name, folder = sys.argv[1], Path(sys.argv[2])
    scene = SCENES[name]()
    for track in ("mic", "system"):
        sf.write(folder / f"{track}.wav", np.clip(getattr(scene, track), -1, 1), RATE, "PCM_16")
    (folder / "said.json").write_text(json.dumps(scene.said, ensure_ascii=False), encoding="utf-8")

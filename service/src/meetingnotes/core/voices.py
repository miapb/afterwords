"""Who speaks when, around the Nemotron 3 Diarization model: its input frames, the memory of earlier
voices it is given with each stretch of sound, and speaker turns from its answers.

The memory is why a voice keeps its number through a long meeting. It is a changed version, for numpy, of
the Sortformer code in Hugging Face's transformers: Copyright 2026 The HuggingFace Inc. team, Apache
License 2.0, see THIRD_PARTY.md.
"""

import functools
import math
from collections import Counter
from collections.abc import Collection

import numpy as np

from meetingnotes.ports import SpeakerTurn

SAMPLE_RATE = 16_000
MAX_VOICES = 8
MELS = 128
# One input frame each 10 ms; the model joins 8 of them into one step of 80 ms.
HOP = 160
FRAMES_PER_STEP = 8
FFT = 512
WINDOW = 400
PREEMPHASIS = 0.97
LOG_FLOOR = 2.0**-24
EMBEDDING = 512

# How many steps of earlier sound stand for all voices so far, and how many of those are silence.
MEMORY_STEPS = 264
SILENT_STEPS_PER_VOICE = 1
# New steps wait here first, and move to the memory this many at a time.
RECENT_STEPS = 40
MOVED_STEPS = 300

SPEECH = 0.5
# A pause shorter than this does not end a turn, and a shorter turn is left out.
MIN_PAUSE_MS = 500
MIN_TURN_MS = 300


def _to_mel(hz: float) -> float:
    linear = hz / (200 / 3)
    return linear if hz < 1000 else 15 + math.log(hz / 1000) * 27 / math.log(6.4)


def _to_hz(mel: np.ndarray) -> np.ndarray:
    return np.where(mel < 15, mel * 200 / 3, 1000 * np.exp((mel - 15) * math.log(6.4) / 27))


@functools.cache
def _mel_filters() -> np.ndarray:
    """Slaney's mel scale with equal area per filter, as librosa makes it by default."""
    bins = np.linspace(0, SAMPLE_RATE / 2, FFT // 2 + 1)
    edges = _to_hz(np.linspace(0, _to_mel(SAMPLE_RATE / 2), MELS + 2))
    low, middle, high = edges[:-2, None], edges[1:-1, None], edges[2:, None]
    rising = (bins - low) / (middle - low)
    falling = (high - bins) / (high - middle)
    return (np.maximum(0, np.minimum(rising, falling)) * 2 / (high - low)).astype(np.float32)


@functools.cache
def _window() -> np.ndarray:
    side = (FFT - WINDOW) // 2
    return np.pad(np.hanning(WINDOW), side).astype(np.float32)


def step_count(samples: int) -> int:
    return math.ceil(samples // HOP / FRAMES_PER_STEP)


def input_frames(audio: np.ndarray, first_step: int, last_step: int) -> np.ndarray:
    """The model's input for steps [first_step, last_step), 8 frames each. Only that stretch of the
    audio is read, so a long meeting needs no more memory than a short one."""
    first = first_step * FRAMES_PER_STEP
    last = last_step * FRAMES_PER_STEP
    heard = min(last, len(audio) // HOP)
    out = np.zeros((last - first, MELS), dtype=np.float32)
    if heard <= first:
        return out
    # Each frame reaches half a window to both sides, and pre-emphasis one sample further back.
    start = first * HOP - FFT // 2
    stop = (heard - 1) * HOP + FFT // 2
    sound = np.zeros(stop - start + 1, dtype=np.float32)
    a, b = max(start - 1, 0), min(stop, len(audio))
    sound[a - (start - 1) : b - (start - 1)] = audio[a:b]
    emphasized = sound[1:] - np.float32(PREEMPHASIS) * sound[:-1]
    if stop > len(audio):
        # Past the end the padding is silence, not the echo of the last sample.
        emphasized[len(audio) - start :] = 0
    windows = np.lib.stride_tricks.sliding_window_view(emphasized, FFT)[::HOP] * _window()
    power = np.abs(np.fft.rfft(windows, axis=1)).astype(np.float32) ** 2
    out[: heard - first] = np.log(power @ _mel_filters().T + np.float32(LOG_FLOOR))
    return out


class VoiceMemory:
    """What the model is told about the sound so far: a few clear steps of each voice, then the
    newest steps. Voices keep the order in which they were first heard."""

    def __init__(self) -> None:
        self._kept = np.zeros((0, EMBEDDING), dtype=np.float32)
        self._kept_voices = np.zeros((0, MAX_VOICES), dtype=np.float32)
        self._recent = np.zeros((0, EMBEDDING), dtype=np.float32)
        self._compressed = False

    @property
    def steps(self) -> np.ndarray:
        return np.concatenate([self._kept, self._recent])

    def add(self, new: np.ndarray, voices: np.ndarray, silence: np.ndarray) -> None:
        """new holds the steps just heard; voices each voice's probability in every step the model was
        given: the memory, then the new ones."""
        kept = len(self._kept)
        recent = np.concatenate([self._recent, new])
        recent_voices = voices[kept : kept + len(recent)]
        moved = 0
        if len(recent) > RECENT_STEPS:
            moved = min(max(MOVED_STEPS, len(recent) - RECENT_STEPS), len(recent))
        if moved:
            # The memory's first steps are rated again until it is full; after that they keep their rating.
            kept_voices = self._kept_voices if self._compressed else voices[:kept]
            self._kept = np.concatenate([self._kept, recent[:moved]])
            self._kept_voices = np.concatenate([kept_voices, recent_voices[:moved]])
            if len(self._kept) > MEMORY_STEPS:
                self._kept, self._kept_voices = compress(self._kept, self._kept_voices, silence)
                self._compressed = True
        self._recent = recent[moved:]


def compress(steps: np.ndarray, voices: np.ndarray, silence: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The MEMORY_STEPS steps that tell the voices apart best, grouped by voice, with some silence
    after each voice."""
    count = len(voices)
    share = MEMORY_STEPS // MAX_VOICES - SILENT_STEPS_PER_VOICE
    present = np.log(np.maximum(voices, 0.25))
    absent = np.log(np.maximum(1 - voices, 0.25))
    # High when this voice is clear and nobody else talks.
    score = present - absent + absent.sum(axis=1, keepdims=True) - math.log(0.5)
    speaks = voices > SPEECH
    score = np.where(speaks, score, -np.inf)
    clear = score > 0
    enough = clear.sum(axis=0, keepdims=True) >= math.floor(share * 0.5)
    score = np.where(~clear & speaks & enough, -np.inf, score)
    # The newest steps win when all else is equal.
    score[MEMORY_STEPS:] += 0.05
    # Every voice gets its best steps in, however little it spoke.
    for best, bonus in ((0.75, 2 * math.log(2)), (1.5, math.log(2))):
        top = np.argpartition(-score, min(math.floor(share * best), count) - 1, axis=0)
        top = top[: math.floor(share * best)]
        np.put_along_axis(score, top, np.take_along_axis(score, top, axis=0) + bonus, axis=0)

    silent = count
    score = np.vstack([score, np.full((SILENT_STEPS_PER_VOICE, MAX_VOICES), np.inf)])
    rows = len(score)
    by_voice = score.T.reshape(-1)
    chosen = np.argpartition(-by_voice, MEMORY_STEPS - 1)[:MEMORY_STEPS]
    # A place no speech fills is silence, last.
    nothing = rows * MAX_VOICES
    chosen = np.sort(np.where(np.isneginf(by_voice[chosen]), nothing, chosen))
    index = np.where(chosen == nothing, silent, np.minimum(chosen % rows, silent))
    return (
        np.vstack([steps, silence[None]])[index],
        np.vstack([voices, np.zeros((1, MAX_VOICES), dtype=voices.dtype)])[index],
    )


def voice_turns(voices: np.ndarray) -> list[SpeakerTurn]:
    """Turns from each voice's probability per 10 ms frame. Two voices can have turns at the same time."""
    frame_ms = HOP * 1000 // SAMPLE_RATE
    turns = []
    for voice in range(voices.shape[1]):
        speaks = np.concatenate([[False], voices[:, voice] > SPEECH, [False]])
        edges = np.flatnonzero(speaks[1:] != speaks[:-1]) * frame_ms
        joined: list[list[int]] = []
        for start, end in zip(edges[::2].tolist(), edges[1::2].tolist(), strict=True):
            if joined and start - joined[-1][1] < MIN_PAUSE_MS:
                joined[-1][1] = end
            else:
                joined.append([start, end])
        turns += [
            SpeakerTurn(start, end, f"SPEAKER_{voice:02d}")
            for start, end in joined
            if end - start >= MIN_TURN_MS
        ]
    return sorted(turns, key=lambda t: (t.start_ms, t.end_ms, t.label))


def join_voices(voices: np.ndarray, count: int) -> np.ndarray:
    """The probabilities with at most count voices: those who spoke least are taken for the voice the
    model found most likely in the same moments."""
    spoken: Counter[int] = Counter()
    for turn in voice_turns(voices):
        spoken[int(turn.label.removeprefix("SPEAKER_"))] += turn.end_ms - turn.start_ms
    ranked = [voice for voice, _ in spoken.most_common()]
    kept, extra = ranked[:count], ranked[count:]
    if not extra:
        return voices
    joined = voices.copy()
    for voice in extra:
        speaks = voices[:, voice] > SPEECH
        likely = kept[int(np.argmax(voices[speaks][:, kept].sum(axis=0)))]
        joined[speaks, likely] = np.maximum(joined[speaks, likely], voices[speaks, voice])
    joined[:, _others(kept)] = 0
    return joined


def _others(kept: Collection[int]) -> list[int]:
    return [voice for voice in range(MAX_VOICES) if voice not in kept]

"""What any local transcriber needs: reading a track, silence, and turning model output into segments."""
import logging
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

from meetingnotes import runtime
from meetingnotes.core.echo import BLOCK_S, last_delay, own_moments, take_out
from meetingnotes.core.invented import is_invented_credit
from meetingnotes.core.speech_level import STEP as LEVEL_STEP
from meetingnotes.core.speech_level import gain_for, level_of, quiet_gain
from meetingnotes.core.word_times import cut_at_pauses, packed, said_from
from meetingnotes.models import Segment, Track
from meetingnotes.pipeline import TRACK_FILES, PipelineError
from meetingnotes.ports import Progress, TrackTranscript

log = logging.getLogger(__name__)

SAMPLE_RATE = 16_000
# Peak below this counts as digital silence: skip loading a model at all.
SILENCE_PEAK = 1e-4


class AudioFormatError(ValueError):
    pass


class TranscriberUnavailableError(PipelineError):
    pass


def load_audio(path: Path, dtype: str = "float32") -> np.ndarray:
    info = sf.info(str(path))
    if info.samplerate != SAMPLE_RATE or info.channels != 1:
        raise AudioFormatError(
            f"{Path(path).name}: expected {SAMPLE_RATE} Hz mono WAV, "
            f"got {info.samplerate} Hz with {info.channels} channels"
        )
    audio, _ = sf.read(str(path), dtype=dtype)
    return audio


def load_track(path: Path) -> np.ndarray:
    """A track as the speech model should hear it: the microphone without what the others in the call
    said through the loudspeakers, which would be written as the person's own words."""
    audio = load_audio(path)
    call = _call_beside(path)
    if call is not None:
        take_call_out(audio, call)
    return audio


def load_rest(path: Path, start_s: float) -> tuple[np.ndarray, float]:
    """load_track from start_s on, and how much to raise it to find the speech in it. How quiet a track is
    shows in all of it: the rest may be only a pause at the end."""
    audio = load_audio(path)
    call = _call_beside(path)
    start = round(start_s * SAMPLE_RATE)
    if call is None:
        return audio[start:], quiet_gain(audio)
    # Sound before it still tells how the call reaches the microphone.
    first = max(0, start - round(BLOCK_S * SAMPLE_RATE))
    rest = audio[first:].copy()
    before = _guarded(last_delay, audio[:first], call[:first])
    found = take_call_out(rest, call[first:], before)
    if found is None and before is None:
        return audio[start:], quiet_gain(audio)
    rest = audio[start:] if found is None else rest[start - first :]
    # An echo says nothing of how loud the person is.
    own = own_moments(audio[::LEVEL_STEP], call[::LEVEL_STEP], SAMPLE_RATE // LEVEL_STEP)
    return rest, gain_for(level_of(np.concatenate([own, rest[::LEVEL_STEP]])))


def take_call_out(mic: np.ndarray, call: np.ndarray, last: int | None = None) -> int | None:
    """core.echo.take_out."""
    found = _guarded(take_out, mic, call, last)
    if found is not None:
        log.debug("the call was heard by the microphone and is taken out of its track")
    return found


def _guarded(work: Callable[..., int | None], *args: Any) -> int | None:
    """A failure costs only that the recording is written down with the call in it too."""
    try:
        return work(*args)
    except Exception as exc:
        log.warning("the call could not be taken out of the microphone's track: %s", type(exc).__name__)
        return None


def _call_beside(path: Path) -> np.ndarray | None:
    call = path.with_name(TRACK_FILES["system"])
    if path.name != TRACK_FILES["mic"] or not call.is_file():
        return None
    return load_audio(call, "int16")


def unique_words(words: list[str]) -> list[str]:
    """Stripped, without empty ones and case-insensitive repeats, in the given order."""
    kept: list[str] = []
    seen: set[str] = set()
    for word in (w.strip() for w in words):
        if word and word.casefold() not in seen:
            kept.append(word)
            seen.add(word.casefold())
    return kept


def collect_segments(
    raw: Iterable[Any], track: Track, duration_s: float, on_progress: Progress | None
) -> list[Segment]:
    segments: list[Segment] = []
    done = 0.0
    for item in raw:
        text = item.text.strip()
        start_ms = round(item.start * 1000)
        if is_invented_credit(text):
            log.info("left out a subtitle credit the speech model invented")
        elif _has_words(text):
            said = getattr(item, "words", ())
            end_ms = max(start_ms, round(item.end * 1000))
            start_ms = said_from(said, text, start_ms, end_ms)
            words = packed(said, text, start_ms)
            pieces = cut_at_pauses(Segment(start_ms, end_ms, text, track, words=words))
            segments += [piece for piece in pieces if _has_words(piece.text)]
        if on_progress and duration_s > 0:
            fraction = min(1.0, item.end / duration_s)
            if fraction > done:
                done = fraction
                on_progress(done)
    if on_progress and done < 1.0:
        on_progress(1.0)
    return segments


def _has_words(text: str) -> bool:
    return any(ch.isalnum() for ch in text)


def is_silent(audio: np.ndarray) -> bool:
    # max/min instead of abs() so a 90-minute track is not copied.
    return audio.size == 0 or max(float(audio.max()), -float(audio.min())) < SILENCE_PEAK


def empty_transcript(track: Track, language: str, on_progress: Progress | None) -> TrackTranscript:
    if on_progress:
        on_progress(1.0)
    return TrackTranscript(track=track, language=language, segments=[])


def openvino_missing() -> str:
    return runtime.hint(
        "The OpenVINO transcriber is not installed: run `uv sync --extra openvino`.",
        f"The OpenVINO transcriber could not be loaded: {runtime.REINSTALL}.",
    )

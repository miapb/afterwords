"""Speech turned into text by a service on the internet, when the person has chosen one: the choice, its key,
and a whole meeting sent there and back. Without that choice nothing here is used."""
import io
import logging
import math
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import soundfile as sf

from meetingnotes import secrets, soniox
from meetingnotes.config import Settings
from meetingnotes.core.language import normalize_language
from meetingnotes.core.online_speech import Token, in_track, lines_of, plan_sound, sound_of, spoken_language
from meetingnotes.core.prices import CallUsage
from meetingnotes.core.speech_level import quiet_gain
from meetingnotes.core.speech_windows import Region, plan_windows
from meetingnotes.engines.keys import KeyStoreError, check_key_format
from meetingnotes.models import Track
from meetingnotes.ports import Progress, TrackTranscript
from meetingnotes.soniox import Leftovers, Soniox, SpeechServiceError
from meetingnotes.transcribe import SAMPLE_RATE, collect_segments, is_silent, load_track, unique_words

log = logging.getLogger(__name__)

THIS_PC = "this_pc"
SERVICES = (soniox.NAME,)
LEFTOVERS_NAME = "online-speech"
_SECRET = "speech_key_{}"
# A key from before, by its mark: kept only while something that was sent with it is still at the service.
_OLD_SECRET = "speech_key_{}_old_{}"
# How often the choice is read again while sound is being sent.
CHOICE_EVERY_S = 1.0

SpeechDetector = Callable[[np.ndarray, float], list[Region]]


@dataclass(frozen=True)
class SpeechService:
    name: str
    display_name: str
    destination: str
    host: str
    usd_per_hour: float
    key_set: bool
    # Why the key can't be read, when that is so.
    problem: str | None = None


def chosen(settings: Settings) -> str | None:
    """The service that gets the sound of every meeting, None for this PC."""
    return settings.transcription if settings.transcription in SERVICES else None


def service(name: str) -> SpeechService:
    key_set, problem = False, None
    try:
        key_set = secrets.get_secret(_SECRET.format(name)) is not None
    except RuntimeError as exc:
        problem = str(exc)
    except Exception as exc:
        problem = f"The credential store could not be read ({type(exc).__name__})."
    return SpeechService(
        name, soniox.DISPLAY_NAME, soniox.DESTINATION, soniox.HOST, soniox.USD_PER_HOUR, key_set, problem
    )


def save_key(name: str, key: str, folder: Path) -> bool:
    """Whether the service could be asked about the key. SpeechKeyRefused, and not saved, if it says no."""
    key = check_key_format(key)
    asked = True
    try:
        Soniox(key, Leftovers(folder / LEFTOVERS_NAME)).check()
    except soniox.SpeechKeyRefused:
        raise
    except SpeechServiceError:
        asked = False
    try:
        before = secrets.get_secret(_SECRET.format(name))
        _keep_old(name, folder, before, key)
        secrets.set_secret(_SECRET.format(name), key)
        _keep_old(name, folder, before, key)
    except Exception as exc:
        raise _store_error("saved in", exc) from None
    log.info("%s key saved", name)
    return asked


def delete_key(name: str, folder: Path) -> None:
    try:
        before = secrets.get_secret(_SECRET.format(name))
        _keep_old(name, folder, before, None)
        secrets.delete_secret(_SECRET.format(name))
        _keep_old(name, folder, before, None)
    except Exception as exc:
        raise _store_error("removed from", exc) from None
    log.info("%s key removed", name)


def _store_error(what: str, exc: Exception) -> KeyStoreError:
    if isinstance(exc, secrets.StoreUnavailableError):
        return KeyStoreError(str(exc))
    return KeyStoreError(f"The key could not be {what} the credential store ({type(exc).__name__}).")


def _stored_key(name: str) -> str:
    found = service(name)
    if found.problem:
        raise SpeechServiceError(found.problem)
    key = secrets.get_secret(_SECRET.format(name)) if found.key_set else None
    if key is None:
        raise SpeechServiceError(
            f"There is no {found.display_name} key. Save one in Settings > Transcription, or choose this PC"
            " there."
        )
    return key


def _keep_old(name: str, folder: Path, key: str | None, new: str | None) -> None:
    """Only with its own key can what is still at the service be deleted. Called before and after the key
    goes: the worker, another process, can send something between the two, see _sent_with."""
    if key is None or key == new:
        return
    left, mark = Leftovers(folder / LEFTOVERS_NAME), soniox.key_mark(key)
    if any(one.key == mark for one in left.all()):
        # The note first: without it nothing would ever remove the key.
        left.note_old_key(mark)
        secrets.set_secret(_OLD_SECRET.format(name, mark), key)


def _sent_with(name: str, folder: Path, key: str) -> None:
    """For the worker: the key it sends with may have been changed or removed since it began."""
    try:
        _keep_old(name, folder, key, secrets.get_secret(_SECRET.format(name)))
    except Exception as exc:
        log.warning("a key that is still needed was not kept: %s", type(exc).__name__)


def is_sound_left(folder: Path) -> bool:
    """Whether the service still has sound or text. Also so while it works on a meeting."""
    return bool(Leftovers(folder / LEFTOVERS_NAME).all())


def delete_leftovers(folder: Path) -> None:
    """What could not be deleted at the service before, and then the old keys. Only for the worker, between
    two jobs: what a job has there looks the same. Never raises."""
    name, left = soniox.NAME, Leftovers(folder / LEFTOVERS_NAME)
    try:
        marks, old = {one.key for one in left.all()}, left.old_keys()
        # Nearly always there is nothing, and then the credential store is left alone.
        if not marks and not old:
            return
        keys = [secrets.get_secret(_SECRET.format(name))]
        keys += [secrets.get_secret(_OLD_SECRET.format(name, mark)) for mark in old]
        for key in dict.fromkeys(key for key in keys if key is not None):
            if soniox.key_mark(key) in marks:
                Soniox(key, left).delete_leftovers()
        marks = {one.key for one in left.all()}
        for mark in old:
            if mark not in marks:
                secrets.delete_secret(_OLD_SECRET.format(name, mark))
                left.forget_old_key(mark)
    except Exception as exc:
        log.warning("what is left at the service was not deleted: %s", type(exc).__name__)


def speech_in(audio: np.ndarray, gain: float) -> list[Region]:
    """The stretches with speech, found on this PC as for its own speech model."""
    # Imported here: that module is large, and its own model is not needed.
    from meetingnotes.transcribe_openvino import silero_regions

    regions = silero_regions(audio)
    if gain > 1.0:
        regions = regions + silero_regions(np.clip(audio * np.float32(gain), -1.0, 1.0))
    return plan_windows(regions, len(audio) / SAMPLE_RATE)


class OnlineTranscriber:
    """Sends the speech of a meeting to one service and makes the lines of it."""

    def __init__(
        self, client: Soniox, *, still_chosen: Callable[[], bool], speech: SpeechDetector = speech_in
    ) -> None:
        self._client = client
        self._speech = speech
        self._still_chosen = still_chosen
        self._asked_at = -math.inf

    name = soniox.NAME
    display_name = soniox.DISPLAY_NAME
    destination = soniox.DESTINATION

    def transcribe_meeting(
        self,
        tracks: dict[Track, Path],
        *,
        language: str | None,
        known: Sequence[str],
        default_language: str,
        hotwords: list[str],
        on_progress: Progress,
        on_sending: Callable[[str, int], None],
        on_written: Callable[[CallUsage], None],
    ) -> tuple[str, list[TrackTranscript]]:
        """The language of the meeting and the lines of each track. language is what the person chose, None to
        have it heard; known are the languages to expect. See ports.WholeMeetingTranscriber."""
        # An hour of a track is 230 MB, so one at a time.
        heard: dict[Track, list[tuple[int, Token]]] = {}
        seconds: dict[Track, float] = {}
        for i, (track, path) in enumerate(tracks.items()):
            on_progress(i / len(tracks))
            audio = load_track(path)
            seconds[track] = len(audio) / SAMPLE_RATE
            heard[track] = []
            if is_silent(audio):
                continue
            sounds = plan_sound(self._speech(audio, quiet_gain(audio)), soniox.LONGEST_SOUND_S)
            for j, pieces in enumerate(sounds):
                sound = sound_of(audio, pieces, SAMPLE_RATE)
                length = len(sound) / SAMPLE_RATE

                def told(part: float, before: float = i + j / len(sounds), of: int = len(sounds)) -> None:
                    self._check_choice()
                    on_progress((before + min(part, 1.0) / of) / len(tracks))

                def sending(length: float = length) -> None:
                    on_sending(soniox.MODEL, round(length * 1000))

                self._asked_at = -math.inf
                tokens = self._client.transcribe(
                    _flac(sound),
                    length,
                    hints=[language] if language else list(known),
                    only_hints=language is not None,
                    terms=unique_words(hotwords),
                    on_progress=told,
                    on_sending=sending,
                )
                cost = length / 3600 * soniox.USD_PER_HOUR
                on_written(CallUsage(soniox.MODEL, None, None, cost, "list"))
                # The numbers go on, so that no line goes from one sound to the next.
                first = heard[track][-1][0] + 1 if heard[track] else 0
                heard[track] += [(first + n, token) for n, token in in_track(tokens, pieces)]
        said = spoken_language(token for found in heard.values() for _, token in found)
        meeting_language = normalize_language(language or said or default_language)
        return meeting_language, [
            TrackTranscript(
                track, meeting_language, collect_segments(lines_of(found), track, seconds[track], None)
            )
            for track, found in heard.items()
        ]

    def _check_choice(self) -> None:
        """The person can go back to this PC while a meeting is being sent: then no more of it leaves."""
        now = time.monotonic()
        if now - self._asked_at < CHOICE_EVERY_S:
            return
        if not self._still_chosen():
            raise SpeechServiceError(
                f"{self.display_name} is no longer chosen, so nothing more was sent to it."
                " Retry to transcribe the meeting on this PC."
            )
        self._asked_at = now


def _flac(sound: np.ndarray) -> bytes:
    out = io.BytesIO()
    sf.write(out, sound, SAMPLE_RATE, format="FLAC", subtype="PCM_16")
    return out.getvalue()


def transcriber(settings: Settings, folder: Path) -> OnlineTranscriber | None:
    """The chosen service with its key, None for this PC. Raises SpeechServiceError without a key."""
    name = chosen(settings)
    if name is None:
        return None

    def still_chosen() -> bool:
        try:
            return chosen(Settings.load(folder)) == name
        except (OSError, ValueError):
            return False

    key = _stored_key(name)
    client = Soniox(key, Leftovers(folder / LEFTOVERS_NAME), on_left=lambda: _sent_with(name, folder, key))
    return OnlineTranscriber(client, still_chosen=still_chosen)

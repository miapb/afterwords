"""The seams between the pipeline and the heavy parts, so each can be swapped or faked in tests."""
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable

import numpy as np

from meetingnotes.core.prices import CallUsage
from meetingnotes.models import Segment, Track

Progress = Callable[[float], None]


@dataclass(frozen=True)
class TrackTranscript:
    track: Track
    language: str
    segments: list[Segment]


@dataclass(frozen=True)
class ModelPresence:
    present: bool
    # Bytes the first use downloads when the model is not here; None when the size is not known.
    download_bytes: int | None = 0


class Transcriber(Protocol):
    def model_presence(self) -> ModelPresence:
        """Whether the speech model is on this PC. Reads only this PC; what it cannot check counts as
        present."""
        ...

    def download_model(self, on_progress: Progress | None = None) -> None:
        """Fetches a speech model that model_presence says is missing. Raises
        TranscriberUnavailableError with a sentence for the person when it cannot."""
        ...

    def prepare(self, on_progress: Progress | None = None) -> None:
        """Gets ready for the step's tracks. The speech model is fetched when speech first needs it; that
        download reports its own progress, then progress starts again from 0."""
        ...

    def detect_meeting_language(self, paths: list[Path], known: Sequence[str] = ()) -> str:
        """known: the languages of the person's meetings, the most usual first (see core.language.settle)."""
        ...

    def transcribe(
        self,
        audio_path: Path,
        track: Track,
        *,
        language: str | None = None,
        hotwords: list[str] | None = None,
        on_progress: Progress | None = None,
    ) -> TrackTranscript: ...


@runtime_checkable
class TwoLanguageTranscriber(Protocol):
    """A transcriber that can tell whether a part of a meeting is in another language than its text."""

    def second_language(
        self, paths: list[Path], language: str, still_wanted: Callable[[], None], known: Sequence[str] = ()
    ) -> str | None:
        """known: as for detect_meeting_language.
        still_wanted: raises when the person stopped the job; asked before each slow part."""
        ...


class WholeMeetingTranscriber(Protocol):
    """A service outside this PC that gets the speech of a whole meeting and gives the lines of it."""

    name: str
    display_name: str
    # Who gets the sound, in words: "Name (host)".
    destination: str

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
        have it heard; known are the languages to expect. on_progress raises when the person stopped the job.
        on_sending is told of each sound when its first bytes leave this PC, with the service's model and the
        length in milliseconds; on_written when that sound has become text, with what it cost."""
        ...


@dataclass(frozen=True)
class LivePiece:
    """The first finished stretch of a track that is still being recorded. Times count from the start of
    the audio given."""

    segments: list[Segment]
    # How far the audio is done with, speech or silence.
    seconds: float
    # False when only silence was passed over.
    transcribed: bool
    # The words after the finished stretch, from newest_from on. They can still change. None: not
    # written this time.
    newest: list[Segment] | None = None
    newest_from: float = 0.0
    # Where the speech behind newest ended.
    heard: float = 0.0


@runtime_checkable
class DeviceTranscriber(Protocol):
    """A transcriber that can run on something else than the processor, such as the graphics card."""

    def use_processor(self) -> None:
        """Only the processor from now on."""
        ...


@runtime_checkable
class LoadsAhead(Protocol):
    """A transcriber whose speech model takes a moment to load."""

    def load(self) -> None:
        """Loads the model, unless it is loaded."""
        ...


@runtime_checkable
class LiveTranscriber(Protocol):
    """A transcriber that can also follow a recording while it runs. Its transcribe() takes start_s: what
    came before it is left out, and times still count from the start of the track."""

    def model_presence(self) -> ModelPresence: ...

    def live_language(
        self,
        tracks: list[tuple[np.ndarray, float]],
        speech_s: float,
        known: Sequence[str] = (),
        current: str | None = None,
        slow_pass_s: float | None = None,
    ) -> str | None:
        """The language heard across the tracks or pieces of them, each with its gain (see
        transcribe_next). None with less than speech_s of speech, or none. known and current: see
        core.language.settle. When a pass of the model takes longer than slow_pass_s, no more are made
        than the least it takes."""
        ...

    def transcribe_next(
        self,
        audio: np.ndarray,
        track: Track,
        *,
        language: str | None,
        hotwords: list[str] | None = None,
        gain: float = 1.0,
        heard: float | None = None,
        on_model: Callable[[], None] | None = None,
    ) -> LivePiece:
        """gain: how much to raise the audio to find speech in it. The caller knows the whole track; a
        piece without speech says nothing about how quiet the track is.
        language: None lets the model guess it, stretch by stretch.
        heard: also give the newest words when somebody has spoken after this. None: leave them.
        on_model: told just before the speech model runs, which it does not at every call."""
        ...


@dataclass(frozen=True)
class SpeakerTurn:
    """A stretch of audio where one speaker talks. label is the diarizer's own name for the speaker."""

    start_ms: int
    end_ms: int
    label: str


class Diarizer(Protocol):
    """Finds who spoke when in one 16 kHz mono track. Runs on this PC; nothing is sent anywhere.
    Progress starts again from 0 once when the models were downloaded first."""

    def diarize(
        self, audio_path: Path, *, on_progress: Progress | None = None, speakers: int | None = None
    ) -> list[SpeakerTurn]:
        """speakers: how many voices to find; None finds the number too."""
        ...


@runtime_checkable
class FetchedDiarizer(Diarizer, Protocol):
    """A diarizer whose model is downloaded once, in the background."""

    def fetch_ahead(self) -> None:
        """Starts the download when the model is not on this PC. Returns at once."""
        ...

    def is_fetching(self) -> bool:
        """Whether the download is going on. It ends with the process, and then begins from the start."""
        ...

    def wait_for_model(self, on_progress: Progress, seconds: float) -> bool:
        """Whether the model is here within so many seconds; if not, the download goes on. Raises
        SpeakersUnavailableError when it failed."""
        ...


class CutOff(RuntimeError):
    """The model had no room left for the rest of its answer."""


class SummaryEngine(Protocol):
    """A text-in, text-out model. It gets no tools: transcripts and code are untrusted text."""

    name: str
    model: str
    is_local: bool
    # Where a service outside this PC gets the text; an engine on this PC need not have it.
    host: str
    # As core/text_size counts: a character of Latin or Cyrillic script is one, of another script three.
    max_input_chars: int
    # Told what each answer used, also one that is then refused as cut off or empty: it is paid for too.
    on_usage: Callable[[CallUsage], None] | None

    def input_limit(self, max_output_tokens: int | None = None) -> int:
        """The input that fits with room for an answer of max_output_tokens (None: the usual room)."""
        ...

    def complete(
        self, system: str, user: str, *, max_output_tokens: int | None = None, room: int | None = None
    ) -> str:
        """The answer is stopped at max_output_tokens. With room it can be at least that many tokens, unless
        the service refuses that many, and longer while the model can: one that thinks first spends the same
        tokens on it. Raises CutOff when the answer has not all been written."""
        ...


@runtime_checkable
class HeavyEngine(SummaryEngine, Protocol):
    """An engine that holds much of this PC's memory from its first answer until it is closed."""

    # Asked before and during an answer: with True, complete() stops and raises EngineWaits.
    hold: Callable[[], bool] | None
    # How long complete() waits while another process uses the model.
    lock_wait_s: float

    def close(self) -> None:
        """Frees the memory. The next answer takes it again."""
        ...

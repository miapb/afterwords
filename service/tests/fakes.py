"""Fakes and helpers shared by the tests: no audio device, model or service is ever touched."""
import shutil
import threading
import time
import types
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from meetingnotes import app, store
from meetingnotes.app import build_deps
from meetingnotes.config import ENV_DATA_DIR, Settings
from meetingnotes.models import Segment
from meetingnotes.pipeline import PipelineContext
from meetingnotes.ports import ModelPresence, SpeakerTurn, TrackTranscript
from meetingnotes.recorder import DeviceLost
from meetingnotes.recorder.core import TARGET_RATE

T0 = datetime(2026, 3, 2, 9, 0, tzinfo=UTC)

# Text that must never reach a log line.
SECRET_SPEECH = "hemmelig plan for Ærøskøbing"
SECRET_SUMMARY = "SUMMARY-TEXT budget cut"

SPEECH = {
    "mic": [Segment(0, 1000, SECRET_SPEECH, "mic"), Segment(5000, 6000, "see you", "mic")],
    "system": [Segment(1500, 3000, SECRET_SPEECH, "system")],
}


class FakeTranscriber:
    def __init__(self, segments=None, *, language="nb", progress_steps=2, hook=None):
        self.segments = SPEECH if segments is None else segments
        self.language = language
        self.progress_steps = progress_steps
        self.hook = hook
        self.detect_calls: list[list[str]] = []
        self.calls: list[dict] = []

    model_present = True

    def model_presence(self):
        return ModelPresence(present=self.model_present, download_bytes=0 if self.model_present else 1000)

    def download_model(self, on_progress=None):
        pass

    def prepare(self, on_progress=None):
        pass

    def detect_meeting_language(self, paths, known=()):
        self.detect_calls.append([p.name for p in paths])
        self.known = list(known)
        return self.language

    def transcribe(self, audio_path, track, *, language=None, hotwords=None, on_progress=None):
        call = {"file": audio_path.name, "track": track, "language": language, "hotwords": hotwords}
        self.calls.append(call)
        if self.hook:
            self.hook(track)
        if on_progress:
            for i in range(1, self.progress_steps + 1):
                on_progress(i / self.progress_steps)
        return TrackTranscript(track, language or "", list(self.segments.get(track, [])))


class FakeDiarizer:
    """Speaker turns without a model. turns may be a list or a function of the call number."""

    def __init__(self, turns=None, *, error: BaseException | None = None, progress_steps: int = 2):
        self.turns = turns if turns is not None else [SpeakerTurn(1500, 3000, "SPEAKER_00")]
        self.error = error
        self.progress_steps = progress_steps
        self.calls: list[str] = []

    def diarize(self, audio_path, *, on_progress=None, speakers=None):
        self.speakers = speakers
        self.calls.append(audio_path.name)
        if self.error:
            raise self.error
        if on_progress:
            for i in range(1, self.progress_steps + 1):
                on_progress(i / self.progress_steps)
        turns = self.turns(len(self.calls)) if callable(self.turns) else self.turns
        return list(turns)


class FakeEngine:
    name = "fake"
    model = "fake-1"
    is_local = True

    def __init__(
        self,
        *,
        reply: str | Callable[[str, str], str] = f" {SECRET_SUMMARY} ",
        error: BaseException | None = None,
        hook: Callable[[], None] | None = None,
        max_input_chars: int = 100_000,
    ):
        self.reply = reply
        self.error = error
        self.hook = hook
        self.max_input_chars = max_input_chars
        self.calls: list[tuple[str, str]] = []
        self.output_tokens: list[int | None] = []
        self.rooms: list[int | None] = []

    @property
    def users(self) -> list[str]:
        return [user for _, user in self.calls]

    def input_limit(self, max_output_tokens=None):
        return self.max_input_chars - (max_output_tokens or 0)

    def complete(self, system, user, *, max_output_tokens=None, room=None):
        self.output_tokens.append(max_output_tokens)
        self.rooms.append(room)
        self.calls.append((system, user))
        if self.hook:
            self.hook()
        if self.error:
            raise self.error
        return self.reply(system, user) if callable(self.reply) else self.reply


class FakeClock:
    def __init__(self, t: float = 100.0) -> None:
        self.t = t

    def __call__(self) -> float:
        return self.t


class Clock:
    def __init__(self, moment=T0):
        self.moment = moment

    def __call__(self):
        return self.moment


class FakeSource:
    """A capture device. Without feed() it delivers nothing, and the recorder pads with silence."""

    def __init__(self, rate: int = TARGET_RATE, channels: int = 1, value: float = 0.5):
        self.rate = rate
        self.channels = channels
        self.value = value
        self.pending: list[np.ndarray] = []
        self.failing_opens = 0
        self.lost = False
        self.opens = 0
        self.closes = 0
        self.is_open = False

    def open(self) -> int:
        if self.failing_opens:
            self.failing_opens -= 1
            raise OSError("no device")
        self.opens += 1
        self.is_open = True
        self.lost = False
        return self.rate

    def read(self) -> np.ndarray:
        if self.lost:
            raise DeviceLost("unplugged")
        if not self.pending:
            return np.zeros((0, self.channels), dtype=np.float32)
        out = np.concatenate(self.pending)
        self.pending.clear()
        return out

    def close(self) -> None:
        self.closes += 1
        self.is_open = False
        self.pending.clear()

    def feed(self, seconds: float) -> None:
        if self.is_open and not self.lost:
            frames = round(seconds * self.rate)
            self.pending.append(np.full((frames, self.channels), self.value, dtype=np.float32))


class FakeDevices:
    mic = ["Headset Microphone"]
    system = ["Headset Earphone"]


class ThreadWorker:
    """The API's job worker as a thread in the test process, instead of a child process."""

    def __init__(self, deps, idle_seconds: float = 0.02):
        self.deps = deps
        self.idle_seconds = idle_seconds
        self.stop_event = threading.Event()
        self.thread: threading.Thread | None = None

    def start(self) -> None:
        args = (self.deps, self.stop_event)
        kwargs = {"idle_seconds": self.idle_seconds}
        self.thread = threading.Thread(target=app.run_worker, args=args, kwargs=kwargs)
        self.thread.start()

    def stop(self) -> None:
        self.stop_event.set()
        self.thread.join(10)

    def is_alive(self) -> bool:
        return self.thread is not None and self.thread.is_alive()


def make_deps(
    tmp_path, monkeypatch=None, *, engine=None, sources=None, settings=None, transcriber=None, diarizer=None
):
    if monkeypatch is not None:
        monkeypatch.setenv(ENV_DATA_DIR, str(tmp_path))
    engine = engine or FakeEngine()
    deps = build_deps(
        tmp_path,
        settings,
        transcriber=transcriber or FakeTranscriber(),
        engine_for=lambda name: engine,
        open_sources=sources or (lambda: (FakeSource(), FakeSource())),
        list_devices=lambda: FakeDevices(),
        set_low_priority=lambda low: None,
        diarizer=diarizer or FakeDiarizer(),
    )
    deps.recorder_poll_interval = 0.01
    return deps


def make_ctx(conn, transcriber=None, engine=None, retention=24, clock=None, diarizer=None, **settings):
    engine = engine or FakeEngine()
    return PipelineContext(
        conn=conn,
        settings=Settings(audio_retention_hours=retention, **settings),
        transcriber=transcriber or FakeTranscriber(),
        engine_for=lambda name: engine,
        diarizer=diarizer or FakeDiarizer(),
        now=clock or Clock(),
    )


def write_wav(path, seconds=1.0, rate=16_000, channels=1, fmt="WAV"):
    frames = int(seconds * rate)
    data = np.full((frames, channels), 0.1, dtype=np.float32)
    sf.write(str(path), data, rate, format=fmt)
    return path


def crashed_wav(path, seconds=1.0):
    """A track as a killed recorder leaves it: samples written, header sizes never finalised."""
    scratch = path.with_name("writing-" + path.name)
    f = sf.SoundFile(scratch, "w", samplerate=TARGET_RATE, channels=1, subtype="PCM_16")
    f.write(np.full(int(seconds * TARGET_RATE), 0.25, dtype=np.float32))
    shutil.copyfile(scratch, path)
    f.close()
    scratch.unlink()
    return path


def make_meeting(conn, folder: Path, tracks=("mic", "system"), **fields):
    """A queued meeting with empty track files (the fake transcriber does not read them)."""
    folder.mkdir(parents=True, exist_ok=True)
    for track in tracks:
        (folder / f"{track}.wav").write_bytes(b"")
    meeting = store.create_meeting(conn, title="Sync", space="work", engine="ollama", audio_dir=str(folder))
    return store.update_meeting(conn, meeting.id, status="queued", **fields)


def queue_meeting(conn, folder: Path, tracks=("mic", "system")):
    meeting = make_meeting(conn, folder, tracks, ended_at="2026-03-02T08:59:00+00:00")
    return meeting, store.enqueue_job(conn, meeting.id)


def queue_wav_meeting(deps, conn, *, title="Sync", space="work", seconds=0.1):
    """A queued mic-only meeting with a real WAV in its audio folder."""
    # A real engine name, as the API's models allow only those; engine_for ignores it in the fakes.
    meeting = store.create_meeting(conn, title=title, space=space, engine="ollama")
    folder = deps.audio_dir_for(meeting.id)
    folder.mkdir(parents=True)
    write_wav(folder / "mic.wav", seconds)
    meeting = store.update_meeting(conn, meeting.id, audio_dir=str(folder), status="queued")
    return meeting, store.enqueue_job(conn, meeting.id)


def summary_count(conn, meeting_id):
    return conn.execute("SELECT COUNT(*) FROM summaries WHERE meeting_id = ?", (meeting_id,)).fetchone()[0]


def keyring_errors(password_delete_error):
    """The parts of keyring.errors the app uses, for a stand-in keyring module."""
    return types.SimpleNamespace(
        PasswordDeleteError=password_delete_error,
        NoKeyringError=type("NoKeyringError", (RuntimeError,), {}),
        KeyringLocked=type("KeyringLocked", (Exception,), {}),
        InitError=type("InitError", (Exception,), {}),
    )


def assert_keeps_pace(read: Callable[[int], object], times: int) -> None:
    """One long text takes `read` about as long as four texts of a quarter of the length, also on a slow
    machine. When it tries every place in the text against every other, it takes four times as long."""

    def took(size: int, texts: int) -> float:
        started = time.perf_counter()
        for _ in range(texts):
            read(size)
        return time.perf_counter() - started

    parts = whole = float("inf")
    for turn in range(1, 11):
        parts, whole = min(parts, took(times // 4, 4)), min(whole, took(times, 1))
        # Other tests run at the same time, so one turn says little. Three do, or more on a busy machine.
        if turn >= 3 and whole < 2 * parts:
            return
    pytest.fail(f"the long text took {whole / parts:.1f} times as long as its parts ({whole:.2f} s)")


class FakeTwoLanguageTranscriber(FakeTranscriber):
    """Hears a second language, or raises what it is given."""

    def __init__(self, second, **kwargs):
        super().__init__(**kwargs)
        self.second = second
        self.second_calls: list[tuple[list[str], str]] = []

    def second_language(self, paths, language, still_wanted, known=()):
        # Before any words.
        self.second_calls.append(([p.name for p in paths], language, len(self.calls)))
        still_wanted()
        if isinstance(self.second, Exception):
            raise self.second
        return self.second

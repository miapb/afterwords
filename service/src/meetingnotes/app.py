"""Builds the running pieces (database, pipeline, job runner, recorder) from settings and a data folder."""
import dataclasses
import logging
import sqlite3
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass, fields
from datetime import datetime
from pathlib import Path
from typing import Any

from meetingnotes import decisions, priority, runtime, store
from meetingnotes.config import Settings, data_dir
from meetingnotes.core import titles
from meetingnotes.db.connection import connect, rollback
from meetingnotes.db.safety import is_disk_full
from meetingnotes.jobqueue import JobRunner, fixed_destination
from meetingnotes.locks import FileLock
from meetingnotes.models import Job, Meeting, Sleep
from meetingnotes.paths import keep_private
from meetingnotes.pipeline import PipelineContext, cleanup, delete_audio
from meetingnotes.ports import Diarizer, SummaryEngine, Transcriber
from meetingnotes.recorder import (
    AudioSource,
    DeviceLost,
    Recorder,
    RecorderLevels,
    RecorderStatus,
    RecordingResult,
)
from meetingnotes.recorder.core import SaveProblem
from meetingnotes.recorder.room import low_space_min
from meetingnotes.recovery import recover_recordings

log = logging.getLogger(__name__)

DB_NAME = "meetingnotes.db"
WORKER_LOCK_NAME = "worker.lock"
RECORDER_LOCK_NAME = "recorder.lock"
RETENTION_LOCK_NAME = "retention.lock"
OPENVINO_CACHE_NAME = "openvino-cache"
# Recovery holds the recorder lock for a moment; a recording that starts meanwhile waits this long.
RECORDER_LOCK_WAIT_S = 2.0

SourceFactory = Callable[[], tuple[AudioSource, AudioSource]]
TranscriberFactory = Callable[[Settings, Path], Transcriber]

# A change to any of these needs a new transcriber; other settings are read when used.
TRANSCRIBER_SETTINGS = frozenset(
    name for name in Settings.__dataclass_fields__ if name.startswith("openvino_")
) | {"default_language"}


class AudioUnavailableError(RuntimeError):
    pass


class RecordingBusyError(RuntimeError):
    pass


@dataclass
class Deps:
    data_dir: Path
    settings: Settings
    transcriber: Transcriber
    engine_for: Callable[[str], SummaryEngine]
    open_sources: SourceFactory
    list_devices: Callable[[], Any]
    set_low_priority: Callable[[bool], None] = priority.set_low_priority
    recorder_poll_interval: float = 0.05
    # None when the transcriber was passed in (tests): it is then kept when settings change.
    transcriber_factory: TranscriberFactory | None = None
    diarizer: Diarizer | None = None
    # The phone app has a recorder of its own; None is this package's.
    make_recorder: Callable[[Path], Recorder] | None = None

    @property
    def db_path(self) -> Path:
        return self.data_dir / DB_NAME

    def connect(self) -> sqlite3.Connection:
        # One per thread: the store's explicit BEGIN would otherwise mix two threads' transactions.
        return connect(self.db_path)

    def is_recording(self) -> bool:
        """Whether something is being recorded, asked from any thread."""
        conn = self.connect()
        try:
            return store.any_meeting_recording(conn)
        finally:
            conn.close()

    def audio_dir_for(self, meeting_id: int) -> Path:
        return self.data_dir / "audio" / str(meeting_id)

    def pipeline_context(self, conn: sqlite3.Connection) -> PipelineContext:
        return PipelineContext(
            conn=conn,
            settings=self.settings,
            transcriber=self.transcriber,
            engine_for=self.engine_for,
            diarizer=self.diarizer,
            data_dir=self.data_dir,
            is_recording=lambda: store.any_meeting_recording(conn),
        )

    def job_runner(self, conn: sqlite3.Connection, *, starts_again: bool = False) -> JobRunner:
        ctx = self.pipeline_context(conn)
        return JobRunner(
            ctx,
            set_low_priority=self.set_low_priority,
            before_job=lambda: self.reload_settings(ctx),
            starts_again=starts_again,
        )

    def reload_settings(self, ctx: PipelineContext | None = None) -> bool:
        """Take up settings.json changes saved by another process (the API). True when any changed."""
        try:
            fresh = Settings.load(self.data_dir)
        except (OSError, ValueError, TypeError) as exc:
            log.warning("settings not reloaded: %s", type(exc).__name__)
            return False
        names = [f.name for f in fields(Settings)]
        changed = {n for n in names if getattr(fresh, n) != getattr(self.settings, n)}
        if not changed:
            return False
        # In place: engine_for and the audio sources hold this same object.
        for name in changed:
            setattr(self.settings, name, getattr(fresh, name))
        if changed & TRANSCRIBER_SETTINGS and self.transcriber_factory is not None:
            self.transcriber = self.transcriber_factory(self.settings, self.data_dir)
            if ctx is not None:
                ctx.transcriber = self.transcriber
        log.info("settings reloaded: %d changed", len(changed))
        return True

    def worker_lock(self) -> FileLock:
        """At most one process runs jobs: the queue has no per-job claim."""
        return FileLock(self.data_dir / WORKER_LOCK_NAME)

    def recorder_lock(self) -> FileLock:
        """Held while a recording runs, so one records at a time and recovery leaves it alone."""
        return FileLock(self.data_dir / RECORDER_LOCK_NAME)

    def retention_lock(self) -> FileLock:
        """Held during a run of the rules for old meetings, so the daily run and the CLI never overlap."""
        return FileLock(self.data_dir / RETENTION_LOCK_NAME)


def build_deps(
    directory: Path | None = None,
    settings: Settings | None = None,
    *,
    transcriber: Transcriber | None = None,
    engine_for: Callable[[str], SummaryEngine] | None = None,
    open_sources: SourceFactory | None = None,
    list_devices: Callable[[], Any] | None = None,
    set_low_priority: Callable[[bool], None] | None = None,
    diarizer: Diarizer | None = None,
) -> Deps:
    folder = Path(directory) if directory else data_dir()
    folder.mkdir(parents=True, exist_ok=True)
    keep_private(folder)
    settings = settings or Settings.load(folder)
    transcriber_factory = None
    if transcriber is None:
        transcriber_factory = make_transcriber
        transcriber = make_transcriber(settings, folder)
    if engine_for is None:
        from meetingnotes.engines import get_engine

        def engine_for(name: str) -> SummaryEngine:
            return get_engine(name, settings)

    return Deps(
        data_dir=folder,
        settings=settings,
        transcriber=transcriber,
        engine_for=engine_for,
        open_sources=open_sources or (lambda: system_sources(settings)),
        list_devices=list_devices or system_devices,
        set_low_priority=set_low_priority or priority.set_low_priority,
        transcriber_factory=transcriber_factory,
        diarizer=diarizer or make_diarizer(settings, folder),
    )


def make_diarizer(settings: Settings, folder: Path) -> Diarizer:
    """The speaker labels' models; their files load at the first use."""
    from meetingnotes.diarize_nemotron import NemotronDiarizer
    from meetingnotes.diarize_sherpa import SherpaDiarizer

    return NemotronDiarizer(folder, told_count=SherpaDiarizer(folder))


def make_transcriber(settings: Settings, folder: Path) -> Transcriber:
    # A missing openvino extra shows when it first runs.
    from meetingnotes.transcribe_openvino import OpenVinoTranscriber

    return OpenVinoTranscriber(settings, cache_dir=folder / OPENVINO_CACHE_NAME)


def _audio_module() -> Any:
    """The recorder's capture sources for this system. Fails here when there are none: the recorder
    retries a source that cannot open, which would record silence forever."""
    if sys.platform == "win32":
        try:
            import pyaudiowpatch  # noqa: F401
        except ImportError as exc:
            raise AudioUnavailableError(
                "audio support is not installed: "
                + runtime.hint("run `uv sync --extra audio`", runtime.REINSTALL)
            ) from exc
        from meetingnotes.recorder import wasapi

        return wasapi
    if sys.platform == "linux":
        from meetingnotes.recorder import pulse

        try:
            pulse.library()
        except OSError as exc:
            raise AudioUnavailableError(
                "recording needs the PulseAudio client library (libpulse), which PipeWire desktops use too"
            ) from exc
        return pulse
    raise AudioUnavailableError("recording works on Windows and Linux only")


NO_SOUND_SERVER = "the sound server (PipeWire or PulseAudio) is not answering"


def system_sources(settings: Settings) -> tuple[AudioSource, AudioSource]:
    module = _audio_module()
    if sys.platform == "linux":
        try:
            module.check_server()
        except DeviceLost as exc:
            raise AudioUnavailableError(NO_SOUND_SERVER) from exc
    return module.open_sources(settings)


def system_devices() -> Any:
    module = _audio_module()
    try:
        return module.list_devices()
    except DeviceLost as exc:
        raise AudioUnavailableError(NO_SOUND_SERVER) from exc


class RecordingSession:
    """One recording: the meeting row, its audio folder and the recorder. stop() queues the job."""

    def __init__(
        self,
        deps: Deps,
        conn: sqlite3.Connection,
        *,
        title: str | None = None,
        space: str | None = None,
        engine: str | None = None,
        label_speakers: bool | None = None,
        type_id: int | None = None,
        series_id: int | None = None,
    ) -> None:
        self.conn = conn
        self._settings = deps.settings
        self._lock = deps.recorder_lock()
        if not self._lock.acquire(RECORDER_LOCK_WAIT_S):
            raise RecordingBusyError("another recording is running")
        try:
            mic, system = deps.open_sources() if deps.make_recorder is None else (None, None)
            meeting = store.create_meeting(
                conn,
                title=title or titles.default_title(datetime.now()),
                space=space or store.space_or_first(conn, deps.settings.default_space),
                engine=engine or deps.settings.default_engine,
                label_speakers=(
                    deps.settings.label_speakers_default if label_speakers is None else label_speakers
                ),
                type_id=type_id,
                series_id=series_id,
            )
            audio_dir = deps.audio_dir_for(meeting.id)
            self.meeting = store.update_meeting(conn, meeting.id, audio_dir=str(audio_dir))
            if deps.make_recorder is None:
                self.recorder = Recorder(audio_dir, mic, system, poll_interval=deps.recorder_poll_interval)
            else:
                self.recorder = deps.make_recorder(audio_dir)
            try:
                self.recorder.start()
            except Exception:
                store.update_meeting(conn, meeting.id, status="failed", ended_at=store.now_iso())
                raise
        except BaseException:
            self._lock.release()
            raise
        self._result: RecordingResult | None = None
        self._ended_at = ""
        self._sleeps_saved = 0
        self._stop_problem: SaveProblem | None = None
        log.info("meeting %d recording", meeting.id)
        # Looked at once the recorder runs, so it can neither hold up nor stop the start.
        self.low_space_min = low_space_min(audio_dir)
        if self.low_space_min is not None:
            log.warning("low disk space: about %d min of recording fit", self.low_space_min)

    @property
    def meeting_id(self) -> int:
        return self.meeting.id

    def pause(self) -> None:
        self.recorder.pause()

    def resume(self) -> None:
        self.recorder.resume()

    def save_sleeps(self) -> None:
        """What the recorder has noticed since the last time. If this raises, it can be called again."""
        started = datetime.fromisoformat(self.meeting.started_at)
        for slept in self.recorder.sleeps()[self._sleeps_saved :]:
            after_ms = max(0, round((slept.began - started).total_seconds() * 1000))
            store.add_sleep(self.conn, self.meeting_id, Sleep(after_ms, slept.slept_ms, slept.at_ms))
            self._sleeps_saved += 1

    @property
    def stop_failed(self) -> bool:
        """The recorder has stopped, but the meeting is not queued yet: stop() has to be called again."""
        return self._stop_problem is not None

    def status(self) -> RecorderStatus:
        status = self.recorder.status()
        return dataclasses.replace(status, save_problem=self._stop_problem) if self.stop_failed else status

    def levels(self) -> RecorderLevels | None:
        return self.recorder.levels()

    def call_quiet_s(self) -> float | None:
        return self.recorder.call_quiet_s()

    def stop(self) -> tuple[Meeting, Job]:
        # If this raises, the lock stays held: stop can be called again, or a later process recovers it.
        if self._result is None:
            self._result = self.recorder.stop()
            self._ended_at = store.now_iso()
        try:
            self.save_sleeps()
            meeting, job = self._queue(self._result)
        except Exception as exc:
            self._stop_problem = "disk_full" if is_disk_full(exc) else "other"
            raise
        self._stop_problem = None
        self._lock.release()
        log.info("meeting %d stopped after %d ms, job %d queued", meeting.id, meeting.duration_ms, job.id)
        return meeting, job

    def _queue(self, result: RecordingResult) -> tuple[Meeting, Job]:
        destination = fixed_destination(self.conn, self.meeting_id, None, self._settings)
        # Together: a meeting queued without its job would wait forever.
        with store.transaction(self.conn):
            meeting = store.update_meeting(
                self.conn,
                self.meeting_id,
                ended_at=self._ended_at,
                duration_ms=result.duration_ms,
                status="queued",
            )
            job = store.enqueue_job(self.conn, self.meeting_id, destination=destination)
        return meeting, job


def recover(deps: Deps, conn: sqlite3.Connection) -> list[int]:
    return recover_recordings(conn, deps.recorder_lock(), deps.audio_dir_for, deps.settings)


def delete_due_audio(deps: Deps, conn: sqlite3.Connection) -> None:
    cleanup(deps.pipeline_context(conn), 0, lambda p: None)


def delete_meeting(
    deps: Deps, conn: sqlite3.Connection, meeting: Meeting, *, only_if_open: bool = False
) -> bool:
    """The one delete path: the row with everything that cascades from it, then the audio. False when
    the row did not go (see store.delete_meeting); the audio is then left as it is."""
    # Row first: a failed database write must not leave a meeting without its audio. Files that
    # cannot go now are removed at the next start (delete_orphan_audio).
    conn.execute("BEGIN IMMEDIATE")
    try:
        # The names go with the meeting; its decisions stay in their log.
        decisions.keep_names(conn, meeting.id)
        gone = store.delete_meeting(conn, meeting.id, only_if_open=only_if_open)
        conn.execute("COMMIT" if gone else "ROLLBACK")
    except BaseException:
        rollback(conn)
        raise
    if not gone:
        return False
    try:
        delete_audio(meeting.audio_dir or str(deps.audio_dir_for(meeting.id)))
    except OSError as exc:
        log.warning("meeting %d audio left behind: %s", meeting.id, type(exc).__name__)
        _mark_deleted(deps, meeting.id)
    log.info("meeting %d deleted", meeting.id)
    return True


DELETED_MARK = ".deleted"


def _mark_deleted(deps: Deps, meeting_id: int) -> None:
    """Beside the audio folder: this audio may go, its meeting was deleted by the person or a rule."""
    try:
        (deps.data_dir / "audio" / f"{meeting_id}{DELETED_MARK}").touch()
    except OSError as exc:
        log.warning("meeting %d audio not marked as deleted: %s", meeting_id, type(exc).__name__)


def delete_orphan_audio(deps: Deps, conn: sqlite3.Connection) -> int:
    """Remove track files left by a meeting delete that could not remove them. Returns folders cleaned.
    Only audio marked as deleted goes: a folder the database does not know can also hold the recording
    of a meeting that an older or new database lost (see restore.set_aside_unknown_audio)."""
    root = deps.data_dir / "audio"
    if not root.is_dir():
        return 0
    marks = [p for p in root.iterdir() if p.suffix == DELETED_MARK and p.stem.isdigit()]
    known = store.meeting_ids(conn) if marks else set()
    cleaned = 0
    for mark in marks:
        try:
            # A new meeting can have been given the id since; its audio is not the marked one.
            if int(mark.stem) not in known:
                delete_audio(str(root / mark.stem))
                cleaned += 1
                log.info("audio of deleted meeting %s removed", mark.stem)
            mark.unlink(missing_ok=True)
        except OSError as exc:
            log.warning("audio of deleted meeting %s not removed yet: %s", mark.stem, type(exc).__name__)
    return cleaned


def run_worker(
    deps: Deps, stop: threading.Event, *, idle_seconds: float = 5.0, starts_again: bool = False
) -> bool:
    """Run jobs until stop is set, on its own connection. Waits while another process holds the lock. True
    when it ended because a new process is to go on, which only happens with starts_again."""
    lock = deps.worker_lock()
    while not lock.acquire():
        if stop.wait(idle_seconds):
            return False
    conn = deps.connect()
    try:
        log.info("worker started")
        return deps.job_runner(conn, starts_again=starts_again).run_forever(stop, idle_seconds)
    finally:
        conn.close()
        lock.release()
        log.info("worker stopped")

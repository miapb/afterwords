"""Local HTTP API for the desktop interface. Loopback only, every request needs the bearer token."""
import asyncio
import base64
import dataclasses
import hmac
import json
import logging
import os
import secrets
import socket
import sqlite3
import sys
import threading
from collections.abc import AsyncIterator, Callable, Iterable
from contextlib import asynccontextmanager, closing
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import IO, Annotated, Any, Protocol, TypeVar, cast
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Query, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.sse import EventSourceResponse
from pydantic import AwareDatetime, BaseModel, ValidationError
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from meetingnotes import api_models as m
from meetingnotes import (
    audio_import,
    backup,
    backup_scheduler,
    clips,
    config,
    daily_copy,
    decisions,
    exporter,
    jobqueue,
    logseq_api,
    meeting_types,
    models,
    online_speech,
    outlook,
    restore,
    restore_api,
    retention,
    sent,
    speakers,
    speech_devices,
    standups,
    store,
    tidy,
    trial_copy,
    usage,
)
from meetingnotes.app import AudioUnavailableError, Deps, RecordingBusyError, RecordingSession
from meetingnotes.app import delete_meeting as app_delete_meeting
from meetingnotes.calendar_link import CalendarError, CalendarLink, CalendarStoreError
from meetingnotes.calls import Call, CallWatcher, Recording
from meetingnotes.config import Settings
from meetingnotes.core import action_items, pictures
from meetingnotes.core import compare as compare_text
from meetingnotes.core import export as export_text
from meetingnotes.core import search as search_text
from meetingnotes.core.ics import CalendarMeeting
from meetingnotes.core.language import transcribed_languages
from meetingnotes.core.merge import format_transcript, with_track_labels
from meetingnotes.core.prices import PRICES_CHECKED
from meetingnotes.core.speaker_names import SpeakerNames
from meetingnotes.core.standup import Update
from meetingnotes.db import safety
from meetingnotes.db.connection import rollback
from meetingnotes.engines import catalog, local
from meetingnotes.engines import keys as engine_keys
from meetingnotes.engines import status as engine_status
from meetingnotes.meeting_question import MeetingQuestion
from meetingnotes.pipeline import ENGINE_STEPS, has_sound, iso, job_engine
from meetingnotes.ports import LiveTranscriber
from meetingnotes.recorder import RecorderStateError
from meetingnotes.soniox import SpeechKeyRefused
from meetingnotes.sound_back import NEWER_BACKUP, SoundCopy, find_sound
from meetingnotes.speech_download import DownloadState, SpeechModelDownload
from meetingnotes.summary_model import CannotDownload, InUse, SummaryModel
from meetingnotes.worker_process import WorkerProcess

log = logging.getLogger(__name__)

TOKEN_ENV = "MEETINGNOTES_TOKEN"
LOOPBACK = "127.0.0.1"
MIN_TOKEN_CHARS = 16
API_VERSION = "0.2.0"
# Between meetings of a batch export, so other requests are served while it runs.
BATCH_PAUSE_S = 0.0

RecordT = TypeVar("RecordT", bound=BaseModel)

# The page origins of the Tauri webview in a built app (Windows uses http(s)://tauri.localhost).
TAURI_ORIGINS = ("tauri://localhost", "http://tauri.localhost", "https://tauri.localhost")

# FastAPI's built-in OpenTelemetry hooks: off, so nothing about requests is recorded or exported.
_NO_TELEMETRY = {
    "tracing": False,
    "metrics": False,
    "logs": False,
    "operation_spans": False,
    "auto_configure": False,
}

_PROBLEM = {"model": m.Problem}
NOT_FOUND = {404: _PROBLEM}
CONFLICT = {409: _PROBLEM}
NOT_FOUND_OR_CONFLICT = {404: _PROBLEM, 409: _PROBLEM}
EXPORT_PROBLEMS = {404: _PROBLEM, 409: _PROBLEM, 503: _PROBLEM}
MAX_SPACES = 20

# The level meters' rate while recording: enough for bars that follow speech.
LEVELS_INTERVAL_S = 0.1
# How often a running recording is checked for a call that has ended.
CALL_END_POLL_S = 5.0

# A backup stops between two chunks of a file; its unfinished folder is then removed.
BACKUP_STOP_TIMEOUT_S = 10.0
# Taking older summaries' action items stops between two meetings.
BACKFILL_STOP_TIMEOUT_S = 10.0
# A retention run in progress is not interrupted; the thread is a daemon, so exit does not wait longer.
RETENTION_STOP_TIMEOUT_S = 10.0
# One step of it takes a moment; it looks for the stop between them.
TIDY_STOP_TIMEOUT_S = 5.0

# Editable through the API; the others stay in settings.json for people who know what they change.
EDITABLE_SETTINGS = tuple(m.SettingsOut.model_fields)


class BearerAuth:
    """Checks the token before routing, so unknown paths answer 401 too and reveal nothing."""

    def __init__(self, app: ASGIApp, token: str) -> None:
        self.app = app
        self._expected = f"Bearer {token}".encode()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket"):
            given = b""
            for name, value in scope["headers"]:
                if name == b"authorization":
                    given = value
            if not hmac.compare_digest(given, self._expected):
                if scope["type"] == "websocket":
                    await send({"type": "websocket.close", "code": 1008})
                    return
                response = JSONResponse(
                    {"detail": "unauthorized"}, status_code=401, headers={"WWW-Authenticate": "Bearer"}
                )
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


class NeverKept:
    """Tells the window not to keep an answer on the disk: a deleted meeting would stay in its cache."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        async def marked(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = [*message.get("headers", []), (b"cache-control", b"no-store")]
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, marked if scope["type"] == "http" else send)


class CloseWhenStopping:
    """Ends each connection with its next answer once the web server is stopping. It closes the
    connections it knows by itself; one opened in that moment would stay, and the page asks over it
    every second."""

    def __init__(self, app: ASGIApp, stopping: Callable[[], bool]) -> None:
        self.app = app
        self._stopping = stopping

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        async def last(message: Message) -> None:
            if message["type"] == "http.response.start" and self._stopping():
                message = {**message, "headers": [*message.get("headers", []), (b"connection", b"close")]}
            await send(message)

        await self.app(scope, receive, last if scope["type"] == "http" else send)


class Worker(Protocol):
    def start(self) -> None: ...

    def stop(self) -> None: ...

    def is_alive(self) -> bool: ...


class Calls(Protocol):
    def start(self) -> None: ...

    def stop(self) -> None: ...

    def current(self) -> Call | None: ...

    def to_record(self) -> Call | None: ...

    def to_stop(self) -> Call | None: ...

    def answer(self, call_id: int) -> Call | None: ...

    def keep_recording(self, call_id: int) -> Call | None: ...


class SpeechDownload(Protocol):
    def state(self) -> DownloadState: ...

    def start(self) -> None: ...

    def stop(self) -> None: ...


@dataclass
class _State:
    conn: sqlite3.Connection | None = None
    session: RecordingSession | None = None
    # (meeting, minutes) of the latest recording stopped after silence, for the notification.
    silence_stop: tuple[int, int] | None = None
    worker: Worker | None = None
    speech_download: SpeechDownload | None = None
    summary_model: SummaryModel | None = None
    calls: Calls | None = None
    backup: "_Backup | None" = None
    backup_starting: threading.Lock = dataclasses.field(default_factory=threading.Lock)
    stop_backup: threading.Event = dataclasses.field(default_factory=threading.Event)
    backfill: threading.Thread | None = None
    stop_backfill: threading.Event = dataclasses.field(default_factory=threading.Event)
    retention: threading.Thread | None = None
    stop_retention: threading.Event = dataclasses.field(default_factory=threading.Event)
    backup_schedule: threading.Thread | None = None
    stop_backup_schedule: threading.Event = dataclasses.field(default_factory=threading.Event)
    daily_copies: threading.Thread | None = None
    tidy: threading.Thread | None = None
    stop_tidy: threading.Event = dataclasses.field(default_factory=threading.Event)
    # Set for good once the database is found damaged; a restore starts the service again.
    damaged: bool = False


@dataclass
class _Backup:
    run: backup.BackupRun
    started_at: str
    thread: threading.Thread | None = None


def check_dev_origin(origin: str) -> str:
    """A dev server origin: http on localhost or 127.0.0.1 with a port, nothing else."""
    parts = urlsplit(origin)
    try:
        port = parts.port
    except ValueError:
        port = None
    if (
        parts.scheme != "http"
        or parts.hostname not in ("localhost", "127.0.0.1")
        or port is None
        or parts.path not in ("", "/")
        or parts.query
        or parts.username
    ):
        raise ValueError(f"a dev origin must look like http://localhost:5173, not {origin!r}")
    return f"http://{parts.hostname}:{port}"


def _job(job: models.Job, *, activity: str | None = None) -> m.Job:
    # The runner stores whatever step a job names and fails it at an unknown one, so show it as it is.
    steps = job.steps
    index = steps.index(job.step) if job.step in steps else None
    return m.Job.model_validate(
        asdict(job)
        | {
            "step_index": index,
            "step_count": len(steps),
            # A speech model download without bytes counted yet (or a library that cannot count them).
            "progress_known": job.step in models.MEASURED_STEPS
            and activity != "preparing_transcription"
            and not (activity == "downloading_speech_model" and job.progress == 0),
            "activity": activity,
            "can_stop": jobqueue.can_stop(job),
            "stopped": job.state == "failed" and job.error == jobqueue.STOPPED,
            "applies_choices": job.applies_choices,
            "from_backup": job.sound_from is not None,
        }
    )


def _labelling(job: models.Job) -> bool:
    return job.state == "running" and job.step == "label"


def _transcribing(job: models.Job) -> bool:
    return job.state == "running" and job.step == "transcribe"


def labels_editable(meeting: models.Meeting, job: models.Job | None) -> bool:
    """The per-meeting switch still decides, because processing has not labelled yet."""
    if meeting.status == "recording" or job is None:
        return meeting.status != "done"
    if job.kind != "process" or job.state == "done":
        return False
    return job.step == "transcribe" or (job.step == "label" and job.state != "running")


def _meetings(conn: sqlite3.Connection, found: list[models.Meeting]) -> list[m.Meeting]:
    ids = [x.id for x in found]
    tags = store.tags_by_meeting(conn, ids)
    jobs = store.latest_jobs(conn, ids)
    types = meeting_types.in_use(conn, ids)
    return [
        m.Meeting.model_validate(
            asdict(x)
            | {
                "has_audio": has_sound(x),
                "archived": x.archived_at is not None,
                "label_speakers_editable": labels_editable(x, jobs.get(x.id)),
                "tags": [asdict(t) for t in tags[x.id]],
                "job": _job(jobs[x.id]) if x.id in jobs else None,
                **asdict(types[x.id]),
            }
        )
        for x in found
    ]


HITS_PER_MEETING = 5


def _hit(
    hit: models.SearchHit, phrases: list[tuple[str, ...]], names: SpeakerNames
) -> m.SearchHit:
    transcript = hit.source == "transcript"
    # Transcript lines and what people wrote are shown as they are.
    body = names.in_text(hit.text) if hit.source in ("summary", "combined") else hit.text
    text = body if transcript else search_text.plain_line(body, phrases)
    return m.SearchHit(
        source=hit.source,
        snippet=[m.SnippetPart(text=p.text, match=p.match) for p in search_text.snippet(text, phrases)],
        segment_id=hit.ref_id if transcript else None,
        start_ms=hit.start_ms if transcript else None,
        speaker=hit.speaker if transcript else None,
        note_id=hit.ref_id if hit.source == "other_note" else None,
        author=hit.author if hit.source == "other_note" else None,
        comparison_id=hit.ref_id if hit.source == "combined" else None,
    )


def _speakers(conn: sqlite3.Connection, meeting_id: int) -> list[m.Speaker]:
    return [m.Speaker.model_validate(asdict(s)) for s in store.list_speakers(conn, meeting_id)]


def _template(t: models.Template) -> m.Template:
    default = store.default_prompt(t.name)
    return m.Template.model_validate(
        asdict(t)
        | {
            "is_default": default == t.prompt,
            "has_default": default is not None,
            "label": meeting_types.label(t),
            "own": meeting_types.is_own(t),
        }
    )


def _utc_text(value: datetime) -> str:
    """A time as the backup records hold it: UTC, to the second, with Z."""
    return value.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _record(model: type[RecordT], value: dict[str, Any] | None) -> RecordT | None:
    """A record the app stored in last-backup.json, or None when it is missing or out of shape."""
    if not value:
        return None
    try:
        return model.model_validate(value)
    except ValidationError:
        return None


def _settings(settings: Settings, conn: sqlite3.Connection) -> m.SettingsOut:
    values = {k: getattr(settings, k) for k in EDITABLE_SETTINGS}
    # The saved default can name a space that is gone.
    values["default_space"] = store.space_or_first(conn, settings.default_space)
    return m.SettingsOut.model_validate(values)


def _summary(conn: sqlite3.Connection, summary: models.Summary) -> m.Summary:
    lines = store.listed_lines(conn, summary)
    return m.Summary.model_validate(
        asdict(summary)
        | {
            "body_markdown": store.speaker_names(conn, summary.meeting_id).in_text(summary.body_markdown),
            "action_item_lines": [{"start": a, "end": b} for a, b in lines],
        }
    )


def _action_item(item: models.ActionItem) -> m.ActionItem:
    return m.ActionItem.model_validate(asdict(item))


def _sleep(meeting: m.Meeting, sleep: models.Sleep) -> m.Sleep:
    began = meeting.started_at + timedelta(milliseconds=sleep.after_ms)
    ended = began + timedelta(milliseconds=sleep.slept_ms)
    return m.Sleep(started_at=began, ended_at=ended, at_ms=sleep.at_ms)


def _other_note(note: models.OtherNote) -> m.OtherNote:
    return m.OtherNote.model_validate(asdict(note))


def _comparison_version(c: models.Comparison, notes_hash: str) -> dict[str, Any]:
    fields = (
        "id", "meeting_id", "job_id", "engine", "model", "template_id", "created_at", "edited_at",
        "engine_display_name", "destination",
    )
    return {k: getattr(c, k) for k in fields} | {
        "updated_from": c.updated_from_id,
        "edited": c.edited,
        "transcript_used": bool(json.loads(c.result_json).get("transcript_used")),
        "notes_changed": c.notes_hash is not None and c.notes_hash != notes_hash,
    }


def _questions(
    conn: sqlite3.Connection, meeting_id: int, questions: list[models.Question]
) -> list[m.Question]:
    # Checked again on reading: a transcript made again since has other line ids.
    found = store.segments_by_id(conn, meeting_id, [ref for q in questions for ref in q.citations])
    jobs = {q.job_id: store.get_job(conn, q.job_id) for q in questions if q.job_id is not None}
    names = store.speaker_names(conn, meeting_id)
    return [
        m.Question.model_validate(
            asdict(q)
            | {
                "answer_markdown": q.answer_markdown and names.in_text(q.answer_markdown),
                "job_state": job.state
                if q.state == "pending" and (job := jobs.get(q.job_id)) and job.state in ("queued", "running")
                else None,
                "job_progress": job.progress
                if q.state == "pending" and (job := jobs.get(q.job_id)) and job.state == "running"
                else None,
                "asked_engine": job.engine if (job := jobs.get(q.job_id)) else None,
                "citations": [
                    m.TranscriptLine(segment_id=s.id, start_ms=s.start_ms, speaker=s.speaker, text=s.text)
                    for ref in q.citations
                    if (s := found.get(ref)) is not None and s.id is not None
                ]
            }
        )
        for q in questions
    ]


def _comparison(conn: sqlite3.Connection, c: models.Comparison) -> m.Comparison:
    data = json.loads(c.result_json)
    sources = {s["label"]: m.NoteSource.model_validate(s) for s in data["sources"]}
    used = bool(data.get("transcript_used"))
    refs = [ref for d in data["disagreements"] for ref in d["transcript"]["lines"]]
    # Checked again on reading: a transcript made again since has other line ids.
    found = store.segments_by_id(conn, c.meeting_id, refs)
    named = store.speaker_names(conn, c.meeting_id).in_text

    def evidence(given: dict) -> m.TranscriptEvidence:
        lines = [
            m.TranscriptLine(segment_id=s.id, start_ms=s.start_ms, speaker=s.speaker, text=s.text)
            for ref in given["lines"]
            if (s := found.get(ref)) is not None and s.id is not None
        ]
        supports = sources.get(given["supports"]) if lines else None
        status = "no_transcript" if not used else "supports" if supports else "not_settled"
        comment = named(given["comment"])
        return m.TranscriptEvidence(status=status, supports=supports, lines=lines, comment=comment)

    choices = store.comparison_choices(conn, c.id)
    suggestions = store.comparison_suggestions(conn, c)
    try:
        jobqueue.check_can_apply_choices(conn, c.meeting_id, c)
        reason = None
    except ValueError as exc:
        reason = str(exc)

    return m.Comparison.model_validate(
        _comparison_version(c, store.notes_fingerprint(conn, c.meeting_id))
        | {
            "sources": list(sources.values()),
            "shared": [
                {"text": named(p["text"]), "sources": [sources[s] for s in p["sources"]]}
                for p in data["shared"]
            ],
            "only_in_one": [
                {"text": named(p["text"]), "source": sources[p["sources"][0]]} for p in data["only_in_one"]
            ],
            "disagreements": [
                {
                    "index": i,
                    "topic": named(d["topic"]),
                    "claims": [
                        {"source": sources[x["source"]], "text": named(x["text"])} for x in d["claims"]
                    ],
                    "transcript": evidence(d["transcript"]),
                    "choice": _choice(choices[i]) if i in choices else None,
                    "suggested": suggestions[i],
                }
                for i, d in enumerate(data["disagreements"])
            ],
            "body_markdown": named(c.body_markdown),
            "generated_markdown": named(c.generated_markdown),
            "open_choices": sum(1 for i in range(len(suggestions)) if i not in choices),
            "suggested_open": sum(1 for i, s in enumerate(suggestions) if s is not None and i not in choices),
            "apply_choices_reason": reason,
        }
    )


def _choice(choice: compare_text.Choice) -> m.DisagreementChoice:
    if isinstance(choice, tuple):
        return m.DisagreementChoice(kind="several", claim=None, claims=list(choice))
    return m.DisagreementChoice(kind="both" if choice is None else "claim", claim=choice)


DAMAGED_MESSAGE = "The database is damaged. Restore a backup in Settings > Backup."
DISK_FULL_MESSAGE = "This could not be saved because the disk is full. Free up some space."
BUSY_MESSAGE = (
    "This could not be saved because another program is using your meetings. Try again in a moment."
)


def _new_app(token: str, allowed_origins: Iterable[str], lifespan: Any) -> FastAPI:
    """An app without routes: the token check, the allowed page origins and errors that echo nothing."""
    if len(token) < MIN_TOKEN_CHARS:
        raise ValueError(f"token must be at least {MIN_TOKEN_CHARS} characters")
    origins = list(allowed_origins)
    if "*" in origins:
        raise ValueError("a wildcard origin is not allowed")
    app = FastAPI(
        title="meetingnotes",
        version=API_VERSION,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
        telemetry=_NO_TELEMETRY,
        responses={401: _PROBLEM, 422: {"model": m.ValidationProblem}},
    )
    app.add_middleware(BearerAuth, token=token)
    app.add_middleware(NeverKept)
    if origins:
        # Added last, so it is outermost: preflight requests carry no token.
        app.add_middleware(
            CORSMiddleware,
            allow_origins=origins,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
            allow_headers=["Authorization", "Content-Type"],
        )
    # Outermost of all, so that preflight answers and refusals close the connection too.
    app.add_middleware(CloseWhenStopping, stopping=lambda: _shutting_down(app))

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Any, exc: RequestValidationError) -> JSONResponse:
        # FastAPI's default echoes the rejected input, which can be note or prompt text.
        issues = [{"loc": list(e["loc"]), "msg": e["msg"], "type": e["type"]} for e in exc.errors()]
        return JSONResponse({"detail": issues}, status_code=422)

    return app


def create_recovery_app(
    deps: Deps, token: str, reason: restore_api.Reason, *, allowed_origins: Iterable[str] = ()
) -> FastAPI:
    """The service when the database cannot be opened: it restores a backup and does nothing else, so
    nothing writes to the damaged data."""

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        try:
            yield
        finally:
            restores.close()

    app = _new_app(token, allowed_origins, lifespan)
    restores = restore_api.Restores(deps, reason=reason)

    @app.get("/health")
    async def health() -> m.Health:
        return m.Health(status="recovery", recording=False, worker=False)

    @app.get("/events/state")
    async def live_state() -> m.StateSnapshot:
        # The desktop shell asks this before it quits and for the tray icon.
        return m.StateSnapshot(
            revision=0, recording=_not_recording(), silence_stop=None, jobs=[], worker=False, backup=False
        )

    restore_api.add_routes(app, restores)
    return app


def _calendar_meeting(meeting: CalendarMeeting) -> m.CalendarMeeting:
    return m.CalendarMeeting(
        id=meeting.id, title=meeting.title, start=iso(meeting.start), end=iso(meeting.end)
    )


def _not_recording() -> m.RecordingStatus:
    return m.RecordingStatus(
        active=False, meeting_id=None, state="idle", elapsed_ms=0,
        mic_active=False, system_active=False, save_problem=None,
    )


def create_app(
    deps: Deps,
    token: str,
    *,
    allowed_origins: Iterable[str] = (),
    run_jobs: bool = True,
    worker: Worker | None = None,
    retention_schedule: bool | None = None,
    backup_schedule: bool | None = None,
    daily_copies: bool | None = None,
    speech_download: SpeechDownload | None = None,
    summary_model: SummaryModel | None = None,
    calls: Calls | None = None,
    calendar: CalendarLink | None = None,
) -> FastAPI:
    """run_jobs starts the job worker as a child process; tests pass their own worker or run_jobs=False.
    The daily retention run, the scheduled backups, the daily database copies, the look for calls and the
    reading of the calendar follow run_jobs unless retention_schedule, backup_schedule, daily_copies, calls
    and calendar say otherwise."""
    if retention_schedule is None:
        retention_schedule = run_jobs
    if backup_schedule is None:
        backup_schedule = run_jobs
    if daily_copies is None:
        daily_copies = run_jobs
    state = _State()
    reads_calendar = run_jobs or calendar is not None
    calendar = calendar or CalendarLink(
        connected=lambda: deps.settings.calendar_connected,
        remember=lambda connected: save_settings({"calendar_connected": connected}),
        outlook=outlook.on_this_pc(),
    )
    at_meetings = MeetingQuestion(calendar, enabled=lambda: deps.settings.ask_at_meetings)

    def ahead_download() -> DownloadState:
        return state.speech_download.state() if state.speech_download else DownloadState()

    def speech_model_status() -> m.SpeechModelStatus:
        presence = deps.transcriber.model_presence()
        # The files are complete only when the download has ended.
        download = DownloadState() if presence.present else ahead_download()
        return m.SpeechModelStatus(
            present=presence.present,
            download_bytes=presence.download_bytes,
            downloading=download.running,
            progress=download.progress,
            error=download.error,
        )

    def fetch_speech_model(first: bool) -> bool:
        """The speech model comes before the summary model: a first meeting needs it first."""
        download = state.speech_download
        if download is None or deps.transcriber.model_presence().present:
            return False
        if first:
            try:
                download.start()
            except OSError as exc:
                log.warning("the speech model download did not start: %s", type(exc).__name__)
                return False
        return download.state().running

    def summary_model_status() -> m.SummaryModelStatus:
        return m.SummaryModelStatus.model_validate(asdict(state.summary_model.state()))

    def found_damaged() -> None:
        state.damaged = True
        state.stop_tidy.set()

    def _backfill_action_items() -> None:
        db = deps.connect()
        try:
            store.backfill_other_language(db)
        except sqlite3.Error as exc:
            log.warning("languages of older summaries not looked at: %s", type(exc).__name__)
        try:
            taken = store.backfill_action_items(db, state.stop_backfill)
            if taken:
                log.info("action items taken from %d summaries", taken)
        except sqlite3.Error as exc:
            log.warning("action items not taken from older summaries: %s", type(exc).__name__)
        finally:
            db.close()

    def _retention_run(allow_deletes: int | None = None) -> models.RetentionRun | None:
        db = deps.connect()
        try:
            return retention.run(
                deps, db, deps.settings, recording=lambda: state.session is not None,
                allow_deletes=allow_deletes,
            )
        finally:
            db.close()

    def _retention_run_once(allow_deletes: int) -> None:
        try:
            _retention_run(allow_deletes)
        except retention.AlreadyRunning:
            log.info("retention run asked for while one runs; left to that one")
        except Exception as exc:
            log.warning("retention run failed: %s", type(exc).__name__)

    def finish_recording(session: RecordingSession) -> models.Meeting:
        meeting, _ = session.stop()
        if state.session is session:
            state.session = None
        return meeting

    def being_recorded() -> Recording | None:
        session = state.session
        return None if session is None else Recording(session.meeting_id, session.call_quiet_s())

    async def _end_recordings() -> None:
        # On the loop, as the handlers are: stop() writes through the shared connection.
        silent: tuple[int, int] | None = None
        while True:
            await asyncio.sleep(CALL_END_POLL_S)
            session, limit_s = state.session, deps.settings.stop_after_silence_min * 60
            if session is None:
                silent = None
                continue
            try:
                session.save_sleeps()
            except sqlite3.Error as exc:
                log.debug("when the PC slept is not saved yet: %s", type(exc).__name__)
            # A stop that could not be written, as on a full disk, is tried again until it is.
            again = session.stop_failed
            if not again:
                quiet_s = session.call_quiet_s()
                if limit_s <= 0 or quiet_s is None or quiet_s < limit_s:
                    continue
                silent = (session.meeting_id, limit_s // 60)
                log.info("meeting %d stops: no computer audio for %d s", session.meeting_id, quiet_s)
            try:
                meeting = finish_recording(session)
            except Exception as exc:
                if not again:
                    log.error("recording not stopped after the call ended: %s", type(exc).__name__)
                continue
            if silent is not None and silent[0] == meeting.id:
                state.silence_stop = silent
            silent = None

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # Handlers that use the connection are async and never await, so they run one at a time on
        # the loop thread and can share it. Sync handlers (run in a thread) must not touch it.
        state.conn = deps.connect()
        store.seed_templates(state.conn)
        # Off the start: the lists fill in as it goes, through the revision.
        state.backfill = threading.Thread(target=_backfill_action_items, name="action-items", daemon=True)
        state.backfill.start()
        if retention_schedule:
            scheduler = retention.Scheduler(_retention_run, state.stop_retention)
            state.retention = threading.Thread(target=scheduler.loop, name="retention", daemon=True)
            state.retention.start()
        if backup_schedule:
            backups = backup_scheduler.Scheduler(
                scheduled_backup,
                state.stop_backup_schedule.wait,
                # A new folder or schedule is tried at the next look, not after the wait for a retry.
                changed=lambda: (deps.settings.backup_dir, deps.settings.backup_every_days),
            )
            state.backup_schedule = threading.Thread(target=backups.loop, name="backup-schedule", daemon=True)
            state.backup_schedule.start()
        if daily_copies:
            copies = backup_scheduler.Scheduler(
                daily_copy_look,
                state.stop_backup_schedule.wait,
                first_after_s=daily_copy.FIRST_LOOK_AFTER_S,
            )
            state.daily_copies = threading.Thread(target=copies.loop, name="daily-copy", daemon=True)
            state.daily_copies.start()
        state.tidy = threading.Thread(
            target=tidy.loop, args=(deps.connect, state.stop_tidy, found_damaged), name="tidy", daemon=True
        )
        state.tidy.start()
        if worker is not None or run_jobs:
            state.worker = worker or WorkerProcess(deps.data_dir, drop_env=(TOKEN_ENV,))
            state.worker.start()
        state.speech_download = speech_download or SpeechModelDownload(deps.data_dir, drop_env=(TOKEN_ENV,))
        state.summary_model = summary_model or SummaryModel(
            deps.data_dir, fetch_speech_model=fetch_speech_model
        )
        state.summary_model.go_on()
        if calls is not None or run_jobs:
            state.calls = calls or CallWatcher(
                enabled=lambda: deps.settings.notice_calls,
                left_alone=lambda: deps.settings.calls_left_alone,
                recording=being_recorded,
            )
            state.calls.start()
        if reads_calendar:
            calendar.start()
        call_end = asyncio.create_task(_end_recordings())
        try:
            yield
        finally:
            call_end.cancel()
            if state.session is not None:
                try:
                    meeting, _ = state.session.stop()
                    log.info("meeting %d stopped at shutdown and queued", meeting.id)
                except Exception as exc:
                    log.error("recording not stopped at shutdown: %s", type(exc).__name__)
                state.session = None
            # After the recording, which must not wait for a sound server that does not answer.
            if state.calls is not None:
                state.calls.stop()
            calendar.stop()
            state.stop_backfill.set()
            state.stop_retention.set()
            state.stop_tidy.set()
            if state.backfill is not None:
                state.backfill.join(BACKFILL_STOP_TIMEOUT_S)
            if state.retention is not None:
                state.retention.join(RETENTION_STOP_TIMEOUT_S)
            state.stop_backup_schedule.set()
            state.stop_backup.set()
            running = state.backup
            if running is not None and running.thread is not None:
                running.thread.join(BACKUP_STOP_TIMEOUT_S)
            if state.backup_schedule is not None:
                state.backup_schedule.join(BACKUP_STOP_TIMEOUT_S)
            if state.daily_copies is not None:
                state.daily_copies.join(BACKUP_STOP_TIMEOUT_S)
            restores.close()
            state.summary_model.close()
            state.speech_download.stop()
            if state.worker is not None:
                state.worker.stop()
            state.tidy.join(TIDY_STOP_TIMEOUT_S)
            # Last, when nothing else reads any more: the window sends a waiting delete as it closes. Not
            # beside a step that still goes on, which it would have to wait for; the next start does it then.
            if not state.damaged and not state.tidy.is_alive():
                tidy.clean_at_stop(state.conn)
            state.conn.close()

    app = _new_app(token, allowed_origins, lifespan)

    @app.exception_handler(sqlite3.DatabaseError)
    async def database_error(request: Any, exc: sqlite3.DatabaseError) -> JSONResponse:
        if safety.is_disk_full(exc):
            log.warning("a change was not saved: the disk is full")
            return JSONResponse({"detail": DISK_FULL_MESSAGE}, status_code=507)
        if safety.is_busy(exc):
            log.warning("a change was not saved: something else holds the database")
            return JSONResponse({"detail": BUSY_MESSAGE}, status_code=503)
        if not safety.is_damage(exc):
            raise exc
        if not state.damaged:
            log.error("the database is damaged: %s", type(exc).__name__)
        found_damaged()
        return JSONResponse({"detail": DAMAGED_MESSAGE}, status_code=500)

    @app.exception_handler(store.UnknownSpaceError)
    async def unknown_space(request: Any, exc: store.UnknownSpaceError) -> JSONResponse:
        return JSONResponse({"detail": str(exc)}, status_code=409)

    def conn() -> sqlite3.Connection:
        assert state.conn is not None
        return state.conn

    def meeting_or_404(meeting_id: int) -> models.Meeting:
        try:
            return store.get_meeting(conn(), meeting_id)
        except KeyError:
            raise HTTPException(404, f"meeting {meeting_id} not found") from None

    def tag_or_404(tag_id: int) -> models.Tag:
        try:
            return store.get_tag(conn(), tag_id)
        except KeyError:
            raise HTTPException(404, f"tag {tag_id} not found") from None

    def space_or_404(key: str) -> models.Space:
        try:
            return store.get_space(conn(), key)
        except KeyError:
            raise HTTPException(404, "that space does not exist") from None

    def space_out(space: models.Space) -> m.Space:
        return m.Space(
            key=space.key,
            name=space.name,
            export_dir=space.export_dir or "",
            folder=str(exporter.space_folder(exporter.export_dir(deps.settings), space)),
            is_default=space.key == store.space_or_first(conn(), deps.settings.default_space),
            meeting_count=space.meeting_count,
        )

    def template_or_404(template_id: int) -> models.Template:
        try:
            return store.get_template_by_id(conn(), template_id)
        except KeyError:
            raise HTTPException(404, f"template {template_id} not found") from None

    def check_type(db: sqlite3.Connection, type_id: int | None) -> None:
        if type_id is None:
            return
        try:
            meeting_types.check(db, type_id)
        except KeyError:
            raise HTTPException(404, f"meeting type {type_id} not found") from None

    def one_meeting(meeting_id: int) -> m.Meeting:
        return _meetings(conn(), [meeting_or_404(meeting_id)])[0]

    def meeting_tags(meeting_id: int) -> list[m.Tag]:
        return one_meeting(meeting_id).tags

    def session_or_409() -> RecordingSession:
        if state.session is None:
            raise HTTPException(409, "no recording is running")
        return state.session

    def live_transcript(meeting_id: int) -> str:
        live = store.live_transcript(conn(), meeting_id)
        if live is not None and live.state == "off":
            return "ended"
        transcriber = deps.transcriber
        if (
            online_speech.chosen(deps.settings)
            or not deps.settings.live_transcript
            or not isinstance(transcriber, LiveTranscriber)
            or not transcriber.model_presence().present
        ):
            return "off"
        if store.has_transcript(conn(), meeting_id) or store.live_newest(conn(), meeting_id):
            return "on"
        return "starting"

    def recording_status() -> m.RecordingStatus:
        session = state.session
        if session is None:
            return _not_recording()
        text = live_transcript(session.meeting_id)
        live = store.live_transcript(conn(), session.meeting_id)
        newest = store.live_newest(conn(), session.meeting_id) if text == "on" else []
        return m.RecordingStatus(
            active=True,
            meeting_id=session.meeting_id,
            low_space_min=session.low_space_min,
            live_transcript=text,
            live_newest=[m.LiveLine.model_validate(asdict(s)) for s in with_track_labels(newest)],
            live_keeps_up=live is None or live.keeps_up,
            **asdict(session.status()),
        )

    def call_question() -> m.CallQuestion | None:
        over = state.calls.to_stop() if state.calls is not None else None
        if over is not None:
            return m.CallQuestion(kind="stop", call_id=over.id, program=over.program)
        # Somebody who has not set up the app yet is not asked to record.
        if not (deps.settings.setup_done or store.has_meetings(conn())):
            return None
        call = state.calls.to_record() if state.calls is not None else None
        if call is not None and at_meetings.refused_current():
            # They said no to the whole meeting, before its call began.
            state.calls.answer(call.id)
            call = None
        if call is None:
            on_call = state.calls is not None and state.calls.current() is not None
            begun = None if on_call or state.session is not None else at_meetings.to_record()
            return None if begun is None else m.CallQuestion(
                kind="meeting", call_id=None, program=None, calendar_meeting=_calendar_meeting(begun)
            )  # fmt: skip
        planned = calendar.current()
        return m.CallQuestion(
            kind="record",
            call_id=call.id,
            program=call.program,
            calendar_meeting=_calendar_meeting(planned) if planned is not None else None,
        )

    def worker_alive() -> bool:
        return state.worker is not None and state.worker.is_alive()

    # Service

    @app.get("/health", operation_id="getHealth", tags=["service"])
    async def health() -> m.Health:
        return m.Health(status="ok", recording=state.session is not None, worker=worker_alive())

    @app.get("/events/state", operation_id="getState", tags=["service"])
    async def live_state() -> m.StateSnapshot:
        """Cheap snapshot to poll about once a second: recording, active jobs and the change counter."""
        active = store.active_jobs(conn())
        # The worker cannot say it is downloading; the models still missing while it labels or
        # transcribes tell it.
        speaker_download = any(_labelling(j) for j in active) and speakers.download_pending(
            deps.data_dir
        )
        online = online_speech.chosen(deps.settings) is not None

        def on_this_pc(job: models.Job) -> bool:
            return job.on_this_pc or not online

        speech_missing = (
            any(_transcribing(j) and on_this_pc(j) for j in active)
            and not deps.transcriber.model_presence().present
        )

        summary_model_coming = local.is_on_its_way(deps.data_dir)

        def activity(job: models.Job) -> str | None:
            if speaker_download and _labelling(job):
                return "downloading_speaker_model"
            if speech_missing and _transcribing(job) and on_this_pc(job):
                return "downloading_speech_model"
            if _transcribing(job) and job.progress == 0:
                # Loading the model, finding speech and the language: nothing to count yet.
                return "preparing_transcription"
            if job.state == "queued" and job.step in ENGINE_STEPS and summary_model_coming:
                engine = job_engine(job, store.get_meeting(conn(), job.meeting_id))
                return "waiting_for_model" if engine == "local" else None
            return None

        def shown(job: models.Job) -> models.Job:
            # The download asked for on the setup page holds the files, so the job waits for it.
            waits = speech_missing and _transcribing(job) and on_this_pc(job)
            ahead = ahead_download().progress if waits else None
            return dataclasses.replace(job, progress=max(job.progress, ahead)) if ahead else job

        # Before the revision: a line that joins the transcript in between is then on the screen twice for
        # a moment, not missing.
        recording = recording_status()
        call = state.calls.current() if state.calls is not None else None
        return m.StateSnapshot(
            revision=store.revision(conn()),
            recording=recording,
            silence_stop=(
                m.SilenceStop(meeting_id=state.silence_stop[0], minutes=state.silence_stop[1])
                if state.silence_stop
                else None
            ),
            jobs=[_job(shown(j), activity=activity(j)) for j in active],
            worker=worker_alive(),
            backup=state.backup is not None,
            call=m.Call.model_validate(asdict(call)) if call is not None else None,
            call_question=call_question(),
        )

    # Meetings

    @app.get("/meetings", operation_id="listMeetings", tags=["meetings"])
    async def list_meetings(
        space: m.SpaceName | None = None,
        tag_id: m.DbId | None = None,
        status: models.MeetingStatus | None = None,
        started_from: Annotated[
            AwareDatetime | None, Query(alias="from", description="Inclusive, with a UTC offset")
        ] = None,
        started_before: Annotated[
            AwareDatetime | None, Query(alias="to", description="Exclusive, with a UTC offset")
        ] = None,
        archived: Annotated[
            models.ArchivedFilter,
            Query(description="hide (the default) leaves archived meetings out, only lists them alone,"
                  " include adds them"),
        ] = "hide",
    ) -> list[m.Meeting]:
        """Meetings, newest first."""
        found = store.list_meetings(
            conn(),
            space=space,
            tag_id=tag_id,
            status=status,
            started_from=iso(started_from) if started_from else None,
            started_before=iso(started_before) if started_before else None,
            archived=archived,
        )
        return _meetings(conn(), found)

    @app.get("/meetings/{meeting_id}", operation_id="getMeeting", tags=["meetings"], responses=NOT_FOUND)
    async def get_meeting(meeting_id: m.DbId) -> m.MeetingDetail:
        meeting = one_meeting(meeting_id)
        summary = store.latest_summary(conn(), meeting_id)
        timings = store.step_timings(conn(), meeting_id)
        comparison = store.latest_comparison(conn(), meeting_id)
        return m.MeetingDetail(
            meeting=meeting,
            summary=_summary(conn(), summary) if summary else None,
            note=store.get_note(conn(), meeting_id),
            timings=[m.StepTiming(step=step, seconds=seconds) for step, seconds in timings],
            total_seconds=sum(seconds for _, seconds in timings),
            speakers=_speakers(conn(), meeting_id),
            mentioned_labels=[
                m.MentionedLabel.model_validate(asdict(x)) for x in store.mentioned_labels(conn(), meeting_id)
            ],
            invited=store.invited(conn(), meeting_id),
            sleeps=[_sleep(meeting, s) for s in store.sleeps(conn(), meeting_id)],
            other_notes=[_other_note(n) for n in store.list_other_notes(conn(), meeting_id)],
            comparison=_comparison(conn(), comparison) if comparison else None,
            sent_to=[
                m.SentTo.model_validate(asdict(s)) for s in sent.of_meeting(conn(), meeting_id)
            ],
        )

    @app.post("/meetings", operation_id="createMeeting", tags=["meetings"], status_code=201)
    async def create_meeting(body: m.NewMeeting) -> m.Meeting:
        """A meeting without a recording, for notes only. It is done at once and has no audio,
        transcript or job (recorded is false)."""
        meeting = store.create_notes_meeting(
            conn(),
            title=body.title,
            space=body.space or store.space_or_first(conn(), deps.settings.default_space),
            engine=body.engine or deps.settings.default_engine,
            started_at=iso(body.started_at) if body.started_at else None,
        )
        log.info("meeting %d created without a recording", meeting.id)
        return one_meeting(meeting.id)

    @app.post(
        "/meetings/import",
        operation_id="importAudio",
        tags=["meetings"],
        status_code=201,
        responses=CONFLICT,
    )
    def import_audio(body: m.ImportAudio) -> m.Meeting:
        """An audio file from this PC as a meeting: copied in as one 16 kHz track and queued like a
        recording. The answer comes when the copy is done: seconds for an hour of sound, up to a
        minute for M4A and MP4.
        409 with a plain sentence when the file is missing, not WAV, MP3, FLAC, OGG, M4A or MP4,
        unreadable, empty or longer than 8 hours, or when this PC has nothing to decode M4A and MP4 with."""
        # Its own connection: this runs in a thread, and the shared one belongs to the loop.
        db = deps.connect()
        try:
            check_type(db, body.type_id)
            meeting = audio_import.import_file(
                deps,
                db,
                Path(body.path),
                title=body.title,
                space=body.space,
                engine=body.engine,
                label_speakers=body.label_speakers,
                started_at=body.started_at,
                type_id=body.type_id,
            )
            return _meetings(db, [meeting])[0]
        except audio_import.AudioImportError as exc:
            raise HTTPException(409, str(exc)) from None
        finally:
            db.close()

    @app.patch(
        "/meetings/{meeting_id}",
        operation_id="updateMeeting",
        tags=["meetings"],
        responses=NOT_FOUND_OR_CONFLICT,
    )
    async def update_meeting(meeting_id: m.DbId, body: m.MeetingPatch) -> m.Meeting:
        """Change title, start, space, engine, or the speaker-label switch until processing labels;
        archive or un-archive, keep or not."""
        found = meeting_or_404(meeting_id)
        changes: dict[str, Any] = body.model_dump()
        check_type(conn(), changes.get("type_id"))
        label_speakers = changes.pop("label_speakers", None)
        room = {"room_voices": changes.pop("room_voices")} if "room_voices" in changes else {}
        if "archived" in changes:
            archive = changes.pop("archived")
            if archive != (found.archived_at is not None):
                changes["archived_at"] = store.now_iso() if archive else None
                if not archive:
                    changes["unarchived_at"] = store.now_iso()
        if "keep" in changes:
            changes["keep"] = int(changes["keep"])
        if "started_at" in changes:
            started: datetime = changes["started_at"]
            changes["started_at"] = iso(started)
            if found.ended_at:
                shift = started - datetime.fromisoformat(found.started_at)
                changes["ended_at"] = iso(datetime.fromisoformat(found.ended_at) + shift)
        db = conn()
        db.execute("BEGIN IMMEDIATE")
        try:
            too_late = label_speakers is not None and not store.set_label_speakers(
                db, meeting_id, label_speakers
            )
            if too_late or (room and not store.set_room_voices(db, meeting_id, room["room_voices"])):
                raise HTTPException(
                    409,
                    f"meeting {meeting_id} is past the label step; "
                    "use addSpeakerLabels or removeSpeakerLabels",
                )
            updated = store.update_meeting(db, meeting_id, **changes)
            if "started_at" in changes:
                decisions.redate(db, updated)
                standups.redate(db, updated)
            if "engine" in changes:
                jobqueue.refresh_destination(db, meeting_id, deps.settings)
            db.execute("COMMIT")
        except BaseException:
            rollback(db)
            raise
        names = sorted([*changes, *room]) + (["label_speakers"] if label_speakers is not None else [])
        log.info("meeting %d updated: %s", meeting_id, ", ".join(names))
        return one_meeting(meeting_id)

    @app.delete(
        "/meetings/{meeting_id}",
        operation_id="deleteMeeting",
        tags=["meetings"],
        status_code=204,
        response_class=Response,
        responses=NOT_FOUND_OR_CONFLICT,
    )
    async def delete_meeting(meeting_id: m.DbId) -> Response:
        """Deletes the meeting, its transcript, notes, summaries and audio files."""
        found = meeting_or_404(meeting_id)
        recording = state.session is not None and state.session.meeting_id == meeting_id
        if recording or found.status == "recording":
            raise HTTPException(409, f"meeting {meeting_id} is recording; stop it first")
        job = store.latest_job(conn(), meeting_id)
        if job is not None and job.state == "running":
            raise HTTPException(409, f"meeting {meeting_id} is being processed; try again when it is done")
        app_delete_meeting(deps, conn(), found)
        return Response(status_code=204)

    @app.post(
        "/meetings/{meeting_id}/retry",
        operation_id="retryMeeting",
        tags=["meetings"],
        responses=NOT_FOUND_OR_CONFLICT,
    )
    async def retry(meeting_id: m.DbId, body: m.Retry | None = None) -> m.Job:
        """Re-queue a failed meeting at the step that failed."""
        meeting_or_404(meeting_id)
        try:
            job = jobqueue.retry(
                conn(), meeting_id, deps.settings, on_this_pc=body is not None and body.on_this_pc
            )
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        return _job(job)

    @app.post(
        "/meetings/{meeting_id}/stop-transcription",
        operation_id="stopTranscription",
        tags=["meetings"],
        responses=NOT_FOUND_OR_CONFLICT,
    )
    async def stop_transcription(meeting_id: m.DbId) -> m.Job:
        """Stop transcribing a recorded meeting, or take it out of the queue. The recording is kept, and
        retryMeeting starts the transcription again from its beginning. A meeting that was being
        transcribed again (transcribeAgain) keeps the transcript it had, and that job is gone. 409 when it
        is not being transcribed (see can_stop on its job)."""
        meeting_or_404(meeting_id)
        try:
            job = jobqueue.stop_transcription(conn(), meeting_id)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        return _job(job)

    @app.put(
        "/meetings/{meeting_id}/note", operation_id="saveNote", tags=["meetings"], responses=NOT_FOUND
    )
    async def save_note(meeting_id: m.DbId, body: m.NoteBody) -> m.NoteSaved:
        meeting_or_404(meeting_id)
        store.save_note(conn(), meeting_id, body.body_markdown)
        return m.NoteSaved(meeting_id=meeting_id, saved=True)

    # Notes from other people

    def other_note_or_404(meeting_id: int, note_id: int) -> models.OtherNote:
        meeting_or_404(meeting_id)
        try:
            return store.get_other_note(conn(), meeting_id, note_id)
        except KeyError:
            raise HTTPException(404, f"meeting {meeting_id} has no note {note_id}") from None

    @app.get(
        "/meetings/{meeting_id}/other-notes",
        operation_id="listOtherNotes",
        tags=["notes"],
        responses=NOT_FOUND,
    )
    async def list_other_notes(meeting_id: m.DbId) -> list[m.OtherNote]:
        """Notes added from other people, oldest first."""
        meeting_or_404(meeting_id)
        return [_other_note(n) for n in store.list_other_notes(conn(), meeting_id)]

    @app.post(
        "/meetings/{meeting_id}/other-notes",
        operation_id="addOtherNote",
        tags=["notes"],
        status_code=201,
        responses=NOT_FOUND_OR_CONFLICT,
    )
    async def add_other_note(meeting_id: m.DbId, body: m.OtherNoteCreate) -> m.OtherNote:
        """Adds someone else's notes from the meeting under their name. 409 when the meeting has
        the most added notes already."""
        meeting_or_404(meeting_id)
        db = conn()
        if store.count_other_notes(db, meeting_id) >= compare_text.MAX_OTHER_NOTES:
            raise HTTPException(409, f"a meeting holds at most {compare_text.MAX_OTHER_NOTES} added notes")
        note = store.add_other_note(db, meeting_id, body.author, body.body_markdown)
        log.info("meeting %d note %d added (%d chars)", meeting_id, note.id, len(note.body_markdown))
        return _other_note(note)

    @app.get(
        "/meetings/{meeting_id}/other-notes/{note_id}",
        operation_id="getOtherNote",
        tags=["notes"],
        responses=NOT_FOUND,
    )
    async def get_other_note(meeting_id: m.DbId, note_id: m.DbId) -> m.OtherNote:
        return _other_note(other_note_or_404(meeting_id, note_id))

    @app.patch(
        "/meetings/{meeting_id}/other-notes/{note_id}",
        operation_id="updateOtherNote",
        tags=["notes"],
        responses=NOT_FOUND,
    )
    async def update_other_note(meeting_id: m.DbId, note_id: m.DbId, body: m.OtherNotePatch) -> m.OtherNote:
        """Change the author or the text; fields left out stay."""
        other_note_or_404(meeting_id, note_id)
        note = store.update_other_note(conn(), meeting_id, note_id, **body.model_dump())
        return _other_note(note)

    @app.delete(
        "/meetings/{meeting_id}/other-notes/{note_id}",
        operation_id="deleteOtherNote",
        tags=["notes"],
        status_code=204,
        response_class=Response,
        responses=NOT_FOUND,
    )
    async def delete_other_note(meeting_id: m.DbId, note_id: m.DbId) -> Response:
        """Deletes the note. Comparisons made with it keep their text and its author's name."""
        other_note_or_404(meeting_id, note_id)
        store.delete_other_note(conn(), meeting_id, note_id)
        log.info("meeting %d note %d deleted", meeting_id, note_id)
        return Response(status_code=204)

    # Pictures in the notes

    @app.get(
        "/meetings/{meeting_id}/pictures",
        operation_id="listPictures",
        tags=["notes"],
        responses=NOT_FOUND,
    )
    async def list_pictures(meeting_id: m.DbId) -> list[m.Picture]:
        """The pictures in the meeting's notes, oldest first, without their data."""
        meeting_or_404(meeting_id)
        return [m.Picture.model_validate(asdict(p)) for p in store.list_note_pictures(conn(), meeting_id)]

    @app.post(
        "/meetings/{meeting_id}/pictures",
        operation_id="addPicture",
        tags=["notes"],
        status_code=201,
        responses=NOT_FOUND_OR_CONFLICT,
    )
    async def add_picture(meeting_id: m.DbId, body: m.PictureCreate) -> m.Picture:
        """Adds a picture to the meeting's notes. 409 when the meeting has the most pictures already;
        422 when the data is not a picture or is too large."""
        meeting_or_404(meeting_id)
        try:
            data = pictures.decode(body.data_base64)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        mime = pictures.kind_of(data)
        if mime is None:
            raise HTTPException(422, "only PNG, JPEG, GIF and WebP pictures can be added")
        db = conn()
        if store.count_note_pictures(db, meeting_id) >= pictures.MAX_PER_MEETING:
            raise HTTPException(409, f"a meeting holds at most {pictures.MAX_PER_MEETING} pictures")
        picture = store.add_note_picture(db, meeting_id, mime, data)
        log.info("meeting %d picture %d added (%d bytes)", meeting_id, picture.id, picture.size_bytes)
        return m.Picture.model_validate(asdict(picture))

    @app.get(
        "/meetings/{meeting_id}/pictures/{picture_id}",
        operation_id="getPicture",
        tags=["notes"],
        responses=NOT_FOUND,
    )
    async def get_picture(meeting_id: m.DbId, picture_id: m.DbId) -> m.PictureData:
        """One picture with its data as base64."""
        meeting_or_404(meeting_id)
        try:
            picture, data = store.get_note_picture(conn(), meeting_id, picture_id)
        except KeyError:
            raise HTTPException(404, f"meeting {meeting_id} has no picture {picture_id}") from None
        encoded = base64.b64encode(data).decode("ascii")
        return m.PictureData(id=picture.id, mime=picture.mime, data_base64=encoded)

    @app.delete(
        "/meetings/{meeting_id}/pictures/{picture_id}",
        operation_id="deletePicture",
        tags=["notes"],
        status_code=204,
        response_class=Response,
        responses=NOT_FOUND,
    )
    async def delete_picture(meeting_id: m.DbId, picture_id: m.DbId) -> Response:
        meeting_or_404(meeting_id)
        if not store.delete_note_picture(conn(), meeting_id, picture_id):
            raise HTTPException(404, f"meeting {meeting_id} has no picture {picture_id}")
        log.info("meeting %d picture %d deleted", meeting_id, picture_id)
        return Response(status_code=204)

    # Compare and combine

    def comparison_or_404(meeting_id: int, comparison_id: int) -> models.Comparison:
        meeting_or_404(meeting_id)
        try:
            return store.get_comparison(conn(), meeting_id, comparison_id)
        except KeyError:
            raise HTTPException(404, f"comparison {comparison_id} not found") from None

    @app.get(
        "/meetings/{meeting_id}/compare-info",
        operation_id="getCompareInfo",
        tags=["compare"],
        responses=NOT_FOUND,
    )
    async def compare_info(meeting_id: m.DbId, engine: m.EngineName | None = None) -> m.CompareInfo:
        """What a compare run would do: which engine, whether that sends the notes off this PC, and
        whether it can start now. Contacts nothing; GET /engines says whether an engine is set up."""
        meeting_or_404(meeting_id)
        db = conn()
        name = engine or store.get_meeting(db, meeting_id).engine
        others = store.list_other_notes(db, meeting_id)
        latest = store.latest_comparison(db, meeting_id)
        try:
            jobqueue.check_can_compare(db, meeting_id)
            jobqueue.check_notes_fit(db, meeting_id, partial(engine_status.input_limit, deps.settings, name))
            reason = None
        except ValueError as exc:
            reason = str(exc)
        where, host = engine_status.destination(deps.settings, name)
        return m.CompareInfo(
            engine=name,
            label=engine_status.ENGINE_LABELS[name],
            is_local=engine_status.is_local(deps.settings, name),
            model=engine_status.engine_model(deps.settings, name),
            destination=where,
            host=host,
            own_note=bool(store.get_note(db, meeting_id).strip()),
            other_notes=sum(1 for n in others if n.body_markdown.strip()),
            has_transcript=store.has_transcript(db, meeting_id),
            can_compare=reason is None,
            reason=reason,
            latest_edited=latest is not None and latest.edited,
        )

    @app.post(
        "/meetings/{meeting_id}/comparisons",
        operation_id="compareNotes",
        tags=["compare"],
        status_code=202,
        responses=NOT_FOUND_OR_CONFLICT,
    )
    async def compare_notes(meeting_id: m.DbId, body: m.CompareRequest | None = None) -> m.Job:
        """Queue a comparison of the meeting's notes (own and added), with its transcript as evidence
        when there is one. Adds a new version; earlier ones are kept. 409 while the meeting records or
        is processed, after a failed first processing, with fewer than two notes, or when the latest
        draft was edited and after_edit is not set."""
        meeting_or_404(meeting_id)
        body = body or m.CompareRequest()
        try:
            job = jobqueue.compare_notes(
                conn(), meeting_id, body.engine, after_edit=body.after_edit, settings=deps.settings
            )
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        log.info("meeting %d comparison queued as job %d", meeting_id, job.id)
        return _job(job)

    @app.get(
        "/meetings/{meeting_id}/comparisons",
        operation_id="listComparisons",
        tags=["compare"],
        responses=NOT_FOUND,
    )
    async def list_comparisons(meeting_id: m.DbId) -> list[m.ComparisonVersion]:
        """Every comparison version, newest first, without the texts."""
        meeting_or_404(meeting_id)
        db = conn()
        notes_hash = store.notes_fingerprint(db, meeting_id)
        return [
            m.ComparisonVersion.model_validate(_comparison_version(c, notes_hash))
            for c in store.list_comparisons(db, meeting_id)
        ]

    @app.get(
        "/meetings/{meeting_id}/comparison",
        operation_id="getLatestComparison",
        tags=["compare"],
        responses=NOT_FOUND,
    )
    async def latest_comparison(meeting_id: m.DbId) -> m.Comparison:
        meeting_or_404(meeting_id)
        comparison = store.latest_comparison(conn(), meeting_id)
        if comparison is None:
            raise HTTPException(404, f"meeting {meeting_id} has no comparison yet")
        return _comparison(conn(), comparison)

    @app.get(
        "/meetings/{meeting_id}/comparisons/{comparison_id}",
        operation_id="getComparison",
        tags=["compare"],
        responses=NOT_FOUND,
    )
    async def get_comparison(meeting_id: m.DbId, comparison_id: m.DbId) -> m.Comparison:
        return _comparison(conn(), comparison_or_404(meeting_id, comparison_id))

    @app.put(
        "/meetings/{meeting_id}/comparisons/{comparison_id}/draft",
        operation_id="saveCombinedDraft",
        tags=["compare"],
        responses=NOT_FOUND,
    )
    async def save_combined_draft(
        meeting_id: m.DbId, comparison_id: m.DbId, body: m.CombinedDraftBody
    ) -> m.CombinedDraftSaved:
        """Saves the combined draft of this version (for autosave). Any version can be saved; the
        latest one is the one exported and searched."""
        comparison_or_404(meeting_id, comparison_id)
        saved = store.save_combined_draft(conn(), meeting_id, comparison_id, body.body_markdown)
        return m.CombinedDraftSaved(comparison_id=comparison_id, saved=True, edited=saved.edited)

    # Choices per disagreement

    def latest_for_choices(meeting_id: int, comparison_id: int) -> models.Comparison:
        found = comparison_or_404(meeting_id, comparison_id)
        latest = store.latest_comparison(conn(), meeting_id)
        if latest is None or latest.id != found.id:
            raise HTTPException(409, "only the latest comparison's choices can be changed")
        return found

    @app.put(
        "/meetings/{meeting_id}/comparisons/{comparison_id}/choices/{index}",
        operation_id="setComparisonChoice",
        tags=["compare"],
        responses=NOT_FOUND_OR_CONFLICT,
    )
    async def set_choice(
        meeting_id: m.DbId, comparison_id: m.DbId, index: m.Position, body: m.ChoiceBody
    ) -> m.Comparison:
        """Chooses one claim of a disagreement, keeping both, or keeping several of three or more open
        while the rest are left out. 404 when the comparison has no such disagreement, 422 when a
        claim is not one of its claims, 409 for an earlier version."""
        found = latest_for_choices(meeting_id, comparison_id)
        disagreements = json.loads(found.result_json)["disagreements"]
        if index >= len(disagreements):
            raise HTTPException(404, f"comparison {comparison_id} has no disagreement {index}")
        claims = len(disagreements[index]["claims"])
        if body.kind == "claim" and (body.claim is None or body.claim >= claims):
            raise HTTPException(422, f"disagreement {index} has claims 0 to {claims - 1}")
        if body.kind != "claim" and body.claim is not None:
            raise HTTPException(422, "only choosing one claim takes a claim")
        if (body.kind == "several") != (body.claims is not None):
            raise HTTPException(422, "claims goes with keeping several, and only with that")
        choice: compare_text.Choice = body.claim if body.kind == "claim" else None
        if body.claims is not None:
            picked = tuple(sorted(set(body.claims)))
            if len(picked) != len(body.claims) or not 2 <= len(picked) < claims or picked[-1] >= claims:
                raise HTTPException(
                    422, f"keeping several takes two or more of claims 0 to {claims - 1}, not all of them"
                )
            choice = picked
        store.set_choices(conn(), comparison_id, {index: choice})
        log.info("meeting %d comparison %d: choice %d set (%s)", meeting_id, comparison_id, index, body.kind)
        return _comparison(conn(), found)

    @app.post(
        "/meetings/{meeting_id}/comparisons/{comparison_id}/choices/accept-suggestions",
        operation_id="acceptComparisonSuggestions",
        tags=["compare"],
        responses=NOT_FOUND_OR_CONFLICT,
    )
    async def accept_suggestions(meeting_id: m.DbId, comparison_id: m.DbId) -> m.Comparison:
        """Chooses the suggested claim of every disagreement that has one and no choice yet. A choice
        already made, "keep both" included, is never changed."""
        found = latest_for_choices(meeting_id, comparison_id)
        db = conn()
        db.execute("BEGIN IMMEDIATE")
        try:
            chosen = store.comparison_choices(db, comparison_id)
            accepted = {
                i: claim
                for i, claim in enumerate(store.comparison_suggestions(db, found))
                if claim is not None and i not in chosen
            }
            store.set_choices(db, comparison_id, accepted)
            db.execute("COMMIT")
        except BaseException:
            rollback(db)
            raise
        log.info("meeting %d comparison %d: %d accepted", meeting_id, comparison_id, len(accepted))
        return _comparison(db, found)

    @app.delete(
        "/meetings/{meeting_id}/comparisons/{comparison_id}/choices",
        operation_id="clearComparisonChoices",
        tags=["compare"],
        responses=NOT_FOUND_OR_CONFLICT,
    )
    async def clear_choices(meeting_id: m.DbId, comparison_id: m.DbId) -> m.Comparison:
        """Removes every choice of this comparison. The combined notes stay as they are."""
        found = latest_for_choices(meeting_id, comparison_id)
        cleared = store.clear_choices(conn(), comparison_id)
        log.info("meeting %d comparison %d: %d choices cleared", meeting_id, comparison_id, cleared)
        return _comparison(conn(), found)

    @app.post(
        "/meetings/{meeting_id}/comparisons/{comparison_id}/apply-choices",
        operation_id="applyComparisonChoices",
        tags=["compare"],
        status_code=202,
        responses=NOT_FOUND_OR_CONFLICT,
    )
    async def apply_choices(
        meeting_id: m.DbId, comparison_id: m.DbId, body: m.ApplyChoicesRequest | None = None
    ) -> m.Job:
        """Queue a compare job that writes this (the latest) combined draft again with the choices, as
        a new version: a chosen claim replaces its "(to confirm: ...)" wording, and nothing else
        changes. The notes are sent to the engine again, as for a comparison. 409 with the reason
        (Comparison.apply_choices_reason) when it cannot start, or when the draft does not fit."""
        found = comparison_or_404(meeting_id, comparison_id)
        body = body or m.ApplyChoicesRequest()
        db = conn()
        name = body.engine or store.get_meeting(db, meeting_id).engine
        try:
            limit = partial(engine_status.input_limit, deps.settings, name)
            _, template = store.get_template(db, "resolve")
            compare_text.build_choices_request(template, found.body_markdown, [], limit)
            job = jobqueue.apply_choices(db, meeting_id, found, body.engine, settings=deps.settings)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        log.info("meeting %d comparison %d choices queued as job %d", meeting_id, comparison_id, job.id)
        return _job(job)

    # Questions

    def question_or_404(meeting_id: int, question_id: int) -> models.Question:
        meeting_or_404(meeting_id)
        try:
            return store.get_question(conn(), meeting_id, question_id)
        except KeyError:
            raise HTTPException(404, f"meeting {meeting_id} has no question {question_id}") from None

    @app.get(
        "/meetings/{meeting_id}/questions",
        operation_id="listQuestions",
        tags=["ask"],
        responses=NOT_FOUND,
    )
    async def list_questions(meeting_id: m.DbId) -> m.QuestionThread:
        """The meeting's questions with their answers, oldest first, and whether a question can be asked
        now and where it would be sent. Contacts nothing."""
        meeting = meeting_or_404(meeting_id)
        db = conn()
        try:
            jobqueue.check_can_ask(db, meeting_id)
            reason = None
        except ValueError as exc:
            reason = str(exc)
        name = meeting.engine
        where, host = engine_status.destination(deps.settings, name)
        return m.QuestionThread(
            meeting_id=meeting_id,
            questions=_questions(db, meeting_id, store.list_questions(db, meeting_id)),
            can_ask=reason is None,
            reason=reason,
            has_transcript=store.has_transcript(db, meeting_id),
            own_note=bool(store.get_note(db, meeting_id).strip()),
            has_summary=store.latest_summary(db, meeting_id) is not None,
            engine=name,
            label=engine_status.ENGINE_LABELS[name],
            is_local=engine_status.is_local(deps.settings, name),
            destination=where,
            host=host,
        )

    @app.post(
        "/meetings/{meeting_id}/questions",
        operation_id="askQuestion",
        tags=["ask"],
        status_code=202,
        responses=NOT_FOUND_OR_CONFLICT,
    )
    async def ask_question(meeting_id: m.DbId, body: m.QuestionCreate) -> m.QuestionQueued:
        """Queue a question about this meeting only. The answer uses its transcript, the owner's note,
        the latest summary and the earlier answers. 409 while the meeting records, is processed or
        answers another question, before its first processing is done, and when it has no transcript
        and no notes."""
        meeting_or_404(meeting_id)
        db = conn()
        try:
            question, job = jobqueue.ask_question(
                db, meeting_id, body.question, body.engine, settings=deps.settings
            )
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        log.info("meeting %d question %d queued as job %d", meeting_id, question.id, job.id)
        return m.QuestionQueued(question=_questions(db, meeting_id, [question])[0], job=_job(job))

    @app.post(
        "/meetings/{meeting_id}/questions/{question_id}/retry",
        operation_id="retryQuestion",
        tags=["ask"],
        status_code=202,
        responses=NOT_FOUND_OR_CONFLICT,
    )
    async def retry_question(meeting_id: m.DbId, question_id: m.DbId) -> m.QuestionQueued:
        """Ask a failed question again, with the engine it was asked with. 409 when it did not fail or
        the meeting cannot be asked about now."""
        question_or_404(meeting_id, question_id)
        db = conn()
        try:
            question, job = jobqueue.retry_question(db, meeting_id, question_id, settings=deps.settings)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        log.info("meeting %d question %d queued again as job %d", meeting_id, question_id, job.id)
        return m.QuestionQueued(question=_questions(db, meeting_id, [question])[0], job=_job(job))

    @app.delete(
        "/meetings/{meeting_id}/questions/{question_id}",
        operation_id="deleteQuestion",
        tags=["ask"],
        status_code=204,
        response_class=Response,
        responses=NOT_FOUND_OR_CONFLICT,
    )
    async def delete_question(meeting_id: m.DbId, question_id: m.DbId) -> Response:
        """Deletes the question and its answer; one still waiting leaves the queue. 409 while it is being
        answered."""
        question_or_404(meeting_id, question_id)
        try:
            jobqueue.delete_question(conn(), meeting_id, question_id)
        except KeyError:
            raise HTTPException(404, f"meeting {meeting_id} has no question {question_id}") from None
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        log.info("meeting %d question %d deleted", meeting_id, question_id)
        return Response(status_code=204)

    # Action items

    def action_item_or_404(meeting_id: int, item_id: int) -> models.ActionItem:
        meeting_or_404(meeting_id)
        try:
            return store.get_action_item(conn(), meeting_id, item_id)
        except KeyError:
            raise HTTPException(404, f"meeting {meeting_id} has no action item {item_id}") from None

    @app.get("/action-items", operation_id="listActionItems", tags=["action items"])
    async def list_action_items(
        space: m.SpaceName | None = None,
        state: models.ActionItemState = "all",
        owner: Annotated[
            str | None, Query(max_length=action_items.MAX_FIELD_CHARS, description="The whole name, any case")
        ] = None,
        due_from: Annotated[
            date | None, Query(description="Inclusive; items without a due date are left out")
        ] = None,
        due_to: Annotated[
            date | None, Query(description="Exclusive; items without a due date are left out")
        ] = None,
        meeting_id: m.DbId | None = None,
        include_archived: Annotated[
            bool,
            Query(description="Also open items of archived meetings; they are left out unless meeting_id"
                  " is given"),
        ] = False,
    ) -> list[m.ActionItem]:
        """Action items across meetings with their meeting's title, start and space: open ones first by
        due date (none last), then done ones, latest ticked first."""
        found = store.list_action_items(
            conn(),
            space=space,
            state=state,
            owner=owner,
            due_from=due_from.isoformat() if due_from else None,
            due_before=due_to.isoformat() if due_to else None,
            meeting_id=meeting_id,
            include_archived=include_archived or meeting_id is not None,
        )
        return [_action_item(i) for i in found]

    @app.get("/people", operation_id="listPeople", tags=["action items"])
    async def list_people() -> list[m.KnownPerson]:
        """Everyone named as a participant of a meeting, to pick an owner from: those of the latest
        meeting first. Voices without a name are left out."""
        return [m.KnownPerson(**asdict(p)) for p in store.list_people(conn())]

    @app.post(
        "/meetings/{meeting_id}/action-items",
        operation_id="addActionItem",
        tags=["action items"],
        status_code=201,
        responses=NOT_FOUND,
    )
    async def add_action_item(meeting_id: m.DbId, body: m.ActionItemCreate) -> m.ActionItem:
        """An item written by hand; a new summary never changes or removes it."""
        meeting_or_404(meeting_id)
        item = store.add_action_item(
            conn(), meeting_id, task=body.task, owner=body.owner, due_text=body.due_text
        )
        log.info("meeting %d action item %d added", meeting_id, item.id)
        return _action_item(item)

    @app.patch(
        "/meetings/{meeting_id}/action-items/{item_id}",
        operation_id="updateActionItem",
        tags=["action items"],
        responses=NOT_FOUND,
    )
    async def update_action_item(
        meeting_id: m.DbId, item_id: m.DbId, body: m.ActionItemPatch
    ) -> m.ActionItem:
        """Tick or untick, or change task, owner or due; fields left out stay. Changing a text marks the
        item edited, so a new summary leaves it alone."""
        action_item_or_404(meeting_id, item_id)
        item = store.update_action_item(conn(), meeting_id, item_id, **body.model_dump())
        return _action_item(item)

    @app.delete(
        "/meetings/{meeting_id}/action-items/{item_id}",
        operation_id="deleteActionItem",
        tags=["action items"],
        status_code=204,
        response_class=Response,
        responses=NOT_FOUND,
    )
    async def delete_action_item(meeting_id: m.DbId, item_id: m.DbId) -> Response:
        """Deletes the item. It stays away while other lines of the summary are edited. A new summary
        that has it again brings it back, not ticked."""
        action_item_or_404(meeting_id, item_id)
        store.delete_action_item(conn(), meeting_id, item_id)
        log.info("meeting %d action item %d deleted", meeting_id, item_id)
        return Response(status_code=204)

    # Search

    # POST, so the words searched for stay out of URLs and the access log.
    @app.post("/search", operation_id="searchMeetings", tags=["search"], responses={503: _PROBLEM})
    def search(body: m.SearchRequest) -> m.SearchResults:
        """Meetings whose transcript, latest summary or note has every word, or whose title, series and
        tags have them all together, newest first, with the same filters as listMeetings."""
        phrases = search_text.parse_query(body.q)
        if not phrases:
            return m.SearchResults(terms=[], meetings=[], total=0, next_offset=None)
        # Sync, with a connection of its own: with many meetings it takes long enough to hold up others.
        try:
            with closing(deps.connect()) as db:
                # All its reads see the same data, also when a meeting is deleted or renamed meanwhile.
                db.execute("BEGIN")
                names_of = store.names_to_search(db)
                page = store.search(
                    db,
                    phrases,
                    named=[i for i, names in names_of.items() if search_text.names_match(names, phrases)],
                    space=body.space,
                    tag_id=body.tag_id,
                    status=body.status,
                    started_from=iso(body.started_from) if body.started_from else None,
                    started_before=iso(body.started_before) if body.started_before else None,
                    archived=body.archived or "hide",
                    limit=body.limit,
                    offset=body.offset,
                    hits_per_meeting=HITS_PER_MEETING,
                )
                listed = _meetings(db, [meeting for meeting, _, _ in page.meetings])
                names = [store.speaker_names(db, meeting.id) for meeting in listed]
        except sqlite3.OperationalError as exc:
            # Not expected: the expression is built from words only. Never log the query.
            log.warning("search failed: %s", type(exc).__name__)
            raise HTTPException(503, "the search could not be run") from None
        end = body.offset + len(listed)
        return m.SearchResults(
            terms=search_text.terms(phrases),
            meetings=[
                m.SearchMeeting(meeting=out, hits=[_hit(h, phrases, who) for h in hits], hit_count=count)
                for out, who, (_, count, hits) in zip(listed, names, page.meetings, strict=True)
            ],
            total=page.total,
            next_offset=end if end < page.total else None,
        )

    # Tags on a meeting

    @app.put(
        "/meetings/{meeting_id}/tags/{tag_id}",
        operation_id="addMeetingTag",
        tags=["tags"],
        responses=NOT_FOUND,
    )
    async def add_meeting_tag(meeting_id: m.DbId, tag_id: m.DbId) -> list[m.Tag]:
        """Adds the tag to the meeting (no change when it has it). Returns the meeting's tags."""
        meeting_or_404(meeting_id)
        tag_or_404(tag_id)
        store.add_meeting_tag(conn(), meeting_id, tag_id)
        return meeting_tags(meeting_id)

    @app.delete(
        "/meetings/{meeting_id}/tags/{tag_id}",
        operation_id="removeMeetingTag",
        tags=["tags"],
        responses=NOT_FOUND,
    )
    async def remove_meeting_tag(meeting_id: m.DbId, tag_id: m.DbId) -> list[m.Tag]:
        """Removes the tag from the meeting (no change when it lacks it). Returns the meeting's tags."""
        meeting_or_404(meeting_id)
        tag_or_404(tag_id)
        store.remove_meeting_tag(conn(), meeting_id, tag_id)
        return meeting_tags(meeting_id)

    # Summaries

    @app.get(
        "/meetings/{meeting_id}/summary",
        operation_id="getLatestSummary",
        tags=["summaries"],
        responses=NOT_FOUND,
    )
    async def latest_summary(meeting_id: m.DbId) -> m.Summary:
        meeting_or_404(meeting_id)
        summary = store.latest_summary(conn(), meeting_id)
        if summary is None:
            raise HTTPException(404, f"meeting {meeting_id} has no summary yet")
        return _summary(conn(), summary)

    @app.put(
        "/meetings/{meeting_id}/summary",
        operation_id="editSummary",
        tags=["summaries"],
        responses=NOT_FOUND_OR_CONFLICT,
    )
    async def edit_summary(meeting_id: m.DbId, body: m.SummaryEdit) -> m.Summary:
        """Save the summary as edited by hand (for autosave). The first edit of a version an engine
        wrote makes a new version, so that one is kept; further edits change the edited version. Its
        action items are taken as for any new version, but a deleted one stays away while its line is
        not changed. 409 when a newer version came since the edit began."""
        meeting_or_404(meeting_id)
        latest = store.latest_summary(conn(), meeting_id)
        if latest is None:
            raise HTTPException(404, f"meeting {meeting_id} has no summary yet")
        if latest.id != body.base_id:
            raise HTTPException(409, "the summary has a newer version; open it and edit that one")
        if latest.engine == store.EDITED_ENGINE:
            return _summary(conn(), store.rewrite_summary(conn(), latest, body.body_markdown))
        summary = store.add_summary(
            conn(),
            meeting_id,
            engine=store.EDITED_ENGINE,
            model="",
            template_id=None,
            body_markdown=body.body_markdown,
            engine_display_name="Edited by hand",
        )
        log.info("meeting %d summary edited by hand as version %d", meeting_id, summary.id)
        return _summary(conn(), summary)

    @app.get(
        "/meetings/{meeting_id}/summaries",
        operation_id="listSummaries",
        tags=["summaries"],
        responses=NOT_FOUND,
    )
    async def list_summaries(meeting_id: m.DbId) -> list[m.SummaryVersion]:
        """Every summary version, newest first, without the text."""
        meeting_or_404(meeting_id)
        return [m.SummaryVersion.model_validate(asdict(s)) for s in store.list_summaries(conn(), meeting_id)]

    @app.get(
        "/meetings/{meeting_id}/summaries/{summary_id}",
        operation_id="getSummary",
        tags=["summaries"],
        responses=NOT_FOUND,
    )
    async def get_summary(meeting_id: m.DbId, summary_id: m.DbId) -> m.Summary:
        meeting_or_404(meeting_id)
        try:
            summary = store.get_summary(conn(), meeting_id, summary_id)
        except KeyError:
            raise HTTPException(404, f"summary {summary_id} not found") from None
        return _summary(conn(), summary)

    @app.post(
        "/meetings/{meeting_id}/summaries",
        operation_id="redoSummary",
        tags=["summaries"],
        status_code=202,
        responses=NOT_FOUND_OR_CONFLICT,
    )
    async def redo_summary(meeting_id: m.DbId, body: m.RedoSummary | None = None) -> m.Job:
        """Queue a new summary (with the current notes and template); earlier versions are kept."""
        meeting_or_404(meeting_id)
        engine = body.engine if body else None
        type_id = body.type_id if body else None
        check_type(conn(), type_id)
        try:
            job = jobqueue.redo_summary(conn(), meeting_id, engine, type_id=type_id, settings=deps.settings)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        log.info("meeting %d summary redo queued as job %d", meeting_id, job.id)
        return _job(job)

    @app.get(
        "/meetings/{meeting_id}/usage",
        operation_id="getMeetingUsage",
        tags=["summaries"],
        responses=NOT_FOUND,
    )
    async def meeting_usage(meeting_id: m.DbId) -> m.MeetingUsage:
        """The tokens and the cost of what engines wrote for this meeting."""
        meeting_or_404(meeting_id)
        versions = usage.summary_totals(conn(), meeting_id)
        return m.MeetingUsage(
            total=m.UsageTotals.model_validate(asdict(usage.meeting_totals(conn(), meeting_id))),
            summaries=[m.SummaryUsage(summary_id=i, **asdict(t)) for i, t in versions.items()],
            prices_checked=PRICES_CHECKED,
        )

    @app.get("/usage", operation_id="getUsage", tags=["summaries"])
    async def get_usage(
        since: Annotated[AwareDatetime | None, Query(description="Inclusive, with a UTC offset")] = None,
        until: Annotated[AwareDatetime | None, Query(description="Exclusive, with a UTC offset")] = None,
    ) -> m.Usage:
        """The tokens and the cost of everything engines wrote in a period, deleted meetings included."""
        return m.Usage(
            total=m.UsageTotals.model_validate(asdict(usage.totals(conn(), since, until))),
            models=[m.ModelUsage.model_validate(asdict(t)) for t in usage.by_model(conn(), since, until)],
            purposes=[
                m.PurposeUsage.model_validate(asdict(t)) for t in usage.by_purpose(conn(), since, until)
            ],
            first_at=usage.first_kept(conn()),
            prices_checked=PRICES_CHECKED,
        )

    # Transcript and speakers

    @app.get(
        "/meetings/{meeting_id}/transcript",
        operation_id="getTranscript",
        tags=["transcript"],
        responses=NOT_FOUND,
    )
    async def transcript(meeting_id: m.DbId) -> m.Transcript:
        meeting_or_404(meeting_id)
        # First, so that a line written meanwhile is asked for again.
        revision = store.revision(conn())
        segments = store.get_segments(conn(), meeting_id)
        return m.Transcript(
            revision=revision,
            segments=[m.Segment.model_validate(asdict(s)) for s in segments],
            text=format_transcript(segments),
            speakers=_speakers(conn(), meeting_id),
        )

    @app.get(
        "/meetings/{meeting_id}/speakers",
        operation_id="listSpeakers",
        tags=["transcript"],
        responses=NOT_FOUND,
    )
    async def list_speakers(meeting_id: m.DbId) -> list[m.Speaker]:
        meeting_or_404(meeting_id)
        return _speakers(conn(), meeting_id)

    @app.get(
        "/meetings/{meeting_id}/transcript-languages",
        operation_id="listTranscriptLanguages",
        tags=["transcript"],
        responses=NOT_FOUND,
    )
    async def transcript_languages(meeting_id: m.DbId) -> list[m.TranscriptLanguage]:
        """The languages a meeting can be transcribed in, by name."""
        meeting_or_404(meeting_id)
        usual = store.known_languages(conn(), meeting_id)
        return [
            m.TranscriptLanguage(code=code, name=name, usual=code in usual)
            for code, name in sorted(transcribed_languages().items(), key=lambda item: item[1])
        ]

    @app.get(
        "/meetings/{meeting_id}/sound-in-backups",
        operation_id="findSoundInBackups",
        tags=["transcript"],
        responses=NOT_FOUND,
    )
    async def sound_in_backups(
        meeting_id: m.DbId, folder: Annotated[m.BackupFolder, Query()] = ""
    ) -> m.SoundInBackups:
        """Whether a backup still has the audio of this meeting, for transcribeAgain once the meeting's own
        is deleted. An empty folder is the chosen backup folder."""
        meeting = meeting_or_404(meeting_id)
        looked_in = folder or deps.settings.backup_dir

        def look() -> tuple[str | None, list[SoundCopy]]:
            path = Path(looked_in)
            if not path.is_dir():
                return restore_api.FOLDER_MISSING, []
            copies = find_sound(path, meeting)
            newer = not copies and any(item.problem for item in restore.full_backups(path))
            return NEWER_BACKUP if newer else None, copies

        # In a thread: the folder can be on a slow drive.
        problem, copies = await run_in_threadpool(look) if looked_in else (None, [])
        newest = m.SoundInBackup(created_at=copies[0].made_at, bytes=copies[0].size) if copies else None
        return m.SoundInBackups(folder=looked_in, folder_problem=problem, found=newest)

    @app.post(
        "/meetings/{meeting_id}/transcribe-again",
        operation_id="transcribeAgain",
        tags=["transcript"],
        status_code=202,
        responses=NOT_FOUND_OR_CONFLICT,
    )
    async def transcribe_again(meeting_id: m.DbId, body: m.TranscribeAgain) -> m.Job:
        """Queue a new transcription of a processed meeting in the language the person chose, with new
        speaker labels and a new summary. The transcript there now stays until the new one is whole, and
        earlier summaries stay as versions. 409 once the audio is deleted, unless a backup in
        backup_folder still has it."""
        meeting = meeting_or_404(meeting_id)
        backups = Path(body.backup_folder) if body.backup_folder else None
        if backups and not has_sound(meeting) and not await run_in_threadpool(find_sound, backups, meeting):
            raise HTTPException(409, "No backup in that folder has the recording of this meeting.")
        try:
            job = jobqueue.transcribe_again(
                conn(), meeting_id, body.language, sound_from=backups, settings=deps.settings
            )
        except KeyError:
            raise HTTPException(404, f"meeting {meeting_id} not found") from None  # deleted meanwhile
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        log.info("meeting %d queued to be transcribed again as job %d", meeting_id, job.id)
        return _job(job)

    @app.post(
        "/meetings/{meeting_id}/speaker-labels",
        operation_id="addSpeakerLabels",
        tags=["transcript"],
        status_code=202,
        responses=NOT_FOUND_OR_CONFLICT,
    )
    async def add_speaker_labels(meeting_id: m.DbId, body: m.AddSpeakerLabels | None = None) -> m.Job:
        """Queue speaker labels for a processed meeting whose audio is still kept (409 once it is
        deleted). Renames stay with the same voice; the summary is redone only with with_summary."""
        meeting_or_404(meeting_id)
        with_summary = body.with_summary if body else False
        try:
            job = jobqueue.add_speaker_labels(
                conn(),
                meeting_id,
                with_summary=with_summary,
                max_minutes=deps.settings.speaker_labels_max_minutes,
                settings=deps.settings,
                other_voices=body.other_voices if body else None,
                room_voices=body.room_voices if body else None,
            )
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        log.info("meeting %d speaker labels queued as job %d", meeting_id, job.id)
        return _job(job)

    @app.delete(
        "/meetings/{meeting_id}/speaker-labels",
        operation_id="removeSpeakerLabels",
        tags=["transcript"],
        responses=NOT_FOUND_OR_CONFLICT,
    )
    async def remove_speaker_labels(meeting_id: m.DbId) -> m.Meeting:
        """Put the call's lines back under "others" and the microphone's under "me", and turn labelling
        off for the meeting.
        Renames of the removed speakers are lost; the summary is not changed."""
        meeting_or_404(meeting_id)
        try:
            changed = jobqueue.remove_speaker_labels(conn(), meeting_id)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        log.info("meeting %d speaker labels removed from %d lines", meeting_id, changed)
        return one_meeting(meeting_id)

    @app.post(
        "/meetings/{meeting_id}/speakers",
        operation_id="addSpeaker",
        tags=["transcript"],
        status_code=201,
        responses=NOT_FOUND_OR_CONFLICT,
    )
    async def add_speaker(meeting_id: m.DbId, body: m.SpeakerAdd) -> list[m.Speaker]:
        """Adds someone who was in the meeting without lines of their own in the transcript. 409 when
        the meeting already has someone of that name."""
        meeting_or_404(meeting_id)
        try:
            store.add_speaker(conn(), meeting_id, body.name)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        return _speakers(conn(), meeting_id)

    @app.put(
        "/meetings/{meeting_id}/speakers/{label}",
        operation_id="renameSpeaker",
        tags=["transcript"],
        responses=NOT_FOUND_OR_CONFLICT,
    )
    async def rename_speaker(meeting_id: m.DbId, label: str, body: m.SpeakerRename) -> m.Speaker:
        """Sets the display name shown for a speaker label in this meeting; null resets it. A name
        another speaker of the meeting has makes the two one, and that one is returned; 409 when
        that speaker is "others", or while the meeting is being processed. A label from the meeting's
        mentioned_labels takes the name of someone in the meeting (409 for any other name) and is
        shown as that one from then on."""
        meeting_or_404(meeting_id)
        latest = store.latest_job(conn(), meeting_id)
        busy = latest is not None and latest.state in ("queued", "running")
        try:
            speaker = store.rename_speaker(conn(), meeting_id, label, body.display_name, busy=busy)
        except KeyError:
            raise HTTPException(404, f"meeting {meeting_id} has no such speaker") from None
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        store.forget_invited_when_named(conn(), meeting_id)
        return m.Speaker.model_validate(asdict(speaker))

    @app.post(
        "/meetings/{meeting_id}/speakers/{label}/own",
        operation_id="setOwnSpeaker",
        tags=["transcript"],
        responses=NOT_FOUND_OR_CONFLICT,
    )
    async def set_own_speaker(meeting_id: m.DbId, label: str) -> list[m.Speaker]:
        """Says that a voice from the person's microphone is the person: its lines become theirs. The
        summary is not changed. 409 for a voice that is not on the microphone, or while the meeting is
        being processed."""
        meeting_or_404(meeting_id)
        latest = store.latest_job(conn(), meeting_id)
        if latest is not None and latest.state in ("queued", "running"):
            raise HTTPException(409, f"meeting {meeting_id} is being processed; try again when it is done")
        try:
            store.set_own_speaker(conn(), meeting_id, label)
        except KeyError:
            raise HTTPException(404, f"meeting {meeting_id} has no such speaker") from None
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        store.forget_invited_when_named(conn(), meeting_id)
        log.info("meeting %d: a voice is the user's now", meeting_id)
        return _speakers(conn(), meeting_id)

    @app.delete(
        "/meetings/{meeting_id}/own-speaker",
        operation_id="clearOwnSpeaker",
        tags=["transcript"],
        responses=NOT_FOUND_OR_CONFLICT,
    )
    async def clear_own_speaker(meeting_id: m.DbId) -> list[m.Speaker]:
        """Says that the lines shown as the person's are someone else's: they go to a new speaker, and the
        person has none until a voice is said to be them. The summary is not changed. 409 when they have
        no lines from the microphone, or while the meeting is being processed."""
        meeting_or_404(meeting_id)
        latest = store.latest_job(conn(), meeting_id)
        if latest is not None and latest.state in ("queued", "running"):
            raise HTTPException(409, f"meeting {meeting_id} is being processed; try again when it is done")
        try:
            store.clear_own_speaker(conn(), meeting_id)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        log.info("meeting %d: the user's lines are someone else's now", meeting_id)
        return _speakers(conn(), meeting_id)

    @app.get(
        "/meetings/{meeting_id}/speakers/{label}/clip",
        operation_id="getSpeakerClip",
        tags=["transcript"],
        responses=NOT_FOUND_OR_CONFLICT,
    )
    async def get_speaker_clip(meeting_id: m.DbId, label: str) -> m.SpeakerClip:
        """A few seconds from the speaker's longest line, to hear who it is before naming them. 409
        for someone without lines, once the audio is deleted, or while a recording runs (the clip
        would be recorded with the computer audio)."""
        meeting_or_404(meeting_id)
        if state.session is not None:
            raise HTTPException(409, "a recording is running; play the clip when it has stopped")
        try:
            wav = clips.speaker_clip(conn(), meeting_id, label)
        except KeyError:
            raise HTTPException(404, f"meeting {meeting_id} has no such speaker") from None
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        return m.SpeakerClip(wav_base64=base64.b64encode(wav).decode("ascii"))

    @app.delete(
        "/meetings/{meeting_id}/speakers/{label}",
        operation_id="removeSpeaker",
        tags=["transcript"],
        responses=NOT_FOUND_OR_CONFLICT,
    )
    async def remove_speaker(meeting_id: m.DbId, label: str) -> list[m.Speaker]:
        """Puts one speaker's lines back under "others" and forgets the speaker and its name; the
        summary is not changed. 409 for the user's own speaker, "others", or while the meeting is
        being processed."""
        meeting_or_404(meeting_id)
        latest = store.latest_job(conn(), meeting_id)
        if latest is not None and latest.state in ("queued", "running"):
            raise HTTPException(409, f"meeting {meeting_id} is being processed; try again when it is done")
        try:
            changed = store.remove_speaker(conn(), meeting_id, label)
        except KeyError:
            raise HTTPException(404, f"meeting {meeting_id} has no such speaker") from None
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        store.forget_invited_when_named(conn(), meeting_id)
        log.info("meeting %d: a speaker removed from %d lines", meeting_id, changed)
        return _speakers(conn(), meeting_id)

    # Decision log

    def series_or_404(series_id: int) -> decisions.Series:
        try:
            return decisions.get_series(conn(), series_id)
        except KeyError:
            raise HTTPException(404, f"series {series_id} not found") from None

    def meeting_decisions(meeting_id: int) -> m.MeetingDecisions:
        return m.MeetingDecisions.model_validate(asdict(decisions.meeting_decisions(conn(), meeting_id)))

    @app.get("/series", operation_id="listSeries", tags=["decisions"])
    async def list_series() -> list[m.Series]:
        """Meeting series by name, with how many meetings and decisions each has."""
        return [m.Series.model_validate(asdict(s)) for s in decisions.list_series(conn())]

    @app.post(
        "/series",
        operation_id="createSeries",
        tags=["decisions"],
        status_code=201,
        responses=NOT_FOUND_OR_CONFLICT,
    )
    async def create_series(body: m.SeriesCreate) -> m.Series:
        check_type(conn(), body.type_id)
        try:
            return m.Series.model_validate(asdict(decisions.create_series(conn(), body.name, body.type_id)))
        except decisions.DecisionError as exc:
            raise HTTPException(409, str(exc)) from None

    @app.patch(
        "/series/{series_id}",
        operation_id="renameSeries",
        tags=["decisions"],
        responses=NOT_FOUND_OR_CONFLICT,
    )
    async def rename_series(series_id: m.DbId, body: m.SeriesBody) -> m.Series:
        series_or_404(series_id)
        try:
            return m.Series.model_validate(asdict(decisions.rename_series(conn(), series_id, body.name)))
        except decisions.DecisionError as exc:
            raise HTTPException(409, str(exc)) from None

    @app.delete(
        "/series/{series_id}",
        operation_id="deleteSeries",
        tags=["decisions"],
        status_code=204,
        responses=NOT_FOUND_OR_CONFLICT,
    )
    async def delete_series(
        series_id: m.DbId,
        with_decisions: Annotated[bool, Query(description="Delete its decision log too")] = False,
    ) -> None:
        """Its meetings stay, without a series. 409 when the series has decisions in its log, unless
        with_decisions is set."""
        series_or_404(series_id)
        try:
            decisions.delete_series(conn(), series_id, with_decisions=with_decisions)
        except decisions.DecisionError as exc:
            raise HTTPException(409, str(exc)) from None

    @app.get(
        "/series/{series_id}/decisions",
        operation_id="listSeriesDecisions",
        tags=["decisions"],
        responses=NOT_FOUND,
    )
    async def list_series_decisions(series_id: m.DbId) -> list[m.Decision]:
        """The log of a series: every decision by number, each with its versions newest first."""
        series_or_404(series_id)
        return [m.Decision.model_validate(asdict(d)) for d in decisions.series_decisions(conn(), series_id)]

    @app.get(
        "/series/{series_id}/export",
        operation_id="decisionLogText",
        tags=["decisions"],
        responses=NOT_FOUND,
    )
    async def decision_log_text(series_id: m.DbId, show_people: bool = False) -> m.DecisionLogText:
        """The log as Markdown, for printing: what stands now, then each meeting's decisions."""
        series_or_404(series_id)
        return m.DecisionLogText(
            text=exporter.decision_log_text(conn(), series_id, show_people=show_people)
        )

    @app.post(
        "/series/{series_id}/export",
        operation_id="exportDecisionLog",
        tags=["decisions"],
        responses=EXPORT_PROBLEMS,
    )
    async def export_decision_log(series_id: m.DbId, body: m.DecisionLogExport) -> m.DecisionLogExported:
        """Writes the log as a Markdown or Word file in the export folder, for people without the app.
        409 when a file the app did not write, or one changed since, has the name."""
        series_or_404(series_id)
        try:
            path = exporter.export_decision_log(
                conn(),
                deps.settings,
                series_id,
                word=body.format == "word",
                show_people=body.show_people,
                chosen=Path(body.folder) if body.folder else None,
            )
        except exporter.ExportError as exc:
            raise export_problem(exc) from None
        return m.DecisionLogExported(path=str(path))

    @app.post(
        "/series/{series_id}/decisions",
        operation_id="recordDecisionByHand",
        tags=["decisions"],
        status_code=201,
        responses=NOT_FOUND_OR_CONFLICT,
    )
    async def record_decision_by_hand(series_id: m.DbId, body: m.RecordDecisionByHand) -> list[m.Decision]:
        """Adds a version no meeting stands behind, such as a requirement agreed in a chat. 409 for a
        decision of another series."""
        series_or_404(series_id)
        try:
            version = decisions.record_by_hand(
                conn(),
                series_id,
                (body.decided_on or date.today()).isoformat(),
                kind=body.kind,
                body=body.text,
                person=body.person,
                decision_id=body.decision_id,
            )
        except decisions.DecisionError as exc:
            raise HTTPException(409, str(exc)) from None
        log.info("series %d: decision version %d recorded by hand (%s)", series_id, version.id, version.kind)
        return [m.Decision.model_validate(asdict(d)) for d in decisions.series_decisions(conn(), series_id)]

    @app.get("/decisions/pending", operation_id="listPendingDecisions", tags=["decisions"])
    def list_pending_decisions() -> list[m.PendingDecisions]:
        """The meetings with found decisions nobody has said anything about yet, newest first."""
        # Sync, with a connection of its own: with many meetings it takes long enough to hold up others.
        with closing(deps.connect()) as db:
            db.execute("BEGIN")
            return [m.PendingDecisions.model_validate(asdict(p)) for p in decisions.pending(db)]

    @app.get(
        "/meetings/{meeting_id}/earlier",
        operation_id="listEarlierMeetings",
        tags=["decisions"],
        responses=NOT_FOUND,
    )
    async def list_earlier_meetings(meeting_id: m.DbId) -> list[m.EarlierMeeting]:
        """The meetings held before this one in its series, newest first, without archived ones. Empty for
        a meeting without a series."""
        meeting_or_404(meeting_id)
        found = decisions.earlier_meetings(conn(), meeting_id)
        return [m.EarlierMeeting.model_validate(asdict(e)) for e in found]

    @app.put(
        "/series/{series_id}/type",
        operation_id="setSeriesType",
        tags=["decisions"],
        responses=NOT_FOUND,
    )
    async def set_series_type(series_id: m.DbId, body: m.SeriesTypeBody) -> m.Series:
        """The meeting type of its coming meetings; those with a summary keep theirs. The standup type
        makes it a standup series. What its meetings found or logged stays."""
        series_or_404(series_id)
        check_type(conn(), body.type_id)
        return m.Series.model_validate(asdict(decisions.set_series_type(conn(), series_id, body.type_id)))

    @app.get("/standups", operation_id="getStandupLog", tags=["standups"])
    async def get_standup_log() -> list[m.StandupSeriesLog]:
        """Every standup series with what its meetings logged, newest first, and which updates repeat."""
        return [m.StandupSeriesLog.model_validate(asdict(x)) for x in standups.standup_log(conn())]

    @app.get(
        "/meetings/{meeting_id}/standup",
        operation_id="getMeetingStandup",
        tags=["standups"],
        responses=NOT_FOUND,
    )
    async def get_meeting_standup(meeting_id: m.DbId) -> m.MeetingStandup:
        """The updates found in a standup meeting, and what it added to the log. Nothing is logged
        without the person."""
        meeting_or_404(meeting_id)
        return m.MeetingStandup.model_validate(asdict(standups.meeting_standup(conn(), meeting_id)))

    @app.put(
        "/meetings/{meeting_id}/standup",
        operation_id="logMeetingStandup",
        tags=["standups"],
        responses=NOT_FOUND_OR_CONFLICT,
    )
    async def log_meeting_standup(meeting_id: m.DbId, body: m.StandupLogBody) -> m.MeetingStandup:
        """Sets what the meeting adds to its series' standup log. 409 when it is not in a standup series."""
        meeting_or_404(meeting_id)
        updates = [Update(u.person, u.part, u.text) for u in body.updates]
        try:
            return m.MeetingStandup.model_validate(asdict(standups.log(conn(), meeting_id, updates)))
        except standups.StandupError as exc:
            raise HTTPException(409, str(exc)) from None

    @app.put(
        "/meetings/{meeting_id}/series",
        operation_id="setMeetingSeries",
        tags=["decisions"],
        responses=NOT_FOUND,
    )
    async def set_meeting_series(meeting_id: m.DbId, body: m.MeetingSeries) -> m.Meeting:
        """Puts the meeting in a series, or takes it out. What it already added to a log stays there."""
        meeting_or_404(meeting_id)
        if body.series_id is not None:
            series_or_404(body.series_id)
        decisions.set_meeting_series(conn(), meeting_id, body.series_id)
        return one_meeting(meeting_id)

    @app.get(
        "/meetings/{meeting_id}/decisions",
        operation_id="getMeetingDecisions",
        tags=["decisions"],
        responses=NOT_FOUND,
    )
    async def get_meeting_decisions(meeting_id: m.DbId) -> m.MeetingDecisions:
        """The decisions found in the meeting's summary (or combined notes), what was said about each,
        and what the meeting added to its series' log. Nothing is added without the person."""
        meeting_or_404(meeting_id)
        return meeting_decisions(meeting_id)

    @app.post(
        "/meetings/{meeting_id}/decisions",
        operation_id="recordDecision",
        tags=["decisions"],
        status_code=201,
        responses=NOT_FOUND_OR_CONFLICT,
    )
    async def record_decision(meeting_id: m.DbId, body: m.RecordDecision) -> m.MeetingDecisions:
        """Adds one version to the log: a new decision, or a decision of the series agreed again,
        changed or dropped. 409 without a series, or for a decision of another series."""
        meeting_or_404(meeting_id)
        try:
            version = decisions.record(
                conn(),
                meeting_id,
                kind=body.kind,
                body=body.text,
                person=body.person,
                decision_id=body.decision_id,
                candidate_key=body.candidate_key,
            )
        except decisions.DecisionError as exc:
            raise HTTPException(409, str(exc)) from None
        log.info("meeting %d: decision version %d recorded (%s)", meeting_id, version.id, version.kind)
        return meeting_decisions(meeting_id)

    @app.put(
        "/meetings/{meeting_id}/decisions/found",
        operation_id="setAsideDecision",
        tags=["decisions"],
        responses=NOT_FOUND_OR_CONFLICT,
    )
    async def set_aside_decision(meeting_id: m.DbId, body: m.SetAsideDecision) -> m.MeetingDecisions:
        """Says a found line is the same as before or not a decision, or (null) asks about it again."""
        meeting_or_404(meeting_id)
        try:
            decisions.set_aside(conn(), meeting_id, body.key, body.outcome)
        except decisions.DecisionError as exc:
            raise HTTPException(409, str(exc)) from None
        return meeting_decisions(meeting_id)

    @app.delete(
        "/decisions/versions/{version_id}",
        operation_id="removeDecisionVersion",
        tags=["decisions"],
        status_code=204,
        responses=NOT_FOUND,
    )
    async def remove_decision_version(version_id: m.DbId) -> None:
        """Takes one version out of the log. A decision left without versions goes too."""
        try:
            decisions.remove_version(conn(), version_id)
        except KeyError:
            raise HTTPException(404, f"decision version {version_id} not found") from None

    @app.delete(
        "/decisions/{decision_id}",
        operation_id="removeDecision",
        tags=["decisions"],
        status_code=204,
        responses=NOT_FOUND,
    )
    async def remove_decision(decision_id: m.DbId) -> None:
        """Takes a decision out of the log with all its versions."""
        try:
            decisions.remove_decision(conn(), decision_id)
        except KeyError:
            raise HTTPException(404, f"decision {decision_id} not found") from None

    @app.patch(
        "/decisions/versions/{version_id}",
        operation_id="correctDecisionVersion",
        tags=["decisions"],
        status_code=204,
        responses=NOT_FOUND_OR_CONFLICT,
    )
    async def correct_decision_version(version_id: m.DbId, body: m.DecisionVersionPatch) -> None:
        """Corrects whether a version agreed, changed or dropped its decision, or its wording. 409 for
        making the first version of a decision anything but agreed."""
        try:
            decisions.correct_version(conn(), version_id, kind=body.kind, body=body.text)
        except KeyError:
            raise HTTPException(404, f"decision version {version_id} not found") from None
        except decisions.DecisionError as exc:
            raise HTTPException(409, str(exc)) from None

    # Tags

    @app.get("/tags", operation_id="listTags", tags=["tags"])
    async def list_tags() -> list[m.Tag]:
        """All tags by name, with how many meetings have each."""
        return [m.Tag.model_validate(asdict(t)) for t in store.list_tags(conn())]

    @app.post("/tags", operation_id="createTag", tags=["tags"], status_code=201, responses=CONFLICT)
    async def create_tag(body: m.TagCreate) -> m.Tag:
        try:
            tag = store.create_tag(conn(), body.name, body.color)
        except sqlite3.IntegrityError:
            raise HTTPException(409, "a tag with that name exists already") from None
        return m.Tag.model_validate(asdict(tag))

    @app.patch("/tags/{tag_id}", operation_id="updateTag", tags=["tags"], responses=NOT_FOUND_OR_CONFLICT)
    async def update_tag(tag_id: m.DbId, body: m.TagPatch) -> m.Tag:
        """Rename or recolor; null color removes it."""
        tag_or_404(tag_id)
        try:
            tag = store.update_tag(conn(), tag_id, **body.model_dump())
        except sqlite3.IntegrityError:
            raise HTTPException(409, "a tag with that name exists already") from None
        return m.Tag.model_validate(asdict(tag))

    @app.delete(
        "/tags/{tag_id}",
        operation_id="deleteTag",
        tags=["tags"],
        status_code=204,
        response_class=Response,
        responses=NOT_FOUND,
    )
    async def delete_tag(tag_id: m.DbId) -> Response:
        """Deletes the tag and removes it from every meeting."""
        if not store.delete_tag(conn(), tag_id):
            raise HTTPException(404, f"tag {tag_id} not found")
        return Response(status_code=204)

    # Spaces

    @app.get("/spaces", operation_id="listSpaces", tags=["spaces"])
    async def list_spaces() -> list[m.Space]:
        """The spaces meetings are grouped by, in the order they were added."""
        return [space_out(s) for s in store.list_spaces(conn())]

    @app.post("/spaces", operation_id="createSpace", tags=["spaces"], status_code=201, responses=CONFLICT)
    async def create_space(body: m.SpaceCreate) -> m.Space:
        """409 when a space has that name already, in any letter case, or there are 20 spaces."""
        if len(store.list_spaces(conn())) >= MAX_SPACES:
            raise HTTPException(409, f"there can be at most {MAX_SPACES} spaces")
        try:
            space = store.create_space(conn(), body.name)
        except sqlite3.IntegrityError:
            raise HTTPException(409, "a space with that name exists already") from None
        log.info("space added")
        return space_out(space)

    @app.patch(
        "/spaces/{key}", operation_id="updateSpace", tags=["spaces"], responses=NOT_FOUND_OR_CONFLICT
    )
    async def update_space(key: m.SpaceName, body: m.SpacePatch) -> m.Space:
        """Rename the space or choose its own export folder. Files exported earlier stay where they
        are. 409 when the name is taken."""
        space_or_404(key)
        changes = body.model_dump()
        if "export_dir" in changes:
            changes["export_dir"] = changes["export_dir"] or None
        try:
            space = store.update_space(conn(), key, **changes)
        except sqlite3.IntegrityError:
            raise HTTPException(409, "a space with that name exists already") from None
        log.info("space updated: %s", ", ".join(sorted(changes)))
        return space_out(space)

    @app.delete(
        "/spaces/{key}",
        operation_id="deleteSpace",
        tags=["spaces"],
        status_code=204,
        response_class=Response,
        responses=NOT_FOUND_OR_CONFLICT,
    )
    async def delete_space(
        key: m.SpaceName,
        move_to: Annotated[m.SpaceName, Query(description="The space its meetings move to")],
    ) -> Response:
        """Removes the space. Its meetings move to another space first, and that space becomes the
        default when the removed one was. Exported files stay where they are. 409 when move_to is this
        space or does not exist."""
        space_or_404(key)
        was_default = key == store.space_or_first(conn(), deps.settings.default_space)
        try:
            moved = store.delete_space(conn(), key, move_to)
        except (KeyError, ValueError):
            raise HTTPException(409, "choose another space for the meetings to move to") from None
        if was_default:
            save_settings({"default_space": move_to})
        log.info("space removed: %d meetings moved", moved)
        return Response(status_code=204)

    # Settings

    @app.get("/settings", operation_id="getSettings", tags=["settings"])
    async def get_settings() -> m.SettingsOut:
        return _settings(deps.settings, conn())

    @app.patch("/settings", operation_id="updateSettings", tags=["settings"], responses={
        409: _PROBLEM, 503: _PROBLEM,
    })
    async def update_settings(body: m.SettingsPatch) -> m.SettingsOut:
        """Change some settings. Unknown or non-editable keys are refused (422). Choosing the default
        engine also finishes the first-run setup. 409 with a sentence when delete_after_days would not be
        more than archive_after_days, and when default_space names no space."""
        changes = body.model_dump()
        if "archive_after_days" in changes or "delete_after_days" in changes:
            problem = retention.days_problem(
                changes.get("archive_after_days", deps.settings.archive_after_days),
                changes.get("delete_after_days", deps.settings.delete_after_days),
            )
            if problem:
                raise HTTPException(409, problem)
        if "default_space" in changes:
            try:
                store.get_space(conn(), changes["default_space"])
            except KeyError:
                raise HTTPException(409, "that space does not exist") from None
        if "default_engine" in changes:
            changes["setup_done"] = True
        old_default = deps.settings.default_engine
        save_settings(changes)
        if "default_engine" in changes:
            follow_default(old_default)
        return _settings(deps.settings, conn())

    def follow_default(old: str) -> None:
        # Never from an engine on this PC to one elsewhere: that meeting may have been kept local on purpose.
        new = deps.settings.default_engine
        if new == old or (
            engine_status.is_local(deps.settings, old) and not engine_status.is_local(deps.settings, new)
        ):
            return
        # Its own connection: first-run setup calls this in a thread, and the shared one is the loop's.
        own = deps.connect()
        try:
            moved = store.move_meetings_to_engine(own, old, new)
        finally:
            own.close()
        log.info("default engine changed: %d meetings follow", moved)

    settings_writing = threading.Lock()
    # Held while the OpenAI-compatible service's address or a key is saved: a key belongs to one address.
    engine_address = threading.Lock()
    speech_choice = threading.Lock()

    def save_settings(changes: dict[str, Any]) -> None:
        # Locked: handlers on the loop and in the thread pool both save.
        with settings_writing:
            try:
                # From the file, not this process's copy: an edit made to it meanwhile is kept.
                updated = dataclasses.replace(Settings.load(deps.data_dir), **changes)
                updated.save(deps.data_dir)
            except (OSError, ValueError) as exc:
                log.error("settings not saved: %s", type(exc).__name__)
                if safety.is_disk_full(exc):
                    raise HTTPException(507, DISK_FULL_MESSAGE) from None
                raise HTTPException(503, "the settings file could not be read or saved") from None
            # In place: the recorder's source factory and engine_for hold this object. The worker
            # process reads the saved file before its next job.
            for f in dataclasses.fields(Settings):
                setattr(deps.settings, f.name, getattr(updated, f.name))
        log.info("settings updated: %s", ", ".join(sorted(changes)))

    @app.get("/retention", operation_id="getRetention", tags=["settings"])
    async def get_retention() -> m.RetentionStatus:
        """The saved retention rules and the latest run."""
        last = store.last_retention_run(conn())
        return m.RetentionStatus(
            archive_after_days=deps.settings.archive_after_days,
            delete_after_days=deps.settings.delete_after_days,
            last_run=m.RetentionRun.model_validate(asdict(last)) if last else None,
        )

    @app.post(
        "/retention/run", operation_id="runRetention", tags=["settings"], status_code=202,
        responses={409: _PROBLEM},
    )
    async def run_retention(body: m.RetentionRunRequest) -> m.RetentionStatus:
        """Runs the saved rules once now, in the background, with the same safety as the daily run.
        allow_deletes is the number of meetings the person confirmed: the run may then delete more than
        half of all meetings, up to that many. Poll GET /retention for the result."""
        if deps.settings.archive_after_days is None and deps.settings.delete_after_days is None:
            raise HTTPException(409, "Both rules for old meetings are off.")
        probe = deps.retention_lock()
        if not probe.acquire():
            raise HTTPException(409, "The rules for old meetings are running already.")
        probe.release()
        threading.Thread(
            target=_retention_run_once, args=(body.allow_deletes,), name="retention-once", daemon=True
        ).start()
        return await get_retention()

    @app.get("/retention/preview", operation_id="previewRetention", tags=["settings"])
    async def preview_retention(
        archive_days: Annotated[
            int | None,
            Query(ge=config.RETENTION_MIN_DAYS, le=config.RETENTION_MAX_DAYS, description="Left out: off"),
        ] = None,
        delete_days: Annotated[
            int | None,
            Query(ge=config.RETENTION_MIN_DAYS, le=config.RETENTION_MAX_DAYS, description="Left out: off"),
        ] = None,
    ) -> m.RetentionPreview:
        """How many meetings these rules would archive and delete right now; changes nothing. Pass the
        days being chosen, before they are saved."""
        todo = retention.plan(conn(), archive_days, delete_days, datetime.now(UTC))
        return m.RetentionPreview(
            archive_days=archive_days,
            delete_days=delete_days,
            archive_count=len(todo.archive_ids) if archive_days is not None else None,
            delete_count=len(todo.delete_ids) if delete_days is not None else None,
            problem=retention.days_problem(archive_days, delete_days),
        )

    @app.get("/settings/devices", operation_id="listAudioDevices", tags=["settings"])
    def list_devices() -> m.AudioDevices:
        """Microphones and outputs to capture. Empty, with a reason, when audio support is missing."""
        settings = deps.settings
        configured = {"mic_device": settings.mic_device, "system_device": settings.system_device}
        try:
            devices = deps.list_devices()
        except AudioUnavailableError as exc:
            return m.AudioDevices(available=False, reason=str(exc), mic=[], system=[], **configured)
        except Exception as exc:
            log.warning("audio devices not listed: %s", type(exc).__name__)
            reason = f"audio devices could not be listed ({type(exc).__name__})"
            return m.AudioDevices(available=False, reason=reason, mic=[], system=[], **configured)
        return m.AudioDevices(
            available=True, reason=None, mic=list(devices.mic), system=list(devices.system), **configured
        )

    def speech_service() -> m.SpeechService:
        found = online_speech.service(online_speech.SERVICES[0])
        return m.SpeechService(
            name="soniox",
            display_name=found.display_name,
            host=found.host,
            usd_per_hour=found.usd_per_hour,
            key_set=found.key_set,
            problem=found.problem,
            chosen=online_speech.chosen(deps.settings) == found.name,
            sound_left=online_speech.is_sound_left(deps.data_dir),
        )

    @app.get("/speech-service", operation_id="getSpeechService", tags=["settings"])
    def get_speech_service() -> m.SpeechService:
        """The service that can turn speech into text. Does not contact it."""
        return speech_service()

    @app.put(
        "/speech-service", operation_id="chooseSpeechService", tags=["settings"], responses={409: _PROBLEM}
    )
    def choose_speech_service(body: m.SpeechChoice) -> m.SpeechService:
        """Where the speech of every meeting becomes text from now on, also of those that wait for it. A
        service needs its key first (409)."""
        with speech_choice:
            if body.transcription != online_speech.THIS_PC and not speech_service().key_set:
                raise HTTPException(409, "Save a key for the service first.")
            save_settings({"transcription": body.transcription})
        return speech_service()

    @app.put(
        "/speech-service/key",
        operation_id="setSpeechServiceKey",
        tags=["settings"],
        responses={409: _PROBLEM, 503: _PROBLEM},
    )
    def set_speech_service_key(body: m.SpeechKey) -> m.SavedSpeechKey:
        """Ask the service whether the key is good, with no sound or text, and store it in the credential
        store. One that the service refuses is not stored (409). This does not choose the service."""
        try:
            checked = online_speech.save_key(online_speech.SERVICES[0], body.key, deps.data_dir)
        except SpeechKeyRefused:
            raise HTTPException(409, "The service refused the key, so it was not saved.") from None
        except engine_keys.KeyStoreError as exc:
            raise HTTPException(503, str(exc)) from None
        return m.SavedSpeechKey(service=speech_service(), checked=checked)

    @app.delete(
        "/speech-service/key",
        operation_id="removeSpeechServiceKey",
        tags=["settings"],
        responses={503: _PROBLEM},
    )
    def remove_speech_service_key() -> m.SpeechService:
        """Remove the stored key. Speech becomes text on this PC from then on."""
        with speech_choice:
            save_settings({"transcription": online_speech.THIS_PC})
            try:
                online_speech.delete_key(online_speech.SERVICES[0], deps.data_dir)
            except engine_keys.KeyStoreError as exc:
                raise HTTPException(503, str(exc)) from None
        return speech_service()

    @app.get("/engines", operation_id="listEngines", tags=["settings"])
    def list_engines() -> list[m.EngineStatus]:
        """Each summary engine and whether it can run now. Contacts only servers on this PC: a hosted
        service is reached only by POST /engines/{name}/test."""
        statuses = engine_status.engine_statuses(deps.settings)
        return [m.EngineStatus.model_validate(asdict(s)) for s in statuses]

    def one_engine(name: str, settings: Settings | None = None) -> m.EngineStatus:
        status = engine_status.engine_status(settings or deps.settings, name)
        return m.EngineStatus.model_validate(asdict(status))

    @app.patch("/engines/{name}", operation_id="updateEngine", tags=["settings"], responses={503: _PROBLEM})
    def update_engine(name: m.EngineName, body: m.EnginePatch) -> m.EngineStatus:
        """Change one engine's settings. A field the engine does not have is refused (422). A key
        belongs to one address (scheme, host and port): moving the OpenAI-compatible service's address
        deletes the old address's key, and the new one needs its key set again (503 when the
        credential store fails; nothing is saved then). The context size then goes back to the standard,
        unless one is given."""
        allowed = engine_status.SETTING_FIELDS[name]
        changes = body.model_dump()
        wrong = [field for field in changes if field not in allowed]
        if wrong:
            raise RequestValidationError(
                [{"loc": ("body", f), "msg": "This engine has no such setting.", "type": "value_error"}
                 for f in wrong]
            )
        updates = engine_status.setting_updates(name, changes)
        updates = engine_status.with_context_size(deps.settings, updates)
        with engine_address:
            if "openai_base_url" in updates:
                try:
                    engine_keys.forget_moved_key(
                        deps.settings, dataclasses.replace(deps.settings, **updates)
                    )
                except engine_keys.KeyStoreError as exc:
                    raise HTTPException(503, str(exc)) from None
            save_settings(updates)
        return one_engine(name)

    @app.put(
        "/engines/{name}/key",
        operation_id="setEngineKey",
        tags=["settings"],
        responses={409: _PROBLEM, 503: _PROBLEM},
    )
    def set_engine_key(name: m.KeyEngineName, body: m.EngineKey) -> m.EngineStatus:
        """Store the engine's API key in the credential store. It is never returned. The
        OpenAI-compatible engine's key belongs to its address (scheme, host and port): set the address
        first, and send the same one with the key (409 when it is not the one in use)."""
        base_url = body.model_dump().get("base_url")
        if name == "openai" and base_url is None:
            raise RequestValidationError(
                [{"loc": ("body", "base_url"), "msg": "Say which address the key is for.", "type": "missing"}]
            )
        try:
            with engine_address:
                engine_keys.save_key(name, deps.settings, body.key, base_url)
                # A copy: the address can change while a server is asked, and the answer is about this one.
                saved_for = dataclasses.replace(deps.settings)
        except engine_keys.NoAddressError as exc:
            raise HTTPException(409, str(exc)) from None
        except engine_keys.KeyStoreError as exc:
            raise HTTPException(503, str(exc)) from None
        return one_engine(name, saved_for)

    @app.delete(
        "/engines/{name}/key", operation_id="removeEngineKey", tags=["settings"], responses={503: _PROBLEM}
    )
    def remove_engine_key(name: m.KeyEngineName) -> m.EngineStatus:
        """Remove the stored key (for the OpenAI-compatible engine: the key of its current address)."""
        try:
            engine_keys.delete_key(name, deps.settings)
        except engine_keys.KeyStoreError as exc:
            raise HTTPException(503, str(exc)) from None
        return one_engine(name)

    @app.get("/engines/{name}/models", operation_id="listEngineModels", tags=["settings"])
    def list_engine_models(name: m.EngineName) -> m.EngineModels:
        """The models the engine's service offers for summaries, the suggested one first. Contacts the
        service with the stored key and no meeting text, so it also tells whether the key is accepted."""
        return m.EngineModels.model_validate(asdict(catalog.list_models(deps.settings, name)))

    @app.post("/engines/{name}/test", operation_id="testEngine", tags=["settings"])
    def test_engine(name: m.EngineName) -> m.EngineTest:
        """Send one tiny fixed prompt (no meeting text) and say whether it worked, within about 30 s in
        all, retries included. This contacts the engine's service, which for a cloud engine is off this PC.
        The model that AfterWords runs itself is loaded first, which takes up to some minutes, and not while
        something is being recorded."""
        result = engine_status.run_test(deps.settings, name, hold=deps.is_recording)
        return m.EngineTest.model_validate(asdict(result))

    def has_meetings() -> bool:
        # Its own connection: this runs in a thread, and the shared one belongs to the loop.
        own = deps.connect()
        try:
            return store.has_meetings(own)
        finally:
            own.close()

    @app.get("/setup", operation_id="getSetup", tags=["settings"])
    def get_setup() -> m.SetupStatus:
        """First-run state: whether setup was finished, the default engine, and which engines are ready.
        An install that already has meetings, or a settings file from before the setup existed, counts
        as set up."""
        statuses = engine_status.engine_statuses(deps.settings)
        engines = [m.EngineStatus.model_validate(asdict(s)) for s in statuses]
        return m.SetupStatus(
            setup_done=deps.settings.setup_done or has_meetings(),
            default_engine=cast(m.EngineName, deps.settings.default_engine),
            any_ready=any(e.usable for e in engines),
            engines=engines,
            speech_model=speech_model_status(),
        )

    @app.post(
        "/setup", operation_id="completeSetup", tags=["settings"], responses={409: _PROBLEM, 503: _PROBLEM}
    )
    def complete_setup(body: m.SetupDone) -> m.SetupStatus:
        """Choose the default engine and mark the first-run setup done. The engine must be ready (409); the
        one on this PC may still download its model.
        A speech device still at its default is set to the one that suits this PC."""
        status = engine_status.engine_status(deps.settings, body.default_engine)
        # With the model on its way the first meetings wait for it.
        coming = body.default_engine == "local" and local.is_on_its_way(deps.data_dir)
        if not status.usable and not coming:
            raise HTTPException(409, f"{status.display_name} is not ready: {status.reason}")
        old_default = deps.settings.default_engine
        changes: dict[str, Any] = {"default_engine": body.default_engine, "setup_done": True}
        if deps.settings.openvino_device == Settings().openvino_device:
            found = speech_devices.detect()
            if found and speech_devices.recommended(found) != deps.settings.openvino_device:
                changes["openvino_device"] = speech_devices.recommended(found)
        save_settings(changes)
        follow_default(old_default)
        return get_setup()

    @app.get("/speech-model", operation_id="getSpeechModel", tags=["settings"])
    def get_speech_model() -> m.SpeechModelStatus:
        """Whether the speech model is on this PC, and how far its download is. Cheap to poll."""
        return speech_model_status()

    @app.post(
        "/speech-model/download",
        operation_id="downloadSpeechModel",
        tags=["settings"],
        responses={503: _PROBLEM},
    )
    def download_speech_model() -> m.SpeechModelStatus:
        """Download the speech model from Hugging Face now instead of at the first transcription. Does
        nothing when it is already here or already downloading."""
        if state.speech_download and not deps.transcriber.model_presence().present:
            try:
                state.speech_download.start()
            except OSError as exc:
                log.warning("the speech model download did not start: %s", type(exc).__name__)
                raise HTTPException(503, "The download could not be started.") from None
        return speech_model_status()

    @app.get("/summary-model", operation_id="getSummaryModel", tags=["settings"])
    def get_summary_model() -> m.SummaryModelStatus:
        """Whether the model that AfterWords runs itself is on this PC, and how far its download is. Cheap to
        poll."""
        return summary_model_status()

    @app.post(
        "/summary-model/download",
        operation_id="downloadSummaryModel",
        tags=["settings"],
        status_code=202,
        responses={409: _PROBLEM},
    )
    def download_summary_model() -> m.SummaryModelStatus:
        """Download the model from Hugging Face, from where an earlier download stopped. It goes on after a
        lost connection and at the next start of the app. The speech model is downloaded first when it is
        missing. 409 when it can't run on this PC or there is too little disk space."""
        try:
            state.summary_model.start()
        except CannotDownload as exc:
            raise HTTPException(409, str(exc)) from None
        return summary_model_status()

    @app.post("/summary-model/stop", operation_id="stopSummaryModelDownload", tags=["settings"])
    def stop_summary_model() -> m.SummaryModelStatus:
        """Stop the download. What is here stays, and the next download goes on from there."""
        state.summary_model.stop()
        return summary_model_status()

    @app.delete(
        "/summary-model",
        operation_id="removeSummaryModel",
        tags=["settings"],
        responses={409: _PROBLEM, 503: _PROBLEM},
    )
    def remove_summary_model() -> m.SummaryModelStatus:
        """Delete the model, or what is here of a download, and free the disk space. 409 while it writes."""
        try:
            state.summary_model.remove()
        except InUse as exc:
            raise HTTPException(409, str(exc)) from None
        except OSError as exc:
            log.warning("the summary model was not removed: %s", type(exc).__name__)
            raise HTTPException(503, "The model could not be removed. Try again in a moment.") from None
        return summary_model_status()

    @app.get("/speech/devices", operation_id="getSpeechDevices", tags=["settings"])
    def get_speech_devices() -> m.SpeechDevices:
        """The devices on this PC that can run the OpenVINO speech model, and the one that suits it."""
        found = speech_devices.detect()
        return m.SpeechDevices(
            devices=[m.SpeechDevice.model_validate(asdict(d)) for d in found],
            recommended=speech_devices.recommended(found),
        )

    @app.get("/speakers", operation_id="getSpeakersStatus", tags=["settings"])
    def speakers_status() -> m.SpeakersStatus:
        """Whether speaker labelling can run, and why not. Checks this PC only, without the network."""
        return m.SpeakersStatus.model_validate(asdict(speakers.speakers_status(deps.data_dir)))

    @app.get("/words", operation_id="getWords", tags=["settings"])
    async def get_words() -> m.WordList:
        """The custom words that help transcription."""
        return m.WordList(words=store.get_words(conn()))

    @app.put("/words", operation_id="replaceWords", tags=["settings"])
    async def replace_words(body: m.WordList) -> m.WordList:
        store.set_words(conn(), body.words)
        return m.WordList(words=store.get_words(conn()))

    @app.get("/templates", operation_id="listTemplates", tags=["settings"])
    async def list_templates() -> list[m.Template]:
        return [_template(t) for t in store.list_templates(conn())]

    @app.get("/templates/{template_id}", operation_id="getTemplate", tags=["settings"], responses=NOT_FOUND)
    async def get_template(template_id: m.DbId) -> m.Template:
        return _template(template_or_404(template_id))

    @app.post(
        "/templates", operation_id="createTemplate", tags=["settings"], status_code=201, responses=CONFLICT
    )
    async def create_template(body: m.TemplateCreate) -> m.Template:
        """A meeting type of the person's own, with the instructions for its summaries."""
        try:
            return _template(meeting_types.create(conn(), body.name, body.prompt))
        except meeting_types.MeetingTypeError as exc:
            raise HTTPException(409, str(exc)) from None

    @app.patch(
        "/templates/{template_id}",
        operation_id="updateTemplate",
        tags=["settings"],
        responses=NOT_FOUND_OR_CONFLICT,
    )
    async def update_template(template_id: m.DbId, body: m.TemplatePatch) -> m.Template:
        """409 for a name in use, or a name for a built-in template."""
        template = template_or_404(template_id)
        changes = body.model_dump()
        try:
            if "name" in changes:
                template = meeting_types.rename(conn(), template_id, changes["name"])
        except meeting_types.MeetingTypeError as exc:
            raise HTTPException(409, str(exc)) from None
        if "prompt" in changes:
            template = store.set_template_prompt(conn(), template_id, changes["prompt"])
        return _template(template)

    @app.delete(
        "/templates/{template_id}",
        operation_id="deleteTemplate",
        tags=["settings"],
        status_code=204,
        responses=NOT_FOUND_OR_CONFLICT,
    )
    async def delete_template(template_id: m.DbId) -> None:
        """Deletes a meeting type the person made. Summaries written with it stay, and its meetings and
        series go back to the general type. 409 for a built-in template."""
        template_or_404(template_id)
        try:
            meeting_types.delete(conn(), template_id)
        except meeting_types.MeetingTypeError as exc:
            raise HTTPException(409, str(exc)) from None

    @app.post(
        "/templates/{template_id}/reset",
        operation_id="resetTemplate",
        tags=["settings"],
        responses=NOT_FOUND_OR_CONFLICT,
    )
    async def reset_template(template_id: m.DbId) -> m.Template:
        """Puts the built-in prompt back."""
        template = template_or_404(template_id)
        default = store.default_prompt(template.name)
        if default is None:
            raise HTTPException(409, f"template {template_id} has no built-in default")
        return _template(store.set_template_prompt(conn(), template_id, default))

    # Export

    def export_problem(exc: exporter.ExportError) -> HTTPException:
        return HTTPException(409 if isinstance(exc, exporter.ExportConfigError) else 503, str(exc))

    def logseq_or_409() -> Path:
        try:
            return exporter.logseq_graph(deps.settings.logseq_graph_dir)
        except exporter.ExportConfigError as exc:
            raise HTTPException(409, str(exc)) from None

    @app.get(
        "/meetings/{meeting_id}/export", operation_id="exportMeeting", tags=["export"], responses=NOT_FOUND
    )
    async def export_meeting(
        meeting_id: m.DbId,
        fmt: Annotated[m.ExportFormat, Query(alias="format")] = "markdown",
        parts: Annotated[list[m.FilePart] | None, Query(max_length=6)] = None,
    ) -> m.ExportText:
        """The meeting as Markdown, or as a block to paste into an LLM with a short header saying what
        it is. parts may repeat (parts=summary&parts=notes); missing means all. "executive" is the
        summary cut to its first section, and comes back as "summary"."""
        meeting_or_404(meeting_id)
        meeting, parts = export_text.with_executive(exporter.load(conn(), meeting_id), parts)
        render = export_text.render_llm if fmt == "llm" else export_text.render_markdown
        text = render(meeting, parts)
        return m.ExportText(
            format=fmt,
            parts=list(export_text.included_parts(meeting, parts)),
            text=text,
            chars=len(text),
        )

    def chosen_folder(body: m.FileExportRequest | None) -> Path | None:
        return Path(body.folder) if body and body.folder else None

    @app.post(
        "/meetings/{meeting_id}/export/file",
        operation_id="exportMeetingFile",
        tags=["export"],
        responses=EXPORT_PROBLEMS,
    )
    async def export_meeting_file(
        meeting_id: m.DbId, body: m.FileExportRequest | None = None
    ) -> m.ExportedFile:
        """Writes the meeting as a Markdown file in the export folder, without the
        transcript unless parts names it. The executive summary has a file of its
        own, and so has the combined one in a meeting with a summary. A re-export
        replaces its own earlier file while that is unchanged; any other file with the name gets a
        numbered name. 409 while the meeting is recording or being processed."""
        meeting_or_404(meeting_id)
        try:
            result = exporter.export_file(
                conn(),
                meeting_id,
                exporter.export_dir(deps.settings),
                body.parts if body else None,
                chosen=chosen_folder(body),
            )
        except exporter.ExportError as exc:
            raise export_problem(exc) from None
        return m.ExportedFile(path=str(result.path), folder=str(result.folder), replaced=result.replaced)

    @app.post(
        "/meetings/{meeting_id}/export/word",
        operation_id="exportMeetingWord",
        tags=["export"],
        responses=EXPORT_PROBLEMS,
    )
    async def export_meeting_word(
        meeting_id: m.DbId, body: m.FileExportRequest | None = None
    ) -> m.ExportedFile:
        """Writes the meeting as a Word file (.docx) in the export folder, beside the Markdown files,
        with the same rules for names and re-exports. 409 while the meeting is recording or being
        processed."""
        meeting_or_404(meeting_id)
        try:
            result = exporter.export_word(
                conn(),
                meeting_id,
                exporter.export_dir(deps.settings),
                body.parts if body else None,
                chosen=chosen_folder(body),
            )
        except exporter.ExportError as exc:
            raise export_problem(exc) from None
        return m.ExportedFile(path=str(result.path), folder=str(result.folder), replaced=result.replaced)

    @app.post(
        "/meetings/{meeting_id}/export/obsidian",
        operation_id="exportMeetingObsidian",
        tags=["export"],
        responses=EXPORT_PROBLEMS,
    )
    async def export_meeting_obsidian(
        meeting_id: m.DbId, body: m.FileExportRequest | None = None
    ) -> m.ExportedFile:
        """Writes the meeting as a note in the Meetings folder of the Obsidian vault, with the date
        and tags as properties. 409 when the vault folder is not set or does not exist, or while
        the meeting is recording or being processed."""
        meeting_or_404(meeting_id)
        try:
            vault = exporter.obsidian_vault(deps.settings.obsidian_vault_dir)
            result = exporter.export_obsidian(conn(), meeting_id, vault, body.parts if body else None)
        except exporter.ExportError as exc:
            raise export_problem(exc) from None
        return m.ExportedFile(path=str(result.path), folder=str(result.folder), replaced=result.replaced)

    @app.post(
        "/meetings/{meeting_id}/export/logseq",
        operation_id="exportMeetingLogseq",
        tags=["export"],
        responses=EXPORT_PROBLEMS,
    )
    async def export_meeting_logseq(
        meeting_id: m.DbId, body: m.ExportRequest | None = None
    ) -> m.LogseqExport:
        """Writes pages/<name>.md in the Logseq graph as outline bullets and adds one link line to that
        day's journal (journals/YYYY_MM_DD.md), unless it links the page already. 409 when the Logseq
        folder is not set or is not a graph, or while the meeting is recording or being processed."""
        meeting_or_404(meeting_id)
        graph = logseq_or_409()
        try:
            result = exporter.export_logseq(
                conn(), meeting_id, graph, body.parts if body else None, deps.settings.logseq_content
            )
        except exporter.ExportError as exc:
            raise export_problem(exc) from None
        return m.LogseqExport(
            page=result.page,
            path=str(result.path),
            journal_path=str(result.journal),
            folder=str(result.folder),
            replaced=result.replaced,
            journal_added=result.journal_added,
        )

    # One at a time: two at once would both find no page and create it twice.
    logseq_db_writing = threading.Lock()

    @app.post(
        "/meetings/{meeting_id}/export/logseq-db",
        operation_id="exportMeetingLogseqDb",
        tags=["export"],
        responses=EXPORT_PROBLEMS,
    )
    def export_meeting_logseq_db(
        meeting_id: m.DbId, body: m.ExportRequest | None = None
    ) -> m.LogseqDbExport:
        """Writes the meeting as one page in the chosen Logseq database graph, through Logseq's API
        server; a re-export replaces the app's own blocks on that page. 409 when no token or graph is
        set, when the chosen graph is not the one open in Logseq (or Logseq does not answer), or
        while the meeting is recording or being processed; 503 when Logseq fails during the export."""
        # Its own connection: this runs in a thread, and the shared one belongs to the loop.
        db = deps.connect()
        try:
            try:
                store.get_meeting(db, meeting_id)
            except KeyError:
                raise HTTPException(404, f"meeting {meeting_id} not found") from None
            graph = logseq_api.chosen_graph(deps.settings)
            with logseq_db_writing, logseq_api.open_client(deps.settings) as client:
                result = logseq_api.export_to_graph(
                    db, meeting_id, client, graph, body.parts if body else None, deps.settings.logseq_content
                )
        except exporter.ExportError as exc:
            raise export_problem(exc) from None
        except logseq_api.LogseqError as exc:
            refused = isinstance(exc, (logseq_api.LogseqConfigError, logseq_api.GraphGuardError))
            raise HTTPException(409 if refused else 503, str(exc)) from None
        finally:
            db.close()
        return m.LogseqDbExport(
            graph=result.graph,
            page=result.plan.page,
            action=result.plan.action,
            blocks=result.plan.blocks,
            warning=result.warning(),
        )

    @app.post("/export/batch", operation_id="exportMeetings", tags=["export"], responses=EXPORT_PROBLEMS)
    async def export_meetings(body: m.BatchExportRequest) -> m.BatchExportResult:
        """Exports every meeting in the space, with the tag and in the date range, as files or to
        Logseq. Without parts a file holds the summary, or for a meeting that has none its combined
        summary or its notes. Meetings still recording or being processed are skipped. Other requests are
        served between meetings."""
        if body.tag_id is not None:
            tag_or_404(body.tag_id)
        folder = logseq_or_409() if body.target == "logseq" else exporter.export_dir(deps.settings)
        found = store.list_meetings(
            conn(),
            space=None if body.space == "all" else body.space,
            tag_id=body.tag_id,
            started_from=iso(body.started_from) if body.started_from else None,
            started_before=iso(body.started_before) if body.started_before else None,
        )
        try:
            batch = exporter.Batch(conn(), body.target, folder, body.parts, deps.settings.logseq_content)
        except exporter.ExportError as exc:
            raise export_problem(exc) from None
        for meeting in found:
            batch.add(meeting.id)
            await asyncio.sleep(BATCH_PAUSE_S)
        result = batch.result()
        names = {s.key: s.name for s in store.list_spaces(conn())}
        written = [
            m.SpaceExportCount(space=key, name=names[key], count=count)
            for key, count in result.spaces.items()
            if key in names
        ]
        return m.BatchExportResult.model_validate(
            asdict(result) | {"target": body.target, "folder": str(result.folder), "spaces": written}
        )

    @app.get("/export/folders", operation_id="getExportFolders", tags=["export"])
    def export_folders() -> m.ExportFolders:
        """Where exports go, and whether the Logseq folder is set and looks like a graph."""
        settings = deps.settings
        problem = exporter.logseq_problem(settings.logseq_graph_dir)
        try:
            db_graph = logseq_api.chosen_graph(settings)
        except logseq_api.LogseqConfigError:
            db_graph = ""
        return m.ExportFolders(
            export_dir=str(exporter.export_dir(settings)),
            default_export_dir=str(exporter.export_dir(Settings())),
            logseq_graph_dir=settings.logseq_graph_dir,
            logseq_ready=problem is None,
            logseq_problem=problem,
            logseq_db_graph=db_graph,
            obsidian_vault_dir=settings.obsidian_vault_dir,
            obsidian_problem=exporter.obsidian_problem(settings.obsidian_vault_dir),
        )

    def logseq_status() -> m.LogseqStatus:
        status = logseq_api.status(deps.settings)
        open_graph = status.open_graph
        return m.LogseqStatus(
            token_stored=status.token_stored,
            token_problem=status.token_problem,
            address=status.address,
            address_problem=status.address_problem,
            answers=status.answers,
            answer_problem=status.answer_problem,
            open_graph=logseq_api.shown(open_graph) if open_graph is not None else None,
            chosen_graph=status.chosen_graph,
            chosen_problem=status.chosen_problem,
            ready=status.ready,
        )

    @app.get("/logseq", operation_id="getLogseqStatus", tags=["export"])
    def get_logseq_status() -> m.LogseqStatus:
        """The connection to a Logseq database graph: whether a token is stored, whether Logseq's API
        server answers, and which graph is open. Asks Logseq one read-only question."""
        return logseq_status()

    @app.put("/logseq/token", operation_id="setLogseqToken", tags=["export"], responses={503: _PROBLEM})
    def set_logseq_token(body: m.LogseqToken) -> m.LogseqStatus:
        """Store the token of Logseq's API server in the credential store. It is never
        returned."""
        try:
            logseq_api.save_token(body.token)
        except logseq_api.LogseqError as exc:
            raise HTTPException(503, str(exc)) from None
        return logseq_status()

    @app.delete(
        "/logseq/token", operation_id="removeLogseqToken", tags=["export"], responses={503: _PROBLEM}
    )
    def remove_logseq_token() -> m.LogseqStatus:
        try:
            logseq_api.clear_token()
        except logseq_api.LogseqError as exc:
            raise HTTPException(503, str(exc)) from None
        return logseq_status()

    @app.put("/logseq/graph", operation_id="setLogseqGraph", tags=["export"], responses={503: _PROBLEM})
    def set_logseq_graph(body: m.LogseqGraph) -> m.LogseqStatus:
        """Choose the database graph that exports may write to: they are refused while any other graph
        is open in Logseq. An empty name turns the export off."""
        save_settings({"logseq_db_graph": body.name})
        return logseq_status()

    # Backup

    def space_folders() -> list[Path]:
        # Its own read: these handlers run in the thread pool, and the shared connection is the loop's.
        return backup.stored_space_folders(deps.data_dir, deps.settings)

    def backup_status() -> m.BackupStatus:
        settings = deps.settings
        current = state.backup
        running = None
        # While a run goes on the folder is not looked at: polled each second, a share that dropped
        # away would hold up every answer. The run itself fails with a sentence then.
        problem = None if current is not None else backup.folder_problem(
            settings.backup_dir, deps.data_dir, settings, space_folders()
        )
        if current is not None:
            p = current.run.progress
            running = m.BackupRunning(
                started_at=current.started_at,
                phase=cast(m.BackupPhase, p.phase),
                bytes_done=p.bytes_done,
                bytes_total=p.bytes_total,
                files_done=p.files_done,
                files_total=p.files_total,
                progress=min(1.0, p.bytes_done / p.bytes_total) if p.bytes_total else 0.0,
            )
        last_record, failure_record = backup.read_records(deps.data_dir)
        last = _record(m.LastBackup, last_record)
        failure = _record(m.BackupFailure, failure_record)
        if failure is not None and last is not None and failure.at < last.created_at:
            failure = None
        now = datetime.now(UTC)
        last_at = backup.parse_time(last.created_at) if last else None
        next_at = backup.next_due(last_at, settings.backup_every_days, now)
        return m.BackupStatus(
            folder=settings.backup_dir,
            folder_problem=problem,
            running=running,
            last=last,
            last_failure=failure,
            every_days=cast(m.BackupEveryDays, settings.backup_every_days),
            next_due_at=_utc_text(next_at) if next_at else None,
            scheduled_keep=backup.SCHEDULED_KEEP,
            remind=current is None
            and backup.needs_reminder(last_at, backup.has_meetings(deps.data_dir), now),
            automatic_folder=str(safety.auto_folder(deps.data_dir)),
            automatic_count=len(safety.list_auto_backups(deps.data_dir)),
            automatic_keep=safety.AUTO_KEEP,
            retention_count=len(safety.list_auto_backups(deps.data_dir, safety.RETENTION_PREFIX)),
            retention_keep=safety.RETENTION_KEEP,
            daily_count=len(safety.list_auto_backups(deps.data_dir, safety.DAILY_PREFIX)),
            daily_keep=safety.DAILY_KEEP,
            damaged=state.damaged,
        )

    @app.get("/backup", operation_id="getBackup", tags=["backup"])
    def get_backup() -> m.BackupStatus:
        """The chosen folder and whether a backup can go there, a running backup with its progress in
        bytes (poll about twice a second while one runs), the last result, and the automatic copies
        made before an upgrade."""
        return backup_status()

    @app.put("/backup/folder", operation_id="setBackupFolder", tags=["backup"], responses={
        409: _PROBLEM, 503: _PROBLEM,
    })
    def set_backup_folder(body: m.BackupFolderChoice) -> m.BackupStatus:
        """Choose where backups go. 409 when the folder is in the app's data folder, a Windows system
        folder, or the export or Logseq folders. A folder that does not exist yet (an unplugged drive)
        is kept, and folder_problem says so."""
        if body.folder:
            problem = backup.rule_problem(
                body.folder, deps.data_dir, deps.settings, space_folders()
            )
            if problem:
                raise HTTPException(409, problem)
        save_settings({"backup_dir": body.folder})
        return backup_status()

    @app.post("/backup", operation_id="startBackup", tags=["backup"], status_code=202, responses={
        409: _PROBLEM,
    })
    def start_backup() -> m.BackupStatus:
        """Back up everything to a new folder inside the chosen one, in the background; poll getBackup.
        409 with a sentence when no folder is chosen, it cannot be used, there is not enough free
        space, the database cannot be read, or a backup is running already (here or from the command
        line)."""
        with state.backup_starting:
            if state.backup is not None:
                raise HTTPException(409, "A backup is already running.")
            if restores.active:
                raise HTTPException(409, restore_api.BUSY)
            try:
                target = backup.check_folder(
                    deps.settings.backup_dir, deps.data_dir, deps.settings, space_folders()
                )
                plan = backup.make_plan(deps.data_dir)
                run = backup.BackupRun(plan, deps.data_dir, target)
            except backup.BackupRefused as exc:
                raise HTTPException(409, str(exc)) from None
            current = _Backup(run=run, started_at=backup.utc_now_text())
            current.thread = threading.Thread(target=run_backup, args=(current,), name="backup", daemon=True)
            state.backup = current
            current.thread.start()
        log.info("backup started: %d files, %d bytes", plan.file_count, plan.total_bytes)
        return backup_status()

    def run_backup(current: _Backup) -> None:
        try:
            current.run.run(stop=state.stop_backup)
        except backup.BackupError:
            pass  # the run remembers its failure in last-backup.json
        finally:
            state.backup = None

    @app.put("/backup/schedule", operation_id="setBackupSchedule", tags=["backup"], responses={
        503: _PROBLEM,
    })
    def set_backup_schedule(body: m.BackupScheduleChoice) -> m.BackupStatus:
        """How often a full backup is made by itself to the chosen folder: every 7 days (the default),
        every day, or never (0)."""
        save_settings({"backup_every_days": body.every_days})
        return backup_status()

    def scheduled_backup() -> backup_scheduler.Outcome:
        """One look of the schedule, in its own thread: makes the backup there when one is due."""
        settings = deps.settings
        if settings.backup_every_days <= 0 or not settings.backup_dir:
            return "off"
        last_at = backup.last_backup_at(deps.data_dir)
        if not backup.is_due(last_at, settings.backup_every_days, datetime.now(UTC)):
            return "not_due"
        if state.session is not None:
            return "busy"  # never started while recording: tried again at the next look
        with state.backup_starting:
            if state.backup is not None:
                return "busy"
            try:
                target = backup.check_folder(settings.backup_dir, deps.data_dir, settings, space_folders())
                plan = backup.make_plan(deps.data_dir)
                run = backup.BackupRun(plan, deps.data_dir, target, trigger="scheduled")
            except backup.BackupBusy:
                return "busy"  # one from the command line: tried again at the next look
            except backup.BackupRefused:
                log.info("scheduled backup not started: the folder or the data cannot be used now")
                return "refused"
            current = _Backup(run=run, started_at=backup.utc_now_text(), thread=threading.current_thread())
            state.backup = current
        log.info("scheduled backup started: %d files, %d bytes", plan.file_count, plan.total_bytes)
        try:
            run.run(stop=state.stop_backup)
        except backup.BackupError:
            return "failed"  # remembered in last-backup.json, shown in Settings
        finally:
            state.backup = None
        return "done"

    daily = daily_copy.DailyCopy(deps.db_path) if deps is not None else None

    def daily_copy_look() -> backup_scheduler.Outcome:
        """One look of the daily database copy, in its own thread."""
        if state.session is not None or restores.active:
            return "busy"
        assert daily is not None
        restore.prune_set_aside(deps.data_dir)
        trial_copy.prune(deps.data_dir)
        outcome = daily.look()
        if outcome == "damaged":
            found_damaged()
        return "failed" if outcome in ("damaged", "failed") else "done" if outcome == "done" else "not_due"

    # Restore

    restores = restore_api.Restores(deps, recording=lambda: state.session is not None)
    restore_api.add_routes(app, restores)

    # Calls

    @app.post("/calls/{call_id}/answer", operation_id="answerCall", tags=["recording"], status_code=204,
              responses=NOT_FOUND)
    async def answer_call(call_id: int, body: m.CallAnswer) -> Response:
        """Answers the question about a call with no. To say yes, start or stop the recording."""
        call = None
        if state.calls is not None:
            keep = body.answer == "keep_recording"
            call = state.calls.keep_recording(call_id) if keep else state.calls.answer(call_id)
        if call is None:
            raise HTTPException(404, "that call is over")
        if body.answer == "never":
            names = config.each_once([*deps.settings.calls_left_alone, call.program])
            save_settings({"calls_left_alone": names[-config.CALLS_LEFT_ALONE_MAX :]})
        if body.answer != "keep_recording":
            at_meetings.call_refused()
        return Response(status_code=204)

    # Calendar

    def calendar_out() -> m.Calendar:
        status = calendar.status()
        return m.Calendar(
            connected=status.connected,
            host=status.host,
            outlook=status.outlook,
            outlook_here=calendar.outlook_here(),
            names_left_out=status.names_left_out,
            problem=status.problem,
            read_at=iso(status.read_at) if status.read_at else None,
            meetings=[_calendar_meeting(x) for x in calendar.upcoming()],
        )

    @app.get("/calendar", operation_id="getCalendar", tags=["calendar"])
    def get_calendar() -> m.Calendar:
        """The connection to the person's calendar and the next meetings, as last read."""
        return calendar_out()

    @app.put("/calendar/link", operation_id="connectCalendar", tags=["calendar"], responses={
        409: _PROBLEM, 503: _PROBLEM,
    })
    def connect_calendar(body: m.CalendarLink) -> m.Calendar:
        """Reads the calendar once, then stores its private link in the credential store. The link is never
        returned. 409 when there is no calendar to read behind it."""
        return connected(lambda: calendar.connect(body.link))

    @app.put("/calendar/outlook", operation_id="connectOutlook", tags=["calendar"], responses={
        409: _PROBLEM, 503: _PROBLEM,
    })
    def connect_outlook() -> m.Calendar:
        """Reads the calendar of the classic Outlook that is open on this PC, and again from then on. 409 when
        there is none, or it is closed. It is disconnected like a link."""
        return connected(calendar.connect_outlook)

    def connected(connect: Callable[[], None]) -> m.Calendar:
        try:
            connect()
        except CalendarStoreError as exc:
            raise HTTPException(503, str(exc)) from None
        except CalendarError as exc:
            raise HTTPException(409, str(exc)) from None
        return calendar_out()

    @app.delete(
        "/calendar/link", operation_id="disconnectCalendar", tags=["calendar"], responses={503: _PROBLEM}
    )
    def disconnect_calendar() -> m.Calendar:
        """Forgets the link and the meetings. 503 when the link stays in the credential store; the calendar
        is then not read any more either."""
        try:
            calendar.disconnect()
        except CalendarError as exc:
            raise HTTPException(503, str(exc)) from None
        return calendar_out()

    @app.post("/calendar/meetings/{meeting_id}/not-now", operation_id="leaveMeeting", tags=["calendar"],
              status_code=204)
    async def leave_meeting(meeting_id: str) -> Response:
        """Answers the question about a meeting with no. It holds for the whole meeting, also for a call that
        starts in it. To say yes, start the recording."""
        at_meetings.refuse(meeting_id)
        return Response(status_code=204)

    @app.post("/calendar/read", operation_id="readCalendar", tags=["calendar"])
    def read_calendar() -> m.Calendar:
        """Reads the calendar now, not at its next turn."""
        calendar.read()
        return calendar_out()

    # Recording

    @app.post("/recording/start", operation_id="startRecording", tags=["recording"], responses={
        409: _PROBLEM, 503: _PROBLEM,
    })
    async def start(body: m.StartRecording | None = None) -> m.RecordingStatus:
        """Title, space and engine are optional; the defaults come from the settings."""
        if state.session is not None and state.session.stop_failed:
            try:
                finish_recording(state.session)
            except Exception as exc:
                if safety.is_disk_full(exc):
                    raise
                log.warning("the stopped recording is still not saved: %s", type(exc).__name__)
                raise HTTPException(
                    409,
                    "The last recording could not be saved yet. The app keeps trying. Try again in a moment.",
                ) from None
        if state.session is not None:
            raise HTTPException(409, f"meeting {state.session.meeting_id} is already recording")
        if restores.active:
            raise HTTPException(409, restore_api.BUSY)
        body = body or m.StartRecording()
        check_type(conn(), body.type_id)
        if body.series_id is not None:
            series_or_404(body.series_id)
        title = body.title
        if title is None and body.calendar_meeting_id is not None:
            title = calendar.title(body.calendar_meeting_id)
        try:
            state.session = RecordingSession(
                deps,
                conn(),
                title=title,
                space=body.space,
                engine=body.engine,
                label_speakers=body.label_speakers,
                type_id=body.type_id,
                series_id=body.series_id,
            )
        except AudioUnavailableError as exc:
            raise HTTPException(503, str(exc)) from None
        except RecordingBusyError as exc:
            raise HTTPException(409, str(exc)) from None
        except OSError as exc:
            if safety.is_disk_full(exc):
                raise HTTPException(507, DISK_FULL_MESSAGE) from None
            raise
        # A deleted meeting's id can come back, so a later stop by hand must not match it.
        state.silence_stop = None
        at_meetings.recording_started(body.calendar_meeting_id)
        if body.call_id is not None and state.calls is not None:
            state.calls.recording_started(body.call_id)
        if body.calendar_meeting_id is not None:
            try:
                invited = calendar.invited(body.calendar_meeting_id)
                store.set_invited(conn(), state.session.meeting_id, invited)
            except sqlite3.Error as exc:
                # The recording runs, and the names can be typed.
                log.warning("invited names not saved: %s", type(exc).__name__)
        return recording_status()

    @app.post("/recording/pause", operation_id="pauseRecording", tags=["recording"], responses=CONFLICT)
    async def pause() -> m.RecordingStatus:
        _transition(session_or_409().pause)
        return recording_status()

    @app.post("/recording/resume", operation_id="resumeRecording", tags=["recording"], responses=CONFLICT)
    async def resume() -> m.RecordingStatus:
        _transition(session_or_409().resume)
        return recording_status()

    @app.post("/recording/stop", operation_id="stopRecording", tags=["recording"], responses=CONFLICT)
    async def stop() -> m.RecordingStopped:
        """Stops and queues the meeting for processing."""
        session = session_or_409()
        stopped, job = session.stop()
        state.session = None
        return m.RecordingStopped(meeting=one_meeting(stopped.id), job=_job(job))

    @app.get("/recording/status", operation_id="getRecordingStatus", tags=["recording"])
    async def status() -> m.RecordingStatus:
        return recording_status()

    @app.get(
        "/recording/levels",
        operation_id="streamRecordingLevels",
        tags=["recording"],
        response_class=EventSourceResponse,
    )
    async def levels() -> AsyncIterator[m.RecordingLevels]:
        """Server-sent events, about ten a second, while this recording runs; the stream ends when it
        stops (at once when none runs)."""
        # One open request instead of fast polling: the access log gets one line per recording.
        session = state.session
        while session is not None and state.session is session and not _shutting_down(app):
            reading = session.levels()
            if reading is None:
                return
            yield m.RecordingLevels.model_validate(asdict(reading))
            await asyncio.sleep(LEVELS_INTERVAL_S)

    return app


def _shutting_down(app: FastAPI) -> bool:
    # uvicorn waits for open responses before it stops; an endless stream would hold it up.
    server = getattr(app.state, "server", None)
    return bool(server is not None and server.should_exit)


def _transition(action: Callable[[], None]) -> None:
    try:
        action()
    except RecorderStateError as exc:
        raise HTTPException(409, str(exc)) from None


def openapi_schema() -> dict:
    """The API's OpenAPI document, built without a database, worker or real token."""
    # deps and the token are only used while serving, so placeholders do for the schema.
    app = create_app(cast(Deps, None), "x" * MIN_TOKEN_CHARS, run_jobs=False)
    return app.openapi()


def openapi_json() -> str:
    return json.dumps(openapi_schema(), indent=2, ensure_ascii=False) + "\n"


def resolve_token() -> str:
    token = os.environ.get(TOKEN_ENV) or secrets.token_urlsafe(32)
    if len(token) < MIN_TOKEN_CHARS:
        raise ValueError(f"{TOKEN_ENV} must be at least {MIN_TOKEN_CHARS} characters")
    return token


def bind_loopback(host: str, port: int) -> socket.socket:
    if host != LOOPBACK:
        raise ValueError(f"the service listens on {LOOPBACK} only, not {host!r}")
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    windows = sys.platform == "win32"
    # Windows: stops another program from binding the same port and taking over the traffic. Elsewhere:
    # without it a restarted service cannot have its port again for a minute, while old connections expire.
    option = socket.SO_EXCLUSIVEADDRUSE if windows else socket.SO_REUSEADDR
    sock.setsockopt(socket.SOL_SOCKET, option, 1)
    try:
        sock.bind((host, port))
        # Before anyone is told of the port: who asks while the service starts then waits, and is not refused.
        # Outside Windows, only a listening socket keeps the port to itself.
        sock.listen()
    except OSError:
        sock.close()
        raise
    return sock


def _run_uvicorn(server, sock: socket.socket) -> None:
    server.run(sockets=[sock])


def serve(
    deps: Deps,
    *,
    host: str = LOOPBACK,
    port: int = 0,
    out: IO[str] | None = None,
    allowed_origins: Iterable[str] = TAURI_ORIGINS,
    run: Callable[[object, socket.socket], None] = _run_uvicorn,
    stdin: IO[str] | None = None,
    exit_on_stdin_eof: bool = False,
    recovery: restore_api.Reason | None = None,
) -> None:
    """Bind, print {"port", "token"} as the first stdout line for the shell that started us, then serve.
    recovery is why the database cannot be opened: only a restore is served then."""
    import uvicorn

    sock = bind_loopback(host, port)
    try:
        token = resolve_token()
        if recovery is not None:
            app = create_recovery_app(deps, token, recovery, allowed_origins=allowed_origins)
        else:
            app = create_app(deps, token, allowed_origins=allowed_origins)
            # Off the start: a locked password store can wait for the person.
            threading.Thread(target=speakers.remove_old_token, name="old-token", daemon=True).start()
        out = out or sys.stdout
        out.write(json.dumps({"port": sock.getsockname()[1], "token": token}) + "\n")
        out.flush()
        # log_config=None: our logging setup (stderr) is used. The access log has method, path and
        # status only, never bodies or query strings.
        access = logging.getLogger("uvicorn.access")
        if not any(isinstance(f, _NoQueryStrings) for f in access.filters):
            access.addFilter(_NoQueryStrings())
        config = uvicorn.Config(
            app,
            log_config=None,
            access_log=True,
            lifespan="on",
            proxy_headers=False,
            server_header=False,
            timeout_graceful_shutdown=5,
        )
        server = uvicorn.Server(config)
        app.state.server = server
        if exit_on_stdin_eof:
            _exit_when_closed(stdin or sys.stdin, server)
        run(server, sock)
    finally:
        sock.close()


class _NoQueryStrings(logging.Filter):
    """Query strings can hold a name or a space; the access log keeps the path alone."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3 and isinstance(args[2], str):
            record.args = (*args[:2], args[2].split("?", 1)[0], *args[3:])
        return True


def _exit_when_closed(stream: IO[str], server) -> None:
    """A clean stop for a parent without a console: it closes our stdin, we shut down as on Ctrl+C."""

    def watch() -> None:
        try:
            while stream.readline():
                pass
        except (OSError, ValueError):
            pass
        log.info("stdin closed; shutting down")
        server.should_exit = True

    threading.Thread(target=watch, name="stdin", daemon=True).start()

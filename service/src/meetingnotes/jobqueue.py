"""Runs queued jobs one at a time, step by step, resuming at the stored step after a restart."""
import contextlib
import logging
import re
import sqlite3
import threading
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from meetingnotes import priority, store
from meetingnotes.awake import keep_awake_when_plugged_in
from meetingnotes.config import Settings
from meetingnotes.core.ask import MAX_QUESTIONS, AskError, clean_question
from meetingnotes.core.compare import (
    CompareError,
    applied_choices,
    build_request,
    choices_from_json,
    choices_to_json,
    label_notes,
)
from meetingnotes.core.language import can_transcribe
from meetingnotes.core.summarize import SummarizeError
from meetingnotes.db.connection import rollback
from meetingnotes.engines import EngineError, EngineWaits, local
from meetingnotes.engines import status as engine_status
from meetingnotes.live import LiveTranscript
from meetingnotes.models import (
    ASK_STEP,
    COMPARE_STEP,
    SIDE_JOB_KINDS,
    Comparison,
    Job,
    Question,
)
from meetingnotes.online_speech import delete_leftovers
from meetingnotes.pipeline import (
    ENGINE_STEPS,
    STEP_FUNCTIONS,
    PipelineContext,
    PipelineError,
    audio_minutes,
    check_draft_not_edited,
    cleanup,
    delete_parts,
    destination_now,
    has_sound,
    iso,
    job_engine,
    track_paths,
)
from meetingnotes.ports import DeviceTranscriber, FetchedDiarizer
from meetingnotes.recorder import DeviceLost, RecorderStateError
from meetingnotes.transcribe import AudioFormatError

log = logging.getLogger(__name__)

# Progress is written to the job row at once when it moved this much.
PROGRESS_WRITE_DELTA = 0.02
# Smaller steps are written at most this often, so a slow download is seen to move.
PROGRESS_WRITE_S = 1.0
MAX_ERROR_CHARS = 300
# A job that took the process down this often is given up, so it cannot block the queue for good.
MAX_ATTEMPTS = 3
# These load the speech model and the voice model.
SOUND_STEPS = ("transcribe", "label")
# How often a service is asked again to delete what it did not.
LEFTOVERS_EVERY_S = 600.0

# Our own errors, whose messages hold ids, step names, file names and settings only. Any other
# exception may carry a full path or text from the transcript, so only its class name is kept.
SAFE_ERRORS = (
    EngineError,
    PipelineError,
    SummarizeError,
    CompareError,
    AskError,
    AudioFormatError,
    RecorderStateError,
    DeviceLost,
)

# Server-supplied text (Ollama) can name a model file under the user's profile.
_PATH = re.compile(r"(?:\b[A-Za-z]:[\\/]|\\\\|(?<![\w:/.])/(?=[\w.-]+/))[^\s'\"<>|]*")


# The error of a job the person stopped, so a stop is told apart from a fault.
STOPPED = "Stopped by you. The recording is kept."


class NeedsNewProcess(BaseException):
    """The next step is for a model on this PC, and this process holds memory which that model needs."""


class JobStopped(Exception):
    """The person stopped the job while the worker was on it; its row already says so."""


def redact_paths(text: str) -> str:
    return _PATH.sub("<path>", text)


# Ollama passes on the server's own error text after these; a question's error never shows it.
_SERVER_TEXT = re.compile(r"^(Ollama returned HTTP \d+|Ollama error)\s*:.*", re.DOTALL)
QUESTION_FAILED = "The question could not be answered because of an unexpected error."
QUESTION_GAVE_UP = "Answering stopped the worker each time, so it was given up."


def question_error(exc: BaseException) -> str:
    """The sentence shown under a question that failed: our own words, never the engine's."""
    if not isinstance(exc, (EngineError, PipelineError, AskError)):
        return QUESTION_FAILED
    message = _SERVER_TEXT.sub(r"\1", redact_paths(str(exc)).strip())
    if not message:
        return QUESTION_FAILED
    if len(message) > MAX_ERROR_CHARS:
        message = message[: MAX_ERROR_CHARS - 3].rstrip() + "..."
    message = message[0].upper() + message[1:]
    return message if message.endswith((".", "!", "?")) else f"{message}."


def error_text(exc: BaseException) -> str:
    name = type(exc).__name__
    if not isinstance(exc, SAFE_ERRORS):
        return name
    message = redact_paths(str(exc)).strip()
    text = f"{name}: {message}" if message else name
    return text if len(text) <= MAX_ERROR_CHARS else text[: MAX_ERROR_CHARS - 3] + "..."


class JobRunner:
    def __init__(
        self,
        ctx: PipelineContext,
        *,
        is_recording: Callable[[], bool] | None = None,
        set_low_priority: Callable[[bool], None] | None = None,
        before_job: Callable[[], None] | None = None,
        starts_again: bool = False,
    ) -> None:
        """starts_again: when run_forever ends with True, another process goes on with the job at once."""
        self.ctx = ctx
        self._starts_again = starts_again
        # Whether the speech or the voice model ran here. Letting go of them gives only part of the memory
        # back on Windows; the end of the process gives all of it.
        self._heard_sound = False
        self._before_job = before_job
        self._is_recording = is_recording or (lambda: store.any_meeting_recording(ctx.conn))
        self._set_low_priority = set_low_priority or priority.set_low_priority
        self._low = False
        self._live = LiveTranscript(ctx)
        self._leftovers_at = 0.0

    def check_priority(self) -> None:
        low = bool(self._is_recording())
        if low != self._low:
            self._set_low_priority(low)
            self._low = low
            log.info("worker priority %s", "low" if low else "normal")

    def run_next(self) -> bool:
        job = store.next_job(self.ctx.conn, self._waits)
        if job is None:
            return False
        if self._before_job:
            self._before_job()
        with keep_awake_when_plugged_in():
            self._run(job)
        return True

    def _waits(self, job: Job) -> bool:
        """The model on this PC takes memory and speed that a call needs, and can still be on its way here.
        Other jobs go on meanwhile."""
        if job.step not in ENGINE_STEPS:
            return False
        if job_engine(job, store.get_meeting(self.ctx.conn, job.meeting_id)) != "local":
            return False
        folder = self.ctx.data_dir
        return self._is_recording() or (folder is not None and local.is_on_its_way(folder))

    def run_forever(self, stop: threading.Event, idle_seconds: float = 5.0) -> bool:
        """True when it ended for a new process, which goes on with the job in its place."""
        while not stop.is_set():
            wait_s = idle_seconds
            try:
                worked = self.run_next()
                if not worked:
                    # Audio comes due while the queue is empty too, not only in a job's cleanup step.
                    cleanup(self.ctx, 0, lambda p: None)
                    # No job is copying sound back now, so what is half copied was left behind.
                    delete_parts(self.ctx.data_dir)
                    self._delete_online_leftovers()
                    worked = self._transcribe_live()
                if self._is_recording():
                    wait_s = min(wait_s, self._live.rest_s())
            except NeedsNewProcess:
                return True
            except Exception as exc:
                # A database error outside a step; wait and try again rather than end the worker.
                log.error("worker loop error: %s", type(exc).__name__)
                worked = False
            if not worked:
                self.check_priority()
                stop.wait(wait_s)
        return False

    def _delete_online_leftovers(self) -> None:
        """Sound that a service was to delete and did not, as when the network was gone."""
        if self.ctx.data_dir is None or time.monotonic() < self._leftovers_at or self._is_recording():
            return
        self._leftovers_at = time.monotonic() + LEFTOVERS_EVERY_S
        delete_leftovers(self.ctx.data_dir)

    def _transcribe_live(self) -> bool:
        if not self._is_recording():
            return False
        # Never at the recording's or the call's expense.
        self.check_priority()
        if self._before_job:
            self._before_job()
        self._heard_sound = self._heard_sound or self.ctx.settings.live_transcript
        return self._live.step()

    def _run(self, job: Job) -> None:
        conn = self.ctx.conn
        if job.attempts >= MAX_ATTEMPTS:
            gave_up = f"gave up after {MAX_ATTEMPTS} attempts: processing stopped in this step each time"
            self._fail(job, job.step, gave_up, QUESTION_GAVE_UP)
            return
        # Together, so a stop comes before both or after both.
        conn.execute("BEGIN IMMEDIATE")
        try:
            job = store.start_job_attempt(conn, job.id)
            # A side job leaves the meeting as it is: its transcript and summary stay usable meanwhile.
            if job.state == "running" and job.kind not in SIDE_JOB_KINDS:
                store.update_meeting(conn, job.meeting_id, status="processing")
            conn.execute("COMMIT")
        except BaseException:
            self._rollback()
            raise
        if job.state != "running":
            return
        step = job.step
        steps = job.steps
        if (
            step == "transcribe"
            and job.attempts >= MAX_ATTEMPTS
            and isinstance(self.ctx.transcriber, DeviceTranscriber)
        ):
            # A graphics driver that ends the process does it again each time. The processor is slower, but
            # this is the last try.
            log.info("job %d meeting %d is transcribed on the processor", job.id, job.meeting_id)
            self.ctx.transcriber.use_processor()
        try:
            if step not in steps:
                raise PipelineError(f"unknown step {step!r}")
            for index in range(steps.index(step), len(steps)):
                step = steps[index]
                if self._needs_new_process(job, step):
                    raise NeedsNewProcess("a new process goes on, without the speech model's memory")
                self._heard_sound = self._heard_sound or step in SOUND_STEPS
                self._run_step(job, step, steps, index)
        except JobStopped:
            self._rollback()
            if step == "transcribe" and job.kind == "process":
                # Stopped as it finished: the audio is still needed to start again.
                with contextlib.suppress(KeyError):
                    store.update_meeting(conn, job.meeting_id, audio_delete_after=None)
            log.info("job %d meeting %d stopped by the person at %s", job.id, job.meeting_id, step)
        except NeedsNewProcess as exc:
            self._rollback()
            # Queued, as a recording that starts right now can make it wait.
            self._put_back(job, exc)
            raise
        except EngineWaits as exc:
            self._rollback()
            self._put_back(job, exc)
        except Exception as exc:
            self._rollback()
            if self._was_stopped(job):
                return
            self._fail(job, step, error_text(exc), question_error(exc))
        except BaseException:
            # Ctrl+C or a supervised stop is not a crash: give the attempt back, the step runs again.
            self._rollback()
            # Gone when the person stopped it in the same moment.
            with contextlib.suppress(KeyError):
                store.update_job(conn, job.id, attempts=job.attempts - 1)
            raise
        finally:
            self.ctx.close_engine()

    def _needs_new_process(self, job: Job, step: str) -> bool:
        if not (self._starts_again and self._heard_sound) or step not in ENGINE_STEPS:
            return False
        # The live text would forget how loud each track is and how sure it is of the language.
        if self._is_recording():
            return False
        # A summary that has to wait gets its new process when its turn comes.
        if self._waits(replace(job, step=step)):
            return False
        # The end of the process would end the download too, and the next one begins from the start.
        diarizer = self.ctx.diarizer
        if isinstance(diarizer, FetchedDiarizer) and diarizer.is_fetching():
            return False
        engine = job_engine(job, store.get_meeting(self.ctx.conn, job.meeting_id))
        return engine_status.is_local(self.ctx.settings, engine)

    def _put_back(self, job: Job, why: BaseException) -> None:
        """It runs again from the step it was in, and the attempt does not count."""
        conn = self.ctx.conn
        with store.transaction(conn):
            if self._was_stopped(job):
                return
            store.update_job(conn, job.id, state="queued", progress=0.0, attempts=job.attempts - 1)
            if job.kind not in SIDE_JOB_KINDS:
                store.update_meeting(conn, job.meeting_id, status="queued")
        log.info("job %d meeting %d waits: %s", job.id, job.meeting_id, why)

    def _was_stopped(self, job: Job) -> bool:
        """Also true once it is queued again: this run is over, the next one starts from the queue."""
        try:
            return store.get_job(self.ctx.conn, job.id).state != "running"
        except KeyError:
            return True

    def _rollback(self) -> None:
        if self.ctx.conn.in_transaction:
            self.ctx.conn.execute("ROLLBACK")

    def _fail(self, job: Job, step: str, error: str, side_error: str = QUESTION_FAILED) -> None:
        conn = self.ctx.conn
        # A failed redo or label job leaves the transcript and the earlier summaries usable; the job
        # shows the error.
        status = "failed" if job.kind == "process" else "done"
        # The job is shown too, so it carries the same sentence, never the engine's own text.
        if job.kind in SIDE_JOB_KINDS:
            error = side_error
        # One transaction: a redo accepted between the two writes would have its "queued" overwritten.
        conn.execute("BEGIN IMMEDIATE")
        try:
            store.update_job(conn, job.id, state="failed", error=error)
            if job.kind == "ask":
                store.fail_question(conn, job.id, side_error)
            else:
                store.update_meeting(conn, job.meeting_id, status=status)
            conn.execute("COMMIT")
        except Exception:
            rollback(conn)
            raise
        log.warning("job %d meeting %d failed at %s: %s", job.id, job.meeting_id, step, error.split(":")[0])

    def _run_step(self, job: Job, step: str, steps: tuple[str, ...], index: int) -> None:
        conn = self.ctx.conn
        self.check_priority()
        last_written, written_at = 0.0, float("-inf")

        def on_progress(p: float) -> None:
            nonlocal last_written, written_at
            if self._was_stopped(job):
                raise JobStopped
            p = min(max(p, 0.0), 1.0)
            now = time.monotonic()
            # Only a reset to 0 may go back: labelling starts again after a model download.
            if (
                p - last_written >= PROGRESS_WRITE_DELTA
                or (p > last_written and now - written_at >= PROGRESS_WRITE_S)
                or (p == 0.0 and last_written > 0.0)
            ):
                store.update_job(conn, job.id, progress=p)
                last_written, written_at = p, now
                self.check_priority()

        started_at = iso(self.ctx.now())
        t0 = time.perf_counter()
        STEP_FUNCTIONS[step](self.ctx, job.meeting_id, on_progress)
        seconds = time.perf_counter() - t0

        # Timing and resume point in one transaction, so a crash between them cannot log a step twice.
        conn.execute("BEGIN IMMEDIATE")
        if self._was_stopped(job):
            raise JobStopped
        store.record_step_run(conn, job.id, step, started_at, seconds)
        if index + 1 < len(steps):
            store.update_job(conn, job.id, step=steps[index + 1], progress=0.0)
        else:
            store.update_job(conn, job.id, state="done", progress=1.0)
            if job.kind not in SIDE_JOB_KINDS:
                store.update_meeting(conn, job.meeting_id, status="done")
        conn.execute("COMMIT")
        log.info("job %d meeting %d step %s took %.2f s", job.id, job.meeting_id, step, seconds)


def fixed_destination(
    conn: sqlite3.Connection, meeting_id: int, engine: str | None, settings: Settings | None
) -> str | None:
    """Where the job's engine sends the text now, to fix on the job; None without settings."""
    if settings is None:
        return None
    return destination_now(settings, engine or store.get_meeting(conn, meeting_id).engine)


def refresh_destination(conn: sqlite3.Connection, meeting_id: int, settings: Settings) -> None:
    """After the owner changed a meeting's engine: a waiting job that uses it goes to the new one."""
    job = store.latest_job(conn, meeting_id)
    if job is None or job.engine is not None or job.destination is None:
        return
    if job.state in ("queued", "running"):
        destination = fixed_destination(conn, meeting_id, None, settings)
        store.update_job(conn, job.id, destination=destination)


def retry(
    conn: sqlite3.Connection, meeting_id: int, settings: Settings | None = None, *, on_this_pc: bool = False
) -> Job:
    """A retry is the person's own choice, so the job takes the address its engine has now. on_this_pc: this
    meeting is transcribed here, also when a service does it for the others."""
    latest = store.latest_job(conn, meeting_id, with_side_jobs=False)
    if latest is None or latest.state != "failed":
        raise ValueError(f"meeting {meeting_id} has no failed job")
    active = store.latest_job(conn, meeting_id)
    if active is not None and active.state in ("queued", "running"):
        raise ValueError(f"meeting {meeting_id} is answering a question; try again when it is done")
    if latest.kind == "compare":
        check_draft_not_edited(conn, latest)
    fields: dict = {"state": "queued", "progress": 0.0, "error": None, "attempts": 0}
    # A choice that was made for this meeting stays.
    fields["on_this_pc"] = int(on_this_pc or latest.on_this_pc)
    if settings is not None:
        fields["destination"] = fixed_destination(conn, meeting_id, latest.engine, settings)
    with store.transaction(conn):
        job = store.update_job(conn, latest.id, **fields)
        store.update_meeting(conn, meeting_id, status="queued")
        # From the beginning, as the person may have chosen another speech model since.
        store.forget_live_transcript(conn, meeting_id)
    return job


def can_stop(job: Job | None) -> bool:
    """Only until the transcript is there: the later steps are short, or an engine that has been sent the
    text already."""
    return job is not None and job.step == "transcribe" and job.state in ("queued", "running")


def stop_transcription(conn: sqlite3.Connection, meeting_id: int) -> Job:
    """The job fails with STOPPED at once; the worker leaves it at its next report of progress. The
    audio stays, since only a finished transcription sets when it may go. `retry` starts it again. A
    meeting that was being transcribed again is as before, so nothing is left of that job."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        store.get_meeting(conn, meeting_id)
        job = store.latest_job(conn, meeting_id, with_side_jobs=False)
        if job is None or not can_stop(job):
            raise ValueError(f"meeting {meeting_id} is not being transcribed")
        job = store.update_job(conn, job.id, state="failed", error=STOPPED)
        if job.kind == "process":
            store.update_meeting(conn, meeting_id, status="failed")
        else:
            store.delete_job(conn, job.id)
            store.update_meeting(conn, meeting_id, status="done")
        conn.execute("COMMIT")
    except BaseException:
        rollback(conn)
        raise
    return job


def redo_summary(
    conn: sqlite3.Connection,
    meeting_id: int,
    engine: str | None = None,
    *,
    type_id: int | None = None,
    settings: Settings | None = None,
) -> Job:
    """Queue a job that runs from the summarize step; earlier summaries stay as versions. A type given
    becomes the meeting's.

    Only after processing finished, or after a failed redo (the earlier summary is still there). A
    failed first run is retried instead, so a redo cannot hide it.
    """
    meeting = store.get_meeting(conn, meeting_id)
    _check_recorded(meeting.recorded, meeting_id, "no transcript to summarize")
    _check_processed(conn, meeting_id, "can be summarized again")
    if not store.has_transcript(conn, meeting_id):
        raise ValueError(f"meeting {meeting_id} has no transcript to summarize")
    destination = fixed_destination(conn, meeting_id, engine, settings)
    with store.transaction(conn):
        job = store.enqueue_job(
            conn, meeting_id, step="summarize", engine=engine, kind="redo", destination=destination
        )
        chosen = {} if type_id is None else {"type_id": type_id}
        store.update_meeting(conn, meeting_id, status="queued", **chosen)
    return job


def transcribe_again(
    conn: sqlite3.Connection,
    meeting_id: int,
    language: str,
    *,
    sound_from: Path | None = None,
    settings: Settings | None = None,
) -> Job:
    """Queue a job that transcribes a processed meeting again in the language the person chose, and writes
    the summary again; earlier summaries stay as versions. Once the meeting's audio is deleted, that needs
    sound_from: the folder with a backup that still has it (see sound_back.find_sound)."""
    if not can_transcribe(language):
        raise ValueError(f"the speech model cannot write the language {language[:20]!r}")
    meeting = store.get_meeting(conn, meeting_id)
    _check_recorded(meeting.recorded, meeting_id, "nothing to transcribe")
    _check_processed(conn, meeting_id, "can be transcribed again")
    last = store.latest_sound_job(conn, meeting_id)
    if last is not None and not last.sound_copied:
        # It failed, and can have left one of the tracks.
        sound_from = sound_from or Path(last.sound_from)
    elif has_sound(meeting):
        sound_from = None
    elif sound_from is None:
        raise ValueError(f"meeting {meeting_id}: the audio was deleted, so it cannot be transcribed again")
    destination = fixed_destination(conn, meeting_id, None, settings)
    with store.transaction(conn):
        job = store.enqueue_job(
            conn,
            meeting_id,
            kind="redo",
            language=language,
            destination=destination,
            sound_from=str(sound_from) if sound_from else None,
        )
        store.update_meeting(conn, meeting_id, status="queued")
    return job


def _check_recorded(recorded: bool, meeting_id: int, what: str) -> None:
    if not recorded:
        raise ValueError(f"meeting {meeting_id} has no recording, so it has {what}")


def _check_processed(conn: sqlite3.Connection, meeting_id: int, what: str) -> None:
    active = store.latest_job(conn, meeting_id)
    if active is not None and active.kind in SIDE_JOB_KINDS and active.state in ("queued", "running"):
        raise ValueError(f"meeting {meeting_id} is answering a question; try again when it is done")
    latest = store.latest_job(conn, meeting_id, with_side_jobs=False)
    failed_rework = latest is not None and latest.state == "failed" and latest.kind != "process"
    if latest is None or (latest.state != "done" and not failed_rework):
        state = latest.state if latest else "not started"
        hint = "; retry it first" if state == "failed" else ""
        raise ValueError(f"meeting {meeting_id} {what} once processing is done (it is {state}{hint})")


def add_speaker_labels(
    conn: sqlite3.Connection,
    meeting_id: int,
    *,
    with_summary: bool = False,
    max_minutes: int | None = None,
    settings: Settings | None = None,
    other_voices: int | None = None,
    room_voices: int | None = None,
) -> Job:
    """Queue labelling of a processed meeting's audio, while that is still kept. other_voices is how many
    people to look for in the call, and room_voices how many shared the person's microphone; None finds
    the number.

    Labels and renames already there are kept where the same voice is found again. The summary is
    written again only with with_summary; earlier versions stay.
    """
    meeting = store.get_meeting(conn, meeting_id)
    _check_recorded(meeting.recorded, meeting_id, "no audio to label")
    _check_processed(conn, meeting_id, "can get speaker labels")
    tracks = [path for path in track_paths(meeting.audio_dir).values() if path.is_file()]
    if meeting.audio_deleted_at:
        raise ValueError(
            f"meeting {meeting_id}: the audio was deleted, so speaker labels can no longer be added"
        )
    if not tracks:
        raise ValueError(f"meeting {meeting_id} has no audio to label")
    try:
        minutes = max(audio_minutes(path) for path in tracks)
    except PipelineError as exc:
        raise ValueError(f"meeting {meeting_id}: {exc}") from None
    if max_minutes is not None and minutes > max_minutes:
        raise ValueError(
            f"meeting {meeting_id}: the audio is longer than the {max_minutes}-minute limit"
            " (speaker_labels_max_minutes)"
        )
    if with_summary and not store.has_transcript(conn, meeting_id):
        raise ValueError(f"meeting {meeting_id} has no transcript to summarize")
    destination = fixed_destination(conn, meeting_id, None, settings) if with_summary else None
    with store.transaction(conn):
        job = store.enqueue_job(
            conn, meeting_id, step="label", kind="label", with_summary=with_summary, destination=destination
        )
        store.update_meeting(
            conn, meeting_id, status="queued", other_voices=other_voices, room_voices=room_voices
        )
    return job


def remove_speaker_labels(conn: sqlite3.Connection, meeting_id: int) -> int:
    """Put the call's lines back under "others" and the microphone's under "me", and turn the meeting's
    labelling off. Needs no audio. Returns the number of lines changed."""
    meeting = store.get_meeting(conn, meeting_id)
    _check_recorded(meeting.recorded, meeting_id, "no speaker labels")
    latest = store.latest_job(conn, meeting_id)
    if latest is not None and latest.state in ("queued", "running"):
        raise ValueError(f"meeting {meeting_id} is being processed; try again when it is done")
    changed = store.clear_speaker_labels(conn, meeting_id)
    store.update_meeting(conn, meeting_id, label_speakers=False, labels_state=None, labels_reason=None)
    return changed


def check_can_compare(conn: sqlite3.Connection, meeting_id: int) -> None:
    """ValueError saying why the meeting's notes cannot be compared now."""
    meeting = store.get_meeting(conn, meeting_id)
    if meeting.status == "recording":
        raise ValueError(f"meeting {meeting_id} is recording; stop it first")
    latest = store.latest_job(conn, meeting_id)
    if latest is not None and latest.state in ("queued", "running"):
        raise ValueError(f"meeting {meeting_id} is being processed; try again when it is done")
    if meeting.recorded:
        _check_processed(conn, meeting_id, "can be compared")
    others = [(n.id, n.author, n.body_markdown) for n in store.list_other_notes(conn, meeting_id)]
    if len(label_notes(store.get_note(conn, meeting_id), others)) < 2:
        raise ValueError(f"meeting {meeting_id} needs at least two notes with text to compare")


def check_notes_fit(conn: sqlite3.Connection, meeting_id: int, input_limit: Callable[[int], int]) -> None:
    """CompareError when the notes alone do not fit the engine's input, as the run would find."""
    _, template = store.get_template(conn, "combine")
    others = [(n.id, n.author, n.body_markdown) for n in store.list_other_notes(conn, meeting_id)]
    build_request(template, label_notes(store.get_note(conn, meeting_id), others), [], input_limit)


def compare_notes(
    conn: sqlite3.Connection,
    meeting_id: int,
    engine: str | None = None,
    *,
    after_edit: bool = False,
    settings: Settings | None = None,
) -> Job:
    """Queue a comparison of the meeting's notes, with its transcript when it has one. Each run adds a
    version and never changes an earlier draft; after an edit the run must be asked for with
    after_edit, so the edited draft does not stop being the latest without the owner knowing."""
    check_can_compare(conn, meeting_id)
    previous = store.latest_comparison(conn, meeting_id)
    if previous is not None and previous.edited and not after_edit:
        raise ValueError(
            f"meeting {meeting_id}: the latest combined draft was edited; ask for a new version to keep"
            " it as an earlier version"
        )
    # Fixed now, so a later change of the meeting's engine cannot send the notes elsewhere.
    engine = engine or store.get_meeting(conn, meeting_id).engine
    with store.transaction(conn):
        job = store.enqueue_job(
            conn,
            meeting_id,
            step=COMPARE_STEP,
            engine=engine,
            kind="compare",
            compare_base=previous,
            destination=fixed_destination(conn, meeting_id, engine, settings),
        )
        store.update_meeting(conn, meeting_id, status="queued")
    return job


def check_can_apply_choices(conn: sqlite3.Connection, meeting_id: int, comparison: Comparison) -> None:
    """ValueError saying why the combined notes cannot be updated with this comparison's choices now."""
    latest = store.latest_comparison(conn, meeting_id)
    if latest is None or latest.id != comparison.id:
        raise ValueError("only the latest version of the combined notes can be updated with choices")
    chosen = applied_choices(store.comparison_choices(conn, comparison.id))
    if chosen == choices_from_json(comparison.choices_applied):
        if not chosen:
            raise ValueError("choose an answer for a disagreement first")
        raise ValueError("the combined notes already use these choices")
    meeting = store.get_meeting(conn, meeting_id)
    if meeting.status == "recording":
        raise ValueError(f"meeting {meeting_id} is recording; stop it first")
    job = store.latest_job(conn, meeting_id)
    if job is not None and job.state in ("queued", "running"):
        raise ValueError(f"meeting {meeting_id} is being processed; try again when it is done")


def apply_choices(
    conn: sqlite3.Connection,
    meeting_id: int,
    comparison: Comparison,
    engine: str | None = None,
    *,
    settings: Settings | None = None,
) -> Job:
    """Queue a job that writes the latest combined draft again with the owner's choices, as a new
    version. The choices and the draft are taken as they are now: a later edit stops the job."""
    check_can_apply_choices(conn, meeting_id, comparison)
    engine = engine or store.get_meeting(conn, meeting_id).engine
    chosen = applied_choices(store.comparison_choices(conn, comparison.id))
    with store.transaction(conn):
        job = store.enqueue_job(
            conn,
            meeting_id,
            step=COMPARE_STEP,
            engine=engine,
            kind="compare",
            compare_base=comparison,
            destination=fixed_destination(conn, meeting_id, engine, settings),
            compare_choices=choices_to_json(chosen),
        )
        store.update_meeting(conn, meeting_id, status="queued")
    return job


def check_can_ask(conn: sqlite3.Connection, meeting_id: int) -> None:
    """ValueError saying why the meeting cannot be asked about now."""
    meeting = store.get_meeting(conn, meeting_id)
    if meeting.status == "recording":
        raise ValueError(f"meeting {meeting_id} is recording; stop it first")
    latest = store.latest_job(conn, meeting_id)
    if latest is not None and latest.state in ("queued", "running"):
        if latest.kind in SIDE_JOB_KINDS:
            raise ValueError(f"meeting {meeting_id} is answering a question; ask again when it is done")
        raise ValueError(f"meeting {meeting_id} is being processed; try again when it is done")
    if meeting.recorded:
        _check_processed(conn, meeting_id, "can be asked about")
    if not store.has_transcript(conn, meeting_id) and not store.get_note(conn, meeting_id).strip():
        raise ValueError(f"meeting {meeting_id} has no transcript and no notes to answer from")


def _queue_ask(
    conn: sqlite3.Connection, meeting_id: int, engine: str | None, settings: Settings | None
) -> Job:
    # Fixed now, so a later change of the meeting's engine cannot send the question elsewhere.
    engine = engine or store.get_meeting(conn, meeting_id).engine
    destination = fixed_destination(conn, meeting_id, engine, settings)
    return store.enqueue_job(
        conn, meeting_id, step=ASK_STEP, engine=engine, kind="ask", destination=destination
    )


def ask_question(
    conn: sqlite3.Connection,
    meeting_id: int,
    question: str,
    engine: str | None = None,
    *,
    settings: Settings | None = None,
) -> tuple[Question, Job]:
    """Queue a question about the meeting. One at a time per meeting: the next waits for this answer,
    which uses the earlier ones as context."""
    text = clean_question(question)
    conn.execute("BEGIN IMMEDIATE")
    try:
        check_can_ask(conn, meeting_id)
        if store.count_questions(conn, meeting_id) >= MAX_QUESTIONS:
            raise ValueError(f"meeting {meeting_id} has {MAX_QUESTIONS} questions; delete some to ask more")
        # In one transaction with the question, so the worker never finds the job without it.
        job = _queue_ask(conn, meeting_id, engine, settings)
        added = store.add_question(conn, meeting_id, text, job.id)
        conn.execute("COMMIT")
    except BaseException:
        rollback(conn)
        raise
    return added, job


def retry_question(
    conn: sqlite3.Connection, meeting_id: int, question_id: int, *, settings: Settings | None = None
) -> tuple[Question, Job]:
    """Ask a failed question again with the engine it was asked with, at the address it has now.
    KeyError when there is no such question."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        question = store.get_question(conn, meeting_id, question_id)
        if question.state != "failed":
            raise ValueError(f"meeting {meeting_id}: question {question_id} did not fail")
        check_can_ask(conn, meeting_id)
        old = store.get_job(conn, question.job_id) if question.job_id is not None else None
        job = _queue_ask(conn, meeting_id, old.engine if old else None, settings)
        store.requeue_question(conn, question_id, job.id)
        if old is not None:
            store.delete_job(conn, old.id)
        conn.execute("COMMIT")
    except BaseException:
        rollback(conn)
        raise
    return store.get_question(conn, meeting_id, question_id), job


def delete_question(conn: sqlite3.Connection, meeting_id: int, question_id: int) -> None:
    """KeyError when there is no such question; ValueError while it is being answered. A question still
    waiting is taken out of the queue with its job, a failed one goes with its failed job."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        question = store.get_question(conn, meeting_id, question_id)
        job = store.get_job(conn, question.job_id) if question.job_id is not None else None
        if question.state == "pending" and job is not None and job.state == "running":
            raise ValueError(
                f"meeting {meeting_id}: question {question_id} is being answered; try again when it is done"
            )
        store.delete_question(conn, meeting_id, question_id)
        if job is not None and job.state in ("queued", "failed"):
            store.delete_job(conn, job.id)
        conn.execute("COMMIT")
    except BaseException:
        rollback(conn)
        raise


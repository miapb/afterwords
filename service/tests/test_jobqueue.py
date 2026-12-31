import ctypes
import itertools
import logging
import sqlite3
import threading
import time
from datetime import timedelta
from types import SimpleNamespace

import pytest

from fakes import (
    SECRET_SPEECH,
    SECRET_SUMMARY,
    T0,
    FakeEngine,
    FakeTranscriber,
    make_ctx,
    queue_meeting,
    summary_count,
)
from meetingnotes import jobqueue, pipeline, priority, store
from meetingnotes.core.summarize import SummarizeError
from meetingnotes.db.connection import connect
from meetingnotes.engines import EngineError
from meetingnotes.models import STEPS, Segment
from meetingnotes.pipeline import NoAudioError
from meetingnotes.transcribe import AudioFormatError


def runner(ctx, **kwargs):
    kwargs.setdefault("is_recording", lambda: False)
    kwargs.setdefault("set_low_priority", lambda low: None)
    return jobqueue.JobRunner(ctx, **kwargs)


def test_run_next_with_empty_queue_returns_false(conn):
    assert runner(make_ctx(conn)).run_next() is False


def test_full_run_end_to_end(conn, tmp_path):
    ctx = make_ctx(conn, retention=0)
    meeting, job = queue_meeting(conn, tmp_path / "a")
    assert runner(ctx).run_next() is True

    done = store.get_meeting(conn, meeting.id)
    assert done.status == "done"
    assert done.ended_at == "2026-03-02T08:59:00+00:00"
    assert done.audio_deleted_at is not None
    assert not (tmp_path / "a").exists()
    assert [(s.speaker, s.track) for s in store.get_segments(conn, meeting.id)] == [
        ("me", "mic"),
        ("others", "system"),
        ("me", "mic"),
    ]
    assert store.latest_summary(conn, meeting.id).body_markdown == SECRET_SUMMARY
    assert [step for step, _ in store.step_timings(conn, meeting.id)] == list(STEPS)
    assert all(seconds >= 0 for _, seconds in store.step_timings(conn, meeting.id))
    finished = store.get_job(conn, job.id)
    assert (finished.state, finished.progress, finished.error, finished.attempts) == ("done", 1.0, None, 1)
    assert runner(ctx).run_next() is False


def crash_at(conn, ctx, meeting_id, job_id, step):
    """Run the steps before `step` as a crashed run would have, and leave the job running there."""
    for earlier in STEPS[: STEPS.index(step)]:
        pipeline.STEP_FUNCTIONS[earlier](ctx, meeting_id, lambda p: None)
    store.update_job(conn, job_id, state="running", step=step, progress=0.4)
    store.update_meeting(conn, meeting_id, status="processing")


@pytest.mark.parametrize("step", STEPS)
def test_resume_after_crash_runs_only_the_remaining_steps(conn, tmp_path, step):
    transcriber, engine = FakeTranscriber(), FakeEngine()
    ctx = make_ctx(conn, transcriber, engine, retention=0)
    meeting, job = queue_meeting(conn, tmp_path / "a")
    crash_at(conn, ctx, meeting.id, job.id, step)
    transcriber.calls.clear()
    engine.calls.clear()

    assert runner(ctx).run_next() is True

    index = STEPS.index(step)
    assert [s for s, _ in store.step_timings(conn, meeting.id)] == list(STEPS[index:])
    assert len(transcriber.calls) == (2 if step == "transcribe" else 0)
    assert len(engine.calls) == (1 if index <= STEPS.index("summarize") else 0)
    assert store.get_job(conn, job.id).state == "done"
    assert store.get_meeting(conn, meeting.id).status == "done"
    assert summary_count(conn, meeting.id) == 1
    assert [s.speaker for s in store.get_segments(conn, meeting.id)] == ["me", "others", "me"]


def test_crash_after_summary_was_stored_does_not_add_a_second(conn, tmp_path):
    engine = FakeEngine()
    ctx = make_ctx(conn, engine=engine)
    meeting, job = queue_meeting(conn, tmp_path / "a")
    crash_at(conn, ctx, meeting.id, job.id, "summarize")
    pipeline.summarize(ctx, meeting.id, lambda p: None)
    runner(ctx).run_next()
    assert summary_count(conn, meeting.id) == 1
    assert len(engine.calls) == 1


def test_a_failed_job_does_not_block_the_next(conn, tmp_path):
    ctx = make_ctx(conn)
    broken, broken_job = queue_meeting(conn, tmp_path / "broken", tracks=())
    good, good_job = queue_meeting(conn, tmp_path / "good")
    jobs = runner(ctx)

    assert jobs.run_next() is True
    failed = store.get_job(conn, broken_job.id)
    assert (failed.state, failed.step) == ("failed", "transcribe")
    assert failed.error.startswith("NoAudioError: ")
    assert store.get_meeting(conn, broken.id).status == "failed"

    assert jobs.run_next() is True
    assert store.get_job(conn, good_job.id).state == "done"
    assert store.get_meeting(conn, good.id).status == "done"
    assert jobs.run_next() is False


def test_error_is_short_and_keeps_the_failed_step(conn, tmp_path):
    ctx = make_ctx(conn, engine=FakeEngine(error=EngineError("x" * 5000)))
    meeting, job = queue_meeting(conn, tmp_path / "a")
    runner(ctx).run_next()
    failed = store.get_job(conn, job.id)
    assert failed.step == "summarize"
    assert failed.error.startswith("EngineError: xxx")
    assert len(failed.error) <= jobqueue.MAX_ERROR_CHARS
    assert [s for s, _ in store.step_timings(conn, meeting.id)] == ["transcribe", "label", "merge"]


def test_error_text_without_message_is_the_class_name():
    assert jobqueue.error_text(EngineError()) == "EngineError"


def test_a_foreign_error_is_stored_as_its_class_name_only(conn, tmp_path):
    ctx = make_ctx(conn, engine=FakeEngine(error=RuntimeError(f"bad reply: {SECRET_SPEECH}")))
    _, job = queue_meeting(conn, tmp_path / "a")
    runner(ctx).run_next()
    assert store.get_job(conn, job.id).error == "RuntimeError"


@pytest.mark.parametrize(
    "exc",
    [
        RuntimeError(f"failed on {SECRET_SPEECH}"),
        OSError(2, "No such file", r"C:\Users\someone\AppData\Local\MeetingNotes\audio\1\mic.wav"),
        ValueError("transcript said: " + SECRET_SPEECH),
        KeyError("x"),
    ],
)
def test_error_text_of_other_exceptions_is_only_the_class_name(exc):
    assert jobqueue.error_text(exc) == type(exc).__name__


def test_error_text_keeps_the_message_of_our_own_errors():
    assert jobqueue.error_text(NoAudioError("meeting 3 has no audio tracks")) == (
        "NoAudioError: meeting 3 has no audio tracks"
    )
    audio = jobqueue.error_text(AudioFormatError("mic.wav: expected 16000 Hz"))
    assert audio == "AudioFormatError: mic.wav: expected 16000 Hz"
    assert jobqueue.error_text(SummarizeError("transcript is empty")) == "SummarizeError: transcript is empty"


@pytest.mark.parametrize(
    "path",
    [
        r"C:\Users\someone\.ollama\models\blobs\sha256-abc",
        "C:/Users/someone/.ollama/models",
        r"\\server\share\someone\model.bin",
        "/home/someone/.ollama/models/blobs/sha256-abc",
    ],
)
def test_error_text_removes_paths_from_engine_messages(path):
    text = jobqueue.error_text(EngineError(f"Ollama returned HTTP 500: error loading model {path} (bad)"))
    assert "someone" not in text
    assert text == "EngineError: Ollama returned HTTP 500: error loading model <path> (bad)"


def test_error_text_keeps_urls_and_model_names():
    message = "Ollama is not running at http://127.0.0.1:11434. Run `ollama pull qwen3:8b/x` first."
    assert jobqueue.error_text(EngineError(message)) == f"EngineError: {message}"


def test_unknown_step_fails_the_job(conn, tmp_path):
    ctx = make_ctx(conn)
    meeting, job = queue_meeting(conn, tmp_path / "a")
    store.update_job(conn, job.id, step="index")
    runner(ctx).run_next()
    assert store.get_job(conn, job.id).state == "failed"
    assert store.get_meeting(conn, meeting.id).status == "failed"


def test_retry_requeues_at_the_failed_step(conn, tmp_path):
    transcriber, engine = FakeTranscriber(), FakeEngine(error=RuntimeError("engine down"))
    ctx = make_ctx(conn, transcriber, engine)
    meeting, job = queue_meeting(conn, tmp_path / "a")
    runner(ctx).run_next()
    assert store.get_job(conn, job.id).state == "failed"

    requeued = jobqueue.retry(conn, meeting.id)
    assert (requeued.id, requeued.state, requeued.step) == (job.id, "queued", "summarize")
    assert (requeued.error, requeued.attempts) == (None, 0)
    assert store.get_meeting(conn, meeting.id).status == "queued"

    engine.error = None
    runner(ctx).run_next()
    assert store.get_job(conn, job.id).state == "done"
    assert len(transcriber.calls) == 2
    assert summary_count(conn, meeting.id) == 1


def test_retry_refuses_a_job_that_did_not_fail(conn, tmp_path):
    meeting, _ = queue_meeting(conn, tmp_path / "a")
    with pytest.raises(ValueError):
        jobqueue.retry(conn, meeting.id)
    other = store.create_meeting(conn, title="none", space="work", engine="ollama")
    with pytest.raises(ValueError):
        jobqueue.retry(conn, other.id)


def test_one_track_meeting_runs_through(conn, tmp_path):
    ctx = make_ctx(conn)
    meeting, job = queue_meeting(conn, tmp_path / "a", tracks=("system",))
    runner(ctx).run_next()
    assert store.get_job(conn, job.id).state == "done"
    assert [s.speaker for s in store.get_segments(conn, meeting.id)] == ["others"]


def test_meeting_without_speech_is_done_without_summary(conn, tmp_path):
    engine = FakeEngine()
    ctx = make_ctx(conn, FakeTranscriber(segments={}), engine)
    meeting, job = queue_meeting(conn, tmp_path / "a")
    runner(ctx).run_next()
    assert store.get_job(conn, job.id).state == "done"
    assert store.get_meeting(conn, meeting.id).status == "done"
    assert store.latest_summary(conn, meeting.id) is None
    assert engine.calls == []


def progress_writes(conn, tmp_path, monkeypatch, *, reports: int, every_s: float) -> int:
    """How often progress is written, when the transcriber reports it this often a track, every_s apart."""
    clock = itertools.count(0.0, every_s)
    monkeypatch.setattr(
        jobqueue, "time", SimpleNamespace(monotonic=lambda: next(clock), perf_counter=time.perf_counter)
    )
    ctx = make_ctx(conn, FakeTranscriber(progress_steps=reports))
    queue_meeting(conn, tmp_path / "a")
    writes: list[str] = []

    def trace(sql: str) -> None:
        if sql.startswith("UPDATE jobs SET progress"):
            writes.append(sql)

    conn.set_trace_callback(trace)
    runner(ctx).run_next()
    conn.set_trace_callback(None)
    return len(writes)


def test_progress_writes_are_throttled(conn, tmp_path, monkeypatch):
    writes = progress_writes(conn, tmp_path, monkeypatch, reports=5000, every_s=0.0)
    # 1 / delta writes for the long transcription, plus one at the end of each other step.
    assert 0 <= writes - 1 / jobqueue.PROGRESS_WRITE_DELTA <= len(STEPS)


def test_slow_progress_is_written_every_second(conn, tmp_path, monkeypatch):
    writes = progress_writes(conn, tmp_path, monkeypatch, reports=5000, every_s=jobqueue.PROGRESS_WRITE_S / 4)
    # Every fourth report of each of the two tracks.
    assert writes == pytest.approx(2 * 5000 / 4, rel=0.01)


def test_priority_drops_while_recording_and_returns_after(conn, tmp_path):
    recording = {"on": False}
    calls: list[bool] = []

    def start_recording(track):
        recording["on"] = True

    def stop_recording():
        recording["on"] = False

    ctx = make_ctx(conn, FakeTranscriber(hook=start_recording), FakeEngine(hook=stop_recording))
    queue_meeting(conn, tmp_path / "a")
    jobs = runner(ctx, is_recording=lambda: recording["on"], set_low_priority=calls.append)
    jobs.run_next()
    assert calls == [True, False]


def test_default_recording_check_reads_meeting_status(conn, tmp_path):
    calls: list[bool] = []
    ctx = make_ctx(conn)
    queue_meeting(conn, tmp_path / "a")
    store.create_meeting(conn, title="live", space="work", engine="ollama")
    jobqueue.JobRunner(ctx, set_low_priority=calls.append).run_next()
    assert calls == [True]


def test_run_forever_processes_jobs_until_stopped(conn, tmp_path):
    ctx = make_ctx(conn)
    meeting, job = queue_meeting(conn, tmp_path / "a")
    stop = threading.Event()
    worker = threading.Thread(target=runner(ctx).run_forever, args=(stop,), kwargs={"idle_seconds": 0.01})
    worker.start()
    # The worker thread owns conn; a connection shared between threads mixes their reads.
    watcher = connect(tmp_path / "test.db")
    deadline = time.monotonic() + 10
    while store.get_job(watcher, job.id).state != "done" and time.monotonic() < deadline:
        time.sleep(0.01)
    watcher.close()
    stop.set()
    worker.join(timeout=5)
    assert not worker.is_alive()
    assert store.get_meeting(conn, meeting.id).status == "done"


def test_logs_never_contain_transcript_or_summary_text(conn, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    ctx = make_ctx(conn)
    queue_meeting(conn, tmp_path / "a")
    store.save_note(conn, 1, "private note")
    runner(ctx).run_next()
    assert SECRET_SPEECH not in caplog.text
    assert SECRET_SUMMARY not in caplog.text
    assert "private note" not in caplog.text
    assert "step summarize took" in caplog.text


class FakeFunction:
    def __init__(self, name, result, calls):
        self.name, self.result, self.calls = name, result, calls

    def __call__(self, *args):
        self.calls.append((self.name, *args))
        return self.result


class FakeKernel32:
    """Stands in for kernel32 so the test never changes the priority of the pytest process."""

    def __init__(self, ok=True):
        self.calls: list[tuple] = []
        self.GetCurrentProcess = FakeFunction("GetCurrentProcess", "process-handle", self.calls)
        self.SetPriorityClass = FakeFunction("SetPriorityClass", 1 if ok else 0, self.calls)


def fake_kernel32(monkeypatch, kernel32):
    monkeypatch.setattr(priority.sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "WinDLL", lambda name, use_last_error=False: kernel32, raising=False)
    monkeypatch.setattr(ctypes, "get_last_error", lambda: 5, raising=False)


def test_set_low_priority_passes_the_priority_class_to_the_current_process(monkeypatch):
    kernel32 = FakeKernel32()
    fake_kernel32(monkeypatch, kernel32)
    priority.set_low_priority(True)
    priority.set_low_priority(False)
    assert [c for c in kernel32.calls if c[0] == "SetPriorityClass"] == [
        ("SetPriorityClass", "process-handle", priority.BELOW_NORMAL_PRIORITY_CLASS),
        ("SetPriorityClass", "process-handle", priority.NORMAL_PRIORITY_CLASS),
    ]


def test_set_low_priority_logs_a_refusal_instead_of_raising(monkeypatch, caplog):
    fake_kernel32(monkeypatch, FakeKernel32(ok=False))
    priority.set_low_priority(True)
    assert "SetPriorityClass failed" in caplog.text


def test_set_low_priority_does_nothing_off_windows(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("kernel32 must not be loaded")

    monkeypatch.setattr(priority.sys, "platform", "linux")
    monkeypatch.setattr(ctypes, "WinDLL", refuse, raising=False)
    priority.set_low_priority(True)


def test_each_start_counts_an_attempt(conn, tmp_path):
    ctx = make_ctx(conn)
    meeting, job = queue_meeting(conn, tmp_path / "a")
    crash_at(conn, ctx, meeting.id, job.id, "merge")
    store.update_job(conn, job.id, attempts=1)
    runner(ctx).run_next()
    finished = store.get_job(conn, job.id)
    assert (finished.state, finished.attempts) == ("done", 2)


def test_a_job_that_kept_killing_the_process_is_failed_and_the_queue_moves_on(conn, tmp_path):
    transcriber = FakeTranscriber()
    ctx = make_ctx(conn, transcriber)
    stuck, stuck_job = queue_meeting(conn, tmp_path / "stuck")
    good, good_job = queue_meeting(conn, tmp_path / "good")
    store.update_job(conn, stuck_job.id, state="running", step="transcribe", attempts=jobqueue.MAX_ATTEMPTS)
    jobs = runner(ctx)

    assert jobs.run_next() is True
    failed = store.get_job(conn, stuck_job.id)
    assert (failed.state, failed.step) == ("failed", "transcribe")
    assert f"after {jobqueue.MAX_ATTEMPTS} attempts" in failed.error
    assert store.get_meeting(conn, stuck.id).status == "failed"
    assert transcriber.calls == []

    assert jobs.run_next() is True
    assert store.get_job(conn, good_job.id).state == "done"

    requeued = jobqueue.retry(conn, stuck.id)
    assert (requeued.state, requeued.attempts) == ("queued", 0)
    assert jobs.run_next() is True
    assert store.get_job(conn, stuck_job.id).state == "done"


@pytest.mark.parametrize("ended_before", [0, 1, 2])
def test_only_the_last_try_leaves_the_graphics_card_alone(conn, tmp_path, ended_before):
    class OnGraphics(FakeTranscriber):
        used = "graphics"

        def use_processor(self):
            self.used = "processor"

    transcriber = OnGraphics()
    _, job = queue_meeting(conn, tmp_path / "a")
    store.update_job(conn, job.id, state="running", attempts=ended_before)
    runner(make_ctx(conn, transcriber)).run_next()
    assert store.get_job(conn, job.id).state == "done"
    assert transcriber.used == ("processor" if ended_before == 2 else "graphics")


def test_an_interrupted_step_gives_its_attempt_back_and_resumes(conn, tmp_path):
    def interrupt(track):
        raise KeyboardInterrupt

    ctx = make_ctx(conn, FakeTranscriber(hook=interrupt))
    meeting, job = queue_meeting(conn, tmp_path / "a")
    with pytest.raises(KeyboardInterrupt):
        runner(ctx).run_next()
    left = store.get_job(conn, job.id)
    assert (left.state, left.step, left.attempts) == ("running", "transcribe", 0)
    assert not conn.in_transaction

    runner(make_ctx(conn)).run_next()
    assert store.get_job(conn, job.id).state == "done"


def test_run_forever_deletes_due_audio_while_the_queue_is_empty(conn, tmp_path):
    ctx = make_ctx(conn)
    folder = tmp_path / "a"
    meeting, job = queue_meeting(conn, folder)
    runner(ctx).run_next()
    assert (folder / "mic.wav").exists()

    ctx.now = lambda: T0 + timedelta(hours=25)
    stop = threading.Event()
    worker = threading.Thread(target=runner(ctx).run_forever, args=(stop,), kwargs={"idle_seconds": 0.01})
    worker.start()
    deadline = time.monotonic() + 10
    while folder.exists() and time.monotonic() < deadline:
        time.sleep(0.01)
    stop.set()
    worker.join(timeout=5)
    assert not folder.exists()
    assert store.get_meeting(conn, meeting.id).audio_deleted_at is not None


def test_redo_summary_queues_from_summarize_and_keeps_the_first_version(conn, tmp_path):
    claude = FakeEngine(reply="second")
    engines = {"ollama": FakeEngine(reply="first"), "claude_api": claude}
    ctx = make_ctx(conn)
    ctx.engine_for = lambda name: engines[name]
    meeting, _ = queue_meeting(conn, tmp_path / "a")
    runner(ctx).run_next()
    store.save_note(conn, meeting.id, "NOTE-POINT")

    job = jobqueue.redo_summary(conn, meeting.id, "claude_api")
    assert (job.step, job.state, job.engine) == ("summarize", "queued", "claude_api")
    assert store.get_meeting(conn, meeting.id).status == "queued"
    runner(ctx).run_next()

    assert [s.body_markdown for s in store.list_summaries(conn, meeting.id)] == ["second", "first"]
    assert store.get_meeting(conn, meeting.id).engine == "ollama"
    assert store.get_meeting(conn, meeting.id).status == "done"
    assert "NOTE-POINT" in claude.users[-1]
    assert [step for step, _ in store.step_timings(conn, meeting.id)][-2:] == ["summarize", "cleanup"]


def test_redo_summary_needs_a_done_job_and_a_transcript(conn, tmp_path):
    ctx = make_ctx(conn)
    meeting, _ = queue_meeting(conn, tmp_path / "a")
    with pytest.raises(ValueError, match="it is queued"):
        jobqueue.redo_summary(conn, meeting.id)
    ctx.transcriber = FakeTranscriber(segments={})
    runner(ctx).run_next()
    with pytest.raises(ValueError, match="no transcript"):
        jobqueue.redo_summary(conn, meeting.id)
    with pytest.raises(KeyError):
        jobqueue.redo_summary(conn, 99)
    unstarted = store.create_meeting(conn, title="x", space="work", engine="ollama")
    with pytest.raises(ValueError, match="not started"):
        jobqueue.redo_summary(conn, unstarted.id)


def test_redo_summary_is_refused_after_a_failed_job(conn, tmp_path):
    ctx = make_ctx(conn, engine=FakeEngine(error=EngineError("engine down")))
    meeting, _ = queue_meeting(conn, tmp_path / "a")
    runner(ctx).run_next()
    with pytest.raises(ValueError, match="failed; retry it first"):
        jobqueue.redo_summary(conn, meeting.id)


def test_redo_summary_treats_whitespace_only_text_as_no_transcript(conn, tmp_path):
    ctx = make_ctx(conn, transcriber=FakeTranscriber(segments={"mic": [Segment(0, 1000, "  \n ", "mic")]}))
    meeting, _ = queue_meeting(conn, tmp_path / "a", tracks=("mic",))
    runner(ctx).run_next()
    assert store.latest_job(conn, meeting.id).state == "done"
    with pytest.raises(ValueError, match="no transcript"):
        jobqueue.redo_summary(conn, meeting.id)


def test_a_failed_redo_keeps_the_meeting_done_and_retry_runs_it_again(conn, tmp_path):
    engine = FakeEngine(reply="first")
    ctx = make_ctx(conn, engine=engine)
    meeting, _ = queue_meeting(conn, tmp_path / "a")
    runner(ctx).run_next()

    engine.error = EngineError("Ollama is not running")
    redo = jobqueue.redo_summary(conn, meeting.id)
    runner(ctx).run_next()
    failed = store.get_job(conn, redo.id)
    assert (failed.state, failed.kind, failed.step) == ("failed", "redo", "summarize")
    assert failed.error == "EngineError: Ollama is not running"
    assert store.get_meeting(conn, meeting.id).status == "done"
    assert [s.body_markdown for s in store.list_summaries(conn, meeting.id)] == ["first"]

    engine.error = None
    engine.reply = "second"
    again = jobqueue.retry(conn, meeting.id)
    assert (again.id, again.state, again.kind) == (redo.id, "queued", "redo")
    runner(ctx).run_next()
    assert [s.body_markdown for s in store.list_summaries(conn, meeting.id)] == ["second", "first"]
    assert store.get_meeting(conn, meeting.id).status == "done"


def test_a_new_redo_is_allowed_after_a_failed_redo(conn, tmp_path):
    engines = {"ollama": FakeEngine(reply="first"), "claude_api": FakeEngine(error=EngineError("no key"))}
    ctx = make_ctx(conn)
    ctx.engine_for = lambda name: engines[name]
    meeting, _ = queue_meeting(conn, tmp_path / "a")
    runner(ctx).run_next()
    failed = jobqueue.redo_summary(conn, meeting.id, "claude_api")
    runner(ctx).run_next()
    assert store.get_job(conn, failed.id).state == "failed"

    engines["ollama"].reply = "second"
    again = jobqueue.redo_summary(conn, meeting.id, "ollama")
    assert (again.state, again.kind, again.engine) == ("queued", "redo", "ollama")
    assert again.id != failed.id
    with pytest.raises(ValueError, match="it is queued"):
        jobqueue.redo_summary(conn, meeting.id)
    runner(ctx).run_next()
    assert [s.body_markdown for s in store.list_summaries(conn, meeting.id)] == ["second", "first"]


def test_a_failed_first_run_still_fails_the_meeting(conn, tmp_path):
    ctx = make_ctx(conn, engine=FakeEngine(error=EngineError("down")))
    meeting, _ = queue_meeting(conn, tmp_path / "a")
    runner(ctx).run_next()
    assert store.get_meeting(conn, meeting.id).status == "failed"


def test_before_job_runs_only_when_there_is_a_job(conn, tmp_path):
    calls = []
    ctx = make_ctx(conn)
    assert runner(ctx, before_job=lambda: calls.append(1)).run_next() is False
    queue_meeting(conn, tmp_path / "a")
    assert runner(ctx, before_job=lambda: calls.append(1)).run_next() is True
    assert calls == [1]


def test_a_failed_job_and_its_meeting_status_are_written_together(conn, tmp_path):
    engines = {"ollama": FakeEngine(reply="first"), "claude_api": FakeEngine(error=EngineError("down"))}
    ctx = make_ctx(conn)
    ctx.engine_for = lambda name: engines[name]
    meeting, _ = queue_meeting(conn, tmp_path / "a")
    runner(ctx).run_next()
    redo = jobqueue.redo_summary(conn, meeting.id, "claude_api")

    other = connect(tmp_path / "test.db")
    other.execute("PRAGMA busy_timeout = 0")
    seen = []
    update_meeting = store.update_meeting

    def between(c, meeting_id, **fields):
        if fields.get("status") == "processing":
            return update_meeting(c, meeting_id, **fields)
        # Between the job write and the meeting write: another request sees neither and cannot write.
        seen.append(store.get_job(other, redo.id).state)
        with pytest.raises(ValueError, match="it is running"):
            jobqueue.redo_summary(other, meeting_id)
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            other.execute("UPDATE meetings SET status = 'queued' WHERE id = ?", (meeting_id,))
        update_meeting(c, meeting_id, **fields)

    jobqueue.store.update_meeting = between
    try:
        runner(ctx).run_next()
    finally:
        jobqueue.store.update_meeting = update_meeting
    other.close()
    assert seen == ["running"]
    assert store.get_job(conn, redo.id).state == "failed"
    assert store.get_meeting(conn, meeting.id).status == "done"


# Stopping a transcription


def stopping_ctx(conn, tmp_path, when):
    """The person stops during the call on this track (the tracks run mic first)."""

    def hook(track):
        if track == when:
            jobqueue.stop_transcription(conn, 1)

    return make_ctx(conn, transcriber=FakeTranscriber(hook=hook))


@pytest.mark.parametrize("when", ["mic", "system"])
def test_a_stopped_transcription_keeps_the_audio_and_starts_again_on_retry(conn, tmp_path, when):
    ctx = stopping_ctx(conn, tmp_path, when)
    meeting, job = queue_meeting(conn, tmp_path)
    assert runner(ctx).run_next()

    stopped = store.get_job(conn, job.id)
    after = store.get_meeting(conn, meeting.id)
    assert (stopped.state, stopped.step, stopped.error) == ("failed", "transcribe", jobqueue.STOPPED)
    assert (after.status, after.audio_delete_after) == ("failed", None)
    assert not runner(ctx).run_next()

    ctx.transcriber.hook = None
    jobqueue.retry(conn, meeting.id)
    assert runner(ctx).run_next()
    assert store.get_job(conn, job.id).state == "done"
    assert store.get_meeting(conn, meeting.id).status == "done"


def test_a_transcription_stopped_as_it_finishes_keeps_the_audio(conn, tmp_path):
    ctx = make_ctx(conn)
    meeting, job = queue_meeting(conn, tmp_path)
    now = ctx.now

    def stop_at_the_end():
        # Read for the day the audio may go, after both tracks; also before and after the step.
        if store.get_job(conn, job.id).state == "running" and store.has_transcript(conn, meeting.id):
            jobqueue.stop_transcription(conn, meeting.id)
        return now()

    ctx.now = stop_at_the_end
    runner(ctx).run_next()
    assert store.get_job(conn, job.id).error == jobqueue.STOPPED
    assert store.get_meeting(conn, meeting.id).audio_delete_after is None


def test_stopping_and_starting_again_at_once_runs_it_afresh(conn, tmp_path):
    first = []

    def hook(track):
        if not first:
            first.append(track)
            jobqueue.stop_transcription(conn, 1)
            jobqueue.retry(conn, 1)

    ctx = make_ctx(conn, transcriber=FakeTranscriber(hook=hook))
    _, job = queue_meeting(conn, tmp_path)
    jobs = runner(ctx)
    assert jobs.run_next()
    assert store.get_job(conn, job.id).state == "queued"
    assert jobs.run_next()
    assert store.get_job(conn, job.id).state == "done"


def test_an_error_after_a_stop_does_not_hide_the_stop(conn, tmp_path):
    def hook(track):
        jobqueue.stop_transcription(conn, 1)
        raise RuntimeError("driver reset")

    ctx = make_ctx(conn, transcriber=FakeTranscriber(hook=hook))
    _, job = queue_meeting(conn, tmp_path)
    runner(ctx).run_next()
    assert store.get_job(conn, job.id).error == jobqueue.STOPPED


def test_a_meeting_deleted_after_a_stop_ends_the_run_quietly(conn, tmp_path):
    def hook(track):
        jobqueue.stop_transcription(conn, 1)
        store.delete_meeting(conn, 1)

    ctx = make_ctx(conn, transcriber=FakeTranscriber(hook=hook))
    queue_meeting(conn, tmp_path)
    assert runner(ctx).run_next()
    assert store.latest_job(conn, 1) is None


def test_a_waiting_transcription_can_be_stopped_but_not_a_later_step(conn, tmp_path):
    meeting, job = queue_meeting(conn, tmp_path)
    jobqueue.stop_transcription(conn, meeting.id)
    assert store.get_job(conn, job.id).state == "failed"
    with pytest.raises(ValueError, match="not being transcribed"):
        jobqueue.stop_transcription(conn, meeting.id)
    store.update_job(conn, job.id, state="running", step="summarize")
    with pytest.raises(ValueError, match="not being transcribed"):
        jobqueue.stop_transcription(conn, meeting.id)


def go_on(ctx, **kwargs):
    """A worker's run in a new process: True when it asks for another one, False when the queue is empty."""
    stop = threading.Event()
    worker = runner(ctx, starts_again=True, **kwargs)
    worker._transcribe_live = lambda: stop.set()
    return worker.run_forever(stop, 0.0)


def test_a_model_on_this_pc_writes_in_a_process_that_never_held_the_speech_model(conn, tmp_path):
    transcriber, engine = FakeTranscriber(), FakeEngine()
    ctx = make_ctx(conn, transcriber, engine)
    meeting, job = queue_meeting(conn, tmp_path / "a")
    assert go_on(ctx) is True
    left = store.get_job(conn, job.id)
    # No try is lost.
    assert (left.state, left.step, left.attempts) == ("queued", "summarize", 0)
    assert store.has_transcript(conn, meeting.id) and engine.calls == []
    heard = len(transcriber.calls)
    assert go_on(ctx) is False
    assert store.get_job(conn, job.id).state == "done"
    assert len(transcriber.calls) == heard


def test_a_service_needs_no_new_process(conn, tmp_path):
    ctx = make_ctx(conn)
    meeting, job = queue_meeting(conn, tmp_path / "a")
    store.update_meeting(conn, meeting.id, engine="claude_api")
    assert go_on(ctx) is False
    assert store.get_job(conn, job.id).state == "done"


def test_a_worker_that_nobody_starts_again_does_it_all(conn, tmp_path):
    _, job = queue_meeting(conn, tmp_path / "a")
    assert runner(make_ctx(conn)).run_next() is True
    assert store.get_job(conn, job.id).state == "done"


@pytest.mark.parametrize("why", ["recording", "download"])
def test_no_new_process_while_something_would_be_lost_with_the_old_one(conn, tmp_path, why):
    class Fetching:
        def diarize(self, audio_path, *, on_progress=None, speakers=None): ...

        def fetch_ahead(self): ...

        def is_fetching(self):
            return why == "download"

        def wait_for_model(self, on_progress, seconds): ...

    _, job = queue_meeting(conn, tmp_path / "a")
    ctx = make_ctx(conn, diarizer=Fetching())
    assert go_on(ctx, is_recording=lambda: why == "recording") is False
    assert store.get_job(conn, job.id).state == "done"


def test_two_meetings_are_each_transcribed_once(conn, tmp_path):
    transcriber = FakeTranscriber()
    ctx = make_ctx(conn, transcriber)
    jobs = [queue_meeting(conn, tmp_path / name)[1] for name in ("a", "b")]
    # The older one waits behind the newer one, as after a retry.
    store.update_job(conn, jobs[1].id, state="running")
    assert [go_on(ctx) for _ in range(3)] == [True, True, False]
    assert [store.get_job(conn, job.id).state for job in jobs] == ["done", "done"]
    assert len(transcriber.calls) == 4

import io
import json
import logging
import shutil
import threading
import time

import pytest

from fakes import (
    SECRET_SPEECH,
    SECRET_SUMMARY,
    FakeEngine,
    FakeTranscriber,
    crashed_wav,
    make_deps,
    queue_wav_meeting,
    write_wav,
)
from meetingnotes import app, cli, store
from meetingnotes.app import AudioUnavailableError
from meetingnotes.config import ENV_DATA_DIR
from meetingnotes.recorder import room
from meetingnotes.worker_process import EXIT_GOES_ON


class FakeStdin:
    """Lines as if typed; then Enter, or Ctrl+C when interrupt is set."""

    def __init__(self, lines, interrupt=False):
        self.lines = list(lines)
        self.interrupt = interrupt

    def readline(self):
        if self.lines:
            return self.lines.pop(0)
        if self.interrupt:
            raise KeyboardInterrupt
        return ""


def run(deps, *argv, stdin=None):
    out = io.StringIO()
    code = cli.main(list(argv), deps=deps, stdin=stdin or FakeStdin([]), out=out)
    return code, out.getvalue()


def wavs(tmp_path, **kwargs):
    return str(write_wav(tmp_path / "mic.wav", **kwargs)), str(write_wav(tmp_path / "system.wav", **kwargs))


def meetings(deps):
    conn = deps.connect()
    try:
        return store.list_meetings(conn)
    finally:
        conn.close()


def test_import_process_list_show_end_to_end(deps, tmp_path):
    mic, system = wavs(tmp_path, seconds=2.0)
    code, out = run(
        deps, "import", mic, system, "--title", "Planning", "--space", "work", "--no-label-speakers"
    )
    assert code == 0
    assert "Imported as meeting 1 (mic + system, 00:00:02)" in out
    assert "Time per step:" in out and "total" in out
    assert "meetingnotes show 1" in out

    code, out = run(deps, "list")
    assert code == 0
    assert "Planning" in out and "work" in out and "done" in out and "00:00:02" in out

    code, out = run(deps, "show", "1", "--transcript", "--timings")
    assert code == 0
    assert SECRET_SUMMARY in out
    assert f"me: {SECRET_SPEECH}" in out and f"others: {SECRET_SPEECH}" in out
    for step in ("transcribe", "label", "merge", "summarize", "cleanup", "total"):
        assert step in out


def test_a_meeting_gets_its_speakers_without_asking_for_them(deps, tmp_path):
    mic, system = wavs(tmp_path, seconds=2.0)
    assert run(deps, "import", mic, system)[0] == 0
    [meeting] = meetings(deps)
    assert (meeting.status, meeting.labels_state) == ("done", "done")
    assert "Speaker 1: " in run(deps, "show", "1", "--transcript")[1]


def test_import_copies_the_files_into_the_meeting_folder(deps, tmp_path):
    mic, system = wavs(tmp_path)
    code, _ = run(deps, "import", mic, system, "--no-process")
    assert code == 0
    folder = deps.audio_dir_for(1)
    assert (folder / "mic.wav").read_bytes() == (tmp_path / "mic.wav").read_bytes()
    assert (folder / "system.wav").is_file()
    assert (tmp_path / "mic.wav").is_file()


def test_import_one_file_is_a_mic_only_meeting(deps, tmp_path):
    mic, _ = wavs(tmp_path)
    code, out = run(deps, "import", mic, "--no-process")
    assert code == 0 and "(mic, " in out
    folder = deps.audio_dir_for(1)
    assert (folder / "mic.wav").is_file() and not (folder / "system.wav").exists()


def test_import_system_only_stores_the_system_track(deps, tmp_path):
    mic, _ = wavs(tmp_path)
    code, _ = run(deps, "import", mic, "--system-only", "--no-process")
    assert code == 0
    folder = deps.audio_dir_for(1)
    assert (folder / "system.wav").is_file() and not (folder / "mic.wav").exists()


def test_import_dates_the_meeting_by_the_file(deps, tmp_path):
    mic, _ = wavs(tmp_path, seconds=3.0)
    run(deps, "import", mic, "--no-process")
    meeting = meetings(deps)[0]
    assert meeting.status == "queued"
    assert meeting.started_at < meeting.ended_at


@pytest.mark.parametrize(
    "kwargs, message",
    [
        ({"rate": 44_100}, "44100 Hz"),
        ({"channels": 2}, "2 channel"),
        ({"fmt": "FLAC"}, "got FLAC"),
    ],
)
def test_import_refuses_a_wrong_format(deps, tmp_path, capsys, kwargs, message):
    path = write_wav(tmp_path / "in.wav", **kwargs)
    code, _ = run(deps, "import", str(path))
    assert code == 2
    err = capsys.readouterr().err
    assert message in err and "ffmpeg" in err
    assert meetings(deps) == []


def test_import_refuses_a_file_that_is_not_audio(deps, tmp_path, capsys):
    path = tmp_path / "notes.wav"
    path.write_text("not audio", encoding="utf-8")
    assert run(deps, "import", str(path))[0] == 2
    assert "not a readable audio file" in capsys.readouterr().err


def test_import_refuses_a_missing_file(deps, tmp_path, capsys):
    assert run(deps, "import", str(tmp_path / "gone.wav"))[0] == 2
    assert "file not found" in capsys.readouterr().err


def test_import_system_only_takes_one_file(deps, tmp_path, capsys):
    mic, system = wavs(tmp_path)
    assert run(deps, "import", mic, system, "--system-only")[0] == 2
    assert meetings(deps) == []


def test_import_bad_second_file_creates_nothing(deps, tmp_path):
    mic, _ = wavs(tmp_path)
    bad = write_wav(tmp_path / "bad.wav", rate=8000)
    assert run(deps, "import", mic, str(bad))[0] == 2
    assert meetings(deps) == []


def test_record_with_pause_and_resume_then_processes(deps):
    stdin = FakeStdin(["p\n", "p\n", "\n"])
    code, out = run(deps, "record", "--title", "Sync", "--space", "work", stdin=stdin)
    assert code == 0
    lines = out.splitlines()
    status = [line for line in lines if line.startswith("[")]
    assert status[0].startswith("[RECORDING]")
    assert any(line.startswith("[PAUSED]") for line in status)
    assert status[-1].startswith("[RECORDING]")
    assert "mic on" in status[0] and "computer audio on" in status[0]
    meeting = meetings(deps)[0]
    assert (meeting.title, meeting.space, meeting.status) == ("Sync", "work", "done")
    assert meeting.ended_at is not None
    assert "Time per step:" in out


def test_record_warns_when_the_disk_is_almost_full(deps, monkeypatch):
    usage = shutil._ntuple_diskusage(10, 10, 42 * room.BYTES_PER_MIN)
    monkeypatch.setattr(room.shutil, "disk_usage", lambda path: usage)
    code, out = run(deps, "record", "--no-process", stdin=FakeStdin([]))
    assert code == 0
    assert "Room for about 40 min of recording." in out


def test_record_end_of_input_stops_the_recording(deps):
    code, _ = run(deps, "record", "--no-process", stdin=FakeStdin([]))
    assert code == 0
    assert meetings(deps)[0].status == "queued"


def test_record_ignores_unknown_input(deps):
    code, out = run(deps, "record", "--no-process", stdin=FakeStdin(["x\n", "\n"]))
    assert code == 0 and "Unknown input" in out


def test_record_ctrl_c_stops_cleanly_and_keeps_the_audio(deps):
    code, out = run(deps, "record", stdin=FakeStdin(["p\n"], interrupt=True))
    assert code == cli.EXIT_INTERRUPTED
    meeting = meetings(deps)[0]
    assert meeting.status == "queued" and meeting.ended_at is not None
    folder = deps.audio_dir_for(meeting.id)
    assert (folder / "mic.wav").stat().st_size > 0 and (folder / "system.wav").is_file()
    assert "meetingnotes worker" in out
    conn = deps.connect()
    assert store.next_job(conn).meeting_id == meeting.id
    conn.close()


def test_record_without_audio_support_fails_clearly(tmp_path, monkeypatch, capsys):
    def unavailable():
        raise AudioUnavailableError("audio support is not installed: run `uv sync --extra audio`")

    deps = make_deps(tmp_path, monkeypatch, sources=unavailable)
    assert run(deps, "record")[0] == 1
    assert "uv sync --extra audio" in capsys.readouterr().err
    assert meetings(deps) == []


def test_record_uses_settings_defaults(tmp_path, monkeypatch):
    from meetingnotes.config import Settings

    deps = make_deps(tmp_path, monkeypatch, settings=Settings(default_space="work", default_engine="ollama"))
    run(deps, "record", "--no-process")
    meeting = meetings(deps)[0]
    assert (meeting.space, meeting.engine) == ("work", "ollama")
    assert meeting.title.startswith("Meeting ")


def test_no_process_leaves_a_job_for_the_worker(deps, tmp_path):
    mic, _ = wavs(tmp_path)
    code, out = run(deps, "import", mic, "--no-process")
    assert code == 0 and "meetingnotes worker" in out
    assert meetings(deps)[0].status == "queued"
    code, out = run(deps, "worker", "--once")
    assert code == 0 and "Processed 1 job(s)." in out
    assert meetings(deps)[0].status == "done"


def test_retry_processes_a_job_left_queued(deps, tmp_path):
    mic, _ = wavs(tmp_path)
    run(deps, "import", mic, "--no-process")
    code, out = run(deps, "retry", "1")
    assert code == 0 and "already queued" in out
    assert meetings(deps)[0].status == "done"


def test_failed_job_can_be_retried_after_the_cause_is_fixed(tmp_path, monkeypatch, capsys):
    engine = FakeEngine(error=RuntimeError("engine down"))
    deps = make_deps(tmp_path, monkeypatch, engine=engine)
    mic, _ = wavs(tmp_path)
    code, out = run(deps, "import", mic)
    assert code == 1
    assert "failed at step summarize" in capsys.readouterr().err
    assert "meetingnotes retry 1" in out
    code, out = run(deps, "show", "1")
    assert "Job failed at step summarize" in out and "No summary yet." in out

    engine.error = None
    code, out = run(deps, "retry", "1")
    assert code == 0 and "queued again at step summarize" in out
    assert meetings(deps)[0].status == "done"
    assert run(deps, "retry", "1")[0] == 1


def test_retry_no_process_only_requeues(tmp_path, monkeypatch):
    engine = FakeEngine(error=RuntimeError("engine down"))
    deps = make_deps(tmp_path, monkeypatch, engine=engine)
    mic, _ = wavs(tmp_path)
    run(deps, "import", mic)
    assert run(deps, "retry", "1", "--no-process")[0] == 0
    assert meetings(deps)[0].status == "queued"


def test_retry_and_show_unknown_meeting(deps, capsys):
    assert run(deps, "retry", "9")[0] == 1
    assert run(deps, "show", "9")[0] == 1
    assert "no meeting 9" in capsys.readouterr().err


def test_worker_refuses_when_another_worker_runs(deps, capsys):
    lock = deps.worker_lock()
    assert lock.acquire()
    try:
        assert run(deps, "worker", "--once")[0] == 1
        assert "another worker" in capsys.readouterr().err
    finally:
        lock.release()


def test_processing_is_left_to_a_running_worker(deps, tmp_path):
    lock = deps.worker_lock()
    assert lock.acquire()
    try:
        mic, _ = wavs(tmp_path)
        code, out = run(deps, "import", mic)
        assert code == 0 and "worker is already running" in out
        assert meetings(deps)[0].status == "queued"
    finally:
        lock.release()


def test_list_filters_by_space(deps, tmp_path):
    mic, _ = wavs(tmp_path)
    run(deps, "import", mic, "--no-process", "--title", "Work one", "--space", "work")
    run(deps, "import", mic, "--no-process", "--title", "Home one", "--space", "personal")
    _, out = run(deps, "list", "--space", "work")
    assert "Work one" in out and "Home one" not in out
    _, out = run(deps, "list")
    assert "Work one" in out and "Home one" in out


def test_list_without_meetings(deps):
    assert run(deps, "list") == (0, "No meetings.\n")


def test_words_set_and_show(deps):
    code, out = run(deps, "words", "--set", "Kubernetes, Data Factory ,,Ærø")
    assert code == 0
    assert out.splitlines() == ["Data Factory", "Kubernetes", "Ærø"]
    assert run(deps, "words")[1].splitlines() == ["Data Factory", "Kubernetes", "Ærø"]
    assert "empty" in run(deps, "words", "--set", "")[1]


def test_settings_creates_the_file_and_prints_values(deps, tmp_path):
    code, out = run(deps, "settings")
    assert code == 0
    path = tmp_path / "settings.json"
    assert path.is_file() and str(path) in out
    assert '"default_engine": "claude_api"' in out
    assert "Created" not in run(deps, "settings")[1]


def test_devices_lists_names(deps):
    code, out = run(deps, "devices")
    assert code == 0 and "Headset Microphone" in out and "Headset Earphone" in out


def test_devices_without_audio_support(tmp_path, monkeypatch, capsys):
    deps = make_deps(tmp_path, monkeypatch)

    def unavailable():
        raise AudioUnavailableError("recording needs Windows (WASAPI)")

    deps.list_devices = unavailable
    assert run(deps, "devices")[0] == 1
    assert "WASAPI" in capsys.readouterr().err


def test_bad_arguments_return_2(deps):
    assert run(deps, "record", "--space", "office")[0] == 1
    assert run(deps)[0] == 2


def test_main_builds_its_own_deps_from_the_environment(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv(ENV_DATA_DIR, str(tmp_path / "env"))
    assert cli.main(["list"]) == 0
    assert "No meetings." in capsys.readouterr().out
    assert (tmp_path / "env" / "meetingnotes.db").is_file()


def test_serve_command_reports_a_refused_port(deps, monkeypatch, capsys):
    import meetingnotes.api

    def refuse(*args, **kwargs):
        raise OSError("port in use")

    monkeypatch.setattr(meetingnotes.api, "serve", refuse)
    assert run(deps, "serve", "--port", "1")[0] == 1
    assert "port in use" in capsys.readouterr().err


def test_logs_never_hold_transcript_summary_or_note_text(deps, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    mic, system = wavs(tmp_path)
    conn = deps.connect()
    run(deps, "import", mic, system, "--no-process")
    store.save_note(conn, 1, "NOTE-TEXT private remark")
    conn.close()
    run(deps, "worker", "--once")
    run(deps, "show", "1", "--transcript")
    run(deps, "record", stdin=FakeStdin(["\n"]))
    assert caplog.records
    logged = "\n".join(r.getMessage() for r in caplog.records)
    for secret in (SECRET_SPEECH, SECRET_SUMMARY, "NOTE-TEXT"):
        assert secret not in logged


def test_settings_output_is_valid_json_after_the_header(deps):
    out = run(deps, "settings")[1]
    body = out[out.index("{"):]
    assert json.loads(body)["default_space"] == "personal"


def test_list_and_show_use_the_stored_duration(deps, tmp_path):
    mic, _ = wavs(tmp_path, seconds=2.0)
    run(deps, "import", mic, "--no-process")
    conn = deps.connect()
    meeting = meetings(deps)[0]
    assert meeting.duration_ms == 2000
    store.update_meeting(conn, meeting.id, duration_ms=3_723_000)
    conn.close()
    assert "01:02:03" in run(deps, "list")[1]
    assert "length 01:02:03" in run(deps, "show", "1")[1]


def failing_copy(monkeypatch, fail_on):
    real_copy = cli.shutil.copyfile
    calls = {"n": 0}

    def copy(source, target):
        calls["n"] += 1
        if calls["n"] == fail_on:
            raise OSError("disk full")
        return real_copy(source, target)

    monkeypatch.setattr(cli.shutil, "copyfile", copy)


def test_import_that_cannot_copy_leaves_no_meeting_and_no_files(deps, tmp_path, monkeypatch, capsys):
    mic, system = wavs(tmp_path)
    failing_copy(monkeypatch, fail_on=2)
    assert run(deps, "import", mic, system)[0] == 1
    assert "could not copy the audio" in capsys.readouterr().err
    assert meetings(deps) == []
    assert not deps.audio_dir_for(1).exists()
    assert (tmp_path / "mic.wav").is_file() and (tmp_path / "system.wav").is_file()


def test_import_that_cannot_copy_keeps_files_that_are_not_tracks(deps, tmp_path, monkeypatch):
    mic, system = wavs(tmp_path)
    folder = deps.audio_dir_for(1)
    folder.mkdir(parents=True)
    (folder / "keep.txt").write_text("x")
    # The start would move this folder aside, since no meeting has it; this is about the import itself.
    monkeypatch.setattr(cli.restore, "set_aside_unknown_audio", lambda *args: 0)
    failing_copy(monkeypatch, fail_on=2)
    assert run(deps, "import", mic, system)[0] == 1
    assert sorted(p.name for p in folder.iterdir()) == ["keep.txt"]
    assert meetings(deps) == []


def test_import_whose_partial_files_cannot_be_removed_stays_as_a_failed_meeting(
    deps, tmp_path, monkeypatch
):
    mic, system = wavs(tmp_path)
    failing_copy(monkeypatch, fail_on=2)

    def locked(audio_dir):
        raise PermissionError("in use")

    monkeypatch.setattr(cli, "delete_audio", locked)
    assert run(deps, "import", mic, system)[0] == 1
    assert [m.status for m in meetings(deps)] == ["failed"]


def test_commands_that_open_the_database_delete_due_audio_first(deps):
    conn = deps.connect()
    meeting, job = queue_wav_meeting(deps, conn)
    store.update_job(conn, job.id, state="done")
    store.update_meeting(conn, meeting.id, audio_delete_after="2026-01-01T00:00:00+00:00")
    conn.close()
    assert run(deps, "list")[0] == 0
    assert not deps.audio_dir_for(meeting.id).exists()
    assert meetings(deps)[0].audio_deleted_at is not None


def left_recording(deps):
    conn = deps.connect()
    try:
        meeting = store.create_meeting(conn, title="Crashed", space="work", engine="ollama")
        folder = deps.audio_dir_for(meeting.id)
        folder.mkdir(parents=True)
        crashed_wav(folder / "mic.wav", seconds=1.0)
        return store.update_meeting(conn, meeting.id, audio_dir=str(folder))
    finally:
        conn.close()


def test_worker_finishes_a_meeting_left_recording_by_a_crash(deps):
    meeting = left_recording(deps)
    assert run(deps, "list")[0] == 0
    assert meetings(deps)[0].status == "recording"
    code, out = run(deps, "worker", "--once")
    assert code == 0 and "Processed 1 job(s)." in out
    done = meetings(deps)[0]
    assert (done.id, done.status, done.duration_ms) == (meeting.id, "done", 1000)


@pytest.mark.parametrize("command", ["record", "import", "serve"])
def test_record_import_and_serve_recover_first(deps, tmp_path, monkeypatch, command):
    import meetingnotes.api

    monkeypatch.setattr(meetingnotes.api, "serve", lambda *args, **kwargs: None)
    meeting = left_recording(deps)
    argv = {
        "record": ["record", "--no-process"],
        "import": ["import", wavs(tmp_path)[0], "--no-process"],
        "serve": ["serve"],
    }[command]
    run(deps, *argv)
    conn = deps.connect()
    assert store.get_meeting(conn, meeting.id).status == "queued"
    conn.close()


def test_record_refuses_while_another_process_records(deps, monkeypatch, capsys):
    monkeypatch.setattr(app, "RECORDER_LOCK_WAIT_S", 0.0)
    other = deps.recorder_lock()
    assert other.acquire()
    try:
        assert run(deps, "record")[0] == 1
        assert "another recording" in capsys.readouterr().err
        assert meetings(deps) == []
    finally:
        other.release()


class StdinUntil:
    """Blocks like an open pipe until condition() holds, then reports end of input."""

    def __init__(self, condition):
        self.condition = condition

    def readline(self):
        deadline = time.monotonic() + 10
        while not self.condition() and time.monotonic() < deadline:
            time.sleep(0.02)
        return ""


def test_supervised_worker_runs_jobs_until_stdin_closes(deps):
    conn = deps.connect()
    _, job = queue_wav_meeting(deps, conn)
    conn.close()

    def job_done():
        watcher = deps.connect()
        try:
            return store.get_job(watcher, job.id).state == "done"
        finally:
            watcher.close()

    # The summary is for Ollama on this PC: a new process writes it, without the speech model's memory.
    code, _ = run(deps, "worker", "--supervised", stdin=StdinUntil(job_done))
    assert code == EXIT_GOES_ON
    assert not job_done()
    code, _ = run(deps, "worker", "--supervised", stdin=StdinUntil(job_done))
    assert code == 0
    assert job_done()
    lock = deps.worker_lock()
    assert lock.acquire()
    lock.release()


def test_supervised_worker_stops_at_once_when_stdin_is_closed(deps):
    started = time.monotonic()
    code, _ = run(deps, "worker", "--supervised", stdin=FakeStdin([]))
    assert code == 0
    assert time.monotonic() - started < 5


def test_supervised_worker_stopped_mid_step_gives_the_attempt_back(tmp_path, monkeypatch):
    started = threading.Event()

    def long_step(track):
        started.set()
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            time.sleep(0.02)

    deps = make_deps(tmp_path, monkeypatch, transcriber=FakeTranscriber(hook=long_step))
    conn = deps.connect()
    _, job = queue_wav_meeting(deps, conn)
    conn.close()

    began = time.monotonic()
    code, _ = run(deps, "worker", "--supervised", stdin=StdinUntil(started.is_set))
    assert code == 0
    assert time.monotonic() - began < 10
    conn = deps.connect()
    try:
        left = store.get_job(conn, job.id)
    finally:
        conn.close()
    assert (left.state, left.step, left.attempts) == ("running", "transcribe", 0)


def test_serve_command_passes_tauri_and_dev_origins(deps, monkeypatch):
    import meetingnotes.api

    seen = {}
    monkeypatch.setattr(meetingnotes.api, "serve", lambda deps, **kwargs: seen.update(kwargs))
    assert run(deps, "serve", "--dev-origin", "http://localhost:5173")[0] == 0
    assert seen["allowed_origins"] == [*meetingnotes.api.TAURI_ORIGINS, "http://localhost:5173"]
    assert seen["exit_on_stdin_eof"] is False
    assert run(deps, "serve", "--exit-on-stdin-eof")[0] == 0
    assert seen["exit_on_stdin_eof"] is True


def test_serve_command_refuses_a_remote_dev_origin(deps, monkeypatch, capsys):
    import meetingnotes.api

    monkeypatch.setattr(meetingnotes.api, "serve", lambda deps, **kwargs: None)
    assert run(deps, "serve", "--dev-origin", "http://evil.example:5173")[0] == 1
    assert "dev origin" in capsys.readouterr().err

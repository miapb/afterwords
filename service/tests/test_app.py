import sys
import threading
import time

import pytest

from fakes import FakeSource, make_deps, queue_wav_meeting
from meetingnotes import app, store
from meetingnotes.app import AudioUnavailableError, RecordingBusyError, RecordingSession, build_deps
from meetingnotes.config import ENV_DATA_DIR, Settings
from meetingnotes.locks import FileLock
from meetingnotes.recorder import DeviceLost, pulse
from meetingnotes.transcribe_openvino import OpenVinoTranscriber


def test_build_deps_uses_the_data_dir_from_the_environment(tmp_path, monkeypatch):
    monkeypatch.setenv(ENV_DATA_DIR, str(tmp_path / "data"))
    deps = build_deps()
    assert deps.data_dir == tmp_path / "data"
    assert deps.db_path == tmp_path / "data" / "meetingnotes.db"
    assert deps.audio_dir_for(7) == tmp_path / "data" / "audio" / "7"
    assert isinstance(deps.transcriber, OpenVinoTranscriber)


def test_build_deps_loads_settings_from_the_data_dir(tmp_path):
    Settings(default_space="work", ollama_model="m1").save(tmp_path)
    deps = build_deps(tmp_path)
    assert deps.settings.default_space == "work"
    assert deps.engine_for("ollama").model == "m1"
    with pytest.raises(ValueError):
        deps.engine_for("nope")


def test_each_connect_is_a_new_connection_to_the_same_database(deps):
    first, second = deps.connect(), deps.connect()
    try:
        assert first is not second
        store.create_meeting(first, title="x", space="work", engine="claude_api")
        assert len(store.list_meetings(second)) == 1
    finally:
        first.close()
        second.close()


def test_recording_session_records_pauses_and_queues_a_job(tmp_path):
    deps = make_deps(tmp_path, settings=Settings(default_space="work", default_engine="ollama"))
    conn = deps.connect()
    session = RecordingSession(deps, conn, title="Standup")
    assert store.get_meeting(conn, session.meeting_id).status == "recording"
    time.sleep(0.05)
    session.pause()
    assert session.status().state == "paused"
    session.resume()
    meeting, job = session.stop()
    assert (meeting.status, meeting.space, meeting.engine) == ("queued", "work", "ollama")
    assert meeting.ended_at is not None
    assert job.state == "queued" and job.meeting_id == meeting.id
    folder = deps.audio_dir_for(meeting.id)
    assert meeting.audio_dir == str(folder)
    assert (folder / "mic.wav").is_file() and (folder / "system.wav").is_file()
    conn.close()


def test_stop_stores_the_recorders_exact_duration(deps, monkeypatch):
    conn = deps.connect()
    session = RecordingSession(deps, conn)
    real_stop = session.recorder.stop

    def stop():
        result = real_stop()
        return type(result)(result.mic_path, result.system_path, 61_234)

    monkeypatch.setattr(session.recorder, "stop", stop)
    meeting, _ = session.stop()
    assert meeting.duration_ms == 61_234
    assert store.get_meeting(conn, meeting.id).duration_ms == 61_234
    conn.close()


def test_only_one_recording_at_a_time_across_processes(deps, monkeypatch):
    monkeypatch.setattr(app, "RECORDER_LOCK_WAIT_S", 0.0)
    conn = deps.connect()
    first = RecordingSession(deps, conn)
    with pytest.raises(RecordingBusyError):
        RecordingSession(deps, conn)
    assert [m.id for m in store.list_meetings(conn)] == [first.meeting_id]
    first.stop()
    second = RecordingSession(deps, conn)
    second.stop()
    conn.close()


def test_a_failed_stop_keeps_the_recording_lock_and_can_be_retried(deps, monkeypatch):
    monkeypatch.setattr(app, "RECORDER_LOCK_WAIT_S", 0.0)
    conn = deps.connect()
    session = RecordingSession(deps, conn)
    calls = {"n": 0}
    real_enqueue = store.enqueue_job

    def flaky_enqueue(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError("disk full")
        return real_enqueue(*args, **kwargs)

    monkeypatch.setattr(store, "enqueue_job", flaky_enqueue)
    with pytest.raises(OSError):
        session.stop()
    assert not deps.recorder_lock().acquire()
    meeting, job = session.stop()
    assert meeting.status == "queued" and job.state == "queued"
    lock = deps.recorder_lock()
    assert lock.acquire()
    lock.release()
    conn.close()


def test_recording_session_without_audio_support_creates_no_meeting(tmp_path):
    def unavailable():
        raise AudioUnavailableError("audio support is not installed")

    deps = make_deps(tmp_path, sources=unavailable)
    conn = deps.connect()
    with pytest.raises(AudioUnavailableError):
        RecordingSession(deps, conn)
    assert store.list_meetings(conn) == []
    lock = deps.recorder_lock()
    assert lock.acquire()
    lock.release()
    conn.close()


def test_recording_session_that_cannot_start_fails_the_meeting_and_frees_the_lock(tmp_path, monkeypatch):
    deps = make_deps(tmp_path, sources=lambda: (FakeSource(), FakeSource()))
    conn = deps.connect()

    def broken_start(self):
        raise OSError("cannot write")

    monkeypatch.setattr(app.Recorder, "start", broken_start)
    with pytest.raises(OSError):
        RecordingSession(deps, conn)
    assert store.list_meetings(conn)[0].status == "failed"
    lock = deps.recorder_lock()
    assert lock.acquire()
    lock.release()
    conn.close()


def test_recording_explains_a_missing_audio_extra(monkeypatch):
    monkeypatch.setattr(app.sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "pyaudiowpatch", None)
    with pytest.raises(AudioUnavailableError, match="uv sync --extra audio"):
        app.system_sources(Settings())
    with pytest.raises(AudioUnavailableError):
        app.system_devices()


def test_recording_explains_a_missing_libpulse(monkeypatch):
    def missing():
        raise OSError("libpulse.so.0: cannot open shared object file")

    monkeypatch.setattr(app.sys, "platform", "linux")
    monkeypatch.setattr(pulse, "library", missing)
    with pytest.raises(AudioUnavailableError, match="libpulse"):
        app.system_sources(Settings())
    with pytest.raises(AudioUnavailableError, match="libpulse"):
        app.system_devices()


def test_recording_and_listing_explain_a_sound_server_that_does_not_answer(monkeypatch):
    def silent():
        raise DeviceLost("no sound server")

    monkeypatch.setattr(app.sys, "platform", "linux")
    monkeypatch.setattr(pulse, "library", lambda: None)
    monkeypatch.setattr(pulse, "Connection", silent)
    for use in (lambda: app.system_sources(Settings()), app.system_devices):
        with pytest.raises(AudioUnavailableError, match="PipeWire or PulseAudio"):
            use()


@pytest.mark.skipif(sys.platform == "win32", reason="Windows keeps the user's folders private itself")
def test_only_the_user_can_open_the_data_folder(tmp_path):
    folder = tmp_path / "data"
    folder.mkdir(mode=0o755)
    build_deps(folder)
    assert folder.stat().st_mode & 0o777 == 0o700


def test_recording_refuses_other_platforms(monkeypatch):
    monkeypatch.setattr(app.sys, "platform", "darwin")
    with pytest.raises(AudioUnavailableError, match="Windows and Linux"):
        app.system_sources(Settings())


def test_file_lock_is_exclusive_until_released(tmp_path):
    first, second = FileLock(tmp_path / "w.lock"), FileLock(tmp_path / "w.lock")
    assert first.acquire()
    assert first.acquire()
    assert not second.acquire()
    first.release()
    assert second.acquire()
    second.release()
    first.release()


def test_file_lock_waits_up_to_the_timeout(tmp_path):
    first, second = FileLock(tmp_path / "w.lock"), FileLock(tmp_path / "w.lock")
    assert first.acquire()
    started = time.monotonic()
    assert not second.acquire(timeout=0.3)
    assert time.monotonic() - started >= 0.3
    threading.Timer(0.1, first.release).start()
    assert second.acquire(timeout=5)
    second.release()


def test_worker_and_recorder_locks_are_separate(deps):
    worker, recorder = deps.worker_lock(), deps.recorder_lock()
    assert worker.acquire() and recorder.acquire()
    worker.release()
    recorder.release()


def test_meeting_without_a_stored_duration_has_none(deps):
    conn = deps.connect()
    meeting = store.create_meeting(conn, title="x", space="work", engine="claude_api")
    meeting = store.update_meeting(conn, meeting.id, ended_at="2026-03-02T10:00:30+00:00")
    assert meeting.duration_ms is None
    conn.close()


def wait_for_job(deps, job_id, state, seconds=10.0):
    conn = deps.connect()
    try:
        deadline = time.monotonic() + seconds
        while store.get_job(conn, job_id).state != state and time.monotonic() < deadline:
            time.sleep(0.02)
        return store.get_job(conn, job_id)
    finally:
        conn.close()


def test_run_worker_processes_jobs_and_stops(deps):
    conn = deps.connect()
    _, job = queue_wav_meeting(deps, conn)
    conn.close()
    stop = threading.Event()
    thread = threading.Thread(target=app.run_worker, args=(deps, stop), kwargs={"idle_seconds": 0.02})
    thread.start()
    assert wait_for_job(deps, job.id, "done").state == "done"
    stop.set()
    thread.join(5)
    assert not thread.is_alive()


def test_run_worker_waits_while_another_process_holds_the_lock(deps):
    conn = deps.connect()
    _, job = queue_wav_meeting(deps, conn)
    other = deps.worker_lock()
    assert other.acquire()
    stop = threading.Event()
    thread = threading.Thread(target=app.run_worker, args=(deps, stop), kwargs={"idle_seconds": 0.02})
    thread.start()
    time.sleep(0.2)
    assert store.get_job(conn, job.id).state == "queued"
    stop.set()
    thread.join(5)
    assert not thread.is_alive()
    other.release()
    conn.close()


def test_delete_due_audio_removes_expired_tracks(deps):
    conn = deps.connect()
    meeting, job = queue_wav_meeting(deps, conn)
    store.update_job(conn, job.id, state="done")
    store.update_meeting(conn, meeting.id, audio_delete_after="2026-01-01T00:00:00+00:00")
    app.delete_due_audio(deps, conn)
    assert not deps.audio_dir_for(meeting.id).exists()
    assert store.get_meeting(conn, meeting.id).audio_deleted_at is not None
    conn.close()


def test_reload_settings_takes_up_a_file_saved_by_another_process(deps):
    settings = deps.settings
    assert deps.reload_settings() is False
    Settings(default_engine="ollama", ollama_model="qwen3").save(deps.data_dir)
    assert deps.reload_settings() is True
    # Same object, so closures that captured it see the change.
    assert deps.settings is settings and settings.ollama_model == "qwen3"
    assert deps.reload_settings() is False


def test_reload_settings_rebuilds_the_transcriber_only_for_its_settings(tmp_path):
    built = []

    def factory(settings, folder):
        built.append(settings.openvino_model)
        return object()

    deps = build_deps(tmp_path, transcriber=object())
    deps.transcriber_factory = factory
    ctx = deps.pipeline_context(deps.connect())
    Settings(ollama_model="qwen3").save(tmp_path)
    deps.reload_settings(ctx)
    assert built == []
    Settings(ollama_model="qwen3", openvino_model="org/small").save(tmp_path)
    deps.reload_settings(ctx)
    assert built == ["org/small"] and ctx.transcriber is deps.transcriber
    ctx.conn.close()


def test_reload_settings_keeps_the_old_values_when_the_file_is_broken(deps):
    (deps.data_dir / "settings.json").write_text("{broken", encoding="utf-8")
    assert deps.reload_settings() is False
    assert deps.settings.default_engine == "claude_api"


def test_build_deps_keeps_a_passed_transcriber(tmp_path):
    assert build_deps(tmp_path, transcriber=object()).transcriber_factory is None
    assert build_deps(tmp_path).transcriber_factory is app.make_transcriber


def test_worker_uses_settings_saved_after_it_started(tmp_path, monkeypatch):
    names = []
    deps = make_deps(tmp_path, monkeypatch)
    real = deps.engine_for

    def engine_for(name):
        names.append((name, deps.settings.ollama_model))
        return real(name)

    deps.engine_for = engine_for
    conn = deps.connect()
    queue_wav_meeting(deps, conn)
    Settings(ollama_model="qwen3").save(tmp_path)
    deps.job_runner(conn).run_next()
    conn.close()
    assert names == [("ollama", "qwen3")]

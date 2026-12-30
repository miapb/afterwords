import errno
import functools
import http.client
import io
import itertools
import json
import logging
import os
import re
import shutil
import socket
import sqlite3
import struct
import threading
import time
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from fakes import SECRET_SPEECH, SECRET_SUMMARY, FakeEngine, ThreadWorker, make_deps, queue_wav_meeting
from meetingnotes import api, app, store
from meetingnotes.app import AudioUnavailableError
from meetingnotes.config import Settings
from meetingnotes.recorder import room
from meetingnotes.recorder.core import Slept

TOKEN = "test-token-0123456789abcdef"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def client_for(deps, **kwargs):
    kwargs.setdefault("run_jobs", False)
    return TestClient(api.create_app(deps, TOKEN, **kwargs), headers=AUTH)


def client_with_worker(deps):
    return client_for(deps, worker=ThreadWorker(deps))


def add_meeting(deps, *, title="Sync", space="work", processed=True, engine=None):
    conn = deps.connect()
    try:
        meeting, _ = queue_wav_meeting(deps, conn, title=title, space=space)
    finally:
        conn.close()
    if processed:
        runner_deps = make_deps(deps.data_dir, engine=engine) if engine else deps
        conn = runner_deps.connect()
        runner_deps.job_runner(conn).run_next()
        conn.close()
    return meeting.id


def wait_for_status(client, meeting_id, status, seconds=10.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        body = client.get(f"/meetings/{meeting_id}").json()
        if body["meeting"]["status"] == status:
            return body
        time.sleep(0.05)
    raise AssertionError(f"meeting {meeting_id} did not reach {status}")


def test_every_route_needs_the_token(deps):
    without = [{}, {"Authorization": "Bearer wrong-token-0123456789"}, {"Authorization": TOKEN}]
    with client_for(deps) as client:
        bare = TestClient(client.app)
        routes = [
            (method, re.sub(r"\{.+?\}", "1", route.path))
            for route in client.app.routes
            for method in route.methods
        ]
        assert len(routes) > 100
        for (method, path), headers in itertools.product(routes, without):
            assert bare.request(method, path, headers=headers).status_code == 401, (method, path, headers)
        assert client.get("/health").status_code == 200


def test_unknown_routes_answer_401_without_the_token(deps):
    with client_for(deps) as client:
        response = TestClient(client.app).get("/nope")
        assert response.status_code == 401
        assert response.headers["www-authenticate"] == "Bearer"
        assert client.get("/nope").status_code == 404
        assert client.get("/docs").status_code == 404
        assert client.get("/openapi.json").status_code == 404


def test_create_app_refuses_a_short_token_or_a_wildcard_origin(deps):
    with pytest.raises(ValueError):
        api.create_app(deps, "short")
    with pytest.raises(ValueError):
        api.create_app(deps, TOKEN, allowed_origins=["*"])


def test_no_cross_origin_access_by_default(deps):
    with client_for(deps) as client:
        response = client.get("/health", headers={"Origin": "http://evil.example"})
        assert "access-control-allow-origin" not in response.headers
        preflight = client.options(
            "/meetings", headers={"Origin": "http://evil.example", "Access-Control-Request-Method": "GET"}
        )
        assert "access-control-allow-origin" not in preflight.headers


def test_allowed_origin_gets_cors_headers(deps):
    origin = "http://tauri.localhost"
    with client_for(deps, allowed_origins=[origin]) as client:
        bare = TestClient(client.app)
        preflight = bare.options(
            "/meetings",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "authorization",
            },
        )
        assert preflight.status_code == 200
        assert preflight.headers["access-control-allow-origin"] == origin
        other = bare.options(
            "/meetings", headers={"Origin": "http://evil.example", "Access-Control-Request-Method": "GET"}
        )
        assert other.headers.get("access-control-allow-origin") != "http://evil.example"
        response = client.get("/health", headers={"Origin": origin})
        assert response.headers["access-control-allow-origin"] == origin


def test_health(deps):
    with client_for(deps) as client:
        assert client.get("/health").json() == {"status": "ok", "recording": False, "worker": False}


def test_meetings_list_and_space_filter(deps):
    add_meeting(deps, title="Work one", space="work", processed=False)
    add_meeting(deps, title="Home one", space="personal", processed=False)
    with client_for(deps) as client:
        assert {m["title"] for m in client.get("/meetings").json()} == {"Work one", "Home one"}
        work = client.get("/meetings", params={"space": "work"}).json()
        assert [m["title"] for m in work] == ["Work one"]
        assert work[0]["duration_ms"] is None
        assert client.get("/meetings", params={"space": "office"}).json() == []
        assert client.get("/meetings", params={"space": "Not a key"}).status_code == 422


def test_meeting_detail_has_summary_job_and_timings(deps):
    meeting_id = add_meeting(deps)
    with client_for(deps) as client:
        body = client.get(f"/meetings/{meeting_id}").json()
    assert body["meeting"]["status"] == "done"
    assert body["summary"]["body_markdown"] == SECRET_SUMMARY
    assert body["meeting"]["job"]["state"] == "done" and "job" not in body
    assert [t["step"] for t in body["timings"]] == ["transcribe", "label", "merge", "summarize", "cleanup"]
    assert body["total_seconds"] == pytest.approx(sum(t["seconds"] for t in body["timings"]))
    assert body["note"] == ""


def test_unknown_meeting_is_404(deps):
    with client_for(deps) as client:
        for method, path in [("GET", "/meetings/9"), ("GET", "/meetings/9/transcript"),
                             ("POST", "/meetings/9/retry")]:
            assert client.request(method, path).status_code == 404
        assert client.put("/meetings/9/note", json={"body_markdown": "x"}).status_code == 404


def test_transcript(deps):
    meeting_id = add_meeting(deps)
    with client_for(deps) as client:
        body = client.get(f"/meetings/{meeting_id}/transcript").json()
    assert body["segments"][0] == {
        "id": body["segments"][0]["id"],
        "start_ms": 0, "end_ms": 1000, "text": SECRET_SPEECH, "track": "mic", "speaker": "me",
    }
    assert body["text"].splitlines()[0] == f"[00:00:00] me: {SECRET_SPEECH}"


def test_note_is_saved_and_returned(deps):
    meeting_id = add_meeting(deps, processed=False)
    with client_for(deps) as client:
        response = client.put(f"/meetings/{meeting_id}/note", json={"body_markdown": "Ærlig talt: **ja**"})
        assert response.json() == {"meeting_id": meeting_id, "saved": True}
        client.put(f"/meetings/{meeting_id}/note", json={"body_markdown": "andre utkast"})
        assert client.get(f"/meetings/{meeting_id}").json()["note"] == "andre utkast"
        assert client.put(f"/meetings/{meeting_id}/note", json={}).status_code == 422


def test_retry_requeues_a_failed_job_once(deps):
    meeting_id = add_meeting(deps, engine=FakeEngine(error=RuntimeError("engine down")))
    with client_for(deps) as client:
        assert client.get(f"/meetings/{meeting_id}").json()["meeting"]["status"] == "failed"
        response = client.post(f"/meetings/{meeting_id}/retry")
        assert response.status_code == 200
        assert response.json()["state"] == "queued" and response.json()["step"] == "summarize"
        assert client.post(f"/meetings/{meeting_id}/retry").status_code == 409


def wait_until_idle(client):
    deadline = time.monotonic() + 5
    while client.get("/recording/status").json()["active"] and time.monotonic() < deadline:
        time.sleep(0.02)
    return not client.get("/recording/status").json()["active"]


def test_a_recording_stops_once_the_call_has_been_quiet_for_the_set_minutes(deps, monkeypatch):
    monkeypatch.setattr(api, "CALL_END_POLL_S", 0.01)
    quiet = {"s": None}
    monkeypatch.setattr(app.RecordingSession, "call_quiet_s", lambda self: quiet["s"])
    with client_for(deps) as client:
        # Off unless set, however quiet the call is.
        quiet["s"] = 3600.0
        meeting_id = client.post("/recording/start").json()["meeting_id"]
        time.sleep(0.1)
        assert client.get("/recording/status").json()["active"]
        assert client.get("/events/state").json()["silence_stop"] is None
        assert client.patch("/settings", json={"stop_after_silence_min": 5}).status_code == 200
        assert wait_until_idle(client)
        assert client.get(f"/meetings/{meeting_id}").json()["meeting"]["status"] == "queued"
        assert client.get("/events/state").json()["silence_stop"] == {"meeting_id": meeting_id, "minutes": 5}

        # Not while the call goes on, nor before a call was heard.
        for value in (299.0, None):
            quiet["s"] = value
            client.post("/recording/start")
            time.sleep(0.1)
            assert client.get("/recording/status").json()["active"]
            client.post("/recording/stop")
        assert client.get("/events/state").json()["silence_stop"] is None
        for bad in (-1, 1, 4, 121, 1.5, True):
            assert client.patch("/settings", json={"stop_after_silence_min": bad}).status_code == 422


def test_a_meeting_says_when_the_pc_slept_during_its_recording(deps, monkeypatch):
    monkeypatch.setattr(api, "CALL_END_POLL_S", 0.01)
    slept = []
    monkeypatch.setattr(app.Recorder, "sleeps", lambda self: tuple(slept))
    save, tries = store.add_sleep, []

    def busy_at_first(*args):
        tries.append(args)
        if len(tries) == 1:
            raise sqlite3.OperationalError("database is locked")
        save(*args)

    monkeypatch.setattr(store, "add_sleep", busy_at_first)
    when = datetime.fromisoformat
    with client_for(deps) as client:
        meeting_id = client.post("/recording/start").json()["meeting_id"]
        url = f"/meetings/{meeting_id}"

        def said():
            sleeps = client.get(url).json()["sleeps"]
            return [(when(s["started_at"]), when(s["ended_at"]), s["at_ms"]) for s in sleeps]

        assert said() == []
        start = when(client.get(url).json()["meeting"]["started_at"])
        slept.append(Slept(60_000, start + timedelta(minutes=12), 19 * 60_000))
        revision = client.get("/events/state").json()["revision"]
        deadline = time.monotonic() + 5
        while not said() and time.monotonic() < deadline:
            time.sleep(0.02)
        # While it still records, so that nothing is lost when the app is closed by force.
        first = (start + timedelta(minutes=12), start + timedelta(minutes=31), 60_000)
        assert said() == [first] and len(tries) == 2
        assert client.get("/events/state").json()["revision"] > revision
        # Just before the stop.
        slept.append(Slept(90_000, start + timedelta(minutes=40), 60_000))
        client.post("/recording/stop")
        assert [at for *_, at in said()] == [60_000, 90_000]
        # They move with the meeting.
        client.patch(url, json={"started_at": (start - timedelta(hours=2)).isoformat()})
        assert said()[0][0] == start - timedelta(hours=1, minutes=48)
        assert client.delete(url).status_code == 204
        assert deps.connect().execute("SELECT COUNT(*) FROM sleeps").fetchone()[0] == 0


def test_recording_start_pause_resume_stop_is_processed_by_the_worker(deps):
    with client_with_worker(deps) as client:
        assert client.get("/health").json()["worker"] is True
        started = client.post("/recording/start", json={"title": "Daily", "space": "work"})
        assert started.status_code == 200
        status = started.json()
        meeting_id = status["meeting_id"]
        assert status["active"] and status["state"] == "recording"
        assert client.get("/recording/status").json()["mic_active"] is True
        assert client.get(f"/meetings/{meeting_id}").json()["meeting"]["status"] == "recording"

        assert client.post("/recording/start").status_code == 409
        assert client.post("/recording/resume").status_code == 409
        assert client.post("/recording/pause").json()["state"] == "paused"
        assert client.post("/recording/pause").status_code == 409
        assert client.post("/recording/resume").json()["state"] == "recording"

        stopped = client.post("/recording/stop").json()
        assert stopped["meeting"]["id"] == meeting_id and stopped["job"]["state"] == "queued"
        assert stopped["meeting"]["duration_ms"] is not None
        assert client.get("/recording/status").json() == {
            "active": False, "meeting_id": None, "state": "idle", "elapsed_ms": 0,
            "mic_active": False, "system_active": False, "save_problem": None, "low_space_min": None,
            "live_transcript": "off",
            "live_newest": [],
            "live_keeps_up": True,
        }
        assert client.post("/recording/stop").status_code == 409
        assert client.post("/recording/pause").status_code == 409

        body = wait_for_status(client, meeting_id, "done")
        assert body["meeting"]["title"] == "Daily" and body["meeting"]["space"] == "work"
        assert body["summary"]["body_markdown"] == SECRET_SUMMARY


def test_recording_on_an_almost_full_disk_starts_and_says_how_much_fits(deps, monkeypatch):
    usage = shutil._ntuple_diskusage(10, 10, 42 * room.BYTES_PER_MIN)
    monkeypatch.setattr(room.shutil, "disk_usage", lambda path: usage)
    with client_for(deps) as client:
        started = client.post("/recording/start")
        assert started.status_code == 200
        assert started.json()["active"] is True and started.json()["low_space_min"] == 40
        # The app and the tray read it from the live state, whoever started the recording.
        assert client.get("/events/state").json()["recording"]["low_space_min"] == 40
        client.post("/recording/stop")
        assert client.get("/recording/status").json()["low_space_min"] is None


def test_recording_start_validates_the_body(deps):
    with client_for(deps) as client:
        assert client.post("/recording/start", json={"space": "office"}).status_code == 409
        assert client.post("/recording/start", json={"space": "Not a key"}).status_code == 422
        assert client.post("/recording/start", json={"engine": "gpt"}).status_code == 422
        response = client.post("/recording/start", json={"engine": "ollama"})
        assert response.status_code == 200
        client.post("/recording/stop")


def test_recording_start_without_audio_is_503(tmp_path, monkeypatch):
    def unavailable():
        raise AudioUnavailableError("recording needs Windows (WASAPI)")

    deps = make_deps(tmp_path, monkeypatch, sources=unavailable)
    with client_for(deps) as client:
        response = client.post("/recording/start")
        assert response.status_code == 503
        assert client.get("/recording/status").json()["active"] is False


def test_shutdown_during_a_recording_keeps_and_queues_it(deps):
    with client_for(deps) as client:
        meeting_id = client.post("/recording/start").json()["meeting_id"]
    conn = deps.connect()
    assert store.get_meeting(conn, meeting_id).status == "queued"
    assert store.next_job(conn).meeting_id == meeting_id
    assert (deps.audio_dir_for(meeting_id) / "mic.wav").is_file()
    conn.close()


def test_serve_refuses_a_non_loopback_host(deps):
    for host in ("0.0.0.0", "192.168.1.10", "localhost", "::1"):
        with pytest.raises(ValueError, match="127.0.0.1"):
            api.serve(deps, host=host, run=lambda server, sock: None)


def test_serve_prints_port_and_token_first_and_binds_loopback(deps, monkeypatch):
    monkeypatch.setenv(api.TOKEN_ENV, TOKEN)
    out = io.StringIO()
    seen = {}

    def fake_run(server, sock):
        seen["address"] = sock.getsockname()
        seen["config"] = server.config

    api.serve(deps, out=out, run=fake_run)
    first = json.loads(out.getvalue().splitlines()[0])
    assert first == {"port": seen["address"][1], "token": TOKEN}
    assert seen["address"][0] == "127.0.0.1" and first["port"] > 0
    assert seen["config"].log_config is None


def test_serve_keeps_query_strings_out_of_the_access_log(deps, monkeypatch, caplog):
    monkeypatch.setenv(api.TOKEN_ENV, TOKEN)
    api.serve(deps, out=io.StringIO(), run=lambda server, sock: None)
    api.serve(deps, out=io.StringIO(), run=lambda server, sock: None)
    access = logging.getLogger("uvicorn.access")
    assert sum(isinstance(f, api._NoQueryStrings) for f in access.filters) == 1
    with caplog.at_level(logging.INFO, logger="uvicorn.access"):
        access.info('%s - "%s %s HTTP/%s" %d', "127.0.0.1:1", "GET", "/action-items?owner=Kari", "1.1", 200)
    assert "/action-items HTTP/1.1" in caplog.text and "Kari" not in caplog.text


def wait_for_exit(server, seconds):
    deadline = time.monotonic() + seconds
    while not server.should_exit and time.monotonic() < deadline:
        time.sleep(0.01)
    return server.should_exit


def test_serve_shuts_down_when_stdin_closes_with_the_flag(deps, monkeypatch):
    monkeypatch.setenv(api.TOKEN_ENV, TOKEN)
    seen = {}

    def fake_run(server, sock):
        seen["exit"] = wait_for_exit(server, 5)

    stdin = io.StringIO("ignored\n")
    api.serve(deps, out=io.StringIO(), stdin=stdin, exit_on_stdin_eof=True, run=fake_run)
    assert seen["exit"] is True


def test_every_answer_closes_its_connection_once_the_service_is_stopping(deps):
    app = api.create_app(deps, TOKEN, allowed_origins=["http://tauri.localhost"], run_jobs=False)
    app.state.server = SimpleNamespace(should_exit=False)
    preflight = {"Origin": "http://tauri.localhost", "Access-Control-Request-Method": "GET"}

    def connections(client):
        answers = [
            client.get("/health"),
            client.get("/health", headers={"Authorization": ""}),
            client.options("/health", headers=preflight),
        ]
        assert [a.status_code for a in answers] == [200, 401, 200]
        return [a.headers.get("connection") for a in answers]

    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        assert connections(client) == [None, None, None]
        app.state.server.should_exit = True
        assert connections(client) == ["close", "close", "close"]


def test_serve_ignores_stdin_without_the_flag(deps, monkeypatch):
    monkeypatch.setenv(api.TOKEN_ENV, TOKEN)
    seen = {}

    def fake_run(server, sock):
        seen["exit"] = wait_for_exit(server, 0.3)

    api.serve(deps, out=io.StringIO(), stdin=io.StringIO(""), run=fake_run)
    assert seen["exit"] is False


def test_serve_generates_a_token_when_none_is_set(deps, monkeypatch):
    monkeypatch.delenv(api.TOKEN_ENV, raising=False)
    out = io.StringIO()
    api.serve(deps, out=out, run=lambda server, sock: None)
    token = json.loads(out.getvalue())["token"]
    assert len(token) >= 40
    out2 = io.StringIO()
    api.serve(deps, out=out2, run=lambda server, sock: None)
    assert json.loads(out2.getvalue())["token"] != token


def test_serve_refuses_a_short_token_from_the_environment(deps, monkeypatch):
    monkeypatch.setenv(api.TOKEN_ENV, "abc")
    with pytest.raises(ValueError, match=api.TOKEN_ENV):
        api.serve(deps, out=io.StringIO(), run=lambda server, sock: None)


def test_logs_never_hold_transcript_summary_or_note_text(deps, caplog):
    caplog.set_level(logging.DEBUG)
    with client_with_worker(deps) as client:
        meeting_id = client.post("/recording/start").json()["meeting_id"]
        client.put(f"/meetings/{meeting_id}/note", json={"body_markdown": "NOTE-TEXT private"})
        client.post("/recording/stop")
        wait_for_status(client, meeting_id, "done")
        client.get(f"/meetings/{meeting_id}/transcript")
    assert caplog.records
    logged = "\n".join(r.getMessage() for r in caplog.records)
    for secret in (SECRET_SPEECH, SECRET_SUMMARY, "NOTE-TEXT"):
        assert secret not in logged


def test_a_failed_stop_keeps_the_session_so_stop_can_be_retried(deps, monkeypatch):
    calls = {"n": 0}
    real_enqueue = store.enqueue_job

    def flaky_enqueue(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError("disk full")
        return real_enqueue(*args, **kwargs)

    with client_for(deps) as client:
        meeting_id = client.post("/recording/start").json()["meeting_id"]
        monkeypatch.setattr(store, "enqueue_job", flaky_enqueue)
        with pytest.raises(OSError):
            client.post("/recording/stop")
        status = client.get("/recording/status").json()
        assert status["active"] is True and status["meeting_id"] == meeting_id
        assert client.post("/recording/stop").status_code == 200
        assert client.get("/recording/status").json()["active"] is False


def full_disk_error():
    error = sqlite3.OperationalError("database or disk is full")
    error.sqlite_errorcode = sqlite3.SQLITE_FULL
    return error


@pytest.fixture
def full_disk(monkeypatch):
    """While `full`, a stopped recording cannot be written to the database."""
    disk = SimpleNamespace(full=True)
    real_enqueue = store.enqueue_job

    def enqueue(*args, **kwargs):
        if disk.full:
            raise full_disk_error()
        return real_enqueue(*args, **kwargs)

    monkeypatch.setattr(store, "enqueue_job", enqueue)
    return disk


@pytest.mark.parametrize("by", ["hand", "silence"])
def test_a_stop_on_a_full_disk_says_so_and_ends_by_itself_when_there_is_space(
    deps, monkeypatch, full_disk, by
):
    monkeypatch.setattr(api, "CALL_END_POLL_S", 0.01)
    monkeypatch.setattr(app.RecordingSession, "call_quiet_s", lambda self: 3600.0)
    with client_for(deps) as client:
        meeting_id = client.post("/recording/start").json()["meeting_id"]
        if by == "hand":
            response = client.post("/recording/stop")
            assert response.status_code == 507
            assert "disk is full" in response.json()["detail"]
        else:
            client.patch("/settings", json={"stop_after_silence_min": 5})
        time.sleep(0.1)
        status = client.get("/recording/status").json()
        assert status["active"] is True and status["state"] == "stopped"
        assert status["save_problem"] == "disk_full"

        # From here on, so that a time taken at the retry shows.
        monkeypatch.setattr(store, "now_iso", lambda: "2099-01-01T00:00:00+00:00")
        full_disk.full = False
        assert wait_until_idle(client)
        meeting = client.get(f"/meetings/{meeting_id}").json()["meeting"]
        assert meeting["status"] == "queued"
        assert not meeting["ended_at"].startswith("2099")
        silence = client.get("/events/state").json()["silence_stop"]
        assert silence == (None if by == "hand" else {"meeting_id": meeting_id, "minutes": 5})


def test_a_new_recording_first_ends_the_one_that_a_full_disk_held_up(deps, full_disk):
    with client_for(deps) as client:
        first = client.post("/recording/start").json()["meeting_id"]
        client.post("/recording/stop")
        refused = client.post("/recording/start")
        assert refused.status_code == 507 and "disk is full" in refused.json()["detail"]

        full_disk.full = False
        started = client.post("/recording/start")
        assert started.status_code == 200 and started.json()["meeting_id"] != first
        assert client.get(f"/meetings/{first}").json()["meeting"]["status"] == "queued"
        client.post("/recording/stop")


def test_settings_and_a_recording_that_do_not_fit_on_the_disk_say_so(deps, monkeypatch):
    def full(*args, **kwargs):
        raise OSError(errno.ENOSPC, "No space left on device")

    with client_for(deps) as client:
        monkeypatch.setattr(Settings, "save", full)
        monkeypatch.setattr(api, "RecordingSession", full)
        for response in (
            client.patch("/settings", json={"stop_after_silence_min": 5}), client.post("/recording/start"),
        ):
            assert response.status_code == 507 and "disk is full" in response.json()["detail"]


def test_a_note_that_does_not_fit_on_the_disk_says_so_to_the_page(deps, monkeypatch):
    connections = []
    real_connect = app.Deps.connect

    def connect(self):
        connections.append(real_connect(self))
        return connections[-1]

    monkeypatch.setattr(app.Deps, "connect", connect)
    meeting_id = add_meeting(deps)
    connections.clear()
    origin = "http://tauri.localhost"
    with client_for(deps, allowed_origins=[origin]) as client:
        def save(text):
            return client.put(
                f"/meetings/{meeting_id}/note", json={"body_markdown": text}, headers={"Origin": origin}
            )

        # SQLite gives the same error when the file may not grow as when the disk is full.
        connections[0].execute("PRAGMA max_page_count = 1")
        response = save("A long note. " * 5000)
        assert response.status_code == 507
        assert "disk is full" in response.json()["detail"]
        # Without it the page cannot read the answer, and says that the service is not there.
        assert response.headers["access-control-allow-origin"] == origin

        connections[0].execute("PRAGMA max_page_count = 1000000")
        assert save("A long note. " * 5000).status_code == 200


def test_a_stop_while_another_program_holds_the_database_says_so_and_ends_by_itself(deps, monkeypatch):
    real_connect = app.Deps.connect

    def connect(self):
        conn = real_connect(self)
        conn.execute("PRAGMA busy_timeout = 10")
        return conn

    monkeypatch.setattr(app.Deps, "connect", connect)
    monkeypatch.setattr(api, "CALL_END_POLL_S", 0.01)
    with client_for(deps) as client:
        client.post("/recording/start")
        other = real_connect(deps)
        try:
            other.execute("BEGIN IMMEDIATE")
            response = client.post("/recording/stop")
            assert response.status_code == 503
            assert "another program" in response.json()["detail"]
            status = client.get("/recording/status").json()
            assert status["active"] is True and status["state"] == "stopped"
        finally:
            other.close()
        assert wait_until_idle(client)


def test_a_changed_meeting_that_does_not_fit_on_the_disk_says_so_to_the_page(deps, monkeypatch):
    def update(conn, *args, **kwargs):
        conn.execute("ROLLBACK")  # as SQLite does by itself when a commit finds the disk full
        raise full_disk_error()

    meeting_id = add_meeting(deps)
    origin = "http://tauri.localhost"
    with client_for(deps, allowed_origins=[origin]) as client:
        monkeypatch.setattr(store, "update_meeting", update)
        response = client.patch(
            f"/meetings/{meeting_id}", json={"title": "Budget"}, headers={"Origin": origin}
        )
        assert response.status_code == 507
        assert "disk is full" in response.json()["detail"]
        assert response.headers["access-control-allow-origin"] == origin


def test_recording_start_is_409_while_another_process_records(deps, monkeypatch):
    monkeypatch.setattr(app, "RECORDER_LOCK_WAIT_S", 0.0)
    other = deps.recorder_lock()
    assert other.acquire()
    try:
        with client_for(deps) as client:
            response = client.post("/recording/start")
            assert response.status_code == 409
            assert "another recording" in response.json()["detail"]
            assert client.get("/meetings").json() == []
    finally:
        other.release()


def test_shutdown_survives_a_recording_that_cannot_stop(deps, monkeypatch):
    with client_for(deps) as client:
        meeting_id = client.post("/recording/start").json()["meeting_id"]

        def broken_stop(self):
            self.recorder.stop()
            raise OSError("disk full")

        monkeypatch.setattr(app.RecordingSession, "stop", broken_stop)
    conn = deps.connect()
    assert store.get_meeting(conn, meeting_id).status == "recording"
    conn.close()


class RecordingWorker:
    def __init__(self, data_dir, **kwargs):
        self.data_dir = data_dir
        self.kwargs = kwargs
        self.started = self.stopped = False
        RecordingWorker.last = self

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True

    def is_alive(self):
        return self.started and not self.stopped


def test_jobs_run_in_a_child_worker_process_by_default(deps, monkeypatch):
    monkeypatch.setattr(api, "WorkerProcess", RecordingWorker)
    with client_for(deps, run_jobs=True) as client:
        worker = RecordingWorker.last
        assert worker.started and worker.data_dir == deps.data_dir
        assert api.TOKEN_ENV in worker.kwargs["drop_env"]
        assert client.get("/health").json()["worker"] is True
    assert worker.stopped


def test_serve_allows_the_tauri_origins_by_default(deps, monkeypatch):
    seen = {}
    real = api.create_app

    def spy(deps, token, **kwargs):
        seen.update(kwargs)
        return real(deps, token, **kwargs)

    monkeypatch.setattr(api, "create_app", spy)
    api.serve(deps, out=io.StringIO(), run=lambda server, sock: None)
    assert tuple(seen["allowed_origins"]) == api.TAURI_ORIGINS


@pytest.mark.parametrize("origin", ["http://localhost:5173", "http://127.0.0.1:1420/"])
def test_dev_origin_accepts_a_loopback_dev_server(origin):
    assert api.check_dev_origin(origin) == origin.rstrip("/")


@pytest.mark.parametrize(
    "origin",
    ["*", "http://localhost", "https://localhost:5173", "http://evil.example:5173", "http://0.0.0.0:80",
     "http://localhost:5173/app", "http://user@localhost:5173", "http://localhost:99999"],
)
def test_dev_origin_refuses_anything_else(origin):
    with pytest.raises(ValueError):
        api.check_dev_origin(origin)


def test_the_live_state_uses_the_shared_connection_on_the_loop_only(deps, monkeypatch):
    threads = {}
    for name in ("active_jobs", "create_notes_meeting"):
        real = getattr(store, name)

        def noted(*args, name=name, real=real, **kwargs):
            threads[name] = threading.get_ident()
            return real(*args, **kwargs)

        monkeypatch.setattr(store, name, noted)
    with client_for(deps) as client:
        assert client.get("/events/state").status_code == 200
        assert client.post("/meetings", json={"title": "x"}).status_code == 201
    assert threads["active_jobs"] == threads["create_notes_meeting"]


@pytest.mark.parametrize("cut_off", [False, True], ids=["closed", "cut off"])
def test_who_asks_while_the_service_starts_is_answered_also_after_others_gave_up(deps, monkeypatch, cut_off):
    monkeypatch.setenv(api.TOKEN_ENV, TOKEN)
    monkeypatch.setattr(api, "create_app", functools.partial(api.create_app, run_jobs=False))
    answers = []

    def run(server, sock):
        # The desktop app was just told the port, and its window asks at once.
        port = sock.getsockname()[1]
        for _ in range(5):
            gave_up = socket.create_connection(("127.0.0.1", port), timeout=5)
            gave_up.sendall(b"GET /events/state HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
            if cut_off:
                linger = struct.pack("hh" if os.name == "nt" else "ii", 1, 0)
                gave_up.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, linger)
            gave_up.close()
        waits = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
        waits.request("GET", "/health", headers={"Authorization": f"Bearer {TOKEN}"})
        service = threading.Thread(target=api._run_uvicorn, args=(server, sock))
        service.start()
        try:
            answers.append(waits.getresponse().status)
            later = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
            later.request("GET", "/health", headers={"Authorization": f"Bearer {TOKEN}"})
            answers.append(later.getresponse().status)
        finally:
            server.should_exit = True
            service.join(20)

    api.serve(deps, out=io.StringIO(), run=run)
    assert answers == [200, 200]


def test_a_restarted_service_gets_its_port_back_but_never_one_in_use():
    first = api.bind_loopback("127.0.0.1", 0)
    port = first.getsockname()[1]
    with pytest.raises(OSError):
        api.bind_loopback("127.0.0.1", port)
    page = socket.create_connection(("127.0.0.1", port))
    served, _ = first.accept()
    # The service closes first, so its side of the connection lingers.
    served.close()
    page.close()
    first.close()
    api.bind_loopback("127.0.0.1", port).close()

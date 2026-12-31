"""The model that AfterWords runs itself. No model is loaded: a small web server stands in for the program."""
import http.server
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from fakes import FakeEngine, FakeTranscriber
from meetingnotes import decisions, meeting_types, store, summary_model
from meetingnotes.engines import (
    AnswerCutOff,
    EngineConfigError,
    EngineError,
    EngineWaits,
    get_engine,
    local,
    local_server,
)
from meetingnotes.engines import status as engine_status
from meetingnotes.engines.local import LocalEngine
from meetingnotes.engines.local_server import LocalServer, ServerFailed
from meetingnotes.jobqueue import redo_summary, refresh_destination
from meetingnotes.locks import FileLock
from meetingnotes.models import Segment
from meetingnotes.ports import HeavyEngine
from test_api import client_for

STAND_IN = """
import http.server, json, os, sys
args = sys.argv[1:]
port = int(args[args.index("--port") + 1])
key = "Bearer " + os.environ["LLAMA_API_KEY"]

class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def reply(self, status, data):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def do_GET(self):
        self.reply(200 if self.path == "/health" else 404, {})
    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        if self.headers["Authorization"] != key:
            return self.reply(401, {})
        seen = {"args": args, "env": sorted(os.environ)}
        self.reply(200, {"choices": [{"message": {"content": json.dumps(seen)}, "finish_reason": "stop"}]})

http.server.HTTPServer(("127.0.0.1", port), Handler).serve_forever()
"""


class StandIn:
    """In place of LocalServer: answers with `reply`, which may also be a function that is called first."""

    def __init__(self, reply="written", finish="stop"):
        self.reply, self.finish = reply, finish
        self.started: list[bool] = []
        self.stopped = 0
        self.fails_on_graphics = False
        self.dies_while_writing = False
        self.refuses: tuple[int, dict] | None = None
        self.asked = threading.Event()

    def __call__(self, program, model, *, context_tokens, graphics):
        outer = self
        outer.started.append(graphics)

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                self.send_error(404)

            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                outer.asked.set()
                if outer.dies_while_writing:
                    server.alive = False
                    return
                if outer.refuses is not None and (graphics or outer.refuses[0] != 500):
                    status, error = outer.refuses
                    body = json.dumps({"error": error}).encode()
                    self.send_response(status)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                text = outer.reply() if callable(outer.reply) else outer.reply
                body = json.dumps({
                    "choices": [{"message": {"content": text}, "finish_reason": outer.finish}],
                    "usage": {"prompt_tokens": 7, "completion_tokens": 3},
                }).encode()
                try:
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except OSError:
                    pass

        web = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        web.daemon_threads = True
        threading.Thread(target=web.serve_forever, daemon=True).start()

        class Server:
            base_url = f"http://127.0.0.1:{web.server_port}/v1"
            key = "k"
            alive = True

            def wait_until_ready(self, look):
                look()
                if graphics and outer.fails_on_graphics:
                    raise ServerFailed("no memory")

            def ends_within(self, seconds):
                return not self.alive

            def stop(self):
                self.alive = False
                outer.stopped += 1
                web.shutdown()
                web.server_close()

        server = Server()
        server.graphics = graphics
        return server


@pytest.fixture(autouse=True)
def installed(tmp_path, monkeypatch):
    """The program and the model are there; neither is ever run."""
    for name, variable in (("llama-server", local.ENV_PROGRAM), ("model.gguf", local.ENV_MODEL)):
        (tmp_path / name).write_bytes(b"x")
        monkeypatch.setenv(variable, str(tmp_path / name))
    monkeypatch.setattr(LocalEngine, "_graphics_failed", False)
    monkeypatch.setattr(local, "LOOK_S", 0.02)


def engine(tmp_path, stand_in, graphics=False):
    return LocalEngine(tmp_path, server=stand_in, graphics=lambda program: graphics)


def test_loads_the_model_once_and_frees_the_memory(tmp_path):
    program = StandIn()
    writer = engine(tmp_path, program)
    used = []
    writer.on_usage = used.append
    assert isinstance(writer, HeavyEngine)
    assert (program.started, writer.is_local) == ([], True)
    assert writer.complete("s", "u") == writer.complete("s", "u", room=100) == "written"
    assert (program.started, program.stopped) == ([False], 0)
    assert [(u.model, u.input_tokens, u.output_tokens, u.cost_usd) for u in used] == [
        ("Gemma 4 26B", 7, 3, 0.0)
    ] * 2
    writer.close()
    assert program.stopped == 1
    writer.complete("s", "u")
    assert len(program.started) == 2
    writer.close()


def test_a_cut_off_answer_is_not_a_fault_of_the_program(tmp_path):
    program = StandIn(finish="length")
    writer = engine(tmp_path, program)
    with pytest.raises(AnswerCutOff):
        writer.complete("s", "u")
    assert program.started == [False]
    writer.close()


def test_a_text_over_the_limit_does_not_load_the_model(tmp_path):
    program = StandIn()
    writer = engine(tmp_path, program)
    with pytest.raises(EngineError, match="over this engine's limit"):
        writer.complete("s", "u" * writer.max_input_chars)
    assert program.started == []


def test_too_many_tokens_get_a_plain_message(tmp_path):
    """The limit counts characters, and some languages take more tokens for them."""
    program = StandIn()
    message = "request (12516 tokens) exceeds the available context size (8192 tokens), try increasing it"
    program.refuses = (400, {"code": 400, "message": message, "type": "exceed_context_size_error"})
    writer = engine(tmp_path, program, graphics=True)
    with pytest.raises(EngineError) as raised:
        writer.complete("s", "u")
    assert (str(raised.value), program.started) == (local.TOO_LONG, [True])
    writer.close()


def test_a_graphics_chip_that_fails_while_the_program_goes_on(tmp_path):
    program = StandIn()
    program.refuses = (500, {"code": 500, "message": "device lost", "type": "server_error"})
    writer = engine(tmp_path, program, graphics=True)
    assert writer.complete("s", "u") == "written"
    assert (program.started, program.stopped) == ([True, False], 1)
    writer.close()


def test_an_empty_answer_says_nothing_about_the_graphics_chip(tmp_path):
    program = StandIn(reply="")
    writer = engine(tmp_path, program, graphics=True)
    with pytest.raises(EngineError):
        writer.complete("s", "u")
    assert (program.started, LocalEngine._graphics_failed) == ([True], False)
    writer.close()


def test_a_test_that_takes_too_long_frees_the_memory(tmp_path, monkeypatch, deps):
    go_on = threading.Event()
    program = StandIn(reply=lambda: go_on.wait(10) and "late")
    monkeypatch.setattr(engine_status, "get_engine", lambda name, settings: engine(tmp_path, program))
    monkeypatch.setattr(engine_status, "LOCAL_TEST_TIMEOUT_S", 1.0)
    assert engine_status.run_test(deps.settings, "local").reason == "No answer within 1 s."
    deadline = time.monotonic() + 10
    while not program.stopped and time.monotonic() < deadline:
        time.sleep(0.02)
    go_on.set()
    assert program.stopped == 1


@pytest.mark.parametrize("when", ["loading", "writing"])
def test_goes_on_with_the_processor_when_the_graphics_chip_fails(tmp_path, when):
    program = StandIn()
    writer = engine(tmp_path, program, graphics=True)
    if when == "loading":
        program.fails_on_graphics = True
        assert writer.complete("s", "u") == "written"
    else:
        program.dies_while_writing = True
        with pytest.raises(EngineError, match="free memory"):
            writer.complete("s", "u")
    assert program.started == [True, False]
    writer.close()
    # The next job does not try the chip again.
    program.dies_while_writing = False
    later = engine(tmp_path, program, graphics=True)
    later.complete("s", "u")
    later.close()
    assert program.started == [True, False, False]


def test_makes_room_for_a_recording_while_it_writes(tmp_path):
    recording = threading.Event()
    go_on = threading.Event()

    def writes():
        recording.set()
        go_on.wait(10)
        return "too late"

    program = StandIn(reply=writes)
    writer = engine(tmp_path, program)
    writer.hold = recording.is_set
    with pytest.raises(EngineWaits):
        writer.complete("s", "u")
    go_on.set()
    assert program.stopped == 1
    # The lock is free too: another process may use the model.
    assert FileLock(tmp_path / local.LOCK_NAME).acquire()


def test_there_is_never_more_than_one_model_in_memory(tmp_path):
    program = StandIn()
    first, second = engine(tmp_path, program), engine(tmp_path, program)
    first.complete("s", "u")
    second.lock_wait_s = 0
    with pytest.raises(EngineError, match="writing already"):
        second.complete("s", "u")
    assert len(program.started) == 1
    second.lock_wait_s = 10
    threading.Timer(0.1, first.close).start()
    assert second.complete("s", "u") == "written"
    second.close()


def test_what_is_missing_is_said(tmp_path, monkeypatch, deps):
    status = engine_status.engine_status(deps.settings, "local")
    assert (status.usable, status.destination, status.host) == (True, "this PC", None)
    monkeypatch.setenv(local.ENV_MODEL, str(tmp_path / "gone"))
    monkeypatch.setattr(summary_model, "memory_bytes", lambda: 32 * 2**30)
    assert engine_status.engine_status(deps.settings, "local").reason == local.NO_MODEL
    # No download is offered there, so nothing says that one is missing.
    monkeypatch.setattr(summary_model, "memory_bytes", lambda: 16 * 2**30)
    too_small = engine_status.engine_status(deps.settings, "local")
    assert "needs a PC with 24 GB of memory" in too_small.reason
    assert too_small.included is False
    monkeypatch.delenv(local.ENV_MODEL)
    # A file that is not whole does not count.
    folder = local.models_folder(tmp_path)
    folder.mkdir(parents=True)
    (folder / local.MODEL_FILE.names[0]).write_bytes(b"part")
    assert local.model_path(tmp_path) is None
    monkeypatch.delenv(local.ENV_PROGRAM)
    assert local.not_ready(tmp_path) == local.NO_PROGRAM
    with pytest.raises(EngineError, match="cannot run"):
        get_engine("local", deps.settings).complete("s", "u")


def test_not_listed_in_an_app_without_the_program(monkeypatch, deps):
    def names():
        return [s.name for s in engine_status.engine_statuses(deps.settings)]

    monkeypatch.setattr(engine_status, "ollama_models", lambda url: [])
    assert "local" in names()
    monkeypatch.delenv(local.ENV_PROGRAM)
    assert "local" not in names()


def meeting_to_summarize(deps, conn):
    meeting = store.create_meeting(conn, title="Sync", space="work", engine="local")
    store.replace_segments(conn, meeting.id, FakeTranscriber().segments["mic"])
    store.update_meeting(conn, meeting.id, status="done", language="nb")
    store.update_job(conn, store.enqueue_job(conn, meeting.id).id, state="done")
    return meeting, redo_summary(conn, meeting.id, settings=deps.settings)


@pytest.fixture
def local_deps(deps, tmp_path):
    program = StandIn(reply="## Summary\n\nWe talked.")
    deps.engine_for = lambda name: engine(tmp_path, program)
    deps.program = program
    return deps


def test_a_job_frees_the_memory_when_it_is_done(local_deps):
    conn = local_deps.connect()
    meeting, job = meeting_to_summarize(local_deps, conn)
    assert local_deps.job_runner(conn).run_next()
    assert store.get_job(conn, job.id).state == "done"
    assert store.latest_summary(conn, meeting.id).destination == "this PC"
    assert (len(local_deps.program.started), local_deps.program.stopped) == (1, 1)
    conn.close()


def test_a_job_waits_for_the_recording_and_others_go_on(local_deps):
    conn = local_deps.connect()
    meeting, job = meeting_to_summarize(local_deps, conn)
    other = store.create_meeting(conn, title="Now", space="work", engine="local")
    runner = local_deps.job_runner(conn)
    assert not runner.run_next()
    # A job that needs no model runs, although it came later.
    third = store.create_meeting(conn, title="Old", space="work", engine="local")
    store.update_meeting(conn, third.id, status="done")
    cleanup = store.enqueue_job(conn, third.id, step="cleanup")
    assert runner.run_next()
    assert store.get_job(conn, cleanup.id).state == "done"
    assert (store.get_job(conn, job.id).state, local_deps.program.started) == ("queued", [])
    store.update_meeting(conn, other.id, status="done")
    assert runner.run_next()
    assert store.get_job(conn, job.id).state == "done"
    conn.close()


def asked_for(data_dir):
    """A download of the model that has not ended."""
    folder = local.models_folder(data_dir)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / local.WANTED).touch()
    return folder / local.WANTED


def test_a_meeting_waits_for_the_model_and_gets_its_summary_afterwards(local_deps, tmp_path, monkeypatch):
    conn = local_deps.connect()
    monkeypatch.delenv(local.ENV_MODEL)
    mark = asked_for(local_deps.data_dir)
    meeting, job = meeting_to_summarize(local_deps, conn)
    runner = local_deps.job_runner(conn)
    assert not runner.run_next()
    assert (store.get_job(conn, job.id).state, local_deps.program.started) == ("queued", [])
    # Here now.
    monkeypatch.setenv(local.ENV_MODEL, str(tmp_path / "model.gguf"))
    mark.unlink()
    assert runner.run_next()
    assert store.latest_summary(conn, meeting.id).body_markdown.startswith("## Summary")
    conn.close()


def test_a_meeting_does_not_wait_for_a_download_that_failed(local_deps, monkeypatch):
    conn = local_deps.connect()
    monkeypatch.delenv(local.ENV_MODEL)
    mark = asked_for(local_deps.data_dir)
    _, job = meeting_to_summarize(local_deps, conn)
    runner = local_deps.job_runner(conn)
    assert not runner.run_next()
    mark.write_bytes(local.HELD_UP)
    assert local.not_ready(local_deps.data_dir) == local.NO_MODEL
    assert runner.run_next()
    job = store.get_job(conn, job.id)
    assert (job.state, local.NO_MODEL_FOR_JOB in job.error) == ("failed", True)
    conn.close()


def test_the_engine_waits_only_for_a_model_that_was_asked_for(tmp_path, monkeypatch):
    monkeypatch.delenv(local.ENV_MODEL)
    with pytest.raises(EngineConfigError, match=local.NO_MODEL):
        engine(tmp_path, StandIn()).complete("s", "u")
    asked_for(tmp_path)
    with pytest.raises(EngineWaits, match=local.DOWNLOADING):
        engine(tmp_path, StandIn()).complete("s", "u")


def test_the_setup_can_end_while_the_model_is_downloaded(local_deps, monkeypatch):
    monkeypatch.delenv(local.ENV_MODEL)
    with client_for(local_deps) as client:
        refused = client.post("/setup", json={"default_engine": "local"})
        assert (refused.status_code, "On this PC is not ready" in refused.json()["detail"]) == (409, True)
        mark = asked_for(local_deps.data_dir)
        setup = client.post("/setup", json={"default_engine": "local"}).json()
        assert (setup["setup_done"], setup["default_engine"]) == (True, "local")
        conn = local_deps.connect()
        meeting_to_summarize(local_deps, conn)

        def activity():
            return [job["activity"] for job in client.get("/events/state").json()["jobs"]]

        assert activity() == ["waiting_for_model"]
        mark.unlink()
        assert activity() == [None]
        conn.close()


def test_a_recording_that_starts_puts_the_job_back(local_deps):
    conn = local_deps.connect()
    meeting, job = meeting_to_summarize(local_deps, conn)
    other = store.create_meeting(conn, title="Now", space="work", engine="local")
    store.update_meeting(conn, other.id, status="done")
    program = local_deps.program
    written, go_on = program.reply, threading.Event()

    def writes():
        own = local_deps.connect()
        store.update_meeting(own, other.id, status="recording")
        own.close()
        go_on.wait(10)
        return written

    program.reply = writes
    runner = local_deps.job_runner(conn)
    runner.run_next()
    go_on.set()
    job = store.get_job(conn, job.id)
    assert (job.state, job.step, job.attempts, job.error) == ("queued", "summarize", 0, None)
    assert store.get_meeting(conn, meeting.id).status == "queued"
    assert program.stopped == 1
    store.update_meeting(conn, other.id, status="done")
    program.reply = written
    runner.run_next()
    assert store.get_job(conn, job.id).state == "done"
    conn.close()


@pytest.mark.parametrize("starts_at", [2, 3])
def test_what_comes_after_the_summary_waits_too_and_is_not_lost(local_deps, starts_at):
    """The summary itself is not written again."""
    conn = local_deps.connect()
    meeting, job = meeting_to_summarize(local_deps, conn)
    standup_type = meeting_types.built_in_id(conn, meeting_types.STANDUP_TYPE)
    series = decisions.create_series(conn, "Standup", standup_type)
    store.update_meeting(conn, meeting.id, title="Meeting 2026-03-02 10:00", series_id=series.id)
    other = store.create_meeting(conn, title="Now", space="work", engine="local")
    store.update_meeting(conn, other.id, status="done")
    asked = []
    texts = ["## Summary\n\nWe talked.", "Budget talk", "me | done | the budget"]

    def writes():
        asked.append(texts[0])
        if len(asked) == starts_at:
            own = local_deps.connect()
            store.update_meeting(own, other.id, status="recording")
            own.close()
            time.sleep(0.3)
        return texts.pop(0)

    local_deps.program.reply = writes
    runner = local_deps.job_runner(conn)
    runner.run_next()
    assert store.get_job(conn, job.id).state == "queued"
    assert len(store.list_summaries(conn, meeting.id)) == 1
    assert not runner.run_next()
    store.update_meeting(conn, other.id, status="done")
    asked.clear()
    texts[:] = ["Budget talk", "me | done | the budget"]
    local_deps.program.reply = lambda: texts.pop(0)
    runner.run_next()
    assert store.get_job(conn, job.id).state == "done"
    assert (store.get_meeting(conn, meeting.id).title, texts) == ("Budget talk", [])
    assert len(store.list_summaries(conn, meeting.id)) == 1
    conn.close()


def test_another_engine_chosen_while_the_job_waits_does_what_comes_after_the_summary(local_deps):
    conn = local_deps.connect()
    meeting, job = meeting_to_summarize(local_deps, conn)
    store.update_meeting(conn, meeting.id, title="Meeting 2026-03-02 10:00")
    store.add_summary(
        conn,
        meeting.id,
        engine="local",
        model="m",
        template_id=None,
        body_markdown="## Summary\n\nWe talked.",
        job_id=job.id,
    )
    store.update_meeting(conn, meeting.id, engine="ollama")
    refresh_destination(conn, meeting.id, local_deps.settings)
    other = FakeEngine(reply="Budget talk")
    local_deps.engine_for = lambda name: {"ollama": other}[name]
    local_deps.job_runner(conn).run_next()
    assert store.get_job(conn, job.id).state == "done"
    assert store.get_meeting(conn, meeting.id).title == "Budget talk"
    assert len(store.list_summaries(conn, meeting.id)) == 1
    conn.close()


def test_a_meeting_over_the_limit_is_summarized_in_parts_with_one_load(local_deps):
    conn = local_deps.connect()
    meeting, job = meeting_to_summarize(local_deps, conn)
    said = "We talked about the plan for the summer party and who brings what. " * 10
    segments = [Segment(i * 1000, i * 1000 + 900, f"{i} {said}", "mic") for i in range(80)]
    store.replace_segments(conn, meeting.id, segments)
    assert sum(len(s.text) for s in segments) > 2 * LocalEngine(local_deps.data_dir).max_input_chars
    asked = 0

    def writes():
        nonlocal asked
        asked += 1
        return "## Summary\n\nWe talked."

    local_deps.program.reply = writes
    local_deps.job_runner(conn).run_next()
    assert store.get_job(conn, job.id).state == "done"
    assert asked > 3 and local_deps.program.started == [False]
    conn.close()


def test_a_test_of_the_engine_frees_the_memory(monkeypatch, tmp_path, deps):
    program = StandIn(reply="OK")
    monkeypatch.setattr(engine_status, "get_engine", lambda name, settings: engine(tmp_path, program))
    assert engine_status.run_test(deps.settings, "local").ok
    assert program.stopped == 1
    conn = deps.connect()
    store.create_meeting(conn, title="Now", space="work", engine="local")
    conn.close()
    result = engine_status.run_test(deps.settings, "local", hold=deps.is_recording)
    assert (result.ok, result.reason, len(program.started)) == (False, local.RECORDING, 1)


@pytest.fixture
def python_as_program(tmp_path, monkeypatch):
    """The real LocalServer, with a Python script where the program would be."""
    script = tmp_path / "stand_in.py"
    script.write_text(STAND_IN)
    real = local_server.start_with_us
    monkeypatch.setattr(
        local_server,
        "start_with_us",
        lambda command, env: real([sys.executable, str(script), *command[1:]], env),
    )


def test_the_program_is_started_for_this_pc_only(tmp_path, monkeypatch, python_as_program):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-secret")
    monkeypatch.setenv("LLAMA_ARG_HOST", "0.0.0.0")
    writer = LocalEngine(tmp_path, graphics=lambda program: False)
    seen = json.loads(writer.complete("s", "u"))
    server = writer._server
    args = seen["args"]
    assert args[args.index("--host") + 1] == "127.0.0.1"
    assert {"--offline", "--no-webui", "--no-slots"} <= set(args)
    assert args[args.index("--device") + 1] == "none"
    assert not any(server.key in a for a in args)
    assert not {"ANTHROPIC_API_KEY", "LLAMA_ARG_HOST"} & set(seen["env"])
    writer.close()
    assert not server.alive
    writer.complete("s", "u")
    assert (writer._server.key, writer._server.base_url) != (server.key, server.base_url)
    writer.close()


def test_the_program_runs_in_its_own_folder(tmp_path, monkeypatch):
    own, elsewhere = tmp_path / "own", tmp_path / "elsewhere"
    own.mkdir()
    elsewhere.mkdir()
    ran_in = []

    def run(command, **options):
        ran_in.append((command[0], options.get("cwd")))
        return subprocess.CompletedProcess([], 0, stdout=b"")

    class Started:
        def __init__(self, command, **options):
            ran_in.append((command[-1], options.get("cwd")))

    class NoJob:
        def add(self, proc):
            pass

    monkeypatch.chdir(elsewhere)
    monkeypatch.setattr(local_server.subprocess, "run", run)
    monkeypatch.setattr(local_server.subprocess, "Popen", Started)
    monkeypatch.setattr(local_server, "_Job", NoJob)
    program = own / "llama-server"
    local_server.sees_graphics(program)
    local_server.start_with_us([str(program)], {})
    assert ran_in == [(str(program), own)] * 2


def test_a_program_and_a_model_named_from_here_are_found_from_its_folder(tmp_path, monkeypatch):
    started = []
    done = subprocess.CompletedProcess([], 0, stdout=b"")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(local_server.subprocess, "run", lambda command, **o: started.append(command) or done)
    monkeypatch.setattr(
        local_server, "start_with_us", lambda command, env: started.append(command) or (None, None)
    )
    local_server.sees_graphics(Path("own/p"))
    LocalServer(Path("own/p"), Path("m.gguf"), context_tokens=4096, graphics=False)
    assert [command[0] for command in started] == [str(tmp_path / "own" / "p")] * 2
    assert started[1][started[1].index("-m") + 1] == str(tmp_path / "m.gguf")


def test_the_program_really_starts_in_its_own_folder(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    told = tmp_path / "told"
    code = "import os, sys; open(sys.argv[1], 'w').write(os.getcwd())"
    proc, job = local_server.start_with_us([sys.executable, "-c", code, str(told)], dict(os.environ))
    assert proc.wait(30) == 0
    if job is not None:
        job.close()
    assert os.path.samefile(told.read_text(), os.path.dirname(sys.executable))


def test_the_model_comes_from_a_fixed_revision():
    assert re.search(r"/resolve/[0-9a-f]{40}/", local.MODEL_FILE.url)


def test_a_program_that_ends_at_once_is_reported(tmp_path, monkeypatch):
    real = local_server.start_with_us
    ends = [sys.executable, "-c", "raise SystemExit(3)"]
    monkeypatch.setattr(local_server, "start_with_us", lambda command, env: real(ends, env))
    server = LocalServer(tmp_path / "p", tmp_path / "m", context_tokens=4096, graphics=False)
    with pytest.raises(ServerFailed, match="ended with 3"):
        server.wait_until_ready(lambda: None, timeout_s=30)
    server.stop()


@pytest.mark.parametrize(
    "printed, seen",
    [
        ("Available devices:\n  Vulkan0: Intel(R) Arc(TM) (18000 MiB, 17000 MiB free)", True),
        ("Available devices:\n  (none)", False),
        ("Available devices:\n  Vulkan0: llvmpipe (LLVM 20.1) (16000 MiB, 16000 MiB free)", False),
    ],
)
def test_a_graphics_chip_is_used_only_when_the_program_lists_one(monkeypatch, tmp_path, printed, seen):
    done = subprocess.CompletedProcess([], 0, stdout=printed.encode())
    passed_on = {}

    def run(*args, **options):
        passed_on.update(options["env"])
        return done

    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-secret")
    monkeypatch.setattr(local_server.subprocess, "run", run)
    assert local_server.sees_graphics(tmp_path / "p") is seen
    assert passed_on and "ANTHROPIC_API_KEY" not in passed_on


PARENT = """
import os, sys
from meetingnotes.engines.local_server import start_with_us
proc, job = start_with_us([sys.executable, "-c", {child!r}, sys.argv[1]], dict(os.environ))
sys.stdin.readline()
"""
# Writes a growing file for as long as it lives.
CHILD = """
import sys, time
while True:
    with open(sys.argv[1], "a") as f:
        f.write("x")
    time.sleep(0.05)
"""


def test_the_program_ends_when_this_process_is_killed(tmp_path):
    alive = tmp_path / "alive"
    parent = subprocess.Popen(
        [sys.executable, "-c", PARENT.format(child=CHILD), str(alive)],
        stdin=subprocess.PIPE,
        env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)},
    )
    deadline = time.monotonic() + 30
    while not alive.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert alive.exists()
    # As in a crash: nothing of the parent runs any more.
    parent.kill()
    parent.wait(10)
    time.sleep(1)
    size = alive.stat().st_size
    time.sleep(0.5)
    assert alive.stat().st_size == size

import signal
import subprocess
import sys
import threading
import time

import pytest

from meetingnotes import worker_process
from meetingnotes.config import ENV_DATA_DIR, ENV_PLAIN_CPU
from meetingnotes.worker_process import WorkerProcess, child_environment, worker_command


class FakeStdin:
    def __init__(self, proc):
        self.proc = proc

    def close(self):
        if self.proc.stops_on_eof:
            self.proc.exit(0)


class FakeProc:
    """A child process that never runs: it exits when told to, or on stdin EOF if it obeys that."""

    def __init__(self, pid, stops_on_eof=True):
        self.pid = pid
        self.stops_on_eof = stops_on_eof
        self.returncode = None
        self.killed = False
        self.stdin = FakeStdin(self)
        self._done = threading.Event()

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        if not self._done.wait(timeout):
            raise subprocess.TimeoutExpired("worker", timeout)
        return self.returncode

    def exit(self, code):
        self.returncode = code
        self._done.set()

    def kill(self):
        self.killed = True
        self.exit(-9)


class FakePopen:
    def __init__(self, stops_on_eof=True):
        self.calls: list[tuple] = []
        self.procs: list[FakeProc] = []
        self.stops_on_eof = stops_on_eof

    def __call__(self, args, **kwargs):
        self.calls.append((args, kwargs))
        self.procs.append(FakeProc(1000 + len(self.procs), self.stops_on_eof))
        return self.procs[-1]


def wait_until(condition, seconds=5.0):
    deadline = time.monotonic() + seconds
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.01)
    return condition()


def test_the_child_is_this_python_running_the_worker_command():
    command = worker_command()
    assert command[0] == sys.executable
    assert command[-4:] == ["-m", "meetingnotes.cli", "worker", "--supervised"]


def test_the_child_gets_the_data_dir_and_not_the_api_token(tmp_path, monkeypatch):
    monkeypatch.setenv("MEETINGNOTES_TOKEN", "secret-token-0123456789")
    monkeypatch.setenv(ENV_DATA_DIR, "somewhere-else")
    monkeypatch.setenv("PATH_FOR_TEST", "kept")
    env = child_environment(tmp_path, drop=("MEETINGNOTES_TOKEN",))
    assert env[ENV_DATA_DIR] == str(tmp_path)
    assert "MEETINGNOTES_TOKEN" not in env
    assert env["PATH_FOR_TEST"] == "kept"


def test_start_spawns_the_worker_with_a_stdin_pipe_without_running_it(tmp_path, monkeypatch):
    monkeypatch.setenv("MEETINGNOTES_TOKEN", "secret-token-0123456789")
    popen = FakePopen()
    worker = WorkerProcess(tmp_path, drop_env=("MEETINGNOTES_TOKEN",), popen=popen)
    worker.start()
    try:
        assert worker.is_alive()
        (args, kwargs), = popen.calls
        assert args == worker_command()
        assert kwargs["env"][ENV_DATA_DIR] == str(tmp_path)
        assert "MEETINGNOTES_TOKEN" not in kwargs["env"]
        assert kwargs["stdin"] == subprocess.PIPE
        assert kwargs["stdout"] == subprocess.DEVNULL
        if sys.platform == "win32":
            assert kwargs["creationflags"] & subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            assert kwargs["start_new_session"] is True
    finally:
        worker.stop()
    assert not worker.is_alive()
    assert popen.procs[0].returncode == 0 and not popen.procs[0].killed


def test_stop_kills_a_child_that_ignores_stdin(tmp_path):
    popen = FakePopen(stops_on_eof=False)
    worker = WorkerProcess(tmp_path, popen=popen, stop_timeout_s=0.05)
    worker.start()
    worker.stop()
    assert popen.procs[0].killed
    assert len(popen.procs) == 1


def test_a_dead_child_is_restarted_each_time_with_backoff_up_to_the_cap(tmp_path, monkeypatch):
    monkeypatch.setattr(worker_process, "RESTART_MAX_S", 0.04)
    popen = FakePopen()
    worker = WorkerProcess(tmp_path, popen=popen, restart_first_s=0.01)
    waits = []
    wait = worker._stopping.wait
    monkeypatch.setattr(worker._stopping, "wait", lambda seconds: waits.append(seconds) or wait(seconds))
    worker.start()
    try:
        for expected in range(1, 11):
            assert wait_until(lambda n=expected: len(popen.procs) == n)
            popen.procs[-1].exit(1)
        assert wait_until(lambda: len(popen.procs) == 11)
        assert worker.is_alive()
    finally:
        worker.stop()
    assert waits[:10] == [0.01, 0.02, *[0.04] * 8]


def test_a_worker_that_gave_its_memory_back_is_replaced_at_once(tmp_path):
    popen = FakePopen()
    worker = WorkerProcess(tmp_path, popen=popen, restart_first_s=60)
    worker.start()
    try:
        popen.procs[0].exit(worker_process.EXIT_GOES_ON)
        assert wait_until(lambda: len(popen.procs) == 2)
        assert worker.is_alive()
    finally:
        worker.stop()


def test_a_child_that_cannot_be_started_is_tried_again(tmp_path):
    popen = FakePopen()
    refusals = [OSError("no memory"), OSError("no memory")]

    def start(args, **kwargs):
        if popen.procs and refusals:
            raise refusals.pop()
        return popen(args, **kwargs)

    worker = WorkerProcess(tmp_path, popen=start, restart_first_s=0.01)
    worker.start()
    try:
        popen.procs[-1].exit(1)
        assert wait_until(lambda: len(popen.procs) == 2)
        assert worker.is_alive()
    finally:
        worker.stop()


def test_a_child_that_ran_long_is_restarted_quickly_again(tmp_path, monkeypatch):
    monkeypatch.setattr(worker_process, "STABLE_S", 0.0)
    popen = FakePopen()
    worker = WorkerProcess(tmp_path, popen=popen, restart_first_s=0.01)
    waits = []
    wait = worker._stopping.wait
    monkeypatch.setattr(worker._stopping, "wait", lambda seconds: waits.append(seconds) or wait(seconds))
    worker.start()
    try:
        for expected in range(1, 4):
            assert wait_until(lambda n=expected: len(popen.procs) == n)
            popen.procs[-1].exit(1)
        assert wait_until(lambda: len(popen.procs) == 4)
    finally:
        worker.stop()
    assert waits[:3] == [0.01] * 3


@pytest.mark.parametrize("refused", [3221225501, -signal.SIGILL])
def test_after_a_refused_instruction_new_children_do_without_the_newest_ones(tmp_path, monkeypatch, refused):
    monkeypatch.delenv(ENV_PLAIN_CPU, raising=False)
    popen = FakePopen()
    worker = WorkerProcess(tmp_path, popen=popen, restart_first_s=0.01)
    worker.start()
    try:
        for expected, code in enumerate((1, refused, 1), start=1):
            assert wait_until(lambda n=expected: len(popen.procs) == n)
            popen.procs[-1].exit(code)
        assert wait_until(lambda: len(popen.procs) == 4)
    finally:
        worker.stop()
    assert [ENV_PLAIN_CPU in kwargs["env"] for _, kwargs in popen.calls] == [False, False, True, True]


def test_no_restart_after_stop(tmp_path):
    popen = FakePopen()
    worker = WorkerProcess(tmp_path, popen=popen, restart_first_s=0.01)
    worker.start()
    worker.stop()
    time.sleep(0.1)
    assert len(popen.procs) == 1

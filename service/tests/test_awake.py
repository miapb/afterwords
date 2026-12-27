"""The PC does not fall asleep by itself while AfterWords records or, when plugged in, works on a meeting."""
import ctypes
import sys
import threading
import time
from contextlib import contextmanager

import pytest

from fakes import FakeSource, make_ctx, make_meeting
from meetingnotes import awake, jobqueue, store
from meetingnotes.recorder.core import Recorder


@pytest.fixture
def requests(monkeypatch):
    made = []
    monkeypatch.setattr(awake, "_request", lambda state: made.append(state) or True)
    return made


KEEP = awake.ES_CONTINUOUS | awake.ES_SYSTEM_REQUIRED


def no_devices():
    mic, system = FakeSource(), FakeSource()
    mic.failing_opens = system.failing_opens = 10**6
    return mic, system


def until(true, seconds=10.0):
    deadline = time.monotonic() + seconds
    while not true():
        assert time.monotonic() < deadline
        time.sleep(0.005)


def test_the_pc_stays_awake_from_start_to_stop_also_without_a_device_and_when_paused(tmp_path, requests):
    rec = Recorder(tmp_path / "rec", *no_devices(), poll_interval=0.001)
    assert requests == []
    rec.start()
    until(lambda: requests == [KEEP])
    rec.pause()
    time.sleep(0.02)
    assert requests == [KEEP]
    rec.resume()
    rec.stop()
    assert requests == [KEEP, awake.ES_CONTINUOUS]


def test_the_request_ends_after_an_error(requests):
    with pytest.raises(ValueError), awake.keep_awake():
        raise ValueError
    assert requests == [KEEP, awake.ES_CONTINUOUS]


class FakeWindows:
    """kernel32 with the one call in it."""

    def __init__(self, answer):
        self.asked = []

        def call(state):
            self.asked.append(state)
            if isinstance(answer, Exception):
                raise answer
            return answer

        self.SetThreadExecutionState = call


@pytest.fixture
def windows(monkeypatch):
    def pretend(answer):
        fake = FakeWindows(answer)
        monkeypatch.setattr(awake.sys, "platform", "win32")
        monkeypatch.setattr(ctypes, "WinDLL", lambda name: fake, raising=False)
        return fake

    return pretend


def test_windows_is_asked_for_the_pc_and_not_for_the_screen(windows):
    fake = windows(0x80000000)
    with awake.keep_awake():
        assert fake.asked == [0x80000001]
    assert fake.asked == [0x80000001, 0x80000000]


@pytest.mark.parametrize("answer", [0, OSError("no such call")])
def test_a_refused_request_does_not_stop_the_recording(tmp_path, windows, caplog, answer):
    fake = windows(answer)
    steps = []
    rec = Recorder(tmp_path / "rec", *no_devices(), poll_interval=0.001)
    rec.step = lambda: steps.append(1)
    # Only the loop: the rest of a recording asks for the system it runs on.
    loop = threading.Thread(target=rec._run)
    loop.start()
    until(lambda: steps)
    rec._halt.set()
    loop.join()
    assert fake.asked == [KEEP]
    assert "SetThreadExecutionState" in caplog.text


@pytest.fixture
def plugged_in(monkeypatch, requests):
    """On Windows with a plug: [True] is in, [False] is out."""
    plug = [True]
    monkeypatch.setattr(awake.sys, "platform", "win32")
    monkeypatch.setattr(awake, "_plugged_in", lambda: plug[0])
    return plug


def test_a_plugged_in_pc_stays_awake_until_the_work_is_done(plugged_in, requests):
    with awake.keep_awake_when_plugged_in(look_s=0.001):
        until(lambda: requests == [KEEP])
        time.sleep(0.02)
        assert requests == [KEEP]
    assert requests == [KEEP, awake.ES_CONTINUOUS]


def test_on_battery_the_pc_may_sleep(plugged_in, requests):
    plugged_in[0] = False
    with awake.keep_awake_when_plugged_in(look_s=0.001):
        time.sleep(0.02)
    assert requests == []


def test_the_plug_is_taken_out_and_put_back_half_way(plugged_in, requests):
    with awake.keep_awake_when_plugged_in(look_s=0.001):
        until(lambda: requests == [KEEP])
        plugged_in[0] = False
        until(lambda: requests == [KEEP, awake.ES_CONTINUOUS])
        plugged_in[0] = True
        until(lambda: requests == [KEEP, awake.ES_CONTINUOUS, KEEP])
    assert requests[-1] == awake.ES_CONTINUOUS


@pytest.mark.parametrize(("line", "plugged"), [(0, False), (1, True), (255, True)])
def test_windows_says_whether_the_pc_is_plugged_in(windows, line, plugged):
    def status(into):
        into[0] = line
        return 1

    windows(0).GetSystemPowerStatus = status
    assert awake._plugged_in() is plugged


def test_windows_does_not_say_whether_the_pc_is_plugged_in(windows):
    fake = windows(0)
    fake.GetSystemPowerStatus = lambda into: 0
    assert awake._plugged_in() is False
    del fake.GetSystemPowerStatus
    assert awake._plugged_in() is False


@pytest.mark.parametrize("step", ["transcribe", "no such step"])
def test_the_pc_stays_awake_during_a_job_and_not_after_it(conn, tmp_path, monkeypatch, step):
    holding = []

    @contextmanager
    def hold():
        holding.append("start")
        yield
        holding.append("end")

    monkeypatch.setattr(jobqueue, "keep_awake_when_plugged_in", hold)
    monkeypatch.setattr(jobqueue.JobRunner, "_run_step", lambda *args: holding.append("step"))
    ctx = make_ctx(conn)
    meeting = make_meeting(conn, tmp_path)
    store.enqueue_job(conn, meeting.id, step=step)
    worker = jobqueue.JobRunner(ctx, set_low_priority=lambda low: None)
    assert worker.run_next()
    assert (holding[0], holding[-1]) == ("start", "end")
    assert ("step" in holding) is (step == "transcribe")


def test_a_job_runs_also_when_the_pc_cannot_be_kept_awake(plugged_in, monkeypatch, caplog):
    def refuse(self):
        raise RuntimeError("can't start new thread")

    monkeypatch.setattr(threading.Thread, "start", refuse)
    ran = []
    with awake.keep_awake_when_plugged_in():
        ran.append(1)
    assert ran
    assert "RuntimeError" in caplog.text


@pytest.mark.skipif(sys.platform != "win32", reason="asks Windows")
def test_windows_knows_that_it_must_stay_awake(tmp_path, monkeypatch, caplog):
    def asked(state=KEEP):
        """What this thread had asked for. Not what keeps the PC awake: other programs do that too."""
        call = ctypes.WinDLL("kernel32").SetThreadExecutionState
        call.argtypes, call.restype = (ctypes.c_uint32,), ctypes.c_uint32
        return call(state)

    with awake.keep_awake():
        assert asked() == KEEP
    assert asked(awake.ES_CONTINUOUS) == awake.ES_CONTINUOUS

    found = []
    rec = Recorder(tmp_path / "rec", *no_devices(), poll_interval=0.001)
    rec.step = lambda: found.append(asked())
    rec.start()
    until(lambda: found)
    rec.stop()
    assert set(found) == {KEEP}

    awake._plugged_in()
    assert "GetSystemPowerStatus" not in caplog.text
    found.clear()
    # The first look is before the request.
    monkeypatch.setattr(awake, "_plugged_in", lambda: found.append(asked() if found else 0) or True)
    with awake.keep_awake_when_plugged_in(look_s=0.001):
        until(lambda: len(found) > 2)
    assert set(found[1:]) == {KEEP}

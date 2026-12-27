"""The PC does not fall asleep by itself while AfterWords records."""
import ctypes
import os
import sys
import threading
import time

import pytest

from fakes import FakeSource
from meetingnotes import awake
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


@pytest.mark.skipif(sys.platform != "win32", reason="asks Windows")
def test_windows_knows_that_it_must_stay_awake(tmp_path):
    def kept_awake():
        state = ctypes.c_uint32(0)
        # 16 is SystemExecutionState: what all programs and drivers ask for together.
        assert ctypes.WinDLL("powrprof").CallNtPowerInformation(16, None, 0, ctypes.byref(state), 4) == 0
        return bool(state.value & awake.ES_SYSTEM_REQUIRED)

    if kept_awake() and not os.environ.get("CI"):
        pytest.skip("something else keeps this PC awake, such as music or a call")
    until(lambda: not kept_awake())
    rec = Recorder(tmp_path / "rec", *no_devices(), poll_interval=0.001)
    rec.start()
    until(kept_awake)
    rec.stop()
    until(lambda: not kept_awake())

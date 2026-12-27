"""The PC does not fall asleep by itself while AfterWords records."""
import sys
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


def test_a_refused_request_does_not_stop_the_recording(tmp_path, monkeypatch):
    monkeypatch.setattr(awake, "_request", lambda state: False)
    rec = Recorder(tmp_path / "rec", *no_devices(), poll_interval=0.001)
    rec.start()
    time.sleep(0.05)
    assert rec.stop().duration_ms > 0


@pytest.mark.skipif(sys.platform != "win32", reason="asks Windows")
def test_windows_knows_that_it_must_stay_awake(tmp_path):
    import ctypes

    def kept_awake():
        state = ctypes.c_uint32(0)
        # 16 is SystemExecutionState: what all programs and drivers ask for together.
        assert ctypes.WinDLL("powrprof").CallNtPowerInformation(16, None, 0, ctypes.byref(state), 4) == 0
        return bool(state.value & awake.ES_SYSTEM_REQUIRED)

    until(lambda: not kept_awake())
    rec = Recorder(tmp_path / "rec", *no_devices(), poll_interval=0.001)
    rec.start()
    until(kept_awake)
    rec.stop()
    until(lambda: not kept_awake())

import logging
import sys
import threading
from collections.abc import Iterator
from contextlib import contextmanager

log = logging.getLogger(__name__)

# winbase.h execution states
ES_SYSTEM_REQUIRED = 0x00000001
ES_CONTINUOUS = 0x80000000
# How often a job looks whether the PC is still plugged in.
LOOK_S = 15.0


@contextmanager
def keep_awake() -> Iterator[None]:
    """Windows does not put the PC to sleep by itself in the meantime; the screen may turn off. On battery,
    newer laptops end the request five minutes after the time they are set to sleep. It belongs to the thread
    that makes it, so it also ends with that thread. Never raises itself."""
    asked = _request(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
    try:
        yield
    finally:
        if asked:
            _request(ES_CONTINUOUS)


@contextmanager
def keep_awake_when_plugged_in(look_s: float = LOOK_S) -> Iterator[None]:
    """As keep_awake, but a PC on battery may sleep, also when it is unplugged in the meantime."""
    if sys.platform != "win32":
        yield
        return
    done = threading.Event()
    # On a thread of its own: a job can wait for an engine for minutes without a chance to look.
    thread = threading.Thread(target=_hold_when_plugged_in, args=(done, look_s), name="awake", daemon=True)
    try:
        thread.start()
    except RuntimeError as exc:
        log.warning("the PC is not kept awake: %s", type(exc).__name__)
        yield
        return
    try:
        yield
    finally:
        done.set()
        thread.join()


def _hold_when_plugged_in(done: threading.Event, look_s: float) -> None:
    while not done.is_set():
        if _plugged_in():
            with keep_awake():
                while not done.wait(look_s) and _plugged_in():
                    pass
        else:
            done.wait(look_s)


def _plugged_in() -> bool:
    try:
        import ctypes

        # SYSTEM_POWER_STATUS, 12 bytes. The first is 0 on battery, 1 when plugged in and 255 when unknown,
        # as a PC without a battery can say.
        status = (ctypes.c_ubyte * 12)()
        return bool(ctypes.WinDLL("kernel32").GetSystemPowerStatus(status)) and status[0] != 0
    except Exception as exc:
        log.warning("GetSystemPowerStatus failed: %s", type(exc).__name__)
        return False


def _request(state: int) -> bool:
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.SetThreadExecutionState.argtypes = (ctypes.c_uint32,)
        kernel32.SetThreadExecutionState.restype = ctypes.c_uint32
        if kernel32.SetThreadExecutionState(state):
            return True
        log.warning("SetThreadExecutionState(%#x) was refused", state)
    except Exception as exc:
        log.warning("SetThreadExecutionState(%#x) failed: %s", state, type(exc).__name__)
    return False

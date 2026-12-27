import logging
import sys
from collections.abc import Iterator
from contextlib import contextmanager

log = logging.getLogger(__name__)

# winbase.h execution states
ES_SYSTEM_REQUIRED = 0x00000001
ES_CONTINUOUS = 0x80000000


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

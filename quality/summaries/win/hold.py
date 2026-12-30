"""Locks so many GB of memory, as other programs would hold, and then waits."""
import ctypes
import sys
import time
from ctypes import wintypes

size = int(float(sys.argv[1]) * 2**30)
k = ctypes.WinDLL("kernel32", use_last_error=True)
k.GetCurrentProcess.restype = wintypes.HANDLE
k.SetProcessWorkingSetSize.argtypes = (wintypes.HANDLE, ctypes.c_size_t, ctypes.c_size_t)
k.VirtualAlloc.argtypes = (ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD, wintypes.DWORD)
k.VirtualAlloc.restype = ctypes.c_void_p
k.VirtualLock.argtypes = (ctypes.c_void_p, ctypes.c_size_t)
print("room", k.SetProcessWorkingSetSize(k.GetCurrentProcess(), size + 2**26, size + 2**27), flush=True)
held, part = 0, 2**28
while held < size:
    at = k.VirtualAlloc(None, part, 0x3000, 4)
    if not at or not k.VirtualLock(at, part):
        print("stopped", ctypes.get_last_error(), flush=True)
        break
    held += part
print("held", held / 2**30, flush=True)
time.sleep(99999)

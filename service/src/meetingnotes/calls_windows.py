"""Who uses the microphone on Windows: the programs with a running sound session on one (Core Audio)."""
import ctypes
import os
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from ctypes import POINTER, byref, c_int, c_uint32, c_void_p, wintypes
from typing import Any

from meetingnotes import wincom
from meetingnotes.calls import program_name

_SPEAKERS, _MICROPHONES = 0, 1
_ACTIVE_DEVICES = 1
_RUNNING = 1
_CLSCTX_ALL = 23
_QUERY_LIMITED_INFORMATION = 0x1000
_ALL_PROCESSES = 0x2
_INVALID_HANDLE = c_void_p(-1).value
# The part of Windows that shows web pages inside programs such as Teams: the program is what started it.
_WEB_VIEW = "msedgewebview2.exe"
_MAX_PARENTS = 8


def _guid(text: str) -> Any:
    return (ctypes.c_ubyte * 16).from_buffer_copy(uuid.UUID(text).bytes_le)


_CLSID_ENUMERATOR = _guid("BCDE0395-E52F-467C-8E3D-C4579291692E")
_IID_ENUMERATOR = _guid("A95664D2-9614-4F35-A746-DE8DB63617E6")
_IID_SESSION_MANAGER2 = _guid("77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F")
_IID_SESSION_CONTROL2 = _guid("BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D")


class _ProcessEntry(ctypes.Structure):
    """PROCESSENTRY32W"""

    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


@contextmanager
def _object(obj: c_void_p, index: int, argtypes: tuple, *args: Any) -> Iterator[c_void_p]:
    """The object that a method gives, released afterwards."""
    found = c_void_p()
    wincom.call(obj, index, (*argtypes, POINTER(c_void_p)), *args, byref(found))
    try:
        yield found
    finally:
        wincom.release(found)


def _number(obj: c_void_p, index: int, kind: Any = c_uint32) -> int:
    value = kind()
    wincom.call(obj, index, (POINTER(kind),), byref(value))
    return value.value


class WindowsLook:
    def __init__(self) -> None:
        self._enumerator: c_void_p | None = None
        # The names of the processes seen at the last look, so each is looked up once.
        self._names: dict[int, dict[int, str | None]] = {}
        self._kernel32 = _kernel32()
        ole32 = ctypes.OleDLL("ole32")
        ole32.CoInitializeEx.restype = ctypes.c_long
        ole32.CoInitializeEx(None, 0)  # fails harmlessly if the thread already has an apartment
        enumerator = c_void_p()
        ole32.CoCreateInstance(
            _CLSID_ENUMERATOR, None, _CLSCTX_ALL, _IID_ENUMERATOR, byref(enumerator)
        )
        self._enumerator = enumerator

    def on_microphone(self) -> set[str]:
        return self._programs(_MICROPHONES)

    def playing(self) -> set[str]:
        # Asked now and then only: Windows can have given a process number to another program by now.
        self._names.pop(_SPEAKERS, None)
        return self._programs(_SPEAKERS)

    def close(self) -> None:
        enumerator, self._enumerator = self._enumerator, None
        if enumerator is not None:
            wincom.release(enumerator)

    def _programs(self, flow: int) -> set[str]:
        known = self._names.get(flow, {})
        # Process 0 is Windows' own sounds.
        pids = self._running(flow) - {0, os.getpid()}
        names = {pid: known[pid] if pid in known else self._name(pid) for pid in pids}
        self._names[flow] = names
        return {name for name in names.values() if name is not None}

    def _running(self, flow: int) -> set[int]:
        found: set[int] = set()
        # IMMDeviceEnumerator::EnumAudioEndpoints, IMMDeviceCollection::GetCount
        with _object(self._enumerator, 3, (c_int, c_uint32), flow, _ACTIVE_DEVICES) as devices:
            for index in range(_number(devices, 3)):
                try:
                    found |= self._running_on(devices, index)
                except OSError:
                    continue  # a device that is unplugged at this moment
        return found

    def _running_on(self, devices: c_void_p, index: int) -> set[int]:
        found: set[int] = set()
        with (
            # IMMDeviceCollection::Item, IMMDevice::Activate, IAudioSessionManager2::GetSessionEnumerator
            _object(devices, 4, (c_uint32,), index) as device,
            _object(
                device, 3, (c_void_p, c_uint32, c_void_p), _IID_SESSION_MANAGER2, _CLSCTX_ALL, None
            ) as manager,
            _object(manager, 5, ()) as sessions,
        ):
            # IAudioSessionEnumerator::GetCount and GetSession
            for place in range(_number(sessions, 3, c_int)):
                try:
                    with _object(sessions, 4, (c_int,), place) as session:
                        # IAudioSessionControl::GetState
                        if _number(session, 3, c_int) != _RUNNING:
                            continue
                        with _object(session, 0, (c_void_p,), _IID_SESSION_CONTROL2) as control:
                            found.add(_number(control, 14))  # IAudioSessionControl2::GetProcessId
                except OSError:
                    continue  # a program that ends at this moment
        return found

    def _name(self, pid: int) -> str | None:
        file_name = self._file_name(pid)
        if file_name.casefold() == _WEB_VIEW:
            file_name = self._behind_web_view(pid)
        return program_name(file_name)

    def _file_name(self, pid: int) -> str:
        handle = self._kernel32.OpenProcess(_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return ""
        try:
            path, size = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
            if not self._kernel32.QueryFullProcessImageNameW(handle, 0, path, byref(size)):
                return ""
            return os.path.basename(path.value)
        finally:
            self._kernel32.CloseHandle(handle)

    def _behind_web_view(self, pid: int) -> str:
        processes = self._processes()
        for _ in range(_MAX_PARENTS):
            file_name, parent = processes.get(pid, ("", 0))
            if file_name.casefold() != _WEB_VIEW:
                return file_name
            pid = parent
        return ""

    def _processes(self) -> dict[int, tuple[str, int]]:
        """Each process with its file name and the process that started it."""
        snapshot = self._kernel32.CreateToolhelp32Snapshot(_ALL_PROCESSES, 0)
        if snapshot in (None, _INVALID_HANDLE):
            return {}
        try:
            entry = _ProcessEntry(dwSize=ctypes.sizeof(_ProcessEntry))
            found = {}
            more = self._kernel32.Process32FirstW(snapshot, byref(entry))
            while more:
                found[entry.th32ProcessID] = (entry.szExeFile, entry.th32ParentProcessID)
                more = self._kernel32.Process32NextW(snapshot, byref(entry))
            return found
        finally:
            self._kernel32.CloseHandle(snapshot)


def _kernel32() -> Any:
    lib = ctypes.WinDLL("kernel32")
    lib.OpenProcess.restype = lib.CreateToolhelp32Snapshot.restype = c_void_p
    lib.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    lib.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    lib.CloseHandle.argtypes = [c_void_p]
    lib.QueryFullProcessImageNameW.argtypes = [
        c_void_p, wintypes.DWORD, wintypes.LPWSTR, POINTER(wintypes.DWORD),
    ]  # fmt: skip
    lib.Process32FirstW.argtypes = lib.Process32NextW.argtypes = [c_void_p, POINTER(_ProcessEntry)]
    return lib

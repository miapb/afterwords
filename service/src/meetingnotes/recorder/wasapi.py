"""WASAPI capture sources (Windows only) on pyaudiowpatch, imported lazily.

PortAudio reads the device list once per initialisation and only re-reads it after every instance in
the process has terminated. So both sources share one PortAudioHost, and reopening after a device
change terminates it, which also closes the other source's stream; that source then reports a loss
and reopens a moment later (the recorder pads the gap with silence).

PortAudio is not thread-safe either: starting, opening or ending it in two threads at once ends the whole
process. Each request for the device list runs in a thread of its own, so lists and sources take turns.
"""
import ctypes
import logging
import threading
import time
from collections import deque
from typing import Any

import numpy as np

from meetingnotes import wincom
from meetingnotes.config import Settings
from meetingnotes.recorder.core import DeviceLost
from meetingnotes.recorder.devices import DeviceList

log = logging.getLogger(__name__)

DEFAULT_CHECK_S = 2.0
MIC_STALL_S = 2.0  # a working mic delivers continuously; loopback is silent while nothing plays

_E_RENDER, _E_CAPTURE, _E_MULTIMEDIA = 0, 1, 1
_CLSID_ENUMERATOR = "{BCDE0395-E52F-467C-8E3D-C4579291692E}"
_IID_ENUMERATOR = "{A95664D2-9614-4F35-A746-DE8DB63617E6}"
_PVOID = ctypes.POINTER(ctypes.c_void_p)

_portaudio = threading.Lock()


class PortAudioHost:
    def __init__(self) -> None:
        self._pa: Any = None
        self._streams = 0
        self.generation = 0

    def pyaudio(self) -> Any:
        if self._pa is None:
            import pyaudiowpatch

            self._pa = pyaudiowpatch.PyAudio()
        return self._pa

    def opened(self) -> None:
        self._streams += 1

    def closed(self) -> None:
        self._streams -= 1
        if self._streams <= 0:
            self._terminate()

    def refresh(self) -> None:
        self._terminate()
        self.generation += 1

    def _terminate(self) -> None:
        if self._pa is not None:
            self._pa.terminate()
            self._pa = None
        self._streams = 0


class _WasapiSource:
    capture = True

    def __init__(self, host: PortAudioHost, device_name: str = ""):
        self.host = host
        self.device_name = device_name
        self._stream: Any = None
        self._channels = 1
        self._chunks: deque[bytes] = deque()
        self._generation: int | None = None
        self._lost_since_open = False
        self._attempt_generation: int | None = None
        self._default_id: str | None = None
        self._checked_at = 0.0
        self._last_data_at = 0.0

    def open(self) -> int:
        with _portaudio:
            return self._open()

    def _open(self) -> int:
        import pyaudiowpatch

        self._refresh_if_stale()
        pa = self.host.pyaudio()
        info = self._resolve(pa)
        rate = int(info["defaultSampleRate"])
        self._channels = int(info["maxInputChannels"])
        self._chunks.clear()
        self._stream = pa.open(
            format=pyaudiowpatch.paFloat32,
            channels=self._channels,
            rate=rate,
            input=True,
            input_device_index=int(info["index"]),
            stream_callback=self._on_audio,
        )
        self.host.opened()
        self._generation = self.host.generation
        self._lost_since_open = False
        self._checked_at = self._last_data_at = time.monotonic()
        return rate

    def read(self) -> np.ndarray:
        if self._stream is None or self._generation != self.host.generation:
            raise DeviceLost("PortAudio was re-initialised")
        if not self._stream.is_active():
            raise DeviceLost("stream stopped")
        now = time.monotonic()
        if not self.device_name and now - self._checked_at >= DEFAULT_CHECK_S:
            self._checked_at = now
            if _default_endpoint_id(self.capture) != self._default_id:
                raise DeviceLost("default device changed")
        chunks = []
        while self._chunks:
            chunks.append(self._chunks.popleft())
        if chunks:
            self._last_data_at = now
        elif self.capture and now - self._last_data_at >= MIC_STALL_S:
            raise DeviceLost("no data")
        return np.frombuffer(b"".join(chunks), dtype=np.float32).reshape(-1, self._channels)

    def close(self) -> None:
        with _portaudio:
            self._close()

    def _close(self) -> None:
        stream, self._stream = self._stream, None
        self._lost_since_open = True
        if stream is None or self._generation != self.host.generation:
            return
        try:
            stream.close()
        finally:
            self.host.closed()

    def _on_audio(self, in_data: bytes | None, frame_count: int, time_info: dict, status: int) -> tuple:
        import pyaudiowpatch

        if in_data:
            self._chunks.append(in_data)
        return None, pyaudiowpatch.paContinue

    def _refresh_if_stale(self) -> None:
        current = _default_endpoint_id(self.capture) if not self.device_name else None
        # Once per loss or default change, and only if nobody refreshed since our last attempt:
        # a refresh interrupts the other track.
        untouched = self._attempt_generation == self.host.generation
        if untouched and (self._lost_since_open or current != self._default_id):
            self.host.refresh()
        self._attempt_generation = self.host.generation
        self._lost_since_open = False
        self._default_id = current

    def _resolve(self, pa: Any) -> dict:
        raise NotImplementedError


class MicSource(_WasapiSource):
    capture = True

    def _resolve(self, pa: Any) -> dict:
        if self.device_name:
            found = find_device(_wasapi_devices(pa, inputs=True), self.device_name)
            if found:
                return found
            log.warning("configured microphone not found, using the default")
        return pa.get_default_wasapi_device(d_in=True)


class LoopbackSource(_WasapiSource):
    capture = False

    def _resolve(self, pa: Any) -> dict:
        if self.device_name:
            found = find_device(_wasapi_devices(pa, inputs=False), self.device_name)
            if found:
                return pa.get_wasapi_loopback_analogue_by_dict(found)
            log.warning("configured output device not found, using the default")
        return pa.get_default_wasapi_loopback()


def open_sources(settings: Settings) -> tuple[MicSource, LoopbackSource]:
    host = PortAudioHost()
    return MicSource(host, settings.mic_device), LoopbackSource(host, settings.system_device)


def list_devices() -> DeviceList:
    """Names for the settings screen: WASAPI microphones, and WASAPI outputs to capture from."""
    import pyaudiowpatch

    with _portaudio, pyaudiowpatch.PyAudio() as pa:
        return DeviceList(
            mic=[d["name"] for d in _wasapi_devices(pa, inputs=True)],
            system=[d["name"] for d in _wasapi_devices(pa, inputs=False)],
        )


def find_device(devices: list[dict], name: str) -> dict | None:
    for device in devices:
        if device["name"] == name:
            return device
    wanted = name.casefold()
    for device in devices:
        if wanted in device["name"].casefold():
            return device
    return None


def _wasapi_devices(pa: Any, *, inputs: bool) -> list[dict]:
    import pyaudiowpatch

    key = "maxInputChannels" if inputs else "maxOutputChannels"
    return [
        d
        for d in pa.get_device_info_generator_by_host_api(host_api_type=pyaudiowpatch.paWASAPI)
        if d[key] > 0 and not d["isLoopbackDevice"]
    ]


def _default_endpoint_id(capture: bool) -> str | None:
    """Windows' current default endpoint id, read from Core Audio, which unlike PortAudio is live."""
    try:
        return _query_default_endpoint(_E_CAPTURE if capture else _E_RENDER)
    except (OSError, AttributeError):
        return None


def _query_default_endpoint(flow: int) -> str | None:
    ole32 = ctypes.WinDLL("ole32")
    ole32.CoInitializeEx.restype = ctypes.c_long
    ole32.CoInitializeEx(None, 0)  # fails harmlessly if the thread already has an apartment
    ole32.CLSIDFromString.restype = ctypes.HRESULT
    ole32.CoCreateInstance.restype = ctypes.HRESULT

    clsid, iid = (ctypes.c_byte * 16)(), (ctypes.c_byte * 16)()
    ole32.CLSIDFromString(ctypes.c_wchar_p(_CLSID_ENUMERATOR), ctypes.byref(clsid))
    ole32.CLSIDFromString(ctypes.c_wchar_p(_IID_ENUMERATOR), ctypes.byref(iid))
    enumerator = ctypes.c_void_p()
    ole32.CoCreateInstance(ctypes.byref(clsid), None, 1, ctypes.byref(iid), ctypes.byref(enumerator))
    try:
        device = ctypes.c_void_p()
        try:
            # IMMDeviceEnumerator::GetDefaultAudioEndpoint; fails when no device of that kind exists
            argtypes = (ctypes.c_int, ctypes.c_int, _PVOID)
            wincom.call(enumerator, 4, argtypes, flow, _E_MULTIMEDIA, ctypes.byref(device))
        except OSError:
            return None
        try:
            raw = ctypes.c_void_p()
            wincom.call(device, 5, (_PVOID,), ctypes.byref(raw))  # IMMDevice::GetId
            try:
                return ctypes.wstring_at(raw.value)
            finally:
                ole32.CoTaskMemFree(raw)
        finally:
            wincom.release(device)
    finally:
        wincom.release(enumerator)

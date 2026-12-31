"""Linux capture sources on libpulse, the PulseAudio client library, which PipeWire answers to as well.

libpulse comes with the desktop, so it is loaded with ctypes and nothing is shipped. Computer sound is
the "monitor" source that the sound server keeps for every output.

Each source has its own connection and event loop, driven only from the thread that calls open(),
read() and close(): no callback thread, and nothing left over when the sound server restarts.
"""
import ctypes
import logging
import time
from collections import Counter
from collections.abc import Callable
from ctypes import POINTER, c_char_p, c_int, c_size_t, c_uint8, c_uint32, c_void_p
from dataclasses import dataclass
from functools import cache
from typing import Any

import numpy as np

from meetingnotes.config import Settings
from meetingnotes.recorder.core import TARGET_RATE, DeviceLost
from meetingnotes.recorder.devices import DeviceList

log = logging.getLogger(__name__)

DEFAULT_CHECK_S = 2.0
# A working mic delivers continuously; a monitor may be silent while nothing plays. Longer than on
# Windows: a virtual mic, such as one with noise removal, can take two seconds to deliver for the first time.
MIC_STALL_S = 4.0
# Short, because the recorder's thread waits here and the other track waits with it.
WAIT_S = 1.0
FRAGMENT_S = 0.05
FRAME_BYTES = 4

# From pulse/def.h and pulse/sample.h; part of libpulse's stable interface.
_CONTEXT_READY, _CONTEXT_FAILED, _CONTEXT_TERMINATED = 4, 5, 6
_STREAM_READY, _STREAM_FAILED, _STREAM_TERMINATED = 2, 3, 4
_NO_AUTOSPAWN = 0x0001
_DONT_MOVE, _ADJUST_LATENCY = 0x0200, 0x2000
_FLOAT32LE = 5
_UNSET = 0xFFFFFFFF


class _SampleSpec(ctypes.Structure):
    _fields_ = [("format", c_int), ("rate", c_uint32), ("channels", c_uint8)]


class _ChannelMap(ctypes.Structure):
    _fields_ = [("channels", c_uint8), ("map", c_int * 32)]


class _Volume(ctypes.Structure):
    _fields_ = [("channels", c_uint8), ("values", c_uint32 * 32)]


class _BufferAttr(ctypes.Structure):
    _fields_ = [(n, c_uint32) for n in ("maxlength", "tlength", "prebuf", "minreq", "fragsize")]


class _ServerInfo(ctypes.Structure):
    _fields_ = [
        ("user_name", c_char_p),
        ("host_name", c_char_p),
        ("server_version", c_char_p),
        ("server_name", c_char_p),
        ("sample_spec", _SampleSpec),
        ("default_sink_name", c_char_p),
        ("default_source_name", c_char_p),
    ]


class _SourceInfo(ctypes.Structure):
    """The first fields of pa_source_info; the library allocates it, so the rest can be left out."""

    _fields_ = [
        ("name", c_char_p),
        ("index", c_uint32),
        ("description", c_char_p),
        ("sample_spec", _SampleSpec),
        ("channel_map", _ChannelMap),
        ("owner_module", c_uint32),
        ("volume", _Volume),
        ("mute", c_int),
        ("monitor_of_sink", c_uint32),
        ("monitor_of_sink_name", c_char_p),
    ]


_ServerCallback = ctypes.CFUNCTYPE(None, c_void_p, POINTER(_ServerInfo), c_void_p)
_SourceCallback = ctypes.CFUNCTYPE(None, c_void_p, POINTER(_SourceInfo), c_int, c_void_p)

_SIGNATURES: dict[str, tuple[Any, list[Any]]] = {
    "pa_mainloop_new": (c_void_p, []),
    "pa_mainloop_free": (None, [c_void_p]),
    "pa_mainloop_get_api": (c_void_p, [c_void_p]),
    "pa_mainloop_iterate": (c_int, [c_void_p, c_int, c_void_p]),
    "pa_context_new": (c_void_p, [c_void_p, c_char_p]),
    "pa_context_connect": (c_int, [c_void_p, c_char_p, c_int, c_void_p]),
    "pa_context_get_state": (c_int, [c_void_p]),
    "pa_context_disconnect": (None, [c_void_p]),
    "pa_context_unref": (None, [c_void_p]),
    "pa_context_get_server_info": (c_void_p, [c_void_p, _ServerCallback, c_void_p]),
    "pa_context_get_source_info_list": (c_void_p, [c_void_p, _SourceCallback, c_void_p]),
    "pa_operation_unref": (None, [c_void_p]),
    "pa_stream_new": (c_void_p, [c_void_p, c_char_p, POINTER(_SampleSpec), c_void_p]),
    "pa_stream_connect_record": (c_int, [c_void_p, c_char_p, POINTER(_BufferAttr), c_int]),
    "pa_stream_get_state": (c_int, [c_void_p]),
    "pa_stream_peek": (c_int, [c_void_p, POINTER(c_void_p), POINTER(c_size_t)]),
    "pa_stream_drop": (c_int, [c_void_p]),
    "pa_stream_disconnect": (c_int, [c_void_p]),
    "pa_stream_unref": (None, [c_void_p]),
}


@cache
def library() -> Any:
    """libpulse, or OSError when this computer does not have it."""
    lib = ctypes.CDLL("libpulse.so.0")
    for name, (result, arguments) in _SIGNATURES.items():
        function = getattr(lib, name)
        function.restype, function.argtypes = result, arguments
    return lib


@dataclass(frozen=True)
class Source:
    name: str
    description: str
    monitor_of: str | None
    # The number that streams name it by.
    index: int = -1


@dataclass(frozen=True)
class Defaults:
    source: str
    sink: str


def _text(value: bytes | None) -> str:
    return (value or b"").decode("utf-8", "replace")


class Connection:
    """One client of the sound server. Not thread-safe: use it from one thread."""

    def __init__(self) -> None:
        self._lib = library()
        self._loop = self._context = None
        self._defaults: Defaults | None = None
        self._sources: list[Source] = []
        self._listed = self._list_failed = False
        # Kept as long as the connection: libpulse calls them later.
        self._on_server = _ServerCallback(self._server_info)
        self._on_source = _SourceCallback(self._source_info)
        self._loop = self._lib.pa_mainloop_new()
        self._context = self._lib.pa_context_new(self._lib.pa_mainloop_get_api(self._loop), b"AfterWords")
        try:
            if self._lib.pa_context_connect(self._context, None, _NO_AUTOSPAWN, None) < 0:
                raise DeviceLost("no sound server")
            self.wait(lambda: self._lib.pa_context_get_state(self._context) == _CONTEXT_READY)
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        if self._context is not None:
            self._lib.pa_context_disconnect(self._context)
            self._lib.pa_context_unref(self._context)
            self._context = None
        if self._loop is not None:
            self._lib.pa_mainloop_free(self._loop)
            self._loop = None

    def pump(self) -> None:
        """Handles what the server has sent, without waiting."""
        while (handled := self._lib.pa_mainloop_iterate(self._loop, 0, None)) > 0:
            pass
        if handled < 0 or self._lib.pa_context_get_state(self._context) in (
            _CONTEXT_FAILED,
            _CONTEXT_TERMINATED,
        ):
            raise DeviceLost("the sound server is gone")

    def wait(self, done: Callable[[], bool]) -> None:
        deadline = time.monotonic() + WAIT_S
        while True:
            self.pump()
            if done():
                return
            if time.monotonic() >= deadline:
                raise DeviceLost("the sound server did not answer")
            time.sleep(0.005)

    def ask_defaults(self) -> None:
        """The answer is in `latest_defaults` after a later pump."""
        self._start(self._lib.pa_context_get_server_info(self._context, self._on_server, None))

    @property
    def latest_defaults(self) -> Defaults | None:
        return self._defaults

    def defaults(self) -> Defaults:
        self._defaults = None
        self.ask_defaults()
        self.wait(lambda: self._defaults is not None)
        return self._defaults

    def ask_sources(self) -> None:
        """The answer is in `latest_sources` after a later pump."""
        self._sources, self._listed, self._list_failed = [], False, False
        self._start(self._lib.pa_context_get_source_info_list(self._context, self._on_source, None))

    @property
    def latest_sources(self) -> list[Source] | None:
        return self._sources if self._listed and not self._list_failed else None

    def sources(self) -> list[Source]:
        # Asked once more when it could not answer: the page that shows the list doesn't ask again by itself.
        for _ in range(2):
            self.ask_sources()
            self.wait(lambda: self._listed)
            if not self._list_failed:
                return self._sources
        raise DeviceLost("the sound server did not say which devices there are")

    def record(self, source: str) -> "Stream":
        return Stream(self, self._lib, self._context, source)

    def _start(self, operation: int | None) -> None:
        if not operation:
            raise DeviceLost("the sound server refused a request")
        self._lib.pa_operation_unref(operation)

    def _server_info(self, _context: int, info: Any, _data: Any) -> None:
        if info:
            found = info.contents
            self._defaults = Defaults(_text(found.default_source_name), _text(found.default_sink_name))

    def _source_info(self, _context: int, info: Any, end: int, _data: Any) -> None:
        if end or not info:
            # Below zero it could not answer, and the list is not whole.
            self._listed, self._list_failed = True, end < 0
            return
        found = info.contents
        name = _text(found.name)
        monitor_of = _text(found.monitor_of_sink_name) if found.monitor_of_sink != _UNSET else None
        self._sources.append(Source(name, _text(found.description) or name, monitor_of or None, found.index))


class Stream:
    """Mono 32-bit float sound at the recorder's own rate: the sound server mixes and resamples."""

    def __init__(self, connection: Connection, lib: Any, context: int, source: str) -> None:
        self._connection, self._lib = connection, lib
        spec = _SampleSpec(_FLOAT32LE, TARGET_RATE, 1)
        self._stream = lib.pa_stream_new(context, b"Meeting recording", ctypes.byref(spec), None)
        if not self._stream:
            raise DeviceLost("the sound server refused the recording")
        fragment = int(TARGET_RATE * FRAGMENT_S) * FRAME_BYTES
        buffer = _BufferAttr(_UNSET, _UNSET, _UNSET, _UNSET, fragment)
        try:
            # Never moved to another device: the computer track would then record a microphone.
            flags = _DONT_MOVE | _ADJUST_LATENCY
            if lib.pa_stream_connect_record(self._stream, source.encode(), ctypes.byref(buffer), flags) < 0:
                raise DeviceLost("the device cannot be recorded")
            connection.wait(self._ready)
        except BaseException:
            self.close()
            raise

    def read(self) -> np.ndarray:
        self._connection.pump()
        self._ready()
        blocks = []
        data, size = c_void_p(), c_size_t()
        while True:
            if self._lib.pa_stream_peek(self._stream, ctypes.byref(data), ctypes.byref(size)) < 0:
                raise DeviceLost("the recording stopped")
            if not size.value:
                break
            # No data but a size is a hole in the sound, which is silence.
            blocks.append(ctypes.string_at(data, size.value) if data.value else bytes(size.value))
            self._lib.pa_stream_drop(self._stream)
        return np.frombuffer(b"".join(blocks), dtype="<f4")

    def close(self) -> None:
        if self._stream is not None:
            self._lib.pa_stream_disconnect(self._stream)
            self._lib.pa_stream_unref(self._stream)
            self._stream = None

    def _ready(self) -> bool:
        state = self._lib.pa_stream_get_state(self._stream)
        if state in (_STREAM_FAILED, _STREAM_TERMINATED):
            raise DeviceLost("the device is gone")
        return state == _STREAM_READY


class _PulseSource:
    # Whether no data at all means the device is gone.
    must_deliver = True

    def __init__(self, device_name: str = "", connect: Callable[[], Connection] = Connection) -> None:
        self.device_name = device_name
        self._connect = connect
        self._connection: Any = None
        self._stream: Any = None
        self._opened_with = ""
        self._checked_at = self._last_data_at = 0.0

    def open(self) -> int:
        self.close()
        self._connection = self._connect()
        try:
            defaults, sources = self._connection.defaults(), self._connection.sources()
            source = self._chosen(sources) if self.device_name else None
            self._opened_with = "" if source else self._default(defaults)
            source = source or self._from_default(sources, self._opened_with)
            if source is None:
                raise DeviceLost("no such device")
            self._stream = self._connection.record(source.name)
        except BaseException:
            self.close()
            raise
        self._checked_at = self._last_data_at = time.monotonic()
        return TARGET_RATE

    def read(self) -> np.ndarray:
        if self._stream is None:
            raise DeviceLost("not open")
        samples = self._stream.read()
        now = time.monotonic()
        if len(samples):
            self._last_data_at = now
        if self._opened_with:
            latest = self._connection.latest_defaults
            if latest is not None and self._default(latest) != self._opened_with:
                raise DeviceLost("default device changed")
            sources = self._connection.latest_sources if self.device_name else None
            if sources and find_source(self._usable(sources), self.device_name):
                raise DeviceLost("the chosen device is back")
            if now - self._checked_at >= DEFAULT_CHECK_S:
                self._checked_at = now
                self._connection.ask_defaults()
                if self.device_name:
                    self._connection.ask_sources()
        # Last: a changed default device often stops delivering too, and is the better answer.
        if self.must_deliver and now - self._last_data_at >= MIC_STALL_S:
            raise DeviceLost("no data")
        return samples

    def close(self) -> None:
        stream, self._stream = self._stream, None
        connection, self._connection = self._connection, None
        try:
            if stream is not None:
                stream.close()
        finally:
            if connection is not None:
                connection.close()

    def _chosen(self, sources: list[Source]) -> Source | None:
        found = find_source(self._usable(sources), self.device_name)
        if found is None:
            log.warning("configured %s not found, using the default", type(self).__name__)
        return found

    def _usable(self, sources: list[Source]) -> list[Source]:
        raise NotImplementedError

    def _default(self, defaults: Defaults) -> str:
        raise NotImplementedError

    def _from_default(self, sources: list[Source], default: str) -> Source | None:
        raise NotImplementedError


class MicSource(_PulseSource):
    def _usable(self, sources: list[Source]) -> list[Source]:
        return [s for s in sources if s.monitor_of is None]

    def _default(self, defaults: Defaults) -> str:
        return defaults.source

    def _from_default(self, sources: list[Source], default: str) -> Source | None:
        # Without a microphone the server's default is an output's monitor: that is not a microphone.
        return next((s for s in self._usable(sources) if s.name == default), None)


class MonitorSource(_PulseSource):
    must_deliver = False

    def _usable(self, sources: list[Source]) -> list[Source]:
        return [s for s in sources if s.monitor_of is not None]

    def _default(self, defaults: Defaults) -> str:
        return defaults.sink

    def _from_default(self, sources: list[Source], default: str) -> Source | None:
        return next((s for s in self._usable(sources) if s.monitor_of == default), None)


def labels(sources: list[Source]) -> dict[str, Source]:
    """What the settings show for each device: its description, with the server's name where two devices
    have the same one."""
    seen = Counter(s.description for s in sources)
    return {s.description if seen[s.description] == 1 else f"{s.description} ({s.name})": s for s in sources}


def find_source(sources: list[Source], name: str) -> Source | None:
    """By its label in the settings, or by its description or the server's name; else part of those."""
    shown = labels(sources)
    if name in shown:
        return shown[name]
    for source in sources:
        if name in (source.description, source.name):
            return source
    wanted = name.casefold()
    return next((s for label, s in shown.items() if wanted in label.casefold()), None)


def open_sources(settings: Settings) -> tuple[MicSource, MonitorSource]:
    return MicSource(settings.mic_device), MonitorSource(settings.system_device)


def check_server() -> None:
    """DeviceLost when no sound server answers."""
    Connection().close()


def list_devices() -> DeviceList:
    connection = Connection()
    try:
        sources = connection.sources()
    finally:
        connection.close()
    return DeviceList(
        mic=list(labels([s for s in sources if s.monitor_of is None])),
        system=list(labels([s for s in sources if s.monitor_of is not None])),
    )

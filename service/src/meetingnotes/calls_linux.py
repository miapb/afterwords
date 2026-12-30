"""Who uses the microphone on Linux, from the sound server (PulseAudio, or PipeWire, which answers the same).

A stream's own name is never read: Firefox puts the title of the page in it.
"""
import ctypes
import os
from ctypes import POINTER, c_char_p, c_int, c_uint32, c_uint64, c_void_p
from typing import Any

from meetingnotes.calls import program_name
from meetingnotes.recorder import pulse
from meetingnotes.recorder.core import DeviceLost

_WATCH_RECORDING = 0x0008  # PA_SUBSCRIPTION_MASK_SOURCE_OUTPUT


class _SourceOutputInfo(ctypes.Structure):
    """The first fields of pa_source_output_info."""

    _fields_ = [
        ("index", c_uint32),
        ("_name", c_char_p),  # can hold the title of a page: never read
        ("owner_module", c_uint32),
        ("client", c_uint32),
        ("source", c_uint32),
        ("sample_spec", pulse._SampleSpec),
        ("channel_map", pulse._ChannelMap),
        ("buffer_usec", c_uint64),
        ("source_usec", c_uint64),
        ("resample_method", c_char_p),
        ("driver", c_char_p),
        ("proplist", c_void_p),
        ("corked", c_int),
    ]


class _SinkInputInfo(ctypes.Structure):
    """The first fields of pa_sink_input_info."""

    _fields_ = [
        ("index", c_uint32),
        ("_name", c_char_p),  # as above
        ("owner_module", c_uint32),
        ("client", c_uint32),
        ("sink", c_uint32),
        ("sample_spec", pulse._SampleSpec),
        ("channel_map", pulse._ChannelMap),
        ("volume", pulse._Volume),
        ("buffer_usec", c_uint64),
        ("sink_usec", c_uint64),
        ("resample_method", c_char_p),
        ("driver", c_char_p),
        ("mute", c_int),
        ("proplist", c_void_p),
        ("corked", c_int),
    ]


_OutputCallback = ctypes.CFUNCTYPE(None, c_void_p, POINTER(_SourceOutputInfo), c_int, c_void_p)
_InputCallback = ctypes.CFUNCTYPE(None, c_void_p, POINTER(_SinkInputInfo), c_int, c_void_p)
_EventCallback = ctypes.CFUNCTYPE(None, c_void_p, c_int, c_uint32, c_void_p)

_SIGNATURES: dict[str, tuple[Any, list[Any]]] = {
    "pa_context_get_source_output_info_list": (c_void_p, [c_void_p, _OutputCallback, c_void_p]),
    "pa_context_get_sink_input_info_list": (c_void_p, [c_void_p, _InputCallback, c_void_p]),
    "pa_context_set_subscribe_callback": (None, [c_void_p, _EventCallback, c_void_p]),
    "pa_context_subscribe": (c_void_p, [c_void_p, c_int, c_void_p, c_void_p]),
    "pa_proplist_gets": (c_char_p, [c_void_p, c_char_p]),
}


class LinuxLook(pulse.Connection):
    """Asks for the list again only when the server says that something changed."""

    def __init__(self) -> None:
        lib = pulse.library()
        for name, (result, arguments) in _SIGNATURES.items():
            function = getattr(lib, name)
            function.restype, function.argtypes = result, arguments
        self._found: list[tuple[int, str]] = []
        self._complete = self._failed = False
        self._changed = True
        self._on_microphone: set[str] = set()
        # Kept as long as the connection: libpulse calls them later.
        self._on_output = _OutputCallback(self._output_info)
        self._on_input = _InputCallback(self._input_info)
        self._on_event = _EventCallback(self._event)
        super().__init__()
        try:
            self._lib.pa_context_set_subscribe_callback(self._context, self._on_event, None)
            self._start(self._lib.pa_context_subscribe(self._context, _WATCH_RECORDING, None, None))
        except BaseException:
            self.close()
            raise

    def on_microphone(self) -> set[str]:
        self.pump()
        if self._changed:
            # Before asking: what changes while the answer is on its way is asked about at the next look.
            self._changed = False
            try:
                computer_sound = {s.index for s in self.sources() if s.monitor_of is not None}
                streams = self._ask("source_output", self._on_output)
            except BaseException:
                self._changed = True
                raise
            self._on_microphone = {name for source, name in streams if source not in computer_sound}
        return self._on_microphone

    def playing(self) -> set[str]:
        return {name for _, name in self._ask("sink_input", self._on_input)}

    def _ask(self, kind: str, callback: Any) -> list[tuple[int, str]]:
        self._found, self._complete, self._failed = [], False, False
        ask = getattr(self._lib, f"pa_context_get_{kind}_info_list")
        self._start(ask(self._context, callback, None))
        self.wait(lambda: self._complete)
        if self._failed:
            raise DeviceLost("the sound server did not say who uses it")
        return self._found

    def _output_info(self, _context: int, info: Any, end: int, _data: Any) -> None:
        self._add(info, end, "source")

    def _input_info(self, _context: int, info: Any, end: int, _data: Any) -> None:
        self._add(info, end, "sink")

    def _add(self, info: Any, end: int, device: str) -> None:
        if end or not info:
            # Below zero it could not answer.
            self._complete, self._failed = True, end < 0
            return
        stream = info.contents
        # Without a client it is a part of the sound server, such as echo removal.
        if stream.corked or stream.client == pulse._UNSET:
            return
        if self._property(stream, b"application.process.id") == str(os.getpid()):
            return
        file_name = self._property(stream, b"application.process.binary")
        name = program_name(file_name or self._property(stream, b"application.name"))
        if name is not None:
            self._found.append((getattr(stream, device), name))

    def _property(self, stream: Any, key: bytes) -> str:
        return pulse._text(self._lib.pa_proplist_gets(stream.proplist, key))

    def _event(self, _context: int, _event: int, _index: int, _data: Any) -> None:
        self._changed = True

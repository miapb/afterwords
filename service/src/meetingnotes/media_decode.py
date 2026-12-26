"""The sound of an M4A or MP4 file, decoded by what the system has, so the app ships no AAC codec.

Windows has its own decoder (Media Foundation), used here through ctypes. Linux uses the ffmpeg
command when it is installed. Neither writes anything or reaches the network.
"""

import contextlib
import ctypes
import logging
import os
import shutil
import subprocess
import sys
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np

from meetingnotes import wincom
from meetingnotes.core import mp4

log = logging.getLogger(__name__)

SUFFIXES = (".m4a", ".mp4")
_BLOCK_S = 10
# How much sound may be missing before a file counts as damaged. Less for a very short file.
_LEEWAY_S, _LEEWAY = 2.0, 0.1
# What ffmpeg is asked for: the rate of the app's own tracks, so nothing resamples it again.
_FFMPEG_RATE = 16_000
_DAMAGED = "Part of the file is damaged. Copy it to this PC again, or convert it to MP3 first."


class MediaDecodeError(Exception):
    """The file cannot be decoded; the message is a plain sentence without the path."""


def blocks(path: Path) -> Iterator[tuple[np.ndarray, int]]:
    """The file's first sound track as float32 blocks of (frames, channels) with their sample rate.
    MediaDecodeError when it has none, is damaged, or the system has no decoder."""
    # Before a decoder sees the file: decoders guess what it is, and a playlist names other files.
    expected = length_s(path)
    decoded = 0.0
    decode = _windows_blocks if sys.platform == "win32" else _ffmpeg_blocks
    with contextlib.closing(decode(path)) as found:
        for block, rate in found:
            decoded += len(block) / rate
            yield block, rate
    # Decoders leave out what they cannot read and don't say so.
    if expected - decoded > 0.2 + min(_LEEWAY_S, expected * _LEEWAY):
        log.warning("only %.0f of %.0f s of a file could be decoded", decoded, expected)
        raise MediaDecodeError(_DAMAGED)


def length_s(path: Path) -> float:
    """Seconds of sound in the first sound track by the file's own index, 0 when that does not say.
    MediaDecodeError when the file is something else, has no sound or is cut off."""
    try:
        with path.open("rb") as file:
            return mp4.sound_length_s(file, os.fstat(file.fileno()).st_size)
    except mp4.Mp4Error as exc:
        raise MediaDecodeError(str(exc)) from None
    except OSError:
        raise MediaDecodeError("The file could not be read as audio.") from None


# --- Linux: ffmpeg ---


def _ffmpeg_blocks(path: Path) -> Iterator[tuple[np.ndarray, int]]:
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise MediaDecodeError(
            "M4A and MP4 files need the program ffmpeg. Install the ffmpeg package, "
            "or convert the file to MP3 or WAV first."
        )
    command = [ffmpeg, "-nostdin", "-v", "quiet"]
    # The format is fixed: guessing it would let a renamed playlist open other files.
    command += ["-protocol_whitelist", "file", "-f", "mp4", "-i", f"file:{path}"]
    # Whole numbers, not floats: only then does ffmpeg mix stereo to mono without making it louder.
    command += ["-map", "0:a:0", "-ac", "1", "-ar", str(_FFMPEG_RATE), "-f", "s16le", "pipe:1"]
    size = _BLOCK_S * _FFMPEG_RATE * 2
    any_sound = False
    quiet = subprocess.DEVNULL  # its messages can name the file
    proc = subprocess.Popen(command, stdin=quiet, stdout=subprocess.PIPE, stderr=quiet)
    try:
        while data := proc.stdout.read(size):
            any_sound = True
            yield _samples(data, 1, 16), _FFMPEG_RATE
        code = proc.wait()
    finally:
        proc.stdout.close()
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    if code:
        log.warning("ffmpeg could not decode a file: exit code %d", code)
        raise _failure(any_sound)


def _failure(any_sound: bool) -> MediaDecodeError:
    if any_sound:
        return MediaDecodeError(_DAMAGED)
    return MediaDecodeError("The file could not be read as audio.")


# --- Windows: Media Foundation's source reader ---

_MF_VERSION = 0x00020070
_MFSTARTUP_LITE = 1  # no network sources
_ALL_STREAMS, _FIRST_AUDIO = 0xFFFFFFFE, 0xFFFFFFFD
_FLAG_ERROR, _FLAG_END, _FLAG_TYPE_CHANGED = 0x01, 0x02, 0x20

# Places in the COM tables, from mfobjects.h and mfreadwrite.h.
_ATTRIBUTES_GET_UINT32, _ATTRIBUTES_SET_GUID = 7, 24
_READER_SELECT, _READER_GET_TYPE, _READER_SET_TYPE, _READER_READ = 4, 6, 7, 9
_SAMPLE_CONTIGUOUS = 41
_BUFFER_LOCK, _BUFFER_UNLOCK = 3, 4

_PVOID = ctypes.POINTER(ctypes.c_void_p)
_PDWORD = ctypes.POINTER(ctypes.c_uint32)
_PGUID = ctypes.c_char_p


def _guid(text: str) -> bytes:
    return uuid.UUID(text).bytes_le


_MT_MAJOR_TYPE = _guid("48eba18e-f8c9-4687-bf11-0a74c9f96a8f")
_MT_SUBTYPE = _guid("f7e34c9a-42e8-4714-b74b-cb29d72c35e5")
_MT_CHANNELS = _guid("37e48bf5-645e-4c5b-89de-ada9e29b696a")
_MT_RATE = _guid("5faeeae7-0290-4c31-9e8a-c534f68d9dba")
_MT_BITS = _guid("f2deb57f-40fa-4764-aa33-ed4f2d1ff669")
_AUDIO = _guid("73647561-0000-0010-8000-00aa00389b71")
_PCM = _guid("00000001-0000-0010-8000-00aa00389b71")


def _windows_blocks(path: Path) -> Iterator[tuple[np.ndarray, int]]:
    any_sound = False
    try:
        with _media_foundation() as (mfplat, mfreadwrite), contextlib.ExitStack() as held:
            reader = _new(held, mfreadwrite.MFCreateSourceReaderFromURL, ctypes.c_wchar_p(str(path)), None)
            wincom.call(reader, _READER_SELECT, (ctypes.c_uint32, ctypes.c_int), _ALL_STREAMS, 0)
            wincom.call(reader, _READER_SELECT, (ctypes.c_uint32, ctypes.c_int), _FIRST_AUDIO, 1)
            wanted = _new(held, mfplat.MFCreateMediaType)
            wincom.call(wanted, _ATTRIBUTES_SET_GUID, (_PGUID, _PGUID), _MT_MAJOR_TYPE, _AUDIO)
            wincom.call(wanted, _ATTRIBUTES_SET_GUID, (_PGUID, _PGUID), _MT_SUBTYPE, _PCM)
            set_type = (ctypes.c_uint32, ctypes.c_void_p, ctypes.c_void_p)
            wincom.call(reader, _READER_SET_TYPE, set_type, _FIRST_AUDIO, None, wanted)
            for block, rate in _read(reader):
                any_sound = True
                yield block, rate
    except OSError as exc:
        code = (getattr(exc, "winerror", None) or 0) & 0xFFFFFFFF
        log.warning("Media Foundation could not decode a file: %#010x", code)
        raise _failure(any_sound) from None


@contextlib.contextmanager
def _media_foundation() -> Iterator[tuple[Any, Any]]:
    """Media Foundation's two libraries, started for this thread's work and shut down after it."""
    try:
        mfplat, mfreadwrite = ctypes.WinDLL("mfplat"), ctypes.WinDLL("mfreadwrite")
    except OSError:
        raise MediaDecodeError(
            "This Windows has no decoder for M4A and MP4 files. Install the Media Feature Pack from "
            "Windows' optional features, or convert the file to MP3 or WAV first."
        ) from None
    for function in (mfplat.MFStartup, mfplat.MFCreateMediaType, mfreadwrite.MFCreateSourceReaderFromURL):
        function.restype = ctypes.HRESULT
    ole32 = ctypes.WinDLL("ole32")
    ole32.CoInitializeEx.restype = ctypes.c_long
    # Fails harmlessly when the thread already has another kind of apartment; then it is not ours to end.
    ours = ole32.CoInitializeEx(None, 0) >= 0
    try:
        mfplat.MFStartup(_MF_VERSION, _MFSTARTUP_LITE)
        try:
            yield mfplat, mfreadwrite
        finally:
            mfplat.MFShutdown()
    finally:
        if ours:
            ole32.CoUninitialize()


def _read(reader: ctypes.c_void_p) -> Iterator[tuple[np.ndarray, int]]:
    """The decoded samples, gathered into blocks: the decoder gives about 20 ms at a time."""
    rate, channels, bits = _pcm_type(reader)
    gathered = bytearray()
    read_types = (ctypes.c_uint32, ctypes.c_uint32, _PDWORD, _PDWORD, ctypes.POINTER(ctypes.c_int64), _PVOID)
    while True:
        flags, time = ctypes.c_uint32(), ctypes.c_int64()
        sample = ctypes.c_void_p()
        found = (ctypes.byref(flags), ctypes.byref(time), ctypes.byref(sample))
        wincom.call(reader, _READER_READ, read_types, _FIRST_AUDIO, 0, None, *found)
        with contextlib.ExitStack() as held:
            if sample:
                held.callback(wincom.release, sample)
            if flags.value & _FLAG_ERROR:
                raise OSError("the reader stopped")
            if flags.value & _FLAG_TYPE_CHANGED:
                # HE-AAC can turn out to have twice the rate its header says.
                if gathered:
                    yield _samples(gathered, channels, bits), rate
                    gathered.clear()
                rate, channels, bits = _pcm_type(reader)
            if sample:
                gathered += _sample_bytes(sample)
        ended = flags.value & _FLAG_END
        if gathered and (ended or len(gathered) >= _BLOCK_S * rate * channels * bits // 8):
            yield _samples(gathered, channels, bits), rate
            gathered.clear()
        if ended:
            return


def _pcm_type(reader: ctypes.c_void_p) -> tuple[int, int, int]:
    """(rate, channels, bits) of what the reader gives now."""
    with contextlib.ExitStack() as held:
        current = ctypes.c_void_p()
        wincom.call(reader, _READER_GET_TYPE, (ctypes.c_uint32, _PVOID), _FIRST_AUDIO, ctypes.byref(current))
        held.callback(wincom.release, current)
        values = []
        for key in (_MT_RATE, _MT_CHANNELS, _MT_BITS):
            value = ctypes.c_uint32()
            wincom.call(current, _ATTRIBUTES_GET_UINT32, (_PGUID, _PDWORD), key, ctypes.byref(value))
            values.append(value.value)
    rate, channels, bits = values
    if not rate or not channels or bits not in (16, 24, 32):
        raise OSError("not a sample format this reads")
    return rate, channels, bits


def _sample_bytes(sample: ctypes.c_void_p) -> bytes:
    with contextlib.ExitStack() as held:
        buffer = ctypes.c_void_p()
        wincom.call(sample, _SAMPLE_CONTIGUOUS, (_PVOID,), ctypes.byref(buffer))
        held.callback(wincom.release, buffer)
        data, length = ctypes.c_void_p(), ctypes.c_uint32()
        wincom.call(
            buffer, _BUFFER_LOCK, (_PVOID, _PDWORD, _PDWORD), ctypes.byref(data), None, ctypes.byref(length)
        )
        held.callback(wincom.call, buffer, _BUFFER_UNLOCK, ())
        return ctypes.string_at(data, length.value)


def _samples(data: bytes | bytearray, channels: int, bits: int) -> np.ndarray:
    """Whole-number PCM as float32 from -1 to 1, one row a frame."""
    width = bits // 8
    whole = bytes(data[: len(data) // (width * channels) * width * channels])
    if width == 3:
        # Three bytes a sample have no type of their own: put them on top in four.
        wide = np.zeros((len(whole) // 3, 4), dtype=np.uint8)
        wide[:, 1:] = np.frombuffer(whole, dtype=np.uint8).reshape(-1, 3)
        whole, width = wide.tobytes(), 4
    values = np.frombuffer(whole, dtype="<i2" if width == 2 else "<i4")
    return (values / float(1 << (8 * width - 1))).astype(np.float32).reshape(-1, channels)


def _new(held: contextlib.ExitStack, create: Any, *args: Any) -> ctypes.c_void_p:
    made = ctypes.c_void_p()
    create(*args, ctypes.byref(made))
    held.callback(wincom.release, made)
    return made

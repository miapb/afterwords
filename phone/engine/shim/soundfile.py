"""The part of `soundfile` that the service uses, for phones: libsndfile has no phone packages there.
WAV only, 16-bit or 32-bit float. Other kinds of files are for the phone's own decoder."""

import io
import os
import struct
from pathlib import Path
from typing import NamedTuple

import numpy as np

_PCM, _FLOAT, _EXTENSIBLE = 1, 3, 0xFFFE


class LibsndfileError(RuntimeError):
    pass


SoundFileError = LibsndfileError


class _Info(NamedTuple):
    samplerate: int
    channels: int
    frames: int
    subtype: str
    format: str = "WAV"

    @property
    def duration(self) -> float:
        return self.frames / self.samplerate


def _header(rate: int, channels: int, subtype: str, size: int) -> bytes:
    code, width = (_PCM, 2) if subtype == "PCM_16" else (_FLOAT, 4)
    form = struct.pack(
        "<IHHIIHH", 16, code, channels, rate, rate * channels * width, channels * width, width * 8
    )
    return b"RIFF" + struct.pack("<I", 36 + size) + b"WAVEfmt " + form + b"data" + struct.pack("<I", size)


class SoundFile:
    def __init__(self, file, mode="r", samplerate=None, channels=None, subtype=None, format=None):
        if format not in (None, "WAV"):
            raise ValueError("only WAV here")
        self.mode = mode
        self._own = isinstance(file, str | os.PathLike)
        if mode == "w":
            self.samplerate, self.channels = int(samplerate), int(channels)
            self.subtype = subtype or "PCM_16"
            if self.subtype not in ("PCM_16", "FLOAT"):
                raise ValueError("only PCM_16 and FLOAT here")
            self.frames, self._at, self._start = 0, 0, 44
            # Not held back: what is recorded must be in the file when the app is ended.
            self._file = open(file, "w+b", buffering=0) if self._own else file
            self._file.write(_header(self.samplerate, self.channels, self.subtype, 0))
        else:
            try:
                self._file = open(file, "r+b" if mode == "r+" else "rb") if self._own else file
            except OSError as exc:
                raise LibsndfileError(f"Error opening {str(file)!r}: System error.") from exc
            try:
                self._read_header()
            except (struct.error, ValueError) as exc:
                self.close()
                raise LibsndfileError("Error opening: Format not recognised.") from exc
        self._type = np.dtype("<i2" if self.subtype == "PCM_16" else "<f4")
        self._width = self._type.itemsize * self.channels
        self.closed = False

    def _read_header(self) -> None:
        f = self._file
        end = f.seek(0, io.SEEK_END)
        f.seek(0)
        riff, _, wave = struct.unpack("<4sI4s", f.read(12))
        if riff != b"RIFF" or wave != b"WAVE":
            raise ValueError
        form = None
        while True:
            name, size = struct.unpack("<4sI", f.read(8))
            here = f.tell()
            if name == b"fmt ":
                form = f.read(size)
            elif name == b"data":
                break
            f.seek(here + size + size % 2)
        if form is None:
            raise ValueError
        code, self.channels, self.samplerate, _, block, bits = struct.unpack("<HHIIHH", form[:16])
        if code == _EXTENSIBLE:
            code = struct.unpack("<H", form[24:26])[0]
        self.subtype = {(_PCM, 16): "PCM_16", (_FLOAT, 32): "FLOAT"}.get((code, bits), "")
        if not self.subtype or not block or not self.samplerate:
            raise ValueError
        self._start, self._at = here, 0
        # A recording that was cut off has no size in its header, or a wrong one.
        self.frames = min(size, end - here) // block

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def tell(self) -> int:
        return self._at

    def seek(self, frames: int, whence: int = os.SEEK_SET) -> int:
        self._at = frames + {os.SEEK_SET: 0, os.SEEK_CUR: self._at, os.SEEK_END: self.frames}[whence]
        return self._at

    def read(self, frames=-1, dtype="float64", always_2d=False):
        left = max(0, self.frames - self._at)
        count = left if frames < 0 else min(frames, left)
        self._file.seek(self._start + self._at * self._width)
        raw = np.frombuffer(self._file.read(count * self._width), self._type)
        self._at += count
        if self.subtype == "PCM_16" and dtype != "int16":
            out = raw.astype(dtype) / (1 << 15)
        elif self.subtype == "FLOAT" and dtype == "int16":
            out = np.clip(np.rint(raw * 32767), -32768, 32767).astype("int16")
        else:
            out = raw.astype(dtype)
        return out.reshape(-1, self.channels) if always_2d or self.channels > 1 else out

    def write(self, data) -> None:
        data = np.asarray(data)
        if self.subtype == "PCM_16" and data.dtype.kind == "f":
            data = np.clip(np.rint(data * 32767), -32768, 32767)
        raw = data.astype(self._type)
        self._file.seek(self._start + self._at * self._width)
        self._file.write(raw.tobytes())
        self._at += raw.size // self.channels
        self.frames = max(self.frames, self._at)

    def flush(self) -> None:
        if self.mode != "r":
            self._file.seek(0)
            if self.mode == "w":
                size = self.frames * self._width
                self._file.write(_header(self.samplerate, self.channels, self.subtype, size))
        self._file.flush()

    def close(self) -> None:
        if getattr(self, "closed", False):
            return
        self.closed = True
        if self.mode == "w":
            self.closed = False
            self.flush()
            self.closed = True
        if self._own:
            self._file.close()


def info(file) -> _Info:
    with SoundFile(file) as f:
        return _Info(f.samplerate, f.channels, f.frames, f.subtype)


def read(file, frames=-1, start=0, stop=None, dtype="float64", always_2d=False):
    with SoundFile(file) as f:
        f.seek(start)
        return f.read(frames if stop is None else stop - start, dtype, always_2d), f.samplerate


def write(file, data, samplerate, subtype=None, format=None) -> None:
    data = np.asarray(data)
    if format is None and isinstance(file, str | os.PathLike) and Path(file).suffix.lower() != ".wav":
        raise ValueError("only WAV here")
    with SoundFile(file, "w", samplerate, data.shape[1] if data.ndim > 1 else 1, subtype, format) as f:
        f.write(data)

"""Records your microphone in two ways at the same time, to see what Windows does to the sound. Needs only Python.

    python mic_compare.py            records for 60 seconds
    python mic_compare.py 120        records for 120 seconds

First it shows which changes Windows makes to the microphone's sound, such as noise removal. Then it records two
files beside this script:

    microphone-normal.wav       the sound that AfterWords gets now
    microphone-untouched.wav    the sound before Windows changes it, if the microphone allows that

Nothing is sent anywhere. Delete the files when you are done.
"""
import array
import ctypes
import math
import sys
import time
import uuid
import wave
from ctypes import POINTER, byref, c_int, c_uint32, c_uint64, c_void_p
from pathlib import Path

ole32 = ctypes.OleDLL("ole32")
MICROPHONES, MULTIMEDIA, CLSCTX_ALL, SHARED, RAW, SILENT = 1, 1, 23, 0, 1, 2
EFFECTS = {
    0x6F64ADBE: "echo removal", 0x6F64ADBF: "noise removal", 0x6F64ADC0: "automatic level",
    0x6F64ADC1: "beamforming (listens in one direction)", 0x6F64ADC2: "removes steady tones", 0x6F64ADC3: "equalizer",
    0x6F64ADCE: "evens out loud and quiet", 0x6F64ADCF: "beamforming for a distance",
    0x6F64ADD0: "deep noise removal (Voice focus)",
}  # fmt: skip


def guid(text):
    return (ctypes.c_ubyte * 16).from_buffer_copy(uuid.UUID(text).bytes_le)


ENUMERATOR, I_ENUMERATOR = guid("BCDE0395-E52F-467C-8E3D-C4579291692E"), guid("A95664D2-9614-4F35-A746-DE8DB63617E6")
I_CLIENT, I_CAPTURE = guid("726778CD-F60A-4EDA-82DE-E47610CD78AA"), guid("C8ADBD64-E71E-48A0-A4DE-185C395CD317")
I_EFFECTS = guid("4460B3AE-4B44-4527-8676-7548A8ACD260")


class Properties(ctypes.Structure):
    _fields_ = [("size", c_uint32), ("offload", c_int), ("category", c_int), ("options", c_int)]


class Format(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("tag", ctypes.c_uint16), ("channels", ctypes.c_uint16), ("rate", c_uint32), ("bytes", c_uint32),
                ("block", ctypes.c_uint16), ("bits", ctypes.c_uint16), ("extra", ctypes.c_uint16)]  # fmt: skip


class Effect(ctypes.Structure):
    _fields_ = [("id", ctypes.c_ubyte * 16), ("can_change", c_int), ("state", c_int)]


def call(obj, index, types, *args):
    table = ctypes.cast(obj, POINTER(POINTER(c_void_p)))[0]
    return ctypes.WINFUNCTYPE(ctypes.HRESULT, c_void_p, *types)(table[index])(obj, *args)


def microphone():
    listing, device = c_void_p(), c_void_p()
    ole32.CoCreateInstance(ENUMERATOR, None, CLSCTX_ALL, I_ENUMERATOR, byref(listing))
    call(listing, 4, [c_int, c_int, POINTER(c_void_p)], MICROPHONES, MULTIMEDIA, byref(device))
    return device


class Recording:
    def __init__(self, device, raw):
        self.client, self.capture, self.levels = c_void_p(), c_void_p(), []
        call(device, 3, [c_void_p, c_uint32, c_void_p, POINTER(c_void_p)], I_CLIENT, CLSCTX_ALL, None, byref(self.client))
        if raw:
            wish = Properties(ctypes.sizeof(Properties), 0, 0, RAW)
            call(self.client, 16, [c_void_p], byref(wish))
        shape = c_void_p()
        call(self.client, 8, [POINTER(c_void_p)], byref(shape))
        self.format = Format.from_address(shape.value)
        if self.format.bits != 32:
            raise OSError(f"the microphone gives {self.format.bits} bits, this script knows 32")
        second = 10_000_000
        call(self.client, 3, [c_int, c_uint32, ctypes.c_int64, ctypes.c_int64, c_void_p, c_void_p],
             SHARED, 0, second, 0, shape, None)  # fmt: skip
        call(self.client, 14, [c_void_p, POINTER(c_void_p)], I_CAPTURE, byref(self.capture))

    def effects(self):
        manager, found, count = c_void_p(), POINTER(Effect)(), c_uint32()
        try:
            call(self.client, 14, [c_void_p, POINTER(c_void_p)], I_EFFECTS, byref(manager))
            call(manager, 5, [c_void_p, c_void_p], byref(found), byref(count))
        except OSError:
            return None
        return [(int.from_bytes(bytes(e.id)[:4], "little"), e.state, e.can_change) for e in found[: count.value]]

    def start(self, path):
        self.file = wave.open(str(path), "wb")
        self.file.setnchannels(1)
        self.file.setsampwidth(2)
        self.file.setframerate(self.format.rate)
        call(self.client, 10, [])

    def read(self):
        waiting = c_uint32()
        while call(self.capture, 5, [POINTER(c_uint32)], byref(waiting)) == 0 and waiting.value:
            data, frames, flags = c_void_p(), c_uint32(), c_uint32()
            call(self.capture, 3, [c_void_p, c_void_p, c_void_p, POINTER(c_uint64), POINTER(c_uint64)],
                 byref(data), byref(frames), byref(flags), None, None)  # fmt: skip
            channels = self.format.channels
            if flags.value & SILENT:
                samples = array.array("f", bytes(4 * frames.value))
            else:
                samples = array.array("f", ctypes.string_at(data.value, frames.value * self.format.block))[::channels]
            call(self.capture, 4, [c_uint32], frames.value)
            self.file.writeframes(array.array("h", [int(max(-1.0, min(1.0, s)) * 32767) for s in samples]).tobytes())
            if samples:
                self.levels.append(sum(s * s for s in samples) / len(samples))

    def stop(self):
        call(self.client, 11, [])
        self.file.close()


def shown(effects):
    if effects is None:
        return "Windows does not tell"
    names = [f"{EFFECTS.get(kind, hex(kind))}: {'on' if on else 'off'}{', a program can change it' if can else ''}"
             for kind, on, can in effects]  # fmt: skip
    return "; ".join(names) or "none"


def loudness(levels):
    parts = sorted(10 * math.log10(level + 1e-10) for level in levels)
    quiet, loud = parts[len(parts) // 20], parts[len(parts) * 19 // 20]
    silent = 100 * sum(p < -70 for p in parts) // len(parts)
    return f"quietest {quiet:.0f} dB, loudest {loud:.0f} dB, nearly pure silence {silent} % of the time"


def main():
    seconds = float(sys.argv[1]) if len(sys.argv) > 1 else 60
    ole32.CoInitializeEx(None, 0)
    device, folder, going = microphone(), Path(__file__).resolve().parent, []
    for name, raw in (("normal", False), ("untouched", True)):
        try:
            recording = Recording(device, raw)
        except OSError as error:
            print(f"{name}: not possible on this microphone ({error})")
            continue
        print(f"{name}: {recording.format.rate} Hz, changes by Windows: {shown(recording.effects())}")
        going.append((name, recording))
    for name, recording in going:
        recording.start(folder / f"microphone-{name}.wav")
    print(f"Recording for {seconds:.0f} seconds. Talk now, Ctrl+C stops.", flush=True)
    until = time.monotonic() + seconds
    try:
        while time.monotonic() < until:
            time.sleep(0.05)
            for _, recording in going:
                recording.read()
    except KeyboardInterrupt:
        pass
    for name, recording in going:
        recording.stop()
        if recording.levels:
            print(f"{name}: {loudness(recording.levels)}")
    print(f"The files are in {folder}")


if __name__ == "__main__":
    main()

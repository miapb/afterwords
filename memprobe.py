"""How much memory a part of the live text takes when it runs again and again: memprobe.py <mode> <minutes> <flac>"""
import sys, time, ctypes, json
from pathlib import Path
import numpy as np, soundfile as sf
mode, minutes, file = sys.argv[1], float(sys.argv[2]), sys.argv[3]
def used():
    if sys.platform != "win32":
        s = dict(l.split(":", 1) for l in open("/proc/self/status") if ":" in l)
        return int(s["VmData"].split()[0]) / 1024, int(s["VmRSS"].split()[0]) / 1024
    class P(ctypes.Structure):
        _fields_ = [("cb", ctypes.c_uint32), ("faults", ctypes.c_uint32)] + [(n, ctypes.c_size_t) for n in ("peakws", "ws", "a", "b", "c", "d", "commit", "peak", "private")]
    p = P(); p.cb = ctypes.sizeof(p); k = ctypes.WinDLL("kernel32"); k.GetCurrentProcess.restype = ctypes.c_void_p
    k.K32GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32]
    k.K32GetProcessMemoryInfo(k.GetCurrentProcess(), ctypes.byref(p), p.cb); return p.private / 1048576, p.ws / 1048576
from meetingnotes.config import Settings
from meetingnotes.transcribe_openvino import OpenVinoTranscriber
from meetingnotes.silero import speech_probabilities
from meetingnotes import transcribe_openvino as T, silero
mode, _, again = mode.partition("-re"); mode, _, cap = mode.partition("-cap")
if cap:
    make = T._default_pipeline_factory
    def factory(path, device, properties): return make(path, device, {**properties, "CPU_RUNTIME_CACHE_CAPACITY": cap})
else: factory = None
x, r = sf.read(file, dtype="float32", always_2d=True); x = x[:, 0]
n = np.arange(-60, 61); taps = np.sinc(n / 3 * .95) * np.hamming(121); x = np.convolve(x[: 48000 * 1500], taps / taps.sum(), "same")[::3].astype(np.float32); assert r == 48000
t = OpenVinoTranscriber(Settings(openvino_device="CPU"), cache_dir=Path("cache"), pipeline_factory=factory)
rng = np.random.default_rng(1); at = 0; passes = 0; began = time.time(); last = 0
kw = {"task": "transcribe", "return_timestamps": True, "language": "<|no|>"}
print("start", *[round(v) for v in used()], flush=True)
while time.time() - began < minutes * 60:
    a = at % (len(x) - 16000 * 40)
    if mode == "live":
        piece = t.transcribe_next(x[a : a + 16000 * int(rng.integers(3, 40))], "system", language="no", heard=0.0)
        at += 16000 * 7
    elif mode == "silero":
        speech_probabilities(x[a : a + int(rng.integers(16000 * 3, 16000 * 40))]); at += 16000 * 7
    elif mode in ("words", "nowords", "samelength"):
        s = 16000 * (12 if mode == "samelength" else int(rng.integers(3, 29))); s += 0 if mode == "samelength" else int(rng.integers(0, 50)) * 320
        t._pipeline().generate(x[a : a + s], **kw, **({} if mode == "nowords" else {"word_timestamps": True})); at += 16000 * 7
    passes += 1
    if again and passes % int(again) == 0:
        import gc; t._pipe = None; gc.collect(); print('let go', round(used()[0]), flush=True); t0 = time.time(); t._pipeline(); print('loaded again in', round(time.time() - t0, 1), 's', round(used()[0]), flush=True)
    if time.time() - last > 30:
        last = time.time(); print(f"{(last - began) / 60:.1f} min {passes} passes, private {used()[0]:.0f} MB, resident {used()[1]:.0f} MB", flush=True)
print("end", passes, *[round(v) for v in used()], flush=True)

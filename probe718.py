"""How much memory the worker has while a model on this PC writes: probe718.py <flac>"""
import json, logging, os, sys, tempfile, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import psutil
data = Path(tempfile.mkdtemp()); os.environ["MEETINGNOTES_DATA_DIR"] = str(data)
logging.basicConfig(level=20, format="%(asctime)s %(name)s %(message)s")
seen = []
def workers():
    out = []
    for p in psutil.process_iter(["cmdline", "pid"]):
        c = p.info["cmdline"] or []
        if "meetingnotes.cli" in c and "worker" in c:
            try: m = p.memory_info(); out.append((p.pid, round(getattr(m, "private", m.rss) / 1e6), round(m.rss / 1e6)))
            except psutil.Error: pass
    return out
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self): self.reply({"models": [{"name": "m", "model": "m", "size": 9, "details": {}}], "version": "0.40.25"})
    def do_POST(self):
        self.rfile.read(int(self.headers["content-length"]))
        seen.append((time.time(), workers())); print("SUMMARY ASKED, workers (pid, private MB, resident MB):", seen[-1][1], flush=True)
        self.reply({"model": "m", "message": {"role": "assistant", "content": "## Summary\n\n- We move in May."}, "done": True, "done_reason": "stop"})
    def reply(self, d):
        b = json.dumps(d).encode() + b"\n"; self.send_response(200); self.send_header("content-type", "application/json"); self.send_header("content-length", str(len(b))); self.end_headers(); self.wfile.write(b)
srv = ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
(data / "settings.json").write_text(json.dumps({"ollama_url": f"http://127.0.0.1:{srv.server_port}", "ollama_model": "m", "default_engine": "ollama", "openvino_device": "CPU"}))
from meetingnotes import cli, store
from meetingnotes.db.connection import connect
from meetingnotes.worker_process import WorkerProcess
import numpy as np, soundfile as sf
x, r = sf.read(sys.argv[1], dtype="float32"); n = np.arange(-60, 61); taps = np.sinc(n / 3 * .95) * np.hamming(121); x = np.convolve(x, taps / taps.sum(), "same")[::3]; assert r == 48000
wav = data / "talk.wav"; sf.write(wav, x, 16000, subtype="PCM_16")
print("import", cli.main(["import", str(wav), "--no-process", "--engine", "ollama"]), flush=True)
db = next(data.glob("*.db"), None) or next(data.glob("*.sqlite*"))
w = WorkerProcess(data); began = time.time(); w.start(); peak = 0; last = 0; steps = {}
while True:
    c = connect(db); j = c.execute("select state, step, error, attempts from jobs").fetchone(); c.close()
    steps.setdefault(j[1], time.time())
    now = workers(); peak = max([peak, *[m[1] for m in now]])
    if time.time() - last > 60: last = time.time(); print(f"{time.time()-began:.0f} s", tuple(j), now, flush=True)
    if j[0] in ("done", "failed"): break
    time.sleep(0.2)
print("END", tuple(j), "peak private", peak, "MB; from the summary step to the question", round(seen[0][0] - steps["summarize"], 1) if seen else None, "s", flush=True)
w.stop()
if len(sys.argv) > 2:
    from meetingnotes.config import Settings
    from meetingnotes.transcribe_openvino import OpenVinoTranscriber
    for n in range(3):
        t = OpenVinoTranscriber(Settings(openvino_device="CPU"), cache_dir=data / "c"); a = time.time(); t._pipeline(); print("model loaded in", round(time.time() - a, 2), "s", flush=True)

"""A whole meeting for somebody whose Windows name has letters outside ASCII. Invented speech."""
import json, os, pathlib, subprocess, sys, threading, time, urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
NAME = ["Bj\u00f8rn \u00c5s", "\u0141ukasz \u017bak", "\u738b\u4f1f"][int(sys.argv[1])]
REPO = pathlib.Path(__file__).parent; HOME = pathlib.Path("C:/Users") / NAME
print(ascii(NAME))
for sub in ("AppData/Local/Temp", "AppData/Roaming", "Documents"): (HOME / sub).mkdir(parents=True, exist_ok=True)
env = {**os.environ, "UV_PROJECT_ENVIRONMENT": str(HOME / "AppData/Local/AfterWords/runtime")}
subprocess.run(["uv", "sync", "-q", "--frozen", "--extra", "audio", "--extra", "openvino", "--extra", "claude-api", "--extra", "secrets"], cwd=REPO / "service", env=env, check=True)
PY = HOME / "AppData/Local/AfterWords/runtime/Scripts/python.exe"
D = HOME / "AppData/Local/MeetingNotes"; D.mkdir(parents=True)
class H(BaseHTTPRequestHandler):
    def log_message(s, *a): pass
    def do_GET(s): s.out({"data": [{"id": "invented"}]})
    def do_POST(s):
        s.rfile.read(int(s.headers["content-length"]))
        s.out({"id": "i", "object": "chat.completion", "model": "invented", "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "## Summary\nBakery \u00e6\u00f8\u00e5.\n\n## Action items\n- Call - me - 2027-01-04\n"}}], "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}})
    def out(s, o):
        b = json.dumps(o).encode(); s.send_response(200); s.send_header("content-type", "application/json"); s.send_header("content-length", str(len(b))); s.end_headers(); s.wfile.write(b)
srv = ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
json.dump({"ollama_url": "http://127.0.0.1:9", "logseq_api_url": "http://127.0.0.1:9", "export_dir": str(HOME / "Documents/AfterWords"), "setup_done": True, "default_engine": "openai", "openai_model": "invented", "openai_base_url": f"http://127.0.0.1:{srv.server_port}/v1"}, open(D / "settings.json", "w"))
json.dump({}, open(HOME / "keys.json", "w"))
env = {**os.environ, "USERPROFILE": str(HOME), "HOME": str(HOME), "HOMEPATH": "\\Users\\" + NAME, "LOCALAPPDATA": str(HOME / "AppData/Local"), "APPDATA": str(HOME / "AppData/Roaming"),
       "TEMP": str(HOME / "AppData/Local/Temp"), "TMP": str(HOME / "AppData/Local/Temp"), "MEETINGNOTES_DATA_DIR": str(D), "PYTHON_KEYRING_BACKEND": "rig_keyring.FileKeyring", "AFTERWORDS_TEST_KEYS": str(HOME / "keys.json"), "PYTHONPATH": str(REPO / "e2e/rig/keys")}
env.pop("PYTHONUTF8", None)
log = open(HOME / "log", "wb")
p = subprocess.Popen([str(PY), "-m", "meetingnotes.cli", "serve", "--exit-on-stdin-eof"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log, env=env)
try:
    line = json.loads(p.stdout.readline())
    def call(m, path, b=None):
        r = urllib.request.Request(f"http://127.0.0.1:{line['port']}{path}", method=m, data=None if b is None else json.dumps(b).encode(), headers={"Authorization": "Bearer " + line["token"], "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(r, timeout=120) as x: d = x.read(); return json.loads(d) if d else None
        except urllib.error.HTTPError as e: print("  !", m, path, e.code, ascii(e.read().decode())); return {}
    subprocess.run([str(PY), str(REPO / "e2e/scenes/scene.py"), "call", str(HOME / "Documents")], check=True, env={**env, "PYTHONUTF8": "1"})
    f = HOME / "Documents" / (NAME + ".wav"); (HOME / "Documents/system.wav").rename(f)
    m = call("POST", "/meetings/import", {"path": str(f), "label_speakers": True}); i = m.get("id") or m["meeting"]["id"]; t = time.time()
    while time.time() - t < 1500:
        d = call("GET", f"/meetings/{i}")
        if d["meeting"]["status"] in ("done", "failed"): break
        time.sleep(2)
    print(ascii(d["meeting"])[:700]); print(d.get("timings"))
    for s in call("GET", f"/meetings/{i}/transcript").get("segments", []): print("  ", s["start_ms"], s["speaker"], ascii(s["text"]))
    print("export", ascii(call("POST", f"/meetings/{i}/export/file", None)))
    print("word", ascii(call("POST", f"/meetings/{i}/export/word", None)))
    (HOME / "Documents/bak").mkdir(); print("backup", ascii(call("PUT", "/backup/folder", {"folder": str(HOME / "Documents/bak")}))[:300]); call("POST", "/backup"); time.sleep(8)
    print(ascii(call("GET", "/backup"))[:900])
    p.stdin.close(); print("quit", p.wait(40))
finally:
    p.kill() if p.poll() is None else None
    log.flush(); sys.stdout.write(ascii(open(HOME / "log", "rb").read().decode("utf-8", "replace")).replace("\\n", "\n")[-9000:])
sys.exit(d["meeting"]["status"] != "done")

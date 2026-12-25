"""Run by the installed app's Python: a phone recording, a film of a call and half a minute of talk, through the same code as the app's
Import page, then transcribed by its worker."""

import re
import subprocess
import sys
import time
from pathlib import Path

from meetingnotes import audio_import
from meetingnotes.app import build_deps
from meetingnotes.db.connection import migrate


def app(*args):
    run = subprocess.run(
        [sys.executable, "-I", "-B", "-X", "utf8", "-m", "meetingnotes.cli", *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    return run.returncode, run.stdout + run.stderr


deps = build_deps()
conn = deps.connect()
migrate(conn)
wrong = 0
# The last one is a stretch of talk of 480,256 samples, which ended the worker before issue 278 was mended.
for name, word in (("phone.m4a", "bakery"), ("teams.mp4", "bakery"), ("half-minute.wav", "oven")):
    began = time.perf_counter()
    meeting = audio_import.import_file(
        deps, conn, Path(__file__).with_name(name),
        title=name, space=None, engine=None, label_speakers=True, started_at=None,
    )
    code, out = app("worker", "--once")
    code, shown = app("show", str(meeting.id), "--transcript")
    labels = sorted(set(re.findall(r"^\[[^\]]+\] (Speaker \d+|me|others):", shown, re.M)))
    good = bool(labels) and word in shown and len(shown.split()) > 80
    wrong += not good
    print("ok  " if good else "FAIL", name, labels, f"{time.perf_counter() - began:.0f} s", flush=True)
    print(shown[:3000] if good else out[-2000:] + shown[:3000])
raise SystemExit(wrong)

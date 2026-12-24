"""Run by the installed app's Python: a phone recording and a film of a call, through the app's own command line."""

import re
import subprocess
import sys
import time
from pathlib import Path


def app(*args):
    run = subprocess.run(
        [sys.executable, "-I", "-B", "-X", "utf8", "-m", "meetingnotes.cli", *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    return run.returncode, run.stdout + run.stderr


wrong = 0
for name in ("phone.m4a", "teams.mp4"):
    began = time.perf_counter()
    code, out = app("import", str(Path(__file__).with_name(name)), "--title", name, "--label-speakers", "--no-process")
    print(name, "import", code, out.strip()[:300])
    number = re.search(r"\b(\d+)\b", out)
    if code or not number:
        wrong += 1
        continue
    code, out = app("worker", "--once")
    code, shown = app("show", number.group(1), "--transcript")
    labels = sorted(set(re.findall(r"^\[[^\]]+\] (Speaker \d+|me|others):", shown, re.M)))
    good = labels == ["Speaker 1", "Speaker 2"] and len(shown.split()) > 80
    wrong += not good
    print("ok  " if good else "FAIL", name, labels, f"{time.perf_counter() - began:.0f} s", flush=True)
    print(shown[:3000] if good else out[-2000:] + shown[:3000])
raise SystemExit(wrong)

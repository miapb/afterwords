"""The whole way on a computer: a recording, its transcript, a summary with a key, with the phone's own
parts replaced. It runs in a process of its own, because the app's service is started once and changes the
packages for web requests."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ENGINE = HERE.parent


def run(name: str, tmp_path: Path) -> None:
    folders = [ENGINE / "shim", HERE, ENGINE / "speech"]
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(map(str, folders)), "TZ": "UTC"}
    done = subprocess.run(
        [sys.executable, str(HERE / "try_phone_app.py"), name, str(tmp_path)],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert done.returncode == 0, done.stdout[-3000:] + done.stderr[-5000:]


@pytest.mark.parametrize(
    "name",
    [
        "whole_way",
        "cut_off_and_goes_on",
        "older_recordings",
        "moved_app",
        "ends_by_itself",
        "no_model",
        "failures",
        "apple_trial",
        "left_during_the_summary",
        "nobody_talks",
    ],
)
def test_phone_app(name: str, tmp_path: Path) -> None:
    run(name, tmp_path)


def test_the_phone_gives_all_that_is_asked_of_it() -> None:
    """`native.` in the Python here against the functions in Rust."""
    import re

    asked = set()
    for file in HERE.glob("phone_*.py"):
        asked |= set(re.findall(r"native\.(\w+)", file.read_text(encoding="utf-8")))
    rust = (ENGINE.parent / "service/src/native.rs").read_text(encoding="utf-8")
    given = set(re.findall(r"^    fn (\w+)", rust, re.MULTILINE))
    assert asked - {"rs"} <= given, json.dumps(sorted(asked - given))

"""Checks in the tests on GitHub that the beep became a meeting whose transcript is done, and puts its sound beside what
the recorder wrote about it, for check_beeps.py. Ends with 2 while the service isn't done with it.

Usage: check_meeting.py <the service's folder> <the recordings' folder>
"""

import json
import shutil
import sqlite3
import sys
from pathlib import Path


def main(service: Path, recordings: Path) -> str:
    try:
        with sqlite3.connect(service / "meetingnotes.db") as db:
            meetings = db.execute("SELECT id, status, duration_ms FROM meetings").fetchall()
    except sqlite3.Error as error:
        print(f"not yet: {error}")
        sys.exit(2)
    if [status for _, status, _ in meetings] != ["done"]:
        print(f"not yet: {meetings}")
        sys.exit(2)
    number, _, duration = meetings[0]
    about = list(recordings.glob("*.json"))
    if len(about) != 1:
        sys.exit(f"{len(about)} recordings, expected 1")
    recorded = json.loads(about[0].read_text())["samples"] / 16
    if abs(recorded - duration) > 1:
        sys.exit(f"the meeting has {duration} ms, the recording {recorded}")
    sound = service / "audio" / str(number) / "mic.wav"
    if sound.exists():
        shutil.copy(sound, about[0].with_suffix(".wav"))
    return f"the recording became a meeting of {duration / 1000:.0f} s, and its transcript is done"


if __name__ == "__main__":
    print(main(Path(sys.argv[1]), Path(sys.argv[2])))

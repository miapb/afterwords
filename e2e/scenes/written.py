"""Adds a meeting to the app whose transcript is what was said: python written.py <data folder> <said.json>

Prints the meeting's number. For a test of the summary alone."""

import json
import sys
from pathlib import Path

from meetingnotes import store
from meetingnotes.db.connection import connect
from meetingnotes.models import Segment


def write(folder: Path, said: list[dict]) -> int:
    conn = connect(folder / "meetingnotes.db")
    # At once: the app is running, and would start on a meeting that is half there.
    with store.transaction(conn):
        space = conn.execute("SELECT key FROM spaces LIMIT 1").fetchone()[0]
        made = store.create_meeting(
            conn, title="An hour", space=space, engine="ollama", started_at="2026-01-12T09:00:00+01:00"
        )
        people = dict.fromkeys(line["person"] for line in said if line["person"] != "me")
        names = {person: f"Speaker {n}" for n, person in enumerate(people, start=1)} | {"me": "me"}
        store.replace_segments(
            conn,
            made.id,
            [
                Segment(
                    round(line["start"] * 1000),
                    round(line["end"] * 1000),
                    line["text"],
                    line["track"],
                    names[line["person"]],
                )
                for line in said
            ],
        )
        store.update_job(conn, store.enqueue_job(conn, made.id, engine="ollama").id, state="done")
        length = round(said[-1]["end"] * 1000)
        store.update_meeting(conn, made.id, status="done", language=said[0]["language"], duration_ms=length)
    conn.close()
    return made.id


if __name__ == "__main__":
    print(write(Path(sys.argv[1]), json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))))

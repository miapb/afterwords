"""Writes one summary with the program for the model on this PC, as it is in the image, and a small model.

    runtime/bin/python3 -I -B local_summary.py <model.gguf>

The words of so small a model mean nothing: this shows that the program is there, starts and answers.
"""

import os
import sys
import tempfile
from pathlib import Path

from meetingnotes import jobqueue, store
from meetingnotes.config import Settings
from meetingnotes.db.connection import connect
from meetingnotes.engines import status
from meetingnotes.engines.local import LocalEngine
from meetingnotes.models import Segment
from meetingnotes.pipeline import PipelineContext

os.environ["MEETINGNOTES_SUMMARY_MODEL"] = str(Path(sys.argv[1]).resolve())
SAID = ["Shall we paint the fence this week?", "Yes, on Friday. I will buy the paint.", "Good, then I bring the brushes."]

with tempfile.TemporaryDirectory() as folder:
    os.environ["MEETINGNOTES_DATA_DIR"] = folder
    data = Path(folder)
    settings = Settings()
    listed = [s.name for s in status.engine_statuses(settings) if s.usable]
    assert "local" in listed, f"the program is not in the image: {listed}"
    conn = connect(data / "test.sqlite")
    store.seed_templates(conn)
    meeting = store.create_meeting(conn, title="The fence", space="personal", engine="local")
    lines = [Segment(i * 3000, i * 3000 + 2500, text, "mic" if i % 2 else "system") for i, text in enumerate(SAID)]
    store.replace_segments(conn, meeting.id, lines)
    store.update_meeting(conn, meeting.id, status="done", language="en")
    store.update_job(conn, store.enqueue_job(conn, meeting.id).id, state="done")
    job = jobqueue.redo_summary(conn, meeting.id, settings=settings)
    context = PipelineContext(conn, settings, None, lambda name: LocalEngine(data))
    jobqueue.JobRunner(context, set_low_priority=lambda low: None).run_next()
    job = store.get_job(conn, job.id)
    assert job.state == "done", f"{job.state}: {job.error}"
    print("    summary of", len(store.latest_summary(conn, meeting.id).body_markdown), "characters")
    conn.close()

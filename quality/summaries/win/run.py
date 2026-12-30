"""One summary per meeting with the app's own engine for this PC."""
import logging
import os
import subprocess
import sys
import time
from pathlib import Path

app = Path(sys.argv[1])
sys.path.insert(0, str(app / "quality" / "summaries"))
import meetings  # noqa: E402

from meetingnotes import jobqueue, store  # noqa: E402
from meetingnotes.config import Settings  # noqa: E402
from meetingnotes.engines.local import LocalEngine  # noqa: E402
from meetingnotes.pipeline import PipelineContext  # noqa: E402

logging.basicConfig(level=20, format="%(relativeCreated)d %(message)s")
logging.getLogger("httpx").setLevel(30)
for name in sys.argv[2:]:
    data = Path(os.environ["RUNNER_TEMP"]) / f"data-{name}"
    data.mkdir()
    source = next((Path(__file__).parents[1] / "meetings").rglob(f"{name}.json"))
    conn, meeting = meetings.add_to_app(meetings.read(source), data / "db.sqlite")
    store.update_meeting(conn, meeting, engine="local", status="done")
    store.update_job(conn, store.enqueue_job(conn, meeting).id, state="done")
    ctx = PipelineContext(conn, Settings(), None, lambda _, data=data: LocalEngine(data))
    job = jobqueue.redo_summary(conn, meeting, settings=Settings())
    started = time.monotonic()
    jobqueue.JobRunner(ctx, set_low_priority=lambda: None).run_next()
    job = store.get_job(conn, job.id)
    print(f"RESULT {name} {job.state} {time.monotonic() - started:.0f} s {job.error}", flush=True)
    if job.state == "done":
        print(store.latest_summary(conn, meeting).body_markdown, flush=True)
    conn.close()
left = subprocess.run(["tasklist"], capture_output=True, text=True).stdout
print("server left:", "llama-server" in left)

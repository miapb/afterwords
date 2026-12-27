"""Writes the invented meetings of the tests into a new data folder: python seed.py <folder>

The tests know these meetings by name and count, so look for what uses them before changing one."""

import sys
from datetime import date, datetime, timedelta
from pathlib import Path

from meetingnotes import store
from meetingnotes.db.connection import connect
from meetingnotes.models import Segment

LONG_TITLE = (
    "A meeting with an extremely long title that goes on about the budget, the opening and "
    "Donaudampfschifffahrtsgesellschaft 🥐"
)
TAGS = ("Release", "Bakery", "Hiring", "Weekly", "Customers", "Design", "Budget",
        "A tag with quite a long name that has to be cut somewhere", "Ærlig", "Ops")  # fmt: skip


def day(ahead: int) -> str:
    """Counted from today, so there is always one overdue, one soon and one later."""
    return (date.today() + timedelta(days=ahead)).isoformat()


def body(*items: str) -> str:
    lines = "\n".join(f"- {item}" for item in items)
    return f"""## Summary
The Bergen shop opens in January. **Speaker 1** and me go through the oven delivery.

## Decisions
- Open on 12 January.
- Buy the second oven from the Voss supplier.

## Action items
{lines}
"""


def seed(folder: Path) -> None:
    folder.mkdir(parents=True)
    conn = connect(folder / "meetingnotes.db")
    store.seed_templates(conn)
    space = conn.execute("SELECT key FROM spaces LIMIT 1").fetchone()[0]
    now = datetime.now().astimezone().replace(minute=0, second=0, microsecond=0)
    general, _ = store.get_template(conn, "summary")
    tags = {name: store.create_tag(conn, name).id for name in TAGS}

    def meeting(title: str, days: int, hour: int, labels: list[str], names: dict[str, str], summary: str,
                tagged: tuple[str, ...]) -> None:  # fmt: skip
        start = (now - timedelta(days=days)).replace(hour=hour)
        made = store.create_meeting(
            conn, title=title, space=space, engine="openai", started_at=start.isoformat()
        )
        segments = [
            Segment(
                i * 9000,
                i * 9000 + 8000,
                f"{label} says line {i}: the oven for the Bergen shop is late, and we agreed on the next step.",
                "mic" if label == "me" else "system",
                label,
            )
            for i, label in enumerate(labels * 6)
        ]
        store.replace_segments(conn, made.id, segments)
        for label, name in names.items():
            store.rename_speaker(conn, made.id, label, name)
        store.add_summary(
            conn, made.id, engine="openai", model="invented", template_id=general, body_markdown=summary
        )
        job = store.enqueue_job(conn, made.id, engine="openai")
        store.update_job(conn, job.id, state="done")
        end = start + timedelta(minutes=42)
        store.update_meeting(conn, made.id, status="done", ended_at=end.isoformat(), duration_ms=42 * 60_000)
        for name in tagged:
            store.add_meeting_tag(conn, made.id, tags[name])

    meeting("Bakery opening plan", 0, 9, ["me", "Speaker 1", "Speaker 2"],
            {"me": "Signe Testesen", "Speaker 1": "Kari Nordmann"},
            body("Call the oven supplier - Kari Nordmann - Friday", f"Order flour - me - {day(3)}",
                 "Print the menus - Speaker 2 - not stated", "Book the electrician - not stated - not stated"),
            ("Release", "Bakery", "A tag with quite a long name that has to be cut somewhere"))  # fmt: skip
    meeting("Design review", 0, 11, ["me", "Speaker 1"], {"Speaker 1": "Ola Hansen"},
            body(f"Send the new logo - Ola Hansen - {day(-20)}", f"Check the contrast - me - {day(0)}"),
            ("Design",))  # fmt: skip
    meeting(LONG_TITLE, 1, 13, ["me", "Speaker 1", "Speaker 2", "Speaker 3"], {},
            body("Pay the deposit - Speaker 1 - Monday", "Find a name - Speaker 3 - not stated"),
            TAGS[:7])  # fmt: skip
    meeting("Weekly sync", 2, 10, ["me", "Speaker 1"], {"Speaker 1": "Åse Øvrebø"},
            body(f"Update the board - Åse Øvrebø - {day(40)}", "Write the notes - me - not stated"),
            ("Weekly",))  # fmt: skip
    for week in range(1, 9):
        meeting("Weekly sync", 2 + 7 * week, 10, ["me", "Speaker 1"], {"Speaker 1": f"Person {week}"},
                body(f"Follow up number {week} - Person {week} - not stated"),
                ("Weekly", TAGS[week]) if TAGS[week] != "Weekly" else ("Weekly",))  # fmt: skip
    conn.close()


if __name__ == "__main__":
    seed(Path(sys.argv[1]))

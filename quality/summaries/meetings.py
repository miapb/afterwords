"""The test meetings, and what a good summary of each should hold.

A meeting is two files: <name>.txt with one line for each time someone speaks ("Tor: Hei"), and <name>.json
with its facts and the known answers. README.md says what the fields mean."""

import json
import re
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from itertools import count
from pathlib import Path

from meetingnotes import store
from meetingnotes.core.speakers import SPEAKER_PREFIX
from meetingnotes.db.connection import connect
from meetingnotes.models import ME_LABEL, Segment

HERE = Path(__file__).parent
INVENTED = HERE / "meetings"
APART = INVENTED / "apart"
LONG = INVENTED / "long"
AMI = HERE / "data"

# About how fast people talk, for the times in the transcript.
MS_PER_CHAR = 65
PAUSE_MS = 500

_MONTHS = (
    r"jan\w*", r"f[eé][bv]\w*", r"mar\w*|märz|maart", r"apr\w*|avr\w*", r"ma[iyj]\w*|mei",
    r"jun\w*|juin", r"jul\w*|juil\w*", r"aug\w*|août",
    r"sep\w*", r"o[ck]t\w*", r"nov\w*", r"d[eé][csz]\w*",
)  # fmt: skip
_DAY_IN_PATTERN = re.compile(r"<(\d{4}-\d{2}-\d{2})>")


def day_pattern(day: date) -> str:
    """Finds a day however it is written, with its own year or none: 2027-02-15, 15. februar, February 15th,
    15.02."""
    d, m = day.day, _MONTHS[day.month - 1]
    return (
        rf"(?:{day.isoformat()}|(?:\b{d}(?:st|nd|rd|th|er|\.)?\s+(?:of\s+)?(?:{m})\b"
        rf"|\b(?:{m})\s+(?:the\s+)?{d}(?:st|nd|rd|th|\b)|\b0?{d}\.0?{day.month}\b)"
        rf"(?![,.]?\s*(?!{day.year})20\d\d\b|\.(?!{day:%y}\b)\d\d\b))"
    )


def pattern(text: str) -> re.Pattern[str]:
    """A known answer's pattern; <2027-02-15> in it stands for that day however it is written."""
    return re.compile(
        _DAY_IN_PATTERN.sub(lambda m: day_pattern(date.fromisoformat(m[1])), text), re.IGNORECASE
    )


@dataclass(frozen=True)
class Known:
    """Something a summary should have, or a trap, and the words that show it is there."""

    what: str
    match: tuple[re.Pattern[str], ...]
    unless: re.Pattern[str] | None = None
    # None: not counted, because the known answers don't say.
    owner: frozenset[str] | None = None
    # First and last day a deadline may fall on. A pair of None: no deadline is right too.
    due: tuple[tuple[date | None, date | None], ...] | None = None
    # The deadline as it can be written without a date: "week 3".
    said: re.Pattern[str] | None = None

    def fits(self, text: str) -> bool:
        return all(p.search(text) for p in self.match) and not (self.unless and self.unless.search(text))

    @property
    def dated(self) -> bool:
        """Whether a good summary gives a deadline."""
        return bool(self.due) and all(first for first, _ in self.due)

    def due_named_in(self, text: str) -> bool:
        """Whether the text gives the deadline, in any words."""
        days = [
            first + timedelta(i)
            for first, last in self.due or ()
            if first and last
            for i in range((last - first).days + 1)
        ]
        return bool(self.said and self.said.search(text)) or any(
            re.search(day_pattern(day), text, re.IGNORECASE) for day in days
        )


@dataclass(frozen=True)
class Meeting:
    name: str
    title: str
    languages: tuple[str, ...]
    day: date
    # Who, and what they said.
    lines: tuple[tuple[str, str], ...]
    decisions: tuple[Known, ...]
    tasks: tuple[Known, ...]
    traps: tuple[Known, ...]
    # True, but not important enough to miss.
    fine: tuple[Known, ...]


def _due(text: str) -> tuple[date | None, date | None]:
    if text == "none":
        return None, None
    first, _, last = text.partition("..")
    return date.fromisoformat(first), date.fromisoformat(last or first)


def known(entry: dict) -> Known:
    return Known(
        what=entry["what"],
        match=tuple(pattern(p) for p in entry["match"]),
        unless=pattern(entry["not"]) if "not" in entry else None,
        owner=frozenset(entry["owner"]) if "owner" in entry else None,
        due=tuple(_due(d) for d in entry["due"]) if "due" in entry else None,
        said=pattern(entry["said"]) if "said" in entry else None,
    )


def read(path: Path) -> Meeting:
    """The meeting of <name>.json and the <name>.txt beside it."""
    facts = json.loads(path.read_text(encoding="utf-8"))
    lines = []
    for row in path.with_suffix(".txt").read_text(encoding="utf-8").splitlines():
        who, colon, text = row.partition(": ")
        if not colon:
            raise ValueError(f"{path.stem}: a line without a speaker: {row!r}")
        lines.append((who, text))
    return Meeting(
        name=path.stem,
        title=facts["title"],
        languages=tuple(facts["language"].split("|")),
        day=date.fromisoformat(facts["date"]),
        lines=tuple(lines),
        **{
            part: tuple(known(e) for e in facts.get(part, ()))
            for part in ("decisions", "tasks", "traps", "fine")
        },
    )


def all_in(folder: Path) -> list[Meeting]:
    return [read(path) for path in sorted(folder.glob("*.json"))]


def add_to_app(meeting: Meeting, database: Path | str) -> tuple[sqlite3.Connection, int]:
    """A new database of the app that holds the meeting as if it had been recorded and transcribed."""
    conn = connect(database)
    store.seed_templates(conn)
    space = conn.execute("SELECT key FROM spaces LIMIT 1").fetchone()[0]
    start = datetime(meeting.day.year, meeting.day.month, meeting.day.day, 12).astimezone()
    made = store.create_meeting(
        conn, title=meeting.title, space=space, engine="ollama", started_at=start.isoformat()
    )
    # Somebody without a name keeps the number they have, since the app puts names in place of the labels.
    labels = {who: who for who, _ in meeting.lines if who == ME_LABEL or who.startswith(SPEAKER_PREFIX)}
    free = (label for n in count(1) if (label := f"{SPEAKER_PREFIX}{n}") not in labels)
    segments = []
    at = 0
    for who, text in meeting.lines:
        if who not in labels:
            labels[who] = next(free)
        label = labels[who]
        end = at + len(text) * MS_PER_CHAR
        segments.append(Segment(at, end, text, "mic" if label == ME_LABEL else "system", label))
        at = end + PAUSE_MS
    store.replace_segments(conn, made.id, segments)
    for who, label in labels.items():
        if who != label:
            store.rename_speaker(conn, made.id, label, who)
    # The app finds one language for a meeting; for a mixed one it is the first here.
    store.update_meeting(conn, made.id, duration_ms=at, language=meeting.languages[0])
    return conn, made.id

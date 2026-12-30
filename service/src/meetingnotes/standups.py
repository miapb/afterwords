"""The standup log in the database: the updates found in a standup meeting and the ones logged."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace

from meetingnotes import meeting_types, store
from meetingnotes.core import standup
from meetingnotes.core.action_items import meeting_date
from meetingnotes.core.merge import format_transcript
from meetingnotes.core.speaker_names import SpeakerNames
from meetingnotes.core.standup import Part, Update
from meetingnotes.core.summarize import summarize_text
from meetingnotes.core.summary_lines import plain_hyphens
from meetingnotes.db.connection import rollback
from meetingnotes.models import Meeting
from meetingnotes.ports import SummaryEngine


class StandupError(ValueError):
    """The message is safe to show."""


@contextmanager
def _transaction(conn: sqlite3.Connection) -> Iterator[None]:
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
        conn.execute("COMMIT")
    except BaseException:
        rollback(conn)
        raise


@dataclass(frozen=True)
class MeetingStandup:
    found: list[Update]
    logged: list[Update]


@dataclass(frozen=True)
class Entry:
    id: int
    meeting_id: int
    meeting_title: str
    # The title comes from the summary, the updates from the transcript.
    title_language: str | None
    meeting_language: str | None
    said_on: str
    person: str
    part: Part
    text: str
    # Days of earlier standups in the series where this person said something like it, oldest first.
    also_on: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class SeriesLog:
    series_id: int
    name: str
    meetings: int
    entries: list[Entry]


def is_standup(conn: sqlite3.Connection, meeting_id: int) -> bool:
    row = conn.execute(
        "SELECT s.kind FROM meetings m JOIN series s ON s.id = m.series_id WHERE m.id = ?", (meeting_id,)
    ).fetchone()
    return row is not None and row[0] == "standup"


def wants_updates(conn: sqlite3.Connection, meeting: Meeting) -> bool:
    """False too for the odd meeting in a standup series that was given another type, such as a retro."""
    return is_standup(conn, meeting.id) and (
        meeting.type_id is None or meeting_types.is_standup(conn, meeting.type_id)
    )


def set_found(conn: sqlite3.Connection, meeting_id: int, updates: list[Update]) -> None:
    with _transaction(conn):
        conn.execute("DELETE FROM standup_found WHERE meeting_id = ?", (meeting_id,))
        conn.executemany(
            "INSERT INTO standup_found (meeting_id, position, person, part, text) VALUES (?, ?, ?, ?, ?)",
            [(meeting_id, i, u.person, u.part, u.text) for i, u in enumerate(updates)],
        )


def find(conn: sqlite3.Connection, meeting_id: int, engine: SummaryEngine) -> int:
    """Ask the engine for each person's update and keep them until the person logs them."""
    segments = store.get_segments(conn, meeting_id)
    answer = summarize_text(engine, standup.STANDUP_TEMPLATE, format_transcript(segments))
    updates = standup.parse(answer)
    set_found(conn, meeting_id, updates)
    return len(updates)


def _person(names: SpeakerNames, written: str) -> str:
    """Who said it, as the log shows them: the same person whichever hyphen their name was written with."""
    return plain_hyphens(names.person(written))


def _updates(conn: sqlite3.Connection, sql: str, meeting_id: int) -> list[Update]:
    names = store.speaker_names(conn, meeting_id)
    rows = conn.execute(sql, (meeting_id,))
    # Once each, also when the same update was saved under two spellings of the name.
    return list(dict.fromkeys(Update(_person(names, r[0]), r[1], names.in_text(r[2])) for r in rows))


def meeting_standup(conn: sqlite3.Connection, meeting_id: int) -> MeetingStandup:
    return MeetingStandup(
        found=_updates(
            conn,
            "SELECT person, part, text FROM standup_found WHERE meeting_id = ? ORDER BY position",
            meeting_id,
        ),
        logged=_updates(
            conn,
            "SELECT person, part, text FROM standup_entries WHERE meeting_id = ? ORDER BY id",
            meeting_id,
        ),
    )


def log(conn: sqlite3.Connection, meeting_id: int, updates: list[Update]) -> MeetingStandup:
    """The meeting's updates in the log become these; an empty list takes the meeting out of it."""
    if not is_standup(conn, meeting_id):
        raise StandupError("this meeting is not in a standup series")
    said_on = meeting_date(store.get_meeting(conn, meeting_id).started_at).isoformat()
    now = store.now_iso()
    with _transaction(conn):
        conn.execute("DELETE FROM standup_entries WHERE meeting_id = ?", (meeting_id,))
        conn.executemany(
            "INSERT INTO standup_entries (meeting_id, person, part, text, said_on, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            [(meeting_id, u.person, u.part, u.text, said_on, now) for u in updates],
        )
    return meeting_standup(conn, meeting_id)


def log_found_if_new(conn: sqlite3.Connection, meeting_id: int) -> bool:
    """Logs what was found when the meeting has nothing in the log yet, so a redo keeps the person's edits."""
    said_on = meeting_date(store.get_meeting(conn, meeting_id).started_at).isoformat()
    # Checked inside the write lock, so an edit saved meanwhile from the Standup tab is never overwritten.
    with _transaction(conn):
        if conn.execute("SELECT 1 FROM standup_entries WHERE meeting_id = ?", (meeting_id,)).fetchone():
            return False
        added = conn.execute(
            "INSERT INTO standup_entries (meeting_id, person, part, text, said_on, created_at)"
            " SELECT meeting_id, person, part, text, ?, ? FROM standup_found"
            " WHERE meeting_id = ? ORDER BY position",
            (said_on, store.now_iso(), meeting_id),
        ).rowcount
    return added > 0


def redate(conn: sqlite3.Connection, meeting: store.Meeting) -> None:
    """The meeting's day was corrected, and its updates were said on that day."""
    said_on = meeting_date(meeting.started_at).isoformat()
    conn.execute("UPDATE standup_entries SET said_on = ? WHERE meeting_id = ?", (said_on, meeting.id))


def standup_log(conn: sqlite3.Connection) -> list[SeriesLog]:
    """Every standup series by name, its entries newest first, each with the earlier days it repeats."""
    logs = []
    for series_id, name, meetings in conn.execute(
        "SELECT s.id, s.name, (SELECT COUNT(*) FROM meetings m WHERE m.series_id = s.id)"
        " FROM series s WHERE s.kind = 'standup' ORDER BY s.name"
    ).fetchall():
        rows = conn.execute(
            "SELECT e.id, e.meeting_id, m.title, m.text_language, m.language,"
            " e.said_on, e.person, e.part, e.text"
            " FROM standup_entries e JOIN meetings m ON m.id = e.meeting_id"
            " WHERE m.series_id = ? ORDER BY e.said_on, e.id",
            (series_id,),
        ).fetchall()
        names = {i: store.speaker_names(conn, i) for i in {row["meeting_id"] for row in rows}}
        entries: list[Entry] = []
        for row in rows:
            entry = Entry(*row)
            speakers = names[entry.meeting_id]
            entry = replace(
                entry, person=_person(speakers, entry.person), text=speakers.in_text(entry.text)
            )
            # What was finished is not a repeat worth flagging; plans and blockers are.
            if entry.part != "done":
                days = {
                    e.said_on
                    for e in entries
                    if e.said_on < entry.said_on
                    and e.part != "done"
                    and e.person.casefold() == entry.person.casefold()
                    and standup.related(e.text, entry.text)
                }
                entry.also_on.extend(sorted(days))
            entries.append(entry)
        logs.append(SeriesLog(series_id, name, meetings, entries[::-1]))
    return logs

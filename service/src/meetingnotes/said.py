"""Where a meeting's tasks and decisions were said, in the database: asked for after a summary, and put
beside them when they are shown."""

import json
import logging
import sqlite3
from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, dataclass

from meetingnotes import decisions, store
from meetingnotes.core import said
from meetingnotes.core.action_items import match_key, meeting_date
from meetingnotes.core.merge import turns
from meetingnotes.core.said import Doubt, Line, People
from meetingnotes.core.speaker_names import SpeakerNames
from meetingnotes.core.summary_lines import plain_hyphens
from meetingnotes.models import OTHERS_LABEL, Meeting, Segment
from meetingnotes.ports import SummaryEngine

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class WhereSaid:
    # In time order.
    lines: list[Segment]
    doubts: list[Doubt]


@dataclass(frozen=True)
class Found:
    # Notes that have lines, and those that no line shows.
    with_lines: int
    not_found: int
    requests: int


def find(
    conn: sqlite3.Connection,
    meeting: Meeting,
    engine: SummaryEngine,
    body_markdown: str,
    segments: Sequence[Segment],
    own_name: str | None,
    written: str = "",
) -> Found:
    """Asks the engine for the lines that show each task and decision of a summary, and checks them. body and
    segments are what the engine wrote and was sent: nothing newer goes to it. written is the person's own
    notes, for the checks here. What was known of an earlier summary goes only when there is something new to
    put in its place."""
    day = meeting_date(meeting.started_at)
    notes = said.notes_in(body_markdown, day, store.line_starts(conn))
    spoken = turns(segments)
    lines = [Line(t.speaker or OTHERS_LABEL, t.text) for t in spoken]
    asked = said.requests(notes, lines, engine.input_limit(said.ANSWER_ROOM)) if notes else []
    if notes and not asked:
        return Found(0, 0, 0)
    answers = []
    for request in asked:
        reply = engine.complete(system=request.system, user=request.user, room=said.ANSWER_ROOM)
        answers.append(said.read_answer(reply, len(notes), request.lines))
    pointed = said.put_together(notes, answers, lines)
    people = People.of(lines, own_name)
    with store.transaction(conn):
        conn.execute("DELETE FROM said_notes WHERE meeting_id = ?", (meeting.id,))
        for index, places in pointed.items():
            note = notes[index]
            doubts = said.doubts(note, places, lines, day, people, written)
            cur = conn.execute(
                "INSERT INTO said_notes (meeting_id, kind, match_key, owner, due_text, doubts_json)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (meeting.id, note.kind, note.key, note.owner, note.due_text,
                 json.dumps([asdict(d) for d in doubts], ensure_ascii=False)),
            )
            ids = []
            for place in places:
                parts = [segments[i] for i in spoken[place].parts]
                ids.append(parts[said.part_to_open(note, [p.text for p in parts])].id)
            conn.executemany(
                # Not a line that went while the engine read.
                "INSERT INTO said_lines (note_id, segment_id)"
                " SELECT ?, id FROM segments WHERE id = ? AND meeting_id = ?",
                [(cur.lastrowid, segment_id, meeting.id) for segment_id in ids],
            )
        conn.execute("UPDATE revision SET value = value + 1 WHERE id = 1")
    with_lines = sum(bool(places) for places in pointed.values())
    return Found(with_lines, len(pointed) - with_lines, len(asked))


@dataclass(frozen=True)
class _Kept:
    key: str
    owner: str | None
    due_text: str | None
    doubts: list[Doubt]
    lines: list[Segment]


class _Meeting:
    """What is known of one meeting, with the names its speakers have now."""

    def __init__(self, conn: sqlite3.Connection, meeting_id: int) -> None:
        rows = conn.execute("SELECT * FROM said_notes WHERE meeting_id = ?", (meeting_id,)).fetchall()
        of_note: defaultdict[int, list[int]] = defaultdict(list)
        for row in conn.execute(
            "SELECT note_id, segment_id FROM said_lines"
            " WHERE note_id IN (SELECT id FROM said_notes WHERE meeting_id = ?)",
            (meeting_id,),
        ):
            of_note[row["note_id"]].append(row["segment_id"])
        ids = sorted({i for found in of_note.values() for i in found})
        segments = store.segments_by_id(conn, meeting_id, ids)
        self.names = store.speaker_names(conn, meeting_id) if rows else SpeakerNames()
        self._notes: defaultdict[tuple[str, str], list[_Kept]] = defaultdict(list)
        for row in rows:
            lines = [segments[i] for i in of_note[row["id"]] if i in segments]
            lines.sort(key=lambda s: s.start_ms)
            doubts = [Doubt(**d) for d in json.loads(row["doubts_json"])]
            self._notes[row["kind"], self.names.key(row["match_key"])].append(
                _Kept(row["match_key"], row["owner"], row["due_text"], doubts, lines)
            )

    def task(self, row: sqlite3.Row) -> WhereSaid | None:
        found = self._notes.get(("task", self.names.key(row["match_key"] or "")), [])
        same = [k for k in found if (k.owner, k.due_text) == (row["owner"], row["due_text"])]
        # Two tasks in the same words are told apart by who they are for.
        kept = same[0] if same else found[0] if len(found) == 1 else None
        if kept is None:
            return None
        is_as_read = match_key(row["task"]) == row["match_key"]
        owner = row["owner"] or ""
        text = f"{row['task']}\n{row['due_text'] or ''}"
        return self._shown(kept, is_as_read, text, lambda what: what in plain_hyphens(owner))

    def decision(self, key: str, text: str) -> WhereSaid | None:
        found = self._notes.get(("decision", self.names.key(key)), [])
        if not found:
            return None
        is_as_read = self.names.key(match_key(text)) == self.names.key(key)
        return self._shown(found[0], is_as_read, text, lambda _: False)

    def _shown(
        self, kept: _Kept, is_as_read: bool, text: str, is_owner: Callable[[str], bool]
    ) -> WhereSaid | None:
        """What the person has written anew is theirs, and not doubted any more."""
        spoken = [Line(s.speaker or OTHERS_LABEL, s.text) for s in kept.lines]
        people = People(frozenset(), self.names.me)
        doubts = []
        for doubt in kept.doubts:
            if doubt.kind == "not_found":
                if is_as_read:
                    doubts.append(doubt)
            elif doubt.kind == "owner":
                name = self.names.person(doubt.what or "")
                # A voice that has a name since may be theirs.
                if is_owner(doubt.what or "") and not said.is_there(name, spoken, people):
                    doubts.append(Doubt("owner", name))
            elif (doubt.what or "") in text:
                doubts.append(doubt)
        # The transcript was made again, or nobody could tell.
        return WhereSaid(kept.lines, doubts) if kept.lines or doubts else None


def of_tasks(conn: sqlite3.Connection, item_ids: Iterable[int]) -> dict[int, WhereSaid]:
    """Where each of these action items was said, by its id; without those that nobody looked for."""
    rows = conn.execute(
        "SELECT a.id, a.meeting_id, a.task, a.owner, a.due_text, a.match_key FROM action_items a"
        " WHERE a.id IN (SELECT value FROM json_each(?)) AND a.match_key IS NOT NULL"
        " AND EXISTS (SELECT 1 FROM said_notes s WHERE s.meeting_id = a.meeting_id)",
        (json.dumps(list(item_ids)),),
    ).fetchall()
    meetings = {meeting_id: _Meeting(conn, meeting_id) for meeting_id in {r["meeting_id"] for r in rows}}
    return {r["id"]: where for r in rows if (where := meetings[r["meeting_id"]].task(r)) is not None}


def of_decisions(
    conn: sqlite3.Connection, meeting_id: int, shown: decisions.MeetingDecisions
) -> tuple[dict[str, WhereSaid], dict[int, WhereSaid]]:
    """Where the decisions found in a meeting were said, by their key, and those it put in the log, by the id
    of the version there."""
    meeting = _Meeting(conn, meeting_id)
    found = {f.key: where for f in shown.found if (where := meeting.decision(f.key, f.text)) is not None}
    keys = dict(
        conn.execute(
            "SELECT version_id, match_key FROM decision_candidates"
            " WHERE meeting_id = ? AND version_id IS NOT NULL",
            (meeting_id,),
        ).fetchall()
    )
    logged = {
        v.id: where
        for v in shown.recorded
        if v.id in keys and (where := meeting.decision(keys[v.id], v.text)) is not None
    }
    return found, logged

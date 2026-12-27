"""All SQL lives here. Functions take a connection and return plain dataclasses."""
import hashlib
import itertools
import json
import logging
import re
import sqlite3
import threading
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import asdict, replace
from datetime import UTC, date, datetime

from meetingnotes.core import action_items, compare, same_items, summary_words
from meetingnotes.core.code_index import Symbol
from meetingnotes.core.code_match import plain_hyphens, plain_text
from meetingnotes.core.language import names_another_language
from meetingnotes.core.merge import with_track_labels
from meetingnotes.core.prompts import (
    DEFAULT_SUMMARY_TEMPLATE,
    DEFAULT_TEMPLATES,
    EARLIER_SUMMARY_DEFAULTS,
    STANDUP_TYPE,
)
from meetingnotes.core.same_items import Said
from meetingnotes.core.speaker_names import SpeakerNames, labels_in
from meetingnotes.core.speakers import SPEAKER_PREFIX
from meetingnotes.db.connection import rollback
from meetingnotes.models import (
    ENGINE_NAMES,
    ME_LABEL,
    OTHERS_LABEL,
    SIDE_JOB_KINDS,
    STEPS,
    ActionItem,
    ArchivedFilter,
    CodeInsight,
    CodeMatchRun,
    CodeSnippet,
    Comparison,
    ExportRecord,
    Job,
    KnownPerson,
    LiveTranscript,
    LogseqPageRecord,
    Meeting,
    MentionedLabel,
    NotePicture,
    OtherNote,
    Question,
    Repo,
    RetentionRun,
    SearchHit,
    SearchPage,
    Segment,
    SentSnippet,
    Space,
    Speaker,
    StoredCodeMatch,
    Summary,
    Tag,
    Template,
    Track,
)

log = logging.getLogger(__name__)


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _meeting(row: sqlite3.Row) -> Meeting:
    data = dict(row)
    data["label_speakers"] = bool(data["label_speakers"])
    data["recorded"] = bool(data["recorded"])
    data["keep"] = bool(data["keep"])
    data["title_from_app"] = bool(data["title_from_app"])
    return Meeting(**data)


_JOB_COLUMNS = (
    "id", "meeting_id", "step", "state", "progress", "error", "attempts", "engine", "kind", "with_summary",
    "destination", "compare_choices", "language", "sound_from", "sound_copied",
)


def _check_engine(engine: str | None) -> None:
    if engine is not None and engine not in ENGINE_NAMES:
        raise ValueError(f"unknown summary engine {engine[:40]!r}; valid names: {', '.join(ENGINE_NAMES)}")


class UnknownSpaceError(ValueError):
    """The message is safe to show."""


def _check_space(conn: sqlite3.Connection, space: str) -> None:
    if conn.execute("SELECT 1 FROM spaces WHERE key = ?", (space,)).fetchone() is None:
        raise UnknownSpaceError("that space does not exist")


def _job(row: sqlite3.Row) -> Job:
    data = {k: row[k] for k in _JOB_COLUMNS}
    data["with_summary"] = bool(data["with_summary"])
    data["sound_copied"] = bool(data["sound_copied"])
    return Job(**data)


# Meetings


def create_meeting(
    conn: sqlite3.Connection,
    *,
    title: str,
    space: str,
    engine: str,
    label_speakers: bool = False,
    started_at: str | None = None,
    audio_dir: str | None = None,
    type_id: int | None = None,
    series_id: int | None = None,
) -> Meeting:
    _check_engine(engine)
    _check_space(conn, space)
    cur = conn.execute(
        "INSERT INTO meetings"
        " (title, started_at, space, status, engine, label_speakers, audio_dir, created_at, type_id,"
        " series_id) VALUES (?, ?, ?, 'recording', ?, ?, ?, ?, ?, ?)",
        (
            title, started_at or now_iso(), space, engine, int(label_speakers), audio_dir, now_iso(),
            type_id, series_id,
        ),
    )
    return get_meeting(conn, cur.lastrowid)


def create_notes_meeting(
    conn: sqlite3.Connection, *, title: str, space: str, engine: str, started_at: str | None = None
) -> Meeting:
    """A meeting without a recording: done from the start, with no audio and no job."""
    _check_engine(engine)
    _check_space(conn, space)
    cur = conn.execute(
        "INSERT INTO meetings (title, started_at, space, status, engine, recorded, created_at)"
        " VALUES (?, ?, ?, 'done', ?, 0, ?)",
        (title, started_at or now_iso(), space, engine, now_iso()),
    )
    return get_meeting(conn, cur.lastrowid)


def get_meeting(conn: sqlite3.Connection, meeting_id: int) -> Meeting:
    row = conn.execute("SELECT * FROM meetings WHERE id = ?", (meeting_id,)).fetchone()
    if row is None:
        raise KeyError(f"meeting {meeting_id}")
    return _meeting(row)


def list_meetings(
    conn: sqlite3.Connection,
    *,
    space: str | None = None,
    tag_id: int | None = None,
    status: str | None = None,
    started_from: str | None = None,
    started_before: str | None = None,
    archived: ArchivedFilter = "include",
) -> list[Meeting]:
    """Newest first. started_from is inclusive, started_before exclusive; both in now_iso's format."""
    where, args = _meeting_filters(space, tag_id, status, started_from, started_before, archived)
    sql = "SELECT * FROM meetings" + (" WHERE " + " AND ".join(where) if where else "")
    return [_meeting(r) for r in conn.execute(sql + " ORDER BY started_at DESC, id DESC", args)]


def _meeting_filters(
    space: str | None,
    tag_id: int | None,
    status: str | None,
    started_from: str | None,
    started_before: str | None,
    archived: ArchivedFilter = "include",
    table: str = "meetings",
) -> tuple[list[str], list]:
    where: list[str] = []
    args: list = []
    if archived == "hide":
        where.append(f"{table}.archived_at IS NULL")
    elif archived == "only":
        where.append(f"{table}.archived_at IS NOT NULL")
    if space:
        where.append(f"{table}.space = ?")
        args.append(space)
    if status:
        where.append(f"{table}.status = ?")
        args.append(status)
    if tag_id is not None:
        where.append(f"{table}.id IN (SELECT meeting_id FROM meeting_tags WHERE tag_id = ?)")
        args.append(tag_id)
    if started_from:
        where.append(f"{table}.started_at >= ?")
        args.append(started_from)
    if started_before:
        where.append(f"{table}.started_at < ?")
        args.append(started_before)
    return where, args


_MEETING_FIELDS = {
    "title",
    "started_at",
    "space",
    "ended_at",
    "language",
    "status",
    "engine",
    "label_speakers",
    "other_voices",
    "room_voices",
    "audio_dir",
    "audio_delete_after",
    "audio_deleted_at",
    "duration_ms",
    "labels_state",
    "labels_reason",
    "archived_at",
    "unarchived_at",
    "keep",
    "series_id",
    "type_id",
    "other_language",
}


# The same rule as api.labels_editable, in SQL: until the latest job is running its label step.
_LABELS_EDITABLE = """
    status = 'recording'
    OR (status != 'done' AND NOT EXISTS (SELECT 1 FROM jobs WHERE meeting_id = meetings.id))
    OR EXISTS (
        SELECT 1 FROM jobs j
        WHERE j.id = (SELECT MAX(id) FROM jobs WHERE meeting_id = meetings.id)
          AND j.kind = 'process' AND j.state != 'done'
          AND (j.step = 'transcribe' OR (j.step = 'label' AND j.state != 'running'))
    )
"""


def set_label_speakers(conn: sqlite3.Connection, meeting_id: int, on: bool) -> bool:
    """Set the switch only while it still decides, in one statement, so the worker cannot pass the
    label step between the check and the write. False when it was too late."""
    return _set_before_labelling(conn, meeting_id, "label_speakers", int(on))


def set_room_voices(conn: sqlite3.Connection, meeting_id: int, count: int | None) -> bool:
    """How many shared the microphone, with the same rule as set_label_speakers."""
    return _set_before_labelling(conn, meeting_id, "room_voices", count)


def _set_before_labelling(conn: sqlite3.Connection, meeting_id: int, column: str, value: int | None) -> bool:
    cursor = conn.execute(
        f"UPDATE meetings SET {column} = ? WHERE id = ? AND ({_LABELS_EDITABLE})", (value, meeting_id)
    )
    return cursor.rowcount == 1


def move_meetings_to_engine(conn: sqlite3.Connection, old: str, new: str) -> int:
    """Meetings still on the old default follow the new one. A meeting with unfinished work keeps its
    engine, so a queued job is not sent somewhere else than it was queued for."""
    _check_engine(new)
    cursor = conn.execute(
        "UPDATE meetings SET engine = ? WHERE engine = ? AND status != 'recording' AND NOT EXISTS"
        " (SELECT 1 FROM jobs j WHERE j.meeting_id = meetings.id AND j.state IN ('queued', 'running'))",
        (new, old),
    )
    return cursor.rowcount


def give_title(conn: sqlite3.Connection, meeting: Meeting, title: str) -> bool:
    """Give the meeting a title from its summary. False when it no longer has the one it was read with, as
    when the person wrote one meanwhile, also with the same words."""
    cursor = conn.execute(
        "UPDATE meetings SET title = ?, title_from_app = 1 WHERE id = ? AND title = ? AND title_from_app = ?",
        (title, meeting.id, meeting.title, int(meeting.title_from_app)),
    )
    return cursor.rowcount == 1


def update_meeting(conn: sqlite3.Connection, meeting_id: int, **fields) -> Meeting:
    unknown = set(fields) - _MEETING_FIELDS
    if unknown:
        raise ValueError(f"cannot update {sorted(unknown)}")
    if "engine" in fields:
        _check_engine(fields["engine"])
    if "space" in fields:
        _check_space(conn, fields["space"])
    if "title" in fields:
        # A person wrote it, see give_title.
        fields["title_from_app"] = 0
    if fields:
        sets = ", ".join(f"{k} = ?" for k in fields)
        conn.execute(f"UPDATE meetings SET {sets} WHERE id = ?", (*fields.values(), meeting_id))
    meeting = get_meeting(conn, meeting_id)
    if "started_at" in fields:
        _redate_action_items(conn, meeting)
    return meeting


def delete_meeting(conn: sqlite3.Connection, meeting_id: int, *, only_if_open: bool = False) -> bool:
    """False when no row went: the meeting was gone, or (only_if_open) a rule may no longer touch it."""
    # The cascade removes segments, summaries and the note, and their triggers the search rows.
    # The retention check sits in the same statement, so a job queued meanwhile keeps the meeting.
    sql = "DELETE FROM meetings AS m WHERE m.id = ?"
    if only_if_open:
        sql += f" AND {_RETENTION_OPEN}"
    return conn.execute(sql, (meeting_id,)).rowcount == 1


def revision(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT value FROM revision WHERE id = 1").fetchone()[0]


def meeting_ids(conn: sqlite3.Connection) -> set[int]:
    return {r[0] for r in conn.execute("SELECT id FROM meetings")}


def meetings_recording(conn: sqlite3.Connection) -> list[Meeting]:
    rows = conn.execute("SELECT * FROM meetings WHERE status = 'recording' ORDER BY id")
    return [_meeting(r) for r in rows]


def any_meeting_recording(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM meetings WHERE status = 'recording' LIMIT 1").fetchone() is not None


def meetings_with_audio_due(conn: sqlite3.Connection, now: str | None = None) -> list[Meeting]:
    """Meetings whose audio may go now; not those with a job that still has to read it."""
    rows = conn.execute(
        "SELECT * FROM meetings m WHERE audio_deleted_at IS NULL AND audio_delete_after IS NOT NULL"
        " AND audio_delete_after <= ?"
        " AND NOT EXISTS (SELECT 1 FROM jobs j WHERE j.meeting_id = m.id"
        " AND j.state IN ('queued', 'running') AND j.step IN ('transcribe', 'label'))",
        (now or now_iso(),),
    )
    return [_meeting(r) for r in rows]


# Retention

# Meetings no retention rule may touch: kept, recording or being processed, or with a job to run.
_RETENTION_OPEN = """
    m.keep = 0 AND m.status NOT IN ('recording', 'queued', 'processing')
    AND NOT EXISTS (SELECT 1 FROM jobs j WHERE j.meeting_id = m.id AND j.state IN ('queued', 'running'))
"""


def retention_candidates(conn: sqlite3.Connection) -> list[Meeting]:
    rows = conn.execute(f"SELECT m.* FROM meetings m WHERE {_RETENTION_OPEN} ORDER BY m.id")
    return [_meeting(r) for r in rows]


def meeting_count(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COUNT(*) FROM meetings").fetchone()[0]


def meeting_created_times(conn: sqlite3.Connection) -> list[str]:
    return [r[0] for r in conn.execute("SELECT created_at FROM meetings WHERE created_at IS NOT NULL")]


def archive_by_rule(conn: sqlite3.Connection, meeting_id: int, at: str) -> bool:
    """In one statement with the checks, so a job queued meanwhile keeps the meeting as it is."""
    cursor = conn.execute(
        f"UPDATE meetings AS m SET archived_at = ? WHERE m.id = ? AND m.archived_at IS NULL"
        f" AND m.unarchived_at IS NULL AND {_RETENTION_OPEN}",
        (at, meeting_id),
    )
    return cursor.rowcount == 1


RETENTION_RUNS_KEPT = 30
# The languages a person uses are those of this share of their last meetings, and of more than one.
LAST_MEETINGS = 20
USUAL_SHARE = 0.2
USUAL_MEETINGS = 2


def add_retention_run(
    conn: sqlite3.Connection,
    *,
    ran_at: str,
    outcome: str,
    archived: int,
    deleted: int,
    reason: str | None,
    would_delete: int | None = None,
    meeting_count: int | None = None,
) -> None:
    conn.execute(
        "INSERT INTO retention_runs (ran_at, outcome, archived, deleted, reason, would_delete, meeting_count)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (ran_at, outcome, archived, deleted, reason, would_delete, meeting_count),
    )
    conn.execute(
        "DELETE FROM retention_runs WHERE id NOT IN (SELECT id FROM retention_runs ORDER BY id DESC LIMIT ?)",
        (RETENTION_RUNS_KEPT,),
    )


def last_trusted_retention_run_at(conn: sqlite3.Connection) -> str | None:
    """When the last run that got past the clock check ran: a skipped or failed run may have had the
    wrong time, and must not make a wrong clock look right."""
    row = conn.execute(
        "SELECT ran_at FROM retention_runs WHERE outcome IN ('done', 'skipped_too_many', 'copy_failed')"
        " ORDER BY id DESC LIMIT 1"
    ).fetchone()
    return row[0] if row else None


def last_retention_run(conn: sqlite3.Connection) -> RetentionRun | None:
    row = conn.execute("SELECT * FROM retention_runs ORDER BY id DESC LIMIT 1").fetchone()
    return RetentionRun(**dict(row)) if row else None


# Transcript


def replace_segments(
    conn: sqlite3.Connection, meeting_id: int, segments: list[Segment], *, track: str | None = None
) -> None:
    """Replace the meeting's segments (or one track's), creating speakers for new labels."""
    with transaction(conn):
        # Deleted after the new ones are in, as SQLite gives the ids of the last lines out again: an answer
        # that points to an old line would then point to a new one.
        last = conn.execute("SELECT COALESCE(MAX(id), 0) FROM segments").fetchone()[0]
        speaker_ids = {
            r["label"]: r["id"]
            for r in conn.execute("SELECT id, label FROM speakers WHERE meeting_id = ?", (meeting_id,))
        }
        for s in segments:
            if s.speaker and s.speaker not in speaker_ids:
                cur = conn.execute(
                    "INSERT INTO speakers (meeting_id, label, is_me) VALUES (?, ?, ?)",
                    (meeting_id, s.speaker, int(s.speaker == ME_LABEL)),
                )
                speaker_ids[s.speaker] = cur.lastrowid
            conn.execute(
                "INSERT INTO segments (meeting_id, speaker_id, start_ms, end_ms, text, track, words)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (meeting_id, speaker_ids.get(s.speaker), s.start_ms, s.end_ms, s.text, s.track, s.words),
            )
        old = "DELETE FROM segments WHERE meeting_id = ? AND id <= ?"
        if track:
            conn.execute(f"{old} AND track = ?", (meeting_id, last, track))
        else:
            conn.execute(old, (meeting_id, last))


def get_segments(
    conn: sqlite3.Connection, meeting_id: int, *, track: str | None = None, raw_labels: bool = False
) -> list[Segment]:
    """Segments in time order. speaker is the display name when renamed, and says which track it is for a line
    that nobody was put to yet. With raw_labels it is the label as stored, if any."""
    speaker = "p.label" if raw_labels else "COALESCE(p.display_name, p.label)"
    sql = (
        f"SELECT s.id, s.start_ms, s.end_ms, s.text, s.track, s.words, {speaker} AS speaker"
        " FROM segments s LEFT JOIN speakers p ON p.id = s.speaker_id WHERE s.meeting_id = ?"
    )
    args: tuple = (meeting_id,)
    if track:
        sql, args = sql + " AND s.track = ?", (meeting_id, track)
    segments = [Segment(**dict(r)) for r in conn.execute(sql + " ORDER BY s.start_ms, s.id", args)]
    return segments if raw_labels else with_track_labels(segments)


def last_line(conn: sqlite3.Connection, meeting_id: int, track: Track) -> Segment | None:
    """The line of a track that begins last, without its speaker."""
    row = conn.execute(
        "SELECT id, start_ms, end_ms, text, track, words FROM segments WHERE meeting_id = ? AND track = ?"
        " ORDER BY start_ms DESC, id DESC LIMIT 1",
        (meeting_id, track),
    ).fetchone()
    return Segment(**dict(row)) if row else None


def live_transcript(conn: sqlite3.Connection, meeting_id: int) -> LiveTranscript | None:
    row = conn.execute(
        "SELECT state, mic_ms, system_ms, busy, keeps_up FROM live_transcripts WHERE meeting_id = ?",
        (meeting_id,),
    ).fetchone()
    if row is None:
        return None
    return LiveTranscript(**(dict(row) | {k: bool(row[k]) for k in ("busy", "keeps_up")}))


def _live_row(conn: sqlite3.Connection, meeting_id: int) -> None:
    # Nothing for a meeting that was deleted meanwhile.
    conn.execute(
        "INSERT OR IGNORE INTO live_transcripts (meeting_id) SELECT id FROM meetings WHERE id = ?",
        (meeting_id,),
    )


def set_live_busy(conn: sqlite3.Connection, meeting_id: int, busy: bool) -> None:
    with transaction(conn):
        _live_row(conn, meeting_id)
        conn.execute("UPDATE live_transcripts SET busy = ? WHERE meeting_id = ?", (int(busy), meeting_id))


def add_live_segments(
    conn: sqlite3.Connection, meeting_id: int, track: Track, segments: list[Segment], done_ms: int
) -> None:
    """Lines of a running recording, and how far its track is done with them, in one transaction."""
    column = {"mic": "mic_ms", "system": "system_ms"}[track]
    with transaction(conn):
        _live_row(conn, meeting_id)
        conn.executemany(
            "INSERT INTO segments (meeting_id, start_ms, end_ms, text, track, words)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            [(meeting_id, s.start_ms, s.end_ms, s.text, track, s.words) for s in segments],
        )
        conn.execute(f"UPDATE live_transcripts SET {column} = ? WHERE meeting_id = ?", (done_ms, meeting_id))
        _drop_newest(conn, meeting_id, track, 0, done_ms)
        if segments:
            conn.execute("UPDATE revision SET value = value + 1 WHERE id = 1")


def set_live_newest(
    conn: sqlite3.Connection,
    meeting_id: int,
    track: Track,
    lines: list[Segment],
    span_ms: tuple[int, int],
    *,
    keeps_up: bool,
) -> None:
    """The newest words of a running recording, in place of those in the same span of the track. They
    change too often for the revision: the state snapshot carries them."""
    with transaction(conn):
        _live_row(conn, meeting_id)
        conn.execute("UPDATE live_transcripts SET keeps_up = ? WHERE meeting_id = ?", (keeps_up, meeting_id))
        _drop_newest(conn, meeting_id, track, *span_ms)
        # Nothing when the recording was stopped, or the meeting deleted, while they were written.
        conn.executemany(
            "INSERT INTO live_newest (meeting_id, track, start_ms, end_ms, text)"
            " SELECT id, ?, ?, ?, ? FROM meetings WHERE id = ? AND status = 'recording'",
            [(track, s.start_ms, s.end_ms, s.text, meeting_id) for s in lines],
        )


def _drop_newest(conn: sqlite3.Connection, meeting_id: int, track: Track, from_ms: int, to_ms: int) -> None:
    # A line belongs to the span its middle is in: the model moves the ends a little each time.
    conn.execute(
        "DELETE FROM live_newest WHERE meeting_id = ? AND track = ?"
        " AND (start_ms + end_ms) / 2 BETWEEN ? AND ?",
        (meeting_id, track, from_ms, to_ms),
    )


def live_newest(conn: sqlite3.Connection, meeting_id: int) -> list[Segment]:
    return [
        Segment(**dict(row))
        for row in conn.execute(
            "SELECT start_ms, end_ms, text, track FROM live_newest WHERE meeting_id = ?"
            " ORDER BY start_ms, rowid",
            (meeting_id,),
        )
    ]


def end_live_transcript(conn: sqlite3.Connection, meeting_id: int) -> None:
    """No more live work on this recording. What it wrote stays, and the transcribe step goes on from it."""
    with transaction(conn):
        _live_row(conn, meeting_id)
        conn.execute(
            "UPDATE live_transcripts SET state = 'off', busy = 0 WHERE meeting_id = ?", (meeting_id,)
        )
        conn.execute("DELETE FROM live_newest WHERE meeting_id = ?", (meeting_id,))


def write_again_in(conn: sqlite3.Connection, meeting_id: int, language: str) -> None:
    """The running recording turned out to be in another language: its lines go, to be written again from
    the start."""
    with transaction(conn):
        update_meeting(conn, meeting_id, language=language)
        conn.execute("DELETE FROM segments WHERE meeting_id = ?", (meeting_id,))
        conn.execute("DELETE FROM live_newest WHERE meeting_id = ?", (meeting_id,))
        conn.execute(
            "UPDATE live_transcripts SET mic_ms = 0, system_ms = 0 WHERE meeting_id = ?", (meeting_id,)
        )
        conn.execute("UPDATE revision SET value = value + 1 WHERE id = 1")


def known_languages(conn: sqlite3.Connection, meeting_id: int) -> list[str]:
    """The languages of the person's last meetings, without this one, the most usual first. One that came
    up only now and then is left out: it may have been heard wrong."""
    rows = conn.execute(
        "SELECT language, COUNT(*) AS meetings FROM (SELECT language FROM meetings m"
        " WHERE language IS NOT NULL AND language != '' AND id != ? AND status = 'done'"
        # Without speech it has the default language.
        " AND EXISTS (SELECT 1 FROM segments WHERE meeting_id = m.id)"
        " ORDER BY started_at DESC LIMIT ?) GROUP BY language ORDER BY meetings DESC, language",
        (meeting_id, LAST_MEETINGS),
    ).fetchall()
    total = sum(row["meetings"] for row in rows)
    least = max(USUAL_MEETINGS, USUAL_SHARE * total)
    return [row["language"] for row in rows if row["meetings"] >= least]


def forget_live_transcript(conn: sqlite3.Connection, meeting_id: int) -> None:
    """The next transcription of the meeting is of the whole recording."""
    conn.execute("DELETE FROM live_transcripts WHERE meeting_id = ?", (meeting_id,))


def list_speakers(conn: sqlite3.Connection, meeting_id: int) -> list[Speaker]:
    rows = conn.execute(
        "SELECT label, display_name, is_me, added, EXISTS"
        " (SELECT 1 FROM segments s WHERE s.speaker_id = speakers.id AND s.track = 'mic') AS on_mic"
        " FROM speakers WHERE meeting_id = ? ORDER BY is_me DESC, label",
        (meeting_id,),
    )
    return [
        Speaker(r["label"], r["display_name"], bool(r["is_me"]), bool(r["added"]), bool(r["on_mic"]))
        for r in rows
    ]


def _speaker_named(conn: sqlite3.Connection, meeting_id: int, name: str) -> sqlite3.Row | None:
    rows = conn.execute(
        "SELECT id, label, is_me, COALESCE(display_name, label) AS name FROM speakers"
        " WHERE meeting_id = ? ORDER BY is_me DESC, added, id",
        (meeting_id,),
    )
    return next((r for r in rows if r["name"].casefold() == name.casefold()), None)


def add_speaker(conn: sqlite3.Connection, meeting_id: int, name: str) -> Speaker:
    """Add someone who was in the meeting without lines of their own. ValueError when the meeting
    already has someone of that name."""
    if _speaker_named(conn, meeting_id, name) is not None:
        raise ValueError("the meeting already has someone of that name")
    taken = {r[0] for r in conn.execute("SELECT label FROM speakers WHERE meeting_id = ?", (meeting_id,))}
    label = next(f"Added {n}" for n in itertools.count(1) if f"Added {n}" not in taken)
    conn.execute(
        "INSERT INTO speakers (meeting_id, label, display_name, added) VALUES (?, ?, ?, 1)",
        (meeting_id, label, name),
    )
    return next(s for s in list_speakers(conn, meeting_id) if s.label == label)


def rename_speaker(
    conn: sqlite3.Connection, meeting_id: int, label: str, display_name: str | None, *, busy: bool = False
) -> Speaker:
    """Set the name shown for a speaker; None goes back to the label. A name another speaker of the
    meeting has makes the two one: the lines go to the one that had the name (the user's own speaker
    always stays), and that one is returned. ValueError when that would take "others" along, whose
    lines are everyone not told apart, or while the meeting is busy with a job that rewrites the
    speakers. The label of the one that is gone stays known as the one that stays. A label only the
    meeting's texts still have (see mentioned_labels) can be given to someone in the meeting."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute(
            "SELECT id, label, is_me FROM speakers WHERE meeting_id = ? AND label = ?", (meeting_id, label)
        ).fetchone()
        other = _speaker_named(conn, meeting_id, display_name) if display_name else None
        if display_name and display_name.casefold() == ME_LABEL:
            # What the user is called without a name: it says who it is, also when they have one.
            own = conn.execute(
                "SELECT id, label, is_me, display_name FROM speakers WHERE meeting_id = ? AND is_me = 1",
                (meeting_id,),
            ).fetchone()
            if own is not None:
                other = own
                display_name = None if own["label"] == label else own["display_name"]
        if row is None:
            if all(m.label != label for m in mentioned_labels(conn, meeting_id)):
                raise KeyError(f"speaker {label!r}")
            if other is None or other["label"] == OTHERS_LABEL:
                raise ValueError("choose someone who is in the meeting")
            _set_alias(conn, meeting_id, label, other["id"])
            kept = other["id"]
        elif other is not None and other["id"] != row["id"]:
            if OTHERS_LABEL in (label, other["label"]):
                raise ValueError("“others” cannot be made one with someone else")
            if busy:
                raise ValueError("the meeting is being processed; try again when it is done")
            keep, gone = (row, other) if row["is_me"] else (other, row)
            _make_one(conn, meeting_id, keep["id"], gone["id"], gone["label"])
            # The one that stays now has lines, whether or not it was added by hand.
            conn.execute(
                "UPDATE speakers SET display_name = ?, added = added AND NOT EXISTS"
                " (SELECT 1 FROM segments WHERE speaker_id = speakers.id) WHERE id = ?",
                (display_name, keep["id"]),
            )
            kept = keep["id"]
        else:
            conn.execute("UPDATE speakers SET display_name = ? WHERE id = ?", (display_name, row["id"]))
            kept = row["id"]
        conn.execute("COMMIT")
    except Exception:
        rollback(conn)
        raise
    kept_label = conn.execute("SELECT label FROM speakers WHERE id = ?", (kept,)).fetchone()[0]
    return next(s for s in list_speakers(conn, meeting_id) if s.label == kept_label)


def _make_one(conn: sqlite3.Connection, meeting_id: int, keep: int, gone: int, gone_label: str) -> None:
    """Give one speaker the lines of another, who is removed. Texts that speak of that one mean the first."""
    conn.execute("UPDATE segments SET speaker_id = ? WHERE speaker_id = ?", (keep, gone))
    conn.execute("UPDATE speaker_aliases SET speaker_id = ? WHERE speaker_id = ?", (keep, gone))
    _set_alias(conn, meeting_id, gone_label, keep)
    conn.execute("DELETE FROM speakers WHERE id = ?", (gone,))


def _set_alias(conn: sqlite3.Connection, meeting_id: int, label: str, speaker_id: int) -> None:
    conn.execute(
        "INSERT INTO speaker_aliases (meeting_id, label, speaker_id) VALUES (?, ?, ?)"
        " ON CONFLICT (meeting_id, label) DO UPDATE SET speaker_id = excluded.speaker_id",
        (meeting_id, label, speaker_id),
    )


def _aliases(conn: sqlite3.Connection, meeting_id: int) -> dict[str, str]:
    """Labels made one with someone else, and what is shown for that one now."""
    rows = conn.execute(
        "SELECT a.label, COALESCE(p.display_name, p.label) AS name FROM speaker_aliases a"
        " JOIN speakers p ON p.id = a.speaker_id WHERE a.meeting_id = ?",
        (meeting_id,),
    )
    return {r["label"]: r["name"] for r in rows}


def own_name(conn: sqlite3.Connection) -> str | None:
    """The user's name as given in the latest meeting where they have one."""
    row = conn.execute(
        "SELECT p.display_name FROM speakers p JOIN meetings g ON g.id = p.meeting_id"
        " WHERE p.is_me = 1 AND p.display_name IS NOT NULL ORDER BY g.started_at DESC, g.id DESC LIMIT 1"
    ).fetchone()
    return row["display_name"] if row else None


# What the app itself calls someone, beside the names that people type.
_VOICE_LABEL = re.compile(r"(?:Speaker|Added) \d+")


def segments_by_name(conn: sqlite3.Connection, meeting_id: int) -> tuple[list[Segment], str | None]:
    """The segments with the user's own name on their lines, also in a meeting where they have none yet, and
    that name. They stay "me", without a name, when someone else in the meeting has it."""
    segments = get_segments(conn, meeting_id)
    speakers = list_speakers(conn, meeting_id)
    given = next((s.display_name for s in speakers if s.is_me and s.display_name), None)
    own = given or own_name(conn)
    if given or own is None:
        return segments, given
    if _speaker_named(conn, meeting_id, own) is not None:
        return segments, None
    return [replace(s, speaker=own) if s.speaker == ME_LABEL else s for s in segments], own


def others_who_spoke(conn: sqlite3.Connection, meeting_id: int) -> tuple[list[str], bool]:
    """The names of the others with lines in the meeting, who spoke first first, and whether there are also
    voices without a name. In an imported file the user is a voice like the others: known by their name, or
    maybe one of those without.
    Someone added by hand has no lines, so no engine was sent their name, as it would be with the title."""
    rows = conn.execute(
        "SELECT p.label, p.display_name AS name, p.is_me FROM speakers p"
        " JOIN segments s ON s.speaker_id = p.id AND s.meeting_id = p.meeting_id"
        " WHERE p.meeting_id = ? GROUP BY p.id ORDER BY MIN(s.start_ms), p.id",
        (meeting_id,),
    ).fetchall()
    own = (own_name(conn) or "").casefold()
    mine = [r for r in rows if r["is_me"] or (r["name"] or "").casefold() == own != ""]
    others = [r for r in rows if r not in mine]
    # "others" is everyone not told apart, so maybe only a line of someone who has a name.
    unnamed = sum(r["name"] is None and r["label"] != OTHERS_LABEL for r in others)
    return [r["name"] for r in others if r["name"]], unnamed > (0 if mine else 1)


def remember_own_name(conn: sqlite3.Connection, meeting_id: int, name: str) -> None:
    """The meeting's summary calls the user by this name, so that it is still them after they correct it or
    take it away."""
    row = conn.execute("SELECT id FROM speakers WHERE meeting_id = ? AND is_me = 1", (meeting_id,)).fetchone()
    if row is not None:
        _set_alias(conn, meeting_id, name, row["id"])


def own_names(conn: sqlite3.Connection, meeting_id: int | None = None) -> set[str]:
    """The names that summaries called the user by, of one meeting or of all."""
    rows = conn.execute(
        "SELECT a.label FROM speaker_aliases a JOIN speakers p ON p.id = a.speaker_id"
        " WHERE p.is_me = 1 AND (:id IS NULL OR a.meeting_id = :id)",
        {"id": meeting_id},
    )
    return {r["label"] for r in rows if not _VOICE_LABEL.fullmatch(r["label"])}


def list_people(conn: sqlite3.Connection) -> list[KnownPerson]:
    """Everyone named as a participant, once each whatever the case, those of the latest meeting first.
    The user counts under their latest name in meetings where they have none; voices without a name are
    left out, since "Speaker 1" is someone else in each meeting."""
    own = own_name(conn) or ME_LABEL
    rows = conn.execute(
        "SELECT p.display_name, p.is_me, g.id, g.title, g.started_at FROM speakers p"
        " JOIN meetings g ON g.id = p.meeting_id WHERE p.is_me = 1 OR p.display_name IS NOT NULL"
        " ORDER BY g.started_at DESC, g.id DESC, p.is_me DESC, p.id"
    )
    people: dict[str, KnownPerson] = {}
    for row in rows:
        name = (row["display_name"] or own).strip()
        person = people.setdefault(
            name.casefold(), KnownPerson(name, False, [], row["title"], row["started_at"])
        )
        person.is_me = person.is_me or bool(row["is_me"])
        if row["id"] not in person.meeting_ids:
            person.meeting_ids.append(row["id"])
    return list(people.values())


def speaker_names(conn: sqlite3.Connection, meeting_id: int) -> SpeakerNames:
    """What to show for the "Speaker N" labels in the meeting's summary, action items and other texts."""
    speakers = list_speakers(conn, meeting_id)
    me = next((s.display_name for s in speakers if s.is_me and s.display_name), None) or own_name(conn)
    # A speaker the meeting has now comes before an old label of the same number.
    names = _aliases(conn, meeting_id) | {s.label: s.display_name or s.label for s in speakers}
    others = {plain_hyphens(s.display_name).casefold() for s in speakers if s.display_name and not s.is_me}
    if me and plain_hyphens(me).casefold() not in others:
        # A voice that turned out to be the user is called what the user is called.
        names = {label: me if name == ME_LABEL else name for label, name in names.items()}
    earlier = frozenset(plain_hyphens(name).casefold() for name in own_names(conn, meeting_id)) - others
    return SpeakerNames(names, me, earlier)


def mentioned_labels(conn: sqlite3.Connection, meeting_id: int) -> list[MentionedLabel]:
    """The "Speaker N" labels in the latest summary and the action items that are no speaker of the
    meeting any more, each with who it is when that is known."""
    summary = latest_summary(conn, meeting_id)
    found = labels_in(summary.body_markdown) if summary else set()
    for row in conn.execute("SELECT task, owner FROM action_items WHERE meeting_id = ?", (meeting_id,)):
        found |= labels_in(row["task"]) | labels_in(row["owner"] or "")
    found -= {s.label for s in list_speakers(conn, meeting_id)}
    aliases = _aliases(conn, meeting_id)
    return [
        MentionedLabel(label, aliases.get(label))
        for label in sorted(found, key=lambda x: int(x.rsplit(" ", 1)[1]))
    ]


# Every text of a meeting that an engine wrote with the speaker labels of the time.
_LABELLED_TEXTS = """
SELECT body_markdown AS text FROM summaries WHERE meeting_id = :id
UNION ALL SELECT task || ' | ' || COALESCE(owner, '') FROM action_items WHERE meeting_id = :id
UNION ALL SELECT body_markdown || ' | ' || result_json FROM comparisons WHERE meeting_id = :id
UNION ALL SELECT answer_markdown FROM questions WHERE meeting_id = :id AND answer_markdown IS NOT NULL
UNION ALL SELECT body_markdown FROM code_insights WHERE meeting_id = :id AND body_markdown IS NOT NULL
UNION ALL SELECT text || ' | ' || COALESCE(person, '') FROM decision_versions WHERE meeting_id = :id
UNION ALL SELECT person || ' | ' || text FROM standup_found WHERE meeting_id = :id
UNION ALL SELECT person || ' | ' || text FROM standup_entries WHERE meeting_id = :id
"""


def used_labels(conn: sqlite3.Connection, meeting_id: int) -> set[str]:
    """Labels a new voice must not get: the meeting's texts, or someone it was made one with, have them."""
    used = set(_aliases(conn, meeting_id))
    for row in conn.execute(_LABELLED_TEXTS, {"id": meeting_id}):
        used |= labels_in(row["text"])
    return used


def remove_speaker(conn: sqlite3.Connection, meeting_id: int, label: str) -> int:
    """Put one speaker's lines back under "others" and remove the speaker with its name. The user's
    own speaker and "others" itself stay. Returns the number of lines changed."""
    row = conn.execute(
        "SELECT id, is_me FROM speakers WHERE meeting_id = ? AND label = ?", (meeting_id, label)
    ).fetchone()
    if row is None:
        raise KeyError("speaker")
    if row["is_me"] or label == OTHERS_LABEL:
        raise ValueError("that speaker cannot be removed")
    segment_ids = [
        r[0]
        for r in conn.execute(
            "SELECT id FROM segments WHERE meeting_id = ? AND speaker_id = ?", (meeting_id, row["id"])
        )
    ]
    set_segment_speakers(conn, meeting_id, dict.fromkeys(segment_ids, OTHERS_LABEL))
    # Someone added by hand has no lines to move, and is not cleared away as unused.
    conn.execute("DELETE FROM speakers WHERE id = ?", (row["id"],))
    return len(segment_ids)


def set_segment_speakers(
    conn: sqlite3.Connection, meeting_id: int, labels: dict[int, str], cut: Sequence[list[Segment]] = ()
) -> None:
    """Give segments (by id) a speaker label in place, creating speakers for new labels. Speakers no
    segment uses any more are removed, except the user's own. Text and ids stay, so the search index
    and links to lines are untouched. Only a line in cut is replaced by its pieces, each with its label:
    the first keeps the row, so a link to the line leads there."""
    with transaction(conn):
        speaker_ids = {
            r["label"]: r["id"]
            for r in conn.execute("SELECT id, label FROM speakers WHERE meeting_id = ?", (meeting_id,))
        }
        for label in dict.fromkeys([*labels.values(), *(p.speaker for pieces in cut for p in pieces)]):
            if label not in speaker_ids:
                cur = conn.execute(
                    "INSERT INTO speakers (meeting_id, label, is_me) VALUES (?, ?, ?)",
                    (meeting_id, label, int(label == ME_LABEL)),
                )
                speaker_ids[label] = cur.lastrowid
        for first, *rest in cut:
            changed = conn.execute(
                "UPDATE segments SET end_ms = ?, text = ?, words = ? WHERE id = ? AND meeting_id = ?",
                (first.end_ms, first.text, first.words, first.id, meeting_id),
            )
            if not changed.rowcount:
                continue
            conn.executemany(
                "INSERT INTO segments (meeting_id, speaker_id, start_ms, end_ms, text, track, words)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    (meeting_id, speaker_ids[p.speaker], p.start_ms, p.end_ms, p.text, p.track, p.words)
                    for p in rest
                ],
            )
        for segment_id, label in labels.items():
            conn.execute(
                "UPDATE segments SET speaker_id = ? WHERE id = ? AND meeting_id = ?",
                (speaker_ids[label], segment_id, meeting_id),
            )
        _delete_unused_speakers(conn, meeting_id)


def clear_speaker_labels(conn: sqlite3.Connection, meeting_id: int) -> int:
    """Put the call's lines back under "others" and the microphone's under "me", and remove the speakers
    that leaves unused. Returns the number of lines changed."""
    labels = {
        r["id"]: r["plain"]
        for r in conn.execute(
            "SELECT s.id, p.label, CASE s.track WHEN 'mic' THEN ? ELSE ? END AS plain"
            " FROM segments s LEFT JOIN speakers p ON p.id = s.speaker_id WHERE s.meeting_id = ?",
            (ME_LABEL, OTHERS_LABEL, meeting_id),
        )
        if r["label"] != r["plain"]
    }
    set_segment_speakers(conn, meeting_id, labels)
    return len(labels)


def set_own_speaker(conn: sqlite3.Connection, meeting_id: int, label: str) -> None:
    """Say that a voice on the microphone is the user: its lines become theirs. The user's name stays the
    user's. KeyError without such a speaker; ValueError when none of the speaker's lines are on the
    microphone."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        speakers = {
            r["label"]: r
            for r in conn.execute(
                "SELECT id, label, display_name FROM speakers WHERE meeting_id = ?", (meeting_id,)
            )
        }
        if label not in speakers:
            raise KeyError("speaker")
        voice, own = speakers[label], speakers.get(ME_LABEL)
        on_mic = conn.execute(
            "SELECT EXISTS (SELECT 1 FROM segments WHERE speaker_id = ? AND track = 'mic')", (voice["id"],)
        ).fetchone()[0]
        if label in (ME_LABEL, OTHERS_LABEL) or own is None or not on_mic:
            raise ValueError("only a voice heard on your microphone can be you")
        me = own["id"]
        _make_one(conn, meeting_id, me, voice["id"], label)
        if voice["display_name"]:
            # A name given to the voice was the user's all along. One they typed in any meeting comes first:
            # the name of the latest meeting is theirs everywhere.
            name = own["display_name"] or own_name(conn) or voice["display_name"]
            if own["display_name"] is None and name.casefold() == voice["display_name"].casefold():
                conn.execute(
                    "UPDATE speakers SET display_name = ? WHERE id = ?", (voice["display_name"], me)
                )
            _set_alias(conn, meeting_id, voice["display_name"], me)
        _delete_unused_speakers(conn, meeting_id)
        conn.execute("COMMIT")
    except Exception:
        rollback(conn)
        raise


def clear_own_speaker(conn: sqlite3.Connection, meeting_id: int) -> None:
    """Say that the user's lines are someone else's, when labelling took that one for the user. They go to a
    new speaker with a number nobody had, so a text that speaks of someone is not given the wrong person's
    name. The user stays in the meeting, with their name. ValueError when they have no lines on the
    microphone."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        row = conn.execute(
            "SELECT id FROM speakers WHERE meeting_id = ? AND is_me = 1 AND EXISTS"
            " (SELECT 1 FROM segments WHERE speaker_id = speakers.id AND track = 'mic')",
            (meeting_id,),
        ).fetchone()
        if row is None:
            raise ValueError("you have no lines from your microphone in this meeting")
        taken = used_labels(conn, meeting_id) | {s.label for s in list_speakers(conn, meeting_id)}
        numbers = (f"{SPEAKER_PREFIX}{n}" for n in itertools.count(1))
        fresh = next(number for number in numbers if number not in taken)
        other = conn.execute(
            "INSERT INTO speakers (meeting_id, label, is_me) VALUES (?, ?, 0)", (meeting_id, fresh)
        ).lastrowid
        conn.execute("UPDATE segments SET speaker_id = ? WHERE speaker_id = ?", (other, row["id"]))
        # What texts call the voice of those lines, a label or a name, is not the user any more.
        conn.execute("UPDATE speaker_aliases SET speaker_id = ? WHERE speaker_id = ?", (other, row["id"]))
        conn.execute("COMMIT")
    except Exception:
        rollback(conn)
        raise


def _delete_unused_speakers(conn: sqlite3.Connection, meeting_id: int) -> None:
    conn.execute(
        "DELETE FROM speakers WHERE meeting_id = ? AND is_me = 0 AND added = 0 AND id NOT IN"
        " (SELECT speaker_id FROM segments WHERE meeting_id = ? AND speaker_id IS NOT NULL)",
        (meeting_id, meeting_id),
    )


def has_meetings(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT EXISTS (SELECT 1 FROM meetings)").fetchone()[0] == 1


def has_transcript(conn: sqlite3.Connection, meeting_id: int) -> bool:
    """True when any segment holds text; the summarize step skips a meeting without."""
    rows = conn.execute("SELECT text FROM segments WHERE meeting_id = ?", (meeting_id,))
    return any(r[0].strip() for r in rows)


# Spaces

_SPACE_SELECT = (
    "SELECT s.key, s.name, s.export_dir,"
    " (SELECT COUNT(*) FROM meetings m WHERE m.space = s.key) AS meeting_count,"
    " (SELECT COUNT(*) FROM repos r WHERE r.space = s.key AND r.deleting = 0) AS repo_count"
    " FROM spaces s"
)
_NOT_KEY_CHARS = re.compile(r"[^a-z0-9]+")
MAX_SPACE_KEY_CHARS = 40


def _space(row: sqlite3.Row) -> Space:
    return Space(**dict(row))


def list_spaces(conn: sqlite3.Connection) -> list[Space]:
    """In the order they were added."""
    return [_space(r) for r in conn.execute(_SPACE_SELECT + " ORDER BY s.created_at, s.rowid")]


def get_space(conn: sqlite3.Connection, key: str) -> Space:
    row = conn.execute(_SPACE_SELECT + " WHERE s.key = ?", (key,)).fetchone()
    if row is None:
        raise KeyError("space")  # not the key: it is made from a name the person chose
    return _space(row)


def space_or_first(conn: sqlite3.Connection, key: str) -> str:
    """The key when that space exists, else the first space: a default_space setting can name a space
    that is gone."""
    if conn.execute("SELECT 1 FROM spaces WHERE key = ?", (key,)).fetchone():
        return key
    return list_spaces(conn)[0].key


def create_space(conn: sqlite3.Connection, name: str) -> Space:
    """Raises sqlite3.IntegrityError when the name exists already, in any letter case."""
    base = _NOT_KEY_CHARS.sub("-", name.lower()).strip("-")[: MAX_SPACE_KEY_CHARS - 4] or "space"
    conn.execute("BEGIN IMMEDIATE")
    try:
        # "all" is what a filter over every space is called.
        taken = {r["key"] for r in conn.execute("SELECT key FROM spaces")} | {"all"}
        key = next(k for k in (base, *(f"{base}-{n}" for n in range(2, 1000))) if k not in taken)
        conn.execute("INSERT INTO spaces (key, name, created_at) VALUES (?, ?, ?)", (key, name, now_iso()))
    except BaseException:
        rollback(conn)
        raise
    conn.execute("COMMIT")
    return get_space(conn, key)


def update_space(conn: sqlite3.Connection, key: str, **fields) -> Space:
    """Raises sqlite3.IntegrityError when the new name exists already."""
    unknown = set(fields) - {"name", "export_dir"}
    if unknown:
        raise ValueError(f"cannot update {sorted(unknown)}")
    get_space(conn, key)
    if fields:
        assignments = ", ".join(f"{name} = ?" for name in fields)
        conn.execute(f"UPDATE spaces SET {assignments} WHERE key = ?", (*fields.values(), key))
    return get_space(conn, key)


def delete_space(conn: sqlite3.Connection, key: str, move_to: str) -> int:
    """Removes the space after moving its meetings and repos to move_to, and returns how many meetings
    moved. KeyError when either is missing, ValueError when they are the same."""
    if key == move_to:
        raise ValueError("a space cannot move its meetings to itself")
    conn.execute("BEGIN IMMEDIATE")
    try:
        get_space(conn, key)
        get_space(conn, move_to)
        # The matches were made against the old space's repos only.
        conn.execute("DELETE FROM code_match_runs WHERE space = ?", (key,))
        moved = conn.execute("UPDATE meetings SET space = ? WHERE space = ?", (move_to, key)).rowcount
        # changed_at: meetings already in move_to were matched without these repos.
        conn.execute(
            "UPDATE repos SET space = ?, changed_at = ? WHERE space = ?", (move_to, now_iso(), key)
        )
        conn.execute("DELETE FROM spaces WHERE key = ?", (key,))
    except BaseException:
        rollback(conn)
        raise
    conn.execute("COMMIT")
    return moved


# Tags


def _tag(row: sqlite3.Row) -> Tag:
    return Tag(row["id"], row["name"], row["color"], row["meeting_count"])


_TAG_SELECT = (
    "SELECT t.id, t.name, t.color, (SELECT COUNT(*) FROM meeting_tags m WHERE m.tag_id = t.id)"
    " AS meeting_count FROM tags t"
)


def create_tag(conn: sqlite3.Connection, name: str, color: str | None = None) -> Tag:
    """Raises sqlite3.IntegrityError when the name exists already, in any letter case."""
    cur = conn.execute("INSERT INTO tags (name, color) VALUES (?, ?)", (name, color))
    return get_tag(conn, cur.lastrowid)


def get_tag(conn: sqlite3.Connection, tag_id: int) -> Tag:
    row = conn.execute(_TAG_SELECT + " WHERE t.id = ?", (tag_id,)).fetchone()
    if row is None:
        raise KeyError(f"tag {tag_id}")
    return _tag(row)


def list_tags(conn: sqlite3.Connection) -> list[Tag]:
    return [_tag(r) for r in conn.execute(_TAG_SELECT + " ORDER BY t.name COLLATE NOCASE, t.id")]


def update_tag(conn: sqlite3.Connection, tag_id: int, **fields) -> Tag:
    unknown = set(fields) - {"name", "color"}
    if unknown:
        raise ValueError(f"cannot update {sorted(unknown)}")
    get_tag(conn, tag_id)
    if fields:
        sets = ", ".join(f"{k} = ?" for k in fields)
        conn.execute(f"UPDATE tags SET {sets} WHERE id = ?", (*fields.values(), tag_id))
    return get_tag(conn, tag_id)


def delete_tag(conn: sqlite3.Connection, tag_id: int) -> bool:
    return conn.execute("DELETE FROM tags WHERE id = ?", (tag_id,)).rowcount > 0


def add_meeting_tag(conn: sqlite3.Connection, meeting_id: int, tag_id: int) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO meeting_tags (meeting_id, tag_id) VALUES (?, ?)", (meeting_id, tag_id)
    )


def remove_meeting_tag(conn: sqlite3.Connection, meeting_id: int, tag_id: int) -> None:
    conn.execute("DELETE FROM meeting_tags WHERE meeting_id = ? AND tag_id = ?", (meeting_id, tag_id))


def tags_by_meeting(conn: sqlite3.Connection, meeting_ids: list[int]) -> dict[int, list[Tag]]:
    found: dict[int, list[Tag]] = {i: [] for i in meeting_ids}
    if not meeting_ids:
        return found
    # json_each takes any number of ids, so a long list needs no placeholder string.
    rows = conn.execute(
        "SELECT m.meeting_id, t.id, t.name, t.color,"
        " (SELECT COUNT(*) FROM meeting_tags c WHERE c.tag_id = t.id) AS meeting_count"
        " FROM meeting_tags m JOIN tags t ON t.id = m.tag_id"
        " WHERE m.meeting_id IN (SELECT value FROM json_each(?)) ORDER BY t.name COLLATE NOCASE, t.id",
        (json.dumps(meeting_ids),),
    )
    for r in rows:
        found[r["meeting_id"]].append(_tag(r))
    return found


# Notes, words, templates, summaries


def get_note(conn: sqlite3.Connection, meeting_id: int) -> str:
    row = conn.execute("SELECT body_markdown FROM notes WHERE meeting_id = ?", (meeting_id,)).fetchone()
    return row[0] if row else ""


def save_note(conn: sqlite3.Connection, meeting_id: int, body_markdown: str) -> None:
    conn.execute(
        "INSERT INTO notes (meeting_id, body_markdown, updated_at) VALUES (?, ?, ?)"
        " ON CONFLICT (meeting_id) DO UPDATE SET body_markdown = excluded.body_markdown,"
        " updated_at = excluded.updated_at",
        (meeting_id, body_markdown, now_iso()),
    )


def get_words(conn: sqlite3.Connection) -> list[str]:
    return [r[0] for r in conn.execute("SELECT word FROM words ORDER BY word")]


def set_words(conn: sqlite3.Connection, words: list[str]) -> None:
    with transaction(conn):
        conn.execute("DELETE FROM words")
        conn.executemany(
            "INSERT OR IGNORE INTO words (word) VALUES (?)", [(w.strip(),) for w in words if w.strip()]
        )


def seed_templates(conn: sqlite3.Connection) -> None:
    conn.executemany(
        "INSERT OR IGNORE INTO templates (name, kind, prompt) VALUES (?, ?, ?)", DEFAULT_TEMPLATES
    )
    name, kind, _ = DEFAULT_TEMPLATES[0]
    stored = conn.execute(
        "SELECT id, prompt FROM templates WHERE name = ? AND kind = ?", (name, kind)
    ).fetchone()
    if stored and hashlib.sha256(stored["prompt"].encode()).hexdigest() in EARLIER_SUMMARY_DEFAULTS:
        # An earlier version's default that nobody edited.
        conn.execute(
            "UPDATE templates SET prompt = ? WHERE id = ? AND prompt = ?",
            (DEFAULT_SUMMARY_TEMPLATE, stored["id"], stored["prompt"]),
        )
    # A standup series from before series had types.
    conn.execute(
        "UPDATE series SET type_id = (SELECT id FROM templates WHERE name = ?)"
        " WHERE kind = 'standup' AND type_id IS NULL",
        (STANDUP_TYPE,),
    )


def get_template(conn: sqlite3.Connection, kind: str) -> tuple[int, str]:
    """The first template of a kind, as (id, prompt). Seeds the defaults on first use."""
    seed_templates(conn)
    row = conn.execute(
        "SELECT id, prompt FROM templates WHERE kind = ? ORDER BY id LIMIT 1", (kind,)
    ).fetchone()
    return row["id"], row["prompt"]


def list_templates(conn: sqlite3.Connection) -> list[Template]:
    rows = conn.execute("SELECT id, name, kind, prompt FROM templates ORDER BY id")
    return [Template(**dict(r)) for r in rows]


def get_template_by_id(conn: sqlite3.Connection, template_id: int) -> Template:
    row = conn.execute("SELECT id, name, kind, prompt FROM templates WHERE id = ?", (template_id,)).fetchone()
    if row is None:
        raise KeyError(f"template {template_id}")
    return Template(**dict(row))


def set_template_prompt(conn: sqlite3.Connection, template_id: int, prompt: str) -> Template:
    if conn.execute("UPDATE templates SET prompt = ? WHERE id = ?", (prompt, template_id)).rowcount == 0:
        raise KeyError(f"template {template_id}")
    return get_template_by_id(conn, template_id)


def default_prompt(name: str) -> str | None:
    return next((prompt for n, _, prompt in DEFAULT_TEMPLATES if n == name), None)


# The writer of a summary version the person edited; no engine has this name.
EDITED_ENGINE = "edited"


def add_summary(
    conn: sqlite3.Connection,
    meeting_id: int,
    *,
    engine: str,
    model: str,
    template_id: int | None,
    body_markdown: str,
    job_id: int | None = None,
    engine_display_name: str | None = None,
    destination: str | None = None,
    other_language: bool | None = None,
) -> Summary:
    """other_language: its instructions name another language than the meeting's; None leaves what the
    meeting has, as for an edit by hand."""
    with transaction(conn):
        # The template can be deleted while the engine writes; the summary is kept without it.
        cur = conn.execute(
            "INSERT INTO summaries (meeting_id, engine, model, template_id, job_id, body_markdown,"
            " created_at, engine_display_name, destination)"
            " VALUES (?, ?, ?, (SELECT id FROM templates WHERE id = ?), ?, ?, ?, ?, ?)",
            (
                meeting_id, engine, model, template_id, job_id, body_markdown, now_iso(),
                engine_display_name, destination,
            ),
        )
        if other_language is not None:
            update_meeting(conn, meeting_id, other_language=int(other_language))
    row = conn.execute("SELECT * FROM summaries WHERE id = ?", (cur.lastrowid,)).fetchone()
    summary = Summary(**dict(row))
    try:
        sync_action_items(conn, meeting_id, summary.id, body_markdown)
    except Exception as exc:
        # The summary is kept; the next start takes its items again (backfill_action_items).
        log.warning("meeting %d action items not taken: %s", meeting_id, type(exc).__name__)
    return summary


def rewrite_summary(conn: sqlite3.Connection, summary: Summary, body_markdown: str) -> Summary:
    """The same version with new text, for a version the person is still editing."""
    _read_what_was_read(conn, summary.meeting_id)
    with transaction(conn):
        conn.execute("UPDATE summaries SET body_markdown = ? WHERE id = ?", (body_markdown, summary.id))
        # What the list has of the old text says nothing about the new one. When taking the items fails, the
        # next start does it.
        conn.execute("DELETE FROM action_item_runs WHERE summary_id = ?", (summary.id,))
    try:
        sync_action_items(conn, summary.meeting_id, summary.id, body_markdown)
    except Exception as exc:
        log.warning("meeting %d action items not taken: %s", summary.meeting_id, type(exc).__name__)
    return get_summary(conn, summary.meeting_id, summary.id)


def latest_summary(conn: sqlite3.Connection, meeting_id: int) -> Summary | None:
    row = conn.execute(
        "SELECT * FROM summaries WHERE meeting_id = ? ORDER BY id DESC LIMIT 1", (meeting_id,)
    ).fetchone()
    return Summary(**dict(row)) if row else None


def list_summaries(conn: sqlite3.Connection, meeting_id: int) -> list[Summary]:
    rows = conn.execute("SELECT * FROM summaries WHERE meeting_id = ? ORDER BY id DESC", (meeting_id,))
    return [Summary(**dict(r)) for r in rows]


def get_summary(conn: sqlite3.Connection, meeting_id: int, summary_id: int) -> Summary:
    row = conn.execute(
        "SELECT * FROM summaries WHERE id = ? AND meeting_id = ?", (summary_id, meeting_id)
    ).fetchone()
    if row is None:
        raise KeyError(f"summary {summary_id}")
    return Summary(**dict(row))


def job_has_summary(conn: sqlite3.Connection, job_id: int) -> bool:
    return conn.execute("SELECT 1 FROM summaries WHERE job_id = ? LIMIT 1", (job_id,)).fetchone() is not None


# Notes from other people


def list_other_notes(conn: sqlite3.Connection, meeting_id: int) -> list[OtherNote]:
    """Oldest first, the order they were added in."""
    rows = conn.execute("SELECT * FROM other_notes WHERE meeting_id = ? ORDER BY id", (meeting_id,))
    return [OtherNote(**dict(r)) for r in rows]


def count_other_notes(conn: sqlite3.Connection, meeting_id: int) -> int:
    return conn.execute("SELECT COUNT(*) FROM other_notes WHERE meeting_id = ?", (meeting_id,)).fetchone()[0]


def get_other_note(conn: sqlite3.Connection, meeting_id: int, note_id: int) -> OtherNote:
    row = conn.execute(
        "SELECT * FROM other_notes WHERE id = ? AND meeting_id = ?", (note_id, meeting_id)
    ).fetchone()
    if row is None:
        raise KeyError(f"note {note_id}")
    return OtherNote(**dict(row))


def add_other_note(conn: sqlite3.Connection, meeting_id: int, author: str, body_markdown: str) -> OtherNote:
    now = now_iso()
    cur = conn.execute(
        "INSERT INTO other_notes (meeting_id, author, body_markdown, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?)",
        (meeting_id, author, body_markdown, now, now),
    )
    return get_other_note(conn, meeting_id, cur.lastrowid)


def update_other_note(conn: sqlite3.Connection, meeting_id: int, note_id: int, **fields) -> OtherNote:
    unknown = set(fields) - {"author", "body_markdown"}
    if unknown:
        raise ValueError(f"cannot update {sorted(unknown)}")
    get_other_note(conn, meeting_id, note_id)
    if fields:
        sets = ", ".join(f"{k} = ?" for k in fields)
        conn.execute(
            f"UPDATE other_notes SET {sets}, updated_at = ? WHERE id = ? AND meeting_id = ?",
            (*fields.values(), now_iso(), note_id, meeting_id),
        )
    return get_other_note(conn, meeting_id, note_id)


def delete_other_note(conn: sqlite3.Connection, meeting_id: int, note_id: int) -> bool:
    cur = conn.execute("DELETE FROM other_notes WHERE id = ? AND meeting_id = ?", (note_id, meeting_id))
    return cur.rowcount > 0


# Pictures in the notes

_PICTURE_COLUMNS = "id, meeting_id, mime, size_bytes, created_at"


def list_note_pictures(conn: sqlite3.Connection, meeting_id: int) -> list[NotePicture]:
    """Oldest first, the order they were added in. Without the bytes."""
    rows = conn.execute(
        f"SELECT {_PICTURE_COLUMNS} FROM note_pictures WHERE meeting_id = ? ORDER BY id", (meeting_id,)
    )
    return [NotePicture(**dict(r)) for r in rows]


def count_note_pictures(conn: sqlite3.Connection, meeting_id: int) -> int:
    row = conn.execute("SELECT COUNT(*) FROM note_pictures WHERE meeting_id = ?", (meeting_id,)).fetchone()
    return row[0]


def get_note_picture(conn: sqlite3.Connection, meeting_id: int, picture_id: int) -> tuple[NotePicture, bytes]:
    row = conn.execute(
        f"SELECT {_PICTURE_COLUMNS}, data FROM note_pictures WHERE id = ? AND meeting_id = ?",
        (picture_id, meeting_id),
    ).fetchone()
    if row is None:
        raise KeyError(f"picture {picture_id}")
    fields = dict(row)
    data = fields.pop("data")
    return NotePicture(**fields), bytes(data)


def add_note_picture(conn: sqlite3.Connection, meeting_id: int, mime: str, data: bytes) -> NotePicture:
    cur = conn.execute(
        "INSERT INTO note_pictures (meeting_id, mime, size_bytes, data, created_at) VALUES (?, ?, ?, ?, ?)",
        (meeting_id, mime, len(data), data, now_iso()),
    )
    return get_note_picture(conn, meeting_id, cur.lastrowid)[0]


def delete_note_picture(conn: sqlite3.Connection, meeting_id: int, picture_id: int) -> bool:
    cur = conn.execute("DELETE FROM note_pictures WHERE id = ? AND meeting_id = ?", (picture_id, meeting_id))
    return cur.rowcount > 0


# Comparisons


def add_comparison(
    conn: sqlite3.Connection,
    meeting_id: int,
    *,
    engine: str,
    model: str,
    template_id: int | None,
    result_json: str,
    draft_markdown: str,
    job_id: int | None = None,
    notes_hash: str | None = None,
    engine_display_name: str | None = None,
    destination: str | None = None,
    updated_from_id: int | None = None,
    choices_applied: str | None = None,
) -> Comparison:
    cur = conn.execute(
        "INSERT INTO comparisons (meeting_id, job_id, engine, model, template_id, result_json,"
        " generated_markdown, body_markdown, created_at, notes_hash, engine_display_name, destination,"
        " updated_from_id, choices_applied) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            meeting_id, job_id, engine, model, template_id, result_json, draft_markdown, draft_markdown,
            now_iso(), notes_hash, engine_display_name, destination, updated_from_id, choices_applied,
        ),
    )
    return get_comparison(conn, meeting_id, cur.lastrowid)


def add_updated_comparison(
    conn: sqlite3.Connection,
    base: Comparison,
    *,
    check: Callable[[], None],
    draft_markdown: str,
    choices_applied: str,
    engine: str,
    model: str,
    template_id: int | None,
    job_id: int | None,
    engine_display_name: str | None = None,
    destination: str | None = None,
) -> Comparison:
    """A new version with the base's comparison and a draft updated with choices. The base's choices
    as they are now come along, so the owner keeps choosing where they left off. `check` runs inside
    the write transaction and stops the write by raising."""
    with transaction(conn):
        check()
        added = add_comparison(
            conn,
            base.meeting_id,
            engine=engine,
            model=model,
            template_id=template_id,
            result_json=base.result_json,
            draft_markdown=draft_markdown,
            job_id=job_id,
            notes_hash=base.notes_hash,
            engine_display_name=engine_display_name,
            destination=destination,
            updated_from_id=base.id,
            choices_applied=choices_applied,
        )
        conn.execute(
            "INSERT INTO comparison_choices (comparison_id, disagreement, claim, picked, chosen_at)"
            " SELECT ?, disagreement, claim, picked, chosen_at FROM comparison_choices"
            " WHERE comparison_id = ?",
            (added.id, base.id),
        )
    return added


def comparison_choices(conn: sqlite3.Connection, comparison_id: int) -> dict[int, compare.Choice]:
    """The owner's choice per disagreement position: a claim position, several positions kept open,
    or None for "keep both"."""
    rows = conn.execute(
        "SELECT disagreement, claim, picked FROM comparison_choices WHERE comparison_id = ?",
        (comparison_id,),
    )
    return {r["disagreement"]: tuple(json.loads(r["picked"])) if r["picked"] else r["claim"] for r in rows}


def set_choices(conn: sqlite3.Connection, comparison_id: int, choices: Mapping[int, compare.Choice]) -> None:
    """Sets these choices and leaves the others; the caller checks them against the comparison."""
    conn.executemany(
        "INSERT INTO comparison_choices (comparison_id, disagreement, claim, picked, chosen_at)"
        " VALUES (?, ?, ?, ?, ?)"
        " ON CONFLICT (comparison_id, disagreement) DO UPDATE SET claim = excluded.claim,"
        " picked = excluded.picked, chosen_at = excluded.chosen_at"
        " WHERE claim IS NOT excluded.claim OR picked IS NOT excluded.picked",
        [
            (
                comparison_id,
                d,
                c if isinstance(c, int) else None,
                json.dumps(sorted(c)) if isinstance(c, tuple) else None,
                now_iso(),
            )
            for d, c in choices.items()
        ],
    )


def clear_choices(conn: sqlite3.Connection, comparison_id: int) -> int:
    return conn.execute("DELETE FROM comparison_choices WHERE comparison_id = ?", (comparison_id,)).rowcount


def comparison_suggestions(conn: sqlite3.Connection, comparison: Comparison) -> list[int | None]:
    """Per disagreement, the claim the transcript supports, as shown: only while a cited line is still
    there (a transcript made again since has other line ids)."""
    disagreements = json.loads(comparison.result_json)["disagreements"]
    refs = [ref for d in disagreements for ref in d["transcript"]["lines"]]
    found = segments_by_id(conn, comparison.meeting_id, refs)
    return [
        compare.suggested_claim([c["source"] for c in d["claims"]], d["transcript"]["supports"])
        if any(ref in found for ref in d["transcript"]["lines"])
        else None
        for d in disagreements
    ]


def get_comparison(conn: sqlite3.Connection, meeting_id: int, comparison_id: int) -> Comparison:
    row = conn.execute(
        "SELECT * FROM comparisons WHERE id = ? AND meeting_id = ?", (comparison_id, meeting_id)
    ).fetchone()
    if row is None:
        raise KeyError(f"comparison {comparison_id}")
    return Comparison(**dict(row))


def latest_comparison(conn: sqlite3.Connection, meeting_id: int) -> Comparison | None:
    row = conn.execute(
        "SELECT * FROM comparisons WHERE meeting_id = ? ORDER BY id DESC LIMIT 1", (meeting_id,)
    ).fetchone()
    return Comparison(**dict(row)) if row else None


def list_comparisons(conn: sqlite3.Connection, meeting_id: int) -> list[Comparison]:
    rows = conn.execute("SELECT * FROM comparisons WHERE meeting_id = ? ORDER BY id DESC", (meeting_id,))
    return [Comparison(**dict(r)) for r in rows]


def save_combined_draft(
    conn: sqlite3.Connection, meeting_id: int, comparison_id: int, body_markdown: str
) -> Comparison:
    cur = conn.execute(
        "UPDATE comparisons SET body_markdown = ?, edited_at = ? WHERE id = ? AND meeting_id = ?",
        (body_markdown, now_iso(), comparison_id, meeting_id),
    )
    if cur.rowcount == 0:
        raise KeyError(f"comparison {comparison_id}")
    return get_comparison(conn, meeting_id, comparison_id)


def notes_fingerprint(conn: sqlite3.Connection, meeting_id: int) -> str:
    others = [(n.id, n.author, n.body_markdown) for n in list_other_notes(conn, meeting_id)]
    return compare.notes_fingerprint(get_note(conn, meeting_id), others)


def draft_hash(comparison: Comparison) -> str:
    return hashlib.sha256(comparison.body_markdown.encode("utf-8")).hexdigest()


def compare_base(conn: sqlite3.Connection, job_id: int) -> tuple[int | None, str | None]:
    row = conn.execute(
        "SELECT compare_base_id, compare_base_draft FROM jobs WHERE id = ?", (job_id,)
    ).fetchone()
    return (row[0], row[1]) if row else (None, None)


def job_has_comparison(conn: sqlite3.Connection, job_id: int) -> bool:
    row = conn.execute("SELECT 1 FROM comparisons WHERE job_id = ? LIMIT 1", (job_id,)).fetchone()
    return row is not None


def segments_by_id(conn: sqlite3.Connection, meeting_id: int, segment_ids: list[int]) -> dict[int, Segment]:
    """This meeting's segments among the ids; ids of other meetings or of lines gone since are left out."""
    if not segment_ids:
        return {}
    rows = conn.execute(
        "SELECT s.id, s.start_ms, s.end_ms, s.text, s.track, COALESCE(p.display_name, p.label) AS speaker"
        " FROM segments s LEFT JOIN speakers p ON p.id = s.speaker_id"
        " WHERE s.meeting_id = ? AND s.id IN (SELECT value FROM json_each(?))",
        (meeting_id, json.dumps(segment_ids)),
    )
    return {r["id"]: Segment(**dict(r)) for r in rows}


# Questions


def _question(row: sqlite3.Row) -> Question:
    data = dict(row)
    data["citations"] = tuple(json.loads(data.pop("citations_json")))
    data["partial"] = bool(data["partial"])
    return Question(**data)


def add_question(conn: sqlite3.Connection, meeting_id: int, question: str, job_id: int) -> Question:
    cur = conn.execute(
        "INSERT INTO questions (meeting_id, job_id, question, created_at) VALUES (?, ?, ?, ?)",
        (meeting_id, job_id, question, now_iso()),
    )
    return get_question(conn, meeting_id, cur.lastrowid)


def get_question(conn: sqlite3.Connection, meeting_id: int, question_id: int) -> Question:
    row = conn.execute(
        "SELECT * FROM questions WHERE id = ? AND meeting_id = ?", (question_id, meeting_id)
    ).fetchone()
    if row is None:
        raise KeyError(f"question {question_id}")
    return _question(row)


def list_questions(conn: sqlite3.Connection, meeting_id: int) -> list[Question]:
    rows = conn.execute("SELECT * FROM questions WHERE meeting_id = ? ORDER BY id", (meeting_id,))
    return [_question(r) for r in rows]


def count_questions(conn: sqlite3.Connection, meeting_id: int) -> int:
    return conn.execute("SELECT COUNT(*) FROM questions WHERE meeting_id = ?", (meeting_id,)).fetchone()[0]


def question_for_job(conn: sqlite3.Connection, job_id: int) -> Question | None:
    row = conn.execute("SELECT * FROM questions WHERE job_id = ?", (job_id,)).fetchone()
    return _question(row) if row else None


def answer_question(
    conn: sqlite3.Connection,
    question_id: int,
    *,
    answer_markdown: str,
    citations: list[int],
    partial: bool,
    engine: str,
    model: str,
    engine_display_name: str | None = None,
    destination: str | None = None,
) -> None:
    conn.execute(
        "UPDATE questions SET state = 'answered', answer_markdown = ?, citations_json = ?, partial = ?,"
        " error = NULL, engine = ?, model = ?, engine_display_name = ?, destination = ?, answered_at = ?"
        " WHERE id = ?",
        (
            answer_markdown, json.dumps(citations), int(partial), engine, model, engine_display_name,
            destination, now_iso(), question_id,
        ),
    )


def fail_question(conn: sqlite3.Connection, job_id: int, error: str) -> None:
    conn.execute(
        "UPDATE questions SET state = 'failed', error = ? WHERE job_id = ? AND state = 'pending'",
        (error, job_id),
    )


def requeue_question(conn: sqlite3.Connection, question_id: int, job_id: int) -> None:
    conn.execute(
        "UPDATE questions SET state = 'pending', error = NULL, job_id = ? WHERE id = ?", (job_id, question_id)
    )


def delete_question(conn: sqlite3.Connection, meeting_id: int, question_id: int) -> bool:
    cur = conn.execute("DELETE FROM questions WHERE id = ? AND meeting_id = ?", (question_id, meeting_id))
    return cur.rowcount > 0


# Code insights


def _code_insight(row: sqlite3.Row) -> CodeInsight:
    data = dict(row)
    data["files"] = tuple(SentSnippet(**f) for f in json.loads(data.pop("files_json")))
    data["referenced"] = tuple(json.loads(data.pop("referenced_json")))
    data["nothing_found"] = bool(data["nothing_found"])
    data["partial"] = bool(data["partial"])
    return CodeInsight(**data)


def add_code_insight(
    conn: sqlite3.Connection, meeting_id: int, job_id: int, summary_id: int | None
) -> CodeInsight:
    cur = conn.execute(
        "INSERT INTO code_insights (meeting_id, job_id, summary_id, created_at) VALUES (?, ?, ?, ?)",
        (meeting_id, job_id, summary_id, now_iso()),
    )
    return get_code_insight(conn, meeting_id, cur.lastrowid)


def get_code_insight(conn: sqlite3.Connection, meeting_id: int, insight_id: int) -> CodeInsight:
    row = conn.execute(
        "SELECT * FROM code_insights WHERE id = ? AND meeting_id = ?", (insight_id, meeting_id)
    ).fetchone()
    if row is None:
        raise KeyError(f"code insights {insight_id}")
    return _code_insight(row)


def list_code_insights(conn: sqlite3.Connection, meeting_id: int) -> list[CodeInsight]:
    """Newest first."""
    rows = conn.execute("SELECT * FROM code_insights WHERE meeting_id = ? ORDER BY id DESC", (meeting_id,))
    return [_code_insight(r) for r in rows]


def count_code_insights(conn: sqlite3.Connection, meeting_id: int) -> int:
    row = conn.execute("SELECT COUNT(*) FROM code_insights WHERE meeting_id = ?", (meeting_id,)).fetchone()
    return row[0]


def code_insight_for_job(conn: sqlite3.Connection, job_id: int) -> CodeInsight | None:
    row = conn.execute("SELECT * FROM code_insights WHERE job_id = ?", (job_id,)).fetchone()
    return _code_insight(row) if row else None


def finish_code_insight(
    conn: sqlite3.Connection,
    insight_id: int,
    *,
    summary_id: int | None,
    body_markdown: str,
    nothing_found: bool,
    partial: bool,
    files: list[SentSnippet],
    referenced: list[str],
    engine: str,
    model: str,
    engine_display_name: str | None = None,
    destination: str | None = None,
    note: str | None = None,
) -> None:
    conn.execute(
        "UPDATE code_insights SET state = 'done', summary_id = ?, body_markdown = ?, nothing_found = ?,"
        " partial = ?, files_json = ?, referenced_json = ?, error = NULL, engine = ?, model = ?,"
        " engine_display_name = ?, destination = ?, note = ?, finished_at = ? WHERE id = ?",
        (
            summary_id, body_markdown, int(nothing_found), int(partial),
            json.dumps([asdict(f) for f in files]), json.dumps(referenced), engine, model,
            engine_display_name, destination, note, now_iso(), insight_id,
        ),
    )


def fail_code_insight(conn: sqlite3.Connection, job_id: int, error: str) -> None:
    conn.execute(
        "UPDATE code_insights SET state = 'failed', error = ?, finished_at = ?"
        " WHERE job_id = ? AND state = 'pending'",
        (error, now_iso(), job_id),
    )


def requeue_code_insight(
    conn: sqlite3.Connection, insight_id: int, job_id: int, summary_id: int | None
) -> None:
    conn.execute(
        "UPDATE code_insights SET state = 'pending', error = NULL, note = NULL, finished_at = NULL,"
        " job_id = ?, summary_id = ? WHERE id = ?",
        (job_id, summary_id, insight_id),
    )


def delete_code_insight(conn: sqlite3.Connection, meeting_id: int, insight_id: int) -> bool:
    cur = conn.execute("DELETE FROM code_insights WHERE id = ? AND meeting_id = ?", (insight_id, meeting_id))
    return cur.rowcount > 0


def rank_segments(conn: sqlite3.Connection, meeting_id: int, match: str, limit: int) -> list[int]:
    """This meeting's segment ids that match, best first."""
    rows = conn.execute(
        "SELECT g.id FROM segments_fts JOIN segments g ON g.id = segments_fts.rowid"
        " WHERE segments_fts MATCH ? AND g.meeting_id = ? ORDER BY bm25(segments_fts) LIMIT ?",
        (match, meeting_id, limit),
    )
    return [r[0] for r in rows]


# Exports


def get_export(conn: sqlite3.Connection, meeting_id: int, target: str, folder: str) -> ExportRecord | None:
    row = conn.execute(
        "SELECT meeting_id, target, folder, rel_path, sha256, exported_at FROM exports"
        " WHERE meeting_id = ? AND target = ? AND folder = ?",
        (meeting_id, target, folder),
    ).fetchone()
    return ExportRecord(**dict(row)) if row else None


def save_export(
    conn: sqlite3.Connection, meeting_id: int, target: str, folder: str, rel_path: str, sha256: str
) -> None:
    conn.execute(
        "INSERT INTO exports (meeting_id, target, folder, rel_path, sha256, exported_at)"
        " VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (meeting_id, target, folder) DO UPDATE SET"
        " rel_path = excluded.rel_path, sha256 = excluded.sha256, exported_at = excluded.exported_at",
        (meeting_id, target, folder, rel_path, sha256, now_iso()),
    )


def get_logseq_page(conn: sqlite3.Connection, meeting_id: int, graph: str) -> LogseqPageRecord | None:
    row = conn.execute(
        "SELECT meeting_id, graph, page_uuid, page_name, root_uuid, exported_at FROM logseq_pages"
        " WHERE meeting_id = ? AND graph = ?",
        (meeting_id, graph),
    ).fetchone()
    return LogseqPageRecord(**dict(row)) if row else None


def save_logseq_page(
    conn: sqlite3.Connection,
    meeting_id: int,
    graph: str,
    page_uuid: str,
    page_name: str,
    root_uuid: str | None,
) -> None:
    conn.execute(
        "INSERT INTO logseq_pages (meeting_id, graph, page_uuid, page_name, root_uuid, exported_at)"
        " VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (meeting_id, graph) DO UPDATE SET"
        " page_uuid = excluded.page_uuid, page_name = excluded.page_name, root_uuid = excluded.root_uuid,"
        " exported_at = excluded.exported_at",
        (meeting_id, graph, page_uuid, page_name, root_uuid, now_iso()),
    )


# Jobs


def enqueue_job(
    conn: sqlite3.Connection,
    meeting_id: int,
    *,
    step: str = STEPS[0],
    engine: str | None = None,
    kind: str = "process",
    with_summary: bool = False,
    compare_base: Comparison | None = None,
    destination: str | None = None,
    compare_choices: str | None = None,
    language: str | None = None,
    sound_from: str | None = None,
) -> Job:
    _check_engine(engine)
    base_id, base_draft = (compare_base.id, draft_hash(compare_base)) if compare_base else (None, None)
    cur = conn.execute(
        "INSERT INTO jobs (meeting_id, step, state, created_at, engine, kind, with_summary,"
        " compare_base_id, compare_base_draft, destination, compare_choices, language,"
        " sound_from) VALUES (?, ?, 'queued', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            meeting_id, step, now_iso(), engine, kind, int(with_summary), base_id, base_draft, destination,
            compare_choices, language, sound_from,
        ),
    )
    return get_job(conn, cur.lastrowid)


def delete_job(conn: sqlite3.Connection, job_id: int) -> None:
    conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))


def get_job(conn: sqlite3.Connection, job_id: int) -> Job:
    row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    if row is None:
        raise KeyError(f"job {job_id}")
    return _job(row)


_NOT_SIDE_JOB = f"kind NOT IN ({', '.join(repr(k) for k in SIDE_JOB_KINDS)})"


def latest_job(conn: sqlite3.Connection, meeting_id: int, *, with_side_jobs: bool = True) -> Job | None:
    """Without side jobs (questions, code insights): the meeting's own job, which they never hide."""
    row = conn.execute(
        f"SELECT * FROM jobs WHERE meeting_id = ? AND (? OR {_NOT_SIDE_JOB}) ORDER BY id DESC LIMIT 1",
        (meeting_id, int(with_side_jobs)),
    ).fetchone()
    return _job(row) if row else None


def latest_sound_job(conn: sqlite3.Connection, meeting_id: int) -> Job | None:
    """The latest job that got the meeting's sound back from a backup, or tried to."""
    row = conn.execute(
        "SELECT * FROM jobs WHERE meeting_id = ? AND sound_from IS NOT NULL ORDER BY id DESC LIMIT 1",
        (meeting_id,),
    ).fetchone()
    return _job(row) if row else None


def latest_jobs(conn: sqlite3.Connection, meeting_ids: list[int]) -> dict[int, Job]:
    """Each meeting's own latest job, leaving out side jobs."""
    if not meeting_ids:
        return {}
    rows = conn.execute(
        "SELECT * FROM jobs WHERE id IN (SELECT MAX(id) FROM jobs"
        f" WHERE meeting_id IN (SELECT value FROM json_each(?)) AND {_NOT_SIDE_JOB} GROUP BY meeting_id)",
        (json.dumps(meeting_ids),),
    )
    return {r["meeting_id"]: _job(r) for r in rows}


def active_jobs(conn: sqlite3.Connection) -> list[Job]:
    """Queued and running jobs, in the order the worker takes them."""
    rows = conn.execute(
        "SELECT * FROM jobs WHERE state IN ('running', 'queued') ORDER BY state = 'running' DESC, id"
    )
    return [_job(r) for r in rows]


def next_job(conn: sqlite3.Connection) -> Job | None:
    """The oldest unfinished job. A job left 'running' by a crash is picked up again at its step."""
    row = conn.execute(
        "SELECT * FROM jobs WHERE state IN ('running', 'queued')"
        " ORDER BY state = 'running' DESC, id LIMIT 1"
    ).fetchone()
    return _job(row) if row else None


def update_job(conn: sqlite3.Connection, job_id: int, **fields) -> Job:
    unknown = set(fields) - {"step", "state", "progress", "error", "attempts", "destination", "sound_copied"}
    if unknown:
        raise ValueError(f"cannot update {sorted(unknown)}")
    sets = ", ".join(f"{k} = ?" for k in fields)
    conn.execute(f"UPDATE jobs SET {sets} WHERE id = ?", (*fields.values(), job_id))
    return get_job(conn, job_id)


def start_job_attempt(conn: sqlite3.Connection, job_id: int) -> Job:
    conn.execute(
        "UPDATE jobs SET state = 'running', error = NULL, attempts = attempts + 1"
        " WHERE id = ? AND state IN ('queued', 'running')",
        (job_id,),
    )
    return get_job(conn, job_id)


def record_step_run(
    conn: sqlite3.Connection, job_id: int, step: str, started_at: str, seconds: float
) -> None:
    conn.execute(
        "INSERT INTO job_step_runs (job_id, step, started_at, seconds) VALUES (?, ?, ?, ?)",
        (job_id, step, started_at, seconds),
    )


def step_timings(conn: sqlite3.Connection, meeting_id: int) -> list[tuple[str, float]]:
    rows = conn.execute(
        "SELECT r.step, r.seconds FROM job_step_runs r JOIN jobs j ON j.id = r.job_id"
        " WHERE j.meeting_id = ? ORDER BY r.id",
        (meeting_id,),
    )
    return [(r["step"], r["seconds"]) for r in rows]


# Search


# Each index and the table its text comes from.
SEARCH_INDEXES = {
    "segments_fts": "segments",
    "summaries_fts": "summaries",
    "notes_fts": "notes",
    "other_notes_fts": "other_notes",
    "comparisons_fts": "comparisons",
}

# Only the latest summary and combined draft are searchable; earlier versions stay indexed so a new
# version is one insert.
_SEARCH_HITS = """
WITH hits (meeting_id, source, sort, ref_id, start_ms) AS (
  SELECT n.meeting_id, 'note', 0, n.meeting_id, NULL
    FROM notes_fts JOIN notes n ON n.meeting_id = notes_fts.rowid WHERE notes_fts MATCH ?
  UNION ALL
  SELECT o.meeting_id, 'other_note', 1, o.id, NULL
    FROM other_notes_fts JOIN other_notes o ON o.id = other_notes_fts.rowid WHERE other_notes_fts MATCH ?
  UNION ALL
  SELECT c.meeting_id, 'combined', 2, c.id, NULL
    FROM comparisons_fts JOIN comparisons c ON c.id = comparisons_fts.rowid
   WHERE comparisons_fts MATCH ?
     AND c.id = (SELECT MAX(l.id) FROM comparisons l WHERE l.meeting_id = c.meeting_id)
  UNION ALL
  SELECT s.meeting_id, 'summary', 3, s.id, NULL
    FROM summaries_fts JOIN summaries s ON s.id = summaries_fts.rowid
   WHERE summaries_fts MATCH ?
     AND s.id = (SELECT MAX(l.id) FROM summaries l WHERE l.meeting_id = s.meeting_id)
  UNION ALL
  SELECT g.meeting_id, 'transcript', 4, g.id, g.start_ms
    FROM segments_fts JOIN segments g ON g.id = segments_fts.rowid WHERE segments_fts MATCH ?
)
"""
_HIT_SOURCES = 5


def search(
    conn: sqlite3.Connection,
    match: str,
    *,
    space: str | None = None,
    tag_id: int | None = None,
    status: str | None = None,
    started_from: str | None = None,
    started_before: str | None = None,
    archived: ArchivedFilter = "include",
    limit: int = 20,
    offset: int = 0,
    hits_per_meeting: int = 5,
) -> SearchPage:
    """Meetings with a hit, newest first, and their first hits: own note, added notes, combined draft,
    summary, then transcript in time order. match is an FTS5 expression; build it with core.search,
    never from user text directly."""
    where, args = _meeting_filters(space, tag_id, status, started_from, started_before, archived, table="m")
    rows = conn.execute(
        _SEARCH_HITS
        + "SELECT m.*, COUNT(*) AS hit_count FROM hits h JOIN meetings m ON m.id = h.meeting_id"
        + (" WHERE " + " AND ".join(where) if where else "")
        + " GROUP BY m.id ORDER BY m.started_at DESC, m.id DESC",
        (*[match] * _HIT_SOURCES, *args),
    ).fetchall()
    page = rows[offset : offset + limit]
    counts = {r["id"]: r["hit_count"] for r in page}
    meetings = [_meeting({k: r[k] for k in r.keys() if k != "hit_count"}) for r in page]
    hits: dict[int, list[SearchHit]] = {m.id: [] for m in meetings}
    if meetings:
        found = conn.execute(
            _SEARCH_HITS
            + """
, ranked AS (
  SELECT h.*, ROW_NUMBER() OVER (
    PARTITION BY h.meeting_id ORDER BY h.sort, h.start_ms, h.ref_id
  ) AS n
  FROM hits h WHERE h.meeting_id IN (SELECT value FROM json_each(?))
)
SELECT r.meeting_id, r.source, r.ref_id, r.start_ms,
       CASE r.source WHEN 'transcript' THEN g.text WHEN 'summary' THEN s.body_markdown
                     WHEN 'other_note' THEN o.body_markdown WHEN 'combined' THEN c.body_markdown
                     ELSE n.body_markdown END AS text,
       COALESCE(p.display_name, p.label) AS speaker,
       o.author AS author
  FROM ranked r
  LEFT JOIN segments g ON r.source = 'transcript' AND g.id = r.ref_id
  LEFT JOIN speakers p ON p.id = g.speaker_id
  LEFT JOIN summaries s ON r.source = 'summary' AND s.id = r.ref_id
  LEFT JOIN notes n ON r.source = 'note' AND n.meeting_id = r.ref_id
  LEFT JOIN other_notes o ON r.source = 'other_note' AND o.id = r.ref_id
  LEFT JOIN comparisons c ON r.source = 'combined' AND c.id = r.ref_id
 WHERE r.n <= ?
 ORDER BY r.meeting_id, r.n
""",
            (*[match] * _HIT_SOURCES, json.dumps(list(hits)), hits_per_meeting),
        )
        for r in found:
            hits[r["meeting_id"]].append(SearchHit(**dict(r)))
    return SearchPage(
        total=len(rows),
        meetings=[(m, counts[m.id], hits[m.id]) for m in meetings],
    )


def check_search_index(conn: sqlite3.Connection) -> list[str]:
    """The search indexes that do not match their source tables; empty when all are in step."""
    broken: list[str] = []
    for name in SEARCH_INDEXES:
        try:
            # rank 1 compares the index with the source table, not only with itself.
            conn.execute(f"INSERT INTO {name} ({name}, rank) VALUES ('integrity-check', 1)")
        except sqlite3.DatabaseError:
            broken.append(name)
    return broken


def rebuild_search_index(conn: sqlite3.Connection) -> dict[str, int]:
    """Rebuilds every search index from its source table in one transaction. Returns rows per source."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        for name in SEARCH_INDEXES:
            conn.execute(f"INSERT INTO {name} ({name}) VALUES ('rebuild')")
        conn.execute("COMMIT")
    except Exception:
        rollback(conn)
        raise
    count = "SELECT COUNT(*) FROM {}"
    return {table: conn.execute(count.format(table)).fetchone()[0] for table in SEARCH_INDEXES.values()}


# Code index


_REPO_SELECT = """
SELECT r.id, r.path, r.name, r.space, r.created_at, r.index_state, r.index_error, r.last_indexed_at,
       r.skipped_count, r.truncated,
       (SELECT COUNT(*) FROM code_files f WHERE f.repo_id = r.id) AS file_count,
       (SELECT COUNT(*) FROM code_symbols s JOIN code_files f ON f.id = s.file_id WHERE f.repo_id = r.id)
         AS symbol_count,
       (SELECT COUNT(*) FROM code_chunks c JOIN code_files f ON f.id = c.file_id WHERE f.repo_id = r.id)
         AS chunk_count
  FROM repos r
 WHERE r.deleting = 0
"""


def _repo(row: sqlite3.Row) -> Repo:
    data = dict(row)
    data["truncated"] = bool(data["truncated"])
    return Repo(**data)


def add_repo(conn: sqlite3.Connection, *, path: str, name: str, space: str) -> Repo:
    """Raises sqlite3.IntegrityError when the path is linked already."""
    _check_space(conn, space)
    cur = conn.execute(
        "INSERT INTO repos (path, name, space, created_at) VALUES (?, ?, ?, ?)",
        (path, name, space, now_iso()),
    )
    return get_repo(conn, cur.lastrowid)


def get_repo(conn: sqlite3.Connection, repo_id: int) -> Repo:
    row = conn.execute(_REPO_SELECT + " AND r.id = ?", (repo_id,)).fetchone()
    if row is None:
        raise KeyError(f"repo {repo_id}")
    return _repo(row)


def list_repos(conn: sqlite3.Connection, *, space: str | None = None) -> list[Repo]:
    if space:
        rows = conn.execute(
            _REPO_SELECT + " AND r.space = ? ORDER BY r.name COLLATE NOCASE, r.id", (space,)
        )
    else:
        rows = conn.execute(_REPO_SELECT + " ORDER BY r.space DESC, r.name COLLATE NOCASE, r.id")
    return [_repo(r) for r in rows]


def count_repos(conn: sqlite3.Connection, space: str | None = None) -> int:
    if space is None:
        return conn.execute("SELECT COUNT(*) FROM repos WHERE deleting = 0").fetchone()[0]
    return conn.execute(
        "SELECT COUNT(*) FROM repos WHERE space = ? AND deleting = 0", (space,)
    ).fetchone()[0]


def mark_repo_deleting(conn: sqlite3.Connection, repo_id: int) -> bool:
    """Hide the repo, its index and its matches at once. False when there is no such repo."""
    cur = conn.execute("UPDATE repos SET deleting = 1 WHERE id = ? AND deleting = 0", (repo_id,))
    return cur.rowcount == 1


def repos_being_deleted(conn: sqlite3.Connection) -> list[int]:
    return [r[0] for r in conn.execute("SELECT id FROM repos WHERE deleting = 1 ORDER BY id")]


def delete_repo_files(conn: sqlite3.Connection, repo_id: int, limit: int) -> int:
    """Delete up to limit of a repo's files (their symbols, chunks and search rows cascade) in one
    short transaction. Returns how many went."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        cur = conn.execute(
            "DELETE FROM code_files WHERE id IN (SELECT id FROM code_files WHERE repo_id = ? LIMIT ?)",
            (repo_id, limit),
        )
        conn.execute("COMMIT")
    except BaseException:
        rollback(conn)
        raise
    return cur.rowcount


def drop_repo(conn: sqlite3.Connection, repo_id: int) -> None:
    # Last, once its files are gone: the cascade still takes its matches and any file a run added since.
    conn.execute("DELETE FROM repos WHERE id = ? AND deleting = 1", (repo_id,))


def claim_repo_index(conn: sqlite3.Connection, repo_id: int, *, stale_before: str) -> bool:
    """Mark the repo as being indexed, unless a run with a recent heartbeat holds it. One statement,
    so two processes cannot both claim it."""
    cur = conn.execute(
        "UPDATE repos SET index_state = 'indexing', index_error = NULL, index_heartbeat_at = ?"
        " WHERE id = ? AND deleting = 0 AND (index_state != 'indexing' OR index_heartbeat_at IS NULL"
        " OR index_heartbeat_at < ?)",
        (now_iso(), repo_id, stale_before),
    )
    return cur.rowcount == 1


def repo_heartbeat(conn: sqlite3.Connection, repo_id: int) -> None:
    conn.execute("UPDATE repos SET index_heartbeat_at = ? WHERE id = ?", (now_iso(), repo_id))


def finish_repo_index(
    conn: sqlite3.Connection,
    repo_id: int,
    *,
    state: str,
    error: str | None = None,
    skipped: int | None = None,
    truncated: bool | None = None,
    changed: bool = False,
) -> None:
    fields: dict[str, object] = {"index_state": state, "index_error": error, "index_heartbeat_at": None}
    if state == "ready":
        fields["last_indexed_at"] = now_iso()
    if changed:
        fields["changed_at"] = now_iso()
    if skipped is not None:
        fields["skipped_count"] = skipped
    if truncated is not None:
        fields["truncated"] = int(truncated)
    sets = ", ".join(f"{k} = ?" for k in fields)
    conn.execute(f"UPDATE repos SET {sets} WHERE id = ?", (*fields.values(), repo_id))


def code_file_states(conn: sqlite3.Connection, repo_id: int) -> dict[str, tuple[int, int, int, str]]:
    """Each indexed file's (id, size, mtime_ns, sha256), by relative path."""
    rows = conn.execute(
        "SELECT id, path, size, mtime_ns, sha256 FROM code_files WHERE repo_id = ?", (repo_id,)
    )
    return {r["path"]: (r["id"], r["size"], r["mtime_ns"], r["sha256"]) for r in rows}


def touch_code_file(conn: sqlite3.Connection, file_id: int, size: int, mtime_ns: int) -> None:
    conn.execute("UPDATE code_files SET size = ?, mtime_ns = ? WHERE id = ?", (size, mtime_ns, file_id))


def replace_code_file(
    conn: sqlite3.Connection,
    repo_id: int,
    path: str,
    *,
    size: int,
    mtime_ns: int,
    sha256: str,
    language: str | None,
    symbols: list[tuple[str, str, int]],
    chunks: list[tuple[int, int, str, str]],
) -> None:
    """Store one file's symbols (name, kind, line) and chunks (start, end, terms, text) in place of
    what was indexed for it. Run inside the caller's transaction."""
    conn.execute("DELETE FROM code_files WHERE repo_id = ? AND path = ?", (repo_id, path))
    cur = conn.execute(
        "INSERT INTO code_files (repo_id, path, size, mtime_ns, sha256, language) VALUES (?, ?, ?, ?, ?, ?)",
        (repo_id, path, size, mtime_ns, sha256, language),
    )
    file_id = cur.lastrowid
    conn.executemany(
        "INSERT INTO code_symbols (file_id, name, kind, line) VALUES (?, ?, ?, ?)",
        [(file_id, *s) for s in symbols],
    )
    conn.executemany(
        "INSERT INTO code_chunks (file_id, start_line, end_line, terms, text) VALUES (?, ?, ?, ?, ?)",
        [(file_id, *c) for c in chunks],
    )


def delete_code_files(conn: sqlite3.Connection, file_ids: list[int]) -> None:
    conn.execute(
        "DELETE FROM code_files WHERE id IN (SELECT value FROM json_each(?))", (json.dumps(file_ids),)
    )


_IN_REPOS = "f.repo_id IN (SELECT value FROM json_each(?))"


def code_chunk_count(conn: sqlite3.Connection, repo_ids: list[int]) -> int:
    return conn.execute(
        f"SELECT COUNT(*) FROM code_chunks c JOIN code_files f ON f.id = c.file_id WHERE {_IN_REPOS}",
        (json.dumps(repo_ids),),
    ).fetchone()[0]


def code_term_counts(conn: sqlite3.Connection, repo_ids: list[int], terms: dict[str, str]) -> dict[str, int]:
    """Chunks in these repos that hold each term. terms maps a term to its FTS5 MATCH string, which
    must come from core.code_match, never from user text directly."""
    counts: dict[str, int] = {}
    for term, match in terms.items():
        counts[term] = conn.execute(
            "SELECT COUNT(*) FROM code_chunks_fts JOIN code_chunks c ON c.id = code_chunks_fts.rowid"
            f" JOIN code_files f ON f.id = c.file_id WHERE code_chunks_fts MATCH ? AND {_IN_REPOS}",
            (match, json.dumps(repo_ids)),
        ).fetchone()[0]
    return counts


def code_candidates(
    conn: sqlite3.Connection, repo_ids: list[int], match: str, limit: int
) -> list[tuple[sqlite3.Row, list[Symbol]]]:
    """The chunks in these repos that best fit an FTS5 MATCH string (names weigh more than text), each
    with the symbols of its file in line order."""
    rows = conn.execute(
        "SELECT c.file_id, c.start_line, c.end_line, c.text, f.path, r.id AS repo_id, r.name AS repo_name"
        " FROM code_chunks_fts JOIN code_chunks c ON c.id = code_chunks_fts.rowid"
        " JOIN code_files f ON f.id = c.file_id JOIN repos r ON r.id = f.repo_id"
        f" WHERE code_chunks_fts MATCH ? AND {_IN_REPOS} AND r.deleting = 0"
        " ORDER BY bm25(code_chunks_fts, 4.0, 1.0) LIMIT ?",
        (match, json.dumps(repo_ids), limit),
    ).fetchall()
    file_ids = sorted({r["file_id"] for r in rows})
    symbols: dict[int, list[Symbol]] = {i: [] for i in file_ids}
    if file_ids:
        for s in conn.execute(
            "SELECT file_id, name, kind, line FROM code_symbols"
            " WHERE file_id IN (SELECT value FROM json_each(?)) ORDER BY file_id, line, id",
            (json.dumps(file_ids),),
        ):
            symbols[s["file_id"]].append(Symbol(s["name"], s["kind"], s["line"]))
    return [(r, symbols[r["file_id"]]) for r in rows]


def code_file_indexed(conn: sqlite3.Connection, repo_id: int, path: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM code_files f JOIN repos r ON r.id = f.repo_id"
        " WHERE f.repo_id = ? AND f.path = ? AND r.deleting = 0",
        (repo_id, path),
    ).fetchone() is not None


def code_snippet(
    conn: sqlite3.Connection, repo_id: int, path: str, line: int, *, context: int = 8, max_chars: int = 2000
) -> CodeSnippet | None:
    """Up to context lines either side of a line of an indexed file, read from the index (not from the
    file), cut to max_chars. None when the file is not in the index."""
    first, last = max(1, line - context), line + context
    rows = conn.execute(
        "SELECT c.start_line, c.text FROM code_chunks c JOIN code_files f ON f.id = c.file_id"
        " WHERE f.repo_id = ? AND f.path = ? AND c.end_line >= ? AND c.start_line <= ? ORDER BY c.start_line",
        (repo_id, path, first, last),
    ).fetchall()
    lines: dict[int, str] = {}
    for r in rows:
        for offset, text in enumerate(r["text"].split("\n")):
            if first <= r["start_line"] + offset <= last:
                lines[r["start_line"] + offset] = text
    if not lines:
        return None
    start = min(lines)
    kept: list[str] = []
    size = 0
    for number in range(start, max(lines) + 1):
        text = lines.get(number, "")
        size += len(text) + 1
        if size > max_chars and kept:
            break
        kept.append(text[:max_chars])
    return CodeSnippet(repo_id, path, start, start + len(kept) - 1, "\n".join(kept))


def save_code_matches(
    conn: sqlite3.Connection,
    meeting_id: int,
    *,
    summary_id: int | None,
    space: str,
    topic_count: int,
    matches: list[StoredCodeMatch],
) -> None:
    """Replace the meeting's matches in one transaction."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("DELETE FROM code_match_runs WHERE meeting_id = ?", (meeting_id,))
        conn.execute(
            "INSERT INTO code_match_runs (meeting_id, summary_id, space, computed_at, topic_count)"
            " VALUES (?, ?, ?, ?, ?)",
            (meeting_id, summary_id, space, now_iso(), topic_count),
        )
        conn.executemany(
            "INSERT INTO code_matches (meeting_id, topic_index, topic, topic_kind, repo_id, path, symbol,"
            " symbol_kind, line, score) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (meeting_id, m.topic_index, m.topic, m.topic_kind, m.repo_id, m.path, m.symbol,
                 m.symbol_kind, m.line, m.score)
                for m in matches
            ],
        )
        conn.execute("COMMIT")
    except Exception:
        rollback(conn)
        raise


def get_code_match_run(conn: sqlite3.Connection, meeting_id: int) -> CodeMatchRun | None:
    row = conn.execute("SELECT * FROM code_match_runs WHERE meeting_id = ?", (meeting_id,)).fetchone()
    return CodeMatchRun(**dict(row)) if row else None


def get_code_matches(conn: sqlite3.Connection, meeting_id: int) -> list[StoredCodeMatch]:
    """The stored matches, from repos still linked."""
    rows = conn.execute(
        "SELECT m.topic_index, m.topic, m.topic_kind, m.repo_id, r.name AS repo_name, m.path, m.symbol,"
        " m.symbol_kind, m.line, m.score"
        " FROM code_matches m JOIN code_match_runs u ON u.meeting_id = m.meeting_id"
        " JOIN repos r ON r.id = m.repo_id"
        " WHERE m.meeting_id = ? AND r.deleting = 0"
        " ORDER BY m.topic_index, m.score DESC, m.id",
        (meeting_id,),
    )
    return [StoredCodeMatch(**dict(r)) for r in rows]


def code_matches_stale(conn: sqlite3.Connection, meeting_id: int, run: CodeMatchRun) -> bool:
    """The summary or a repo changed since the matches were made."""
    latest = latest_summary(conn, meeting_id)
    if run.summary_id != (latest.id if latest else None):
        return True
    row = conn.execute(
        "SELECT 1 FROM repos WHERE deleting = 0 AND (created_at > ? OR changed_at > ?) LIMIT 1",
        (run.computed_at, run.computed_at),
    ).fetchone()
    return row is not None


# Action items


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[None]:
    """One write transaction, or a savepoint inside the caller's."""
    nested = conn.in_transaction
    conn.execute("SAVEPOINT nested" if nested else "BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        if not nested:
            rollback(conn)
        elif conn.in_transaction:  # as in rollback()
            conn.execute("ROLLBACK TO nested")
            conn.execute("RELEASE nested")
        raise
    conn.execute("RELEASE nested" if nested else "COMMIT")


_ACTION_ITEM_SELECT = (
    "SELECT a.*, g.title AS meeting_title, g.started_at AS meeting_started_at, g.space AS meeting_space,"
    " g.text_language AS meeting_language"
    " FROM action_items a JOIN meetings g ON g.id = a.meeting_id"
)


def _action_item(row: sqlite3.Row, names: SpeakerNames, people: set[str]) -> ActionItem:
    data = {k: row[k] for k in row.keys() if k not in ("match_key", "read_from")}
    data["task"] = names.in_text(data["task"])
    if data["owner"] is not None:
        data["owner"] = action_items.each_person(data["owner"], names.person, people)
        # Someone who had several labels is there once.
        owners = action_items.people_in(row["owner"], people)
        found = {(n := names.person(name)).casefold(): n for name in owners}
        data["owners"] = list(found.values())
        owners = [plain_hyphens(name).strip().casefold() for name in data["owners"]]
        data["owner_is_participant"] = all(name in people for name in owners)
    for flag in ("due_approximate", "done", "edited", "in_summary"):
        data[flag] = bool(data[flag])
    return ActionItem(**data)


def _action_items(conn: sqlite3.Connection, rows: Iterable[sqlite3.Row]) -> list[ActionItem]:
    """The items with the speakers' names put in, as everything outside this file sees them."""
    known: dict[int, tuple[SpeakerNames, set[str]]] = {}
    items: list[ActionItem] = []
    for row in rows:
        meeting_id = row["meeting_id"]
        if meeting_id not in known:
            names = speaker_names(conn, meeting_id)
            shown = [names.me if s.is_me else s.display_name for s in list_speakers(conn, meeting_id)]
            people = {plain_hyphens(name).strip().casefold() for name in shown if name}
            known[meeting_id] = names, people | names.earlier
        items.append(_action_item(row, *known[meeting_id]))
    return items


def _line_of(row: sqlite3.Row) -> str | None:
    """The line that an item was read from, as the app reads it now."""
    return row["read_from"] and plain_hyphens(row["read_from"])


def _due_columns_of(item: action_items.ExtractedItem) -> tuple[str | None, str | None, int]:
    return item.due_text, item.due.date.isoformat() if item.due.date else None, int(item.due.approximate)


def _due_columns(due_text: str | None, day: date) -> tuple[str | None, str | None, int]:
    due = action_items.parse_due(plain_hyphens(due_text or ""), day)
    return due_text, due.date.isoformat() if due.date else None, int(due.approximate)


def sync_action_items(
    conn: sqlite3.Connection,
    meeting_id: int,
    summary_id: int,
    body_markdown: str,
    only_latest: bool = False,
) -> bool:
    """Take the items of a new summary version. Items found again (see _paired) keep their tick; old items
    that are gone are removed unless done or edited, which stay marked as no longer in the summary. Items
    added or edited by hand are never changed. One that the person deleted stays away while they only edit
    other lines. With only_latest, nothing is done (False) when a newer summary came meanwhile, or another
    run took these items already."""
    meeting = get_meeting(conn, meeting_id)
    day = action_items.meeting_date(meeting.started_at)
    people = _line_starts(conn)
    now = now_iso()
    with transaction(conn):
        _read_what_was_read(conn, meeting_id)
        if only_latest:
            latest = conn.execute(
                "SELECT MAX(id) FROM summaries WHERE meeting_id = ?", (meeting_id,)
            ).fetchone()[0]
            if latest != summary_id or action_items_taken_from(conn, meeting_id) == summary_id:
                return False
        rows = conn.execute(
            "SELECT * FROM action_items WHERE meeting_id = ? AND source = 'summary' ORDER BY position, id",
            (meeting_id,),
        ).fetchall()
        # The new summary may have names where the one before had labels.
        names = speaker_names(conn, meeting_id)
        read = action_items.extract(body_markdown, day, people)
        found = read.items
        deleted = conn.execute(
            "SELECT * FROM deleted_action_items WHERE meeting_id = ? ORDER BY position, id", (meeting_id,)
        ).fetchall()
        pairs, is_deleted = _paired(found, rows, day, people, names, deleted)
        kept = {row["id"] for row in pairs if row}
        waiting = [] if found else _lines_still_in(body_markdown, deleted, names)
        away = _still_deleted(conn, meeting_id, summary_id, found, is_deleted, waiting)
        for position, (item, row) in enumerate(zip(found, pairs, strict=True)):
            if position in away:
                continue
            if row is None:
                _insert_found(conn, meeting_id, summary_id, position, item, now)
                continue
            conn.execute("UPDATE action_items SET position = ? WHERE id = ?", (position, row["id"]))
            is_same_line = _line_of(row) == item.read_from
            _update_found(conn, row, summary_id, item, people, now, is_same_line)
        for row in rows:
            if row["id"] in kept:
                continue
            if row["done"] or row["edited"]:
                conn.execute("UPDATE action_items SET in_summary = 0 WHERE id = ?", (row["id"],))
            else:
                conn.execute("DELETE FROM action_items WHERE id = ?", (row["id"],))
        rest = conn.execute(
            "SELECT id FROM action_items WHERE meeting_id = ? AND in_summary = 0 ORDER BY position, id",
            (meeting_id,),
        ).fetchall()
        conn.executemany(
            "UPDATE action_items SET position = ? WHERE id = ? AND position != ?",
            [(len(found) + i, r["id"], len(found) + i) for i, r in enumerate(rest)],
        )
        conn.execute(
            "INSERT INTO action_item_runs (meeting_id, summary_id, extracted_at, words, listed_lines)"
            " VALUES (?, ?, ?, ?, ?) ON CONFLICT (meeting_id) DO UPDATE SET summary_id = excluded.summary_id,"
            " extracted_at = excluded.extracted_at, words = excluded.words,"
            " listed_lines = excluded.listed_lines",
            (meeting_id, summary_id, now, summary_words.VERSION,
             json.dumps(_listed_sections(conn, meeting_id, read, names))),
        )
    return True


def _lines_still_in(
    body_markdown: str, deleted: list[sqlite3.Row], names: SpeakerNames
) -> list[tuple[int, str]]:
    """The place and line of the deleted items whose line is in a summary without items. The page saves while
    the person types, and with the heading over them half written, no line is an item."""
    text = plain_hyphens(names.in_text(body_markdown))
    return [
        (row["position"], row["read_from"]) for row in deleted
        if plain_hyphens(names.in_text(row["read_from"].rpartition("\n")[2])) in text
    ]


def _still_deleted(
    conn: sqlite3.Connection,
    meeting_id: int,
    summary_id: int,
    items: list[action_items.ExtractedItem],
    is_deleted: list[bool],
    waiting: list[tuple[int, str]],
) -> set[int]:
    """The places of the items that stay away: those that the person deleted, when they edited the summary
    since and nobody made it again. Only these and those that wait are remembered for the next edit."""
    engine = conn.execute("SELECT engine FROM summaries WHERE id = ?", (summary_id,)).fetchone()["engine"]
    conn.execute("DELETE FROM deleted_action_items WHERE meeting_id = ?", (meeting_id,))
    if engine != EDITED_ENGINE:
        return set()
    away = [(place, item.read_from) for place, item in enumerate(items) if is_deleted[place]]
    conn.executemany(
        "INSERT INTO deleted_action_items (meeting_id, position, read_from) VALUES (?, ?, ?)",
        [(meeting_id, *one) for one in (*away, *waiting)],
    )
    return {place for place, _ in away}


def _paired(
    items: list[action_items.ExtractedItem],
    rows: list[sqlite3.Row],
    day: date,
    people: frozenset[str],
    names: SpeakerNames,
    deleted: Sequence[sqlite3.Row] = (),
) -> tuple[list[sqlite3.Row | None], list[bool]]:
    """For each item of a summary the row that has it already, if any, and whether it is the line of one that
    the person deleted. How a line is read depends on who the app knows, and people get a name, or another
    one, after a summary. So the rows are compared by how their lines are read now."""
    known = {plain_hyphens(name).casefold() for name in people} | names.earlier

    def people_of(name: str | None) -> list[str]:
        return action_items.people_in(name or "", known)

    def person(name: str | None) -> str:
        """The same for each way to write the same people, of whom the user can be one."""
        return ", ".join(sorted({one(who).casefold() for who in people_of(name)}))

    def one(name: str) -> str:
        is_user = not may_be_names and names.is_me(name) and not is_participant(name)
        return ME_LABEL if is_user and not names.me else names.person(name)

    def is_participant(name: str) -> bool:
        return name.casefold() in known - {ME_LABEL}

    def day_of(due_date: date | str | None, due_text: str | None) -> str:
        """The day, or else the words for it: "Friday" and "18 December" can be the same."""
        return str(due_date) if due_date else names.in_text(due_text or "").casefold()

    def of_item(
        item: action_items.ExtractedItem, read_from: str, by_hand: str | None = None, **state: bool
    ) -> Said:
        label, _, line = read_from.partition("\n")
        key = action_items.match_key
        return said(
            read_from, key(plain_text(line)), key(item.task), key(item.first_part),
            item.named, label, day_of(item.due.date, item.due_text), by_hand, item.maybe_owner,
            *action_items.without_articles(item.task), **state,
        )

    def said(
        read_from: str | None, line: str, task: str, first_part: str,
        owner: str | None, label: str, due: str, by_hand: str | None = None,
        maybe_owner: str | None = None, bare: str = "", its: frozenset[str] = frozenset(), **state: bool,
    ) -> Said:
        # A label can be a topic too. One that is someone the app knows is the owner on the page when the line
        # has something else than a name there, such as "by mail".
        known_label = label if action_items.is_known(label, people) else None
        who = action_items.sure_owner(owner or "", people) or maybe_owner or known_label or owner
        return Said(
            read_from, names.key(line), names.key(task), names.key(first_part),
            person(owner), person(label), due,
            frozenset(person(name) for name in (who, by_hand) if name),
            names.key(task if maybe_owner is None else first_part),
            person(maybe_owner), names.key(bare), its, **state,
        )

    def is_as_deleted(
        item: action_items.ExtractedItem, line: str, was: action_items.ExtractedItem | None
    ) -> bool:
        """Whether the line is as it was. The label over it is another line, and so is the head of a table,
        but under someone else's name it is that person's task."""
        label, *_, words = plain_hyphens(names.in_text(item.read_from)).split("\n")
        label_was, *_, words_were = plain_hyphens(names.in_text(line)).split("\n")
        if words != words_were or label == label_was:
            return words == words_were
        now = action_items.read_again(item.read_from, day, people)
        if was is None or now is None:
            return False
        is_nobodys = not was.owner and not item.owner
        return is_nobodys or action_items.may_be_same(person(was.owner), person(now.owner))

    # In their order in the list, as the place of an item can tell which task it is.
    all_rows = sorted([*rows, *deleted], key=lambda row: row["position"])
    lines = [_line_of(row) for row in all_rows]
    read = [action_items.read_again(line, day, people) if line else None for line in lines]
    owners = [row["owner"] for row in rows]
    for item in (*filter(None, read), *items):
        owners += item.named, item.maybe_owner, item.read_from.partition("\n")[0]
    # Where someone can be called Meg or Jag, nobody knows whether that is the user.
    may_be_names = any(
        names.may_be_me_or_a_name(name) and not is_participant(name)
        for owner in owners for name in people_of(owner)
    )
    before = []
    for row, read_from, item in zip(all_rows, lines, read, strict=True):
        if row in deleted:
            label, _, line = read_from.partition("\n")
            before.append(
                of_item(item, read_from, deleted=True) if item
                else said(read_from, action_items.match_key(line), "", "", None, label, "", deleted=True)
            )
            continue
        state = {name: bool(row[name]) for name in ("done", "edited", "in_summary")}
        by_hand = row["owner"] if row["edited"] else None
        if item:
            before.append(of_item(item, read_from, by_hand, **state))
        else:
            # The earlier versions of the app kept no line, but one without a deadline was often all task.
            key, due_text = row["match_key"], row["due_text"]
            line = "" if due_text else key
            due = day_of(row["due_date"], due_text)
            before.append(said(None, line, key, key, row["owner"], "", due, by_hand, **state))
    found = same_items.pairs(before, [of_item(item, item.read_from) for item in items])
    pairs: list[sqlite3.Row | None] = []
    is_deleted = []
    for item, i in zip(items, found, strict=True):
        was_deleted = i is not None and before[i].deleted
        pairs.append(None if i is None or was_deleted else all_rows[i])
        is_deleted.append(was_deleted and is_as_deleted(item, lines[i], read[i]))
    return pairs, is_deleted


def _listed_sections(
    conn: sqlite3.Connection, meeting_id: int, read: action_items.Extraction, names: SpeakerNames
) -> list[tuple[int, int]]:
    """The line ranges of the sections whose every word is on an item of the meeting as the page shows it."""
    shown: dict[str, list[action_items.OnPage]] = {}
    for row in conn.execute("SELECT * FROM action_items WHERE meeting_id = ?", (meeting_id,)):
        due_date = date.fromisoformat(row["due_date"]) if row["due_date"] else None
        item = action_items.OnPage(
            names.in_text(row["task"]),
            names.in_text(row["owner"] or ""),
            names.in_text(row["due_text"] or ""),
            action_items.Due(due_date, bool(row["due_approximate"])),
        )
        for key in {row["match_key"] or "", action_items.match_key(row["task"])}:
            shown.setdefault(names.key(key), []).append(item)
    pages = {item.line: shown.get(names.key(action_items.match_key(item.task)), []) for item in read.items}
    # The line of a deleted item stays out of the summary when another line is edited, as it was before.
    deleted = {row["read_from"] for row in conn.execute(
        "SELECT read_from FROM deleted_action_items WHERE meeting_id = ?", (meeting_id,)
    )}
    for item in read.items:
        if item.read_from in deleted:
            as_read = action_items.OnPage(
                names.in_text(item.task), names.in_text(item.owner or ""),
                names.in_text(item.due_text or ""), item.due,
            )
            pages[item.line] = [*pages[item.line], as_read]
    return read.listed(pages, names.in_text)


def listed_lines(conn: sqlite3.Connection, summary: Summary) -> list[tuple[int, int]]:
    """The lines of the summary that the list of action items stands in for. None of them when the items were
    taken from another version, or by an earlier version of the app."""
    row = conn.execute(
        "SELECT listed_lines FROM action_item_runs WHERE meeting_id = ? AND summary_id = ? AND words = ?",
        (summary.meeting_id, summary.id, summary_words.VERSION),
    ).fetchone()
    return [(start, end) for start, end in json.loads(row["listed_lines"] or "[]")] if row else []


def changed_action_items(conn: sqlite3.Connection, summary: Summary) -> list[ActionItem] | None:
    """The meeting's action items in the order of its list, when they no longer are what this summary says:
    one was ticked, changed, added by hand or deleted, or is kept from an earlier summary. None while the
    summary's own lines still say it all. A delete alone is seen only when the items were read from this
    summary with the words the app has now, and as long as the summary's lines are read as they were then."""
    meeting_id = summary.meeting_id
    items = sorted(list_action_items(conn, meeting_id=meeting_id), key=lambda i: (i.position, i.id))
    if any(i.done or i.edited or i.source != "summary" or not i.in_summary for i in items):
        return items
    if action_items_taken_from(conn, meeting_id) != summary.id:
        # Not read from this summary (yet), so its lines cannot be counted against the list.
        return None
    day = action_items.meeting_date(get_meeting(conn, meeting_id).started_at)
    read = action_items.extract(summary.body_markdown, day, _line_starts(conn))
    # A deleted item is not in the list, so it shows only in the count.
    return items if len(read.items) != len(items) else None


def _insert_found(
    conn: sqlite3.Connection,
    meeting_id: int,
    summary_id: int,
    position: int,
    item: action_items.ExtractedItem,
    now: str,
) -> None:
    conn.execute(
        "INSERT INTO action_items (meeting_id, position, task, owner, due_text, due_date,"
        " due_approximate, source, summary_id, match_key, read_from, in_summary, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, 'summary', ?, ?, ?, 1, ?, ?)",
        (meeting_id, position, item.task, item.owner, item.due_text,
         item.due.date.isoformat() if item.due.date else None, int(item.due.approximate), summary_id,
         action_items.match_key(item.task), item.read_from, now, now),
    )


def _read_what_was_read(conn: sqlite3.Connection, meeting_id: int) -> None:
    """Before a meeting gets another summary: read the one its items are from again, if an earlier version of
    the app read it. Otherwise the new summary's lines are not known as the items that are there."""
    row = conn.execute(
        "SELECT s.id, s.body_markdown FROM action_item_runs r JOIN summaries s ON s.id = r.summary_id"
        " WHERE r.meeting_id = ? AND r.words < ?",
        (meeting_id, summary_words.VERSION),
    ).fetchone()
    if row is None:
        return
    try:
        reread_action_items(conn, meeting_id, row["id"], row["body_markdown"])
    except Exception as exc:
        # The new summary is still taken.
        log.warning("meeting %d action items not read again: %s", meeting_id, type(exc).__name__)


# The first version of the words with which a line could be an item because of who the app knew.
_READ_WITH_PEOPLE = 3


def reread_action_items(
    conn: sqlite3.Connection, meeting_id: int, summary_id: int, body_markdown: str
) -> bool:
    """Go through a summary that was read by an earlier version of the app once more: take the items it did
    not find, and the owners and deadlines it could not keep, and take away what it made of a sentence that
    says there are none. An item that it did find and that is gone was deleted by the person, so it stays
    away; nothing they wrote, changed or ticked is touched. False when it is done already, when a newer
    summary was read meanwhile, or when it can't be told which of two items the person deleted."""
    day = action_items.meeting_date(get_meeting(conn, meeting_id).started_at)
    people = _line_starts(conn)
    now = now_iso()
    with transaction(conn):
        run = conn.execute(
            "SELECT summary_id, words FROM action_item_runs WHERE meeting_id = ?", (meeting_id,)
        ).fetchone()
        if run is None or run["summary_id"] != summary_id or run["words"] >= summary_words.VERSION:
            return False
        names = speaker_names(conn, meeting_id)
        key_of = lambda task: names.key(action_items.match_key(task))  # noqa: E731
        rows = conn.execute(
            "SELECT * FROM action_items WHERE meeting_id = ? ORDER BY position, id", (meeting_id,)
        ).fetchall()
        # By their line, or by their task when an earlier version than 3 took them: it kept no line.
        of_line: dict[str, list[sqlite3.Row]] = {}
        stored: dict[str, list[sqlite3.Row]] = {}
        for row in rows:
            # One that is kept from an earlier summary is no item of this one.
            if row["source"] == "summary" and row["in_summary"]:
                if line := _line_of(row):
                    of_line.setdefault(line, []).append(row)
                else:
                    key = names.key(row["match_key"] or action_items.match_key(row["task"]))
                    stored.setdefault(key, []).append(row)
        read = action_items.extract(body_markdown, day, people)
        now_read = {item.line: item for item in read.items}
        # What was read then and its row, by the number of the line.
        then: dict[int, action_items.ExtractedItem] = {}
        row_at: dict[int, sqlite3.Row] = {}
        by_line: dict[str, list[action_items.ExtractedItem]] = {}
        earlier: dict[str, list[action_items.ExtractedItem]] = {}
        found_then = action_items.extract(body_markdown, day, version=run["words"]).items
        if run["words"] >= _READ_WITH_PEOPLE:
            # A line that only the name of someone the app knew made an item.
            known_then = _line_starts(conn, run["words"])
            theirs = action_items.extract(body_markdown, day, known_then, run["words"]).items
            found_then = list({item.line: item for item in (*found_then, *theirs)}.values())
        for item in found_then:
            then[item.line] = item
            if (line := plain_hyphens(item.read_from)) in of_line:
                by_line.setdefault(line, []).append(item)
            else:
                earlier.setdefault(key_of(item.task), []).append(item)
        rows_of = [(of_line[line], found) for line, found in by_line.items()]
        rows_of += [(stored.get(key, []), found) for key, found in earlier.items()]
        for same, found in rows_of:
            pairs = _rows_of_lines(same, found, now_read)
            if pairs is None:
                return False
            row_at |= {line: row for row, line in pairs}
        updates = [(row, now_read[line]) for line, row in row_at.items() if line in now_read]
        # Made of a sentence that says there are none, and not a line that is under another heading now.
        gone = [
            row for line, row in row_at.items()
            if line not in now_read
            and action_items.is_none_line(then[line].task)
            and not action_items.read_again(then[line].read_from, day, people)
        ]
        # The same task on a line that was read and on one that was not is one task, and so is one that the
        # person typed in.
        as_now = {
            line: now_read.get(line) or action_items.read_again(item.read_from, day, people) or item
            for line, item in then.items()
        }
        known = {key_of(item.task) for item in as_now.values()}
        known |= {key_of(row["task"]) for row in rows if row["source"] == "manual" or row["edited"]}
        position = max((row["position"] for row in rows), default=-1) + 1
        used = {row["id"] for row in row_at.values()}
        # All of them are compared, as after a redo: whether two are the same depends on the others too.
        found = [row for row in rows if row["source"] == "summary"]
        pairs, _ = _paired(read.items, found, day, people, names)
        for item, row in zip(read.items, pairs, strict=True):
            if item.line in then:
                continue
            is_known = key_of(item.task) in known
            if row and row["id"] not in used and (not is_known or _line_of(row) == item.read_from):
                updates.append((row, item))
            elif not is_known:
                _insert_found(conn, meeting_id, summary_id, position, item, now)
                position += 1
        for row, item in updates:
            is_same_line = row["id"] in used or not row["read_from"] or _line_of(row) == item.read_from
            _update_found(conn, row, summary_id, item, people, now, is_same_line)
        for row in gone:
            if not row["done"] and not row["edited"]:
                conn.execute("DELETE FROM action_items WHERE id = ?", (row["id"],))
        conn.execute(
            "UPDATE action_item_runs SET words = ?, listed_lines = ? WHERE meeting_id = ?",
            (summary_words.VERSION, json.dumps(_listed_sections(conn, meeting_id, read, names)), meeting_id),
        )
        # What the summary shows depends on it, also when no item was added.
        conn.execute("UPDATE revision SET value = value + 1 WHERE id = 1")
    return True


def _rows_of_lines(
    rows: list[sqlite3.Row],
    found: list[action_items.ExtractedItem],
    now_read: dict[int, action_items.ExtractedItem],
) -> list[tuple[sqlite3.Row, int]] | None:
    """Which line each of the rows with the same task was read from. The first versions kept only "Kari" of
    "Kari - Call Berg - Friday", so several lines can have given the same task. None when some of those are
    deleted and it can't be told which."""
    lines = [item.line for item in found]
    if len(rows) >= len(lines) or not rows:
        return list(zip(rows, lines, strict=False))
    said = {(item.task, item.owner, item.due_text) for line in lines if (item := now_read.get(line))}
    if len(said) <= 1:
        return list(zip(rows, lines, strict=False))
    by_due = {row["due_text"]: row for row in rows if not row["edited"]}
    pairs = [(by_due[item.due_text], item.line) for item in found if item.due_text in by_due]
    return pairs if len(by_due) == len(rows) == len(pairs) else None


def _update_found(
    conn: sqlite3.Connection,
    row: sqlite3.Row,
    summary_id: int,
    item: action_items.ExtractedItem,
    people: frozenset[str],
    now: str,
    is_same_line: bool,
) -> None:
    """Give an item what the app reads from its line now. One that the person changed keeps its texts, and
    nothing that an item said is taken away when it is from the same line."""
    conn.execute(
        "UPDATE action_items SET match_key = ?, read_from = ?, summary_id = ?, in_summary = 1 WHERE id = ?",
        (action_items.match_key(item.task), item.read_from, summary_id, row["id"]),
    )
    if row["edited"]:
        return
    owner, due = item.owner, _due_columns_of(item)
    if is_same_line:
        before, due_before = row["owner"], row["due_text"] or ""
        # The first versions took Monday for the owner in "Cover the desk - Monday - Friday".
        span = action_items.match_key(f"{before} {due_before}")
        if before and not (due_before and span in action_items.match_key(item.task)):
            is_unsure = owner != before and not (owner and action_items.is_known(owner, people))
            if is_unsure and action_items.says_all(before, item.task, None, None):
                # "Kari (Sales) - Send it", when Kari (Sales) got another name since: it was read right.
                return
            if owner is None or item.task.startswith(owner):
                # The label over "Kari gets the list" said whose it is.
                owner = before
        if item.task == row["task"] and not item.due_text:
            due = row["due_text"], row["due_date"], row["due_approximate"]
        said = f"{row['task']} - {due_before}" if due_before else row["task"]
        if not action_items.says_all(said, item.task, owner, due[0]):
            return
    texts = (item.task, owner, *due)
    if texts == tuple(row[c] for c in ("task", "owner", "due_text", "due_date", "due_approximate")):
        return
    conn.execute(
        "UPDATE action_items SET task = ?, owner = ?, due_text = ?, due_date = ?, due_approximate = ?,"
        " updated_at = ? WHERE id = ?",
        (*texts, now, row["id"]),
    )


def _line_starts(conn: sqlite3.Connection, version: int = summary_words.VERSION) -> frozenset[str]:
    """What an action item of someone the app knows can start with."""
    names = {person.name for person in list_people(conn)} | own_names(conn)
    return action_items.name_starts(names, version)


def action_items_taken_from(conn: sqlite3.Connection, meeting_id: int) -> int | None:
    """The summary the meeting's items were last taken from, if any, with the words the app has now; a
    failed run leaves it as it was."""
    row = conn.execute(
        "SELECT summary_id FROM action_item_runs WHERE meeting_id = ? AND words = ?",
        (meeting_id, summary_words.VERSION),
    ).fetchone()
    return row["summary_id"] if row else None


def backfill_action_items(conn: sqlite3.Connection, stop: threading.Event | None = None) -> int:
    """Take the items of every latest summary not taken yet, as after the upgrade that added them, one
    short transaction per meeting, and look again through those read before the app knew more words.
    Returns the number of meetings done."""
    rows = conn.execute(
        "SELECT s.meeting_id, s.id, s.body_markdown, r.summary_id IS s.id AS read FROM summaries s"
        " LEFT JOIN action_item_runs r ON r.meeting_id = s.meeting_id"
        " WHERE s.id = (SELECT MAX(l.id) FROM summaries l WHERE l.meeting_id = s.meeting_id)"
        "   AND (r.meeting_id IS NULL OR r.summary_id IS NOT s.id OR r.words < ?)"
        " ORDER BY s.meeting_id",
        (summary_words.VERSION,),
    ).fetchall()
    done = 0
    for row in rows:
        if stop is not None and stop.is_set():
            break
        summary = row["meeting_id"], row["id"], row["body_markdown"]
        try:
            if row["read"]:
                taken = reread_action_items(conn, *summary)
            else:
                taken = sync_action_items(conn, *summary, True)
            if taken is not False:
                done += 1
        except Exception as exc:
            # One summary must not stop the others, nor the service's start.
            log.warning("meeting %d action items not taken: %s", row["meeting_id"], type(exc).__name__)
    return done


def backfill_other_language(conn: sqlite3.Connection) -> int:
    """Look, for the summaries written before the app kept it, whether their type's instructions name
    another language than the meeting's. By the instructions of today: the older ones are not kept.
    Returns the number of meetings done."""
    rows = conn.execute(
        "SELECT g.id, g.language, t.prompt FROM meetings g JOIN templates t ON t.id ="
        " (SELECT s.template_id FROM summaries s WHERE s.meeting_id = g.id AND s.engine != ?"
        "  ORDER BY s.id DESC LIMIT 1)"
        " WHERE g.other_language IS NULL AND g.language IS NOT NULL",
        (EDITED_ENGINE,),
    ).fetchall()
    if not rows:  # Every later start: nothing else has to wait for a write that changes nothing.
        return 0
    # Worked out before the write, which nothing else can do meanwhile.
    pairs = {(r["prompt"], r["language"]) for r in rows}
    other = {pair: int(names_another_language(*pair)) for pair in pairs}
    with transaction(conn):
        conn.executemany(
            "UPDATE meetings SET other_language = ? WHERE id = ? AND other_language IS NULL",
            [(other[r["prompt"], r["language"]], r["id"]) for r in rows],
        )
    return len(rows)


def list_action_items(
    conn: sqlite3.Connection,
    *,
    space: str | None = None,
    state: str = "all",
    owner: str | None = None,
    due_from: str | None = None,
    due_before: str | None = None,
    meeting_id: int | None = None,
    include_archived: bool = True,
) -> list[ActionItem]:
    """Open items first, by due date (none last), then done ones, latest ticked first. due_from is
    inclusive, due_before exclusive, both YYYY-MM-DD; owner matches a whole name, any case,
    also of one of several owners.
    Without include_archived, open items of archived meetings are left out (done ones stay)."""
    where: list[str] = []
    args: list = []
    if not include_archived:
        where.append("(a.done = 1 OR g.archived_at IS NULL)")
    if space:
        where.append("g.space = ?")
        args.append(space)
    if state == "open":
        where.append("a.done = 0")
    elif state == "done":
        where.append("a.done = 1")
    if due_from:
        where.append("a.due_date >= ?")
        args.append(due_from)
    if due_before:
        where.append("a.due_date < ?")
        args.append(due_before)
    if meeting_id is not None:
        where.append("a.meeting_id = ?")
        args.append(meeting_id)
    sql = _ACTION_ITEM_SELECT + (" WHERE " + " AND ".join(where) if where else "")
    sql += (
        " ORDER BY a.done, CASE WHEN a.done THEN a.done_at END DESC, a.due_date IS NULL, a.due_date,"
        " g.started_at DESC, a.meeting_id, a.position, a.id"
    )
    items = _action_items(conn, conn.execute(sql, args).fetchall())
    if owner is None:
        return items
    wanted = owner.strip().casefold()
    return [i for i in items if wanted in {name.strip().casefold() for name in (*i.owners, i.owner or "")}]


def get_action_item(conn: sqlite3.Connection, meeting_id: int, item_id: int) -> ActionItem:
    row = conn.execute(
        _ACTION_ITEM_SELECT + " WHERE a.id = ? AND a.meeting_id = ?", (item_id, meeting_id)
    ).fetchone()
    if row is None:
        raise KeyError(f"action item {item_id}")
    return _action_items(conn, [row])[0]


def add_action_item(
    conn: sqlite3.Connection,
    meeting_id: int,
    *,
    task: str,
    owner: str | None = None,
    due_text: str | None = None,
) -> ActionItem:
    """An item written by hand, after the meeting's other items."""
    meeting = get_meeting(conn, meeting_id)
    now = now_iso()
    with transaction(conn):
        position = conn.execute(
            "SELECT COALESCE(MAX(position) + 1, 0) FROM action_items WHERE meeting_id = ?", (meeting_id,)
        ).fetchone()[0]
        due = _due_columns(due_text, action_items.meeting_date(meeting.started_at))
        cur = conn.execute(
            "INSERT INTO action_items (meeting_id, position, task, owner, due_text, due_date,"
            " due_approximate, source, in_summary, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 'manual', 0, ?, ?)",
            (meeting_id, position, task, owner, *due, now, now),
        )
    return get_action_item(conn, meeting_id, cur.lastrowid)


_ITEM_TEXT_FIELDS = {"task", "owner", "due_text"}


def update_action_item(conn: sqlite3.Connection, meeting_id: int, item_id: int, **fields) -> ActionItem:
    """Change task, owner, due_text or done. A changed text marks the item edited, so a new summary
    leaves it alone; ticking does not."""
    unknown = set(fields) - _ITEM_TEXT_FIELDS - {"done"}
    if unknown:
        raise ValueError(f"cannot update {sorted(unknown)}")
    with transaction(conn):
        item = get_action_item(conn, meeting_id, item_id)
        sets: dict = {}
        for name in _ITEM_TEXT_FIELDS & set(fields):
            if fields[name] != getattr(item, name):
                sets[name] = fields[name]
        if "due_text" in sets:
            day = action_items.meeting_date(item.meeting_started_at)
            _, sets["due_date"], sets["due_approximate"] = _due_columns(sets["due_text"], day)
        if sets:
            sets["edited"] = 1
        if "done" in fields and fields["done"] != item.done:
            sets["done"] = int(fields["done"])
            sets["done_at"] = now_iso() if fields["done"] else None
        if sets:
            sets["updated_at"] = now_iso()
            assignments = ", ".join(f"{k} = ?" for k in sets)
            conn.execute(f"UPDATE action_items SET {assignments} WHERE id = ?", (*sets.values(), item_id))
    return get_action_item(conn, meeting_id, item_id)


def delete_action_item(conn: sqlite3.Connection, meeting_id: int, item_id: int) -> bool:
    with transaction(conn):
        # Its line is still in the summary, and must not come back when another one is edited.
        conn.execute(
            "INSERT INTO deleted_action_items (meeting_id, position, read_from)"
            " SELECT meeting_id, position, read_from FROM action_items"
            " WHERE id = ? AND meeting_id = ? AND in_summary = 1 AND read_from IS NOT NULL",
            (item_id, meeting_id),
        )
        cur = conn.execute("DELETE FROM action_items WHERE id = ? AND meeting_id = ?", (item_id, meeting_id))
    return cur.rowcount == 1


def _redate_action_items(conn: sqlite3.Connection, meeting: Meeting) -> None:
    # "Friday" and "next week" count from the meeting's day, which just moved.
    day = action_items.meeting_date(meeting.started_at)
    rows = conn.execute(
        "SELECT id, due_text, due_date, due_approximate FROM action_items WHERE meeting_id = ?"
        " AND due_text IS NOT NULL",
        (meeting.id,),
    ).fetchall()
    for row in rows:
        _, due_date, approximate = _due_columns(row["due_text"], day)
        if (due_date, approximate) != (row["due_date"], row["due_approximate"]):
            conn.execute(
                "UPDATE action_items SET due_date = ?, due_approximate = ? WHERE id = ?",
                (due_date, approximate, row["id"]),
            )

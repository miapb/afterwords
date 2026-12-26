"""Meeting types: the summary templates, each deciding a summary's sections. Some are built in, and the
person can add their own."""

import json
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass

from meetingnotes import store
from meetingnotes.core.prompts import GENERAL_TYPE, MEETING_TYPES, STANDUP_TYPE
from meetingnotes.db.connection import rollback
from meetingnotes.models import Template

# Built-in types by template name, which stays the same when a label changes.
_LABELS = {name: label for name, label, _ in MEETING_TYPES}


class MeetingTypeError(ValueError):
    """The message is safe to show."""


@dataclass(frozen=True)
class TypeInUse:
    """The type a meeting's next summary gets, and the one its latest summary was written with."""

    type_id: int
    summary_type_id: int | None


def label(template: Template) -> str:
    """The name shown for a type; one the person made has the name they gave it."""
    return _LABELS.get(template.name, template.name)


def is_own(template: Template) -> bool:
    return template.kind == "summary" and template.name not in _LABELS


def built_in_id(conn: sqlite3.Connection, name: str) -> int:
    row = conn.execute("SELECT id FROM templates WHERE name = ?", (name,)).fetchone()
    if row is None:
        store.seed_templates(conn)
        row = conn.execute("SELECT id FROM templates WHERE name = ?", (name,)).fetchone()
    return row[0]


def check(conn: sqlite3.Connection, type_id: int) -> Template:
    """KeyError when it is no meeting type."""
    template = store.get_template_by_id(conn, type_id)
    if template.kind != "summary":
        raise KeyError(f"meeting type {type_id}")
    return template


def in_use(conn: sqlite3.Connection, meeting_ids: Iterable[int]) -> dict[int, TypeInUse]:
    """A type set on the meeting comes first, then that of its latest summary, so a series that changes
    type leaves the meetings it already has alone; then the series' type, then the general one. A version
    the person edited counts as the one it was made from; one whose type is deleted has none."""
    general = built_in_id(conn, GENERAL_TYPE)
    rows = conn.execute(
        """
        SELECT m.id, m.type_id AS own, s.type_id AS of_series,
          (SELECT t.id FROM summaries y LEFT JOIN templates t ON t.id = y.template_id AND t.kind = 'summary'
           WHERE y.meeting_id = m.id AND y.engine != ? ORDER BY y.id DESC LIMIT 1) AS of_summary
        FROM meetings m LEFT JOIN series s ON s.id = m.series_id
        WHERE m.id IN (SELECT value FROM json_each(?))
        """,
        (store.EDITED_ENGINE, json.dumps(list(meeting_ids))),
    )
    return {
        r["id"]: TypeInUse(r["own"] or r["of_summary"] or r["of_series"] or general, r["of_summary"])
        for r in rows
    }


def for_meeting(conn: sqlite3.Connection, meeting_id: int) -> Template:
    """The type to write the meeting's next summary with."""
    # Before the lookup: an unedited default of an earlier version gives way here.
    store.seed_templates(conn)
    return store.get_template_by_id(conn, in_use(conn, [meeting_id])[meeting_id].type_id)


def is_standup(conn: sqlite3.Connection, type_id: int) -> bool:
    return type_id == built_in_id(conn, STANDUP_TYPE)


def _check_name(conn: sqlite3.Connection, name: str, own_id: int | None = None) -> None:
    taken = {
        n.casefold()
        for t in store.list_templates(conn)
        if t.id != own_id
        for n in (t.name, label(t))
    }
    if name.casefold() in taken:
        raise MeetingTypeError("a meeting type with that name exists already")


def create(conn: sqlite3.Connection, name: str, prompt: str) -> Template:
    store.seed_templates(conn)
    conn.execute("BEGIN IMMEDIATE")
    try:
        _check_name(conn, name)
        cur = conn.execute(
            "INSERT INTO templates (name, kind, prompt) VALUES (?, 'summary', ?)", (name, prompt)
        )
        conn.execute("COMMIT")
    except BaseException:
        rollback(conn)
        raise
    return store.get_template_by_id(conn, cur.lastrowid)


def rename(conn: sqlite3.Connection, type_id: int, name: str) -> Template:
    if not is_own(store.get_template_by_id(conn, type_id)):
        raise MeetingTypeError("a built-in template cannot be renamed")
    conn.execute("BEGIN IMMEDIATE")
    try:
        _check_name(conn, name, own_id=type_id)
        conn.execute("UPDATE templates SET name = ? WHERE id = ?", (name, type_id))
        conn.execute("COMMIT")
    except BaseException:
        rollback(conn)
        raise
    return store.get_template_by_id(conn, type_id)


def delete(conn: sqlite3.Connection, type_id: int) -> None:
    """Summaries written with it stay; its meetings and series go back to the general type."""
    if not is_own(store.get_template_by_id(conn, type_id)):
        raise MeetingTypeError("a built-in template cannot be deleted")
    conn.execute("DELETE FROM templates WHERE id = ?", (type_id,))

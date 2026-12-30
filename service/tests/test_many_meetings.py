"""With many meetings: what the lists ask of the database, and the update that made them quick."""

import itertools
import re
import shutil
import sqlite3

import pytest

from fakes import make_deps
from meetingnotes import decisions, standups, store
from meetingnotes.db import connection
from meetingnotes.db.connection import connect, migrate
from meetingnotes.models import Segment
from test_backup import contents, old_database, version_of

LINES = [
    Segment(0, 2000, "Shall we start?", "mic", "me"),
    Segment(2000, 4000, "Yes, the price list first.", "system", "Speaker 1"),
]
SUMMARY = """## Decisions
- Speaker 1 owns the price list.
- Speaker 1 orders the paper.

## Action items
- Send the price list - Speaker 1 - Friday
"""


def meetings_with_everything(conn, count=3):
    series = decisions.create_series(conn, "Weekly")
    conn.execute("UPDATE series SET kind = 'standup' WHERE id = ?", (series.id,))
    for _ in range(count):
        meeting = store.create_meeting(conn, title="Weekly", space="work", engine="ollama")
        store.replace_segments(conn, meeting.id, LINES)
        decisions.set_meeting_series(conn, meeting.id, series.id)
        store.add_summary(
            conn, meeting.id, engine="ollama", model="m", template_id=None, body_markdown=SUMMARY
        )
        decisions.record(conn, meeting.id, kind="agreed", body="Speaker 1 owns the price list")
        standups.log(conn, meeting.id, [standups.Update("Speaker 1", "next", "The price list")])
    return series, meeting


LISTS = {
    "action items": lambda conn, series, meeting: store.list_action_items(conn),
    "decision log": lambda conn, series, meeting: decisions.series_decisions(conn, series.id),
    "decisions to go through": lambda conn, series, meeting: decisions.pending(conn),
    "standup log": lambda conn, series, meeting: standups.standup_log(conn)[0].entries,
}


@pytest.mark.parametrize("name", LISTS)
def test_a_list_does_not_read_the_lines_of_all_meetings(conn, name):
    series, meeting = meetings_with_everything(conn)
    asked: set[str] = set()
    conn.set_trace_callback(asked.add)
    assert len(LISTS[name](conn, series, meeting)) == 3
    conn.set_trace_callback(None)

    about_lines = [sql for sql in asked if re.search(r"\bsegments\b", sql)]
    assert about_lines
    for sql in about_lines:
        plan = [row["detail"] for row in conn.execute(f"EXPLAIN QUERY PLAN {sql}")]
        # "s" is what these questions call segments.
        assert not [step for step in plan if re.match(r"SCAN (s|segments)\b", step)], (sql, plan)


def filled(path):
    """An old database gets a meeting with two people and what they said."""
    raw = sqlite3.connect(path)
    raw.execute("INSERT INTO speakers (id, meeting_id, label, is_me) VALUES (1, 1, 'me', 1), (2, 1, 'S1', 0)")
    raw.execute(
        "INSERT INTO segments (meeting_id, speaker_id, start_ms, end_ms, text, track)"
        " VALUES (1, 1, 0, 2000, 'Shall we start?', 'mic'), (1, 2, 2000, 4000, 'Yes.', 'system'),"
        " (1, NULL, 4000, 5000, 'Someone else.', 'system')"
    )
    raw.commit()
    raw.close()
    return path


@pytest.fixture
def up_to_36(monkeypatch):
    """The app as it was with migration 36, so that later ones don't change what these tests compare."""
    files = connection._migration_files
    monkeypatch.setattr(connection, "_migration_files", lambda: [f for f in files() if int(f.name[:3]) <= 36])


def without_the_index(path):
    return [line for line in contents(path) if "segments_by_speaker" not in line]


# 30 is the database of AfterWords 0.3.1, 35 that of the last trial of 0.4.0.
@pytest.mark.parametrize("version", [30, 35])
def test_an_update_keeps_the_people_and_their_lines(tmp_path, monkeypatch, version):
    path = filled(old_database(tmp_path / "meetingnotes.db", monkeypatch, version))
    conn = connect(path)
    assert [(s.text, s.speaker) for s in store.get_segments(conn, 1, raw_labels=True)] == [
        ("Shall we start?", "me"), ("Yes.", "S1"), ("Someone else.", None)
    ]
    assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    # A deleted meeting still takes its people and lines along.
    store.delete_meeting(conn, 1)
    assert conn.execute("SELECT COUNT(*) FROM segments").fetchone()[0] == 0
    conn.close()


def test_the_update_changes_nothing_but_the_index(tmp_path, monkeypatch, up_to_36):
    path = filled(old_database(tmp_path / "meetingnotes.db", monkeypatch, 35))
    before = contents(path)
    connect(path).close()
    assert version_of(path) == 36
    assert without_the_index(path) == before != contents(path)


def test_an_update_on_a_full_disk_leaves_the_old_database_and_works_later(tmp_path, monkeypatch, up_to_36):
    path = filled(old_database(tmp_path / "meetingnotes.db", monkeypatch, 35))
    before = contents(path)
    conn = sqlite3.connect(path, isolation_level=None)
    pages = conn.execute("PRAGMA page_count").fetchone()[0]
    # No room for the index: SQLite then gives the same error as for a full disk.
    conn.execute(f"PRAGMA max_page_count = {pages}")
    with pytest.raises(sqlite3.OperationalError, match="full"):
        migrate(conn, copy_first=False)
    conn.close()
    assert version_of(path) == 35 and contents(path) == before

    connect(path).close()
    assert version_of(path) == 36 and without_the_index(path) == before


def test_an_update_stopped_before_it_is_stored_starts_again(tmp_path, monkeypatch, up_to_36):
    path = filled(old_database(tmp_path / "meetingnotes.db", monkeypatch, 35))
    before = contents(path)
    conn = sqlite3.connect(path, isolation_level=None)
    conn.execute("PRAGMA journal_mode = WAL")
    # A small cache makes SQLite write to the log before the end, as with a large index.
    conn.execute("PRAGMA cache_size = 1")

    class Stopped(BaseException):
        pass

    class StopsAtCommit:
        def execute(self, sql, *args):
            if sql == "COMMIT":
                raise Stopped
            return conn.execute(sql, *args)

        in_transaction = property(lambda self: conn.in_transaction)

    with pytest.raises(Stopped):
        migrate(StopsAtCommit(), copy_first=False)
    # What is on the disk now is what a killed app leaves: nobody has rolled back.
    assert conn.in_transaction
    killed = tmp_path / "killed"
    killed.mkdir()
    # Not the -shm file: Windows has it locked, and SQLite makes it again.
    for name in ("meetingnotes.db", "meetingnotes.db-wal"):
        shutil.copy(tmp_path / name, killed)
    conn.close()
    path = killed / "meetingnotes.db"
    assert version_of(path) == 35 and contents(path) == before

    connect(path).close()
    assert version_of(path) == 36 and without_the_index(path) == before


class Between:
    """Looks at the database as the window does, each time the reading goes on to the next meeting."""

    def __init__(self, conn, then=lambda conn: None):
        self.conn = conn
        self.then = then
        self.seen = [store.revision(self.conn)]
        self.pauses = []

    def wait(self, pause_s: float) -> bool:
        self.pauses.append(pause_s)
        self.then(self.conn)
        self.seen.append(store.revision(self.conn))
        return False


def to_read_again(conn, count=12) -> list[int]:
    """Meetings that an earlier version read, each with an item that was not found then."""
    meetings_with_everything(conn, count)
    conn.execute("UPDATE action_item_runs SET words = 1")
    conn.execute("DELETE FROM action_items")
    conn.execute("UPDATE summaries SET body_markdown = replace(body_markdown, 'Action items', 'Åtgärder')")
    return [row[0] for row in conn.execute("SELECT id FROM meetings")]


@pytest.fixture
def two(tmp_path, monkeypatch):
    """The connection that reads the meetings again, and the one that answers the window."""
    path = make_deps(tmp_path, monkeypatch).db_path
    both = connect(path), connect(path)
    yield both
    for conn in both:
        conn.close()


def test_the_window_hears_once_of_meetings_that_are_read_again_at_the_same_time(two):
    conn, other = two
    meetings = to_read_again(conn)
    window = Between(other)
    assert store.backfill_action_items(conn, window) == len(meetings)
    assert set(window.seen) == {window.seen[0]}
    # Told after the last of them, so what the window reads then has them all.
    assert store.revision(other) == window.seen[0] + 1
    assert len(store.list_action_items(other)) == len(meetings)


def test_the_last_meeting_tells_together_with_its_items(two):
    # Not in a write of its own, which could fail.
    conn, _ = two
    to_read_again(conn)
    written: list[str] = []
    conn.set_trace_callback(written.append)
    store.backfill_action_items(conn)
    conn.set_trace_callback(None)
    assert written[-1] == "COMMIT" and "UPDATE revision" in written[-2]


def each_takes(monkeypatch, *seconds: float) -> None:
    """Reading the meetings again takes this long, one after the other."""
    now = 100.0
    left = itertools.cycle(seconds)
    reread = store.reread_action_items

    def slowly(*args):
        nonlocal now
        now += next(left)
        return reread(*args)

    monkeypatch.setattr(store, "reread_action_items", slowly)
    monkeypatch.setattr(store.time, "monotonic", lambda: now)


def test_the_window_hears_of_them_now_and_then_while_it_takes_long(two, monkeypatch):
    conn, other = two
    to_read_again(conn, 12)
    each_takes(monkeypatch, 2)
    window = Between(other)
    store.backfill_action_items(conn, window, tell_every_s=5)
    # After the third, the sixth, the ninth and the last.
    assert [seen - window.seen[0] for seen in window.seen[1:]] == [0, 0, 0, 1, 1, 1, 2, 2, 2, 3, 3, 3]
    assert store.revision(other) == window.seen[0] + 4


def test_what_the_person_does_meanwhile_is_told_at_once(two):
    conn, other = two
    first = to_read_again(conn)[0]
    window = Between(other, lambda conn: store.update_meeting(conn, first, title="Another title"))
    before = window.seen[0]
    store.backfill_action_items(conn, window)
    # By one each time, though a meeting was read again in between.
    assert window.seen == [before + n for n in range(len(window.seen))]
    assert store.revision(conn) == window.seen[-1] + 1


def test_a_reading_that_is_stopped_tells_what_it_did(two):
    conn, other = two
    meetings = to_read_again(conn)
    window = Between(other)
    window.wait = lambda pause_s: len(store.list_action_items(other)) == 3
    assert store.backfill_action_items(conn, window) == 3 < len(meetings)
    assert store.revision(conn) == window.seen[0] + 1


def test_others_can_write_for_as_long_as_a_meeting_takes(two, monkeypatch):
    conn, other = two
    to_read_again(conn)
    # The third as long as a night in which the PC slept.
    each_takes(monkeypatch, 0, 0.5, 30_000)
    window = Between(other)
    store.backfill_action_items(conn, window)
    assert window.pauses[:4] == [0, 0.02, 0.5, 1]


@pytest.mark.parametrize("which", [0, -1])
def test_a_meeting_that_can_not_be_read_again_is_left_as_it_was(two, monkeypatch, which):
    conn, _ = two
    meetings = to_read_again(conn)
    failing = meetings[which]
    before = store.revision(conn)
    listed = store._listed_sections

    def fail_once(conn, meeting_id, *args):
        if meeting_id == failing:
            raise ValueError("a fault")
        return listed(conn, meeting_id, *args)

    monkeypatch.setattr(store, "_listed_sections", fail_once)
    assert store.backfill_action_items(conn) == len(meetings) - 1
    assert {item.meeting_id for item in store.list_action_items(conn)} == set(meetings) - {failing}
    assert store.revision(conn) == before + 1


def test_nothing_to_read_again_tells_nothing(two):
    conn, _ = two
    meetings_with_everything(conn)
    before = store.revision(conn)
    assert store.backfill_action_items(conn) == 0
    assert store.revision(conn) == before

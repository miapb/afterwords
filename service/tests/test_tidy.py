"""The text of a deleted meeting is gone from the database's files, and no other meeting is touched."""

import contextlib
import random
import shutil
import sqlite3
import threading
import time
from datetime import UTC, datetime, timedelta

import pytest

from meetingnotes import api, store, tidy
from meetingnotes.db.connection import connect
from meetingnotes.models import Segment
from test_api import client_for
from test_cli import run
from test_compare import database_at

NOW = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)
GONE, KEPT = "kvx{}qdeleted", "bwz{}jstays"


def words(kind, where, n):
    """Words of their own for each place. SQLite can leave out the beginning of a word."""
    return " ".join(kind.format(f"{where}{i}x") for i in range(n))


def add_meeting(conn, kind):
    """A meeting with text in every kind of place, some of it longer than a page of the file."""
    at = "2026-12-26T12:00:00+00:00"
    meeting = conn.execute(
        "INSERT INTO meetings (title, started_at, space, status, engine, recorded, created_at)"
        " VALUES (?, ?, 'work', 'done', 'claude_api', 0, ?)",
        (words(kind, "title", 2), at, at),
    ).lastrowid

    def add(table, **values):
        names = ", ".join(["meeting_id", *values])
        marks = ", ".join("?" * (len(values) + 1))
        conn.execute(f"INSERT INTO {table} ({names}) VALUES ({marks})", (meeting, *values.values()))

    add("speakers", label="Speaker 1", display_name=words(kind, "name", 1))
    for i in range(60):
        add("segments", start_ms=i, end_ms=i + 1, track="mic", text=words(kind, f"said{i}n", 9))
    add("notes", body_markdown=words(kind, "note", 500), updated_at=at)
    add("summaries", engine="e", model="m", body_markdown=words(kind, "summary", 500), created_at=at)
    add("other_notes", author="A", body_markdown=words(kind, "other", 500), created_at=at, updated_at=at)
    add("note_pictures", mime="image/png", size_bytes=1, data=words(kind, "pic", 900).encode(), created_at=at)
    comparison = {name: words(kind, name[:4], 300) for name in ("result_json", "generated_markdown")}
    add(
        "comparisons", engine="e", model="m", body_markdown=words(kind, "compared", 300), created_at=at,
        notes_hash="h", **comparison,
    )
    question, answer = words(kind, "question", 9), words(kind, "answer", 300)
    add("questions", question=question, state="answered", answer_markdown=answer, created_at=at)
    task = words(kind, "task", 9)
    add(
        "action_items", position=0, task=task, owner=words(kind, "owner", 1), match_key=task,
        source="summary", created_at=at, updated_at=at,
    )
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'deleted_action_items'").fetchone():
        add("deleted_action_items", position=1, read_from=words(kind, "struck", 9))
    return meeting


def add_code(conn, meeting):
    """What the Code tab kept until 0.5.0, in every place that had text."""
    at = "2026-12-26T12:00:00+00:00"

    def add(table, **values):
        names, marks = ", ".join(values), ", ".join("?" * len(values))
        return conn.execute(f"INSERT INTO {table} ({names}) VALUES ({marks})", (*values.values(),)).lastrowid

    def text(where, n=1):
        return words(GONE, where, n)

    repo = add("repos", path=text("repo"), name=text("reponame"), space="work", created_at=at)
    for i in range(20):
        file = add("code_files", repo_id=repo, path=text(f"file{i}n"), size=1, mtime_ns=1, sha256="s")
        add("code_symbols", file_id=file, name=text(f"symbol{i}n"), kind="function", line=1)
        add(
            "code_chunks", file_id=file, start_line=1, end_line=9, terms=text(f"terms{i}n", 20),
            text=text(f"code{i}n", 300),
        )
    add("code_match_runs", meeting_id=meeting, space="work", computed_at=at, topic_count=1)
    add(
        "code_matches", meeting_id=meeting, topic_index=0, topic=text("topic", 9), topic_kind="heading",
        repo_id=repo, path=text("match"), line=1, score=1.0,
    )
    add("code_insights", meeting_id=meeting, state="done", body_markdown=text("insight", 500), created_at=at)


def left(path, kind=GONE):
    """How often text of this kind is in the database's files."""
    end = kind.split("{}")[1].encode()
    return {f.name: f.read_bytes().count(end) for f in path.parent.glob(f"{path.name}*")}


def nothing_left(path):
    return not any(left(path).values())


def nothing_left_while_open(path):
    """Windows does not let a file be read while the app holds a lock in it. Then this look does not count."""
    try:
        return nothing_left(path)
    except PermissionError:
        return False


def content(conn, like=None):
    """Every row, except how far this work is and what only counts changes. With like, which can be of an
    older version, only the columns that it has."""
    tables = [
        r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE '%_fts%'"
            " AND name NOT IN ('tidy', 'revision') ORDER BY name"
        )
    ]
    columns = like or [(t, *(c[1] for c in conn.execute(f"PRAGMA table_info({t})"))) for t in tables]
    return {
        (t, *names): sorted(map(tuple, conn.execute(f"SELECT {', '.join(names)} FROM {t}")), key=repr)
        for t, *names in columns
    }


def sound(conn):
    for table in tidy._SEARCH:
        conn.execute(f"INSERT INTO {table} ({table}, rank) VALUES ('integrity-check', 1)")
    hits = conn.execute("SELECT COUNT(*) FROM notes_fts WHERE notes_fts MATCH ?", (words(KEPT, "note", 1),))
    return conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok" and hits.fetchone()[0] == 2


@pytest.fixture
def path(tmp_path):
    return tmp_path / "test.db"


@pytest.fixture
def meetings(conn):
    """A meeting between two that stay."""
    conn.execute("UPDATE tidy SET deletes = 0, rewrite = 0")
    return [add_meeting(conn, kind) for kind in (KEPT, GONE, KEPT)]


def test_every_search_table_with_text_of_meetings_is_known(conn):
    found = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE sql LIKE '%USING fts5%'")}
    assert found == set(tidy._SEARCH)


@pytest.mark.parametrize("small", [True, False])
def test_the_text_of_a_deleted_meeting_is_gone_from_the_files(conn, path, meetings, monkeypatch, small):
    anew = []
    if not small:
        monkeypatch.setattr(tidy, "_SMALL_PAGES", 1)
        monkeypatch.setattr(tidy, "_MERGE_PAGES", 2)
        monkeypatch.setattr(tidy, "_rebuild", lambda conn, table: anew.append(table))
    assert not nothing_left(path)
    store.delete_meeting(conn, meetings[1])
    others = content(conn)
    assert not nothing_left(path)
    assert tidy.clean(conn)
    assert nothing_left(path) and not anew
    assert content(conn) == others and sound(conn)
    assert conn.execute("SELECT deletes FROM tidy").fetchone()[0] == 0


def test_a_search_table_whose_words_stay_after_a_merge_is_made_anew(conn, path, meetings, monkeypatch):
    monkeypatch.setattr(tidy, "_SMALL_PAGES", 1)
    monkeypatch.setattr(tidy, "_merge", lambda conn, table, stopped: True)
    store.delete_meeting(conn, meetings[1])
    assert tidy.clean(conn)
    assert nothing_left(path) and sound(conn)


def test_a_stop_halfway_is_finished_the_next_time(conn, path, meetings, monkeypatch):
    monkeypatch.setattr(tidy, "_SMALL_PAGES", 1)
    monkeypatch.setattr(tidy, "_MERGE_PAGES", 1)
    store.delete_meeting(conn, meetings[1])
    for steps in (0, 1, 3, 9):
        looks = iter([False] * steps)
        assert not tidy.clean(conn, lambda looks=looks: next(looks, True))
    store.delete_meeting(conn, meetings[2])
    assert conn.execute("SELECT deletes FROM tidy").fetchone()[0] == 2
    assert tidy.clean(conn)
    assert nothing_left(path)
    assert conn.execute("SELECT deletes FROM tidy").fetchone()[0] == 0


def test_a_meeting_deleted_meanwhile_is_not_forgotten(conn, path, meetings):
    store.delete_meeting(conn, meetings[1])
    looks = iter([lambda: False, lambda: not store.delete_meeting(conn, meetings[2])])
    assert tidy.clean(conn, lambda: next(looks, lambda: False)())
    assert conn.execute("SELECT deletes FROM tidy").fetchone()[0] == 1


def test_text_that_was_written_again_and_again_is_gone_too(conn, path):
    """Rows that grow and shrink move between the pages of the file."""
    rnd = random.Random(5)
    kinds = [GONE if i % 5 == 0 else KEPT for i in range(15)]
    ids = [store.create_notes_meeting(conn, title="", space="work", engine="ollama").id for _ in kinds]
    for meeting, kind in zip(ids, kinds, strict=True):
        store.save_note(conn, meeting, words(kind, "note", 5))
        lines = [Segment(i, i + 1, words(kind, "said", 5), "mic") for i in range(9)]
        store.replace_segments(conn, meeting, lines)
    for _ in range(400):
        i = rnd.randrange(15)
        text = words(kinds[i], rnd.choice("abcdef"), rnd.choice((1, 5, 20, 150)))
        if rnd.random() < 0.5:
            store.save_note(conn, ids[i], text)
        else:
            store.update_meeting(conn, ids[i], title=text)
    for meeting, kind in zip(ids, kinds, strict=True):
        if kind == GONE:
            store.delete_meeting(conn, meeting)
    assert tidy.clean(conn)
    assert nothing_left(path)


def test_the_looks_go_on_after_an_error(conn, path, meetings, monkeypatch):
    """Soon when someone else was writing, and later for other errors."""
    store.delete_meeting(conn, meetings[1])
    real, waits, errors = tidy.clean, [], [("locked", sqlite3.SQLITE_BUSY), ("full", sqlite3.SQLITE_FULL)]

    def clean(conn, stopped):
        if errors:
            text, code = errors.pop(0)
            exc = sqlite3.OperationalError(text)
            exc.sqlite_errorcode = code
            raise exc
        return real(conn)

    class Stop(threading.Event):
        def wait(self, timeout=None):
            waits.append(timeout)
            return len(waits) > 3

    monkeypatch.setattr(tidy, "clean", clean)
    tidy.loop(lambda: connect(path), Stop(), pytest.fail)
    assert waits == [tidy.LOOK_EVERY_S, tidy.LOOK_EVERY_S, tidy.AFTER_ERROR_S, tidy.LOOK_EVERY_S]
    assert nothing_left(path)


@pytest.mark.parametrize("found_by", ["the cleaning", "a request"])
def test_a_database_found_damaged_is_left_alone(deps, monkeypatch, found_by):
    tries = []

    def broken(conn, stopped):
        tries.append(conn)
        exc = sqlite3.DatabaseError("database disk image is malformed")
        exc.sqlite_errorcode = sqlite3.SQLITE_CORRUPT
        raise exc

    monkeypatch.setattr(tidy, "clean", broken)
    monkeypatch.setattr(tidy, "LOOK_EVERY_S", 0.01 if found_by == "the cleaning" else 3600)
    monkeypatch.setattr(tidy, "AFTER_ERROR_S", 0.01)
    if found_by == "a request":
        monkeypatch.setattr(store, "list_tags", lambda conn: broken(conn, None))
    with client_for(deps) as client:
        if found_by == "a request":
            assert client.get("/tags").status_code == 500
        until = time.monotonic() + 20
        while not client.get("/backup").json()["damaged"] and time.monotonic() < until:
            time.sleep(0.01)
        time.sleep(0.1)
        assert len(tries) == 1
    assert len(tries) == 1


def test_someone_who_reads_is_not_waited_for(conn, path, meetings):
    store.delete_meeting(conn, meetings[1])
    with contextlib.closing(connect(path)) as reader:
        reader.execute("BEGIN")
        reader.execute("SELECT COUNT(*) FROM meetings").fetchone()
        assert not tidy.clean(conn)
        reader.execute("COMMIT")
        assert tidy.clean(conn)
    assert nothing_left(path)
    assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000


@pytest.fixture(params=["0.4.0", "test version"])
def older(request, tmp_path, monkeypatch):
    """A database of 0.4.0 with code, from which a meeting was deleted; also after a test version of 0.5.0
    that took the code out and left its text in the file."""
    path = tmp_path / "meetingnotes.db"
    conn = database_at(path, monkeypatch, 36)
    ids = [add_meeting(conn, kind) for kind in (KEPT, GONE, KEPT)]
    add_code(conn, ids[0])
    conn.execute("DELETE FROM meetings WHERE id = ?", (ids[1],))
    others = {
        (table, *columns): [row for row in rows if "code_insights" not in row]
        for (table, *columns), rows in content(conn).items()
        if table != "repos" and not table.startswith("code_")
    }
    conn.close()
    if request.param == "test version":
        database_at(path, monkeypatch, 43).close()
    assert not nothing_left(path)
    return path, others


def look(path, others):
    """Whether the text is still there. The other meetings always are."""
    with contextlib.closing(connect(path)) as conn:
        assert content(conn, others) == others and sound(conn)
    return not nothing_left(path)


def unused_pages(path):
    with contextlib.closing(sqlite3.connect(path)) as conn:
        return conn.execute("PRAGMA freelist_count").fetchone()[0]


def test_an_older_database_is_written_anew_once(older, deps):
    path, others = older
    assert tidy.rewrite_once(deps)
    assert not look(path, others)
    left = deps.data_dir / "etilqs_a1b2"  # A copy of every meeting, after a power cut on Windows.
    left.touch()
    assert not tidy.rewrite_once(deps)
    assert not left.exists()


def test_the_copy_made_on_the_way_is_in_the_data_folder(older, deps, monkeypatch):
    path, _ = older

    def folder():
        with contextlib.closing(sqlite3.connect(":memory:")) as other:  # one setting for the whole process
            found = other.execute("PRAGMA temp_store_directory").fetchone()
        return found and found[0]

    seen = []

    class Watched(sqlite3.Connection):
        def execute(self, sql, *args):
            if sql == "VACUUM":
                seen.append(folder())
            return super().execute(sql, *args)

    def watched(self):
        return sqlite3.connect(path, isolation_level=None, factory=Watched)

    connect(path).close()
    monkeypatch.setattr(type(deps), "connect", watched)
    assert tidy.rewrite_once(deps)
    assert seen == [str(deps.data_dir)] and not folder()


@pytest.mark.parametrize("lock", ["worker_lock", "recorder_lock"])
def test_while_something_records_or_processes_an_older_database_waits_for_the_next_start(older, deps, lock):
    path, others = older
    used = getattr(deps, lock)()
    assert used.acquire()
    assert not tidy.rewrite_once(deps)
    used.release()
    assert look(path, others)
    assert tidy.rewrite_once(deps)
    assert not look(path, others)


def test_with_too_little_space_an_older_database_waits_for_the_next_start(older, deps, monkeypatch):
    path, others = older
    real = shutil.disk_usage
    monkeypatch.setattr(shutil, "disk_usage", lambda p: real(p)._replace(free=path.stat().st_size))
    assert not tidy.rewrite_once(deps)
    assert look(path, others)
    monkeypatch.setattr(shutil, "disk_usage", real)
    assert tidy.rewrite_once(deps)
    assert not look(path, others)


def test_a_stop_while_the_database_is_written_anew_changes_nothing_for_a_week(older, deps, monkeypatch):
    path, others = older
    connect(path).close()

    class Stopped(sqlite3.Connection):
        def execute(self, sql, *args):
            if sql == "VACUUM":
                # Halfway: SQLite asks after every few hundred steps whether to go on.
                asked = iter(range(20))
                self.set_progress_handler(lambda: next(asked, None) is None, 200)
            return super().execute(sql, *args)

    def stopping(self):
        conn = sqlite3.connect(path, isolation_level=None, factory=Stopped)
        conn.execute("PRAGMA secure_delete = ON")
        return conn

    with monkeypatch.context() as patch:
        patch.setattr(type(deps), "connect", stopping)
        assert not tidy.rewrite_once(deps, NOW)
    # Not at every start, which would be slow each time.
    for later in (timedelta(minutes=1), timedelta(days=6)):
        assert not tidy.rewrite_once(deps, NOW + later)
    # Some versions of SQLite have overwritten all of the text by then, as the search tables are made anew
    # first, so the unused pages tell that the rest is as it was.
    look(path, others)
    assert unused_pages(path) > 0
    assert tidy.rewrite_once(deps, NOW + timedelta(days=8))
    assert unused_pages(path) == 0
    assert not look(path, others)


def test_the_start_of_the_service_writes_an_older_database_anew(older, deps, monkeypatch):
    path, others = older
    assert deps.db_path == path
    monkeypatch.setattr(api, "serve", lambda *args, **kwargs: None)
    assert run(deps, "serve")[0] == 0
    assert not look(path, others)


def test_a_damaged_database_is_not_written_anew(older, deps, monkeypatch):
    seen = []
    monkeypatch.setattr(api, "serve", lambda deps, **kwargs: seen.append(kwargs["recovery"]))
    monkeypatch.setattr("meetingnotes.db.safety.database_damaged", lambda path: True)
    monkeypatch.setattr(tidy, "rewrite_once", lambda deps: seen.append("rewritten"))
    assert run(deps, "serve")[0] == 0
    assert seen == ["damaged"]


@pytest.mark.parametrize("quit_at_once", [True, False])
def test_a_meeting_deleted_in_the_app_is_gone_from_the_files(deps, monkeypatch, quit_at_once):
    monkeypatch.setattr(tidy, "LOOK_EVERY_S", 3600 if quit_at_once else 0.01)
    with contextlib.closing(deps.connect()) as conn:
        ids = [add_meeting(conn, kind) for kind in (KEPT, GONE, KEPT)]
    with client_for(deps) as client:
        assert client.delete(f"/meetings/{ids[1]}").status_code == 204
        if not quit_at_once:
            until = datetime.now(UTC) + timedelta(seconds=20)
            while not (gone := nothing_left_while_open(deps.db_path)) and datetime.now(UTC) < until:
                client.get("/health")
            assert gone
    assert nothing_left(deps.db_path)
    assert any(left(deps.db_path, KEPT).values())


def test_a_quit_does_not_wait_for_a_cleaning_that_goes_on(deps, monkeypatch):
    over, at_stop = threading.Event(), []
    monkeypatch.setattr(api, "TIDY_STOP_TIMEOUT_S", 0.01)
    monkeypatch.setattr(tidy, "loop", lambda connect, stop, damaged: over.wait(20))
    monkeypatch.setattr(tidy, "clean_at_stop", at_stop.append)
    with client_for(deps):
        pass
    over.set()
    assert at_stop == []


def test_the_window_is_told_not_to_keep_any_answer(deps):
    with contextlib.closing(deps.connect()) as conn:
        meeting = add_meeting(conn, KEPT)
    with client_for(deps) as client:
        paths = (f"/meetings/{meeting}/transcript", "/meetings", "/nothing-here")
        answers = [client.get(path) for path in paths]
        answers.append(client.get("/meetings", headers={"Authorization": "Bearer wrong"}))
    assert [a.status_code for a in answers] == [200, 200, 404, 401]
    assert {a.headers["cache-control"] for a in answers} == {"no-store"}

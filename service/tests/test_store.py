import hashlib
import sqlite3
import threading
from importlib import resources

import pytest

from meetingnotes import store
from meetingnotes.core.prompts import (
    DEFAULT_SUMMARY_TEMPLATE,
    DEFAULT_TEMPLATES,
    EARLIER_SUMMARY_DEFAULTS,
    GENERAL_TYPE,
    MEETING_TYPES,
)
from meetingnotes.db.connection import _split, connect, known_version, migrate
from meetingnotes.models import Segment


def new_meeting(conn, **overrides):
    fields = {"title": "Sync", "space": "work", "engine": "claude_api"} | overrides
    return store.create_meeting(conn, **fields)


def test_migrate_is_idempotent(conn):
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    assert version >= 1
    assert migrate(conn) == version


def test_a_transaction_that_a_full_disk_ended_says_that_the_disk_is_full(conn):
    with pytest.raises(sqlite3.OperationalError, match="disk is full"), store.transaction(conn):
        with store.transaction(conn):
            # What SQLite does by itself when a large change does not fit.
            conn.execute("ROLLBACK")
            raise sqlite3.OperationalError("database or disk is full")
    assert not conn.in_transaction


def test_reopening_a_database_keeps_data(tmp_path):
    first = connect(tmp_path / "a.db")
    meeting = new_meeting(first)
    first.close()
    assert store.get_meeting(connect(tmp_path / "a.db"), meeting.id).title == "Sync"


def test_space_is_restricted(conn):
    with pytest.raises(store.UnknownSpaceError):
        new_meeting(conn, space="other")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE meetings SET space = 'other' WHERE id = ?", (new_meeting(conn).id,))


def test_list_meetings_filters_by_space_newest_first(conn):
    new_meeting(conn, title="old", started_at="2026-01-01T09:00:00+00:00")
    new_meeting(conn, title="new", started_at="2026-01-02T09:00:00+00:00")
    new_meeting(conn, title="mine", space="personal")
    assert [m.title for m in store.list_meetings(conn, space="work")] == ["new", "old"]
    assert len(store.list_meetings(conn)) == 3


def test_update_meeting_rejects_unknown_fields(conn):
    meeting = new_meeting(conn)
    assert store.update_meeting(conn, meeting.id, status="queued").status == "queued"
    with pytest.raises(ValueError):
        store.update_meeting(conn, meeting.id, id=99)


def test_segments_round_trip_with_speakers(conn):
    meeting = new_meeting(conn)
    store.replace_segments(
        conn,
        meeting.id,
        [
            Segment(2000, 3000, "hei på deg", "system", "others"),
            Segment(0, 1500, "hello", "mic", "me"),
        ],
    )
    segments = store.get_segments(conn, meeting.id)
    assert [(s.text, s.speaker) for s in segments] == [("hello", "me"), ("hei på deg", "others")]
    is_me = conn.execute("SELECT label, is_me FROM speakers ORDER BY label").fetchall()
    assert [tuple(r) for r in is_me] == [("me", 1), ("others", 0)]


def labelled_meeting(conn):
    meeting = new_meeting(conn)
    store.replace_segments(
        conn,
        meeting.id,
        [
            Segment(0, 1000, "one", "mic", "me"),
            Segment(1000, 2000, "two", "system", "Speaker 1"),
            Segment(2000, 3000, "three", "system", "Speaker 2"),
        ],
    )
    return meeting.id


def names(conn, meeting_id):
    return [(s.display_name or s.label, s.added) for s in store.list_speakers(conn, meeting_id)]


def test_someone_added_by_hand_stays_without_lines_and_can_be_removed(conn):
    meeting_id = labelled_meeting(conn)
    added = store.add_speaker(conn, meeting_id, "Kari")
    assert (added.display_name, added.added, added.is_me) == ("Kari", True, False)
    with pytest.raises(ValueError):
        store.add_speaker(conn, meeting_id, "kari")
    with pytest.raises(ValueError):
        store.add_speaker(conn, meeting_id, "Speaker 1")
    # Clearing away unused speakers leaves the added one.
    store.clear_speaker_labels(conn, meeting_id)
    assert names(conn, meeting_id) == [("me", False), ("Kari", True), ("others", False)]
    assert store.remove_speaker(conn, meeting_id, added.label) == 0
    assert names(conn, meeting_id) == [("me", False), ("others", False)]


def test_a_name_another_speaker_has_makes_the_two_one(conn):
    meeting_id = labelled_meeting(conn)
    store.rename_speaker(conn, meeting_id, "Speaker 1", "Kari")
    kept = store.rename_speaker(conn, meeting_id, "Speaker 2", "kari")
    assert (kept.label, kept.display_name) == ("Speaker 1", "kari")
    assert [s.speaker for s in store.get_segments(conn, meeting_id)] == ["me", "kari", "kari"]
    assert names(conn, meeting_id) == [("me", False), ("kari", False)]
    # A detected speaker named as someone added by hand takes that place, lines and all.
    store.add_speaker(conn, meeting_id, "Ola")
    kept = store.rename_speaker(conn, meeting_id, "Speaker 1", "Ola")
    assert (kept.display_name, kept.added) == ("Ola", False)
    assert [s.speaker for s in store.get_segments(conn, meeting_id)] == ["me", "Ola", "Ola"]
    # The user's own speaker is the one that stays.
    mine = store.rename_speaker(conn, meeting_id, "me", "Ola")
    assert (mine.label, mine.is_me) == ("me", True)
    assert [s.speaker for s in store.get_segments(conn, meeting_id)] == ["Ola", "Ola", "Ola"]
    assert names(conn, meeting_id) == [("Ola", False)]
    with pytest.raises(KeyError):
        store.rename_speaker(conn, meeting_id, "Speaker 9", "x")


def test_others_and_a_busy_meeting_are_never_made_one_with_someone(conn):
    meeting_id = labelled_meeting(conn)
    store.remove_speaker(conn, meeting_id, "Speaker 2")
    for label, name in (("others", "Speaker 1"), ("Speaker 1", "others"), ("me", "Others")):
        with pytest.raises(ValueError):
            store.rename_speaker(conn, meeting_id, label, name)
    with pytest.raises(ValueError):
        store.rename_speaker(conn, meeting_id, "Speaker 1", "me", busy=True)
    # A plain rename goes through while busy, and nothing above changed a line.
    assert store.rename_speaker(conn, meeting_id, "Speaker 1", "Kari", busy=True).display_name == "Kari"
    assert [s.speaker for s in store.get_segments(conn, meeting_id)] == ["me", "Kari", "others"]


def test_a_line_that_nobody_was_put_to_yet_says_which_track_it_is(conn):
    meeting = new_meeting(conn)
    lines = [Segment(0, 900, "hi", "mic"), Segment(1000, 1900, "hello", "system")]
    store.replace_segments(conn, meeting.id, lines)
    # Also what a summary and an export are made from.
    assert [s.speaker for s in store.get_segments(conn, meeting.id)] == ["me", "others"]
    assert [s.speaker for s in store.segments_by_name(conn, meeting.id)[0]] == ["me", "others"]
    assert [s.speaker for s in store.get_segments(conn, meeting.id, raw_labels=True)] == [None, None]


def test_replace_segments_for_one_track_leaves_the_other(conn):
    meeting = new_meeting(conn)
    store.replace_segments(conn, meeting.id, [Segment(0, 1, "a", "mic"), Segment(0, 1, "b", "system")])
    store.replace_segments(conn, meeting.id, [Segment(0, 1, "c", "mic")], track="mic")
    assert sorted(s.text for s in store.get_segments(conn, meeting.id)) == ["b", "c"]


def test_speaker_labels_wait_while_something_else_is_saved(conn, tmp_path):
    meeting = new_meeting(conn)
    store.replace_segments(conn, meeting.id, [Segment(0, 1, "a", "system")])
    line = store.get_segments(conn, meeting.id)[0].id
    other = connect(tmp_path / "test.db")
    other.execute("BEGIN IMMEDIATE")
    other.execute("UPDATE meetings SET title = 'New title' WHERE id = ?", (meeting.id,))
    done = threading.Timer(0.2, other.execute, ["COMMIT"])
    done.start()
    try:
        store.set_segment_speakers(conn, meeting.id, {line: "S1"})
    finally:
        done.join()
        other.close()
    assert [s.speaker for s in store.get_segments(conn, meeting.id, raw_labels=True)] == ["S1"]
    assert store.get_meeting(conn, meeting.id).title == "New title"


def test_renamed_speaker_shows_display_name(conn):
    meeting = new_meeting(conn)
    store.replace_segments(conn, meeting.id, [Segment(0, 1, "a", "system", "S1")])
    conn.execute("UPDATE speakers SET display_name = 'Kari' WHERE label = 'S1'")
    assert store.get_segments(conn, meeting.id)[0].speaker == "Kari"
    assert store.get_segments(conn, meeting.id, raw_labels=True)[0].speaker == "S1"


def test_note_is_upserted(conn):
    meeting = new_meeting(conn)
    assert store.get_note(conn, meeting.id) == ""
    store.save_note(conn, meeting.id, "first")
    store.save_note(conn, meeting.id, "second")
    assert store.get_note(conn, meeting.id) == "second"


def test_summaries_keep_every_version(conn):
    meeting = new_meeting(conn)
    template_id, prompt = store.get_template(conn, "summary")
    assert "transcript" in prompt
    for body in ("v1", "v2"):
        store.add_summary(
            conn, meeting.id, engine="ollama", model="m", template_id=template_id, body_markdown=body
        )
    assert store.latest_summary(conn, meeting.id).body_markdown == "v2"
    assert conn.execute("SELECT count(*) FROM summaries").fetchone()[0] == 2


def test_next_job_prefers_interrupted_job_then_oldest(conn):
    first = store.enqueue_job(conn, new_meeting(conn).id)
    second = store.enqueue_job(conn, new_meeting(conn).id)
    assert store.next_job(conn).id == first.id
    store.update_job(conn, second.id, state="running", step="merge")
    resumed = store.next_job(conn)
    assert (resumed.id, resumed.step) == (second.id, "merge")
    store.update_job(conn, second.id, state="done")
    store.update_job(conn, first.id, state="failed", error="boom")
    assert store.next_job(conn) is None


def test_step_timings(conn):
    meeting = new_meeting(conn)
    job = store.enqueue_job(conn, meeting.id)
    store.record_step_run(conn, job.id, "transcribe", store.now_iso(), 12.5)
    assert store.step_timings(conn, meeting.id) == [("transcribe", 12.5)]


def test_deleting_a_meeting_removes_its_rows(conn):
    meeting = new_meeting(conn)
    store.replace_segments(conn, meeting.id, [Segment(0, 1, "a", "mic", "me")])
    store.save_note(conn, meeting.id, "n")
    store.enqueue_job(conn, meeting.id)
    conn.execute("DELETE FROM meetings WHERE id = ?", (meeting.id,))
    for table in ("segments", "speakers", "notes", "jobs"):
        assert conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0


def test_get_job_of_an_unknown_id_raises_key_error(conn):
    with pytest.raises(KeyError):
        store.get_job(conn, 42)


def test_latest_job_is_the_newest_for_that_meeting(conn):
    meeting, other = new_meeting(conn), new_meeting(conn)
    assert store.latest_job(conn, meeting.id) is None
    store.enqueue_job(conn, meeting.id)
    newest = store.enqueue_job(conn, meeting.id, step="summarize")
    store.enqueue_job(conn, other.id)
    assert store.latest_job(conn, meeting.id) == newest


def test_start_job_attempt_counts_and_clears_the_error(conn):
    job = store.enqueue_job(conn, new_meeting(conn).id)
    assert job.attempts == 0
    store.update_job(conn, job.id, error="boom")
    started = store.start_job_attempt(conn, job.id)
    assert (started.state, started.error, started.attempts) == ("running", None, 1)
    assert store.start_job_attempt(conn, job.id).attempts == 2


def test_start_job_attempt_leaves_a_job_that_was_stopped_meanwhile(conn):
    job = store.enqueue_job(conn, new_meeting(conn).id)
    stopped = store.update_job(conn, job.id, state="failed", error="stopped")
    assert store.start_job_attempt(conn, job.id) == stopped


def test_summary_remembers_its_job(conn):
    meeting = new_meeting(conn)
    job = store.enqueue_job(conn, meeting.id)
    assert not store.job_has_summary(conn, job.id)
    summary = store.add_summary(
        conn, meeting.id, engine="ollama", model="m", template_id=None, body_markdown="v1", job_id=job.id
    )
    assert summary.job_id == job.id
    assert store.job_has_summary(conn, job.id)
    conn.execute("DELETE FROM jobs WHERE id = ?", (job.id,))
    assert store.latest_summary(conn, meeting.id).job_id is None


def test_duration_is_stored_on_the_meeting(conn):
    meeting = new_meeting(conn)
    assert meeting.duration_ms is None
    assert store.update_meeting(conn, meeting.id, duration_ms=1234).duration_ms == 1234


def test_meetings_recording(conn):
    assert not store.any_meeting_recording(conn)
    live = new_meeting(conn)
    store.update_meeting(conn, new_meeting(conn).id, status="done")
    assert store.any_meeting_recording(conn)
    assert [m.id for m in store.meetings_recording(conn)] == [live.id]


def test_delete_meeting(conn):
    meeting = new_meeting(conn)
    store.delete_meeting(conn, meeting.id)
    with pytest.raises(KeyError):
        store.get_meeting(conn, meeting.id)


def test_list_meetings_filters_by_status_tag_and_start(conn):
    a = new_meeting(conn, title="a", started_at="2026-03-01T09:00:00+00:00")
    b = new_meeting(conn, title="b", started_at="2026-03-02T09:00:00+00:00")
    store.update_meeting(conn, b.id, status="done")
    tag = store.create_tag(conn, "kunde")
    store.add_meeting_tag(conn, a.id, tag.id)
    assert [m.title for m in store.list_meetings(conn, status="done")] == ["b"]
    assert [m.title for m in store.list_meetings(conn, tag_id=tag.id)] == ["a"]
    titles = [m.title for m in store.list_meetings(conn, started_from="2026-03-02T09:00:00+00:00")]
    assert titles == ["b"]
    titles = [m.title for m in store.list_meetings(conn, started_before="2026-03-02T09:00:00+00:00")]
    assert titles == ["a"]


def test_space_can_be_updated(conn):
    meeting = new_meeting(conn)
    assert store.update_meeting(conn, meeting.id, space="personal").space == "personal"


def test_tags_count_meetings_and_cascade(conn):
    a, b = new_meeting(conn), new_meeting(conn)
    tag = store.create_tag(conn, "Kunde", "#aabbcc")
    other = store.create_tag(conn, "admin")
    for meeting in (a, b):
        store.add_meeting_tag(conn, meeting.id, tag.id)
    store.add_meeting_tag(conn, a.id, tag.id)
    assert [(t.name, t.meeting_count) for t in store.list_tags(conn)] == [("admin", 0), ("Kunde", 2)]
    assert store.tags_by_meeting(conn, [a.id, b.id, 99]) == {
        a.id: [store.get_tag(conn, tag.id)], b.id: [store.get_tag(conn, tag.id)], 99: []
    }
    with pytest.raises(sqlite3.IntegrityError):
        store.create_tag(conn, "KUNDE")
    assert store.update_tag(conn, tag.id, color=None).color is None
    store.remove_meeting_tag(conn, a.id, tag.id)
    assert store.get_tag(conn, tag.id).meeting_count == 1
    store.delete_meeting(conn, b.id)
    assert store.get_tag(conn, tag.id).meeting_count == 0
    assert store.delete_tag(conn, other.id) is True
    assert store.delete_tag(conn, other.id) is False
    with pytest.raises(KeyError):
        store.update_tag(conn, other.id, name="x")
    with pytest.raises(ValueError):
        store.update_tag(conn, tag.id, id=5)


def test_speakers_can_be_renamed_and_reset(conn):
    meeting = new_meeting(conn)
    segments = [Segment(0, 1, "hei", "mic", "me"), Segment(2, 3, "ja", "system", "S1")]
    store.replace_segments(conn, meeting.id, segments)
    assert [s.label for s in store.list_speakers(conn, meeting.id)] == ["me", "S1"]
    assert store.rename_speaker(conn, meeting.id, "S1", "Kari").display_name == "Kari"
    assert [s.speaker for s in store.get_segments(conn, meeting.id)] == ["me", "Kari"]
    assert [s.speaker for s in store.get_segments(conn, meeting.id, raw_labels=True)] == ["me", "S1"]
    store.rename_speaker(conn, meeting.id, "S1", None)
    assert store.get_segments(conn, meeting.id)[1].speaker == "S1"
    with pytest.raises(KeyError):
        store.rename_speaker(conn, meeting.id, "S9", "x")
    assert store.has_transcript(conn, meeting.id) and not store.has_transcript(conn, 99)
    other = new_meeting(conn)
    store.replace_segments(conn, other.id, [Segment(0, 1, " \n\t", "mic", "me")])
    assert not store.has_transcript(conn, other.id)


def test_summary_versions_newest_first_and_per_meeting(conn):
    a, b = new_meeting(conn), new_meeting(conn)
    first = store.add_summary(conn, a.id, engine="ollama", model="m", template_id=None, body_markdown="1")
    second = store.add_summary(
        conn, a.id, engine="claude_api", model="m", template_id=None, body_markdown="2"
    )
    assert [s.id for s in store.list_summaries(conn, a.id)] == [second.id, first.id]
    assert store.get_summary(conn, a.id, first.id) == first
    with pytest.raises(KeyError):
        store.get_summary(conn, b.id, first.id)


def test_templates_are_seeded_editable_and_have_defaults(conn):
    # Reading does not write: seeding is done once, at service start or by the summarize step.
    assert store.list_templates(conn) == []
    store.seed_templates(conn)
    store.seed_templates(conn)
    templates = store.list_templates(conn)
    assert [t.kind for t in templates] == [
        "summary", "combine", "ask", "resolve", *["summary"] * 5
    ]
    summary = templates[0]
    assert store.default_prompt(summary.name) == summary.prompt
    assert store.set_template_prompt(conn, summary.id, "p").prompt == "p"
    assert store.default_prompt("Mine") is None
    with pytest.raises(KeyError):
        store.set_template_prompt(conn, 99, "p")
    with pytest.raises(KeyError):
        store.get_template_by_id(conn, 99)


def test_job_engine_latest_and_active_jobs(conn):
    a, b = new_meeting(conn), new_meeting(conn)
    first = store.enqueue_job(conn, a.id)
    store.update_job(conn, first.id, state="done")
    redo = store.enqueue_job(conn, a.id, step="summarize", engine="claude_api")
    other = store.enqueue_job(conn, b.id)
    store.update_job(conn, other.id, state="running")
    assert redo.engine == "claude_api" and first.engine is None
    latest = store.latest_jobs(conn, [a.id, b.id])
    assert {k: j.id for k, j in latest.items()} == {a.id: redo.id, b.id: other.id}
    assert store.latest_jobs(conn, []) == {}
    assert [j.id for j in store.active_jobs(conn)] == [other.id, redo.id]


def test_revision_counts_list_changes_but_not_progress_or_notes(conn):
    start = store.revision(conn)
    meeting = new_meeting(conn)
    job = store.enqueue_job(conn, meeting.id)
    after_insert = store.revision(conn)
    assert after_insert == start + 2
    store.update_job(conn, job.id, progress=0.5)
    store.save_note(conn, meeting.id, "x")
    assert store.revision(conn) == after_insert
    store.update_job(conn, job.id, step="label")
    tag = store.create_tag(conn, "t")
    store.add_meeting_tag(conn, meeting.id, tag.id)
    store.add_summary(conn, meeting.id, engine="e", model="m", template_id=None, body_markdown="s")
    assert store.revision(conn) == after_insert + 4


def test_split_keeps_trigger_bodies_whole():
    sql = """-- a comment; with a semicolon
CREATE TABLE a (x INTEGER);
CREATE TRIGGER t AFTER INSERT ON a BEGIN UPDATE a SET x = 1; DELETE FROM a WHERE x = 2; END;
INSERT INTO a VALUES (';')"""
    parts = _split(sql)
    assert len(parts) == 3
    assert parts[1].startswith("CREATE TRIGGER") and parts[1].endswith("END;")
    assert parts[2] == "INSERT INTO a VALUES (';');"


def test_the_migrations_are_numbered_from_one_without_a_gap_or_a_double():
    names = [f.name for f in resources.files("meetingnotes.db.migrations").iterdir()]
    numbers = sorted(int(name.split("_")[0]) for name in names if name.endswith(".sql"))
    assert numbers == list(range(1, len(numbers) + 1))
    assert known_version() == numbers[-1]


def test_an_old_database_ends_at_the_latest_migration(tmp_path):
    old = sqlite3.connect(tmp_path / "a.db", isolation_level=None)
    first = resources.files("meetingnotes.db.migrations").joinpath("001_initial.sql")
    old.executescript(first.read_text(encoding="utf-8"))
    old.execute("PRAGMA user_version = 1")
    old.close()
    conn = connect(tmp_path / "a.db")
    assert conn.execute("PRAGMA user_version").fetchone()[0] == known_version()
    conn.close()


def test_a_new_database_is_at_the_latest_migration(conn):
    assert conn.execute("PRAGMA user_version").fetchone()[0] == known_version()
    assert "engine" in {r["name"] for r in conn.execute("PRAGMA table_info(jobs)")}


def test_migration_2_keeps_the_data_of_a_version_1_database(tmp_path):
    old = sqlite3.connect(tmp_path / "a.db", isolation_level=None)
    first = resources.files("meetingnotes.db.migrations").joinpath("001_initial.sql")
    old.executescript(first.read_text(encoding="utf-8"))
    old.execute("PRAGMA user_version = 1")
    old.execute(
        "INSERT INTO meetings (title, started_at, space, status, engine)"
        " VALUES ('Sync', '2026-01-01T09:00:00+00:00', 'work', 'done', 'claude')"
    )
    old.execute("INSERT INTO jobs (meeting_id, step, state, created_at) VALUES (1, 'cleanup', 'done', 'x')")
    old.close()
    conn = connect(tmp_path / "a.db")
    assert store.get_meeting(conn, 1).title == "Sync"
    assert store.latest_job(conn, 1).engine is None
    before = store.revision(conn)
    store.update_meeting(conn, 1, title="Standup")
    assert store.revision(conn) == before + 1


def test_meetings_and_jobs_take_only_known_engines(conn):
    with pytest.raises(ValueError, match="unknown summary engine"):
        new_meeting(conn, engine="Claude")
    meeting = new_meeting(conn)
    with pytest.raises(ValueError):
        store.update_meeting(conn, meeting.id, engine="gpt")
    with pytest.raises(ValueError):
        store.enqueue_job(conn, meeting.id, engine="gpt")
    # The database refuses it too, whatever writes it.
    with pytest.raises(sqlite3.DatabaseError, match="unknown summary engine"):
        conn.execute("UPDATE meetings SET engine = 'gpt' WHERE id = ?", (meeting.id,))
    assert store.get_meeting(conn, meeting.id).engine == "claude_api"


def test_migration_2_repairs_engine_names_from_a_hand_edited_settings_file(tmp_path):
    old = sqlite3.connect(tmp_path / "a.db", isolation_level=None)
    first = resources.files("meetingnotes.db.migrations").joinpath("001_initial.sql")
    old.executescript(first.read_text(encoding="utf-8"))
    old.execute("PRAGMA user_version = 1")
    for engine in ("Claude", " ollama ", "gpt", "ollama"):
        old.execute(
            "INSERT INTO meetings (title, started_at, space, status, engine)"
            " VALUES ('x', '2026-01-01T09:00:00+00:00', 'work', 'done', ?)",
            (engine,),
        )
    old.close()
    conn = connect(tmp_path / "a.db")
    assert [m.engine for m in sorted(store.list_meetings(conn), key=lambda m: m.id)] == [
        "claude_api", "ollama", "claude_api", "ollama"
    ]
    conn.close()


def test_meeting_ids(conn):
    a, b = new_meeting(conn), new_meeting(conn)
    assert store.meeting_ids(conn) == {a.id, b.id}


def test_migration_16_moves_the_sign_in_engine_to_the_own_key_engine(tmp_path):
    path = tmp_path / "old.db"
    raw = sqlite3.connect(path)
    files = sorted(
        (f for f in resources.files("meetingnotes.db.migrations").iterdir() if f.name.endswith(".sql")),
        key=lambda f: f.name,
    )
    for f in files[:15]:
        for statement in _split(f.read_text(encoding="utf-8")):
            raw.execute(statement)
    raw.execute("PRAGMA user_version = 15")
    raw.execute(
        "INSERT INTO meetings (id, title, started_at, space, status, engine)"
        " VALUES (1, 'Sync', '2026-01-01T09:00:00+00:00', 'work', 'done', 'claude')"
    )
    raw.execute(
        "INSERT INTO jobs (id, meeting_id, step, state, created_at, engine, destination)"
        " VALUES (1, 1, 'summarize', 'queued', 't', 'claude', 'claude-code'),"
        " (2, 1, 'summarize', 'done', 't', 'claude', 'claude-code'),"
        " (3, 1, 'transcribe', 'queued', 't', NULL, 'claude-code')"
    )
    raw.execute(
        "INSERT INTO summaries (id, meeting_id, engine, model, body_markdown, created_at)"
        " VALUES (1, 1, 'claude', 'm', 'body', 't')"
    )
    raw.commit()
    raw.close()

    conn = connect(path)
    assert conn.execute("SELECT engine FROM meetings").fetchone()[0] == "claude_api"
    jobs = [tuple(r) for r in conn.execute("SELECT engine, destination FROM jobs ORDER BY id")]
    assert jobs == [
        ("claude_api", "https://api.anthropic.com:443"),
        ("claude_api", "claude-code"),
        (None, "https://api.anthropic.com:443"),
    ]
    summary = conn.execute("SELECT engine, engine_display_name FROM summaries").fetchone()
    assert tuple(summary) == ("claude_api", "Claude (Claude Code sign-in)")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE meetings SET engine = 'claude'")
    conn.close()


def test_an_unedited_default_summary_of_an_earlier_version_gives_way_to_the_new_one(conn, monkeypatch):
    old = "The default of an earlier version."
    monkeypatch.setitem(EARLIER_SUMMARY_DEFAULTS, GENERAL_TYPE, {hashlib.sha256(old.encode()).hexdigest()})
    template_id, _ = store.get_template(conn, "summary")

    store.set_template_prompt(conn, template_id, old)
    assert store.get_template(conn, "summary") == (template_id, DEFAULT_SUMMARY_TEMPLATE)

    store.set_template_prompt(conn, template_id, old + " Mine.")
    assert store.get_template(conn, "summary") == (template_id, old + " Mine.")


@pytest.mark.parametrize("name, prompt", [(name, prompt) for name, _, prompt in MEETING_TYPES])
def test_every_meeting_type_that_nobody_edited_gets_the_new_instructions(conn, monkeypatch, name, prompt):
    old = "The default of an earlier version."
    monkeypatch.setitem(EARLIER_SUMMARY_DEFAULTS, name, {hashlib.sha256(old.encode()).hexdigest()})
    store.seed_templates(conn)

    def after(stored):
        conn.execute("UPDATE templates SET prompt = ? WHERE name = ?", (stored, name))
        store.seed_templates(conn)
        return {t.name: t.prompt for t in store.list_templates(conn)}

    unedited = after(old)
    assert unedited[name] == prompt and unedited == {t[0]: t[2] for t in DEFAULT_TEMPLATES}
    assert after(old + " Mine.")[name] == old + " Mine."

    # The old text of another type is the person's own choice for this one.
    monkeypatch.setitem(EARLIER_SUMMARY_DEFAULTS, name, set())
    monkeypatch.setitem(EARLIER_SUMMARY_DEFAULTS, "Other", {hashlib.sha256(old.encode()).hexdigest()})
    assert after(old)[name] == old


def test_the_current_defaults_are_not_listed_as_earlier_ones():
    for name, _, prompt in MEETING_TYPES:
        assert hashlib.sha256(prompt.encode()).hexdigest() not in EARLIER_SUMMARY_DEFAULTS[name]


def test_audio_that_a_job_still_has_to_read_is_not_due(conn):
    meeting = store.create_meeting(conn, title="x", space="work", engine="ollama")
    store.update_meeting(conn, meeting.id, audio_delete_after="2020-01-01T00:00:00+00:00")
    job = store.enqueue_job(conn, meeting.id, step="label")
    assert store.meetings_with_audio_due(conn) == []
    store.update_job(conn, job.id, step="cleanup", state="running")
    assert [m.id for m in store.meetings_with_audio_due(conn)] == [meeting.id]


def test_a_failed_word_list_save_keeps_the_old_list(conn):
    store.set_words(conn, ["Kari"])
    with pytest.raises(AttributeError):
        store.set_words(conn, ["Ola", None])
    assert store.get_words(conn) == ["Kari"]


def test_the_languages_a_person_uses_are_those_of_their_last_meetings(conn):
    def add(language, status="done", day=1, speech=True):
        meeting = store.create_meeting(conn, title="Sync", space="work", engine="ollama")
        if speech:
            store.replace_segments(conn, meeting.id, [Segment(0, 900, "Hello", "mic")])
        started = f"2026-03-{day:02}T09:00:00+00:00"
        return store.update_meeting(conn, meeting.id, language=language, status=status, started_at=started)

    now = add("no", status="recording", day=28)
    assert store.known_languages(conn, now.id) == []
    for _ in range(store.LAST_MEETINGS):
        add("de", day=1)
    # Heard wrong once, still to be written, and no language at all.
    add("is", day=3)
    add("sv", status="failed", day=3)
    add(None, day=3)
    for _ in range(12):
        add("no", day=4)
    for _ in range(7):
        add("en", day=5)
    for _ in range(8):
        add("fr", day=6, speech=False)
    assert store.known_languages(conn, now.id) == ["no", "en"]


def test_one_meeting_in_a_language_may_have_been_heard_wrong(conn):
    for language in ("no", "is", "no", "sv"):
        meeting = store.create_meeting(conn, title="Sync", space="work", engine="ollama")
        store.replace_segments(conn, meeting.id, [Segment(0, 900, "Hello", "mic")])
        store.update_meeting(conn, meeting.id, language=language, status="done")
    assert store.known_languages(conn, 0) == ["no"]


def test_a_meeting_in_another_language_is_written_from_the_start(conn):
    meeting = store.create_meeting(conn, title="Sync", space="work", engine="ollama")
    other = store.create_meeting(conn, title="Other", space="work", engine="ollama")
    for m in (meeting, other):
        store.update_meeting(conn, m.id, language="sv")
        store.add_live_segments(conn, m.id, "mic", [Segment(0, 900, "Hej", "mic")], 5000)
    before = store.revision(conn)
    store.write_again_in(conn, meeting.id, "no")
    assert store.get_meeting(conn, meeting.id).language == "no"
    assert store.get_segments(conn, meeting.id) == []
    assert store.live_transcript(conn, meeting.id).mic_ms == 0
    assert store.revision(conn) > before
    assert len(store.get_segments(conn, other.id)) == 1
    assert store.live_transcript(conn, other.id).mic_ms == 5000

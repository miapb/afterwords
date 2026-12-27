import io
import json
import logging
import re
import sqlite3
import time

import httpx
import pytest

from fakes import SECRET_SUMMARY, FakeEngine, make_deps
from meetingnotes import cli, exporter, jobqueue, store
from meetingnotes.core import compare, export
from meetingnotes.core.prompts import DEFAULT_COMBINE_TEMPLATE
from meetingnotes.db.connection import connect, known_version, migrate
from meetingnotes.engines.openai_compat import OpenAICompatibleEngine
from test_api import add_meeting, client_for, client_with_worker

OWN = "OWN-NOTE release on Tuesday"
OTHER = "OTHER-NOTE release on Thursday, budget review in May"
AUTHOR = "Colleague A"
DRAFT = "## Decisions\n- COMBINED-DRAFT release next week (to confirm: Tuesday or Thursday)"
POINT = "SHARED-POINT release next week"
SECRETS = (OWN, OTHER, AUTHOR, "COMBINED-DRAFT", "SHARED-POINT", "OWN-NOTE", "OTHER-NOTE")
FOREIGN_LINE = 999_999


def compare_reply(system: str, user: str) -> str:
    if "<comparison>" not in system:
        return f" {SECRET_SUMMARY} "
    ids = [int(x) for x in re.findall(r"^#(\d+) ", user, re.MULTILINE)]
    data = {
        "shared": [{"point": POINT, "sources": ["N1", "N2"]}],
        "only_in_one": [{"point": "Budget review in May", "source": "N2"}],
        "disagreements": [
            {
                "topic": "Release day",
                "claims": [{"source": "N1", "claim": "Tuesday"}, {"source": "N2", "claim": "Thursday"}],
                "transcript": {
                    "lines": ids[:1] + [FOREIGN_LINE],
                    "supports": "N1" if ids else None,
                    "comment": "The first line says it.",
                },
            }
        ],
    }
    return f"Here you go.\n<comparison>\n{json.dumps(data)}\n</comparison>\n<combined>\n{DRAFT}\n</combined>"


@pytest.fixture
def engine():
    return FakeEngine(reply=compare_reply)


@pytest.fixture
def cdeps(tmp_path, monkeypatch, engine):
    return make_deps(tmp_path, monkeypatch, engine=engine)


def with_notes(deps, meeting_id, own=OWN, others=((AUTHOR, OTHER),)):
    conn = deps.connect()
    try:
        store.save_note(conn, meeting_id, own)
        return [store.add_other_note(conn, meeting_id, a, t).id for a, t in others]
    finally:
        conn.close()


def notes_meeting(deps, title="Notes only", **kwargs):
    conn = deps.connect()
    try:
        return store.create_notes_meeting(conn, title=title, space="work", engine="claude_api", **kwargs).id
    finally:
        conn.close()


def run_jobs(deps):
    conn = deps.connect()
    try:
        runner = deps.job_runner(conn)
        while runner.run_next():
            pass
    finally:
        conn.close()


def latest_job(deps, meeting_id):
    conn = deps.connect()
    try:
        return store.latest_job(conn, meeting_id)
    finally:
        conn.close()


def wait_for_job(client, meeting_id, states=("done", "failed"), seconds=10.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        meeting = client.get(f"/meetings/{meeting_id}").json()["meeting"]
        job = meeting["job"]
        if job and job["state"] in states and meeting["status"] not in ("queued", "processing"):
            return meeting
        time.sleep(0.05)
    raise AssertionError(f"meeting {meeting_id} job did not finish")


# Migration 6


def database_at(path, monkeypatch, version):
    import meetingnotes.db.connection as connection

    files = connection.resources.files

    class UpTo:
        def __init__(self, root):
            self.root = root

        def iterdir(self):
            return [f for f in self.root.iterdir() if f.name < f"{version + 1:03d}"]

    old = sqlite3.connect(path, isolation_level=None)
    old.execute("PRAGMA foreign_keys = ON")
    with monkeypatch.context() as patch:
        patch.setattr(connection.resources, "files", lambda name: UpTo(files(name)))
        assert migrate(old) == version
    return old


def test_migration_6_keeps_every_row_of_a_version_5_database(tmp_path, monkeypatch):
    path = tmp_path / "old.db"
    old = database_at(path, monkeypatch, 5)
    old.executescript(
        """
        INSERT INTO meetings (id, title, started_at, space, status, engine, label_speakers, audio_dir,
          duration_ms, labels_state)
          VALUES (1, 'Recorded', '2026-03-02T09:00:00Z', 'work', 'done', 'claude', 1, 'a', 60000, 'done');
        INSERT INTO meetings (id, title, started_at, space, status, engine)
          VALUES (2, 'Queued', '2026-03-03T09:00:00Z', 'personal', 'queued', 'ollama');
        INSERT INTO templates (id, name, kind, prompt)
          VALUES (1, 'Default summary', 'summary', 'my own words');
        INSERT INTO templates (id, name, kind, prompt) VALUES (2, 'Default code insight', 'code', 'code');
        INSERT INTO templates (id, name, kind, prompt) VALUES (5, 'Mine', 'summary', 'short');
        INSERT INTO jobs (id, meeting_id, step, state, created_at, engine, kind, with_summary, attempts,
          error) VALUES (3, 1, 'cleanup', 'done', 'x', NULL, 'process', 0, 1, NULL);
        INSERT INTO jobs (id, meeting_id, step, state, created_at, engine, kind, with_summary, attempts,
          error) VALUES (4, 1, 'summarize', 'failed', 'x', 'ollama', 'label', 1, 2, 'EngineError: down');
        INSERT INTO jobs (id, meeting_id, step, state, created_at, kind)
          VALUES (6, 2, 'transcribe', 'queued', 'x', 'process');
        INSERT INTO job_step_runs (job_id, step, started_at, seconds) VALUES (3, 'transcribe', 'x', 2.5);
        INSERT INTO speakers (id, meeting_id, label, display_name, is_me) VALUES (1, 1, 'me', NULL, 1);
        INSERT INTO segments (id, meeting_id, speaker_id, start_ms, end_ms, text, track)
          VALUES (7, 1, 1, 0, 1000, 'gammel linje om taket', 'mic');
        INSERT INTO summaries (id, meeting_id, engine, model, template_id, job_id, body_markdown, created_at)
          VALUES (8, 1, 'claude', 'm', 5, 3, 'gammelt sammendrag', 'x');
        INSERT INTO notes (meeting_id, body_markdown, updated_at) VALUES (1, 'gammelt notat', 'x');
        INSERT INTO tags (id, name) VALUES (1, 'Kunde');
        INSERT INTO meeting_tags (meeting_id, tag_id) VALUES (1, 1);
        INSERT INTO exports (meeting_id, target, folder, rel_path, sha256, exported_at)
          VALUES (1, 'file', 'f', 'Work/a.md', 'abc', 'x');
        """
    )
    old.close()

    conn = connect(path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == known_version()
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    first, second = store.get_meeting(conn, 1), store.get_meeting(conn, 2)
    assert (first.recorded, second.recorded) == (True, True)
    assert (first.label_speakers, first.labels_state, first.duration_ms) == (True, "done", 60000)
    jobs = {j: store.get_job(conn, j) for j in (3, 4, 6)}
    label = jobs[4]
    assert (label.kind, label.with_summary, label.engine, label.attempts) == ("label", True, "ollama", 2)
    assert jobs[4].error == "EngineError: down" and jobs[6].state == "queued"
    assert store.step_timings(conn, 1) == [("transcribe", 2.5)]
    assert store.latest_summary(conn, 1).template_id == 5 and store.latest_summary(conn, 1).job_id == 3
    assert [(t.id, t.kind, t.prompt) for t in store.list_templates(conn)] == [
        (1, "summary", "my own words"),
        (2, "code_insights", "code"),
        (5, "summary", "short"),
    ]
    # Templates follow the existing rule: a missing default is added, an edited one is kept.
    store.seed_templates(conn)
    kinds = {t.name: (t.kind, t.prompt) for t in store.list_templates(conn)}
    assert kinds["Default summary"] == ("summary", "my own words")
    assert kinds["Default combine"] == ("combine", DEFAULT_COMBINE_TEMPLATE)
    assert store.get_note(conn, 1) == "gammelt notat"
    assert store.tags_by_meeting(conn, [1])[1][0].name == "Kunde"
    assert store.get_export(conn, 1, "file", "f").rel_path == "Work/a.md"
    assert store.check_search_index(conn) == []

    before = store.revision(conn)
    job = store.enqueue_job(conn, 1, step="compare", kind="compare")
    assert store.revision(conn) == before + 1 and job.steps == ("compare",)
    with pytest.raises(sqlite3.IntegrityError):
        store.enqueue_job(conn, 1, kind="nonsense")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO templates (name, kind, prompt) VALUES ('x', 'nonsense', 'p')")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE meetings SET recorded = 2 WHERE id = 1")
    store.add_other_note(conn, 1, AUTHOR, "nytt notat")
    store.add_comparison(
        conn, 1, engine="claude_api", model="m", template_id=5, result_json="{}", draft_markdown="utkast",
        job_id=job.id,
    )
    conn.execute("DELETE FROM templates WHERE id = 5")
    assert store.latest_summary(conn, 1).template_id is None
    assert store.latest_comparison(conn, 1).template_id is None
    store.delete_meeting(conn, 1)
    assert conn.execute("SELECT COUNT(*) FROM job_step_runs").fetchone()[0] == 0
    for table in ("jobs", "summaries", "segments", "other_notes", "comparisons", "exports"):
        assert conn.execute(f"SELECT COUNT(*) FROM {table} WHERE meeting_id = 1").fetchone()[0] == 0
    assert store.check_search_index(conn) == []
    conn.close()


# Store and search


def test_added_notes_and_the_latest_combined_draft_are_searchable(conn):
    meeting = store.create_notes_meeting(conn, title="Planlegging", space="work", engine="ollama")
    note = store.add_other_note(conn, meeting.id, AUTHOR, "Vi trenger nytt tak på hytta")
    first = store.add_comparison(
        conn,
        meeting.id,
        engine="ollama",
        model="m",
        template_id=None,
        result_json="{}",
        draft_markdown="Gammelt utkast om veien",
    )
    store.add_comparison(
        conn,
        meeting.id,
        engine="ollama",
        model="m",
        template_id=None,
        result_json="{}",
        draft_markdown="Nytt utkast om taket",
    )
    page = store.search(conn, '"tak"*')
    [(_, count, hits)] = page.meetings
    assert [(h.source, h.author) for h in hits] == [("other_note", AUTHOR), ("combined", None)]
    assert hits[0].ref_id == note.id and count == 2
    # An earlier version is not a hit, even when edited.
    store.save_combined_draft(conn, meeting.id, first.id, "Endret utkast om veien")
    assert store.search(conn, '"veien"*').meetings == []
    store.update_other_note(conn, meeting.id, note.id, body_markdown="Ingenting om det")
    assert [h.source for h in store.search(conn, '"tak"*').meetings[0][2]] == ["combined"]
    assert store.check_search_index(conn) == []
    assert store.delete_other_note(conn, meeting.id, note.id) is True
    assert store.delete_other_note(conn, meeting.id, note.id) is False
    assert store.check_search_index(conn) == []


def test_an_added_note_belongs_to_its_meeting(conn):
    a = store.create_notes_meeting(conn, title="a", space="work", engine="ollama")
    b = store.create_notes_meeting(conn, title="b", space="work", engine="ollama")
    note = store.add_other_note(conn, a.id, AUTHOR, "x")
    with pytest.raises(KeyError):
        store.get_other_note(conn, b.id, note.id)
    with pytest.raises(KeyError):
        store.update_other_note(conn, b.id, note.id, body_markdown="y")
    assert store.delete_other_note(conn, b.id, note.id) is False
    with pytest.raises(ValueError):
        store.update_other_note(conn, a.id, note.id, created_at="x")


# The job


def test_compare_job_stores_a_checked_comparison_and_draft(cdeps, engine, caplog):
    caplog.set_level(logging.DEBUG)
    meeting_id = add_meeting(cdeps)
    with_notes(cdeps, meeting_id)
    conn = cdeps.connect()
    jobqueue.compare_notes(conn, meeting_id)
    assert store.get_meeting(conn, meeting_id).status == "queued"
    run_jobs(cdeps)
    job = store.latest_job(conn, meeting_id)
    assert (job.kind, job.state, job.step) == ("compare", "done", "compare")
    assert store.get_meeting(conn, meeting_id).status == "done"
    comparison = store.latest_comparison(conn, meeting_id)
    assert comparison.body_markdown == comparison.generated_markdown == DRAFT and not comparison.edited
    data = json.loads(comparison.result_json)
    lines = data["disagreements"][0]["transcript"]["lines"]
    segment_ids = {s.id for s in store.get_segments(conn, meeting_id)}
    assert lines and set(lines) <= segment_ids and FOREIGN_LINE not in lines
    assert data["transcript_used"] is True and data["sources"][1]["author"] == AUTHOR
    system, user = engine.calls[-1]
    assert system.startswith(DEFAULT_COMBINE_TEMPLATE) and OWN in user and OTHER in user
    conn.close()
    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert "compared with fake" in logged
    for secret in SECRETS:
        assert secret not in logged


def test_a_failed_compare_leaves_the_meeting_done_and_retry_runs_it_again(cdeps, engine):
    meeting_id = add_meeting(cdeps)
    with_notes(cdeps, meeting_id)
    conn = cdeps.connect()
    engine.error = RuntimeError("down")
    jobqueue.compare_notes(conn, meeting_id)
    run_jobs(cdeps)
    job = store.latest_job(conn, meeting_id)
    assert (job.state, job.error, job.kind) == ("failed", "RuntimeError", "compare")
    assert store.get_meeting(conn, meeting_id).status == "done"
    assert store.latest_comparison(conn, meeting_id) is None
    engine.error = None
    jobqueue.retry(conn, meeting_id)
    run_jobs(cdeps)
    assert store.latest_job(conn, meeting_id).state == "done"
    assert store.latest_comparison(conn, meeting_id).body_markdown == DRAFT
    conn.close()


def test_an_answer_that_cannot_be_read_fails_with_a_reason_and_stores_nothing(cdeps, engine):
    meeting_id = notes_meeting(cdeps)
    with_notes(cdeps, meeting_id)
    engine.reply = '<comparison>\n{"shared": [{"point": "SHARED-POINT'
    conn = cdeps.connect()
    jobqueue.compare_notes(conn, meeting_id)
    run_jobs(cdeps)
    job = store.latest_job(conn, meeting_id)
    assert job.state == "failed" and job.error.startswith("CompareError: the comparison is not valid JSON")
    assert "SHARED-POINT" not in job.error
    assert store.latest_comparison(conn, meeting_id) is None
    assert store.get_meeting(conn, meeting_id).status == "done"
    conn.close()


def test_a_queued_compare_is_cancelled_by_deleting_the_meeting(cdeps, engine):
    meeting_id = notes_meeting(cdeps)
    with_notes(cdeps, meeting_id)
    conn = cdeps.connect()
    jobqueue.compare_notes(conn, meeting_id)
    store.delete_meeting(conn, meeting_id)
    assert store.active_jobs(conn) == []
    assert cdeps.job_runner(conn).run_next() is False
    assert engine.calls == []
    conn.close()


def test_a_new_run_never_changes_an_edited_draft(cdeps, engine):
    meeting_id = notes_meeting(cdeps)
    with_notes(cdeps, meeting_id)
    conn = cdeps.connect()
    jobqueue.compare_notes(conn, meeting_id)
    run_jobs(cdeps)
    first = store.latest_comparison(conn, meeting_id)
    # A run while the draft is unchanged needs no confirmation.
    jobqueue.compare_notes(conn, meeting_id)
    run_jobs(cdeps)
    second = store.latest_comparison(conn, meeting_id)
    assert second.id != first.id
    store.save_combined_draft(conn, meeting_id, second.id, "MY-EDIT")
    with pytest.raises(ValueError, match="was edited"):
        jobqueue.compare_notes(conn, meeting_id)
    jobqueue.compare_notes(conn, meeting_id, after_edit=True)
    run_jobs(cdeps)
    third = store.latest_comparison(conn, meeting_id)
    assert third.id not in (first.id, second.id) and third.body_markdown == DRAFT
    kept = store.get_comparison(conn, meeting_id, second.id)
    assert kept.body_markdown == "MY-EDIT" and kept.edited and kept.generated_markdown == DRAFT
    assert [c.id for c in store.list_comparisons(conn, meeting_id)] == [third.id, second.id, first.id]
    conn.close()


def test_a_notes_only_meeting_is_compared_without_a_transcript(cdeps, engine):
    meeting_id = notes_meeting(cdeps)
    with_notes(cdeps, meeting_id, own="", others=((AUTHOR, OTHER), ("Colleague B", "Thursday it is")))
    conn = cdeps.connect()
    jobqueue.compare_notes(conn, meeting_id, "ollama")
    run_jobs(cdeps)
    data = json.loads(store.latest_comparison(conn, meeting_id).result_json)
    assert data["transcript_used"] is False
    assert data["disagreements"][0]["transcript"] == {"lines": [], "supports": None, "comment": ""}
    assert "There is no transcript" in engine.calls[-1][1]
    assert [s["mine"] for s in data["sources"]] == [False, False]
    conn.close()


@pytest.mark.parametrize(
    "setup, message",
    [
        ("one_note", "at least two notes"),
        ("recording", "is recording"),
        ("queued", "being processed"),
        ("failed", "retry it first"),
    ],
)
def test_compare_is_refused_with_a_reason(cdeps, setup, message):
    meeting_id = add_meeting(cdeps, processed=setup != "queued")
    with_notes(cdeps, meeting_id, others=() if setup == "one_note" else ((AUTHOR, OTHER),))
    conn = cdeps.connect()
    if setup == "recording":
        store.update_meeting(conn, meeting_id, status="recording")
    if setup == "failed":
        job = store.latest_job(conn, meeting_id)
        store.update_job(conn, job.id, state="failed")
        store.update_meeting(conn, meeting_id, status="failed")
    with pytest.raises(ValueError, match=message):
        jobqueue.compare_notes(conn, meeting_id)
    conn.close()


# Meetings without a recording, through the API


def test_create_a_meeting_without_a_recording(cdeps):
    with client_for(cdeps) as client:
        response = client.post(
            "/meetings",
            json={"title": "  Planning  ", "started_at": "2026-03-02T10:00:00+01:00", "space": "work"},
        )
        assert response.status_code == 201
        meeting = response.json()
        assert (meeting["title"], meeting["status"], meeting["recorded"]) == ("Planning", "done", False)
        assert meeting["started_at"] == "2026-03-02T09:00:00Z" and meeting["job"] is None
        assert (meeting["has_audio"], meeting["duration_ms"], meeting["ended_at"]) == (False, None, None)
        assert meeting["engine"] == cdeps.settings.default_engine
        defaults = client.post("/meetings", json={"title": "Now"}).json()
        assert defaults["space"] == cdeps.settings.default_space and defaults["recorded"] is False
        for body in (
            {},
            {"title": ""},
            {"title": "x" * 301},
            {"title": "x", "started_at": "2026-03-02T10:00:00"},
            {"title": "x", "space": "Not a key"},
            {"title": "x", "audio": True},
        ):
            assert client.post("/meetings", json=body).status_code == 422
        listed = client.get("/meetings").json()
        assert [m["recorded"] for m in listed] == [False, False]


def test_a_meeting_without_a_recording_behaves_in_every_route(cdeps, tmp_path):
    meeting_id = notes_meeting(cdeps)
    with client_for(cdeps) as client:
        detail = client.get(f"/meetings/{meeting_id}").json()
        assert detail["summary"] is None and detail["timings"] == [] and detail["speakers"] == []
        assert detail["other_notes"] == [] and detail["comparison"] is None
        assert client.get(f"/meetings/{meeting_id}/transcript").json() == {
            "segments": [],
            "text": "",
            "speakers": [],
            "revision": client.get("/events/state").json()["revision"],
        }
        assert client.get("/events/state").json()["jobs"] == []
        assert client.get(f"/meetings/{meeting_id}/summary").status_code == 404
        refused = {
            "redo": client.post(f"/meetings/{meeting_id}/summaries"),
            "labels": client.post(f"/meetings/{meeting_id}/speaker-labels"),
            "unlabel": client.delete(f"/meetings/{meeting_id}/speaker-labels"),
            "retry": client.post(f"/meetings/{meeting_id}/retry"),
            "switch": client.patch(f"/meetings/{meeting_id}", json={"label_speakers": True}),
        }
        assert {k: r.status_code for k, r in refused.items()} == dict.fromkeys(refused, 409)
        assert "no recording" in refused["redo"].json()["detail"]
        assert "no recording" in refused["labels"].json()["detail"]
        assert client.patch(f"/meetings/{meeting_id}", json={"title": "Renamed"}).json()["status"] == "done"
        client.put(f"/meetings/{meeting_id}/note", json={"body_markdown": "hytta trenger tak"})
        text = client.get(f"/meetings/{meeting_id}/export").json()
        assert (
            text["parts"] == ["notes"] and "Length" not in text["text"] and "Transcript" not in text["text"]
        )
        assert client.post(f"/meetings/{meeting_id}/export/file").status_code == 200
        assert client.post("/search", json={"q": "tak"}).json()["total"] == 1
        assert client.delete(f"/meetings/{meeting_id}").status_code == 204
        assert client.get(f"/meetings/{meeting_id}").status_code == 404
    conn = cdeps.connect()
    assert store.check_search_index(conn) == [] and store.meetings_with_audio_due(conn, "9999") == []
    conn.close()


def test_cli_show_list_and_reindex_handle_a_meeting_without_a_recording(cdeps):
    meeting_id = notes_meeting(cdeps)
    code, out = run(cdeps, "show", str(meeting_id))
    assert code == 0 and "notes only" in out and "No summary yet." in out
    code, out = run(cdeps, "list")
    assert code == 0 and "Notes only" in out
    code, out = run(cdeps, "reindex")
    assert code == 0 and "added notes" in out


# Added notes, through the API


def test_added_notes_can_be_added_read_changed_and_deleted(cdeps):
    meeting_id = notes_meeting(cdeps)
    with client_for(cdeps) as client:
        response = client.post(
            f"/meetings/{meeting_id}/other-notes", json={"author": "  Colleague\tA ", "body_markdown": OTHER}
        )
        assert response.status_code == 201
        note = response.json()
        assert (note["author"], note["body_markdown"], note["meeting_id"]) == (AUTHOR, OTHER, meeting_id)
        assert note["created_at"].endswith("Z")
        base = f"/meetings/{meeting_id}/other-notes/{note['id']}"
        assert client.get(base).json() == note
        changed = client.patch(base, json={"body_markdown": "Thursday"}).json()
        assert (changed["author"], changed["body_markdown"]) == (AUTHOR, "Thursday")
        assert client.patch(base, json={"author": "Colleague B"}).json()["body_markdown"] == "Thursday"
        assert [n["author"] for n in client.get(f"/meetings/{meeting_id}/other-notes").json()] == [
            "Colleague B"
        ]
        assert client.get(f"/meetings/{meeting_id}").json()["other_notes"][0]["id"] == note["id"]
        assert client.post("/search", json={"q": "thursday"}).json()["meetings"][0]["hits"][0] | {
            "snippet": []
        } == {
            "source": "other_note",
            "snippet": [],
            "segment_id": None,
            "start_ms": None,
            "speaker": None,
            "note_id": note["id"],
            "author": "Colleague B",
            "comparison_id": None,
        }
        assert client.delete(base).status_code == 204
        assert client.get(base).status_code == 404
        assert client.delete(base).status_code == 404


@pytest.mark.parametrize(
    "body",
    [
        {"author": "", "body_markdown": "x"},
        {"author": " \t ", "body_markdown": "x"},
        {"author": "x" * 101, "body_markdown": "x"},
        {"author": "A", "body_markdown": "x" * 100_001},
        {"body_markdown": "x"},
        {"author": "A"},
        {"author": "A", "body_markdown": "x", "meeting_id": 2},
    ],
)
def test_added_notes_are_validated(cdeps, body):
    meeting_id = notes_meeting(cdeps)
    with client_for(cdeps) as client:
        response = client.post(f"/meetings/{meeting_id}/other-notes", json=body)
        assert response.status_code == 422
        assert "x" * 50 not in response.text


def test_added_note_routes_answer_404_and_409(cdeps):
    meeting_id = notes_meeting(cdeps)
    other_id = notes_meeting(cdeps, title="Other")
    [note_id] = with_notes(cdeps, other_id)
    body = {"author": AUTHOR, "body_markdown": "x"}
    with client_for(cdeps) as client:
        assert client.post("/meetings/99/other-notes", json=body).status_code == 404
        assert client.get("/meetings/99/other-notes").status_code == 404
        assert client.get(f"/meetings/{meeting_id}/other-notes/{note_id}").status_code == 404
        assert (
            client.patch(f"/meetings/{meeting_id}/other-notes/{note_id}", json={"author": "B"}).status_code
            == 404
        )
        assert client.delete(f"/meetings/{meeting_id}/other-notes/{note_id}").status_code == 404
        for _ in range(20):
            assert client.post(f"/meetings/{meeting_id}/other-notes", json=body).status_code == 201
        response = client.post(f"/meetings/{meeting_id}/other-notes", json=body)
        assert response.status_code == 409 and "at most 20" in response.json()["detail"]


def test_added_notes_can_be_kept_while_a_meeting_records_or_is_processed(cdeps):
    meeting_id = add_meeting(cdeps, processed=False)
    with client_for(cdeps) as client:
        body = {"author": AUTHOR, "body_markdown": OTHER}
        assert client.post(f"/meetings/{meeting_id}/other-notes", json=body).status_code == 201


# Compare and combine, through the API


def test_compare_info_says_which_engine_and_whether_the_notes_leave_the_pc(cdeps):
    meeting_id = notes_meeting(cdeps)
    with client_for(cdeps) as client:
        info = client.get(f"/meetings/{meeting_id}/compare-info").json()
        assert info == {
            "engine": "claude_api",
            "label": "fast",
            "is_local": False,
            "model": "claude-sonnet-5-6",
            "destination": "Anthropic (api.anthropic.com)",
            "host": "api.anthropic.com",
            "own_note": False,
            "other_notes": 0,
            "has_transcript": False,
            "can_compare": False,
            "reason": f"meeting {meeting_id} needs at least two notes with text to compare",
            "latest_edited": False,
        }
        with_notes(cdeps, meeting_id)
        info = client.get(f"/meetings/{meeting_id}/compare-info", params={"engine": "ollama"}).json()
        assert (info["engine"], info["label"], info["is_local"], info["can_compare"]) == (
            "ollama",
            "free",
            True,
            True,
        )
        assert (info["own_note"], info["other_notes"], info["reason"]) == (True, 1, None)
        assert client.get(f"/meetings/{meeting_id}/compare-info", params={"engine": "gpt"}).status_code == 422
        assert client.get("/meetings/99/compare-info").status_code == 404


def test_compare_route_runs_in_the_queue_and_returns_a_checked_comparison(cdeps):
    meeting_id = add_meeting(cdeps)
    with_notes(cdeps, meeting_id)
    with client_with_worker(cdeps) as client:
        response = client.post(f"/meetings/{meeting_id}/comparisons", json={"engine": "ollama"})
        assert response.status_code == 202
        job = response.json()
        assert (job["kind"], job["step"], job["step_index"], job["step_count"], job["engine"]) == (
            "compare",
            "compare",
            0,
            1,
            "ollama",
        )
        meeting = wait_for_job(client, meeting_id)
        assert meeting["status"] == "done" and meeting["job"]["state"] == "done"
        comparison = client.get(f"/meetings/{meeting_id}/comparison").json()
        transcript = client.get(f"/meetings/{meeting_id}/transcript").json()["segments"]
    assert comparison["body_markdown"] == comparison["generated_markdown"] == DRAFT
    assert comparison["edited"] is False and comparison["transcript_used"] is True
    me, other = comparison["sources"]
    assert me == {"label": "N1", "mine": True, "note_id": None, "author": "Me"}
    assert other["author"] == AUTHOR and other["mine"] is False
    assert comparison["shared"] == [{"text": POINT, "sources": [me, other]}]
    assert comparison["only_in_one"] == [{"text": "Budget review in May", "source": other}]
    [disagreement] = comparison["disagreements"]
    assert [c["text"] for c in disagreement["claims"]] == ["Tuesday", "Thursday"]
    evidence = disagreement["transcript"]
    first = transcript[0]
    assert evidence["status"] == "supports" and evidence["supports"] == me
    assert evidence["lines"] == [
        {
            "segment_id": first["id"],
            "start_ms": first["start_ms"],
            "speaker": first["speaker"],
            "text": first["text"],
        }
    ]


def test_compare_routes_answer_404_409_and_422(cdeps):
    meeting_id = notes_meeting(cdeps)
    with client_for(cdeps) as client:
        assert client.post("/meetings/99/comparisons").status_code == 404
        response = client.post(f"/meetings/{meeting_id}/comparisons")
        assert response.status_code == 409 and "two notes" in response.json()["detail"]
        assert client.post(f"/meetings/{meeting_id}/comparisons", json={"engine": "gpt"}).status_code == 422
        assert client.post(f"/meetings/{meeting_id}/comparisons", json={"replace": True}).status_code == 422
        assert client.get(f"/meetings/{meeting_id}/comparison").status_code == 404
        assert client.get(f"/meetings/{meeting_id}/comparisons").json() == []
        assert client.get(f"/meetings/{meeting_id}/comparisons/1").status_code == 404
        assert (
            client.put(f"/meetings/{meeting_id}/comparisons/1/draft", json={"body_markdown": "x"}).status_code
            == 404
        )
        with_notes(cdeps, meeting_id)
        assert client.post(f"/meetings/{meeting_id}/comparisons").status_code == 202
        again = client.post(f"/meetings/{meeting_id}/comparisons")
        assert again.status_code == 409 and "being processed" in again.json()["detail"]
        assert client.delete(f"/meetings/{meeting_id}").status_code == 204


def test_a_meeting_that_records_or_is_processed_cannot_be_compared(cdeps):
    with client_for(cdeps) as client:
        recording = client.post("/recording/start").json()["meeting_id"]
        with_notes(cdeps, recording)
        response = client.post(f"/meetings/{recording}/comparisons")
        assert response.status_code == 409 and "recording" in response.json()["detail"]
        client.post("/recording/stop")
        response = client.post(f"/meetings/{recording}/comparisons")
        assert response.status_code == 409 and "being processed" in response.json()["detail"]


def test_the_live_state_shows_a_compare_job(cdeps):
    meeting_id = notes_meeting(cdeps)
    with_notes(cdeps, meeting_id)
    with client_for(cdeps) as client:
        before = client.get("/events/state").json()["revision"]
        client.post(f"/meetings/{meeting_id}/comparisons")
        state = client.get("/events/state").json()
        [job] = state["jobs"]
        assert (job["meeting_id"], job["kind"], job["state"], job["step"]) == (
            meeting_id,
            "compare",
            "queued",
            "compare",
        )
        assert job["progress_known"] is False
        assert state["revision"] > before
        assert client.get("/meetings").json()[0]["status"] == "queued"


def test_the_draft_is_saved_and_a_new_run_after_an_edit_needs_after_edit(cdeps):
    meeting_id = notes_meeting(cdeps)
    with_notes(cdeps, meeting_id)
    with client_with_worker(cdeps) as client:
        client.post(f"/meetings/{meeting_id}/comparisons")
        wait_for_job(client, meeting_id)
        first = client.get(f"/meetings/{meeting_id}/comparison").json()
        draft = f"/meetings/{meeting_id}/comparisons/{first['id']}/draft"
        assert client.put(draft, json={"body_markdown": "MY-EDIT"}).json() == {
            "comparison_id": first["id"],
            "saved": True,
            "edited": True,
        }
        assert client.put(draft, json={"body_markdown": "x" * 100_001}).status_code == 422
        info = client.get(f"/meetings/{meeting_id}/compare-info").json()
        assert info["latest_edited"] is True and info["can_compare"] is True
        refused = client.post(f"/meetings/{meeting_id}/comparisons")
        assert refused.status_code == 409 and "was edited" in refused.json()["detail"]
        assert (
            client.post(f"/meetings/{meeting_id}/comparisons", json={"after_edit": True}).status_code == 202
        )
        wait_for_job(client, meeting_id)
        versions = client.get(f"/meetings/{meeting_id}/comparisons").json()
        assert [(v["id"] == first["id"], v["edited"]) for v in versions] == [(False, False), (True, True)]
        kept = client.get(f"/meetings/{meeting_id}/comparisons/{first['id']}").json()
        assert kept["body_markdown"] == "MY-EDIT" and kept["generated_markdown"] == DRAFT
        assert kept["edited_at"] is not None
        latest = client.get(f"/meetings/{meeting_id}").json()["comparison"]
        assert latest["body_markdown"] == DRAFT and latest["id"] != first["id"]
        # Saving the generated text again counts as not edited.
        latest_draft = f"/meetings/{meeting_id}/comparisons/{latest['id']}/draft"
        assert client.put(latest_draft, json={"body_markdown": DRAFT}).json()["edited"] is False
        hits = client.post("/search", json={"q": "combined"}).json()["meetings"][0]["hits"]
        assert [(h["source"], h["comparison_id"]) for h in hits] == [("combined", latest["id"])]


def test_a_failed_compare_shows_on_the_job_and_retry_runs_it(cdeps, engine):
    meeting_id = notes_meeting(cdeps)
    with_notes(cdeps, meeting_id)
    engine.reply = "I cannot do that."
    with client_with_worker(cdeps) as client:
        client.post(f"/meetings/{meeting_id}/comparisons")
        meeting = wait_for_job(client, meeting_id)
        assert meeting["status"] == "done" and meeting["job"]["state"] == "failed"
        assert meeting["job"]["error"] == "CompareError: the answer has no <comparison> block"
        info = client.get(f"/meetings/{meeting_id}/compare-info").json()
        assert info["can_compare"] is True
        engine.reply = compare_reply
        assert client.post(f"/meetings/{meeting_id}/retry").status_code == 200
        assert wait_for_job(client, meeting_id)["job"]["state"] == "done"
        assert client.get(f"/meetings/{meeting_id}/comparison").status_code == 200


def test_the_api_logs_hold_no_note_draft_or_author_text(cdeps, caplog):
    caplog.set_level(logging.DEBUG)
    meeting_id = notes_meeting(cdeps)
    with client_with_worker(cdeps) as client:
        client.put(f"/meetings/{meeting_id}/note", json={"body_markdown": OWN})
        note = client.post(
            f"/meetings/{meeting_id}/other-notes", json={"author": AUTHOR, "body_markdown": OTHER}
        )
        client.post(f"/meetings/{meeting_id}/comparisons")
        wait_for_job(client, meeting_id)
        comparison = client.get(f"/meetings/{meeting_id}/comparison").json()
        client.put(
            f"/meetings/{meeting_id}/comparisons/{comparison['id']}/draft", json={"body_markdown": DRAFT}
        )
        client.delete(f"/meetings/{meeting_id}/other-notes/{note.json()['id']}")
        client.post(f"/meetings/{meeting_id}/other-notes", json={"author": "", "body_markdown": OTHER})
    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert "comparison queued" in logged
    for secret in SECRETS:
        assert secret not in logged


# Export


def test_export_has_the_combined_draft_and_the_added_notes_as_parts(cdeps, tmp_path):
    meeting_id = notes_meeting(cdeps, started_at="2026-03-02T09:00:00+00:00")
    with_notes(
        cdeps, meeting_id, others=((AUTHOR, "## Their heading\n- " + OTHER), ("{{Colleague B}}", "key:: x"))
    )
    conn = cdeps.connect()
    jobqueue.compare_notes(conn, meeting_id)
    run_jobs(cdeps)
    loaded = exporter.load(conn, meeting_id)
    conn.close()
    markdown = export.render_markdown(loaded)
    assert export.included_parts(loaded, None) == ("combined", "notes", "other_notes")
    assert "## Combined summary\n\n### Decisions\n- COMBINED-DRAFT" in markdown
    assert "## Notes from others\n\n### Colleague A\n\n#### Their heading\n- OTHER-NOTE" in markdown
    assert (
        markdown.index("## Combined summary")
        < markdown.index("## My notes")
        < markdown.index("## Notes from others")
    )
    assert "Transcript" not in markdown and "Length" not in markdown
    only = export.render_markdown(loaded, ["other_notes"])
    assert "Combined" not in only and "My notes" not in only and "### Colleague A" in only
    llm = export.render_llm(loaded, ["combined", "other_notes"])
    assert "combined notes (an AI model's draft" in llm and "each under its author's name" in llm
    page = export.render_logseq_page(loaded, "2026-03-02 Notes only")
    assert "- ## Combined summary\n\t- **Decisions**\n\t\t- COMBINED-DRAFT" in page
    assert "- ## Notes from others\n\t- **Colleague A**\n\t\t- **Their heading**\n\t\t\t- OTHER-NOTE" in page
    # Text from the notes cannot make Logseq macros or properties.
    assert "{{Colleague B}}" not in page and "{⁠{Colleague B}}" in page
    assert "\nkey:: x" not in page and "key:⁠: x" in page


def test_export_routes_take_the_new_parts(cdeps, tmp_path):
    meeting_id = notes_meeting(cdeps)
    with_notes(cdeps, meeting_id)
    graph = tmp_path / "graph"
    (graph / "pages").mkdir(parents=True)
    with client_for(cdeps) as client:
        body = client.get(
            f"/meetings/{meeting_id}/export", params={"parts": ["other_notes", "combined"]}
        ).json()
        assert body["parts"] == ["other_notes"] and "### Colleague A" in body["text"]
        all_parts = ["summary", "combined", "notes", "other_notes", "transcript"]
        assert client.get(f"/meetings/{meeting_id}/export", params={"parts": all_parts}).status_code == 200
        client.patch("/settings", json={"logseq_graph_dir": str(graph)})
        response = client.post(f"/meetings/{meeting_id}/export/logseq", json={"parts": ["other_notes"]})
        assert response.status_code == 200
        assert "**Colleague A**" in (graph / "pages" / f"{response.json()['page']}.md").read_text(
            encoding="utf-8"
        )
        batch = client.post(
            "/export/batch",
            json={"target": "file", "space": "all", "from": "2000-01-01T00:00:00Z", "parts": all_parts},
        ).json()
        assert batch["created"] == 1


# CLI


def run(deps, *argv, stdin=""):
    out = io.StringIO()
    code = cli.main(list(argv), deps=deps, stdin=io.StringIO(stdin), out=out)
    return code, out.getvalue()


def test_cli_new_notes_and_compare(cdeps, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    code, out = run(
        cdeps, "new", "--title", "Planning", "--space", "personal", "--start", "2026-03-02T09:00+00:00"
    )
    assert code == 0 and "without a recording" in out
    meeting_id = int(re.search(r"meeting (\d+)", out).group(1))
    conn = cdeps.connect()
    meeting = store.get_meeting(conn, meeting_id)
    assert (meeting.recorded, meeting.space, meeting.started_at) == (
        False,
        "personal",
        "2026-03-02T09:00:00+00:00",
    )
    conn.close()

    code, out = run(cdeps, "notes", "add", str(meeting_id), "--author", AUTHOR, stdin=OTHER + "\r\n")
    assert code == 0 and "Added note" in out and OTHER not in out
    file = tmp_path / "theirs.md"
    file.write_bytes(("﻿" + "## Notes\n- Thursday").encode("utf-8"))
    code, out = run(cdeps, "notes", "add", str(meeting_id), "--author", "Colleague B", "--file", str(file))
    assert code == 0
    code, out = run(cdeps, "notes", "list", str(meeting_id))
    assert code == 0 and AUTHOR in out and "Colleague B" in out and "My notes: none." in out
    assert OTHER not in out and "Thursday" not in out
    conn = cdeps.connect()
    assert [n.body_markdown for n in store.list_other_notes(conn, meeting_id)] == [
        OTHER + "\n",
        "## Notes\n- Thursday",
    ]
    conn.close()

    code, out = run(cdeps, "compare", str(meeting_id))
    assert code == 0 and "are sent to Anthropic (api.anthropic.com)" in out and "--parts combined" in out
    assert "COMBINED-DRAFT" not in out
    code, out = run(cdeps, "export", str(meeting_id), "--parts", "combined")
    assert code == 0 and "COMBINED-DRAFT" in out
    conn = cdeps.connect()
    comparison = store.latest_comparison(conn, meeting_id)
    store.save_combined_draft(conn, meeting_id, comparison.id, "MY-EDIT")
    conn.close()
    code, _ = run(cdeps, "compare", str(meeting_id), "--engine", "ollama", "--no-process")
    assert code == 1
    code, out = run(cdeps, "compare", str(meeting_id), "--engine", "ollama", "--new-version", "--no-process")
    assert code == 0 and "stay on this PC" in out
    logged = "\n".join(r.getMessage() for r in caplog.records)
    for secret in SECRETS:
        assert secret not in logged


@pytest.mark.parametrize(
    "argv, stdin",
    [
        (("notes", "add", "99", "--author", "A"), "x"),
        (("notes", "add", "{id}", "--author", " "), "x"),
        (("notes", "add", "{id}", "--author", "A"), "  "),
        (("notes", "add", "{id}", "--author", "A"), "x" * 100_001),
        (("notes", "add", "{id}", "--author", "A", "--file", "missing.md"), ""),
        (("notes", "list", "99"), ""),
        (("compare", "99"), ""),
        (("compare", "{id}"), ""),
        (("new", "--title", " "), ""),
        (("new", "--title", "x", "--start", "tomorrow"), ""),
    ],
)
def test_cli_refuses_bad_input(cdeps, argv, stdin):
    meeting_id = notes_meeting(cdeps)
    code, _ = run(cdeps, *(a.replace("{id}", str(meeting_id)) for a in argv), stdin=stdin)
    assert code in (1, 2)


def test_cli_new_takes_a_start_without_offset_as_local_time(cdeps):
    code, out = run(cdeps, "new", "--title", "Local")
    assert code == 0
    assert cli.parse_start("2026-03-02T09:00+01:00") == "2026-03-02T08:00:00+00:00"
    assert cli.parse_start("2026-03-02 09:00").endswith("+00:00")


def test_cli_notes_add_refuses_a_file_that_is_not_utf8(cdeps, tmp_path):
    meeting_id = notes_meeting(cdeps)
    file = tmp_path / "latin.txt"
    file.write_bytes("blåbær".encode("latin-1"))
    assert run(cdeps, "notes", "add", str(meeting_id), "--author", "A", "--file", str(file))[0] == 2


# Review round: edits, fixed engine, room for the answer, stale comparisons


def queue_and_run(deps, meeting_id, **kwargs):
    conn = deps.connect()
    try:
        jobqueue.compare_notes(conn, meeting_id, **kwargs)
    finally:
        conn.close()
    run_jobs(deps)


def test_an_edit_while_a_run_is_queued_fails_the_run(cdeps, engine):
    meeting_id = notes_meeting(cdeps)
    with_notes(cdeps, meeting_id)
    queue_and_run(cdeps, meeting_id)
    conn = cdeps.connect()
    first = store.latest_comparison(conn, meeting_id)
    jobqueue.compare_notes(conn, meeting_id)
    store.save_combined_draft(conn, meeting_id, first.id, "MY-EDIT")
    calls = len(engine.calls)
    run_jobs(cdeps)
    job = store.latest_job(conn, meeting_id)
    assert job.state == "failed" and job.error == f"CompareError: {compare.EDITED_SINCE_QUEUED}"
    assert len(engine.calls) == calls
    assert store.latest_comparison(conn, meeting_id).id == first.id
    assert store.get_meeting(conn, meeting_id).status == "done"
    conn.close()


def test_an_edit_while_the_model_answers_fails_the_run(cdeps, engine):
    meeting_id = notes_meeting(cdeps)
    with_notes(cdeps, meeting_id)
    queue_and_run(cdeps, meeting_id)
    conn = cdeps.connect()
    first = store.latest_comparison(conn, meeting_id)
    jobqueue.compare_notes(conn, meeting_id)

    def edit():
        other = cdeps.connect()
        store.save_combined_draft(other, meeting_id, first.id, "MY-EDIT")
        other.close()

    engine.hook = edit
    run_jobs(cdeps)
    assert store.latest_job(conn, meeting_id).error.endswith(compare.EDITED_SINCE_QUEUED)
    assert store.latest_comparison(conn, meeting_id).id == first.id
    conn.close()


def test_a_run_queued_after_an_edit_runs_and_a_second_edit_stops_it(cdeps, engine):
    meeting_id = notes_meeting(cdeps)
    with_notes(cdeps, meeting_id)
    queue_and_run(cdeps, meeting_id)
    conn = cdeps.connect()
    first = store.latest_comparison(conn, meeting_id)
    store.save_combined_draft(conn, meeting_id, first.id, "MY-EDIT")
    jobqueue.compare_notes(conn, meeting_id, after_edit=True)
    run_jobs(cdeps)
    second = store.latest_comparison(conn, meeting_id)
    assert second.id != first.id
    store.save_combined_draft(conn, meeting_id, second.id, "EDIT-1")
    jobqueue.compare_notes(conn, meeting_id, after_edit=True)
    store.save_combined_draft(conn, meeting_id, second.id, "EDIT-2")
    run_jobs(cdeps)
    assert store.latest_job(conn, meeting_id).state == "failed"
    assert store.latest_comparison(conn, meeting_id).body_markdown == "EDIT-2"
    conn.close()


def test_retry_after_an_edit_is_refused(cdeps, engine):
    meeting_id = notes_meeting(cdeps)
    with_notes(cdeps, meeting_id)
    queue_and_run(cdeps, meeting_id)
    conn = cdeps.connect()
    first = store.latest_comparison(conn, meeting_id)
    engine.error = RuntimeError("down")
    jobqueue.compare_notes(conn, meeting_id)
    run_jobs(cdeps)
    assert store.latest_job(conn, meeting_id).state == "failed"
    store.save_combined_draft(conn, meeting_id, first.id, "MY-EDIT")
    engine.error = None
    with pytest.raises(ValueError, match="edited after this run was started"):
        jobqueue.retry(conn, meeting_id)
    assert store.latest_job(conn, meeting_id).state == "failed"
    conn.close()
    with client_for(cdeps) as client:
        response = client.post(f"/meetings/{meeting_id}/retry")
        assert response.status_code == 409 and "Start a new comparison" in response.json()["detail"]


def test_the_engine_is_fixed_when_the_run_is_queued(cdeps, engine):
    meeting_id = notes_meeting(cdeps)
    with_notes(cdeps, meeting_id)
    conn = cdeps.connect()
    store.update_meeting(conn, meeting_id, engine="ollama")
    job = jobqueue.compare_notes(conn, meeting_id)
    assert job.engine == "ollama"
    store.update_meeting(conn, meeting_id, engine="claude_api")
    runner = cdeps.job_runner(conn)
    asked = []
    runner.ctx.engine_for = lambda name: asked.append(name) or engine
    while runner.run_next():
        pass
    assert asked == ["ollama"]
    assert store.latest_comparison(conn, meeting_id) is not None
    conn.close()


def test_the_run_keeps_room_for_the_answer_and_drops_the_transcript_first(cdeps, engine):
    meeting_id = add_meeting(cdeps)
    with_notes(cdeps, meeting_id)
    conn = cdeps.connect()
    jobqueue.compare_notes(conn, meeting_id)
    run_jobs(cdeps)
    room = engine.rooms[-1]
    assert room == compare.ANSWER_ROOM and engine.output_tokens[-1] is None
    system, user = engine.calls[-1]
    assert len(system) + len(user) <= engine.input_limit(room)
    assert json.loads(store.latest_comparison(conn, meeting_id).result_json)["transcript_used"] is True
    # Room for the notes but not the transcript: the transcript is left out.
    engine.max_input_chars = len(system) + len(user) - 1 + room
    jobqueue.compare_notes(conn, meeting_id)
    run_jobs(cdeps)
    assert store.latest_job(conn, meeting_id).state == "done"
    assert "There is no transcript" in engine.calls[-1][1]
    # No room for the notes either: the run fails before calling.
    engine.max_input_chars = room + 100
    calls = len(engine.calls)
    jobqueue.compare_notes(conn, meeting_id)
    run_jobs(cdeps)
    job = store.latest_job(conn, meeting_id)
    assert job.state == "failed" and "too long for this engine" in job.error
    assert len(engine.calls) == calls
    conn.close()


def writes_it_all(system: str, user: str) -> str:
    """A comparison that quotes every sentence of the notes, and has them all in the draft."""
    notes = re.findall(r'<note id="(N\d)".*?\n\n(.*?)\n</note>', user, re.DOTALL)
    points = [{"point": line, "source": label} for label, text in notes for line in text.splitlines()]
    data = {"shared": [], "only_in_one": points, "disagreements": []}
    draft = "\n".join(f"- {point['point']}" for point in points)
    return f"<comparison>\n{json.dumps(data)}\n</comparison>\n<combined>\n{draft}\n</combined>"


@pytest.mark.parametrize("thinking", [0, 6_000])
def test_long_notes_are_compared_when_the_service_has_the_room(cdeps, thinking):
    """1,500 words each, and a model that can spend tokens on thinking before it writes. The service stops
    early unless it is asked for more, as some do."""
    bodies = []

    def answer(request):
        body = json.loads(request.content)
        bodies.append(body)
        system, user = (message["content"] for message in body["messages"])
        text = writes_it_all(system, user)
        needs, room = thinking + len(text) // 4, 32_768 - (len(system) + len(user)) // 4
        cut = needs > min(room, body.get("max_tokens", 1_024))
        choice = {"finish_reason": "length" if cut else "stop", "message": {"content": "" if cut else text}}
        return httpx.Response(200, json={"choices": [choice], "usage": {"completion_tokens": needs}})

    engine = OpenAICompatibleEngine(
        "https://api.example.com/v1", "m", "key", client=httpx.Client(transport=httpx.MockTransport(answer))
    )
    meeting_id = add_meeting(cdeps)
    own, other = ("\n".join(f"{who} point {i} about the plan for spring" for i in range(188)) for who in "AB")
    assert len(own.split()) > 1_500
    with_notes(cdeps, meeting_id, own=own, others=((AUTHOR, other),))
    conn = cdeps.connect()
    jobqueue.compare_notes(conn, meeting_id, "openai")
    runner = cdeps.job_runner(conn)
    runner.ctx.engine_for = lambda name: engine
    while runner.run_next():
        pass
    job = store.latest_job(conn, meeting_id)
    assert (job.state, job.error) == ("done", None)
    draft = store.latest_comparison(conn, meeting_id).body_markdown
    assert draft.count("\n") + 1 == 2 * 188 and len(bodies) == 1
    conn.close()


def test_compare_info_says_when_the_notes_are_too_long_for_the_engine(cdeps):
    meeting_id = notes_meeting(cdeps)
    with_notes(cdeps, meeting_id, others=((AUTHOR, "word " * 3000),))
    with client_for(cdeps) as client:
        local = client.get(f"/meetings/{meeting_id}/compare-info", params={"engine": "ollama"}).json()
        assert local["can_compare"] is False and "too long for this engine" in local["reason"]
        assert AUTHOR not in local["reason"] and "word" not in local["reason"]
        assert local["reason"].endswith("Shorten them, or choose an engine that can read more at once.")
        cloud = client.get(f"/meetings/{meeting_id}/compare-info", params={"engine": "claude_api"}).json()
        assert (cloud["can_compare"], cloud["reason"]) == (True, None)


@pytest.mark.parametrize("author", ["Me", " me ", "YOU", "myself"])
def test_an_added_note_cannot_take_the_owner_label(cdeps, author):
    meeting_id = notes_meeting(cdeps)
    with client_for(cdeps) as client:
        response = client.post(
            f"/meetings/{meeting_id}/other-notes", json={"author": author, "body_markdown": OTHER}
        )
        assert response.status_code == 422 and "stand for the owner" in response.text
        assert OTHER not in response.text
        note = client.post(
            f"/meetings/{meeting_id}/other-notes", json={"author": AUTHOR, "body_markdown": OTHER}
        ).json()
        patched = client.patch(f"/meetings/{meeting_id}/other-notes/{note['id']}", json={"author": author})
        assert patched.status_code == 422
    assert run(cdeps, "notes", "add", str(meeting_id), "--author", author, stdin="x")[0] == 2


@pytest.mark.parametrize("change", ["own", "edit", "author", "add", "delete"])
def test_a_comparison_says_when_the_notes_changed_since(cdeps, change):
    meeting_id = notes_meeting(cdeps)
    [note_id] = with_notes(cdeps, meeting_id)
    queue_and_run(cdeps, meeting_id)
    base = f"/meetings/{meeting_id}"
    with client_for(cdeps) as client:
        assert client.get(f"{base}/comparison").json()["notes_changed"] is False
        assert client.get(f"{base}/comparisons").json()[0]["notes_changed"] is False
        # Saving the same text again changes nothing.
        client.put(f"{base}/note", json={"body_markdown": OWN})
        assert client.get(f"{base}/comparison").json()["notes_changed"] is False
        if change == "own":
            client.put(f"{base}/note", json={"body_markdown": OWN + " and more"})
        elif change == "edit":
            client.patch(f"{base}/other-notes/{note_id}", json={"body_markdown": "changed"})
        elif change == "author":
            client.patch(f"{base}/other-notes/{note_id}", json={"author": "Colleague B"})
        elif change == "add":
            client.post(f"{base}/other-notes", json={"author": "Colleague B", "body_markdown": "x"})
        else:
            client.delete(f"{base}/other-notes/{note_id}")
        assert client.get(f"{base}/comparison").json()["notes_changed"] is True
        assert client.get(f"{base}/comparisons").json()[0]["notes_changed"] is True
        assert client.get(base).json()["comparison"]["notes_changed"] is True

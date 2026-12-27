"""The update that takes the Code tab out, on a database that used every part of it."""
import pytest

from meetingnotes import store, usage
from meetingnotes.db.connection import connect, known_version
from test_compare import database_at

KEPT = (
    "meetings", "summaries", "speakers", "segments", "notes", "action_items", "questions", "comparisons",
    "tags", "meeting_tags", "exports", "spaces", "series", "decisions", "decision_versions",
    "decision_candidates",
)
CODE_TABLES = {
    "repos", "code_files", "code_symbols", "code_chunks", "code_chunks_fts", "code_match_runs",
    "code_matches", "code_insights",
}


@pytest.fixture
def used(tmp_path, monkeypatch):
    """Two linked folders, matches, insights, and a finished, a failed and a waiting insights job."""
    folder = tmp_path / "linked"
    folder.mkdir()
    (folder / "parser.py").write_text("def parse_config(): ...\n", encoding="utf-8")
    path = tmp_path / "old.db"
    old = database_at(path, monkeypatch, 40)
    old.execute(
        "INSERT INTO repos (id, path, name, space, created_at, index_state) VALUES"
        " (1, ?, 'linked', 'work', 'r1', 'ready'), (2, 'Q:/gone', 'gone', 'personal', 'r2', 'missing')",
        (str(folder),),
    )
    old.executescript(
        """
        INSERT INTO meetings (id, title, started_at, space, status, engine, created_at)
          VALUES (1, 'Parser', '2026-12-01T10:00:00+00:00', 'work', 'done', 'ollama', 'c1'),
                 (2, 'Budget', '2026-12-02T10:00:00+00:00', 'personal', 'done', 'ollama', 'c2');
        INSERT INTO notes (meeting_id, body_markdown, updated_at) VALUES (1, 'my own note', 't');
        INSERT INTO speakers (id, meeting_id, label, is_me) VALUES (1, 1, 'me', 1);
        INSERT INTO segments (meeting_id, speaker_id, start_ms, end_ms, text, track)
          VALUES (1, 1, 0, 1000, 'We fix parse_config on Friday', 'mic');
        INSERT INTO series (id, name, created_at) VALUES (1, 'Weekly', 'c1');
        UPDATE meetings SET series_id = 1 WHERE id = 1;
        INSERT INTO decisions (id, series_id, number, title, status, created_at, updated_at)
          VALUES (1, 1, 1, 'Pay monthly', 'agreed', 'd1', 'd1');
        INSERT INTO decision_versions (id, decision_id, meeting_id, kind, text, decided_on, created_at)
          VALUES (1, 1, 1, 'agreed', 'Pay monthly', '2026-12-01', 'd1');
        INSERT INTO decision_candidates (meeting_id, match_key, outcome, version_id)
          VALUES (1, 'pay monthly', 'recorded', 1);
        INSERT INTO tags (id, name) VALUES (1, 'Planning');
        INSERT INTO meeting_tags (meeting_id, tag_id) VALUES (1, 1);
        INSERT INTO jobs (id, meeting_id, step, state, created_at, kind) VALUES
          (1, 1, 'cleanup', 'done', 'j1', 'process'),
          (2, 1, 'code_insights', 'done', 'j2', 'code_insights'),
          (3, 1, 'code_insights', 'failed', 'j3', 'code_insights'),
          (4, 2, 'code_insights', 'queued', 'j4', 'code_insights'),
          (5, 2, 'ask', 'done', 'j5', 'ask');
        INSERT INTO job_step_runs (job_id, step, started_at, seconds)
          VALUES (1, 'summarize', 'x', 3.5), (2, 'code_insights', 'x', 2.5);
        INSERT INTO summaries (id, meeting_id, engine, model, job_id, body_markdown, created_at)
          VALUES (1, 1, 'ollama', 'm', 1, '## Action items' || char(10) || '- Fix it - Kari - Friday',
                  's1');
        INSERT INTO action_items (meeting_id, position, task, owner, done, source, match_key, created_at,
          updated_at) VALUES (1, 0, 'Fix it', 'Kari', 1, 'summary', 'fix it', 's1', 's1');
        INSERT INTO comparisons (id, meeting_id, engine, model, result_json, generated_markdown,
          body_markdown, created_at) VALUES (1, 1, 'ollama', 'm', '{}', 'both', 'both', 'k1');
        INSERT INTO exports (meeting_id, target, folder, rel_path, sha256, exported_at)
          VALUES (1, 'file', 'f', 'Work/a.md', 'abc', 'x');
        INSERT INTO questions (id, meeting_id, job_id, question, state, created_at)
          VALUES (1, 2, 5, 'When?', 'answered', 'q1');
        INSERT INTO code_files (id, repo_id, path, size, mtime_ns, sha256)
          VALUES (1, 1, 'parser.py', 24, 1, 'a');
        INSERT INTO code_symbols (file_id, name, kind, line) VALUES (1, 'parse_config', 'function', 1);
        INSERT INTO code_chunks (file_id, start_line, end_line, terms, text)
          VALUES (1, 1, 1, 'parse config', 'def parse_config(): ...');
        INSERT INTO code_match_runs (meeting_id, summary_id, space, computed_at, topic_count)
          VALUES (1, 1, 'work', 'm1', 1);
        INSERT INTO code_matches (meeting_id, topic_index, topic, topic_kind, repo_id, path, line, score)
          VALUES (1, 0, 'Fix parse_config', 'action', 1, 'parser.py', 1, 0.9);
        INSERT INTO code_insights (meeting_id, job_id, summary_id, state, body_markdown, created_at) VALUES
          (1, 2, 1, 'done', 'Change parse_config', 'i1'), (1, 3, 1, 'failed', NULL, 'i2'),
          (2, 4, NULL, 'pending', NULL, 'i3');
        INSERT INTO engine_usage (created_at, meeting_id, job_id, run, purpose, engine, model, cost_usd,
          cost_basis)
          VALUES ('2026-12-01T11:00:00+00:00', 1, 1, 'a', 'summary', 'claude_api', 'm', 0.25, 'list'),
                 ('2026-12-01T12:00:00+00:00', 1, 2, 'b', 'code_insights', 'claude_api', 'm', 0.5, 'list');
        INSERT INTO templates (name, kind, prompt) VALUES
          ('Default summary', 'summary', 'my own words'), ('Default code insight', 'code_insights', 'mine');
        """
    )
    kept = {t: [tuple(r) for r in old.execute(f"SELECT * FROM {t} ORDER BY 1, 2")] for t in KEPT}
    assert all(kept.values()), 'every table that is compared holds something'
    old.close()
    return path, folder, kept


def test_the_update_takes_the_code_data_out_and_nothing_else(used):
    path, folder, kept = used
    conn = connect(path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == known_version()
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert CODE_TABLES.isdisjoint({r[0] for r in conn.execute("SELECT name FROM sqlite_master")})
    # Later migrations add columns after these.
    for table, rows in kept.items():
        now = [tuple(r)[: len(rows[0]) if rows else None] for r in
               conn.execute(f"SELECT * FROM {table} ORDER BY 1, 2")]
        assert now == rows, table
    assert [tuple(r) for r in conn.execute("SELECT id, kind, state FROM jobs ORDER BY id")] == [
        (1, "process", "done"), (5, "ask", "done"),
    ]
    assert store.step_timings(conn, 1) == [("summarize", 3.5)]
    assert [(t.kind, t.prompt) for t in store.list_templates(conn)] == [("summary", "my own words")]
    # The folder on the PC is as it was.
    assert (folder / "parser.py").read_text(encoding="utf-8") == "def parse_config(): ...\n"
    # The app carries on with the meetings: the texts and the search work as before.
    assert store.check_search_index(conn) == []
    store.delete_meeting(conn, 1)
    conn.close()


def test_what_code_insights_cost_stays_in_the_totals(used):
    conn = connect(used[0])
    found = {p.purpose: p.cost_usd for p in usage.by_purpose(conn, None, None)}
    assert (found["summary"], found["code_insights"]) == (0.25, 0.5)
    assert conn.execute(
        "SELECT meeting_id, job_id FROM engine_usage WHERE purpose = 'code_insights'"
    ).fetchone()[:] == (1, None)
    conn.close()

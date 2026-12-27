import sqlite3

import pytest

from fakes import make_deps
from meetingnotes import backup, coderepos, exporter, store
from meetingnotes.config import Settings
from meetingnotes.db import safety
from meetingnotes.db.connection import connect, known_version
from test_api import client_for
from test_compare import database_at


def meeting(conn, space="work", title="Sync"):
    return store.create_notes_meeting(conn, title=title, space=space, engine="claude_api")


# Migration 15


def test_migration_15_keeps_every_row_and_adds_the_two_spaces(tmp_path, monkeypatch):
    path = tmp_path / "old.db"
    old = database_at(path, monkeypatch, 14)
    old.executescript(
        """
        INSERT INTO meetings (id, title, started_at, space, status, engine, keep, archived_at, created_at)
          VALUES (1, 'A', '2026-12-01T10:00:00+00:00', 'work', 'done', 'claude_api', 1, NULL, 'c1'),
                 (2, 'B', '2026-12-02T10:00:00+00:00', 'personal', 'failed', 'ollama', 0, 'a2', 'c2');
        INSERT INTO notes (meeting_id, body_markdown, updated_at) VALUES (1, 'kept note', 't');
        INSERT INTO tags (id, name) VALUES (1, 'Planning');
        INSERT INTO meeting_tags (meeting_id, tag_id) VALUES (2, 1);
        INSERT INTO repos (id, path, name, space, created_at, index_state, skipped_count)
          VALUES (1, 'C:/code/app', 'app', 'work', 'r1', 'ready', 3);
        INSERT INTO code_match_runs (meeting_id, summary_id, space, computed_at, topic_count)
          VALUES (1, NULL, 'work', 'm1', 2);
        """
    )
    before = {
        table: [tuple(r) for r in old.execute(f"SELECT * FROM {table} ORDER BY 1")]
        for table in ("meetings", "repos", "code_match_runs", "notes", "meeting_tags")
    }
    old.close()

    conn = connect(path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == known_version()
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    for table, rows in before.items():
        now = [tuple(r) for r in conn.execute(f"SELECT * FROM {table} ORDER BY 1")]
        if table == "meeting_tags":
            # Migration 25 adds a tag per space.
            assert set(rows) <= {n[: len(rows[0])] for n in now}
            continue
        # Later migrations add columns after these, and migration 25 moves everything to Personal.
        rows = [tuple("personal" if v == "work" else v for v in r) for r in rows]
        if table == "repos":
            # The moved repo is marked changed, so the matches made without it go stale.
            changed = [r["changed_at"] for r in conn.execute("SELECT changed_at FROM repos ORDER BY 1")]
            assert all(changed)
            now = [tuple(None if v in changed else v for v in n) for n in now]
        assert [n[: len(o)] for n, o in zip(now, rows, strict=True)] == rows
    assert [(s.key, s.name, s.meeting_count, s.repo_count) for s in store.list_spaces(conn)] == [
        ("work", "Work", 0, 0),
        ("personal", "Personal", 2, 1),
    ]
    # The rebuilt tables still count changes and still refuse an unknown engine.
    revision = store.revision(conn)
    store.update_meeting(conn, 1, title="A2")
    assert store.revision(conn) > revision
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE meetings SET engine = 'nope' WHERE id = 1")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE meetings SET space = 'gone' WHERE id = 1")
    # Deleting a meeting still takes what hangs on it.
    store.delete_meeting(conn, 1)
    assert conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM code_match_runs").fetchone()[0] == 0
    conn.close()


def test_migration_25_turns_spaces_into_tags_and_moves_everything_to_personal(tmp_path, monkeypatch):
    path = tmp_path / "old.db"
    old = database_at(path, monkeypatch, 24)
    old.executescript(
        """
        INSERT INTO spaces (key, name, export_dir, created_at) VALUES ('side', 'Side', 'D:/side', 's');
        UPDATE spaces SET export_dir = 'D:/work' WHERE key = 'work';
        INSERT INTO meetings (id, title, started_at, space, status, engine, created_at)
          VALUES (1, 'A', '2026-12-01T10:00:00+00:00', 'work', 'done', 'ollama', 'c1'),
                 (2, 'B', '2026-12-02T10:00:00+00:00', 'side', 'done', 'ollama', 'c2'),
                 (3, 'C', '2026-12-03T10:00:00+00:00', 'personal', 'done', 'ollama', 'c3');
        INSERT INTO tags (id, name) VALUES (1, 'work');
        INSERT INTO meeting_tags (meeting_id, tag_id) VALUES (1, 1);
        INSERT INTO repos (id, path, name, space, created_at, index_state, skipped_count)
          VALUES (1, 'C:/code/app', 'app', 'side', 'r1', 'ready', 0),
                 (2, 'C:/code/home', 'home', 'personal', 'r2', 'ready', 0);
        """
    )
    old.close()

    conn = connect(path)
    tags = {r[0]: r[1] for r in conn.execute("SELECT id, name FROM tags")}
    assert sorted(tags.values()) == ["Personal", "Side", "work"]
    tagged = {
        (m, tags[t]) for m, t in conn.execute("SELECT meeting_id, tag_id FROM meeting_tags")
    }
    assert tagged == {(1, "work"), (2, "Side"), (3, "Personal")}
    assert {r[0] for r in conn.execute("SELECT space FROM meetings")} == {"personal"}
    repos = conn.execute("SELECT id, space, changed_at FROM repos ORDER BY id").fetchall()
    moved = [(r["space"], r["changed_at"] is not None) for r in repos]
    assert moved == [("personal", True), ("personal", False)]
    assert conn.execute("SELECT COUNT(*) FROM spaces WHERE export_dir IS NOT NULL").fetchone()[0] == 0
    conn.close()


def test_the_upgrade_backs_the_old_database_up_first(tmp_path, monkeypatch):
    path = tmp_path / "old.db"
    database_at(path, monkeypatch, 14).close()
    connect(path).close()
    assert [c.version for c in safety.list_auto_backups(tmp_path)] == [14]


# Store


def test_a_new_space_gets_a_key_that_a_rename_keeps(conn):
    space = store.create_space(conn, "Side Project!")
    assert (space.key, space.name, space.export_dir) == ("side-project", "Side Project!", None)
    assert store.create_space(conn, "side project").key == "side-project-2"
    assert store.create_space(conn, "Æøå").key == "space"
    assert store.create_space(conn, "All").key == "all-2"
    renamed = store.update_space(conn, "side-project", name="Hobby")
    assert (renamed.key, renamed.name) == ("side-project", "Hobby")
    assert [s.key for s in store.list_spaces(conn)][:2] == ["work", "personal"]


def test_a_space_name_is_taken_in_any_letter_case(conn):
    with pytest.raises(sqlite3.IntegrityError):
        store.create_space(conn, "WORK")
    with pytest.raises(sqlite3.IntegrityError):
        store.update_space(conn, "personal", name="work")
    assert conn.in_transaction is False


def test_a_meeting_or_repo_needs_a_space_that_exists(conn):
    with pytest.raises(store.UnknownSpaceError):
        meeting(conn, space="gone")
    with pytest.raises(store.UnknownSpaceError):
        store.create_meeting(conn, title="T", space="gone", engine="claude_api")
    with pytest.raises(store.UnknownSpaceError):
        store.update_meeting(conn, meeting(conn).id, space="gone")
    with pytest.raises(store.UnknownSpaceError):
        store.add_repo(conn, path="C:/x", name="x", space="gone")
    assert store.space_or_first(conn, "gone") == "work"
    assert store.space_or_first(conn, "personal") == "personal"


def test_removing_a_space_moves_its_meetings_and_repos(conn):
    side = store.create_space(conn, "Side").key
    moved = meeting(conn, space=side)
    stays = meeting(conn, space="work")
    repo = store.add_repo(conn, path="C:/code/side", name="side", space=side)
    store.save_code_matches(conn, moved.id, summary_id=None, space=side, topic_count=0, matches=[])
    store.save_code_matches(conn, stays.id, summary_id=None, space="work", topic_count=0, matches=[])
    conn.execute("UPDATE code_match_runs SET computed_at = '2026-01-01T00:00:00+00:00'")

    assert store.delete_space(conn, side, "work") == 1
    assert store.get_meeting(conn, moved.id).space == "work"
    assert store.get_repo(conn, repo.id).space == "work"
    assert [s.key for s in store.list_spaces(conn)] == ["work", "personal"]
    # Matches from the removed space are made again; work's own are out of date, as a repo joined it.
    assert store.get_code_match_run(conn, moved.id) is None
    run = store.get_code_match_run(conn, stays.id)
    assert run is not None and store.code_matches_stale(conn, stays.id, run)


def test_a_space_is_not_removed_without_another_one_to_move_to(conn):
    held = meeting(conn, space="work")
    with pytest.raises(ValueError):
        store.delete_space(conn, "work", "work")
    with pytest.raises(KeyError):
        store.delete_space(conn, "work", "gone")
    with pytest.raises(KeyError):
        store.delete_space(conn, "gone", "work")
    assert conn.in_transaction is False
    assert store.get_meeting(conn, held.id).space == "work"


# Export folders


def test_every_space_exports_into_the_export_folder_unless_it_kept_its_own(conn, tmp_path):
    root = tmp_path / "exports"
    own = tmp_path / "elsewhere"
    side = store.create_space(conn, "Side: one").key
    first = meeting(conn, space=side, title="First")
    result = exporter.export_file(conn, first.id, root)
    assert result.path.parent == root.resolve()

    store.update_space(conn, side, export_dir=str(own))
    again = exporter.export_file(conn, first.id, root)
    assert again.path.parent == own.resolve() and again.folder == own.resolve()

    settings = Settings(export_dir=str(root))
    assert exporter.space_folders(conn, settings) == [root, own]
    assert own in coderepos.app_folders(conn, None, settings)


def test_a_backup_folder_stays_out_of_every_export_folder(conn, tmp_path):
    own = tmp_path / "elsewhere"
    side = store.create_space(conn, "Side").key
    store.update_space(conn, side, export_dir=str(own))
    settings = Settings(export_dir=str(tmp_path / "exports"))
    folders = exporter.space_folders(conn, settings)
    data = tmp_path / "data"
    assert backup.rule_problem(str(own / "copies"), data, settings, folders) is not None
    assert backup.rule_problem(str(tmp_path / "exports" / "Work"), data, settings, folders) is not None
    assert backup.rule_problem(str(tmp_path / "backups"), data, settings, folders) is None


def test_export_folders_are_read_from_a_database_without_upgrading_it(tmp_path, monkeypatch, deps):
    root = exporter.export_dir(deps.settings)
    assert backup.stored_space_folders(deps.data_dir, deps.settings) == [root]
    old = database_at(deps.db_path, monkeypatch, 14)
    old.close()
    assert backup.stored_space_folders(deps.data_dir, deps.settings) == [root]
    raw = sqlite3.connect(deps.db_path)
    assert raw.execute("PRAGMA user_version").fetchone()[0] == 14
    raw.close()


# API


def test_spaces_are_listed_added_and_renamed(deps):
    with client_for(deps) as client:
        listed = client.get("/spaces").json()
        assert [(s["key"], s["name"], s["is_default"]) for s in listed] == [
            ("work", "Work", False),
            ("personal", "Personal", True),
        ]
        root = str(exporter.export_dir(deps.settings))
        assert listed[0]["folder"] == root and listed[0]["export_dir"] == ""

        added = client.post("/spaces", json={"name": "  Side  "})
        assert added.status_code == 201
        assert (added.json()["key"], added.json()["name"]) == ("side", "Side")
        assert client.post("/spaces", json={"name": "side"}).status_code == 409
        assert client.post("/spaces", json={"name": "two\nlines"}).status_code == 422
        assert client.post("/spaces", json={"name": ""}).status_code == 422

        renamed = client.patch("/spaces/side", json={"name": "Hobby"})
        assert renamed.status_code == 200 and renamed.json()["name"] == "Hobby"
        assert client.patch("/spaces/side", json={"name": "Work"}).status_code == 409
        assert client.patch("/spaces/gone", json={"name": "X"}).status_code == 404

        created = client.post("/meetings", json={"title": "T", "space": "side"}).json()
        assert created["space"] == "side"
        assert client.get("/meetings", params={"space": "side"}).json()[0]["id"] == created["id"]
        assert client.get("/spaces").json()[2]["meeting_count"] == 1


def test_a_space_that_does_not_exist_is_refused_with_a_sentence(deps):
    with client_for(deps) as client:
        made = client.post("/meetings", json={"title": "T"}).json()
        for response in (
            client.post("/meetings", json={"title": "T", "space": "gone"}),
            client.patch(f"/meetings/{made['id']}", json={"space": "gone"}),
            client.post("/recording/start", json={"space": "gone"}),
        ):
            assert (response.status_code, response.json()) == (409, {"detail": "that space does not exist"})
        assert client.patch("/settings", json={"default_space": "gone"}).status_code == 409
        # The refused recording left nothing running.
        assert client.post("/recording/start").status_code == 200
        client.post("/recording/stop")


def test_a_space_gets_its_own_export_folder_but_not_inside_a_linked_repo(tmp_path, monkeypatch):
    # Beside the repo, not around it: a repo inside the data folder is refused.
    deps = make_deps(tmp_path / "data", monkeypatch)
    repo = tmp_path / "repo"
    repo.mkdir()
    own = tmp_path / "side notes"
    with client_for(deps) as client:
        linked = client.post("/code/repos", json={"path": str(repo), "space": "work", "index": False})
        assert linked.status_code == 201
        assert client.patch("/spaces/work", json={"export_dir": str(repo / "notes")}).status_code == 409
        assert client.patch("/spaces/work", json={"export_dir": "relative"}).status_code == 422
        chosen = client.patch("/spaces/work", json={"export_dir": str(own)}).json()
        assert chosen["export_dir"] == str(own) and chosen["folder"] == str(own)
        # A repo may not be linked inside it either.
        inside = own / "code"
        inside.mkdir(parents=True)
        clash = client.post("/code/repos", json={"path": str(inside), "space": "work", "index": False})
        assert clash.status_code == 409
        cleared = client.patch("/spaces/work", json={"export_dir": ""}).json()
        assert cleared["export_dir"] == "" and cleared["folder"] == str(exporter.export_dir(deps.settings))


def test_removing_a_space_over_the_api_moves_the_default(deps):
    with client_for(deps) as client:
        made = client.post("/meetings", json={"title": "T"}).json()
        assert made["space"] == "personal"
        assert client.delete("/spaces/personal").status_code == 422
        assert client.delete("/spaces/personal", params={"move_to": "personal"}).status_code == 409
        assert client.delete("/spaces/personal", params={"move_to": "gone"}).status_code == 409
        assert client.delete("/spaces/gone", params={"move_to": "work"}).status_code == 404
        assert client.delete("/spaces/personal", params={"move_to": "work"}).status_code == 204
        assert [(s["key"], s["is_default"], s["meeting_count"]) for s in client.get("/spaces").json()] == [
            ("work", True, 1)
        ]
        assert client.get("/settings").json()["default_space"] == "work"
        assert client.post("/meetings", json={"title": "Next"}).json()["space"] == "work"
        # The last space stays: there is nowhere to move its meetings.
        assert client.delete("/spaces/work", params={"move_to": "work"}).status_code == 409


def test_a_default_space_that_is_gone_falls_back_to_the_first_space(deps):
    deps.settings.default_space = "gone"
    with client_for(deps) as client:
        assert client.post("/meetings", json={"title": "T"}).json()["space"] == "work"
        assert client.get("/spaces").json()[0]["is_default"] is True
        assert client.get("/settings").json()["default_space"] == "work"


def test_a_batch_export_counts_by_space(deps):
    with client_for(deps) as client:
        client.post("/spaces", json={"name": "Side"})
        tag = client.post("/tags", json={"name": "Batch"}).json()["id"]
        for space in ("side", "side", "work"):
            made = client.post("/meetings", json={"title": "T", "space": space}).json()
            client.put(f"/meetings/{made['id']}/tags/{tag}")
        result = client.post("/export/batch", json={"target": "file", "space": "all", "tag_id": tag}).json()
        assert sorted((s["space"], s["name"], s["count"]) for s in result["spaces"]) == [
            ("side", "Side", 2),
            ("work", "Work", 1),
        ]
        only = client.post("/export/batch", json={"target": "file", "space": "side", "tag_id": tag}).json()
        assert only["matched"] == 2 and only["replaced"] == 2

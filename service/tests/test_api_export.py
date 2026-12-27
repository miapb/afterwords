import io
import logging
import sqlite3
import threading
import time
import zipfile
from pathlib import Path

import pytest

from logseq_standin import TOKEN, LogseqStandIn
from meetingnotes import api, cli, exporter, logseq_api, store
from meetingnotes.config import Settings
from meetingnotes.core import export
from meetingnotes.db.connection import connect
from meetingnotes.models import Segment
from test_api import client_for
from test_compare import database_at

NOTE = "NOTE-TEXT ask about the budget"
SUMMARY = "## Decisions\n- SUMMARY-TEXT ship on Friday"
LINE = "TRANSCRIPT-TEXT hello everyone"
DB_GRAPH = "Work notes"


def add_meeting(
    deps, title="Weekly sync", started_at="2026-03-02T08:30:00+00:00", status="done", tag=None, space="work"
):
    conn = deps.connect()
    try:
        meeting = store.create_meeting(
            conn, title=title, space=space, engine="ollama", started_at=started_at
        )
        store.update_meeting(conn, meeting.id, status=status, duration_ms=30 * 60_000)
        store.save_note(conn, meeting.id, NOTE)
        store.add_summary(
            conn, meeting.id, engine="ollama", model="m", template_id=None, body_markdown=SUMMARY
        )
        store.replace_segments(conn, meeting.id, [Segment(0, 1000, LINE, "mic", "me")])
        if tag is not None:
            store.add_meeting_tag(conn, meeting.id, tag)
        return meeting.id
    finally:
        conn.close()


def add_tag(deps, name):
    conn = deps.connect()
    try:
        return store.create_tag(conn, name).id
    finally:
        conn.close()


@pytest.fixture
def graph(tmp_path):
    folder = tmp_path / "graph"
    (folder / "journals").mkdir(parents=True)
    return folder


def configure(client, **settings):
    response = client.patch("/settings", json=settings)
    assert response.status_code == 200, response.json()


# Text


def test_export_text_as_markdown_with_all_parts(deps):
    meeting_id = add_meeting(deps)
    with client_for(deps) as client:
        body = client.get(f"/meetings/{meeting_id}/export").json()
    assert body["format"] == "markdown" and body["parts"] == ["summary", "notes", "transcript"]
    assert body["text"].startswith("# Weekly sync\n")
    assert NOTE in body["text"] and "SUMMARY-TEXT" in body["text"] and LINE in body["text"]
    assert body["chars"] == len(body["text"])


def test_export_text_for_an_llm_with_chosen_parts(deps):
    meeting_id = add_meeting(deps)
    with client_for(deps) as client:
        body = client.get(
            f"/meetings/{meeting_id}/export", params={"format": "llm", "parts": ["notes", "summary"]}
        ).json()
    assert body["parts"] == ["summary", "notes"]
    assert body["text"].startswith("Below is one meeting") and LINE not in body["text"]


def test_export_text_lists_only_parts_with_content(deps):
    conn = deps.connect()
    meeting = store.create_meeting(conn, title="Empty", space="personal", engine="ollama")
    conn.close()
    with client_for(deps) as client:
        body = client.get(f"/meetings/{meeting.id}/export").json()
    assert body["parts"] == [] and body["text"].startswith("# Empty\n")


@pytest.mark.parametrize(
    "params", [{"format": "html"}, {"parts": "actions"}, {"parts": ["notes"] * 7}]
)
def test_export_text_rejects_unknown_values(deps, params):
    meeting_id = add_meeting(deps)
    with client_for(deps) as client:
        assert client.get(f"/meetings/{meeting_id}/export", params=params).status_code == 422


def test_export_routes_answer_404_for_an_unknown_meeting(deps):
    with client_for(deps) as client:
        assert client.get("/meetings/99/export").status_code == 404
        assert client.post("/meetings/99/export/file").status_code == 404
        assert client.post("/meetings/99/export/logseq").status_code == 404


# Files


def test_save_as_file_goes_to_the_default_folder_in_documents(deps, documents):
    meeting_id = add_meeting(deps)
    with client_for(deps) as client:
        first = client.post(f"/meetings/{meeting_id}/export/file").json()
        second = client.post(f"/meetings/{meeting_id}/export/file", json={"parts": ["notes"]}).json()
    folder = (documents / "AfterWords").resolve()
    assert first["folder"] == str(folder) and first["path"].startswith(str(folder))
    assert first["path"].endswith(" Weekly sync.md") and not first["replaced"]
    assert second["path"] == first["path"] and second["replaced"]
    with open(second["path"], encoding="utf-8") as f:
        text = f.read()
    assert NOTE in text and "SUMMARY-TEXT" not in text


def test_a_file_has_no_transcript_unless_asked_and_can_hold_only_the_first_section(deps, tmp_path):
    meeting_id = add_meeting(deps)
    conn = deps.connect()
    store.add_summary(
        conn,
        meeting_id,
        engine="ollama",
        model="m",
        template_id=None,
        body_markdown="## Summary\nSHORT-PART\n\n## Topics\nLONG-PART",
    )
    transcript_line = store.get_segments(conn, meeting_id)[0].text
    conn.close()

    def exported(parts=None):
        body = None if parts is None else {"parts": parts}
        path = client.post(f"/meetings/{meeting_id}/export/file", json=body).json()["path"]
        with open(path, encoding="utf-8") as f:
            return f.read()

    with client_for(deps) as client:
        configure(client, export_dir=str(tmp_path / "exports"))
        usual = exported()
        assert "LONG-PART" in usual and NOTE in usual and transcript_line not in usual
        assert transcript_line in exported(["transcript"])
        short = exported(["executive"])
        assert "SHORT-PART" in short and "LONG-PART" not in short and NOTE not in short
        text = client.get(f"/meetings/{meeting_id}/export", params={"parts": "executive"}).json()
        assert text["parts"] == ["summary"] and "LONG-PART" not in text["text"]
        assert client.post(f"/meetings/{meeting_id}/export/file", json={"parts": ["x"]}).status_code == 422


def test_save_as_file_uses_the_export_dir_setting(deps, tmp_path):
    meeting_id = add_meeting(deps)
    with client_for(deps) as client:
        configure(client, export_dir=str(tmp_path / "exports"))
        body = client.post(f"/meetings/{meeting_id}/export/file").json()
    assert body["folder"] == str((tmp_path / "exports").resolve())


def test_a_write_failure_is_503_without_a_path(deps, tmp_path):
    meeting_id = add_meeting(deps)
    blocker = tmp_path / "blocker"
    blocker.write_text("a file where the folder should be")
    with client_for(deps) as client:
        configure(client, export_dir=str(blocker))
        response = client.post(f"/meetings/{meeting_id}/export/file")
    assert response.status_code == 503
    assert "could not be written" in response.json()["detail"] and str(tmp_path) not in response.text


# Word and Obsidian


def test_save_as_word_writes_a_docx_beside_the_markdown_file(deps, tmp_path):
    meeting_id = add_meeting(deps)
    with client_for(deps) as client:
        configure(client, export_dir=str(tmp_path / "out"))
        markdown = client.post(f"/meetings/{meeting_id}/export/file").json()
        first = client.post(f"/meetings/{meeting_id}/export/word").json()
        second = client.post(f"/meetings/{meeting_id}/export/word", json={"parts": ["notes"]}).json()
    assert first["path"] == markdown["path"][:-3] + ".docx" and not first["replaced"]
    assert second["path"] == first["path"] and second["replaced"]
    with zipfile.ZipFile(second["path"]) as archive:
        document = archive.read("word/document.xml").decode("utf-8")
    assert NOTE in document and "SUMMARY-TEXT" not in document
    with open(markdown["path"], encoding="utf-8") as f:
        assert "SUMMARY-TEXT" in f.read()


def test_a_folder_chosen_for_the_file_gets_it_without_a_space_folder(deps, tmp_path):
    meeting_id = add_meeting(deps)
    chosen = tmp_path / "picked"
    with client_for(deps) as client:
        configure(client, export_dir=str(tmp_path / "out"))
        markdown = client.post(f"/meetings/{meeting_id}/export/file", json={"folder": str(chosen)}).json()
        word = client.post(f"/meetings/{meeting_id}/export/word", json={"folder": str(chosen)}).json()
        relative = client.post(f"/meetings/{meeting_id}/export/file", json={"folder": "picked"})
    assert Path(markdown["path"]).parent == chosen.resolve() == Path(word["path"]).parent
    assert not (tmp_path / "out").exists()
    assert relative.status_code == 422


def test_obsidian_is_409_until_the_vault_is_set_and_exists(deps, tmp_path):
    meeting_id = add_meeting(deps)
    with client_for(deps) as client:
        response = client.post(f"/meetings/{meeting_id}/export/obsidian")
        assert response.status_code == 409 and "Set the Obsidian vault" in response.json()["detail"]
        configure(client, obsidian_vault_dir=str(tmp_path / "missing"))
        response = client.post(f"/meetings/{meeting_id}/export/obsidian")
        assert response.status_code == 409 and "does not exist" in response.json()["detail"]
        assert client.get("/export/folders").json()["obsidian_problem"] is not None
        for bad in ("relative/folder", "\\\\server\\share"):
            assert client.patch("/settings", json={"obsidian_vault_dir": bad}).status_code == 422
    assert not (tmp_path / "missing").exists()


def test_send_to_obsidian_writes_a_note_with_properties(deps, tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    meeting_id = add_meeting(deps, tag=add_tag(deps, "Budget 2026"))
    with client_for(deps) as client:
        configure(client, obsidian_vault_dir=str(vault))
        folders = client.get("/export/folders").json()
        first = client.post(f"/meetings/{meeting_id}/export/obsidian").json()
        second = client.post(f"/meetings/{meeting_id}/export/obsidian").json()
    assert folders["obsidian_vault_dir"] == str(vault) and folders["obsidian_problem"] is None
    assert first["folder"] == str(vault.resolve()) and not first["replaced"] and second["replaced"]
    notes = list(vault.rglob("*.md"))
    assert [n.parent.name for n in notes] == ["Meetings"] and str(notes[0]) == second["path"]
    text = notes[0].read_text(encoding="utf-8")
    assert text.startswith(
        '---\ndate: 2026-03-02\ntags:\n  - "meeting"\n  - "Budget-2026"\n---\n\n'
    )
    assert NOTE in text and "SUMMARY-TEXT" in text


def test_obsidian_tags_drop_what_obsidian_refuses():
    assert export.obsidian_tag(" Q1 plan! ") == "Q1-plan"
    assert export.obsidian_tag("team/økonomi") == "team/økonomi"
    assert export.obsidian_tag("2026") is None and export.obsidian_tag("!!") is None


def test_migration_17_keeps_earlier_exports_and_takes_the_new_targets(tmp_path, monkeypatch):
    path = tmp_path / "old.db"
    old = database_at(path, monkeypatch, 16)
    old.executescript(
        """
        INSERT INTO meetings (id, title, started_at, space, status, engine, created_at)
          VALUES (1, 'A', '2026-12-01T10:00:00+00:00', 'work', 'done', 'ollama', 'c');
        INSERT INTO exports (meeting_id, target, folder, rel_path, sha256, exported_at)
          VALUES (1, 'file', 'f', 'p', 's', 't');
        """
    )
    with pytest.raises(sqlite3.IntegrityError):
        old.execute("UPDATE exports SET target = 'word'")
    old.close()

    conn = connect(path)
    try:
        rows = conn.execute("SELECT meeting_id, target, folder, rel_path FROM exports")
        assert [tuple(r) for r in rows] == [(1, "file", "f", "p")]
        conn.execute("UPDATE exports SET target = 'word'")
        conn.execute("DELETE FROM meetings")
        assert conn.execute("SELECT COUNT(*) FROM exports").fetchone()[0] == 0
    finally:
        conn.close()


def test_migration_43_takes_an_earlier_export_as_the_full_one(tmp_path, monkeypatch):
    path = tmp_path / "old.db"
    old = database_at(path, monkeypatch, 42)
    old.executescript(
        """
        INSERT INTO meetings (id, title, started_at, space, status, engine, created_at)
          VALUES (1, 'A', '2026-12-01T10:00:00+00:00', 'work', 'done', 'ollama', 'c');
        INSERT INTO exports (id, meeting_id, target, folder, rel_path, sha256, exported_at)
          VALUES (7, 1, 'word', 'f', 'a.docx', 's', 't');
        """
    )
    old.close()

    conn = connect(path)
    try:
        assert store.get_export(conn, 1, "word", "f").rel_path == "a.docx"
        assert store.get_export(conn, 1, "word", "f", "executive") is None
        store.save_export(conn, 1, "word", "f", "b.docx", "s", "executive")
        assert store.get_export(conn, 1, "word", "f").rel_path == "a.docx"
        conn.execute("DELETE FROM meetings")
        assert conn.execute("SELECT COUNT(*) FROM exports").fetchone()[0] == 0
    finally:
        conn.close()


# Logseq


def test_logseq_is_409_until_the_folder_is_set_and_a_graph(deps, tmp_path):
    meeting_id = add_meeting(deps)
    with client_for(deps) as client:
        response = client.post(f"/meetings/{meeting_id}/export/logseq")
        assert response.status_code == 409 and "Set the Logseq folder" in response.json()["detail"]
        (tmp_path / "notes").mkdir()
        configure(client, logseq_graph_dir=str(tmp_path / "notes"))
        response = client.post(f"/meetings/{meeting_id}/export/logseq")
        assert response.status_code == 409 and "does not look like a graph" in response.json()["detail"]
        folders = client.get("/export/folders").json()
    assert folders["logseq_ready"] is False and "graph" in folders["logseq_problem"]


def test_send_to_logseq_writes_the_page_and_links_it_once(deps, graph):
    meeting_id = add_meeting(deps)
    with client_for(deps) as client:
        configure(client, logseq_graph_dir=str(graph))
        first = client.post(f"/meetings/{meeting_id}/export/logseq").json()
        second = client.post(f"/meetings/{meeting_id}/export/logseq").json()
    assert first["page"].endswith(" Weekly sync") and first["journal_added"] and not first["replaced"]
    assert second["replaced"] and not second["journal_added"] and second["path"] == first["path"]
    assert first["path"].startswith(str((graph / "pages").resolve()))
    with open(first["journal_path"], encoding="utf-8") as f:
        assert f.read() == f"- [[{first['page']}]]\n"


# Settings and folders


def test_export_settings_are_editable_and_checked(deps, tmp_path):
    with client_for(deps) as client:
        assert client.get("/settings").json()["export_dir"] == ""
        configure(client, export_dir=f"  {tmp_path}  ", logseq_graph_dir="")
        assert client.get("/settings").json()["export_dir"] == str(tmp_path)
        for bad in ("relative/folder", "\\\\server\\share", "//server/share", "x" * 301):
            assert client.patch("/settings", json={"logseq_graph_dir": bad}).status_code == 422
            assert client.patch("/settings", json={"export_dir": bad}).status_code == 422


def test_export_folders_shows_the_default_and_the_logseq_state(deps, documents, graph):
    with client_for(deps) as client:
        body = client.get("/export/folders").json()
        assert body == {
            "export_dir": str(documents / "AfterWords"),
            "default_export_dir": str(documents / "AfterWords"),
            "logseq_graph_dir": "",
            "logseq_ready": False,
            "logseq_problem": "Set the Logseq folder in Settings.",
            "logseq_db_graph": "",
            "obsidian_vault_dir": "",
            "obsidian_problem": "Set the Obsidian vault folder in Settings.",
        }
        configure(client, logseq_graph_dir=str(graph))
        body = client.get("/export/folders").json()
    assert body["logseq_ready"] is True and body["logseq_problem"] is None
    assert not (documents / "AfterWords").exists()


# A Logseq database graph


@pytest.fixture
def logseq(deps):
    with LogseqStandIn(DB_GRAPH) as standin:
        deps.settings.logseq_api_url = standin.url
        deps.settings.logseq_db_graph = DB_GRAPH
        logseq_api.save_token(TOKEN)
        yield standin


def test_send_to_a_logseq_database_graph_creates_then_replaces(deps, logseq, caplog):
    meeting_id = add_meeting(deps)
    with client_for(deps) as client, caplog.at_level(logging.DEBUG):
        assert client.get("/export/folders").json()["logseq_db_graph"] == DB_GRAPH
        first = client.post(f"/meetings/{meeting_id}/export/logseq-db")
        again = client.post(
            f"/meetings/{meeting_id}/export/logseq-db", json={"parts": ["summary", "transcript"]}
        )
    assert first.status_code == 200, first.json()
    body = first.json()
    assert body["graph"] == DB_GRAPH and body["action"] == "create" and body["warning"] is None
    assert "Weekly sync" in body["page"] and body["blocks"] > 0
    assert again.json()["action"] == "replace" and again.json()["blocks"] > body["blocks"]
    assert len(logseq.meeting_pages()) == 1
    for text in (NOTE, SUMMARY, LINE, TOKEN, "Weekly sync"):
        assert text not in caplog.text


def test_two_logseq_database_exports_at_once_make_one_page(deps, logseq, monkeypatch):
    meeting_id = add_meeting(deps)
    free_name = logseq_api._free_name

    def slow_free_name(client, wanted):
        time.sleep(0.2)
        return free_name(client, wanted)

    monkeypatch.setattr(logseq_api, "_free_name", slow_free_name)
    actions = []
    with client_for(deps) as client:

        def send():
            actions.append(client.post(f"/meetings/{meeting_id}/export/logseq-db").json()["action"])

        threads = [threading.Thread(target=send) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
    assert sorted(actions) == ["create", "replace"]
    assert len(logseq.meeting_pages()) == 1


def test_logseq_database_export_refuses_another_open_graph(deps, logseq):
    meeting_id = add_meeting(deps)
    logseq.graphs = ["Personal"]
    with client_for(deps) as client:
        response = client.post(f"/meetings/{meeting_id}/export/logseq-db")
    assert response.status_code == 409 and "Nothing" in response.json()["detail"]
    assert logseq.writes() == []


def test_logseq_database_export_warns_when_the_graph_changes(deps, logseq):
    meeting_id = add_meeting(deps)
    logseq.graphs = [DB_GRAPH, DB_GRAPH, "Personal"]
    with client_for(deps) as client:
        response = client.post(f"/meetings/{meeting_id}/export/logseq-db")
    assert response.status_code == 200 and "changed during the export" in response.json()["warning"]


def test_logseq_database_export_needs_a_graph_a_token_and_a_finished_meeting(deps, logseq):
    busy = add_meeting(deps, status="processing")
    meeting_id = add_meeting(deps)
    with client_for(deps) as client:
        assert client.post(f"/meetings/{busy}/export/logseq-db").status_code == 409
        assert client.post("/meetings/999/export/logseq-db").status_code == 404
        logseq.token = "another-token"
        refused = client.post(f"/meetings/{meeting_id}/export/logseq-db")
        logseq_api.clear_token()
        assert client.post(f"/meetings/{meeting_id}/export/logseq-db").status_code == 409
        deps.settings.logseq_db_graph = ""
        assert client.post(f"/meetings/{meeting_id}/export/logseq-db").status_code == 409
        assert client.get("/export/folders").json()["logseq_db_graph"] == ""
    assert refused.status_code == 409 and TOKEN not in refused.text
    assert logseq.writes() == []


def test_logseq_database_export_says_so_when_logseq_does_not_answer(deps, logseq):
    meeting_id = add_meeting(deps)
    deps.settings.logseq_api_url = "http://127.0.0.1:9"
    with client_for(deps) as client:
        response = client.post(f"/meetings/{meeting_id}/export/logseq-db")
    assert response.status_code == 409 and "Nothing was written" in response.json()["detail"]


def test_logseq_database_export_is_503_when_logseq_fails_while_writing(deps, logseq):
    meeting_id = add_meeting(deps)
    logseq.overrides["logseq.Editor.createPage"] = (500, b"{}", {})
    with client_for(deps) as client:
        response = client.post(f"/meetings/{meeting_id}/export/logseq-db")
    assert response.status_code == 503


def test_logseq_setup_from_the_app_stores_the_token_and_chooses_the_graph(deps, caplog):
    with LogseqStandIn(DB_GRAPH) as standin, client_for(deps) as client, caplog.at_level(logging.DEBUG):
        deps.settings.logseq_api_url = standin.url
        deps.settings.save(deps.data_dir)
        status = client.get("/logseq").json()
        assert (status["token_stored"], status["answers"], status["ready"]) == (False, True, False)
        assert status["chosen_graph"] == "" and status["open_graph"] is None

        for bad in ("", "has space", "x" * 2000):
            response = client.put("/logseq/token", json={"token": bad})
            assert response.status_code == 422 and (not bad or bad not in response.text)
        status = client.put("/logseq/token", json={"token": TOKEN}).json()
        assert status["token_stored"] is True and status["open_graph"] == DB_GRAPH and not status["ready"]

        assert client.put("/logseq/graph", json={"name": "two" + chr(10) + "lines"}).status_code == 422
        status = client.put("/logseq/graph", json={"name": f" {DB_GRAPH} "}).json()
        assert status["chosen_graph"] == DB_GRAPH and status["ready"] is True
        assert client.get("/export/folders").json()["logseq_db_graph"] == DB_GRAPH
        assert Settings.load(deps.data_dir).logseq_db_graph == DB_GRAPH

        standin.graphs = ["Personal"]
        status = client.get("/logseq").json()
        assert status["open_graph"] == "Personal" and status["ready"] is False

        assert client.put("/logseq/graph", json={"name": ""}).json()["chosen_graph"] == ""
        status = client.delete("/logseq/token").json()
        assert status["token_stored"] is False
        assert standin.writes() == []
    assert TOKEN not in caplog.text and TOKEN not in str(status)


def test_logseq_status_says_so_when_logseq_is_not_running(deps):
    deps.settings.logseq_api_url = "http://127.0.0.1:9"
    with client_for(deps) as client:
        status = client.get("/logseq").json()
    assert status["answers"] is False and status["answer_problem"] and status["ready"] is False


# Several meetings


def test_batch_export_by_tag_and_date_range(deps, tmp_path):
    team = add_tag(deps, "Team")
    add_meeting(deps, title="March", tag=team)
    add_meeting(deps, title="April", started_at="2026-04-02T08:30:00+00:00", tag=team)
    add_meeting(deps, title="Untagged")
    add_meeting(deps, title="Busy", status="processing", tag=team)
    with client_for(deps) as client:
        configure(client, export_dir=str(tmp_path / "out"))
        body = client.post("/export/batch", json={"target": "file", "space": "work", "tag_id": team}).json()
        assert (body["matched"], body["created"], body["skipped"], body["failed"]) == (3, 2, 1, 0)
        assert body["folder"] == str((tmp_path / "out").resolve()) and body["target"] == "file"
        ranged = client.post(
            "/export/batch",
            json={
                "target": "file",
                "space": "all",
                "from": "2026-03-01T00:00:00+01:00",
                "to": "2026-04-01T00:00:00+02:00",
            },
        ).json()
    assert (ranged["matched"], ranged["created"], ranged["replaced"], ranged["skipped"]) == (3, 1, 1, 1)
    assert len(list((tmp_path / "out").glob("*.md"))) == 3


def test_batch_export_to_logseq(deps, graph):
    team = add_tag(deps, "Team")
    add_meeting(deps, title="One", tag=team)
    add_meeting(deps, title="Two", tag=team)
    with client_for(deps) as client:
        configure(client, logseq_graph_dir=str(graph))
        request = {"target": "logseq", "space": "work", "tag_id": team, "parts": ["summary"]}
        body = client.post("/export/batch", json=request).json()
    assert body["created"] == 2 and body["folder"] == str(graph.resolve())
    assert len(list((graph / "pages").iterdir())) == 2


def test_batch_export_keeps_to_the_chosen_space_and_counts_each(deps, tmp_path):
    team = add_tag(deps, "Team")
    add_meeting(deps, title="Work", tag=team)
    add_meeting(deps, title="Home", tag=team, space="personal")
    with client_for(deps) as client:
        configure(client, export_dir=str(tmp_path))
        work = client.post("/export/batch", json={"target": "file", "space": "work", "tag_id": team}).json()
        both = client.post("/export/batch", json={"target": "file", "space": "all", "tag_id": team}).json()
    assert (work["matched"], work["spaces"]) == (1, [{"space": "work", "name": "Work", "count": 1}])
    assert both["matched"] == 2 and sorted((s["name"], s["count"]) for s in both["spaces"]) == [
        ("Personal", 1),
        ("Work", 1),
    ]
    assert len(list(tmp_path.glob("*.md"))) == 2


def test_batch_export_serves_other_requests_between_meetings(deps, tmp_path, monkeypatch):
    team = add_tag(deps, "Team")
    for n in range(8):
        add_meeting(deps, title=f"Meeting {n}", tag=team)
    monkeypatch.setattr(api, "BATCH_PAUSE_S", 0.05)
    written = []
    started = threading.Event()
    real = exporter.export_file

    def export_file(*args, **kwargs):
        result = real(*args, **kwargs)
        written.append(result.path)
        started.set()
        return result

    monkeypatch.setattr(exporter, "export_file", export_file)
    with client_for(deps) as client:
        configure(client, export_dir=str(tmp_path))
        request = {"target": "file", "space": "all", "tag_id": team}
        batch = threading.Thread(target=client.post, args=("/export/batch",), kwargs={"json": request})
        batch.start()
        assert started.wait(5)
        assert client.get("/tags").status_code == 200
        done_when_answered = len(written)
        batch.join(10)
    assert 0 < done_when_answered < 8 and len(written) == 8


@pytest.mark.parametrize(
    "body",
    [
        {"target": "file", "space": "all"},
        {"target": "file", "tag_id": 1},
        {"target": "file", "space": "Both of them", "tag_id": 1},
        {"target": "pdf", "space": "all", "tag_id": 1},
        {"target": "file", "space": "all", "from": "2026-03-01T00:00:00"},
        {"target": "file", "space": "all", "tag_id": 1, "parts": ["all"]},
        {"target": "file", "space": "all", "tag_id": 1, "folder": "C:\\elsewhere"},
    ],
)
def test_batch_export_rejects_bad_requests(deps, body):
    with client_for(deps) as client:
        assert client.post("/export/batch", json=body).status_code == 422


def test_batch_export_needs_a_known_tag_and_a_logseq_graph(deps):
    with client_for(deps) as client:
        unknown = {"target": "file", "space": "all", "tag_id": 5}
        assert client.post("/export/batch", json=unknown).status_code == 404
        team = client.post("/tags", json={"name": "Team"}).json()["id"]
        response = client.post("/export/batch", json={"target": "logseq", "space": "all", "tag_id": team})
    assert response.status_code == 409


@pytest.mark.parametrize("status", ["recording", "queued", "processing"])
def test_a_busy_meeting_is_409_for_every_target(deps, graph, tmp_path, status):
    meeting_id = add_meeting(deps, status=status)
    with client_for(deps) as client:
        configure(
            client,
            export_dir=str(tmp_path / "out"),
            logseq_graph_dir=str(graph),
            obsidian_vault_dir=str(graph),
        )
        for target in ("file", "logseq", "word", "obsidian"):
            response = client.post(f"/meetings/{meeting_id}/export/{target}")
            assert response.status_code == 409 and "still being recorded" in response.json()["detail"]
    assert not list(tmp_path.rglob("*.md")) and not list(tmp_path.rglob("*.docx"))


def test_exports_log_no_meeting_text(deps, graph, caplog):
    caplog.set_level(logging.DEBUG)
    meeting_id = add_meeting(deps, title="Secret title")
    with client_for(deps) as client:
        configure(client, logseq_graph_dir=str(graph), obsidian_vault_dir=str(graph))
        client.get(f"/meetings/{meeting_id}/export")
        for target in ("file", "logseq", "word", "obsidian"):
            assert client.post(f"/meetings/{meeting_id}/export/{target}").status_code == 200
    for secret in (NOTE, "SUMMARY-TEXT", LINE, "Secret title"):
        assert secret not in caplog.text


# Command line


def run(deps, *argv):
    out = io.StringIO()
    code = cli.main(list(argv), deps=deps, out=out)
    return code, out.getvalue()


def test_cli_prints_markdown_or_the_llm_block(deps):
    meeting_id = add_meeting(deps)
    code, out = run(deps, "export", str(meeting_id))
    assert code == 0 and out.startswith("# Weekly sync\n") and LINE in out
    code, out = run(deps, "export", str(meeting_id), "--parts", "notes", "--format", "llm")
    assert code == 0 and out.startswith("Below is one meeting") and NOTE in out and LINE not in out


def test_cli_writes_a_file_and_updates_it(deps, documents, capsys):
    meeting_id = add_meeting(deps)
    code, out = run(deps, "export", str(meeting_id), "--to", "file")
    assert code == 0 and out.startswith("Saved ") and str(documents) in out
    code, out = run(deps, "export", str(meeting_id), "--to", "file")
    assert code == 0 and out.startswith("Updated ")


def test_cli_sends_to_logseq(deps, graph, capsys):
    meeting_id = add_meeting(deps)
    deps.settings.logseq_graph_dir = str(graph)
    code, out = run(deps, "export", str(meeting_id), "--to", "logseq")
    assert code == 0 and "Added a link to the journal" in out
    code, out = run(deps, "export", str(meeting_id), "--to", "logseq")
    assert code == 0 and "Already linked from the journal" in out


def test_cli_export_errors(deps, capsys):
    assert run(deps, "export", "42")[0] == 1
    assert "no meeting 42" in capsys.readouterr().err
    meeting_id = add_meeting(deps)
    assert run(deps, "export", str(meeting_id), "--to", "logseq")[0] == 1
    assert "Set the Logseq folder in Settings." in capsys.readouterr().err
    assert run(deps, "export", str(meeting_id), "--parts", "everything")[0] == 2

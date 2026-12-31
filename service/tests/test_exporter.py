import logging
import os
import stat
import zipfile

import pytest

from meetingnotes import exporter, store
from meetingnotes.config import Settings
from meetingnotes.core import export
from meetingnotes.models import Segment

SECRET_NOTE = "NOTE-TEXT hemmelig avtale"
SECRET_SUMMARY = "SUMMARY-TEXT kutt i budsjettet"
SECRET_LINE = "TRANSCRIPT-TEXT vi flytter datoen"


def add_meeting(conn, title="Weekly sync", started_at="2026-03-02T08:30:00+00:00", status="done", tags=()):
    meeting = store.create_meeting(conn, title=title, space="work", engine="ollama", started_at=started_at)
    store.update_meeting(conn, meeting.id, status=status, duration_ms=45 * 60_000)
    store.save_note(conn, meeting.id, SECRET_NOTE)
    store.add_summary(
        conn, meeting.id, engine="ollama", model="m", template_id=None, body_markdown=SECRET_SUMMARY
    )
    store.replace_segments(conn, meeting.id, [Segment(0, 1000, SECRET_LINE, "mic", "me")])
    for name in tags:
        tag = next((t for t in store.list_tags(conn) if t.name == name), None) or store.create_tag(conn, name)
        store.add_meeting_tag(conn, meeting.id, tag.id)
    return meeting.id


def add_combined(conn, meeting_id):
    store.add_comparison(
        conn, meeting_id, engine="ollama", model="m", template_id=None, result_json="{}",
        draft_markdown="COMBINED-TEXT",
    )


@pytest.fixture
def graph(tmp_path):
    folder = tmp_path / "graph"
    (folder / "pages").mkdir(parents=True)
    return folder


def local_day(conn, meeting_id):
    return exporter.load(conn, meeting_id).started_at.strftime("%Y_%m_%d")


# Loading and the export folder


def test_load_reads_the_latest_summary_tags_note_and_transcript(conn):
    meeting_id = add_meeting(conn, tags=("Team",))
    store.add_summary(conn, meeting_id, engine="ollama", model="m", template_id=None, body_markdown="newer")
    loaded = exporter.load(conn, meeting_id)
    assert (loaded.summary, loaded.notes, loaded.tags) == ("newer", SECRET_NOTE, ("Team",))
    assert [s.text for s in loaded.transcript] == [SECRET_LINE]
    assert loaded.started_at.tzinfo is not None
    with pytest.raises(KeyError):
        exporter.load(conn, 999)


def test_export_folder_from_before_the_rename_stays_in_use(documents):
    earlier = documents / "Meeting notes"
    earlier.mkdir(parents=True)
    assert exporter.export_dir(Settings()) == earlier
    (documents / "AfterWords").mkdir()
    assert exporter.export_dir(Settings()) == documents / "AfterWords"


def test_export_folder_defaults_to_the_apps_name_in_documents(documents):
    assert exporter.export_dir(Settings()) == documents / "AfterWords"
    chosen = documents / "Exports"
    assert exporter.export_dir(Settings(export_dir=str(chosen))) == chosen


# Files


def test_file_export_writes_utf8_markdown_named_by_date_and_title(conn, tmp_path):
    meeting_id = add_meeting(conn, title="Møte: plan/budsjett")
    result = exporter.export_file(conn, meeting_id, tmp_path / "out")
    assert result.path.parent == (tmp_path / "out").resolve()
    assert result.path.name.endswith(" Møte - plan-budsjett.md") and not result.replaced
    text = result.path.read_bytes().decode("utf-8")
    assert text.startswith("# Møte: plan/budsjett\n") and SECRET_SUMMARY in text
    assert b"\r\n" not in result.path.read_bytes()
    assert [p.name for p in result.path.parent.iterdir()] == [result.path.name]


def test_file_export_takes_the_chosen_parts(conn, tmp_path):
    meeting_id = add_meeting(conn)
    text = exporter.export_file(conn, meeting_id, tmp_path, ["notes"]).path.read_text(encoding="utf-8")
    assert SECRET_NOTE in text and SECRET_SUMMARY not in text and SECRET_LINE not in text


def test_re_export_replaces_its_own_file(conn, tmp_path):
    meeting_id = add_meeting(conn)
    first = exporter.export_file(conn, meeting_id, tmp_path)
    store.save_note(conn, meeting_id, "changed note")
    second = exporter.export_file(conn, meeting_id, tmp_path)
    assert second.path == first.path and second.replaced
    assert "changed note" in second.path.read_text(encoding="utf-8")
    assert len(list(tmp_path.rglob("*.md"))) == 1


@pytest.mark.parametrize("order", [("summary", "executive"), ("executive", "summary")])
@pytest.mark.parametrize("write", [exporter.export_file, exporter.export_word, exporter.export_obsidian])
def test_the_full_and_the_executive_summary_stand_side_by_side(conn, tmp_path, write, order):
    meeting_id = add_meeting(conn)
    store.add_summary(
        conn, meeting_id, engine="ollama", model="m", template_id=None,
        body_markdown="## In short\n\nShort text\n\n## Details\n\nLong text",
    )
    out = tmp_path / "out"
    out.mkdir()
    paths = {}
    for part in order:
        result = write(conn, meeting_id, out, [part])
        assert not result.replaced
        paths[part] = result.path
    full, short = paths["summary"], paths["executive"]
    assert full.stem.endswith(" Weekly sync")
    assert short.name == f"{full.stem} (executive summary){full.suffix}" and short.parent == full.parent
    before = full.read_bytes()

    # The same kind again updates its own file and leaves the other alone.
    store.update_meeting(conn, meeting_id, title="Renamed")
    again = write(conn, meeting_id, out, ["executive"])
    assert again.path == short and again.replaced and full.read_bytes() == before
    assert write(conn, meeting_id, out, ["summary"]).path == full
    assert sorted(p for p in full.parent.iterdir() if p.is_file()) == sorted([full, short])
    if full.suffix == ".md":
        assert "Long text" in full.read_text(encoding="utf-8")
        assert "Short text" in short.read_text(encoding="utf-8")
        assert "Long text" not in short.read_text(encoding="utf-8")


@pytest.mark.parametrize("write", [exporter.export_file, exporter.export_word, exporter.export_obsidian])
def test_the_combined_summary_has_a_file_of_its_own(conn, tmp_path, write):
    meeting_id = add_meeting(conn)
    add_combined(conn, meeting_id)
    out = tmp_path / "out"
    out.mkdir()
    full = write(conn, meeting_id, out, ["summary"]).path
    before = full.read_bytes()
    combined = write(conn, meeting_id, out, ["combined"])
    assert combined.path.name == f"{full.stem} (combined summary){full.suffix}" and not combined.replaced
    again = write(conn, meeting_id, out, ["combined"])
    assert again.path == combined.path and again.replaced and full.read_bytes() == before
    if full.suffix == ".md":
        assert "COMBINED-TEXT" in combined.path.read_text(encoding="utf-8")
    # Together with other parts it is one of the full file's parts.
    assert write(conn, meeting_id, out, ["summary", "combined"]).path == full


def test_combined_notes_keep_the_plain_name_in_a_meeting_without_a_summary(conn, tmp_path):
    meeting_id = add_meeting(conn)
    conn.execute("DELETE FROM summaries")
    first = exporter.export_file(conn, meeting_id, tmp_path, ["notes"]).path
    add_combined(conn, meeting_id)
    meetings = [store.get_meeting(conn, meeting_id)]
    assert exporter.export_many(conn, meetings, "file", tmp_path).replaced == 1
    assert exporter.export_file(conn, meeting_id, tmp_path, ["combined"]).path == first
    assert "COMBINED-TEXT" in first.read_text(encoding="utf-8")
    assert [p.name for p in tmp_path.glob("*.md")] == [first.name]

    # Once there is a summary, that is what the plain file is for.
    store.add_summary(
        conn, meeting_id, engine="ollama", model="m", template_id=None, body_markdown=SECRET_SUMMARY
    )
    combined = exporter.export_file(conn, meeting_id, tmp_path, ["combined"]).path
    assert combined.name == f"{first.stem} (combined summary).md"
    assert exporter.export_file(conn, meeting_id, tmp_path, ["summary"]).path == first
    assert SECRET_SUMMARY in first.read_text(encoding="utf-8")
    assert "COMBINED-TEXT" in combined.read_text(encoding="utf-8")


def test_an_edited_executive_summary_is_kept_and_the_new_one_gets_a_number(conn, tmp_path):
    meeting_id = add_meeting(conn)
    first = exporter.export_file(conn, meeting_id, tmp_path, ["executive"]).path
    first.write_text("edited by hand", encoding="utf-8")
    second = exporter.export_file(conn, meeting_id, tmp_path, ["executive"])
    assert first.read_text(encoding="utf-8") == "edited by hand"
    assert second.path.stem == first.stem + " (2)" and not second.replaced


def test_re_export_keeps_its_file_name_after_a_rename(conn, tmp_path):
    meeting_id = add_meeting(conn)
    first = exporter.export_file(conn, meeting_id, tmp_path)
    store.update_meeting(conn, meeting_id, title="Renamed")
    assert exporter.export_file(conn, meeting_id, tmp_path).path == first.path


def test_a_foreign_file_with_the_name_is_never_overwritten(conn, tmp_path):
    meeting_id = add_meeting(conn)
    foreign = tmp_path / f"{exporter.load(conn, meeting_id).started_at:%Y-%m-%d} Weekly sync.md"
    foreign.write_bytes(b"mine, not the app's")
    result = exporter.export_file(conn, meeting_id, tmp_path)
    assert foreign.read_bytes() == b"mine, not the app's"
    assert result.path.name == foreign.stem + " (2).md" and not result.replaced


def test_an_edited_export_is_not_overwritten(conn, tmp_path):
    meeting_id = add_meeting(conn)
    first = exporter.export_file(conn, meeting_id, tmp_path)
    first.path.write_text("edited by hand", encoding="utf-8")
    second = exporter.export_file(conn, meeting_id, tmp_path)
    assert first.path.read_text(encoding="utf-8") == "edited by hand"
    assert second.path != first.path and not second.replaced
    # The new file is the one a later export updates.
    assert exporter.export_file(conn, meeting_id, tmp_path).path == second.path


def test_a_deleted_export_is_written_again_under_its_name(conn, tmp_path):
    meeting_id = add_meeting(conn)
    first = exporter.export_file(conn, meeting_id, tmp_path)
    first.path.unlink()
    again = exporter.export_file(conn, meeting_id, tmp_path)
    assert again.path == first.path and not again.replaced


def test_two_meetings_with_the_same_date_and_title_get_numbered_files(conn, tmp_path):
    one, two = add_meeting(conn), add_meeting(conn)
    first = exporter.export_file(conn, one, tmp_path)
    second = exporter.export_file(conn, two, tmp_path)
    assert second.path.name == first.path.stem + " (2).md"
    # Each re-export goes back to its own file.
    assert exporter.export_file(conn, two, tmp_path).path == second.path
    assert exporter.export_file(conn, one, tmp_path).path == first.path


@pytest.mark.parametrize(
    "title", ["../../escape", "..\\..\\escape", "C:\\Windows\\x", "/etc/passwd", "CON", ".."]
)
def test_titles_cannot_write_outside_the_folder(conn, tmp_path, title):
    folder = tmp_path / "out"
    meeting_id = add_meeting(conn, title=title)
    result = exporter.export_file(conn, meeting_id, folder)
    assert result.path.parent == folder.resolve()
    assert sorted(p.name for p in tmp_path.iterdir() if not p.name.startswith("test.db")) == ["out"]


def test_every_space_exports_straight_into_the_folder(conn, tmp_path):
    work = add_meeting(conn)
    personal = add_meeting(conn, title="Dentist")
    store.update_meeting(conn, personal, space="personal")
    assert exporter.export_file(conn, work, tmp_path).path.parent == tmp_path.resolve()
    assert exporter.export_file(conn, personal, tmp_path).path.parent == tmp_path.resolve()


def test_a_busy_meeting_is_not_exported(conn, graph, tmp_path):
    for status in exporter.BUSY_STATUSES:
        meeting_id = add_meeting(conn, status=status)
        with pytest.raises(exporter.ExportBusyError):
            exporter.export_file(conn, meeting_id, tmp_path / "files")
        with pytest.raises(exporter.ExportBusyError):
            exporter.export_logseq(conn, meeting_id, graph)
    assert not list(tmp_path.rglob("*.md"))


def test_a_recorded_path_outside_the_folder_is_refused(conn, tmp_path):
    meeting_id = add_meeting(conn)
    folder = (tmp_path / "out").resolve()
    folder.mkdir()
    store.save_export(conn, meeting_id, "file", os.path.normcase(str(folder)), "../evil.md", "x")
    with pytest.raises(exporter.ExportConfigError, match="outside"):
        exporter.export_file(conn, meeting_id, folder)
    assert not (tmp_path / "evil.md").exists()


def test_a_relative_or_network_folder_is_refused(conn):
    meeting_id = add_meeting(conn)
    for folder in ("relative/out", "\\\\server\\share"):
        with pytest.raises(exporter.ExportConfigError, match="full path"):
            exporter.export_file(conn, meeting_id, exporter.Path(folder))


def test_a_folder_that_is_a_file_gives_a_clear_error_without_the_path(conn, tmp_path):
    meeting_id = add_meeting(conn)
    blocker = tmp_path / "out"
    blocker.write_text("x")
    with pytest.raises(exporter.ExportWriteError) as caught:
        exporter.export_file(conn, meeting_id, blocker)
    assert "could not be written" in str(caught.value) and str(tmp_path) not in str(caught.value)


def test_a_read_only_folder_gives_a_clear_error(conn, tmp_path, monkeypatch):
    meeting_id = add_meeting(conn)

    def refuse(path):
        raise PermissionError(13, "Access is denied", str(path))

    monkeypatch.setattr(exporter, "_reserve", refuse)
    with pytest.raises(exporter.ExportWriteError, match="PermissionError"):
        exporter.export_file(conn, meeting_id, tmp_path)
    assert store.get_export(conn, meeting_id, "file", os.path.normcase(str(tmp_path.resolve()))) is None


def test_a_read_only_earlier_export_gives_a_clear_error_and_stays(conn, tmp_path):
    meeting_id = add_meeting(conn)
    first = exporter.export_file(conn, meeting_id, tmp_path)
    before = first.path.read_bytes()
    os.chmod(first.path, stat.S_IREAD)
    try:
        store.save_note(conn, meeting_id, "changed")
        with pytest.raises(exporter.ExportWriteError, match="PermissionError"):
            exporter.export_file(conn, meeting_id, tmp_path)
        assert first.path.read_bytes() == before
        assert not [p for p in tmp_path.rglob("*.tmp")]
    finally:
        os.chmod(first.path, stat.S_IREAD | stat.S_IWRITE)


def test_a_failed_write_leaves_no_empty_file(conn, tmp_path, monkeypatch):
    meeting_id = add_meeting(conn)

    def fail(target, data):
        raise OSError("disk full")

    monkeypatch.setattr(exporter, "_atomic_write", fail)
    with pytest.raises(exporter.ExportWriteError):
        exporter.export_file(conn, meeting_id, tmp_path)
    assert not list(tmp_path.rglob("*.md"))


def test_exports_are_forgotten_with_their_meeting(conn, tmp_path):
    meeting_id = add_meeting(conn)
    result = exporter.export_file(conn, meeting_id, tmp_path)
    store.delete_meeting(conn, meeting_id)
    assert conn.execute("SELECT COUNT(*) FROM exports").fetchone()[0] == 0
    assert result.path.exists()


# Logseq


def test_logseq_needs_a_folder_that_looks_like_a_graph(tmp_path):
    with pytest.raises(exporter.ExportConfigError, match="Set the Logseq folder"):
        exporter.logseq_graph("  ")
    with pytest.raises(exporter.ExportConfigError, match="does not exist"):
        exporter.logseq_graph(str(tmp_path / "missing"))
    (tmp_path / "plain").mkdir()
    with pytest.raises(exporter.ExportConfigError, match="does not look like a graph"):
        exporter.logseq_graph(str(tmp_path / "plain"))
    (tmp_path / "plain" / "pages").write_text("a file, not a folder")
    assert exporter.logseq_problem(str(tmp_path / "plain")) is not None
    (tmp_path / "plain" / "db.sqlite").write_bytes(b"")
    assert "database graph" in (exporter.logseq_problem(str(tmp_path / "plain")) or "")
    with pytest.raises(exporter.ExportConfigError, match="full path"):
        exporter.logseq_graph("graph")
    for marker in exporter.GRAPH_MARKERS:
        (tmp_path / marker / marker).mkdir(parents=True)
        assert exporter.logseq_graph(str(tmp_path / marker)) == (tmp_path / marker).resolve()
        assert exporter.logseq_problem(str(tmp_path / marker)) is None


def test_logseq_writes_a_page_and_a_new_journal(conn, graph):
    meeting_id = add_meeting(conn, tags=("Team",))
    result = exporter.export_logseq(conn, meeting_id, graph)
    day = local_day(conn, meeting_id)
    assert result.path == (graph / "pages" / f"{result.page}.md").resolve()
    page = result.path.read_text(encoding="utf-8")
    assert page.startswith(f"title:: {result.page}\n\n- ") and "[[Team]]" in page
    assert result.journal == (graph / "journals" / f"{day}.md").resolve()
    assert result.journal.read_text(encoding="utf-8") == f"- [[{result.page}]]\n"
    assert result.journal_added and not result.replaced


def test_journal_gets_one_line_appended_and_keeps_its_content(conn, graph):
    meeting_id = add_meeting(conn)
    journal = graph / "journals" / f"{local_day(conn, meeting_id)}.md"
    journal.parent.mkdir()
    journal.write_bytes(b"- Morning \xc3\xa6\xc3\xb8\xc3\xa5\r\n- No newline at the end")
    result = exporter.export_logseq(conn, meeting_id, graph)
    assert journal.read_bytes() == (
        b"- Morning \xc3\xa6\xc3\xb8\xc3\xa5\r\n- No newline at the end\r\n"
        + f"- [[{result.page}]]\r\n".encode()
    )


def test_journal_with_unix_line_endings_keeps_them(conn, graph):
    meeting_id = add_meeting(conn)
    journal = graph / "journals" / f"{local_day(conn, meeting_id)}.md"
    journal.parent.mkdir()
    journal.write_bytes(b"- Morning\n- Lunch")
    result = exporter.export_logseq(conn, meeting_id, graph)
    assert journal.read_bytes() == b"- Morning\n- Lunch\n" + f"- [[{result.page}]]\n".encode()


def test_re_export_to_logseq_replaces_the_page_and_adds_no_second_journal_line(conn, graph):
    meeting_id = add_meeting(conn)
    first = exporter.export_logseq(conn, meeting_id, graph)
    store.save_note(conn, meeting_id, "second version")
    second = exporter.export_logseq(conn, meeting_id, graph)
    assert second.path == first.path and second.replaced and not second.journal_added
    assert "second version" in second.path.read_text(encoding="utf-8")
    assert second.journal.read_text(encoding="utf-8").count("[[") == 1
    assert len(list((graph / "pages").iterdir())) == 1


def test_a_journal_that_links_the_page_already_is_left_alone(conn, graph):
    meeting_id = add_meeting(conn)
    page = exporter.export_logseq(conn, meeting_id, graph).page
    journal = graph / "journals" / f"{local_day(conn, meeting_id)}.md"
    journal.write_text(f"- my own words about [[{page.upper()}]]\n", encoding="utf-8")
    assert not exporter.export_logseq(conn, meeting_id, graph).journal_added
    assert journal.read_text(encoding="utf-8") == f"- my own words about [[{page.upper()}]]\n"


def test_a_foreign_page_gets_a_numbered_page_and_its_own_journal_link(conn, graph):
    meeting_id = add_meeting(conn)
    name = exporter.export.page_name(exporter.load(conn, meeting_id))
    foreign = graph / "pages" / f"{name}.md"
    foreign.write_text("- someone's page\n", encoding="utf-8")
    result = exporter.export_logseq(conn, meeting_id, graph)
    assert foreign.read_text(encoding="utf-8") == "- someone's page\n"
    assert result.page == f"{name} (2)"
    assert result.path.read_text(encoding="utf-8").startswith(f"title:: {name} (2)\n")
    assert result.journal.read_text(encoding="utf-8") == f"- [[{name} (2)]]\n"


def test_logseq_page_names_cannot_leave_the_pages_folder(conn, graph):
    meeting_id = add_meeting(conn, title="../../logseq/config")
    result = exporter.export_logseq(conn, meeting_id, graph)
    assert result.path.parent == (graph / "pages").resolve()
    assert not (graph / "logseq").exists()


def test_file_and_logseq_exports_are_tracked_apart(conn, graph, tmp_path):
    meeting_id = add_meeting(conn)
    file_export = exporter.export_file(conn, meeting_id, tmp_path / "files")
    page = exporter.export_logseq(conn, meeting_id, graph)
    assert exporter.export_file(conn, meeting_id, tmp_path / "files").path == file_export.path
    assert exporter.export_logseq(conn, meeting_id, graph).path == page.path


# Several meetings


def test_batch_exports_finished_meetings_and_skips_busy_ones(conn, tmp_path):
    ids = [add_meeting(conn, title=f"Meeting {n}") for n in range(3)]
    add_meeting(conn, title="Still going", status="processing")
    exporter.export_file(conn, ids[0], tmp_path)
    found = store.list_meetings(conn)
    result = exporter.export_many(conn, found, "file", tmp_path)
    assert (result.matched, result.created, result.replaced, result.skipped, result.failed) == (4, 2, 1, 1, 0)
    assert result.spaces == {"work": 3}
    assert result.folder == tmp_path.resolve()
    assert len(list(tmp_path.glob("*.md"))) == 3


def test_batch_files_hold_the_summary_and_no_notes(conn, tmp_path):
    meeting_id = add_meeting(conn)
    store.add_other_note(conn, meeting_id, author="Kari", body_markdown="OTHER-NOTE tekst")
    notes_only = store.create_notes_meeting(conn, title="Only notes", space="work", engine="ollama")
    store.save_note(conn, notes_only.id, "My own words")
    exporter.export_many(conn, store.list_meetings(conn), "file", tmp_path)
    texts = {p.name.endswith("Only notes.md"): p.read_text(encoding="utf-8") for p in tmp_path.glob("*.md")}
    assert SECRET_SUMMARY in texts[False]
    for left_out in (SECRET_NOTE, "OTHER-NOTE", SECRET_LINE):
        assert left_out not in texts[False]
    # As for one meeting: without a summary, the notes are all there is.
    assert "My own words" in texts[True]
    exporter.export_many(conn, store.list_meetings(conn), "file", tmp_path, ["summary", "notes"])
    assert any(SECRET_NOTE in p.read_text(encoding="utf-8") for p in tmp_path.glob("*.md"))


def test_batch_counts_each_space_and_leaves_out_a_meeting_deleted_while_it_runs(conn, tmp_path):
    add_meeting(conn, title="Work one")
    personal = add_meeting(conn, title="Personal one")
    store.update_meeting(conn, personal, space="personal")
    gone = add_meeting(conn, title="Gone")
    batch = exporter.Batch(conn, "file", tmp_path)
    for meeting in store.list_meetings(conn):
        if meeting.id == gone:
            store.delete_meeting(conn, gone)
        batch.add(meeting.id)
    result = batch.result()
    assert (result.matched, result.created, result.spaces) == (2, 2, {"work": 1, "personal": 1})


def test_batch_counts_failures_and_goes_on(conn, tmp_path, monkeypatch):
    for n in range(2):
        add_meeting(conn, title=f"Meeting {n}")
    real = exporter._atomic_write

    def fail_first(target, data):
        if "Meeting 0" in target.name:
            raise PermissionError("locked")
        real(target, data)

    monkeypatch.setattr(exporter, "_atomic_write", fail_first)
    result = exporter.export_many(conn, store.list_meetings(conn), "file", tmp_path)
    assert (result.created, result.failed) == (1, 1)
    assert [p.name.endswith("Meeting 1.md") for p in tmp_path.rglob("*.md")] == [True]


def test_batch_goes_on_past_a_name_that_leads_outside_the_folder(conn, tmp_path, monkeypatch):
    for n in range(2):
        add_meeting(conn, title=f"Meeting {n}")
    real = exporter._inside

    def outside(root, path):
        if "Meeting 0" in path.name:
            raise exporter.ExportConfigError("The export would be written outside its folder.")
        return real(root, path)

    monkeypatch.setattr(exporter, "_inside", outside)
    result = exporter.export_many(conn, store.list_meetings(conn), "file", tmp_path)
    assert (result.created, result.failed) == (1, 1)


def test_batch_to_logseq_links_each_day_once(conn, graph):
    add_meeting(conn, title="One")
    add_meeting(conn, title="Two")
    result = exporter.export_many(conn, store.list_meetings(conn), "logseq", graph.resolve())
    assert result.created == 2
    journals = list((graph / "journals").iterdir())
    assert len(journals) == 1 and journals[0].read_text(encoding="utf-8").count("- [[") == 2
    again = exporter.export_many(conn, store.list_meetings(conn), "logseq", graph.resolve())
    assert again.replaced == 2 and journals[0].read_text(encoding="utf-8").count("- [[") == 2


def test_nothing_of_the_meeting_reaches_the_log(conn, graph, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    meeting_id = add_meeting(conn, title="Secret title")
    exporter.export_file(conn, meeting_id, tmp_path / "files")
    exporter.export_logseq(conn, meeting_id, graph)
    exporter.export_many(conn, store.list_meetings(conn), "file", tmp_path / "files")
    assert caplog.records
    for secret in (SECRET_NOTE, SECRET_SUMMARY, SECRET_LINE, "Secret title"):
        assert secret not in caplog.text


# Action items as the list has them (#362)

ITEMS_SUMMARY = (
    "## Summary\nWe went through the launch.\n\n"
    "## Action items\n"
    "- Send the price list - Nora Lind - 2026-03-06\n"
    "- Book the room - Priya Shah - not stated\n"
    "- Order the cake - Nora Lind - not stated\n\n"
    "## Open questions\n- Who tells the supplier?"
)


def add_items_meeting(conn, body=ITEMS_SUMMARY):
    meeting_id = add_meeting(conn)
    store.add_summary(conn, meeting_id, engine="ollama", model="m", template_id=None, body_markdown=body)
    return meeting_id, {i.task: i for i in store.list_action_items(conn, meeting_id=meeting_id)}


def test_untouched_action_items_are_exported_without_not_stated(conn):
    meeting_id, items = add_items_meeting(conn)
    assert len(items) == 3
    assert exporter.load(conn, meeting_id).summary == ITEMS_SUMMARY.replace(" - not stated", "")
    # The summary itself keeps it: the items are read from it.
    assert store.latest_summary(conn, meeting_id).body_markdown == ITEMS_SUMMARY


def test_export_has_the_action_items_as_the_list_has_them(conn):
    meeting_id, items = add_items_meeting(conn)
    store.update_action_item(conn, meeting_id, items["Send the price list"].id, owner="Priya Shah")
    store.update_action_item(conn, meeting_id, items["Book the room"].id, done=True, due_text="2026-03-09")
    store.delete_action_item(conn, meeting_id, items["Order the cake"].id)
    store.add_action_item(conn, meeting_id, task="Call the printer", owner="Jonas Berg")
    assert exporter.load(conn, meeting_id).summary == (
        "## Summary\nWe went through the launch.\n\n"
        "## Action items\n\n"
        "- [ ] Send the price list - Priya Shah - 2026-03-06\n"
        "- [x] Book the room - Priya Shah - 2026-03-09\n"
        "- [ ] Call the printer - Jonas Berg\n\n"
        "## Open questions\n- Who tells the supplier?"
    )


@pytest.mark.parametrize("change", ["tick", "delete", "add"])
def test_one_change_to_the_list_is_enough(conn, change):
    meeting_id, items = add_items_meeting(conn)
    item_id = items["Order the cake"].id
    if change == "tick":
        store.update_action_item(conn, meeting_id, item_id, done=True)
    elif change == "delete":
        store.delete_action_item(conn, meeting_id, item_id)
    else:
        store.add_action_item(conn, meeting_id, task="Call the printer")
    summary = exporter.load(conn, meeting_id).summary
    assert "- [ ] Send the price list - Nora Lind - 2026-03-06\n" in summary
    assert ("- [x] Order the cake - Nora Lind" in summary) == (change == "tick")
    assert ("Order the cake" in summary) == (change != "delete")
    assert ("- [ ] Call the printer\n" in summary) == (change == "add")
    assert summary.count("## Action items") == 1 and "not stated" not in summary


def test_not_stated_stays_out_when_the_list_was_changed_and_what_was_typed_stays(conn):
    # With two parts only, the whole line is the task.
    meeting_id, items = add_items_meeting(
        conn, "## Action items\n- Order paint - not stated\n- Call Ola - not stated"
    )
    order, call = items["Order paint - not stated"], items["Call Ola - not stated"]
    store.update_action_item(conn, meeting_id, order.id, done=True)
    store.update_action_item(conn, meeting_id, call.id, task="Ask: price - not stated")
    assert exporter.load(conn, meeting_id).summary == (
        "## Action items\n\n- [x] Order paint\n- [ ] Ask: price - not stated"
    )


@pytest.mark.parametrize("change, line", [
    ({"owner": "Kari"}, "- [ ] Order paint - Kari"),
    ({"due_text": "2027-01-08"}, "- [ ] Order paint - 2027-01-08"),
])
def test_not_stated_stays_out_when_someone_fills_in_the_rest(conn, change, line):
    meeting_id, items = add_items_meeting(conn, "## Action items\n- Order paint - not stated")
    store.update_action_item(conn, meeting_id, items["Order paint - not stated"].id, **change)
    assert exporter.load(conn, meeting_id).summary == f"## Action items\n\n{line}"


def test_every_item_deleted_leaves_no_action_items_in_the_export(conn):
    meeting_id, items = add_items_meeting(conn)
    for item in items.values():
        store.delete_action_item(conn, meeting_id, item.id)
    assert exporter.load(conn, meeting_id).summary == (
        "## Summary\nWe went through the launch.\n\n## Open questions\n- Who tells the supplier?"
    )


def test_a_section_that_says_more_than_its_items_stays_with_the_list_after_it(conn):
    body = (
        "## Action items\n- Send the price list - Nora Lind - not stated\n"
        "Nobody took the budget, which waits for the new plan.\n\n## Open questions\n- None"
    )
    meeting_id, items = add_items_meeting(conn, body)
    body = body.replace(" - not stated", "")
    assert exporter.load(conn, meeting_id).summary == body
    store.update_action_item(conn, meeting_id, items["Send the price list"].id, done=True)
    assert exporter.load(conn, meeting_id).summary == (
        body + "\n\n## Action items now\n\n- [x] Send the price list - Nora Lind"
    )
    store.delete_action_item(conn, meeting_id, items["Send the price list"].id)
    assert exporter.load(conn, meeting_id).summary == body + "\n\n## Action items now\n\nNone."


def test_the_files_the_print_and_the_copy_all_have_the_list(conn, tmp_path):
    meeting_id, items = add_items_meeting(conn)
    store.update_action_item(conn, meeting_id, items["Send the price list"].id, owner="Priya Shah")
    line = "- [ ] Send the price list - Priya Shah - 2026-03-06"
    assert line in exporter.export_file(conn, meeting_id, tmp_path / "out").path.read_text("utf-8")
    word = exporter.export_word(conn, meeting_id, tmp_path / "out").path
    with zipfile.ZipFile(word) as file:
        assert "☐ Send the price list - Priya Shah - 2026-03-06" in file.read("word/document.xml").decode()
    loaded = exporter.load(conn, meeting_id)
    for render in (export.render_markdown, export.render_llm):
        assert line in render(loaded, ("summary",)) and "Nora Lind - 2026" not in render(loaded, ("summary",))

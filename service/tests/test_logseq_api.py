import io
import logging
import socket

import httpx
import pytest

import logseq_standin
from logseq_standin import TOKEN, LogseqStandIn, contents
from meetingnotes import cli, exporter, logseq_api, store
from meetingnotes.config import Settings
from meetingnotes.core import logseq_blocks as lb
from meetingnotes.db.connection import connect, known_version
from meetingnotes.logseq_api import GraphGuardError, LogseqClient, LogseqConfigError, LogseqError
from test_compare import database_at
from test_exporter import SECRET_LINE, SECRET_NOTE, SECRET_SUMMARY, add_meeting

GRAPH = "Work notes"
TITLE = "Secret title of the meeting"
MEETING_TEXT = (SECRET_NOTE, SECRET_SUMMARY, SECRET_LINE, TITLE)


@pytest.fixture
def logseq():
    with LogseqStandIn(GRAPH) as standin:
        yield standin


@pytest.fixture
def client(logseq):
    with LogseqClient(logseq.url, TOKEN) as c:
        yield c


def app_page(logseq, conn, meeting_id):
    record = store.get_logseq_page(conn, meeting_id, GRAPH)
    page = logseq.pages[record.page_uuid]
    root = next(b for b in page["blocks"] if b["uuid"] == record.root_uuid)
    return record, page, root


# The address


@pytest.mark.parametrize(
    ("url", "endpoint"),
    [
        ("http://127.0.0.1:12315", "http://127.0.0.1:12315/api"),
        ("  http://localhost:4000/ ", "http://localhost:4000/api"),
        ("http://[::1]:12315", "http://[::1]:12315/api"),
        ("http://127.0.0.1", "http://127.0.0.1:80/api"),
    ],
)
def test_an_address_on_this_pc_is_used(url, endpoint):
    assert logseq_api.check_address(url) == endpoint


@pytest.mark.parametrize(
    "url",
    [
        "",
        "https://127.0.0.1:12315",
        "ftp://127.0.0.1:12315",
        "http://example.com:12315",
        "http://127.0.0.2:12315",
        "http://0.0.0.0:12315",
        "http://127.0.0.1.example.com:12315",
        "http://user:pass@127.0.0.1:12315",
        "http://127.0.0.1@example.com",
        "http://example.com#@127.0.0.1",
        "http://127.0.0.1:12315/api/other",
        "http://127.0.0.1:12315?x=1",
        "http://127.0.0.1:99999",
        "http://127.0.0.1:12315\\@example.com",
        "http://127.0.0.1 :12315",
        "http://::1:12315",
        "http://LOCALHOST.:12315",
        "http://[::1",
        "http://[::1]x:12315",
        "http://[::1]@example.com",
    ],
)
def test_any_other_address_is_refused_with_a_sentence(url):
    with pytest.raises(LogseqConfigError, match="must be http:// on this PC"):
        logseq_api.check_address(url)


def test_a_refused_address_sends_nothing(logseq):
    with pytest.raises(LogseqConfigError):
        LogseqClient(logseq.url.replace("127.0.0.1", "localhost.example.com"), TOKEN)
    assert logseq.calls == []


def test_redirects_are_not_followed(logseq, client):
    other = LogseqStandIn(GRAPH)
    with other:
        logseq.overrides["logseq.App.getCurrentGraph"] = (307, b"", {"location": f"{other.url}/api"})
        with pytest.raises(LogseqError, match="redirect"):
            logseq_api.open_graph(client)
    assert other.calls == []


# The token


def test_token_is_stored_trimmed_and_removed(fake_keyring):
    logseq_api.save_token(f"  {TOKEN}\n")
    assert fake_keyring == {("MeetingNotes", "logseq_api_token"): TOKEN}
    assert logseq_api.read_token() == TOKEN
    logseq_api.clear_token()
    logseq_api.clear_token()
    assert logseq_api.read_token() is None


@pytest.mark.parametrize("value", ["", "   ", "two words", "æøå-token", "a\tb", "x" * 1025])
def test_a_value_that_is_not_a_token_is_refused_without_echoing_it(value, fake_keyring):
    with pytest.raises(ValueError) as info:
        logseq_api.save_token(value)
    assert fake_keyring == {}
    assert not value.strip() or value.strip() not in str(info.value)


def test_401_says_what_to_do_and_never_passes_on_the_body(logseq):
    with LogseqClient(logseq.url, "wrong-token") as client:
        with pytest.raises(LogseqConfigError) as info:
            logseq_api.open_graph(client)
    assert "set-token" in str(info.value)
    assert "LEAKED-BODY" not in str(info.value) and "wrong-token" not in str(info.value)


def test_the_token_goes_only_into_the_header(logseq, client):
    logseq_api.open_graph(client)
    assert logseq.auth == [f"Bearer {TOKEN}"]
    assert TOKEN not in repr(client) and TOKEN not in str(logseq.calls)


# The graph guard


def test_the_plain_name_is_used_and_a_database_prefix_is_stripped(logseq, client):
    assert logseq_api.open_graph(client) == GRAPH
    logseq.overrides["logseq.App.getCurrentGraph"] = (200, b'{"name": "logseq_db_Work notes"}', {})
    assert logseq_api.open_graph(client) == GRAPH


@pytest.mark.parametrize("open_graph", ["Other graph", "work notes", "Work notes 2"])
def test_another_open_graph_writes_nothing_and_names_both(conn, logseq, client, open_graph):
    meeting_id = add_meeting(conn, title=TITLE)
    logseq.graphs = [open_graph]
    with pytest.raises(GraphGuardError) as info:
        logseq_api.export_to_graph(conn, meeting_id, client, GRAPH)
    assert f'"{open_graph}" is open' in str(info.value) and f'chosen graph is "{GRAPH}"' in str(info.value)
    assert logseq.writes() == [] and logseq.pages == {}
    assert store.get_logseq_page(conn, meeting_id, GRAPH) is None


def test_no_graph_name_writes_nothing(conn, logseq, client):
    meeting_id = add_meeting(conn)
    logseq.graphs = [None]
    with pytest.raises(GraphGuardError, match="did not say which graph"):
        logseq_api.export_to_graph(conn, meeting_id, client, GRAPH)
    assert logseq.writes() == []


@pytest.mark.parametrize("body", [b"null", b"[]", b'{"name": 5}', b"not json"])
def test_an_unreadable_graph_answer_writes_nothing(conn, logseq, client, body):
    meeting_id = add_meeting(conn)
    logseq.overrides["logseq.App.getCurrentGraph"] = (200, body, {})
    with pytest.raises(LogseqError) as info:
        logseq_api.export_to_graph(conn, meeting_id, client, GRAPH)
    assert "Nothing was written" in str(info.value) or "did not say" in str(info.value)
    assert logseq.writes() == []


def test_a_graph_switch_before_the_first_write_writes_nothing(conn, logseq, client):
    meeting_id = add_meeting(conn)
    logseq.graphs = [GRAPH, "Personal"]
    with pytest.raises(GraphGuardError, match='"Personal" is open'):
        logseq_api.export_to_graph(conn, meeting_id, client, GRAPH)
    assert logseq.writes() == []


def test_a_graph_switch_during_the_writes_is_said_clearly(conn, logseq, client):
    meeting_id = add_meeting(conn)
    logseq.graphs = [GRAPH, GRAPH, "Personal"]
    result = logseq_api.export_to_graph(conn, meeting_id, client, GRAPH)
    assert result.graph_changed and result.graph_after == "Personal"
    assert '"Personal"' in result.warning() and "wrong graph" in result.warning()
    logseq.graphs = [GRAPH, GRAPH, None]
    result = logseq_api.export_to_graph(conn, meeting_id, client, GRAPH)
    assert result.graph_changed and "another graph or none" in result.warning()


def test_the_guard_runs_before_and_after_the_writes(conn, logseq, client):
    meeting_id = add_meeting(conn)
    logseq_api.export_to_graph(conn, meeting_id, client, GRAPH)
    methods = logseq.methods
    graph_calls = [i for i, m in enumerate(methods) if m == "logseq.App.getCurrentGraph"]
    writes = [i for i, m in enumerate(methods) if m in logseq_standin.WRITES]
    assert graph_calls[0] < min(writes) and graph_calls[-1] > max(writes)
    assert graph_calls[-2] < min(writes)


# Writing


def test_the_content_setting_leaves_the_transcript_out(conn, logseq, client):
    meeting_id = add_meeting(conn, title=TITLE)
    logseq_api.export_to_graph(conn, meeting_id, client, GRAPH, None, "summary")
    _, _, root = app_page(logseq, conn, meeting_id)
    texts = contents(root["children"])
    assert not any(SECRET_LINE in t for t in texts) and not any(SECRET_NOTE in t for t in texts)
    assert any(t == "## Summary" for t in texts)


def journal_links(logseq, day="2026-03-02"):
    return contents(logseq.page_named(day)["blocks"])


def test_the_days_journal_gets_one_link_to_the_page(conn, logseq, client):
    meeting_id = add_meeting(conn, title=TITLE)
    first = logseq_api.export_to_graph(conn, meeting_id, client, GRAPH)
    record, _, _ = app_page(logseq, conn, meeting_id)
    assert first.journal == "added" and first.warning() is None
    assert journal_links(logseq) == [f"[[{record.page_name}]]"]
    again = logseq_api.export_to_graph(conn, meeting_id, client, GRAPH)
    assert again.journal == "there" and len(journal_links(logseq)) == 1


def test_a_journal_that_links_the_page_by_its_id_is_left_alone(conn, logseq, client):
    meeting_id = add_meeting(conn, title=TITLE)
    logseq_api.export_to_graph(conn, meeting_id, client, GRAPH)
    record, _, _ = app_page(logseq, conn, meeting_id)
    journal = logseq.page_named("2026-03-02")
    journal["blocks"][:] = []
    logseq.add_block(journal, f"see [[{record.page_uuid}]]")
    assert logseq_api.export_to_graph(conn, meeting_id, client, GRAPH).journal == "there"
    assert len(journal["blocks"]) == 1


def test_a_logseq_without_journal_support_still_exports_and_says_so(conn, logseq, client):
    meeting_id = add_meeting(conn, title=TITLE)
    logseq.overrides["logseq.Editor.createJournalPage"] = (404, b'{"error": "MethodNotExist"}', {})
    result = logseq_api.export_to_graph(conn, meeting_id, client, GRAPH)
    assert result.journal == "failed" and "journal" in result.warning()
    assert len(logseq.meeting_pages()) == 1 and result.plan.action == "create"


def test_the_first_export_creates_a_page_with_the_apps_root_block(conn, logseq, client):
    meeting_id = add_meeting(conn, title=TITLE)
    result = logseq_api.export_to_graph(conn, meeting_id, client, GRAPH)
    record, page, root = app_page(logseq, conn, meeting_id)
    meeting = exporter.load(conn, meeting_id)
    assert page["originalName"] == lb.page_title(meeting) == record.page_name
    assert [b["content"] for b in page["blocks"]] == [lb.ROOT_CONTENT]
    tree = lb.page_blocks(meeting)
    assert result.plan == lb.Plan("create", record.page_name, lb.count_blocks(tree))
    assert len(contents(root["children"])) == lb.count_blocks(tree) and not result.graph_changed
    texts = contents(root["children"])
    assert any(SECRET_NOTE in t for t in texts) and any(SECRET_LINE in t for t in texts)
    assert not any(t.startswith("Tags:") for t in texts)
    create = next(args for m, args in logseq.calls if m == "logseq.Editor.createPage")
    assert create[2] == {"redirect": False, "createFirstBlock": False}


def test_re_export_replaces_only_the_root_blocks_children(conn, logseq, client):
    meeting_id = add_meeting(conn, title=TITLE)
    logseq_api.export_to_graph(conn, meeting_id, client, GRAPH)
    record, page, root = app_page(logseq, conn, meeting_id)
    mine = logseq.add_block(page, "my own thoughts")
    before = len(contents(root["children"]))
    store.save_note(conn, meeting_id, "NEW NOTE")

    result = logseq_api.export_to_graph(conn, meeting_id, client, GRAPH)
    again, page, root = app_page(logseq, conn, meeting_id)
    assert (again.page_uuid, again.root_uuid) == (record.page_uuid, record.root_uuid)
    assert result.plan.action == "replace" and result.plan.replaced == before
    assert [b["uuid"] for b in page["blocks"]] == [record.root_uuid, mine["uuid"]]
    assert mine["content"] == "my own thoughts"
    texts = contents(root["children"])
    assert any("NEW NOTE" in t for t in texts) and not any(SECRET_NOTE in t for t in texts)
    assert len(texts) == result.plan.blocks
    assert logseq.methods.count("logseq.Editor.createPage") == 1


def test_a_page_deleted_in_logseq_is_created_again(conn, logseq, client):
    meeting_id = add_meeting(conn)
    logseq_api.export_to_graph(conn, meeting_id, client, GRAPH)
    first = store.get_logseq_page(conn, meeting_id, GRAPH)
    logseq.pages.clear()
    result = logseq_api.export_to_graph(conn, meeting_id, client, GRAPH)
    second = store.get_logseq_page(conn, meeting_id, GRAPH)
    assert result.plan.action == "create" and second.page_uuid != first.page_uuid
    assert second.page_name == first.page_name and second.page_uuid in logseq.pages


def test_a_deleted_root_block_is_added_again_and_other_blocks_stay(conn, logseq, client):
    meeting_id = add_meeting(conn)
    logseq_api.export_to_graph(conn, meeting_id, client, GRAPH)
    record, page, root = app_page(logseq, conn, meeting_id)
    page["blocks"].remove(root)
    mine = logseq.add_block(page, "kept")
    result = logseq_api.export_to_graph(conn, meeting_id, client, GRAPH)
    again, page, _ = app_page(logseq, conn, meeting_id)
    assert result.plan.action == "restore" and again.page_uuid == record.page_uuid
    assert again.root_uuid != record.root_uuid and mine in page["blocks"]


def test_a_page_the_app_did_not_make_gets_a_numbered_name(conn, logseq, client):
    meeting_id = add_meeting(conn)
    name = lb.page_title(exporter.load(conn, meeting_id))
    theirs = logseq.add_page(name)
    logseq.add_block(theirs, "their page")
    result = logseq_api.export_to_graph(conn, meeting_id, client, GRAPH)
    assert result.plan.page == f"{name} (2)"
    assert [b["content"] for b in theirs["blocks"]] == ["their page"]


def test_a_busy_or_missing_meeting_sends_nothing(conn, logseq, client):
    meeting_id = add_meeting(conn, status="processing")
    with pytest.raises(exporter.ExportBusyError):
        logseq_api.export_to_graph(conn, meeting_id, client, GRAPH)
    with pytest.raises(KeyError):
        logseq_api.plan_export(conn, 999, client, GRAPH)
    assert logseq.calls == []


@pytest.mark.parametrize(
    ("method", "body"),
    [
        ("logseq.Editor.createPage", b"null"),
        ("logseq.Editor.createPage", b'{"name": "x"}'),
        ("logseq.Editor.appendBlockInPage", b'{"uuid": "not-a-uuid"}'),
        ("logseq.Editor.getPage", b"[1, 2]"),
        ("logseq.Editor.insertBatchBlock", b"{oops"),
    ],
)
def test_malformed_answers_stop_with_our_own_sentence(conn, logseq, client, method, body):
    meeting_id = add_meeting(conn)
    logseq.overrides[method] = (200, body, {})
    with pytest.raises(LogseqError) as info:
        logseq_api.export_to_graph(conn, meeting_id, client, GRAPH)
    assert "oops" not in str(info.value) and "not-a-uuid" not in str(info.value)


def test_a_malformed_block_tree_stops_before_writing(conn, logseq, client):
    meeting_id = add_meeting(conn)
    logseq_api.export_to_graph(conn, meeting_id, client, GRAPH)
    logseq.calls.clear()
    logseq.overrides["logseq.Editor.getPageBlocksTree"] = (200, b'{"uuid": 1}', {})
    with pytest.raises(LogseqError, match="could not be read"):
        logseq_api.export_to_graph(conn, meeting_id, client, GRAPH)
    assert logseq.writes() == []


def test_an_error_answer_or_status_is_not_passed_on(conn, logseq, client):
    meeting_id = add_meeting(conn)
    logseq.overrides["logseq.Editor.getPage"] = (200, b'{"error": "LEAKED-BODY"}', {})
    with pytest.raises(LogseqError) as info:
        logseq_api.export_to_graph(conn, meeting_id, client, GRAPH)
    assert "LEAKED-BODY" not in str(info.value)
    logseq.overrides["logseq.Editor.getPage"] = (500, b"LEAKED-BODY", {})
    with pytest.raises(LogseqError, match="HTTP 500") as info:
        logseq_api.export_to_graph(conn, meeting_id, client, GRAPH)
    assert "LEAKED-BODY" not in str(info.value)


def test_a_server_that_is_not_running_says_how_to_start_it():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))  # kept until the end, so nothing else can answer there
        port = s.getsockname()[1]
        with LogseqClient(f"http://127.0.0.1:{port}", TOKEN) as client:
            with pytest.raises(LogseqError, match="Start Logseq and turn on its API server") as info:
                logseq_api.open_graph(client)
    assert TOKEN not in str(info.value)


def test_a_timeout_and_an_oversized_answer_are_our_own_sentences():
    def slow(request):
        raise httpx.ReadTimeout("timed out", request=request)

    with LogseqClient("http://127.0.0.1:5", TOKEN, httpx.MockTransport(slow)) as client:
        with pytest.raises(LogseqError, match="did not answer in time"):
            client.call("logseq.App.getCurrentGraph")
    too_much = b" " * (logseq_api.MAX_RESPONSE_BYTES + 1)
    big = httpx.MockTransport(lambda r: httpx.Response(200, content=too_much))
    with LogseqClient("http://127.0.0.1:5", TOKEN, big) as client:
        with pytest.raises(LogseqError, match="too large"):
            client.call("logseq.App.getCurrentGraph")


# The command line


def run(deps, *argv, stdin=""):
    out = io.StringIO()
    code = cli.main(list(argv), deps=deps, stdin=io.StringIO(stdin), out=out)
    return code, out.getvalue()


@pytest.fixture
def ready(deps, logseq):
    deps.settings.logseq_api_url = logseq.url
    deps.settings.logseq_db_graph = GRAPH
    logseq_api.save_token(TOKEN)
    return deps


def cli_meeting(deps):
    conn = deps.connect()
    try:
        return add_meeting(conn, title=TITLE)
    finally:
        conn.close()


def test_cli_set_token_reads_stdin_and_never_prints_it(deps, fake_keyring, capsys, caplog):
    with caplog.at_level(logging.DEBUG):
        code, out = run(deps, "logseq", "set-token", stdin=TOKEN + "\n")
        cleared, out_cleared = run(deps, "logseq", "clear-token")
    assert code == 0 and cleared == 0 and "saved" in out and "removed" in out_cleared
    assert TOKEN not in out + out_cleared + capsys.readouterr().err + caplog.text
    assert fake_keyring == {}
    code, _ = run(deps, "logseq", "set-token", TOKEN)
    assert code != 0 and fake_keyring == {}


def test_cli_set_graph_saves_the_name_without_the_prefix(deps):
    code, out = run(deps, "logseq", "set-graph", "logseq_db_Work notes")
    assert code == 0 and '"Work notes"' in out
    assert Settings.load(deps.data_dir).logseq_db_graph == "Work notes"
    assert run(deps, "logseq", "set-graph", "  ")[0] == 2


def test_cli_status_is_read_only_and_says_yes_or_no(ready, logseq, capsys, caplog):
    with caplog.at_level(logging.DEBUG):
        code, out = run(ready, "logseq", "status")
    assert code == 0 and "Token stored:  yes" in out and "Server:        answers" in out
    assert f"Open graph:    {GRAPH}" in out and f"Chosen graph:  {GRAPH}" in out
    assert logseq.methods == ["logseq.App.getCurrentGraph"]
    logseq_api.clear_token()
    code, out = run(ready, "logseq", "status")
    assert code == 1 and "Token stored:  no" in out and "set-token" in out
    assert TOKEN not in out + capsys.readouterr().err + caplog.text


def test_cli_status_when_the_server_is_down(deps):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))  # kept until the end, so nothing else can answer there
        port = s.getsockname()[1]
        deps.settings.logseq_api_url = f"http://127.0.0.1:{port}"
        code, out = run(deps, "logseq", "status")
    assert code == 1 and "does not answer" in out and "Chosen graph:  none" in out


def test_cli_status_refuses_an_address_off_this_pc(deps):
    deps.settings.logseq_api_url = "http://example.com:12315"
    code, out = run(deps, "logseq", "status")
    assert code == 1 and "not asked" in out


def test_cli_dry_run_makes_only_reading_calls_and_prints_no_meeting_text(ready, logseq, capsys, caplog):
    meeting_id = cli_meeting(ready)
    with caplog.at_level(logging.DEBUG):
        code, out = run(ready, "export", str(meeting_id), "--to", "logseq-db", "--dry-run")
    conn = ready.connect()
    try:
        title = lb.page_title(exporter.load(conn, meeting_id))
    finally:
        conn.close()
    assert code == 0 and "would create the page (title" in out and f"{len(title)} characters" in out
    assert "Nothing was written" in out and logseq.writes() == [] and logseq.pages == {}
    assert set(logseq.methods) == {"logseq.App.getCurrentGraph", "logseq.Editor.getPage"}
    printed = out + capsys.readouterr().err + caplog.text
    for text in (*MEETING_TEXT, TOKEN):
        assert text not in printed

    code, out = run(ready, "export", str(meeting_id), "--to", "logseq-db", "--dry-run", "--show-title")
    assert code == 0 and f'"{title}"' in out and logseq.writes() == []


def test_cli_export_then_dry_run_says_replace(ready, logseq, capsys, caplog):
    meeting_id = cli_meeting(ready)
    with caplog.at_level(logging.DEBUG):
        code, out = run(ready, "export", str(meeting_id), "--to", "logseq-db")
        assert code == 0 and f'Exported to the graph "{GRAPH}": create the page' in out
        logseq.calls.clear()
        code, out = run(ready, "export", str(meeting_id), "--to", "logseq-db", "--dry-run")
    assert code == 0 and "would replace" in out and logseq.writes() == []
    printed = out + capsys.readouterr().err + caplog.text
    for text in (*MEETING_TEXT, TOKEN, "LEAKED-BODY"):
        assert text not in printed


def test_cli_errors_name_no_token_and_no_body(ready, logseq, capsys, caplog):
    meeting_id = cli_meeting(ready)
    logseq.token = "another-token"
    with caplog.at_level(logging.DEBUG):
        code, out = run(ready, "export", str(meeting_id), "--to", "logseq-db")
        logseq.token = TOKEN
        logseq.graphs = ["Personal"]
        wrong, out_wrong = run(ready, "export", str(meeting_id), "--to", "logseq-db")
    err = capsys.readouterr().err
    assert code == 1 and wrong == 1 and "refused" in err and '"Personal" is open' in err
    assert logseq.writes() == []
    for text in (*MEETING_TEXT, TOKEN, "LEAKED-BODY"):
        assert text not in out + out_wrong + err + caplog.text


def test_cli_graph_switch_during_the_export_fails_with_the_warning(ready, logseq, capsys):
    meeting_id = cli_meeting(ready)
    logseq.graphs = [GRAPH, GRAPH, "Personal"]
    code, _ = run(ready, "export", str(meeting_id), "--to", "logseq-db")
    assert code == 1 and "changed during the export" in capsys.readouterr().err


def test_cli_a_failed_journal_link_warns_but_succeeds(ready, logseq, capsys):
    meeting_id = cli_meeting(ready)
    logseq.overrides["logseq.Editor.createJournalPage"] = (404, b'{"error": "MethodNotExist"}', {})
    code, _ = run(ready, "export", str(meeting_id), "--to", "logseq-db")
    assert code == 0 and "journal could not be added" in capsys.readouterr().err


def test_cli_needs_a_token_and_a_chosen_graph(deps, logseq, capsys):
    deps.settings.logseq_api_url = logseq.url
    meeting_id = cli_meeting(deps)
    code, _ = run(deps, "export", str(meeting_id), "--to", "logseq-db", "--dry-run")
    assert code == 1 and "set-graph" in capsys.readouterr().err
    deps.settings.logseq_db_graph = GRAPH
    code, _ = run(deps, "export", str(meeting_id), "--to", "logseq-db", "--dry-run")
    assert code == 1 and "set-token" in capsys.readouterr().err
    assert logseq.calls == []


def test_cli_dry_run_flags_need_logseq_db(deps, capsys):
    meeting_id = cli_meeting(deps)
    code, out = run(deps, "export", str(meeting_id), "--dry-run")
    assert code == 2 and out == "" and "--to logseq-db" in capsys.readouterr().err


# Migration 14


def test_migration_14_keeps_a_version_13_database_and_adds_logseq_pages(tmp_path, monkeypatch):
    path = tmp_path / "old.db"
    old = database_at(path, monkeypatch, 13)
    old.executescript(
        """
        INSERT INTO meetings (id, title, started_at, space, status, engine, recorded)
          VALUES (1, 'Old', '2026-03-02T09:00:00Z', 'work', 'done', 'claude', 0);
        INSERT INTO exports (meeting_id, target, folder, rel_path, sha256, exported_at)
          VALUES (1, 'logseq', 'g', 'pages/a.md', 'abc', 'x');
        """
    )
    old.close()
    conn = connect(path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == known_version()
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert store.get_export(conn, 1, "logseq", "g").rel_path == "pages/a.md"
    assert store.get_logseq_page(conn, 1, "Work") is None
    store.save_logseq_page(conn, 1, "Work", "page-1", "2026-03-02 Old", "root-1")
    store.save_logseq_page(conn, 1, "Work", "page-2", "2026-03-02 Old", "root-2")
    store.save_logseq_page(conn, 1, "work", "page-3", "2026-03-02 Old", "root-3")
    record = store.get_logseq_page(conn, 1, "Work")
    assert (record.page_uuid, record.root_uuid) == ("page-2", "root-2")
    assert store.get_logseq_page(conn, 1, "work").page_uuid == "page-3"
    store.delete_meeting(conn, 1)
    assert conn.execute("SELECT COUNT(*) FROM logseq_pages").fetchone()[0] == 0


# Review fixes


@pytest.mark.parametrize("url", ["http://127.0.0.1:0", "http://localhost:65536", "http://[::1]:0"])
def test_a_port_outside_1_to_65535_is_refused(url):
    with pytest.raises(LogseqConfigError):
        logseq_api.check_address(url)


@pytest.mark.parametrize("answer", [b"null", b"[]", b'{"ok": true}', b'[{"uuid": "x"}]'])
def test_old_blocks_stay_unless_the_insert_is_confirmed(conn, logseq, client, answer):
    meeting_id = add_meeting(conn)
    logseq_api.export_to_graph(conn, meeting_id, client, GRAPH)
    _, _, root = app_page(logseq, conn, meeting_id)
    before = [b["uuid"] for b in root["children"]]
    logseq.overrides["logseq.Editor.insertBatchBlock"] = (200, answer, {})
    with pytest.raises(LogseqError, match="old ones were kept"):
        logseq_api.export_to_graph(conn, meeting_id, client, GRAPH)
    assert "logseq.Editor.removeBlock" not in logseq.methods
    assert [b["uuid"] for b in app_page(logseq, conn, meeting_id)[2]["children"]] == before


def test_a_page_found_only_by_its_stored_name_is_ours_when_the_uuid_matches(conn, logseq, client):
    meeting_id = add_meeting(conn)
    logseq_api.export_to_graph(conn, meeting_id, client, GRAPH)
    logseq.uuid_lookup = "none"
    result = logseq_api.export_to_graph(conn, meeting_id, client, GRAPH)
    assert result.plan.action == "replace" and len(logseq.meeting_pages()) == 1


def test_a_page_with_another_uuid_is_never_taken_for_ours(conn, logseq, client):
    meeting_id = add_meeting(conn)
    logseq_api.export_to_graph(conn, meeting_id, client, GRAPH)
    record, page, _ = app_page(logseq, conn, meeting_id)
    logseq.uuid_lookup = "other"
    # The uuid lookup answers with another page: not used, the stored name finds ours.
    result = logseq_api.export_to_graph(conn, meeting_id, client, GRAPH)
    other = logseq.page_named("someone else's page")
    assert result.plan.action == "replace" and other is not None and other["blocks"] == []
    # The stored name now belongs to a page with another uuid, too.
    del logseq.pages[record.page_uuid]
    theirs = logseq.add_page(record.page_name)
    result = logseq_api.export_to_graph(conn, meeting_id, client, GRAPH)
    assert result.plan.action == "create" and result.plan.page == f"{record.page_name} (2)"
    assert theirs["blocks"] == []


def test_a_failed_page_lookup_writes_nothing(conn, logseq, client):
    meeting_id = add_meeting(conn)
    logseq_api.export_to_graph(conn, meeting_id, client, GRAPH)
    logseq.calls.clear()
    logseq.overrides["logseq.Editor.getPage"] = (500, b"", {})
    with pytest.raises(LogseqError, match="HTTP 500"):
        logseq_api.export_to_graph(conn, meeting_id, client, GRAPH)
    assert logseq.writes() == []


def test_a_failed_root_block_keeps_the_page_for_the_next_export(conn, logseq, client):
    meeting_id = add_meeting(conn)
    logseq.overrides["logseq.Editor.appendBlockInPage"] = (200, b"null", {})
    with pytest.raises(LogseqError, match="did not add the app's block"):
        logseq_api.export_to_graph(conn, meeting_id, client, GRAPH)
    record = store.get_logseq_page(conn, meeting_id, GRAPH)
    assert record.page_uuid in logseq.pages and record.root_uuid is None
    del logseq.overrides["logseq.Editor.appendBlockInPage"]
    result = logseq_api.export_to_graph(conn, meeting_id, client, GRAPH)
    assert result.plan.action == "restore" and len(logseq.meeting_pages()) == 1
    assert store.get_logseq_page(conn, meeting_id, GRAPH).root_uuid is not None


def test_the_open_graph_name_is_cleaned_before_it_is_shown(conn, logseq, client):
    meeting_id = add_meeting(conn)
    logseq.graphs = ["Evil\u202egraph\x1b[31m" + "x" * 500]
    with pytest.raises(GraphGuardError) as info:
        logseq_api.export_to_graph(conn, meeting_id, client, GRAPH)
    message = str(info.value)
    assert "\u202e" not in message and "\x1b" not in message and "Evilgraph[31m" in message
    assert len(message) < 600 and logseq.writes() == []


@pytest.mark.parametrize(
    ("answer", "is_db"),
    [
        (b'{"name": "logseq_db_Work notes", "path": "/p"}', True),
        (b'{"name": "Work notes", "url": "logseq_db_Work notes"}', True),
        (b'{"name": "Work notes", "path": "/p"}', False),
        (b'{"path": "/p"}', None),
    ],
)
def test_whether_it_is_a_database_graph_is_recorded(logseq, client, answer, is_db):
    logseq.overrides["logseq.App.getCurrentGraph"] = (200, answer, {})
    assert logseq_api.current_graph(client).is_db is is_db


def test_cli_dry_run_and_status_say_database_graph_and_show_only_key_names(ready, logseq, capsys):
    meeting_id = cli_meeting(ready)
    logseq.overrides["logseq.App.getCurrentGraph"] = (
        200, b'{"name": "logseq_db_Work notes", "path": "/secret/folder", "url": "logseq_db_Work notes"}', {}
    )
    code, out = run(ready, "export", str(meeting_id), "--to", "logseq-db", "--dry-run", "--debug-shape")
    assert code == 0 and "Database graph: yes" in out and "Answer keys:   name, path, url" in out
    code, status_out = run(ready, "logseq", "status", "--debug-shape")
    assert code == 0 and "Database graph: yes" in status_out and "name, path, url" in status_out
    assert "/secret/folder" not in out + status_out
    code, _ = run(ready, "export", str(meeting_id), "--to", "logseq-db", "--debug-shape")
    assert code == 2 and "--debug-shape" in capsys.readouterr().err
    logseq.overrides["logseq.App.getCurrentGraph"] = (200, b'{"name": "Work notes"}', {})
    code, out = run(ready, "logseq", "status")
    assert "Database graph: no" in out and "Answer keys" not in out


def test_cli_a_bad_graph_name_in_the_settings_file_is_refused(ready, logseq, capsys):
    meeting_id = cli_meeting(ready)
    ready.settings.logseq_db_graph = "Work\nnotes"
    code, _ = run(ready, "export", str(meeting_id), "--to", "logseq-db", "--dry-run")
    assert code == 1 and "not valid" in capsys.readouterr().err and logseq.calls == []
    code, out = run(ready, "logseq", "status")
    assert code == 1 and "Chosen graph:  The chosen graph name in the settings file is not valid" in out


# Content the real Logseq refuses


def test_the_standin_refuses_what_the_real_logseq_refuses(logseq, client):
    page = logseq.add_page("p")
    root = logseq.add_block(page, "root")
    for content in ("#tag", "issue #95", "a#b"):
        with pytest.raises(LogseqError, match="HTTP 500"):
            client.call(
                "logseq.Editor.insertBatchBlock", root["uuid"], [{"content": content}], {"sibling": False}
            )
    assert root["children"] == []


def test_tags_links_and_code_in_meeting_text_are_exported(conn, logseq, client):
    meeting_id = add_meeting(conn)
    store.save_note(conn, meeting_id, "issue #95 and #tag, a#b, C# and # tag\n- #[[a b]]\n```\n#x\n```")
    logseq_api.export_to_graph(conn, meeting_id, client, GRAPH)
    texts = contents(app_page(logseq, conn, meeting_id)[2]["children"])
    assert any(t.startswith(r"issue \#95 and \#tag, a\#b, C# and # tag") for t in texts)
    assert "`#x`" in texts and not any("[[" in t for t in texts)


def test_a_refused_block_keeps_the_old_blocks_and_says_so(conn, logseq, client, monkeypatch):
    meeting_id = add_meeting(conn)
    logseq_api.export_to_graph(conn, meeting_id, client, GRAPH)
    before = [b["uuid"] for b in app_page(logseq, conn, meeting_id)[2]["children"]]
    monkeypatch.setattr(lb, "no_refs", lambda text: text)
    store.save_note(conn, meeting_id, "#tag")
    with pytest.raises(LogseqError) as info:
        logseq_api.export_to_graph(conn, meeting_id, client, GRAPH)
    assert "rejected the meeting's content" in str(info.value) and "old blocks are kept" in str(info.value)
    assert "invalid data" not in str(info.value)
    assert "logseq.Editor.removeBlock" not in logseq.methods
    assert [b["uuid"] for b in app_page(logseq, conn, meeting_id)[2]["children"]] == before

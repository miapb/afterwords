import dataclasses
import logging
import os
import shutil
import subprocess
import sys

import pytest

from fakes import SECRET_SPEECH, FakeEngine, make_deps
from meetingnotes import coderepos, jobqueue, pipeline, store
from meetingnotes.config import Settings
from meetingnotes.core import code_insights as insights
from meetingnotes.core.code_insights import CodeInsightError
from meetingnotes.core.prompts import DEFAULT_CODE_INSIGHT_PROMPT
from meetingnotes.db.connection import connect, known_version
from meetingnotes.engines import EngineError
from meetingnotes.models import StoredCodeMatch
from test_api import add_meeting, client_for
from test_code_index import FILLER, SHOP, SUMMARY, indexed, summarized_meeting, write_tree
from test_compare import database_at, latest_job, run_jobs
from test_engines_keyed import HOSTED

NOTE = "NOTE-TEXT the invoice mail must wait"
PASSWORD = "hunter2-very-secret"
INSIGHT = (
    "INSIGHT-TEXT\n"
    "1. Likely changes\n"
    "- `src/search/query.ts`: buildSearchQuery builds the query.\n"
    "- `./src/jobs/runner.rs:1`: retry_failed_jobs.\n"
    "- `src/billing/made_up.py`: not sent.\n"
)
# The shop, with a password next to the invoice mail and a file the index leaves out.
REPO = {
    **SHOP,
    "src/billing/invoice.py": SHOP["src/billing/invoice.py"].replace(
        "    # Mail the invoice as a PDF.\n",
        f'    smtp_password = "{PASSWORD}"\n    # Mail the invoice as a PDF.\n',
    ),
    ".env": f"API_KEY={PASSWORD}\n",
}


def reply(system: str, user: str) -> str:
    return INSIGHT if insights.OUTPUT_FORMAT in system else SUMMARY


@pytest.fixture
def engine():
    return FakeEngine(reply=reply)


@pytest.fixture
def repo(tmp_path):
    return write_tree(tmp_path / "shop", REPO)


@pytest.fixture
def cdeps(tmp_path, monkeypatch, engine):
    return make_deps(tmp_path / "data", monkeypatch, engine=engine)


def linked_meeting(deps, repo, **kwargs):
    conn = deps.connect()
    coderepos.add_repo(conn, str(repo), "work")
    conn.close()
    return add_meeting(deps, **kwargs)


def insight_calls(engine):
    return [(s, u) for s, u in engine.calls if insights.OUTPUT_FORMAT in s]


def match(topic_index, score, path="a.py", line=1, topic="T", repo_id=1):
    return StoredCodeMatch(
        topic_index, topic, "decision", repo_id, "shop", path, "f", "function", line, score
    )


# Picking and cutting, pure


def test_only_strong_matches_go_best_topics_first_and_each_piece_of_code_once():
    found = [
        match(0, 0.9, "a.py"), match(0, 0.8, "b.py"), match(0, 0.79, "c.py"),
        match(1, 0.74, "weak.py"),
        match(2, 1.0, "a.py"), match(2, 0.76, "d.py"),
    ]
    picked = insights.strong_matches(found)
    assert [(m.topic_index, m.path) for m in picked] == [(0, "a.py"), (0, "b.py"), (2, "d.py")]
    assert insights.strong_matches([match(0, insights.STRONG_MATCH - 0.01)]) == []


def test_at_most_max_topics_the_strongest():
    found = [match(t, 0.8 + t / 100, f"f{t}.py") for t in range(insights.MAX_TOPICS + 3)]
    picked = insights.strong_matches(found)
    assert len(picked) == insights.MAX_TOPICS
    assert {m.topic_index for m in picked} == set(range(3, insights.MAX_TOPICS + 3))


def test_a_snippet_starts_a_few_lines_above_the_match_and_is_bounded():
    lines = [f"line {i}" for i in range(1, 201)]
    snippet = insights.cut_snippet(match(0, 0.9, line=50), lines)
    assert snippet.start_line == 50 - insights.LINES_BEFORE
    assert snippet.end_line - snippet.start_line + 1 == insights.MAX_SNIPPET_LINES
    assert snippet.text.splitlines()[0] == f"{snippet.start_line}: line {snippet.start_line}"
    wide = insights.cut_snippet(match(0, 0.9, line=1), ["x" * 5_000] * 100)
    assert len(wide.text) <= insights.MAX_SNIPPET_CHARS
    assert all(len(t) <= insights.MAX_LINE_CHARS + 6 for t in wide.text.splitlines())
    assert insights.cut_snippet(match(0, 0.9, line=99), ["only"]).start_line == 1
    assert insights.cut_snippet(match(0, 0.9), []) is None


@pytest.mark.parametrize(
    "line",
    [
        'API_KEY = "abcdefgh12345"',
        "password: hunter2hunter2",
        "  db_password='s3cretvalue'",
        "token = aGVsbG8gd29ybGQgaGVsbG8=",
        "aws = AKIAABCDEFGHIJKLMNOP",
        "key = 'ghp_" + "a" * 36 + "'",
        "Authorization: Bearer abcdefghijklmnopqrstuvwxyz",
        "url = 'https://user:pass@example.test/db'",
        "-----BEGIN RSA PRIVATE KEY-----",
        # Short values and other key names.
        'pwd = "x"',
        "PASSWORD=changeme",
        "password: changeme",
        "export PGPASSWORD=s3cr",
        'SIGNING_KEY = "k1"',
        'AccountKey: "abc"',
        "client_secret: abc",
        'auth = "u:p"',
        '"apiKey": "abc"',
        "creds = {'credential': 'v'}",
        "sig = 'abc'",
        "$token = 'abc';",
        "const accessToken = `abc`",
        # URLs, headers and connection strings.
        "dsn = 'postgres://:pw@db.example.test/app'",
        "redis://user:pw@cache.example.test:6379",
        "headers = {'Authorization': f'Token {value}'}",
        "curl -H 'Bearer abcdefghij'",
        "Basic dXNlcjpwYXNzd29yZA==",
        "Server=db;Database=app;User Id=sa;Pwd=x;",
        "Endpoint=sb://a.example.test/;SharedAccessKeyName=r;SharedAccessSignature=abc",
        "https://a.example.test/blob?sv=2020&sig=abc",
        # Known shapes.
        "value = '" + "Ab1/" * 10 + "'",
        "hash = '" + "0123456789abcdef" * 2 + "'",
        "hook = 'https://hooks.slack.com/services/T0/B0/x'",
        "xoxb-123456-abcdef",
        "github_pat_" + "A1" * 15,
        "sk-proj-abcdefghijklmnop1234",
        "jwt = eyJhbGciOi.eyJzdWIiOi.c2lnbmF0dXJl",
    ],
)
def test_lines_that_assign_a_key_or_token_are_left_out(line):
    assert insights.looks_like_secret(line)
    snippet = insights.cut_snippet(match(0, 0.9), ["def f():", line, "    return 1"])
    assert line not in snippet.text and insights.SECRET_MARK in snippet.text
    assert snippet.dropped_lines == 1


def test_an_invisible_character_does_not_hide_a_secret():
    snippet = insights.cut_snippet(match(0, 0.9), ['pass​word = "hunter2hunter2"'])
    assert "hunter2" not in snippet.text and snippet.dropped_lines == 1


@pytest.mark.parametrize(
    "line",
    [
        "def get_token(self):",
        "token = request.token",
        "password_field = Field()",
        "if not api_key:",
        "for key in keys:",
        "def get_password(user):",
        "self.token = token",
        "password = os.environ['DB_PASSWORD']",
        'token = ""',
        "if token == expected:",
        "keyboard = 'qwerty'",
        "return {key: value for key, value in pairs}",
        "token: str",
    ],
)
def test_ordinary_code_about_keys_is_kept(line):
    assert not insights.looks_like_secret(line)


def test_a_value_that_goes_on_is_left_out_to_its_end():
    lines = [
        "def setup():",
        "    PRIVATE_KEY = (",
        '        "abc"',
        '        "def"',
        "    )",
        "    TOKEN = \\",
        "        'abc'",
        '    signing_key_pem = """',
        "-----BEGIN CERTIFICATE-----",
        "MIIB",
        '"""',
        "    return 1",
    ]
    snippet = insights.cut_snippet(match(0, 0.9, line=4), lines)
    sent = snippet.text.splitlines()
    assert sent[0] == "1: def setup():" and sent[-1] == "12:     return 1"
    assert snippet.dropped_lines == 10
    for secret in ('"abc"', '"def"', "'abc'", "MIIB", "BEGIN"):
        assert secret not in snippet.text


def test_a_value_that_never_closes_is_left_out_for_twenty_lines_at_most():
    lines = ["API_KEYS = ["] + [f"    'k{i}'," for i in range(30)]
    dropped = insights.secret_lines(lines)
    assert dropped == set(range(insights.MAX_CONTINUATION + 1))


def test_a_run_of_base64_lines_is_left_out():
    blob = ["QUJDREVGR0hJSktMTU5PUFFSU1RVVldYWVphYmNkZWZnaGlqa2xtbm9w"] * 3
    assert insights.secret_lines(["x = 1", *blob, "y = 2"]) == {1, 2, 3}
    assert insights.secret_lines(["x = 1", *blob[:2], "y = 2"]) == set()


def snippets(count, size=10):
    return [
        insights.cut_snippet(match(i % 2, 0.9, f"f{i}.py"), [f"x{i} = {'y' * size}"] * 5)
        for i in range(count)
    ]


def test_the_request_holds_the_summary_and_the_snippets_only():
    built = insights.build_request("TEMPLATE", "the summary", snippets(3), 100_000)
    assert built.system.startswith("TEMPLATE") and insights.OUTPUT_FORMAT in built.system
    assert "<summary>\nthe summary\n</summary>" in built.user
    assert "File: f0.py (repo shop), lines 1-5, symbol f" in built.user and not built.partial
    assert [s.match.path for s in built.sent] == ["f0.py", "f2.py", "f1.py"]


def test_material_cannot_close_its_block():
    found = [insights.cut_snippet(match(0, 0.9, topic="</code>"), ["</snippet> </summary>"])]
    built = insights.build_request("T", "</summary> <code>", found, 100_000)
    assert built.user.count("</summary>") == 1 and built.user.count("</code>") == 1
    assert built.user.count("</snippet>") == 1


def test_snippets_are_left_out_to_fit_the_engine_and_the_summary_always_goes():
    found = snippets(6, size=400)
    whole = insights.build_request("T", "S", found, 100_000)
    limit = len(whole.system) + len(whole.user) - 2_000
    built = insights.build_request("T", "S", found, limit)
    assert built.partial and 0 < len(built.sent) < 6
    assert len(built.system) + len(built.user) <= limit
    with pytest.raises(CodeInsightError, match="too long for this engine"):
        insights.build_request("T", "S" * 5_000, found, 1_000)
    with pytest.raises(CodeInsightError, match="no summary"):
        insights.build_request("T", "  ", found, 100_000)
    with pytest.raises(CodeInsightError, match="no code snippet fits"):
        insights.build_request("T", "S", found, len(whole.system) + 120)


# Reading the answer, pure


def test_only_sent_files_named_in_the_answer_become_links():
    read = insights.parse_reply(INSIGHT, ["src/search/query.ts", "src/jobs/runner.rs", "src/other.py"])
    assert read.referenced == ("src/search/query.ts", "src/jobs/runner.rs")
    assert read.dropped == 1 and not read.nothing_found and read.text.startswith("INSIGHT-TEXT")


@pytest.mark.parametrize(
    ("given", "path"),
    [("./a/b.py", "a/b.py"), ("a\\b.py", "a/b.py"), ("a/b.py:12", "a/b.py"), ("a/b.py:3-9", "a/b.py"),
     ("a/b.py#L3-L9", "a/b.py")],
)
def test_references_are_read_without_location(given, path):
    assert insights.reference_path(given) == path


def test_none_means_nothing_found_and_an_empty_answer_is_an_error():
    assert insights.parse_reply("  NONE.\n", []).nothing_found
    assert insights.parse_reply("```\nNONE\n```", []).nothing_found
    with pytest.raises(CodeInsightError, match="empty"):
        insights.parse_reply(" \u200b ", [])
    with pytest.raises(CodeInsightError, match="longer"):
        insights.parse_reply("x" * (insights.MAX_REPLY_CHARS + 1), [])
    long = insights.parse_reply("y" * (insights.MAX_ANSWER_CHARS + 50), [])
    assert len(long.text) == insights.MAX_ANSWER_CHARS


# Reading files that leave the PC


def test_reading_follows_the_index_rules_today(conn, tmp_path):
    root = write_tree(tmp_path / "repo", {"app.py": "def kept():\n    pass\n", "lib/util.py": "x = 1\n"})
    (root / ".env").write_text("API_KEY=leaked\n", encoding="utf-8")
    write_tree(tmp_path, {"outside.py": "def outside():\n    pass\n"})
    repo = indexed(conn, root)
    assert coderepos.read_indexed_file(conn, repo, "app.py") == ["def kept():", "    pass"]
    for rel in (".env", "../outside.py", "lib/../app.py", str(tmp_path / "outside.py"), "C:x.py",
                "lib\\util.py", "missing.py"):
        assert coderepos.read_indexed_file(conn, repo, rel) is None
    (root / "app.py").write_bytes(b"def kept():\n\0\0")
    assert coderepos.read_indexed_file(conn, repo, "app.py") is None
    (root / "app.py").write_text("-----BEGIN OPENSSH PRIVATE KEY-----\nabc\n", encoding="utf-8")
    assert coderepos.read_indexed_file(conn, repo, "app.py") is None


def test_reading_never_follows_a_link_out_of_the_repo(conn, tmp_path):
    outside = write_tree(tmp_path / "outside", {"util.py": "def outside_only():\n    pass\n"})
    root = write_tree(tmp_path / "repo", {"lib/util.py": "x = 1\n", "app.py": "y = 2\n"})
    repo = indexed(conn, root)
    (root / "lib" / "util.py").unlink()
    (root / "lib").rmdir()
    made = False
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(outside), str(root / "lib"))
        made = True
    else:
        try:
            os.symlink(outside, root / "lib", target_is_directory=True)
            made = True
        except OSError:
            pass
    if not made:
        pytest.skip("this account cannot create links")
    assert coderepos.read_indexed_file(conn, repo, "lib/util.py") is None
    assert coderepos.read_indexed_file(conn, repo, "app.py") == ["y = 2"]


# The job


def test_code_insights_send_the_summary_and_snippets_never_the_transcript_or_notes(
    cdeps, engine, repo, caplog
):
    caplog.set_level(logging.DEBUG)
    meeting_id = linked_meeting(cdeps, repo)
    with client_for(cdeps) as client:
        client.put(f"/meetings/{meeting_id}/note", json={"body_markdown": NOTE})
        info = client.get(f"/meetings/{meeting_id}/code-insights").json()
        assert info["has_strong_matches"] and info["can_write"] and info["reason"] is None
        assert (info["engine"], info["is_local"], info["host"]) == ("ollama", True, None)
        assert info["threshold"] == insights.STRONG_MATCH and info["versions"] == []
        assert insight_calls(engine) == []
        queued = client.post(f"/meetings/{meeting_id}/code-insights", json={})
        assert queued.status_code == 202
        assert queued.json()["insight"]["job_state"] == "queued"
        assert queued.json()["job"]["kind"] == "code_insights"
        run_jobs(cdeps)
        (done,) = client.get(f"/meetings/{meeting_id}/code-insights").json()["versions"]
        meeting = client.get(f"/meetings/{meeting_id}").json()["meeting"]
    assert meeting["status"] == "done" and meeting["job"]["kind"] == "process"
    assert done["state"] == "done" and done["body_markdown"].startswith("INSIGHT-TEXT")
    assert done["referenced"] == ["src/search/query.ts", "src/jobs/runner.rs"]
    sent = {f["path"] for f in done["files"]}
    assert sent == {"src/search/query.ts", "src/jobs/runner.rs", "src/billing/invoice.py"}
    assert (done["engine"], done["nothing_found"], done["partial"]) == ("fake", False, False)
    assert done["summary_changed"] is False and done["job_state"] is None
    ((system, user),) = insight_calls(engine)
    assert system.startswith(DEFAULT_CODE_INSIGHT_PROMPT)
    assert "Search queries are built in `buildSearchQuery`" in user
    assert "export function buildSearchQuery" in user and "pub fn retry_failed_jobs" in user
    for secret in (NOTE, "NOTE-TEXT", SECRET_SPEECH, PASSWORD, "coffee machine"):
        assert secret not in user
    assert insights.SECRET_MARK in user and str(repo) not in user
    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert "code insights 1 written" in logged
    for secret in ("INSIGHT-TEXT", "buildSearchQuery", "query.ts", "invoice", NOTE, PASSWORD, "Planning"):
        assert secret not in logged


def test_no_strong_match_means_no_button_and_no_engine_call(tmp_path, monkeypatch, engine, repo):
    deps = make_deps(tmp_path / "data", monkeypatch, engine=engine)
    conn = deps.connect()
    indexed(conn, repo)
    filler = "## Topics\n" + "\n".join(f"- {t}" for t in FILLER)
    weak = summarized_meeting(conn, summary=filler)
    coderepos.refresh_matches(conn, weak.id)
    conn.close()
    with client_for(deps) as client:
        info = client.get(f"/meetings/{weak.id}/code-insights").json()
        assert (info["has_strong_matches"], info["can_write"]) == (False, False)
        assert "strong enough" in info["reason"]
        refused = client.post(f"/meetings/{weak.id}/code-insights", json={})
        assert refused.status_code == 409 and "strong enough" in refused.json()["detail"]
    assert engine.calls == []


def test_why_code_insights_cannot_be_written(tmp_path, monkeypatch, engine, repo):
    deps = make_deps(tmp_path / "data", monkeypatch, engine=engine)
    unlinked = add_meeting(deps)
    waiting = add_meeting(deps, processed=False)
    conn = deps.connect()
    no_summary = store.create_notes_meeting(conn, title="Empty", space="work", engine="ollama").id
    conn.close()
    with client_for(deps) as client:
        def reason(meeting_id):
            info = client.get(f"/meetings/{meeting_id}/code-insights").json()
            assert info["can_write"] is False and info["has_strong_matches"] is False
            return info["reason"]

        assert "no repo folder" in reason(unlinked)
        assert "being processed" in reason(waiting) or "not processed" in reason(waiting)
        assert "no summary" in reason(no_summary)
        conn = deps.connect()
        coderepos.add_repo(conn, str(repo), "work")
        conn.close()
        assert "not looked up in the code" in reason(unlinked)
        assert client.get("/meetings/9999/code-insights").status_code == 404
    assert insight_calls(engine) == []


def test_a_match_weakened_since_queueing_sends_nothing(cdeps, engine, repo):
    meeting_id = linked_meeting(cdeps, repo)
    conn = cdeps.connect()
    insight, _ = jobqueue.write_code_insights(conn, meeting_id, settings=cdeps.settings)
    conn.execute("UPDATE code_matches SET score = 0.5")
    cdeps.job_runner(conn).run_next()
    failed = store.get_code_insight(conn, meeting_id, insight.id)
    conn.close()
    assert insight_calls(engine) == []
    assert failed.state == "failed"
    assert failed.error == "No match in the code is strong enough any more; nothing was sent."


def test_a_file_changed_into_a_link_or_binary_since_indexing_is_not_sent(cdeps, engine, repo, tmp_path):
    meeting_id = linked_meeting(cdeps, repo)
    (repo / "src" / "jobs" / "runner.rs").write_bytes(b"pub fn retry_failed_jobs()\0\0")
    outside = write_tree(tmp_path / "outside", {"query.ts": "export function buildSearchQuery() {}\n"})
    search = repo / "src" / "search"
    (search / "query.ts").unlink()
    search.rmdir()
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(outside), str(search))
    else:
        os.symlink(outside, search, target_is_directory=True)
    with client_for(cdeps) as client:
        client.post(f"/meetings/{meeting_id}/code-insights", json={})
        run_jobs(cdeps)
        (done,) = client.get(f"/meetings/{meeting_id}/code-insights").json()["versions"]
    assert [f["path"] for f in done["files"]] == ["src/billing/invoice.py"]
    assert done["referenced"] == []
    ((_, user),) = insight_calls(engine)
    assert "query.ts" not in user and "runner.rs" not in user


def test_nothing_found_is_stored_as_such(cdeps, engine, repo):
    meeting_id = linked_meeting(cdeps, repo)
    engine.reply = lambda system, user: "NONE" if insights.OUTPUT_FORMAT in system else SUMMARY
    with client_for(cdeps) as client:
        client.post(f"/meetings/{meeting_id}/code-insights", json={})
        run_jobs(cdeps)
        (done,) = client.get(f"/meetings/{meeting_id}/code-insights").json()["versions"]
    assert done["state"] == "done" and done["nothing_found"] and done["body_markdown"] == ""


def test_a_too_small_engine_sends_fewer_snippets(cdeps, engine, repo):
    meeting_id = linked_meeting(cdeps, repo)
    url = f"/meetings/{meeting_id}/code-insights"
    with client_for(cdeps) as client:
        client.post(url, json={})
        run_jobs(cdeps)
        ((system, user),) = insight_calls(engine)
        # A model that thinks first spends the answer's tokens on it, so there is no cap.
        assert (engine.rooms[-1], engine.output_tokens[-1]) == (insights.ANSWER_ROOM, None)
        limit = len(system) + len(user) - 50
        engine.max_input_chars = limit + insights.ANSWER_ROOM
        client.post(url, json={})
        run_jobs(cdeps)
        (done, whole) = client.get(url).json()["versions"]
    assert not whole["partial"] and len(whole["files"]) == 3
    assert done["state"] == "done" and done["partial"] and 0 < len(done["files"]) < 3
    system, user = insight_calls(engine)[-1]
    assert len(system) + len(user) <= limit


# Versions, retry and delete


def test_versions_one_at_a_time_retry_and_delete(cdeps, engine, repo, caplog):
    meeting_id = linked_meeting(cdeps, repo)
    engine.error = EngineError("Ollama error: SERVER-TEXT at C:\\Users\\x\\model.bin")
    with client_for(cdeps) as client:
        url = f"/meetings/{meeting_id}/code-insights"
        first = client.post(url, json={}).json()["insight"]["id"]
        again = client.post(url, json={})
        assert again.status_code == 409 and "writing code insights" in again.json()["detail"]
        info = client.get(url).json()
        assert info["can_write"] is False and "writing code insights" in info["reason"]
        asked = client.post(f"/meetings/{meeting_id}/questions", json={"question": "When?"})
        assert asked.status_code == 409 and "writing code insights" in asked.json()["detail"]
        run_jobs(cdeps)
        (failed,) = client.get(url).json()["versions"]
        assert failed["state"] == "failed" and failed["error"] == "Ollama error."
        assert client.get(f"/meetings/{meeting_id}").json()["meeting"]["status"] == "done"
        assert latest_job(cdeps, meeting_id).kind == "code_insights"
        assert client.post(f"/meetings/{meeting_id}/retry").status_code == 409
        engine.error = None
        assert client.post(f"{url}/{first}/retry").status_code == 202
        run_jobs(cdeps)
        assert client.post(f"{url}/{first}/retry").status_code == 409
        second = client.post(url, json={}).json()["insight"]["id"]
        run_jobs(cdeps)
        versions = client.get(url).json()["versions"]
        assert [v["id"] for v in versions] == [second, first]
        assert [v["state"] for v in versions] == ["done", "done"]
        assert client.delete(f"{url}/{first}").status_code == 204
        assert client.delete(f"{url}/{first}").status_code == 404
        assert client.post(f"{url}/9999/retry").status_code == 404
        assert [v["id"] for v in client.get(url).json()["versions"]] == [second]
    assert "SERVER-TEXT" not in caplog.text


def test_deleting_a_waiting_version_takes_its_job_out_and_a_running_one_stays(cdeps, repo):
    meeting_id = linked_meeting(cdeps, repo)
    with client_for(cdeps) as client:
        url = f"/meetings/{meeting_id}/code-insights"
        queued = client.post(url, json={}).json()
        conn = cdeps.connect()
        store.update_job(conn, queued["job"]["id"], state="running")
        conn.close()
        assert client.get(url).json()["versions"][0]["job_state"] == "running"
        assert client.delete(f"{url}/{queued['insight']['id']}").status_code == 409
        conn = cdeps.connect()
        store.update_job(conn, queued["job"]["id"], state="queued")
        conn.close()
        assert client.delete(f"{url}/{queued['insight']['id']}").status_code == 204
        assert latest_job(cdeps, meeting_id).kind == "process"
        assert client.get(url).json()["can_write"] is True


def test_a_new_summary_marks_older_versions(cdeps, repo):
    meeting_id = linked_meeting(cdeps, repo)
    with client_for(cdeps) as client:
        client.post(f"/meetings/{meeting_id}/code-insights", json={})
        run_jobs(cdeps)
        conn = cdeps.connect()
        store.add_summary(conn, meeting_id, engine="x", model="m", template_id=None, body_markdown=SUMMARY)
        conn.close()
        (old,) = client.get(f"/meetings/{meeting_id}/code-insights").json()["versions"]
    assert old["summary_changed"] is True


def test_a_crash_after_writing_does_not_ask_again(cdeps, engine, repo):
    meeting_id = linked_meeting(cdeps, repo)
    conn = cdeps.connect()
    insight, job = jobqueue.write_code_insights(conn, meeting_id, settings=cdeps.settings)
    store.finish_code_insight(
        conn, insight.id, summary_id=None, body_markdown="kept", nothing_found=False, partial=False,
        files=[], referenced=[], engine="e", model="m",
    )
    store.update_job(conn, job.id, state="running", attempts=1)
    cdeps.job_runner(conn).run_next()
    assert insight_calls(engine) == []
    assert store.get_code_insight(conn, meeting_id, insight.id).body_markdown == "kept"
    assert store.get_job(conn, job.id).state == "done"
    conn.close()


def test_a_version_that_took_the_worker_down_each_time_is_given_up(cdeps, repo):
    meeting_id = linked_meeting(cdeps, repo)
    conn = cdeps.connect()
    insight, job = jobqueue.write_code_insights(conn, meeting_id, settings=cdeps.settings)
    store.update_job(conn, job.id, state="running", attempts=jobqueue.MAX_ATTEMPTS)
    cdeps.job_runner(conn).run_next()
    failed = store.get_code_insight(conn, meeting_id, insight.id)
    assert (failed.state, failed.error) == ("failed", jobqueue.INSIGHTS_GAVE_UP)
    assert store.get_meeting(conn, meeting_id).status == "done"
    conn.close()


@pytest.mark.parametrize(
    ("error", "sentence"),
    [
        (EngineError("Ollama returned HTTP 500: SERVER-TEXT"), "Ollama returned HTTP 500."),
        (CodeInsightError("the answer is empty"), "The answer is empty."),
        (RuntimeError("SERVER-TEXT at C:\\Users\\x"), jobqueue.INSIGHTS_FAILED),
    ],
)
def test_failures_are_our_own_sentences(error, sentence):
    assert jobqueue.question_error(error, jobqueue.INSIGHTS_FAILED) == sentence


# Where the text goes


def test_a_cloud_engine_is_named_and_its_destination_is_fixed_when_queued(cdeps, engine, repo):
    meeting_id = linked_meeting(cdeps, repo)
    with client_for(cdeps) as client:
        client.patch("/engines/openai", json={"base_url": HOSTED, "display_name": "Work LLM"})
        client.patch(f"/meetings/{meeting_id}", json={"engine": "openai"})
        info = client.get(f"/meetings/{meeting_id}/code-insights").json()
        assert (info["engine"], info["is_local"]) == ("openai", False)
        assert (info["destination"], info["host"]) == ("Work LLM (llm.example.test)", "llm.example.test")
        queued = client.post(f"/meetings/{meeting_id}/code-insights", json={}).json()
        assert queued["insight"]["asked_engine"] == "openai" and queued["job"]["destination"]
        client.patch("/engines/openai", json={"base_url": "https://other.example.test/v1"})
        run_jobs(cdeps)
        (failed,) = client.get(f"/meetings/{meeting_id}/code-insights").json()["versions"]
    assert insight_calls(engine) == []
    assert failed["state"] == "failed" and failed["error"].startswith("The service address changed")


def test_a_written_version_says_who_wrote_it_and_where(cdeps, engine, repo):
    meeting_id = linked_meeting(cdeps, repo)
    engine.name = "openai"
    with client_for(cdeps) as client:
        client.patch("/engines/openai", json={"base_url": HOSTED, "display_name": "Work LLM"})
        client.post(f"/meetings/{meeting_id}/code-insights", json={"engine": "openai"})
        run_jobs(cdeps)
        (done,) = client.get(f"/meetings/{meeting_id}/code-insights").json()["versions"]
    assert done["state"] == "done"
    assert (done["engine_display_name"], done["destination"]) == ("Work LLM", "Work LLM (llm.example.test)")


# The template


def test_the_prompt_can_be_edited_and_reset(cdeps, engine, repo):
    meeting_id = linked_meeting(cdeps, repo)
    with client_for(cdeps) as client:
        (template,) = [t for t in client.get("/templates").json() if t["kind"] == "code_insights"]
        assert template["prompt"] == DEFAULT_CODE_INSIGHT_PROMPT and template["has_default"]
        client.patch(f"/templates/{template['id']}", json={"prompt": "MY-PROMPT"})
        client.post(f"/meetings/{meeting_id}/code-insights", json={})
        run_jobs(cdeps)
        reset = client.post(f"/templates/{template['id']}/reset").json()
    assert reset["prompt"] == DEFAULT_CODE_INSIGHT_PROMPT and reset["is_default"]
    ((system, _),) = insight_calls(engine)
    assert system.startswith("MY-PROMPT") and system.endswith(insights.OUTPUT_FORMAT)


# Migration 13


OLD_DEFAULT = (
    "Below are a meeting summary and code snippets found by searching the repo"
    + "x" * (839 - len("Below are a meeting summary and code snippets found by searching the repo")
             - len("\n- Mark anything you are unsure about as an assumption."))
    + "\n- Mark anything you are unsure about as an assumption."
)


@pytest.mark.parametrize(("prompt", "kept"), [(OLD_DEFAULT, False), ("my own words", True)])
def test_migration_13_keeps_jobs_and_moves_the_code_template(tmp_path, monkeypatch, prompt, kept):
    path = tmp_path / "old.db"
    old = database_at(path, monkeypatch, 12)
    old.execute(
        "INSERT INTO templates (id, name, kind, prompt) VALUES (2, 'Default code insight', 'code', ?)",
        (prompt,),
    )
    old.executescript(
        """
        INSERT INTO templates (id, name, kind, prompt) VALUES (4, 'Mine', 'combine', 'my words');
        INSERT INTO meetings (id, title, started_at, space, status, engine)
          VALUES (1, 'Old', '2026-03-02T09:00:00Z', 'work', 'done', 'claude');
        INSERT INTO jobs (id, meeting_id, step, state, progress, error, attempts, created_at, engine, kind,
          with_summary, compare_base_id, compare_base_draft, destination, compare_choices)
          VALUES (7, 1, 'ask', 'failed', 0.5, 'x', 2, 't', 'claude', 'ask', 0, NULL, NULL, 'claude-code',
                  NULL);
        """
    )
    old.close()
    conn = connect(path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == known_version()
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    job = store.get_job(conn, 7)
    assert (job.kind, job.state, job.attempts, job.destination) == ("ask", "failed", 2, "claude-code")
    rows = {r["id"]: (r["kind"], r["prompt"]) for r in conn.execute("SELECT * FROM templates")}
    assert rows[4] == ("combine", "my words")
    assert (rows.get(2) == ("code_insights", prompt)) is kept and (2 in rows) is kept
    store.seed_templates(conn)
    _, current = store.get_template(conn, "code_insights")
    assert current == (prompt if kept else DEFAULT_CODE_INSIGHT_PROMPT)
    store.enqueue_job(conn, 1, step="code_insights", kind="code_insights")
    added = store.add_code_insight(conn, 1, None, None)
    assert added.state == "pending" and added.files == ()
    conn.close()


# The app's own folders


def test_the_index_and_reading_leave_out_the_apps_folders(conn, tmp_path):
    root = write_tree(tmp_path / "repo", {"app.py": "def kept():\n    pass\n", "exports/sync.md": "# Sync\n"})
    exports = root / "exports"
    repo = indexed(conn, root)
    assert coderepos.read_indexed_file(conn, repo, "exports/sync.md") == ["# Sync"]
    # An export folder set inside the repo after it was indexed.
    assert coderepos.read_indexed_file(conn, repo, "exports/sync.md", keep_out=[exports]) is None
    assert coderepos.read_indexed_file(conn, repo, "app.py", keep_out=[exports]) is not None
    coderepos.index_repo(conn, repo.id, keep_out=[exports])
    assert set(store.code_file_states(conn, repo.id)) == {"app.py"}


def move_export_folder(deps, folder):
    saved = dataclasses.replace(Settings.load(deps.data_dir), export_dir=str(folder))
    saved.save(deps.data_dir)
    deps.settings.export_dir = str(folder)


def test_an_export_folder_moved_into_a_linked_repo_is_not_sent(cdeps, engine, repo):
    meeting_id = linked_meeting(cdeps, repo)
    move_export_folder(cdeps, repo / "src" / "search")
    with client_for(cdeps) as client:
        client.post(f"/meetings/{meeting_id}/code-insights", json={})
        run_jobs(cdeps)
        (done,) = client.get(f"/meetings/{meeting_id}/code-insights").json()["versions"]
    assert "src/search/query.ts" not in {f["path"] for f in done["files"]}
    assert done["note"] == "One matched file was not sent: ignored, moved or not safe to read."
    ((_, user),) = insight_calls(engine)
    assert "buildSearchQuery(text" not in user


def test_an_export_or_logseq_folder_in_a_linked_repo_is_refused(cdeps, repo, tmp_path):
    conn = cdeps.connect()
    coderepos.add_repo(conn, str(repo), "work")
    conn.close()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    with client_for(cdeps) as client:
        for key, words in (
            ("export_dir", "export folder"),
            ("logseq_graph_dir", "Logseq folder"),
            ("obsidian_vault_dir", "Obsidian vault"),
        ):
            for folder in (repo / "src", repo, tmp_path):
                refused = client.patch("/settings", json={key: str(folder)})
                assert refused.status_code == 409
                assert refused.json()["detail"] == (
                    f"the {words} is, holds or sits in a linked repo folder; choose another folder"
                )
            assert client.patch("/settings", json={key: str(elsewhere)}).status_code == 200
        refused = client.post("/code/repos", json={"path": str(elsewhere), "space": "work"})
    assert refused.status_code == 409 and "data, export or Logseq folder" in refused.json()["detail"]


# Ignored files when sending


def git(root, *args):
    command = ["git", "-c", "core.fsmonitor=false", "-C", str(root), *args]
    subprocess.run(command, check=True, capture_output=True)


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not on PATH")
def test_a_file_git_ignores_now_is_not_sent(cdeps, engine, repo):
    git(repo, "init", "-q")
    meeting_id = linked_meeting(cdeps, repo)
    (repo / ".gitignore").write_text("src/jobs/\n", encoding="utf-8")
    found = coderepos.ignored_paths(repo, ["src/jobs/runner.rs", "src/search/query.ts"])
    assert found == {"src/jobs/runner.rs"}
    with client_for(cdeps) as client:
        client.post(f"/meetings/{meeting_id}/code-insights", json={})
        run_jobs(cdeps)
        (done,) = client.get(f"/meetings/{meeting_id}/code-insights").json()["versions"]
    assert done["state"] == "done"
    assert "src/jobs/runner.rs" not in {f["path"] for f in done["files"]}
    assert done["note"].startswith("One matched file was not sent")
    ((_, user),) = insight_calls(engine)
    assert "retry_failed_jobs" not in user


def test_a_folder_whose_ignored_files_cannot_be_checked_sends_nothing(cdeps, engine, repo, monkeypatch):
    meeting_id = linked_meeting(cdeps, repo)

    def broken(*args, **kwargs):
        raise OSError("git broke")

    monkeypatch.setattr(coderepos, "_run_git", broken)
    with client_for(cdeps) as client:
        client.post(f"/meetings/{meeting_id}/code-insights", json={})
        run_jobs(cdeps)
        (failed,) = client.get(f"/meetings/{meeting_id}/code-insights").json()["versions"]
    assert insight_calls(engine) == []
    assert failed["state"] == "failed"
    assert failed["error"] == "Git could not check which matched files are ignored; nothing was sent."


def test_without_git_only_a_folder_with_its_own_git_goes_unchecked(tmp_path, monkeypatch):
    plain = write_tree(tmp_path / "plain", {"a.py": "x = 1\n"})
    own = write_tree(tmp_path / "own", {"a.py": "x = 1\n"})
    (own / ".git").mkdir()
    monkeypatch.setattr(coderepos.shutil, "which", lambda name: None)
    assert coderepos.ignored_paths(plain, ["a.py"]) == set()
    assert coderepos.ignored_paths(own, ["a.py"]) is None


@pytest.mark.parametrize(
    ("unchecked", "unsent", "note"),
    [
        (0, 0, None),
        (0, 2, "2 matched files were not sent: ignored, moved or not safe to read."),
        (1, 3, "Nothing was sent from one linked folder: git could not check which files are ignored."),
        (2, 0, "Nothing was sent from 2 linked folders: git could not check which files are ignored."),
    ],
)
def test_the_note_on_what_was_not_sent(unchecked, unsent, note):
    assert pipeline.unsent_note(unchecked, unsent) == note


# The file that is read


def test_a_file_whose_handle_is_not_the_checked_path_is_not_read(conn, tmp_path, monkeypatch):
    root = write_tree(tmp_path / "repo", {"app.py": "def kept():\n    pass\n"})
    repo = indexed(conn, root)
    monkeypatch.setattr(coderepos, "_final_path", lambda fd: str(tmp_path / "elsewhere.py"))
    assert coderepos.read_indexed_file(conn, repo, "app.py") is None
    monkeypatch.setattr(coderepos, "_final_path", lambda fd: None)
    assert coderepos.read_indexed_file(conn, repo, "app.py") == ["def kept():", "    pass"]

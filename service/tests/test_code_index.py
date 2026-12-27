import io
import logging
import os
import shutil
import sqlite3
import subprocess
import sys
import time

import pytest

from fakes import FakeEngine, make_deps, queue_wav_meeting
from meetingnotes import cli, coderepos, store
from meetingnotes.config import Settings
from meetingnotes.core import code_index, code_match
from meetingnotes.db.connection import connect, known_version, migrate

# An invented shop repo. Filler topics must find nothing in it, real ones the right symbol.
SHOP = {
    "src/billing/invoice.py": (
        "class InvoiceBuilder:\n"
        "    def add_line(self, item):\n"
        "        self.lines.append(item)\n\n"
        "    def total(self):\n"
        "        return sum(self.lines)\n\n\n"
        "def send_invoice_email(invoice, address):\n"
        "    # Mail the invoice as a PDF.\n"
        "    return mailer.send(address, invoice)\n\n\n"
        "def join_lines(lines):\n"
        "    return ', '.join(lines)\n"
    ),
    "src/search/query.ts": (
        "export function buildSearchQuery(text: string): string {\n"
        "  return text.trim()\n"
        "}\n\n"
        "export class SearchIndex {\n"
        "  async rebuildIndex(): Promise<void> {\n"
        "  }\n"
        "}\n"
    ),
    "src/jobs/runner.rs": "pub fn retry_failed_jobs(limit: u32) -> u32 {\n    limit\n}\n",
    "db/schema.sql": "CREATE TABLE invoices (\n  id INTEGER PRIMARY KEY\n);\n",
    "README.md": "# Shop\n\nThe team keeps the coffee machine notes here. Next steps are in the plan.\n",
    "tests/test_invoice.py": "def test_total_adds_lines():\n    assert True\n",
}

SUMMARY = """## Summary
We looked at invoices and search.

## Decisions
- Search queries are built in `buildSearchQuery`

## Action items
- Fix retry of failed jobs - Kari - Friday
- Send the invoice email with the total - not stated - not stated
- Lunch and coffee for the team - Ola - Monday

## Topics
**Budget:** the budget for next quarter was discussed.
"""

FILLER = [
    "Discuss next steps",
    "Follow up with the team next week",
    "Lunch and coffee",
    "Budget for Q3",
    "Thanks everyone for joining",
    "Team meeting planning",
    "Følge opp neste uke",
    "Diskutere budsjettet for neste kvartal",
    "Kaffe og lunsj med teamet",
    "Hiring plan and onboarding",
]


def write_tree(root, files):
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    return root


@pytest.fixture
def shop(tmp_path):
    return write_tree(tmp_path / "shop", SHOP)


def indexed(conn, root, space="work", name=None):
    repo = coderepos.add_repo(conn, str(root), space, name)
    result = coderepos.index_repo(conn, repo.id)
    assert result.state == "ready"
    return store.get_repo(conn, repo.id)


def paths(conn, repo_id):
    return set(store.code_file_states(conn, repo_id))


def summarized_meeting(conn, *, space="work", summary=SUMMARY):
    meeting = store.create_notes_meeting(conn, title="Planning", space=space, engine="ollama")
    store.add_summary(conn, meeting.id, engine="ollama", model="m", template_id=None, body_markdown=summary)
    return meeting


# Linking


def test_add_repo_refuses_relative_network_missing_and_root_paths(conn, tmp_path, shop):
    for bad in ("relative/folder", "\\\\server\\share\\repo", "//server/share", str(tmp_path / "nope")):
        with pytest.raises(coderepos.RepoError):
            coderepos.add_repo(conn, bad, "work")
    with pytest.raises(coderepos.RepoError, match="root"):
        coderepos.add_repo(conn, os.path.abspath(os.sep), "work")
    with pytest.raises(coderepos.RepoError, match="space"):
        coderepos.add_repo(conn, str(shop), "other")
    repo = coderepos.add_repo(conn, str(shop), "work")
    assert (repo.name, repo.space, repo.index_state) == ("shop", "work", "new")
    with pytest.raises(coderepos.RepoError, match="linked already"):
        coderepos.add_repo(conn, str(shop) + os.sep, "personal")


def test_add_repo_refuses_the_data_and_export_folders(conn, tmp_path, documents):
    settings = Settings(logseq_graph_dir=str(tmp_path / "graph"))
    keep_out = coderepos.app_folders(conn, tmp_path / "data", settings)
    for folder in (tmp_path / "data", documents, documents / "AfterWords" / "x", tmp_path / "graph"):
        folder.mkdir(parents=True, exist_ok=True)
        with pytest.raises(coderepos.RepoError, match="data, export or Logseq folder"):
            coderepos.add_repo(conn, str(folder), "work", keep_out=keep_out)
    (tmp_path / "datafile").mkdir()
    assert coderepos.add_repo(conn, str(tmp_path / "datafile"), "work", keep_out=keep_out).id


# Indexing


def test_index_holds_paths_symbols_and_chunks(conn, shop):
    repo = indexed(conn, shop)
    assert paths(conn, repo.id) == set(SHOP)
    assert (repo.file_count, repo.index_state, repo.last_indexed_at is not None) == (6, "ready", True)
    symbols = {r[0] for r in conn.execute("SELECT name FROM code_symbols")}
    expected = {"InvoiceBuilder", "send_invoice_email", "buildSearchQuery", "retry_failed_jobs", "invoices"}
    assert expected <= symbols


def test_secrets_binaries_locks_large_files_and_build_folders_are_left_out(conn, tmp_path):
    root = write_tree(
        tmp_path / "repo",
        {
            "app.py": "def kept():\n    pass\n",
            ".env": "API_KEY=leaked\n",
            "config/.env.local": "X=1\n",
            "deploy/tokens.json": "{}\n",
            "certs/server.pem": "pem\n",
            "notes/key.md": "-----BEGIN OPENSSH PRIVATE KEY-----\nabc\n",
            "ui/package-lock.json": "{}\n",
            "ui/node_modules/lib/index.js": "function vendored() {}\n",
            "build/out.py": "def generated():\n    pass\n",
            "empty.py": "",
        },
    )
    (root / "data.py").write_bytes(b"def x():\n\0\0binary")
    (root / "big.py").write_text("x = 1\n" * (code_index.MAX_FILE_BYTES // 6 + 10), encoding="utf-8")
    repo = indexed(conn, root)
    assert paths(conn, repo.id) == {"app.py"}
    # Pruned folders (node_modules, build) are never listed, so they do not count as skipped.
    assert repo.skipped_count == 9


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not on PATH")
def test_a_git_repo_respects_gitignore_and_lists_untracked_files(conn, tmp_path):
    root = write_tree(
        tmp_path / "repo",
        {".gitignore": "ignored.py\nlocal/\n", "kept.py": "def kept():\n    pass\n", "ignored.py": "x = 1\n",
         "local/scratch.py": "y = 2\n", "my_backup.sql": "CREATE TABLE t (x);\n"},
    )
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    files, method = coderepos.list_files(root)
    assert method == "git"
    assert set(files) == {".gitignore", "kept.py", "my_backup.sql"}


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not on PATH")
def test_the_repos_git_config_runs_nothing(tmp_path):
    root = write_tree(tmp_path / "repo", {"kept.py": "x = 1\n"})
    marker = tmp_path / "ran"
    hook = tmp_path / "hook.sh"
    hook.write_text(f"#!/bin/sh\necho ran > '{marker.as_posix()}'\n", encoding="utf-8", newline="\n")
    hook.chmod(0o755)
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "config", "core.fsmonitor", hook.as_posix()], check=True)
    files, method = coderepos.list_files(root)
    assert (method, files) == ("git", ["kept.py"])
    assert not marker.exists()


def failing_git(monkeypatch, failure):
    def run(*args, **kwargs):
        if isinstance(failure, BaseException):
            raise failure
        return subprocess.CompletedProcess(args, failure, b"", b"fatal: detected dubious ownership")

    monkeypatch.setattr(coderepos.shutil, "which", lambda name: "git")
    monkeypatch.setattr(coderepos.subprocess, "run", run)


@pytest.mark.parametrize("failure", [128, subprocess.TimeoutExpired("git", 60), OSError()])
def test_a_repo_git_cannot_list_fails_and_keeps_the_last_index(conn, shop, monkeypatch, failure):
    repo = indexed(conn, shop)
    (shop / ".git").mkdir()
    failing_git(monkeypatch, failure)
    with pytest.raises(coderepos.GitListFailed):
        coderepos.list_files(shop)
    result = coderepos.index_repo(conn, repo.id)
    repo = store.get_repo(conn, repo.id)
    assert (result.state, repo.index_state) == ("failed", "failed")
    assert repo.index_error == "git could not list this folder"
    assert paths(conn, repo.id) == set(SHOP)


def test_a_folder_without_its_own_git_is_walked_when_git_fails(tmp_path, monkeypatch):
    root = write_tree(tmp_path / "repo", {"a.py": "x\n"})
    failing_git(monkeypatch, 128)
    assert coderepos.list_files(root) == (["a.py"], "walk")


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not on PATH")
def test_a_git_repo_with_everything_ignored_lists_nothing(tmp_path):
    root = write_tree(tmp_path / "repo", {".gitignore": "*\n", "a.py": "x\n"})
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    assert coderepos.list_files(root) == ([], "git")


def test_a_huge_folder_is_listed_up_to_a_limit_and_can_be_stopped(tmp_path, monkeypatch):
    root = write_tree(tmp_path / "repo", {f"d{i}/f{j}.py": "x\n" for i in range(3) for j in range(4)})
    monkeypatch.setattr(coderepos.shutil, "which", lambda name: None)
    monkeypatch.setattr(coderepos, "MAX_LISTED", 5)
    files, _ = coderepos.list_files(root)
    assert len(files) == 5
    stop = coderepos.threading.Event()
    stop.set()
    with pytest.raises(coderepos.IndexStopped):
        coderepos.list_files(root, stop)


def test_a_plain_folder_is_walked_without_skipped_folders(tmp_path, monkeypatch):
    root = write_tree(tmp_path / "repo", {"a.py": "x\n", "node_modules/b.js": "y\n", "src/c.ts": "z\n"})
    monkeypatch.setattr(coderepos.shutil, "which", lambda name: None)
    files, method = coderepos.list_files(root)
    assert method == "walk" and files == ["a.py", "src/c.ts"]


@pytest.mark.skipif(shutil.which("git") is None, reason="git is not on PATH")
def test_a_folder_of_repos_keeps_each_repos_gitignore(tmp_path):
    root = write_tree(
        tmp_path / "all",
        {"notes.md": "# notes\n", "app/.gitignore": "out/\nlocal.py\n", "app/main.py": "x = 1\n",
         "app/local.py": "y = 2\n", "app/out/built.js": "z\n", "app/src/deep.py": "w\n",
         "app/node_modules/lib/index.js": "v\n"},
    )
    subprocess.run(["git", "init", "-q", str(root / "app")], check=True)
    files, method = coderepos.list_files(root)
    assert method == "walk"
    assert sorted(files) == ["app/.gitignore", "app/main.py", "app/src/deep.py", "notes.md"]
    with (root / "app" / ".gitignore").open("a", encoding="utf-8") as f:
        f.write("main.py\n")
    assert coderepos.ignored_paths(root, ["app/main.py", "app/src/deep.py", "notes.md"]) == {"app/main.py"}


def test_links_out_of_the_repo_are_never_followed(conn, tmp_path):
    outside = write_tree(tmp_path / "outside", {"private.py": "def outside_only():\n    pass\n"})
    root = write_tree(tmp_path / "repo", {"app.py": "def kept():\n    pass\n"})
    made = 0
    try:
        os.symlink(outside / "private.py", root / "linked.py")
        os.symlink(outside, root / "linked_dir", target_is_directory=True)
        made += 1
    except OSError:
        pass
    if sys.platform == "win32":
        import _winapi

        # A junction needs no admin rights, so it is the link most likely to turn up on Windows.
        _winapi.CreateJunction(str(outside), str(root / "junction_dir"))
        made += 1
    if not made:
        pytest.skip("this account cannot create links")
    repo = indexed(conn, root)
    assert paths(conn, repo.id) == {"app.py"}
    assert conn.execute("SELECT COUNT(*) FROM code_symbols WHERE name = 'outside_only'").fetchone()[0] == 0


def test_indexing_reports_the_share_of_files_gone_through(conn, shop):
    repo = coderepos.add_repo(conn, str(shop), "work", None)
    shares = []
    coderepos.index_repo(conn, repo.id, on_progress=shares.append)
    assert shares[0] == 0 and shares[-1] == 1.0 and shares == sorted(shares)
    assert len(shares) > 3


def test_reindex_parses_only_changed_files_and_drops_deleted_ones(conn, shop, monkeypatch):
    repo = indexed(conn, shop)
    parsed = []
    real_parse = coderepos._parse
    monkeypatch.setattr(coderepos, "_parse", lambda rel, *a: parsed.append(rel) or real_parse(rel, *a))

    result = coderepos.index_repo(conn, repo.id)
    assert (result.changed, result.removed, parsed) == (0, 0, [])

    # Same bytes, newer time: hashed, not parsed.
    later = time.time() + 10
    os.utime(shop / "README.md", (later, later))
    (shop / "src/jobs/runner.rs").write_text("pub fn requeue_jobs() {}\n", encoding="utf-8")
    (shop / "db/schema.sql").unlink()
    result = coderepos.index_repo(conn, repo.id)
    assert (result.changed, result.removed, parsed) == (1, 1, ["src/jobs/runner.rs"])
    names = {r[0] for r in conn.execute("SELECT name FROM code_symbols")}
    assert "requeue_jobs" in names and "retry_failed_jobs" not in names and "invoices" not in names
    assert "db/schema.sql" not in paths(conn, repo.id)


def test_a_missing_folder_is_recorded_and_keeps_the_last_index(conn, shop):
    repo = indexed(conn, shop)
    shutil.rmtree(shop)
    result = coderepos.index_repo(conn, repo.id)
    repo = store.get_repo(conn, repo.id)
    assert (result.state, repo.index_state) == ("missing", "missing")
    assert repo.index_error == "the folder is not there"
    assert repo.file_count == len(SHOP)


def test_a_repo_held_by_a_live_run_is_not_claimed_twice(conn, shop):
    repo = coderepos.add_repo(conn, str(shop), "work")
    assert coderepos.claim(conn, repo.id)
    with pytest.raises(coderepos.IndexBusy):
        coderepos.index_repo(conn, repo.id)
    # A run whose heartbeat stopped long ago is taken over.
    conn.execute("UPDATE repos SET index_heartbeat_at = '2000-01-01T00:00:00+00:00' WHERE id = ?", (repo.id,))
    assert coderepos.index_repo(conn, repo.id).state == "ready"


def test_a_stopped_run_says_so(conn, shop):
    repo = coderepos.add_repo(conn, str(shop), "work")
    stop = coderepos.threading.Event()
    stop.set()
    with pytest.raises(coderepos.IndexStopped):
        coderepos.index_repo(conn, repo.id, stop=stop)
    repo = store.get_repo(conn, repo.id)
    assert repo.index_state == "failed" and "stopped" in repo.index_error
    assert not conn.in_transaction


def test_snippet_comes_from_the_index_and_is_bounded(conn, shop):
    repo = indexed(conn, shop)
    snippet = store.code_snippet(conn, repo.id, "src/billing/invoice.py", 9, context=1)
    assert (snippet.start_line, snippet.end_line) == (8, 10)
    assert snippet.text.splitlines()[1].startswith("def send_invoice_email")
    small = store.code_snippet(conn, repo.id, "src/billing/invoice.py", 9, context=50, max_chars=60)
    assert len(small.text) <= 60
    assert store.code_snippet(conn, repo.id, "nope.py", 1) is None


def assert_index_gone(conn):
    for table in ("repos", "code_files", "code_symbols", "code_chunks", "code_matches"):
        assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
    search = "SELECT COUNT(*) FROM code_chunks_fts WHERE code_chunks_fts MATCH 'invoice'"
    assert conn.execute(search).fetchone()[0] == 0


def test_removing_a_repo_deletes_its_index_in_batches(conn, shop, monkeypatch):
    repo = indexed(conn, shop)
    meeting = summarized_meeting(conn)
    coderepos.refresh_matches(conn, meeting.id)
    monkeypatch.setattr(coderepos, "DELETE_BATCH_FILES", 2)
    batches = []
    real = store.delete_repo_files
    monkeypatch.setattr(
        store, "delete_repo_files", lambda *a: batches.append(real(*a)) or batches[-1]
    )
    assert coderepos.remove_repo(conn, repo.id)
    assert batches == [2, 2, 2, 0]
    assert_index_gone(conn)
    assert not coderepos.remove_repo(conn, repo.id)


def test_a_half_finished_removal_is_hidden_and_finished_later(conn, shop):
    repo = indexed(conn, shop)
    meeting = summarized_meeting(conn)
    coderepos.refresh_matches(conn, meeting.id)
    assert store.get_code_matches(conn, meeting.id)
    # As if the process died after the first batch.
    assert store.mark_repo_deleting(conn, repo.id)
    assert store.delete_repo_files(conn, repo.id, 2) == 2

    assert store.list_repos(conn) == [] and store.count_repos(conn, "work") == 0
    with pytest.raises(KeyError):
        store.get_repo(conn, repo.id)
    assert store.get_code_matches(conn, meeting.id) == []
    assert not coderepos.claim(conn, repo.id)
    assert store.code_candidates(conn, [repo.id], '"invoice"*', 10) == []
    assert not coderepos.remove_repo(conn, repo.id)

    # Linking the folder again finishes the removal first.
    again = coderepos.add_repo(conn, str(shop), "work")
    assert (again.index_state, again.file_count) == ("new", 0)
    assert conn.execute("SELECT COUNT(*) FROM code_files").fetchone()[0] == 0


# Matching


def topics_with_matches(conn, meeting_id):
    found: dict[str, list] = {}
    for m in store.get_code_matches(conn, meeting_id):
        found.setdefault(m.topic, []).append(m)
    return found


def test_matches_point_at_the_files_and_symbols_the_summary_names(conn, shop):
    indexed(conn, shop)
    meeting = summarized_meeting(conn)
    coderepos.refresh_matches(conn, meeting.id)
    found = topics_with_matches(conn, meeting.id)
    retry = found["Fix retry of failed jobs"][0]
    assert (retry.path, retry.symbol, retry.symbol_kind, retry.line) == (
        "src/jobs/runner.rs", "retry_failed_jobs", "function", 1,
    )
    assert retry.repo_name == "shop" and 0.6 <= retry.score <= 1
    assert found["buildSearchQuery"][0].symbol == "buildSearchQuery"
    email = found["Send the invoice email with the total"][0]
    assert (email.path, email.symbol) == ("src/billing/invoice.py", "send_invoice_email")
    # Filler topics have no rows; the run still counts them.
    assert "Budget" not in found and "Lunch and coffee for the team" not in found
    assert store.get_code_match_run(conn, meeting.id).topic_count > len(found)


@pytest.mark.parametrize("text", FILLER)
def test_filler_topics_find_nothing(conn, shop, text):
    repo = indexed(conn, shop)
    topic = code_match.make_topic(text, "topic")
    if topic is None:
        return
    terms = {t: code_match.match_expression(code_match.Topic(t, "topic", (t,))) for t in topic.terms}
    counts = store.code_term_counts(conn, [repo.id], terms)
    rows = store.code_candidates(conn, [repo.id], code_match.match_expression(topic), 100)
    candidates = [
        code_match.Candidate(
            r["repo_id"], r["repo_name"], r["path"], r["start_line"], r["end_line"], r["text"], s
        )
        for r, s in rows
    ]
    total = store.code_chunk_count(conn, [repo.id])
    assert code_match.best_matches(topic, candidates, counts, total) == []


def test_a_norwegian_summary_finds_names_files_and_quoted_terms(conn, shop):
    indexed(conn, shop)
    summary = (
        "## Sammendrag\nVi gikk gjennom src/search/query.ts.\n\n## Tiltak\n"
        "- Rette «retry» for feilede jobber - Kari - fredag\n"
        "- Sende faktura med `send_invoice_email` - ikke oppgitt - ikke oppgitt\n"
        "- Følge opp neste uke - Ola - mandag\n"
    )
    meeting = summarized_meeting(conn, summary=summary)
    coderepos.refresh_matches(conn, meeting.id)
    found = topics_with_matches(conn, meeting.id)
    assert found["retry"][0].symbol == "retry_failed_jobs"
    assert found["send_invoice_email"][0].symbol == "send_invoice_email"
    assert found["src/search/query.ts"][0].path == "src/search/query.ts"
    assert not any(topic.startswith("Følge") for topic in found)


def test_a_meeting_is_matched_against_the_repos_of_every_space(conn, shop, tmp_path):
    home = write_tree(
        tmp_path / "home", {"garden/invoice_notes.py": "def send_invoice_email(total):\n    pass\n"}
    )
    work_repo = indexed(conn, shop, "work")
    home_repo = indexed(conn, home, "personal")
    work = summarized_meeting(conn, space="work")
    coderepos.refresh_matches(conn, work.id)
    assert {m.repo_id for m in store.get_code_matches(conn, work.id)} == {work_repo.id, home_repo.id}

    store.update_meeting(conn, work.id, space="personal")
    assert {m.repo_id for m in store.get_code_matches(conn, work.id)} == {work_repo.id, home_repo.id}
    assert not store.code_matches_stale(conn, work.id, store.get_code_match_run(conn, work.id))


def test_matches_go_stale_when_the_summary_or_the_index_changes(conn, shop):
    repo = indexed(conn, shop)
    meeting = summarized_meeting(conn)
    coderepos.refresh_matches(conn, meeting.id)
    run = store.get_code_match_run(conn, meeting.id)
    assert not store.code_matches_stale(conn, meeting.id, run)
    # An index run that changes nothing leaves them fresh.
    coderepos.index_repo(conn, repo.id)
    assert not store.code_matches_stale(conn, meeting.id, run)
    conn.execute("UPDATE repos SET changed_at = '2999-01-01T00:00:00+00:00'")
    assert store.code_matches_stale(conn, meeting.id, run)
    conn.execute("UPDATE repos SET changed_at = NULL")
    store.add_summary(conn, meeting.id, engine="ollama", model="m", template_id=None, body_markdown="new")
    assert store.code_matches_stale(conn, meeting.id, run)


def test_no_summary_or_no_repo_stores_an_empty_run(conn, shop):
    meeting = store.create_notes_meeting(conn, title="t", space="work", engine="ollama")
    coderepos.refresh_matches(conn, meeting.id)
    assert store.get_code_match_run(conn, meeting.id).topic_count == 0


def test_logs_hold_no_code_summary_or_file_names(conn, shop, caplog):
    caplog.set_level(logging.DEBUG)
    repo = indexed(conn, shop)
    meeting = summarized_meeting(conn)
    coderepos.refresh_matches(conn, meeting.id)
    (shop / "src/jobs/runner.rs").unlink()
    coderepos.index_repo(conn, repo.id)
    text = caplog.text
    assert "repo 1 indexed" in text
    for secret in ("invoice", "Invoice", "retry", "runner.rs", "Budget", "shop", str(shop)):
        assert secret not in text


# The job


def test_a_job_indexes_the_space_and_stores_matches(tmp_path, monkeypatch, shop):
    deps = make_deps(tmp_path / "data", monkeypatch, engine=FakeEngine(reply=SUMMARY))
    conn = deps.connect()
    repo = coderepos.add_repo(conn, str(shop), "work")
    meeting, _ = queue_wav_meeting(deps, conn, space="work")
    deps.job_runner(conn).run_next()
    assert store.get_meeting(conn, meeting.id).status == "done"
    assert store.get_repo(conn, repo.id).index_state == "ready"
    assert any(m.symbol == "retry_failed_jobs" for m in store.get_code_matches(conn, meeting.id))
    conn.close()


def test_the_jobs_indexing_is_stopped_after_its_time(conn, shop, monkeypatch):
    indexed(conn, shop)
    meeting = summarized_meeting(conn)
    monkeypatch.setattr(coderepos, "JOB_INDEX_LIMIT_S", 0.01)
    stopped = []
    monkeypatch.setattr(
        coderepos,
        "index_space",
        lambda conn, space, progress, stop, keep_out=(): stopped.append(stop.wait(5)),
    )
    coderepos.update_for_meeting(conn, meeting.id, lambda p: None)
    assert stopped == [True]
    assert store.get_code_match_run(conn, meeting.id) is not None


def test_a_missing_repo_never_fails_the_job(tmp_path, monkeypatch, shop):
    deps = make_deps(tmp_path / "data", monkeypatch, engine=FakeEngine(reply=SUMMARY))
    conn = deps.connect()
    repo = coderepos.add_repo(conn, str(shop), "work")
    shutil.rmtree(shop)
    meeting, _ = queue_wav_meeting(deps, conn, space="work")
    deps.job_runner(conn).run_next()
    assert store.get_meeting(conn, meeting.id).status == "done"
    assert store.get_repo(conn, repo.id).index_state == "missing"
    conn.close()


def test_an_error_in_the_code_step_never_fails_the_job(tmp_path, monkeypatch, shop):
    deps = make_deps(tmp_path / "data", monkeypatch, engine=FakeEngine(reply=SUMMARY))
    conn = deps.connect()
    coderepos.add_repo(conn, str(shop), "work")

    def broken(*args, **kwargs):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(coderepos, "find_matches", broken)
    meeting, _ = queue_wav_meeting(deps, conn, space="work")
    deps.job_runner(conn).run_next()
    assert store.get_meeting(conn, meeting.id).status == "done"
    assert not conn.in_transaction
    conn.close()


def test_a_job_in_another_space_still_uses_the_repo(tmp_path, monkeypatch, shop):
    deps = make_deps(tmp_path / "data", monkeypatch, engine=FakeEngine(reply=SUMMARY))
    conn = deps.connect()
    repo = coderepos.add_repo(conn, str(shop), "work")
    meeting, _ = queue_wav_meeting(deps, conn, space="personal")
    deps.job_runner(conn).run_next()
    assert store.get_repo(conn, repo.id).index_state == "ready"
    assert store.get_code_match_run(conn, meeting.id) is not None
    conn.close()


# Migration 7


def test_migration_7_keeps_a_version_6_database(tmp_path, monkeypatch):
    import meetingnotes.db.connection as connection

    files = connection.resources.files

    class UpTo6:
        def __init__(self, root):
            self.root = root

        def iterdir(self):
            return [f for f in self.root.iterdir() if f.name < "007"]

    path = tmp_path / "old.db"
    old = sqlite3.connect(path, isolation_level=None)
    old.execute("PRAGMA foreign_keys = ON")
    with monkeypatch.context() as patch:
        patch.setattr(connection.resources, "files", lambda name: UpTo6(files(name)))
        assert migrate(old) == 6
    old.executescript(
        """
        INSERT INTO meetings (id, title, started_at, space, status, engine)
          VALUES (1, 'Kept', '2026-03-02T09:00:00+00:00', 'work', 'done', 'ollama');
        INSERT INTO summaries (id, meeting_id, engine, model, body_markdown, created_at)
          VALUES (4, 1, 'ollama', 'm', 'gammelt sammendrag', 'x');
        INSERT INTO notes (meeting_id, body_markdown, updated_at) VALUES (1, 'gammelt notat', 'x');
        INSERT INTO other_notes (id, meeting_id, author, body_markdown, created_at, updated_at)
          VALUES (2, 1, 'A', 'deres notat', 'x', 'x');
        INSERT INTO repos (id, path, space, last_indexed_at) VALUES (3, 'C:/old/repo', 'personal', NULL);
        INSERT INTO code_insights (meeting_id, repo_id, body_markdown, file_refs) VALUES (1, 3, 'b', '[]');
        """
    )
    old.close()

    conn = connect(path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == known_version()
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert store.get_meeting(conn, 1).title == "Kept"
    assert store.latest_summary(conn, 1).body_markdown == "gammelt sammendrag"
    assert store.get_note(conn, 1) == "gammelt notat"
    repo = store.get_repo(conn, 3)
    assert (repo.path, repo.space, repo.index_state, repo.file_count) == ("C:/old/repo", "personal", "new", 0)
    # 013 replaced the unused code_insights table from 001.
    assert conn.execute("SELECT COUNT(*) FROM code_insights").fetchone()[0] == 0
    assert store.search(conn, '"gammelt"*').total == 1
    assert store.check_search_index(conn) == []
    conn.close()


# CLI


def run(deps, *argv):
    out = io.StringIO()
    code = cli.main(list(argv), deps=deps, out=out)
    return code, out.getvalue()


def test_cli_add_list_index_matches_and_remove(tmp_path, monkeypatch, shop, capsys):
    deps = make_deps(tmp_path / "data", monkeypatch)
    code, out = run(deps, "code", "add", str(shop), "--space", "work")
    assert code == 0 and "Linked repo 1 (shop) to the work space." in out and "Indexed repo 1: 6 files" in out

    code, out = run(deps, "code", "list")
    assert code == 0 and "ready" in out and str(shop) in out

    conn = deps.connect()
    meeting = summarized_meeting(conn)
    conn.close()
    code, out = run(deps, "code", "matches", str(meeting.id))
    assert code == 0 and "No matches made yet" in out
    code, out = run(deps, "code", "matches", str(meeting.id), "--refresh")
    assert code == 0 and "src/jobs/runner.rs:1  function retry_failed_jobs" in out
    # Topic text from the summary only when asked for.
    assert "Fix retry" not in out
    code, out = run(deps, "code", "matches", str(meeting.id), "--topics")
    assert "Fix retry of failed jobs" in out

    code, out = run(deps, "code", "index")
    assert code == 0 and "0 new or changed" in out
    code, out = run(deps, "code", "remove", "1")
    assert code == 0 and shop.is_dir()
    code, out = run(deps, "code", "remove", "1")
    assert code == 1 and "no repo 1" in capsys.readouterr().err


def test_the_cli_finishes_a_half_finished_removal(tmp_path, monkeypatch, shop):
    deps = make_deps(tmp_path / "data", monkeypatch)
    conn = deps.connect()
    repo = indexed(conn, shop)
    store.mark_repo_deleting(conn, repo.id)
    conn.close()
    code, out = run(deps, "code", "list")
    assert code == 0 and str(shop) not in out
    conn = deps.connect()
    assert_index_gone(conn)
    conn.close()


def test_cli_add_refuses_a_relative_path(tmp_path, monkeypatch, capsys):
    deps = make_deps(tmp_path / "data", monkeypatch)
    code, _ = run(deps, "code", "add", "relative/repo", "--space", "work")
    assert code == 1 and "full path" in capsys.readouterr().err

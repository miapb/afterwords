"""The copy from before the first test version: made once, before anything opens the database, kept while test
versions are in use, and deleted 30 days after a normal version."""
import io
import json
import shutil
import sqlite3
import time
from datetime import UTC, datetime, timedelta

import pytest

from fakes import make_deps
from meetingnotes import api, backup, cli, daily_copy, restore, store, trial_copy
from meetingnotes.db import safety
from meetingnotes.db.connection import known_version
from test_api import AUTH, TOKEN, client_for
from test_backup import old_database
from test_restore import add_meeting, damage, serve_reason, titles, wait_until_ready

NOW = datetime(2027, 3, 1, 9, 0, tzinfo=UTC)
DAY = timedelta(days=1)
RELEASE, TEST, NEXT_TEST = "0.5.0", "0.6.0-beta.1", "0.6.0-beta.2"


@pytest.fixture
def deps(tmp_path, monkeypatch):
    return make_deps(tmp_path / "data", monkeypatch)


def copies(deps):
    return safety.list_auto_backups(deps.data_dir, safety.TRIAL_PREFIX)


def titles_in(path):
    conn = sqlite3.connect(path)
    try:
        return [row[0] for row in conn.execute("SELECT title FROM meetings ORDER BY id")]
    finally:
        conn.close()


def start(deps, monkeypatch, version):
    """Starts the service as the desktop app of this version does. Gives why it only offers a restore."""
    monkeypatch.setenv(backup.VERSION_ENV, version)
    return serve_reason(deps, monkeypatch)


def test_only_the_first_start_of_a_test_version_copies(deps, monkeypatch):
    add_meeting(deps, "Before")
    assert start(deps, monkeypatch, RELEASE) is None
    assert copies(deps) == []

    assert start(deps, monkeypatch, TEST) is None
    [copy] = copies(deps)
    safety.check_copy(copy.path, known_version())
    add_meeting(deps, "While testing")
    assert start(deps, monkeypatch, TEST) is None
    assert start(deps, monkeypatch, NEXT_TEST) is None

    assert copies(deps) == [copy]
    assert titles_in(copy.path) == ["Before"]


def test_the_copy_is_of_the_database_before_it_is_upgraded(deps, monkeypatch):
    old_database(deps.db_path, monkeypatch)
    assert start(deps, monkeypatch, TEST) is None
    [copy] = copies(deps)
    assert copy.version == 3 and safety.stored_version(copy.path) == 3
    assert safety.stored_version(deps.db_path) == known_version()


def test_the_copies_from_before_upgrades_and_the_daily_ones_do_not_push_it_out(deps, monkeypatch):
    add_meeting(deps, "Before")
    start(deps, monkeypatch, TEST)
    for prefix in (safety.AUTO_PREFIX, safety.DAILY_PREFIX, safety.RETENTION_PREFIX):
        for _ in range(7):
            safety.safety_copy(deps.db_path, known_version(), purpose="a test", prefix=prefix, keep=2)
    assert len(copies(deps)) == 1


def test_it_goes_30_days_after_a_normal_version_is_back(deps):
    add_meeting(deps, "Before")
    trial_copy.before_opening(deps.db_path, TEST)
    assert trial_copy.expires_at(deps.data_dir) is None
    assert trial_copy.prune(deps.data_dir, NOW + 400 * DAY) == 0

    trial_copy.opened(deps.data_dir, "0.6.0", NOW + 10 * DAY)
    trial_copy.opened(deps.data_dir, "0.6.0", NOW + 20 * DAY)
    assert trial_copy.expires_at(deps.data_dir) == NOW + 40 * DAY
    [item] = [i for i in restore.list_items(deps.data_dir, None) if i.kind == "before_test"]
    assert item.expires_at == NOW + 40 * DAY and item.problem is None
    assert trial_copy.prune(deps.data_dir, NOW + 39 * DAY) == 0
    assert trial_copy.prune(deps.data_dir, NOW + 40 * DAY) == 1
    assert copies(deps) == [] and not (deps.data_dir / trial_copy.STATE_NAME).exists()
    assert trial_copy.prune(deps.data_dir, NOW + 41 * DAY) == 0


def test_the_next_round_of_test_versions_gets_a_new_copy(deps):
    add_meeting(deps, "Before")
    trial_copy.before_opening(deps.db_path, TEST)
    trial_copy.opened(deps.data_dir, "0.6.0", NOW + DAY)
    add_meeting(deps, "Between")
    trial_copy.before_opening(deps.db_path, "0.7.0-beta.1")
    [copy] = copies(deps)
    assert titles_in(copy.path) == ["Before", "Between"]
    assert trial_copy.expires_at(deps.data_dir) is None


def test_the_daily_look_deletes_it_while_the_app_is_open(deps, monkeypatch):
    add_meeting(deps, "Before")
    trial_copy.before_opening(deps.db_path, TEST)
    trial_copy.opened(deps.data_dir, "0.6.0", datetime.now(UTC) - (trial_copy.KEEP_DAYS + 1) * DAY)
    assert len(copies(deps)) == 1
    monkeypatch.setattr(daily_copy, "FIRST_LOOK_AFTER_S", 0.0)
    with client_for(deps, daily_copies=True) as client:
        deadline = time.monotonic() + 10
        while client.get("/backup").json()["daily_count"] == 0:
            assert time.monotonic() < deadline
            time.sleep(0.02)
    assert copies(deps) == []


def test_without_a_version_nothing_is_copied_or_noted(deps, monkeypatch):
    add_meeting(deps, "Before")
    monkeypatch.delenv(backup.VERSION_ENV, raising=False)
    assert serve_reason(deps, monkeypatch) is None
    assert copies(deps) == [] and not (deps.data_dir / trial_copy.STATE_NAME).exists()


def test_a_new_install_of_a_test_version_has_nothing_to_go_back_to(deps, monkeypatch):
    assert start(deps, monkeypatch, TEST) is None
    add_meeting(deps, "While testing")
    assert start(deps, monkeypatch, TEST) is None
    assert copies(deps) == []


def test_it_does_not_start_when_the_copy_fails(deps, monkeypatch, capsys):
    old_database(deps.db_path, monkeypatch)
    before = deps.db_path.read_bytes()

    def full(*args):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(safety, "copy_database", full)
    monkeypatch.setenv(backup.VERSION_ENV, TEST)
    assert cli.main(["serve"], deps=deps, out=io.StringIO()) == 1
    last = capsys.readouterr().err.strip().splitlines()[-1]
    assert "a test version first makes a copy of your meetings" in last and "the disk is full" in last
    assert deps.db_path.read_bytes() == before
    assert not (deps.data_dir / trial_copy.STATE_NAME).exists()


def test_a_copy_that_cannot_be_noted_is_not_kept_and_the_next_start_tries_again(deps, monkeypatch):
    add_meeting(deps, "Before")

    def full(*args):
        raise OSError(28, "No space left on device")

    with monkeypatch.context() as patch:
        patch.setattr(trial_copy, "replace_file", full)
        with pytest.raises(safety.UpgradeBackupError, match="the disk is full"):
            trial_copy.before_opening(deps.db_path, TEST)
        assert copies(deps) == []
    assert [p.name for p in deps.data_dir.glob("*.tmp")] == []
    trial_copy.before_opening(deps.db_path, TEST)
    assert len(copies(deps)) == 1


def test_a_damaged_database_is_still_offered_a_restore(deps, monkeypatch):
    add_meeting(deps, "Before")
    safety.safety_copy(deps.db_path, known_version(), purpose="a test")
    damage(deps.db_path)
    assert start(deps, monkeypatch, TEST) == "damaged"


@pytest.mark.parametrize("text", ["", "[]", "garbage", '{"in_use": "yes", "left_at": 7}'])
def test_a_broken_note_is_as_none(deps, text):
    add_meeting(deps, "Before")
    (deps.data_dir / trial_copy.STATE_NAME).write_text(text)
    assert trial_copy.expires_at(deps.data_dir) is None
    trial_copy.before_opening(deps.db_path, TEST)
    [copy] = copies(deps)
    note = deps.data_dir / trial_copy.STATE_NAME
    assert json.loads(note.read_text()) == {"in_use": True}

    # With a copy there it is one that got lost, as after a power cut, and the copy stays.
    note.write_text(text)
    add_meeting(deps, "While testing")
    trial_copy.before_opening(deps.db_path, NEXT_TEST)
    assert copies(deps) == [copy]
    trial_copy.opened(deps.data_dir, RELEASE, NOW)
    assert trial_copy.expires_at(deps.data_dir) == NOW + 30 * DAY


def as_newer(deps):
    """A test version changed how the database is built."""
    conn = sqlite3.connect(deps.db_path)
    conn.execute(f"PRAGMA user_version = {known_version() + 1}")
    conn.close()


def test_a_normal_version_that_cannot_open_the_database_leaves_the_copy_for_the_next_test_version(
    deps, monkeypatch
):
    add_meeting(deps, "Before")
    start(deps, monkeypatch, TEST)
    [copy] = copies(deps)
    add_meeting(deps, "While testing")
    as_newer(deps)
    assert start(deps, monkeypatch, RELEASE) == "newer"
    assert trial_copy.expires_at(deps.data_dir) is None

    # Back to the test version, as the page says.
    trial_copy.before_opening(deps.db_path, NEXT_TEST)
    assert copies(deps) == [copy]
    assert titles_in(copy.path) == ["Before"]


def test_going_back_by_hand_as_the_guide_says(deps, monkeypatch, tmp_path):
    add_meeting(deps, "Before")
    start(deps, monkeypatch, TEST)
    add_meeting(deps, "While testing")
    as_newer(deps)
    aside = tmp_path / "aside"
    aside.mkdir()
    for file in [deps.data_dir / "test-version.json", *deps.data_dir.glob("meetingnotes.db*")]:
        file.rename(aside / file.name)
    [copy] = (deps.data_dir / "backups").glob("meetingnotes.before-test*")
    shutil.copy(copy, deps.data_dir / "meetingnotes.db")
    assert start(deps, monkeypatch, RELEASE) is None
    assert titles(deps) == ["Before"]
    assert trial_copy.expires_at(deps.data_dir) is not None

    # The next round of test versions copies again.
    add_meeting(deps, "Back again")
    assert start(deps, monkeypatch, NEXT_TEST) is None
    [copy] = copies(deps)
    assert titles_in(copy.path) == ["Before", "Back again"]


def test_an_older_version_offers_the_copy_when_the_test_version_changed_the_database(deps, monkeypatch):
    from fastapi.testclient import TestClient

    add_meeting(deps, "Before")
    start(deps, monkeypatch, TEST)
    add_meeting(deps, "While testing")
    as_newer(deps)

    assert start(deps, monkeypatch, RELEASE) == "newer"
    assert safety.stored_version(deps.db_path) == known_version() + 1
    with TestClient(api.create_recovery_app(deps, TOKEN, "newer"), headers=AUTH) as client:
        body = client.get("/restore").json()
        assert body["reason"] == "newer"
        [item] = [i for i in body["items"] if i["kind"] == "before_test"]
        assert client.post("/restore", json={"id": item["id"]}).status_code == 202
        wait_until_ready(client)

    assert start(deps, monkeypatch, RELEASE) is None
    assert titles(deps) == ["Before"]
    # The newer database is not thrown away: the test version could still open it.
    [aside] = [i for i in restore.list_items(deps.data_dir, None) if i.kind == "set_aside"]
    assert aside.problem == restore.NEWER_VERSION
    assert titles_in(aside.path / "meetingnotes.db") == ["Before", "While testing"]


def test_a_backup_says_which_test_version_made_it(monkeypatch):
    monkeypatch.setenv(backup.VERSION_ENV, TEST)
    assert backup.app_version() == TEST


def test_the_command_line_lists_it(deps):
    conn = deps.connect()
    store.create_meeting(conn, title="Before", space="work", engine="ollama")
    conn.close()
    trial_copy.before_opening(deps.db_path, TEST)
    out = io.StringIO()
    assert cli.main(["backup", "--list"], deps=deps, out=out) == 0
    assert "from before the first test version" in out.getvalue()
    assert copies(deps)[0].path.name in out.getvalue()

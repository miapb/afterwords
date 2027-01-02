import io
import json
import shutil
import sqlite3
import threading
import time
from datetime import UTC, datetime, timedelta

import pytest

from fakes import make_deps, queue_wav_meeting
from meetingnotes import app, backup, cli, restore, store
from meetingnotes.config import Settings
from meetingnotes.db import safety
from meetingnotes.db.connection import known_version
from meetingnotes.paths import plain
from test_api import AUTH, TOKEN, client_for
from test_backup import old_database


@pytest.fixture
def deps(tmp_path, monkeypatch):
    return make_deps(tmp_path / "data", monkeypatch)


@pytest.fixture
def target(tmp_path):
    folder = tmp_path / "Backups"
    folder.mkdir()
    return folder


def add_meeting(deps, title, started_at=None):
    conn = deps.connect()
    try:
        meeting, _ = queue_wav_meeting(deps, conn, title=title)
        if started_at:
            conn.execute("UPDATE meetings SET started_at = ? WHERE id = ?", (started_at, meeting.id))
        return meeting.id
    finally:
        conn.close()


def titles(deps):
    conn = sqlite3.connect(deps.db_path)
    try:
        return [r[0] for r in conn.execute("SELECT title FROM meetings ORDER BY id")]
    finally:
        conn.close()


def make_backup(deps, target):
    return backup.run_backup(backup.make_plan(deps.data_dir), deps.data_dir, target).folder


def make_copy(deps, prefix=safety.DAILY_PREFIX):
    return safety.safety_copy(deps.db_path, known_version(), purpose="a test", prefix=prefix)


def item_of(deps, kind, folder=None):
    return next(i for i in restore.list_items(deps.data_dir, folder) if i.kind == kind)


def restore_now(deps, item):
    restore.RestoreRun(item, deps.data_dir).run()
    assert restore.settle(deps.data_dir, apply=True)


def snapshot(folder):
    """Every file under the data folder with its bytes, but for locks and the last result."""
    skip = {restore.RECORD_NAME}
    return {
        p.relative_to(folder).as_posix(): p.read_bytes()
        for p in folder.rglob("*")
        if p.is_file() and p.suffix != ".lock" and p.name not in skip
    }


def damage(path):
    data = bytearray(path.read_bytes())
    data[:4096] = b"\x00" * 4096
    path.write_bytes(data)


def audio_folders(deps):
    return sorted(p.name for p in (deps.data_dir / "audio").iterdir())


# A full backup


def test_a_full_backup_replaces_database_settings_and_audio_and_can_be_undone(deps, target):
    add_meeting(deps, "Kept")
    deps.settings.openai_name = "then"
    deps.settings.save(deps.data_dir)
    make_backup(deps, target)

    second = add_meeting(deps, "Later")
    deps.settings.openai_name = "now"
    deps.settings.save(deps.data_dir)

    restore_now(deps, item_of(deps, "full", target))
    assert titles(deps) == ["Kept"] and audio_folders(deps) == ["1"]
    assert Settings.load(deps.data_dir).openai_name == "then"
    assert not (deps.data_dir / restore.INCOMING_NAME).exists()
    assert not (deps.data_dir / restore.PENDING_NAME).exists()

    aside = item_of(deps, "set_aside")
    assert aside.problem is None and aside.contents == "everything"
    assert aside.expires_at - aside.created_at == timedelta(days=30)

    restore_now(deps, aside)
    assert titles(deps) == ["Kept", "Later"] and audio_folders(deps) == ["1", str(second)]
    assert Settings.load(deps.data_dir).openai_name == "now"
    # The undo can be undone, and the folder it used is gone.
    assert not aside.path.exists()
    assert [i.kind for i in restore.list_items(deps.data_dir, None)] == ["set_aside"]


def test_the_backup_folder_chosen_now_stays(deps, target):
    add_meeting(deps, "Kept")
    make_backup(deps, target)
    deps.settings.backup_dir, deps.settings.backup_every_days = str(target), 1
    deps.settings.save(deps.data_dir)
    restore_now(deps, item_of(deps, "full", target))
    settings = Settings.load(deps.data_dir)
    assert (settings.backup_dir, settings.backup_every_days) == (str(target), 1)


@pytest.mark.parametrize(("then", "now"), [("soniox", "this_pc"), ("this_pc", "soniox")])
def test_a_restore_and_its_undo_never_change_where_the_sound_goes(deps, target, then, now):
    deps.settings.transcription = then
    deps.settings.save(deps.data_dir)
    add_meeting(deps, "Kept")
    make_backup(deps, target)
    deps.settings.transcription = now
    deps.settings.save(deps.data_dir)
    restore_now(deps, item_of(deps, "full", target))
    assert Settings.load(deps.data_dir).transcription == now
    deps.settings.transcription = then
    deps.settings.save(deps.data_dir)
    restore_now(deps, item_of(deps, "set_aside"))
    assert Settings.load(deps.data_dir).transcription == then


def test_going_back_to_this_pc_after_the_restore_was_prepared_counts(deps, target):
    add_meeting(deps, "Kept")
    make_backup(deps, target)
    deps.settings.transcription = "soniox"
    deps.settings.save(deps.data_dir)
    restore.RestoreRun(item_of(deps, "full", target), deps.data_dir).run()
    deps.settings.transcription = "this_pc"
    deps.settings.save(deps.data_dir)
    assert restore.settle(deps.data_dir, apply=True)
    assert Settings.load(deps.data_dir).transcription == "this_pc"


def chosen(deps, **settings):
    for name, value in settings.items():
        setattr(deps.settings, name, value)
    deps.settings.save(deps.data_dir)


def sent_to(deps):
    return restore.read_records(deps.data_dir)[0]["now_sent_to"]


def test_a_restore_says_when_summaries_go_to_another_service(deps, target):
    add_meeting(deps, "Kept")
    chosen(deps, default_engine="openai", openai_base_url="https://api.example.com/v1", openai_name="Example")
    make_backup(deps, target)
    restore_now(deps, item_of(deps, "full", target))
    assert sent_to(deps) is None  # the same as before

    chosen(deps, default_engine="ollama")
    restore_now(deps, item_of(deps, "full", target))
    assert sent_to(deps) == "Example (api.example.com)"


def test_a_restore_says_nothing_of_a_service_on_this_pc_or_without_an_address(deps, tmp_path):
    add_meeting(deps, "Kept")
    for number, before in enumerate(({"default_engine": "ollama"}, {"default_engine": "openai"})):
        folder = tmp_path / f"backups-{number}"
        folder.mkdir()
        chosen(deps, **before)
        make_backup(deps, folder)
        chosen(deps, default_engine="claude_api")
        restore_now(deps, item_of(deps, "full", folder))
        assert sent_to(deps) is None


def test_the_service_in_use_when_the_restore_is_put_in_place_counts(deps, target):
    add_meeting(deps, "Kept")
    chosen(deps, default_engine="claude_api")
    make_backup(deps, target)
    restore.RestoreRun(item_of(deps, "full", target), deps.data_dir).run()
    chosen(deps, default_engine="ollama")  # while the restore waits for the app to start again
    assert restore.settle(deps.data_dir, apply=True)
    assert sent_to(deps) == "Anthropic (api.anthropic.com)"

    restore_now(deps, item_of(deps, "set_aside"))  # the undo, back to this PC
    assert sent_to(deps) is None
    restore_now(deps, item_of(deps, "set_aside"))
    assert sent_to(deps) == "Anthropic (api.anthropic.com)"


def test_the_api_names_the_service_until_another_one_is_chosen(deps, target):
    add_meeting(deps, "Kept")
    chosen(deps, default_engine="openai", openai_base_url="https://api.example.com/v1", openai_name="Example")
    make_backup(deps, target)
    chosen(deps, default_engine="ollama")
    restore_now(deps, item_of(deps, "full", target))
    deps.settings = Settings.load(deps.data_dir)  # as at the next start
    with client_for(deps) as client:
        def named():
            return client.get("/restore").json()["last"]["now_sent_to"]

        assert named() == "Example (api.example.com)"
        deps.settings.openai_name = "Another name"
        assert named() == "Another name (api.example.com)"
        deps.settings.default_engine = "ollama"
        assert named() is None
        deps.settings.default_engine = "claude_api"
        assert named() is None

    record = restore.read_records(deps.data_dir)[0]
    del record["now_sent_to"]  # as an older version wrote it
    restore.remember(deps.data_dir, last=record)
    with client_for(deps) as client:
        assert client.get("/restore").json()["last"]["now_sent_to"] is None


def test_a_database_copy_changes_no_service(deps):
    add_meeting(deps, "Kept")
    make_copy(deps)
    chosen(deps, default_engine="openai", openai_base_url="https://api.example.com/v1")
    restore_now(deps, item_of(deps, "daily"))
    assert sent_to(deps) is None


def test_an_older_backup_does_not_turn_speaker_labels_on_again(deps, target):
    add_meeting(deps, "Kept")
    # As written before 0.4.0: labels off, whether or not anyone had chosen it.
    old = '{"label_speakers_default": false, "openai_name": "then"}'
    (deps.data_dir / backup.SETTINGS_NAME).write_text(old, encoding="utf-8")
    make_backup(deps, target)

    deps.settings.label_speakers_default = False
    deps.settings.save(deps.data_dir)
    restore_now(deps, item_of(deps, "full", target))
    settings = Settings.load(deps.data_dir)
    assert (settings.openai_name, settings.label_speakers_default) == ("then", False)


def test_a_backup_is_found_by_its_parent_or_its_own_folder(deps, target):
    add_meeting(deps, "Kept")
    folder = make_backup(deps, target)
    (target / "holiday pictures").mkdir()
    assert [plain(i.path) for i in restore.list_items(deps.data_dir, target)] == [str(folder)]
    renamed = folder.rename(target / "before the move")
    assert [plain(i.path) for i in restore.list_items(deps.data_dir, renamed)] == [str(renamed)]


@pytest.mark.parametrize(
    ("spoil", "words"),
    [
        (lambda f: (f / "audio/1/mic.wav").write_bytes(b"other"), "audio/1/mic.wav has changed"),
        (lambda f: (f / "audio/1/mic.wav").unlink(), "audio/1/mic.wav is missing"),
        (lambda f: (f / "meetingnotes.db").unlink(), "meetingnotes.db is missing"),
    ],
)
def test_a_spoiled_backup_is_refused_and_nothing_changes(deps, target, spoil, words):
    add_meeting(deps, "Kept")
    folder = make_backup(deps, target)
    spoil(folder)
    before = snapshot(deps.data_dir)
    with pytest.raises(restore.RestoreFailed, match=words):
        restore.RestoreRun(item_of(deps, "full", target), deps.data_dir).run()
    assert snapshot(deps.data_dir) == before
    assert words in restore.read_records(deps.data_dir)[1]["error"]


@pytest.mark.parametrize(
    "path", ["../evil.db", "audio/1/../../x.wav", "C:/x", "models/x.bin", "audio/1/notes.txt"]
)
def test_a_backup_that_lists_other_files_is_refused(deps, target, path):
    add_meeting(deps, "Kept")
    folder = make_backup(deps, target)
    manifest = json.loads((folder / backup.MANIFEST_NAME).read_text())
    manifest["files"].append({"path": path, "bytes": 0, "sha256": ""})
    (folder / backup.MANIFEST_NAME).write_text(json.dumps(manifest))
    with pytest.raises(restore.RestoreFailed, match="not the app's"):
        restore.RestoreRun(item_of(deps, "full", target), deps.data_dir).run()


def test_a_database_that_fails_its_check_is_refused_even_when_the_hash_matches(deps, target):
    add_meeting(deps, "Kept")
    folder = make_backup(deps, target)
    damage(folder / "meetingnotes.db")
    manifest = json.loads((folder / backup.MANIFEST_NAME).read_text())
    digest, size = backup._hash(folder / "meetingnotes.db")
    for entry in manifest["files"]:
        if entry["path"] == "meetingnotes.db":
            entry.update(bytes=size, sha256=digest)
    (folder / backup.MANIFEST_NAME).write_text(json.dumps(manifest))
    with pytest.raises(restore.RestoreFailed, match="does not pass the check"):
        restore.RestoreRun(item_of(deps, "full", target), deps.data_dir).run()
    assert titles(deps) == ["Kept"]


def test_a_backup_from_a_newer_version_says_so(deps, target):
    add_meeting(deps, "Kept")
    folder = make_backup(deps, target)
    manifest = json.loads((folder / backup.MANIFEST_NAME).read_text())
    manifest["schema_version"] = known_version() + 1
    (folder / backup.MANIFEST_NAME).write_text(json.dumps(manifest))
    item = item_of(deps, "full", target)
    assert "newer version" in item.problem
    with pytest.raises(restore.RestoreRefused, match="newer version"):
        restore.RestoreRun(item, deps.data_dir)


def test_not_enough_space_is_refused_first(deps, target, monkeypatch):
    add_meeting(deps, "Kept")
    make_backup(deps, target)
    usage = type("Usage", (), {"free": 10, "total": 10**9, "used": 0})
    monkeypatch.setattr(restore.shutil, "disk_usage", lambda path: usage)
    with pytest.raises(restore.RestoreRefused, match="not enough free space"):
        restore.RestoreRun(item_of(deps, "full", target), deps.data_dir)
    assert not (deps.data_dir / restore.INCOMING_NAME).exists()


def test_audio_paths_follow_the_data_folder_of_this_pc(deps, target, tmp_path, monkeypatch):
    add_meeting(deps, "Kept")
    make_backup(deps, target)
    other = make_deps(tmp_path / "other pc", monkeypatch)
    restore_now(other, item_of(other, "full", target))
    conn = other.connect()
    assert store.get_meeting(conn, 1).audio_dir == str(other.audio_dir_for(1))
    conn.close()


# The app's own copies


def test_an_own_copy_keeps_settings_and_the_audio_of_the_meetings_it_knows(deps):
    first = add_meeting(deps, "Kept", "2026-01-01T09:00:00+00:00")
    make_copy(deps)
    second = add_meeting(deps, "Later")
    restore_now(deps, item_of(deps, "daily"))
    assert titles(deps) == ["Kept"] and audio_folders(deps) == [str(first)]
    # What the first start does must not delete the newer recording.
    cli._maintain(deps, recover=True)
    aside = item_of(deps, "set_aside")
    assert (aside.path / "audio" / str(second) / "mic.wav").is_file()
    restore_now(deps, aside)
    assert titles(deps) == ["Kept", "Later"] and audio_folders(deps) == [str(first), str(second)]


def test_the_undo_of_an_own_copy_leaves_the_settings_alone(deps):
    add_meeting(deps, "Kept")
    chosen(deps, transcription="soniox", openai_name="now")
    make_copy(deps)
    restore_now(deps, item_of(deps, "daily"))
    before = (deps.data_dir / "settings.json").read_bytes()
    restore_now(deps, item_of(deps, "set_aside"))
    assert (deps.data_dir / "settings.json").read_bytes() == before


def test_audio_of_another_meeting_with_the_same_id_is_set_aside(deps):
    add_meeting(deps, "Old", "2026-01-01T09:00:00+00:00")
    make_copy(deps)
    conn = deps.connect()
    app.delete_meeting(deps, conn, store.get_meeting(conn, 1))
    conn.close()
    assert add_meeting(deps, "New", "2026-02-02T09:00:00+00:00") == 1
    restore_now(deps, item_of(deps, "daily"))
    assert titles(deps) == ["Old"] and audio_folders(deps) == []


def test_a_copy_from_an_older_version_is_brought_up_to_date_before_the_swap(deps, monkeypatch):
    add_meeting(deps, "Now")
    folder = safety.auto_folder(deps.data_dir)
    folder.mkdir()
    old_database(folder / "meetingnotes.v3.20260301T080000Z.db", monkeypatch)
    overwrites, migrate = [], restore.migrate

    def watched(conn, **options):
        overwrites.append(conn.execute("PRAGMA secure_delete").fetchone()[0])
        return migrate(conn, **options)

    monkeypatch.setattr(restore, "migrate", watched)
    restore_now(deps, item_of(deps, "upgrade"))
    assert titles(deps) == ["Budget"]
    conn = sqlite3.connect(deps.db_path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == known_version()
    # It is written anew at the next start.
    assert overwrites == [1] and conn.execute("SELECT rewrite FROM tidy").fetchone()[0] == 1
    conn.close()


def test_the_rule_that_deletes_old_meetings_is_turned_off_and_an_undo_turns_it_on_again(deps):
    add_meeting(deps, "Kept")
    make_copy(deps, safety.RETENTION_PREFIX)
    deps.settings.delete_after_days = 60
    deps.settings.save(deps.data_dir)
    restore_now(deps, item_of(deps, "retention"))
    assert Settings.load(deps.data_dir).delete_after_days is None
    assert restore.read_records(deps.data_dir)[0]["delete_rule_off"] is True
    restore_now(deps, item_of(deps, "set_aside"))
    assert Settings.load(deps.data_dir).delete_after_days == 60


# A swap that is cut off


class PowerCut(BaseException):
    pass


@pytest.mark.parametrize("moves", range(0, 9))
def test_a_swap_cut_off_at_any_move_loses_nothing(deps, target, monkeypatch, moves):
    add_meeting(deps, "Kept")
    deps.settings.save(deps.data_dir)
    make_backup(deps, target)
    add_meeting(deps, "Later")
    restore.RestoreRun(item_of(deps, "full", target), deps.data_dir).run()
    before = snapshot(deps.data_dir)

    real, count = restore._move, 0

    def cut(source, goal, rel):
        nonlocal count
        if count == moves:
            raise PowerCut
        count += 1
        real(source, goal, rel)

    # Out: database, settings and two audio folders; in: database, settings and one audio folder.
    with monkeypatch.context() as patch:
        patch.setattr(restore, "_move", cut)
        if moves < 7:
            with pytest.raises(PowerCut):
                restore.settle(deps.data_dir, apply=True)
        else:
            assert restore.settle(deps.data_dir, apply=True)
            return

    # A command that is not the service only puts the data back.
    copy = deps.data_dir.with_name("copy")
    shutil.copytree(deps.data_dir, copy)
    assert restore.settle(copy, apply=False) is False
    after = snapshot(copy)
    pending = json.loads(after.pop(restore.PENDING_NAME))
    before.pop(restore.PENDING_NAME)
    assert after == before and pending["state"] == "ready"

    # The service then finishes the restore.
    assert restore.settle(deps.data_dir, apply=True)
    assert titles(deps) == ["Kept"] and audio_folders(deps) == ["1"]


@pytest.mark.parametrize("kind", ["full", "daily"])
def test_changes_a_crash_left_in_the_write_ahead_log_do_not_stop_the_swap(deps, target, kind):
    add_meeting(deps, "Kept")
    make_backup(deps, target)
    make_copy(deps)
    # The files as a killed process leaves them: the last change only in the -wal file.
    conn = deps.connect()
    conn.execute("UPDATE meetings SET title = 'Changed'")
    files = [deps.data_dir / name for name in restore.DATABASE_FILES]
    left = {p.name: p.read_bytes() for p in files if p.exists()}
    conn.close()
    assert f"{restore.DB_NAME}-wal" in left
    for name, data in left.items():
        (deps.data_dir / name).write_bytes(data)

    restore_now(deps, item_of(deps, kind, target))
    assert titles(deps) == ["Kept"]
    restore_now(deps, item_of(deps, "set_aside"))
    assert titles(deps) == ["Changed"]


def test_a_file_in_use_takes_the_swap_back_and_says_so(deps, target, monkeypatch):
    add_meeting(deps, "Kept")
    make_backup(deps, target)
    add_meeting(deps, "Later")
    before = snapshot(deps.data_dir)
    restore.RestoreRun(item_of(deps, "full", target), deps.data_dir).run()
    real = restore.os.rename

    def busy(old, new):
        if str(old).endswith("2") and "before-restore" in str(new):
            raise PermissionError("in use")
        real(old, new)

    monkeypatch.setattr(restore, "MOVE_TRIES", 1)
    monkeypatch.setattr(restore.os, "rename", busy)
    assert restore.settle(deps.data_dir, apply=True) is False
    assert snapshot(deps.data_dir) == before
    assert "another program is using a file" in restore.read_records(deps.data_dir)[1]["error"]


def test_a_swap_that_cannot_be_taken_back_keeps_the_database_closed(deps, target, monkeypatch, capsys):
    add_meeting(deps, "Kept")
    make_backup(deps, target)
    restore.RestoreRun(item_of(deps, "full", target), deps.data_dir).run()
    real = restore.os.rename

    def one_way(old, new):
        # The database goes out, and then nothing moves any more.
        if deps.db_path.exists():
            return real(old, new)
        raise PermissionError("in use")

    with monkeypatch.context() as patch:
        patch.setattr(restore, "MOVE_TRIES", 1)
        patch.setattr(restore.os, "rename", one_way)
        assert cli.main(["serve"], deps=deps, out=io.StringIO()) == 1
        assert "could not be put back yet" in capsys.readouterr().err
        assert cli.main(["list"], deps=deps, out=io.StringIO()) == 1
        # Above all, no new empty database.
        assert not deps.db_path.exists()
    assert restore.settle(deps.data_dir, apply=True)
    assert titles(deps) == ["Kept"]


def test_a_worker_that_still_runs_stops_the_swap(deps, target, monkeypatch):
    add_meeting(deps, "Kept")
    make_backup(deps, target)
    add_meeting(deps, "Later")
    restore.RestoreRun(item_of(deps, "full", target), deps.data_dir).run()
    monkeypatch.setattr(restore, "LOCK_WAIT_S", 0.0)
    lock = deps.worker_lock()
    assert lock.acquire()
    try:
        assert restore.settle(deps.data_dir, apply=True) is False
    finally:
        lock.release()
    assert titles(deps) == ["Kept", "Later"]
    assert not (deps.data_dir / restore.PENDING_NAME).exists()
    assert not (deps.data_dir / restore.INCOMING_NAME).exists()


def test_what_an_interrupted_copy_left_goes_at_the_next_start(deps):
    leftover = deps.data_dir / restore.INCOMING_NAME / "audio"
    leftover.mkdir(parents=True)
    restore.settle(deps.data_dir, apply=False)
    assert leftover.exists()
    restore.settle(deps.data_dir, apply=True)
    assert not (deps.data_dir / restore.INCOMING_NAME).exists()


def test_a_backup_and_a_restore_never_run_together(deps, target):
    add_meeting(deps, "Kept")
    make_backup(deps, target)
    run = restore.RestoreRun(item_of(deps, "full", target), deps.data_dir)
    with pytest.raises(backup.BackupBusy):
        backup.BackupRun(backup.make_plan(deps.data_dir), deps.data_dir, target)
    run.run()
    with pytest.raises(restore.RestoreRefused, match="already waiting"):
        restore.RestoreRun(item_of(deps, "full", target), deps.data_dir)


def delete_after(deps, meeting_id=1):
    conn = sqlite3.connect(deps.db_path)
    try:
        return conn.execute(
            "SELECT audio_delete_after FROM meetings WHERE id = ?", (meeting_id,)
        ).fetchone()[0]
    finally:
        conn.close()


def set_delete_after(deps, value):
    conn = deps.connect()
    conn.execute("UPDATE meetings SET audio_delete_after = ?", (value,))
    conn.close()


def test_audio_that_comes_back_is_not_deleted_at_the_same_start(deps, target):
    add_meeting(deps, "Kept")
    set_delete_after(deps, "2026-01-01T00:00:00+00:00")
    make_backup(deps, target)
    restore_now(deps, item_of(deps, "full", target))
    cli._maintain(deps, recover=True)
    assert (deps.audio_dir_for(1) / "mic.wav").is_file()
    in_a_day = datetime.now(UTC) + timedelta(hours=24)
    assert abs(datetime.fromisoformat(delete_after(deps)) - in_a_day) < timedelta(minutes=5)

    # The same for an undo after the time of its audio has passed.
    set_delete_after(deps, "2026-01-01T00:00:00+00:00")
    restore_now(deps, item_of(deps, "full", target))
    restore_now(deps, item_of(deps, "set_aside"))
    cli._maintain(deps, recover=True)
    assert (deps.audio_dir_for(1) / "mic.wav").is_file()


def test_an_undo_that_was_cancelled_after_an_upgrade_still_works(deps, target, monkeypatch):
    add_meeting(deps, "Kept")
    make_backup(deps, target)
    add_meeting(deps, "Later")
    restore_now(deps, item_of(deps, "full", target))
    # As if an older version of the app had set it aside.
    aside = item_of(deps, "set_aside")
    for file in aside.path.glob("meetingnotes.db*"):
        file.unlink()
    old_database(aside.path / "meetingnotes.db", monkeypatch)
    old = restore._version(aside.path / "meetingnotes.db")
    assert old < known_version()
    info = json.loads((aside.path / restore.ASIDE_INFO_NAME).read_text())
    info["schema_version"] = old
    (aside.path / restore.ASIDE_INFO_NAME).write_text(json.dumps(info))

    restore.RestoreRun(item_of(deps, "set_aside"), deps.data_dir).run()
    restore.cancel(deps.data_dir)
    restore_now(deps, item_of(deps, "set_aside"))


# What was set aside, and audio without a meeting


def test_set_aside_data_goes_after_thirty_days(deps, target):
    add_meeting(deps, "Kept")
    make_backup(deps, target)
    restore_now(deps, item_of(deps, "full", target))
    now = datetime.now(UTC)
    assert restore.prune_set_aside(deps.data_dir, now + timedelta(days=29)) == 0
    assert restore.prune_set_aside(deps.data_dir, now + timedelta(days=31)) == 1
    assert restore.list_items(deps.data_dir, None) == []


def test_audio_of_a_meeting_the_database_lost_is_set_aside_not_deleted(deps):
    add_meeting(deps, "Lost")
    deps.db_path.unlink()
    for end in ("-wal", "-shm"):
        deps.db_path.with_name(deps.db_path.name + end).unlink(missing_ok=True)
    cli._maintain(deps, recover=True)
    assert audio_folders(deps) == []
    [aside] = restore.list_items(deps.data_dir, None)
    assert (aside.path / "audio/1/mic.wav").is_file() and "belong to no meeting" in aside.problem
    # Nothing more to do at the next start.
    cli._maintain(deps, recover=True)
    assert len(restore.list_items(deps.data_dir, None)) == 1


def test_audio_that_is_just_being_imported_is_not_set_aside(deps, monkeypatch):
    add_meeting(deps, "Kept")
    importing = deps.connect()
    importing.execute("BEGIN IMMEDIATE")
    meeting = store.create_meeting(
        importing, title="Import", space="work", engine="ollama", label_speakers=False
    )
    folder = deps.audio_dir_for(meeting.id)
    folder.mkdir(parents=True)
    (folder / "system.wav").write_bytes(b"x")
    # The import is saved a moment after the worker has found its folder.
    found = restore._audio_ids

    def found_too_early(data_dir):
        ids = found(data_dir)
        saved.start()
        return ids

    saved = threading.Timer(0.3, importing.execute, ["COMMIT"])
    monkeypatch.setattr(restore, "_audio_ids", found_too_early)
    cli._maintain(deps, recover=False)
    saved.join()
    importing.close()
    assert (folder / "system.wav").is_file()
    assert restore.list_items(deps.data_dir, None) == []


def test_a_busy_database_does_not_stop_the_start_or_move_audio(deps, monkeypatch):
    add_meeting(deps, "Kept")
    folder = deps.data_dir / "audio" / "7"
    folder.mkdir(parents=True)
    (folder / "mic.wav").write_bytes(b"x")
    connect = deps.connect

    def impatient():
        conn = connect()
        conn.execute("PRAGMA busy_timeout = 50")
        return conn

    monkeypatch.setattr(deps, "connect", impatient)
    writing = connect()
    writing.execute("BEGIN IMMEDIATE")
    cli._maintain(deps, recover=False)
    assert (folder / "mic.wav").is_file()
    writing.execute("ROLLBACK")
    writing.close()
    cli._maintain(deps, recover=False)
    assert not folder.exists()


def test_audio_of_a_deleted_meeting_that_is_still_in_use_is_not_kept(deps, monkeypatch):
    folder = deps.data_dir / "audio" / "7"
    folder.mkdir(parents=True)
    (folder / "mic.wav").write_bytes(b"x")
    mark = folder.with_name("7.deleted")
    mark.touch()

    def in_use(audio_dir):
        raise PermissionError("in use")

    with monkeypatch.context() as patch:
        patch.setattr(app, "delete_audio", in_use)
        cli._maintain(deps, recover=True)
    assert mark.exists() and folder.exists()
    assert restore.list_items(deps.data_dir, None) == []
    cli._maintain(deps, recover=True)
    assert not mark.exists() and not (folder / "mic.wav").exists()


def test_a_mark_left_from_a_deleted_meeting_does_not_reach_a_new_one_with_its_id(deps):
    meeting_id = add_meeting(deps, "New")
    mark = deps.data_dir / "audio" / f"{meeting_id}.deleted"
    mark.touch()
    conn = deps.connect()
    assert app.delete_orphan_audio(deps, conn) == 0
    conn.close()
    assert not mark.exists() and (deps.audio_dir_for(meeting_id) / "mic.wav").is_file()


# A database that cannot be opened


def serve_reason(deps, monkeypatch):
    seen = {}
    monkeypatch.setattr("meetingnotes.api.serve", lambda deps, **kwargs: seen.update(kwargs))
    assert cli.main(["serve"], deps=deps, out=io.StringIO()) == 0
    return seen["recovery"]


def test_a_sound_database_starts_as_usual(deps, monkeypatch):
    assert serve_reason(deps, monkeypatch) is None  # a new install
    add_meeting(deps, "Kept")
    make_copy(deps)
    assert serve_reason(deps, monkeypatch) is None


def test_a_damaged_database_is_restored_from_the_recovery_service(deps, monkeypatch):
    from fastapi.testclient import TestClient

    from meetingnotes import api

    add_meeting(deps, "Kept")
    make_copy(deps)
    damage(deps.db_path)
    broken = deps.db_path.read_bytes()
    assert serve_reason(deps, monkeypatch) == "damaged"
    assert deps.db_path.read_bytes() == broken

    recovery = api.create_recovery_app(deps, TOKEN, "damaged")
    assert TestClient(recovery).get("/restore").status_code == 401
    with TestClient(recovery, headers=AUTH) as client:
        assert client.get("/health").json()["status"] == "recovery"
        assert client.get("/events/state").json()["recording"]["active"] is False
        body = client.get("/restore").json()
        assert body["reason"] == "damaged"
        [item] = body["items"]
        assert client.post("/restore", json={"id": item["id"]}).status_code == 202
        wait_until_ready(client)

    assert serve_reason(deps, monkeypatch) is None
    assert titles(deps) == ["Kept"]
    [aside] = [i for i in restore.list_items(deps.data_dir, None) if i.kind == "set_aside"]
    assert "damaged" in aside.problem and (aside.path / "meetingnotes.db").read_bytes() == broken


def test_damage_in_a_part_the_start_does_not_read_is_found(deps, monkeypatch):
    add_meeting(deps, "Kept")
    conn = deps.connect()
    page = conn.execute("SELECT rootpage FROM sqlite_schema WHERE name = 'templates'").fetchone()[0]
    size = conn.execute("PRAGMA page_size").fetchone()[0]
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.close()
    data = bytearray(deps.db_path.read_bytes())
    data[(page - 1) * size:page * size] = b"\xff" * size
    deps.db_path.write_bytes(data)
    assert serve_reason(deps, monkeypatch) == "damaged"


def test_a_damaged_old_database_is_recognised_when_the_upgrade_copy_fails(deps, monkeypatch):
    old_database(deps.db_path, monkeypatch)
    data = bytearray(deps.db_path.read_bytes())
    # Page 2 onward: the header and the version stay readable.
    data[4096:] = b"\xff" * (len(data) - 4096)
    deps.db_path.write_bytes(data)
    assert serve_reason(deps, monkeypatch) == "damaged"


@pytest.mark.parametrize("empty_file", [False, True])
def test_a_database_that_is_gone_is_not_replaced_by_an_empty_one(deps, monkeypatch, capsys, empty_file):
    add_meeting(deps, "Kept")
    make_copy(deps)
    deps.db_path.unlink()
    if empty_file:
        deps.db_path.touch()
    assert serve_reason(deps, monkeypatch) == "missing"
    assert cli.main(["list"], deps=deps, out=io.StringIO()) == 1
    assert "the database is gone" in capsys.readouterr().err
    assert not deps.db_path.exists() or deps.db_path.stat().st_size == 0


def test_starting_without_meetings_sets_the_damaged_data_aside(deps, monkeypatch):
    add_meeting(deps, "Lost")
    make_copy(deps)
    damage(deps.db_path)
    restore.prepare_empty(deps.data_dir)
    assert serve_reason(deps, monkeypatch) is None
    assert titles(deps) == []
    aside = item_of(deps, "set_aside")
    assert (aside.path / "audio/1/mic.wav").is_file() and (aside.path / "meetingnotes.db").is_file()
    assert serve_reason(deps, monkeypatch) is None


def test_other_database_errors_are_not_taken_for_damage(deps, monkeypatch):
    def locked(*args, **kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(cli, "_maintain", locked)
    with pytest.raises(sqlite3.OperationalError):
        cli.main(["serve"], deps=deps, out=io.StringIO())


# The API


def wait_until_ready(client, seconds=10.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        body = client.get("/restore").json()
        if body["running"] is None or body["running"]["phase"] == "ready":
            return body
        time.sleep(0.02)
    raise AssertionError("the restore did not get ready")


def test_the_api_lists_prepares_and_cancels(deps, target):
    add_meeting(deps, "Kept")
    folder = make_backup(deps, target)
    with client_for(deps) as client:
        assert client.get("/restore").json()["items"] == []
        body = client.get("/restore", params={"folder": str(target)}).json()
        [item] = body["items"]
        assert (item["kind"], item["contents"], item["path"]) == ("full", "everything", str(folder))
        assert client.get("/restore", params={"folder": "relative"}).status_code == 422
        gone = client.get("/restore", params={"folder": str(target / "nope")}).json()
        assert "does not exist" in gone["folder_problem"]

        choice = {"id": item["id"], "folder": str(target)}
        assert client.post("/restore", json=choice | {"id": "full:../data"}).status_code == 404
        assert client.post("/restore", json=choice).status_code == 202
        assert wait_until_ready(client)["running"]["phase"] == "ready"
        # Nothing new may start: it would be set aside with the rest.
        assert client.post("/restore", json=choice).status_code == 409
        assert client.post("/recording/start").status_code == 409
        assert client.post("/backup").status_code == 409
        assert client.delete("/restore").json()["running"] is None
        assert client.post("/recording/start").status_code == 200
        recording = client.post("/restore", json=choice)
        assert recording.status_code == 409 and "Stop the recording" in recording.json()["detail"]
        client.post("/recording/stop")
        assert client.post("/restore/empty").status_code == 409


def test_the_api_shows_the_last_restore_and_its_undo(deps, target):
    add_meeting(deps, "Kept")
    make_backup(deps, target)
    restore_now(deps, item_of(deps, "full", target))
    with client_for(deps) as client:
        body = client.get("/restore").json()
        assert body["last"]["kind"] == "full" and body["last"]["undo_id"] == body["items"][0]["id"]
        shutil.rmtree(item_of(deps, "set_aside").path)
        assert client.get("/restore").json()["last"]["undo_id"] is None


def test_damage_found_while_working_is_reported_in_plain_words(deps, monkeypatch):
    with client_for(deps) as client:
        assert client.get("/backup").json()["damaged"] is False

        def broken(*args, **kwargs):
            exc = sqlite3.DatabaseError("database disk image is malformed")
            exc.sqlite_errorcode = sqlite3.SQLITE_CORRUPT
            raise exc

        monkeypatch.setattr(store, "get_meeting", broken)
        answer = client.get("/meetings/1")
        assert answer.status_code == 500 and "Restore a backup" in answer.json()["detail"]
        assert client.get("/backup").json()["damaged"] is True

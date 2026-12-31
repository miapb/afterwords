import errno
import hashlib
import json
import logging
import os
import sqlite3
import sys
import threading

import pytest

from fakes import SECRET_SPEECH, make_deps, write_wav
from meetingnotes import backup, cli, store
from meetingnotes.config import Settings
from meetingnotes.db import safety
from meetingnotes.db.connection import connect, known_version, migrate

LATEST = known_version()


def old_database(path, monkeypatch, version=3):
    """A database at an earlier schema version, holding one meeting."""
    import meetingnotes.db.connection as connection

    files = connection.resources.files

    class UpTo:
        def __init__(self, root):
            self.root = root

        def iterdir(self):
            files = self.root.iterdir()
            return [f for f in files if not f.name.endswith(".sql") or int(f.name[:3]) <= version]

    old = sqlite3.connect(path, isolation_level=None)
    with monkeypatch.context() as patch:
        patch.setattr(connection.resources, "files", lambda name: UpTo(files(name)))
        assert migrate(old) == version
    old.execute(
        "INSERT INTO meetings (id, title, started_at, space, status, engine)"
        " VALUES (1, 'Budget', '2026-03-02T09:00:00+00:00', 'work', 'done', 'ollama')"
    )
    old.close()
    return path


def version_of(path):
    conn = sqlite3.connect(path)
    try:
        return conn.execute("PRAGMA user_version").fetchone()[0]
    finally:
        conn.close()


def contents(path):
    # Not the bytes: opening switches the file to WAL mode, which changes its header and nothing else.
    conn = sqlite3.connect(path)
    try:
        return list(conn.iterdump())
    finally:
        conn.close()


# Before an upgrade


def test_an_old_database_is_copied_and_checked_before_it_is_upgraded(tmp_path, monkeypatch):
    path = old_database(tmp_path / "meetingnotes.db", monkeypatch)
    seen = []
    real_check = safety.check_copy

    def check(copy, version):
        # The copy is checked while the database is still at its old version.
        seen.append((version, version_of(path)))
        real_check(copy, version)

    monkeypatch.setattr(safety, "check_copy", check)
    conn = connect(path)
    conn.close()

    assert seen == [(3, 3)]
    [copy] = safety.list_auto_backups(tmp_path)
    assert safety.AUTO_NAME.match(copy.path.name) and copy.path.name.startswith("meetingnotes.v3.")
    assert copy.version == 3 and version_of(path) == LATEST
    restored = sqlite3.connect(copy.path)
    assert restored.execute("SELECT title FROM meetings").fetchone()[0] == "Budget"
    assert restored.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
    restored.close()
    assert [p.name for p in (tmp_path / "backups").iterdir()] == [copy.path.name]


def test_a_new_database_and_a_current_one_get_no_copy(tmp_path):
    connect(tmp_path / "meetingnotes.db").close()
    connect(tmp_path / "meetingnotes.db").close()
    assert not (tmp_path / "backups").exists()


def test_only_the_newest_five_of_our_copies_are_kept(tmp_path, monkeypatch):
    folder = tmp_path / "backups"
    folder.mkdir()
    for day in range(1, 7):
        (folder / f"meetingnotes.v2.202601{day:02d}T090000Z.db").write_bytes(b"x")
    keep = [
        "notes.txt", "meetingnotes.db", "meetingnotes.v2.old.db", "meetingnotes.v2.20260101T090000Z.db.bak",
    ]
    for name in keep:
        (folder / name).write_bytes(b"x")
    old_database(tmp_path / "meetingnotes.db", monkeypatch)

    connect(tmp_path / "meetingnotes.db").close()

    ours = sorted(p.name for p in folder.iterdir() if safety.AUTO_NAME.match(p.name))
    assert len(ours) == 5
    assert ours[0] == "meetingnotes.v2.20260103T090000Z.db"
    assert any(name.startswith("meetingnotes.v3.") for name in ours)
    for name in keep:
        assert (folder / name).exists()


def test_the_copy_just_made_is_kept_when_older_ones_carry_a_later_time(tmp_path, monkeypatch):
    folder = tmp_path / "backups"
    folder.mkdir()
    for year in range(2090, 2096):
        (folder / f"meetingnotes.v2.{year}0101T090000Z.db").write_bytes(b"x")
    (folder / "meetingnotes.v2.20261399T999999Z.db").write_bytes(b"x")
    old_database(tmp_path / "meetingnotes.db", monkeypatch)

    connect(tmp_path / "meetingnotes.db").close()

    names = [p.name for p in folder.iterdir()]
    assert any(name.startswith("meetingnotes.v3.") for name in names)
    assert "meetingnotes.v2.20261399T999999Z.db" in names


def test_two_copies_in_the_same_second_get_their_own_names(tmp_path):
    folder = tmp_path / "backups"
    folder.mkdir()
    from datetime import UTC, datetime

    moment = datetime(2026, 3, 2, 9, 0, tzinfo=UTC)
    first = safety._free_name(folder, safety.AUTO_PREFIX, 3, moment)
    first.write_bytes(b"x")
    second = safety._free_name(folder, safety.AUTO_PREFIX, 3, moment)
    assert first != second and safety.AUTO_NAME.match(second.name)


@pytest.mark.parametrize(
    ("error", "words"),
    [
        (OSError(errno.ENOSPC, "No space left on device"), "the disk is full"),
        (PermissionError(13, "denied"), "cannot be written to"),
        (safety.CopyCheckError("bad"), "did not pass its check"),
    ],
)
def test_no_upgrade_when_the_copy_fails_and_the_database_is_untouched(tmp_path, monkeypatch, error, words):
    path = old_database(tmp_path / "meetingnotes.db", monkeypatch)
    before = contents(path)

    def fail(*args):
        raise error

    step = "check_copy" if isinstance(error, safety.CopyCheckError) else "copy_database"
    monkeypatch.setattr(safety, step, fail)
    with pytest.raises(safety.UpgradeBackupError) as caught:
        connect(path)

    assert words in str(caught.value) and "not changed" in str(caught.value)
    assert str(tmp_path) not in str(caught.value)
    assert version_of(path) == 3
    assert contents(path) == before
    assert list((tmp_path / "backups").iterdir()) == []


def test_a_newer_database_is_refused_and_left_alone(tmp_path):
    path = tmp_path / "meetingnotes.db"
    conn = connect(path)
    store.create_meeting(conn, title="Budget", space="work", engine="ollama")
    conn.close()
    raw = sqlite3.connect(path)
    raw.execute(f"PRAGMA user_version = {LATEST + 3}")
    raw.close()
    before = contents(path)
    assert any("Budget" in line for line in before)

    with pytest.raises(safety.DatabaseTooNewError) as caught:
        connect(path)

    assert "newer version of the app" in str(caught.value)
    assert version_of(path) == LATEST + 3 and contents(path) == before
    assert not (tmp_path / "backups").exists()


@pytest.mark.parametrize("problem", ["newer", "damaged"])
def test_a_database_that_cannot_be_opened_is_let_go_at_once(tmp_path, problem):
    """Windows does not move an open file, and a restore moves this one away."""
    path = tmp_path / "meetingnotes.db"
    connect(path).close()
    if problem == "newer":
        raw = sqlite3.connect(path)
        raw.execute(f"PRAGMA user_version = {LATEST + 1}")
        raw.close()
    else:
        path.write_bytes(b"\x00" * 100 + path.read_bytes()[100:])

    with pytest.raises((safety.DatabaseTooNewError, sqlite3.DatabaseError)) as caught:
        connect(path)

    [conn] = [e.frame.f_locals["conn"] for e in caught.traceback if e.name == "connect"]
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        conn.execute("SELECT 1")


def test_the_cli_says_why_it_cannot_start_on_a_newer_database(tmp_path, monkeypatch, capsys):
    deps = make_deps(tmp_path, monkeypatch)
    connect(deps.db_path).close()
    raw = sqlite3.connect(deps.db_path)
    raw.execute(f"PRAGMA user_version = {LATEST + 1}")
    raw.close()

    assert cli.main(["list"], deps=deps) == 1
    err = capsys.readouterr().err
    lines = [line for line in err.splitlines() if line.strip()]
    assert lines[-1].startswith("Error: This database was written by a newer version of the app")
    assert "Traceback" not in err


def test_a_stale_scratch_copy_is_removed_and_a_fresh_one_kept(tmp_path, monkeypatch):
    folder = tmp_path / "backups"
    folder.mkdir()
    stale = folder / "meetingnotes.v2.20260101T090000Z.db.0011aabb.tmp"
    fresh = folder / "meetingnotes.v2.20260101T090001Z.db.0011aabc.tmp"
    for p in (stale, fresh):
        p.write_bytes(b"x")
    old = stale.stat().st_mtime - 2 * safety.STALE_SCRATCH_S
    os.utime(stale, (old, old))
    old_database(tmp_path / "meetingnotes.db", monkeypatch)

    connect(tmp_path / "meetingnotes.db").close()

    assert not stale.exists() and fresh.exists()


# Back up everything


@pytest.fixture
def data(tmp_path, monkeypatch):
    return make_deps(tmp_path / "data", monkeypatch)


def spaces(deps, settings=None):
    return backup.stored_space_folders(deps.data_dir, settings or deps.settings)


@pytest.fixture
def target(tmp_path):
    folder = tmp_path / "Kopiør"
    folder.mkdir()
    return folder


def add_meeting(deps, conn, *, status="done", tracks=("mic", "system"), title="Planning"):
    meeting = store.create_meeting(conn, title=title, space="work", engine="ollama")
    folder = deps.audio_dir_for(meeting.id)
    folder.mkdir(parents=True)
    for track in tracks:
        write_wav(folder / f"{track}.wav", 0.2)
    store.update_meeting(conn, meeting.id, audio_dir=str(folder), status=status)
    return meeting.id


def plan_for(deps):
    deps.connect().close()
    return backup.make_plan(deps.data_dir)


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def only_backup(target):
    [folder] = list(target.iterdir())
    return folder


def test_a_backup_holds_the_database_settings_and_audio_with_a_manifest(data, target):
    data.settings.save(data.data_dir)
    conn = data.connect()
    first = add_meeting(data, conn)
    second = add_meeting(data, conn, tracks=("mic",))
    store.save_note(conn, first, SECRET_SPEECH)
    conn.close()
    seen = []

    result = backup.run_backup(plan_for(data), data.data_dir, target, on_progress=lambda p: seen.append(
        (p.bytes_done, p.bytes_total)
    ))

    folder = only_backup(target)
    assert folder == result.folder and folder.name.startswith("AfterWords backup ")
    manifest = json.loads((folder / "backup.json").read_text(encoding="utf-8"))
    paths = [f["path"] for f in manifest["files"]]
    assert paths == [
        "meetingnotes.db",
        "settings.json",
        f"audio/{first}/mic.wav",
        f"audio/{first}/system.wav",
        f"audio/{second}/mic.wav",
    ]
    for entry in manifest["files"]:
        copied = folder / entry["path"]
        assert entry["bytes"] == copied.stat().st_size and entry["sha256"] == sha256(copied)
    assert sha256(folder / f"audio/{first}/mic.wav") == sha256(data.audio_dir_for(first) / "mic.wav")
    assert manifest["schema_version"] == LATEST and manifest["file_count"] == 5
    assert manifest["total_bytes"] == sum(f["bytes"] for f in manifest["files"]) == result.bytes
    assert manifest["app_version"] and manifest["created_at"].endswith("Z")
    # Only relative file names: no titles, notes or paths of this PC.
    text = json.dumps(manifest)
    assert "Planning" not in text and SECRET_SPEECH not in text and str(data.data_dir) not in text
    restored = sqlite3.connect(folder / "meetingnotes.db")
    assert restored.execute("SELECT COUNT(*) FROM meetings").fetchone()[0] == 2
    restored.close()
    assert not (folder / backup.MARKER_NAME).exists()
    assert seen[-1][0] == seen[-1][1] == result.bytes
    assert all(done <= total for done, total in seen)


def test_caches_models_locks_and_copies_before_upgrades_are_left_out(data, target):
    root = data.data_dir
    for folder in ("openvino-cache", "speaker-models", "backups"):
        (root / folder).mkdir()
        (root / folder / "big.bin").write_bytes(b"x" * 10)
    for name in ("worker.lock", "recorder.lock", "settings.json.tmp", "stray.txt"):
        (root / name).write_bytes(b"x")
    conn = data.connect()
    kept = add_meeting(data, conn)
    gone = add_meeting(data, conn)
    conn.execute("DELETE FROM meetings WHERE id = ?", (gone,))
    (data.audio_dir_for(kept) / "notes.tmp").write_bytes(b"x")
    conn.close()

    backup.run_backup(plan_for(data), root, target)

    folder = only_backup(target)
    names = sorted(p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file())
    assert names == ["audio/1/mic.wav", "audio/1/system.wav", "backup.json", "meetingnotes.db"]


def test_the_audio_of_a_meeting_being_recorded_is_left_out(data, target):
    conn = data.connect()
    done = add_meeting(data, conn)
    recording = add_meeting(data, conn, status="recording")
    conn.close()

    result = backup.run_backup(plan_for(data), data.data_dir, target)

    assert result.skipped_recording == 1
    assert (result.folder / f"audio/{done}/mic.wav").exists()
    assert not (result.folder / f"audio/{recording}").exists()


def test_audio_deleted_while_the_backup_runs_is_left_out_of_the_manifest(data, target):
    conn = data.connect()
    first = add_meeting(data, conn)
    conn.close()
    plan = plan_for(data)
    (data.audio_dir_for(first) / "system.wav").unlink()

    result = backup.run_backup(plan, data.data_dir, target)

    assert result.gone == 1
    assert backup.verify_backup(result.folder).ok


def test_progress_is_in_bytes_and_ends_at_the_total(data, target):
    conn = data.connect()
    meeting = add_meeting(data, conn, tracks=("mic",))
    conn.close()
    write_wav(data.audio_dir_for(meeting) / "mic.wav", 160.0)  # about 5 MB: several chunks
    seen = []

    result = backup.run_backup(
        plan_for(data), data.data_dir, target, on_progress=lambda p: seen.append((p.phase, p.bytes_done))
    )

    done = [b for _, b in seen]
    assert done == sorted(done) and done[-1] == result.bytes
    assert len({b for phase, b in seen if phase == "files"}) > 3


@pytest.mark.parametrize(
    "where", ["data", "inside_data", "work_export", "logseq", "system", "relative", "missing"]
)
def test_unusable_folders_are_refused_with_a_sentence(data, tmp_path, monkeypatch, where):
    logseq = tmp_path / "graph"
    settings = Settings(logseq_graph_dir=str(logseq))
    system = tmp_path / "Windows"
    monkeypatch.setenv("SystemRoot", str(system))
    folders = {
        "data": data.data_dir,
        "inside_data": data.data_dir / "audio",
        "work_export": tmp_path / "Documents" / "AfterWords" / "Work",
        "logseq": logseq / "pages",
        "system": system / "Temp",
        "relative": "Backups",
        "missing": tmp_path / "unplugged",
    }
    folder = folders[where]
    if where != "relative" and where != "missing":
        os.makedirs(folder, exist_ok=True)

    with pytest.raises(backup.BackupRefused) as caught:
        backup.check_folder(str(folder), data.data_dir, settings, spaces(data, settings))

    message = str(caught.value)
    assert message.endswith(".") and "\\" not in message.replace("D:\\Backups", "")


@pytest.mark.skipif(sys.platform != "win32", reason="extended-length paths are a Windows form")
def test_the_data_folder_written_as_an_extended_length_path_is_refused(data):
    text = "\\\\?\\" + str(data.data_dir.resolve())
    assert "data folder" in backup.rule_problem(text, data.data_dir, data.settings, spaces(data))


def test_a_folder_on_another_drive_or_share_is_allowed_by_the_rules(data):
    windows = ["\\\\nas\\backups\\me", "E:\\"]
    for folder in windows if sys.platform == "win32" else ["/run/media/me/usb", "/mnt/nas/backups"]:
        assert backup.rule_problem(folder, data.data_dir, data.settings, spaces(data)) is None


def test_not_enough_free_space_is_refused_before_anything_is_written(data, target, monkeypatch):
    usage = type("Usage", (), {"free": 1000, "total": 10**9, "used": 0})
    monkeypatch.setattr(backup.shutil, "disk_usage", lambda path: usage)

    with pytest.raises(backup.BackupRefused) as caught:
        backup.run_backup(plan_for(data), data.data_dir, target)

    assert "not enough free space" in str(caught.value)
    assert list(target.iterdir()) == []


def test_a_second_backup_at_the_same_time_is_refused(data, target):
    first = backup.BackupRun(plan_for(data), data.data_dir, target)
    try:
        with pytest.raises(backup.BackupRefused, match="already running"):
            backup.BackupRun(plan_for(data), data.data_dir, target)
    finally:
        first.abandon()
    assert list(target.iterdir()) == []


def test_a_stopped_run_leaves_nothing_behind(data, target):
    conn = data.connect()
    add_meeting(data, conn)
    conn.close()
    stop = threading.Event()
    stop.set()

    with pytest.raises(backup.BackupFailed, match="stopped before it finished"):
        backup.run_backup(plan_for(data), data.data_dir, target, stop=stop)

    assert list(target.iterdir()) == []


def test_a_full_disk_during_the_copy_fails_plainly_and_cleans_up(data, target, monkeypatch, caplog):
    conn = data.connect()
    add_meeting(data, conn)
    conn.close()

    def full(*args, **kwargs):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(backup, "_copy_file", full)
    with caplog.at_level(logging.INFO), pytest.raises(backup.BackupFailed) as caught:
        backup.run_backup(plan_for(data), data.data_dir, target)

    assert "the disk is full" in str(caught.value)
    assert list(target.iterdir()) == []
    assert str(target) not in caplog.text


def test_an_interrupted_run_is_cleaned_up_at_the_next_start_and_nothing_else(data, target, tmp_path):
    ours = target / f"{backup.TEMP_PREFIX}20260302090000-abcdef"
    ours.mkdir()
    (ours / backup.MARKER_NAME).write_text(json.dumps({"owner": backup.owner_key(data.data_dir)}))
    (ours / "audio").mkdir()
    (ours / "audio" / "half.wav").write_bytes(b"x")
    elsewhere = tmp_path / "keep-me"
    elsewhere.mkdir()
    (elsewhere / "file.txt").write_bytes(b"x")
    linked = False
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(elsewhere), str(ours / "junction"))
        linked = True
    try:
        os.symlink(elsewhere, ours / "link", target_is_directory=True)
        linked = True
    except OSError:
        pass  # no symlink rights on this PC
    assert linked
    other_pc = target / f"{backup.TEMP_PREFIX}20260302090000-123456"
    other_pc.mkdir()
    (other_pc / backup.MARKER_NAME).write_text(json.dumps({"owner": "someone else"}))
    no_marker = target / f"{backup.TEMP_PREFIX}20260302090000-fedcba"
    no_marker.mkdir()
    whole = target / "AfterWords backup 2026-03-01 09.00.00"
    whole.mkdir()
    (whole / backup.MARKER_NAME).write_text(json.dumps({"owner": backup.owner_key(data.data_dir)}))

    result = backup.run_backup(plan_for(data), data.data_dir, target)

    assert not ours.exists()
    assert (elsewhere / "file.txt").exists()
    assert other_pc.exists() and no_marker.exists() and whole.exists()
    assert result.folder.exists()


def test_a_second_backup_in_the_same_second_gets_its_own_folder(data, target):
    first = backup.run_backup(plan_for(data), data.data_dir, target)
    run = backup.BackupRun(plan_for(data), data.data_dir, target, now=lambda: first_started(first))
    second = run.run()
    assert first.folder != second.folder and second.folder.name.endswith("(2)")


def first_started(result):
    from datetime import datetime

    return datetime.strptime(result.folder.name, "AfterWords backup %Y-%m-%d %H.%M.%S").astimezone()


# Checking a backup


def test_verify_finds_a_changed_a_missing_and_an_extra_file(data, target):
    conn = data.connect()
    meeting = add_meeting(data, conn)
    conn.close()
    folder = backup.run_backup(plan_for(data), data.data_dir, target).folder
    assert backup.verify_backup(folder).ok

    mic = folder / f"audio/{meeting}/mic.wav"
    mic.write_bytes(mic.read_bytes()[:-1] + b"\x01")
    (folder / f"audio/{meeting}/system.wav").unlink()
    (folder / "extra.txt").write_bytes(b"x")

    report = backup.verify_backup(folder)
    assert not report.ok
    assert report.problems == [
        f"audio/{meeting}/mic.wav has changed since the backup was made.",
        f"audio/{meeting}/system.wav is missing.",
        "extra.txt is not part of the backup.",
    ]


def test_verify_refuses_a_folder_without_a_manifest(tmp_path):
    assert backup.verify_backup(tmp_path).problems == [
        "backup.json is missing or cannot be read: this is not a whole backup."
    ]


@pytest.mark.parametrize(
    "path", ["../outside", "audio\\1\\mic.wav", "C:/Windows/win.ini", "C:win.ini", "/etc/passwd", ""]
)
def test_verify_refuses_entries_that_point_outside_the_backup(tmp_path, path):
    (tmp_path / "win.ini").write_bytes(b"x")
    entry = {"path": path, "bytes": 1, "sha256": "x"}
    (tmp_path / "backup.json").write_text(json.dumps({"files": [entry]}))
    problems = backup.verify_backup(tmp_path).problems
    assert problems[:2] == [
        "backup.json lists a file outside the backup folder.",
        "backup.json lists no database.",
    ]


def link_folder(source, link):
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(source), str(link))
    else:
        os.symlink(source, link, target_is_directory=True)


def test_verify_does_not_follow_links_in_the_backup(data, target, tmp_path):
    conn = data.connect()
    meeting = add_meeting(data, conn)
    conn.close()
    folder = backup.run_backup(plan_for(data), data.data_dir, target).folder
    audio = folder / f"audio/{meeting}"
    elsewhere = tmp_path / "elsewhere"
    audio.rename(elsewhere)
    link_folder(elsewhere, audio)
    outside = tmp_path / "outside"
    outside.mkdir()
    link_folder(outside, folder / "extra")

    problems = backup.verify_backup(folder).problems

    assert problems == [
        f"audio/{meeting}/mic.wav is a link, not a copied file; it was not followed.",
        f"audio/{meeting}/system.wav is a link, not a copied file; it was not followed.",
        f"audio/{meeting} is a link, not part of the backup; it was not followed.",
        "extra is a link, not part of the backup; it was not followed.",
    ]


def test_verify_checks_the_database_itself(data, target):
    folder = backup.run_backup(plan_for(data), data.data_dir, target).folder
    manifest = json.loads((folder / "backup.json").read_text())
    manifest["schema_version"] = 1
    (folder / "backup.json").write_text(json.dumps(manifest))
    assert backup.verify_backup(folder).problems == ["meetingnotes.db does not pass the database check."]


# Command line


def run_cli(deps, *argv):
    import io

    out = io.StringIO()
    code = cli.main(list(argv), deps=deps, out=out)
    return code, out.getvalue()


def test_cli_backup_writes_verifies_and_remembers(data, target, capsys):
    data.settings.save(data.data_dir)
    conn = data.connect()
    add_meeting(data, conn, status="recording")
    conn.close()

    code, out = run_cli(data, "backup", str(target))
    assert code == 0
    folder = only_backup(target)
    assert f"Backup written: {folder}" in out and "still being recorded was left out" in out

    code, out = run_cli(data, "backup", "--verify", str(folder))
    assert code == 0 and "The backup is whole: 2 files" in out

    (folder / "settings.json").write_text("{}")
    code, out = run_cli(data, "backup", "--verify", str(folder))
    assert code == 1 and "settings.json has changed" in out

    last, failure = backup.read_records(data.data_dir)
    assert last["folder"] == str(folder) and last["files"] == 2 and failure is None
    assert "last" not in (data.data_dir / "settings.json").read_text(encoding="utf-8")


def test_no_database_is_created_when_there_is_none_to_back_up(data, target):
    with pytest.raises(backup.BackupRefused) as caught:
        backup.make_plan(data.data_dir)
    assert str(caught.value) == "There is nothing to back up yet: this data folder has no database."
    assert not data.db_path.exists()


def test_cli_backup_uses_the_chosen_folder_and_refuses_plainly(data, target, capsys):
    code, _ = run_cli(data, "backup")
    assert code == 1 and "Choose a folder for backups first." in capsys.readouterr().err

    Settings(backup_dir=str(target)).save(data.data_dir)
    deps = make_deps(data.data_dir)
    code, _ = run_cli(deps, "backup")
    assert code == 1 and "this data folder has no database" in capsys.readouterr().err
    assert not deps.db_path.exists()

    deps.connect().close()
    code, _ = run_cli(deps, "backup")
    assert code == 0 and len(list(target.iterdir())) == 1


def test_cli_backup_list_shows_the_copies_before_upgrades(tmp_path, monkeypatch):
    deps = make_deps(tmp_path, monkeypatch)
    code, out = run_cli(deps, "backup", "--list")
    assert code == 0 and "No automatic database copies yet" in out

    old_database(deps.db_path, monkeypatch)
    connect(deps.db_path).close()
    code, out = run_cli(deps, "backup", "--list")
    assert code == 0 and "version 3" in out and "meetingnotes.v3." in out


def test_a_copy_is_one_file_also_where_sqlite_leaves_its_helper_files(tmp_path, monkeypatch):
    # As the SQLite of an iPhone does.
    class Leaves(sqlite3.Connection):
        def close(self):
            file = safety.database_file(self)
            super().close()
            for ending in ("-shm", "-wal"):
                file.with_name(file.name + ending).touch()

    source, folder = tmp_path / "source.db", tmp_path / "copies"
    folder.mkdir()
    connect(source).close()
    real = sqlite3.connect
    with monkeypatch.context() as patch:
        patch.setattr(safety.sqlite3, "connect", lambda path: real(path, factory=Leaves))
        safety.copy_database(source, folder / "copy.db")

    assert [p.name for p in folder.iterdir()] == ["copy.db"]
    safety.check_copy(folder / "copy.db", LATEST)

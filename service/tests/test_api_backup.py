import errno
import io
import threading
import time

import pytest

from fakes import make_deps, queue_wav_meeting
from meetingnotes import backup, cli
from meetingnotes.config import Settings
from test_api import client_for


@pytest.fixture
def deps(tmp_path, monkeypatch):
    # Beside the backup folder, not around it: a folder inside the data folder is refused.
    return make_deps(tmp_path / "data", monkeypatch)


@pytest.fixture
def target(tmp_path):
    folder = tmp_path / "Backups"
    folder.mkdir()
    return folder


def wait_until_done(client, seconds=10.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        body = client.get("/backup").json()
        if body["running"] is None:
            return body
        time.sleep(0.02)
    raise AssertionError("the backup did not finish")


def test_status_before_any_backup(deps):
    with client_for(deps) as client:
        body = client.get("/backup").json()
        state = client.get("/events/state").json()
    assert body["folder"] == "" and body["folder_problem"] == "Choose a folder for backups first."
    assert body["running"] is None and body["last"] is None and body["last_failure"] is None
    assert state["backup"] is False
    assert body["automatic_folder"] == str(deps.data_dir / "backups")
    assert (body["automatic_count"], body["automatic_keep"]) == (0, 5)


def test_choosing_a_folder_checks_it_and_keeps_it(deps, target, tmp_path):
    with client_for(deps) as client:
        assert client.put("/backup/folder", json={"folder": "Backups"}).status_code == 422
        inside = client.put("/backup/folder", json={"folder": str(deps.data_dir / "audio")})
        assert inside.status_code == 409 and "data folder" in inside.json()["detail"]

        unplugged = client.put("/backup/folder", json={"folder": str(tmp_path / "unplugged")})
        assert unplugged.status_code == 200
        assert "does not exist" in unplugged.json()["folder_problem"]

        chosen = client.put("/backup/folder", json={"folder": f"  {target}  "}).json()
        assert chosen["folder"] == str(target) and chosen["folder_problem"] is None
    assert Settings.load(deps.data_dir).backup_dir == str(target)
    with client_for(deps) as client:
        assert "backup_dir" not in client.get("/settings").json()


def test_back_up_now_runs_in_the_background_and_is_remembered(deps, target):
    conn = deps.connect()
    queue_wav_meeting(deps, conn)
    conn.close()
    with client_for(deps) as client:
        client.put("/backup/folder", json={"folder": str(target)})
        started = client.post("/backup")
        assert started.status_code == 202
        assert started.json()["running"] is not None or started.json()["last"] is not None
        body = wait_until_done(client)

    last = body["last"]
    [folder] = list(target.iterdir())
    assert last["folder"] == str(folder) and last["files"] == 3 and last["bytes"] > 0
    assert body["last_failure"] is None
    assert backup.verify_backup(folder).ok
    assert backup.read_records(deps.data_dir)[0]["folder"] == str(folder)


def test_back_up_now_refuses_plainly(deps, target, monkeypatch):
    with client_for(deps) as client:
        none = client.post("/backup")
        assert none.status_code == 409 and none.json()["detail"] == "Choose a folder for backups first."

        client.put("/backup/folder", json={"folder": str(target)})
        usage = type("Usage", (), {"free": 10, "total": 10**9, "used": 0})
        monkeypatch.setattr(backup.shutil, "disk_usage", lambda path: usage)
        full = client.post("/backup")
        assert full.status_code == 409 and "not enough free space" in full.json()["detail"]
    assert list(target.iterdir()) == []


def hold_copy(monkeypatch):
    """Makes a run wait in the middle until released or stopped; the real copy then goes on."""
    release = threading.Event()
    real = backup._copy_all

    def copy_all(plan, temp, progress, report, stop):
        while not release.is_set() and not stop.is_set():
            time.sleep(0.01)
        return real(plan, temp, progress, report, stop)

    monkeypatch.setattr(backup, "_copy_all", copy_all)
    return release


def test_progress_shows_while_it_runs_and_a_second_start_is_refused(deps, target, monkeypatch):
    release = hold_copy(monkeypatch)
    with client_for(deps) as client:
        client.put("/backup/folder", json={"folder": str(target)})
        assert client.post("/backup").status_code == 202

        def no_looking(*args):
            raise AssertionError("the status route looked at the backup folder during a run")

        real = backup.folder_problem
        monkeypatch.setattr(backup, "folder_problem", no_looking)
        # What the shell asks before it quits.
        assert client.get("/events/state").json()["backup"] is True
        running = client.get("/backup").json()["running"]
        monkeypatch.setattr(backup, "folder_problem", real)
        assert running["bytes_total"] > 0
        assert running["phase"] == "database" and 0 <= running["progress"] < 1
        again = client.post("/backup")
        assert again.status_code == 409 and again.json()["detail"] == "A backup is already running."
        release.set()
        assert wait_until_done(client)["last"] is not None


def test_a_failed_run_is_shown_after_the_last_good_one(deps, target, monkeypatch):
    conn = deps.connect()
    queue_wav_meeting(deps, conn)
    conn.close()
    with client_for(deps) as client:
        client.put("/backup/folder", json={"folder": str(target)})
        client.post("/backup")
        good = wait_until_done(client)["last"]

        def full(*args, **kwargs):
            raise OSError(errno.ENOSPC, "No space left on device")

        monkeypatch.setattr(backup, "_copy_file", full)
        client.post("/backup")
        body = wait_until_done(client)
    assert body["last"] == good
    expected = "The backup stopped: the disk is full. Nothing was kept from this run."
    assert body["last_failure"]["error"] == expected
    assert len(list(target.iterdir())) == 1


def test_closing_the_service_stops_a_backup_and_removes_its_unfinished_folder(deps, target, monkeypatch):
    hold_copy(monkeypatch)
    with client_for(deps) as client:
        client.put("/backup/folder", json={"folder": str(target)})
        assert client.post("/backup").status_code == 202
    assert list(target.iterdir()) == []
    failure = backup.read_records(deps.data_dir)[1]
    assert "stopped before it finished" in failure["error"]


def test_a_backup_from_the_command_line_shows_while_the_service_runs(deps, target):
    with client_for(deps) as client:
        client.put("/backup/folder", json={"folder": str(target)})
        assert client.get("/backup").json()["last"] is None

        assert cli.main(["backup", str(target)], deps=make_deps(deps.data_dir), out=io.StringIO()) == 0

        last = client.get("/backup").json()["last"]
        [folder] = list(target.iterdir())
        assert last["folder"] == str(folder)
        assert client.patch("/settings", json={"default_space": "personal"}).status_code == 200
        assert client.get("/backup").json()["last"]["folder"] == str(folder)
    assert Settings.load(deps.data_dir).backup_dir == str(target)

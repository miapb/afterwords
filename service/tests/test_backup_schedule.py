"""Scheduled backups, the clean-up of older scheduled ones, and the reminder."""
import json
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from fakes import make_deps, queue_wav_meeting
from meetingnotes import backup, backup_scheduler
from meetingnotes.config import Settings
from test_api import client_for

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)


@pytest.fixture
def deps(tmp_path, monkeypatch):
    return make_deps(tmp_path / "data", monkeypatch)


@pytest.fixture
def target(tmp_path):
    folder = tmp_path / "Backups"
    folder.mkdir()
    return folder


def add_meeting(deps):
    conn = deps.connect()
    try:
        queue_wav_meeting(deps, conn)
    finally:
        conn.close()


def make_backup(deps, target, trigger, when):
    plan = backup.make_plan(deps.data_dir)
    return backup.BackupRun(plan, deps.data_dir, target, lambda: when, trigger=trigger).run()


def folders(target):
    return sorted(p.name for p in target.iterdir())


# When a backup is due


def test_due_after_the_chosen_days_and_never_when_off():
    assert backup.is_due(None, 7, NOW)
    assert not backup.is_due(None, 0, NOW)
    assert not backup.is_due(NOW - timedelta(days=6), 7, NOW)
    assert backup.is_due(NOW - timedelta(days=7), 7, NOW)
    # A look a little early still counts, so a weekly backup does not slip by a look each week.
    assert backup.is_due(NOW - timedelta(days=7) + timedelta(minutes=30), 7, NOW)
    assert not backup.is_due(NOW - timedelta(hours=12), 1, NOW)
    assert backup.is_due(NOW - timedelta(days=1), 1, NOW)


def test_a_last_backup_far_in_the_future_does_not_stop_the_schedule():
    assert backup.is_due(NOW + timedelta(days=30), 7, NOW)
    assert not backup.is_due(NOW + timedelta(hours=2), 7, NOW)


def test_next_due():
    assert backup.next_due(None, 0, NOW) is None
    assert backup.next_due(None, 7, NOW) == NOW
    assert backup.next_due(NOW - timedelta(days=2), 7, NOW) == NOW + timedelta(days=5)


def test_the_reminder_comes_after_seven_days_without_a_backup_and_only_with_meetings():
    assert not backup.needs_reminder(None, False, NOW)
    assert backup.needs_reminder(None, True, NOW)
    assert not backup.needs_reminder(NOW - timedelta(days=6, hours=23), True, NOW)
    assert backup.needs_reminder(NOW - timedelta(days=7), True, NOW)
    assert backup.needs_reminder(NOW + timedelta(days=30), True, NOW)


def test_times_are_read_from_the_records():
    assert backup.parse_time("2026-12-20T12:00:00Z") == NOW
    assert backup.parse_time("not a time") is None
    assert backup.parse_time(None) is None


# The scheduler loop


class Clock:
    def __init__(self, stop_after):
        self.now = 0.0
        self.waits = []
        self.stop_after = stop_after

    def wait(self, seconds):
        self.waits.append(seconds)
        self.now += seconds
        return len(self.waits) > self.stop_after

    def monotonic(self):
        return self.now


def test_the_scheduler_looks_after_the_first_wait_then_every_check():
    clock = Clock(stop_after=3)
    looks = []

    def look():
        looks.append(clock.now)
        return "not_due"

    backup_scheduler.Scheduler(
        look, clock.wait, first_after_s=300, check_every_s=900, retry_after_s=3600, monotonic=clock.monotonic
    ).loop()
    assert looks == [300, 1200, 2100]


def test_after_a_refusal_the_next_try_waits():
    clock = Clock(stop_after=8)
    looks = []

    def look():
        looks.append(clock.now)
        return "refused" if len(looks) == 1 else "done"

    backup_scheduler.Scheduler(
        look, clock.wait, first_after_s=0, check_every_s=900, retry_after_s=3600, monotonic=clock.monotonic
    ).loop()
    # Refused at 0: no look at 900, 1800 or 2700; the next at 3600, then each check again.
    assert looks == [0, 3600, 4500, 5400, 6300]


def test_an_error_in_one_look_does_not_end_the_schedule():
    clock = Clock(stop_after=2)
    looks = []

    def look():
        looks.append(clock.now)
        raise RuntimeError("boom")

    backup_scheduler.Scheduler(
        look, clock.wait, first_after_s=0, check_every_s=10, retry_after_s=10, monotonic=clock.monotonic
    ).loop()
    assert looks == [0, 10]


def test_stopping_during_the_first_wait_makes_no_look():
    backup_scheduler.Scheduler(lambda: pytest.fail("looked"), lambda s: True).loop()


# Cleaning up older scheduled backups


def test_only_the_newest_scheduled_backups_stay_and_manual_ones_are_never_removed(deps, target):
    add_meeting(deps)
    manual = make_backup(deps, target, "manual", NOW - timedelta(days=60))
    made = [
        make_backup(deps, target, "scheduled", NOW - timedelta(days=7 * n)) for n in range(6, -1, -1)
    ]
    kept = {p.name for p in target.iterdir()}
    assert manual.folder.name in kept
    assert {r.folder.name for r in made[-backup.SCHEDULED_KEEP:]} <= kept
    assert len(kept) == 1 + backup.SCHEDULED_KEEP
    for result in made[-backup.SCHEDULED_KEEP:]:
        assert backup.verify_backup(result.folder).ok
    manifest = json.loads((made[-1].folder / backup.MANIFEST_NAME).read_text())
    assert manifest["trigger"] == "scheduled" and manifest["owner"] == backup.owner_key(deps.data_dir)


def test_a_manual_backup_does_not_remove_scheduled_ones(deps, target):
    add_meeting(deps)
    for n in range(backup.SCHEDULED_KEEP + 2, 0, -1):
        make_backup(deps, target, "scheduled", NOW - timedelta(days=n))
    before = folders(target)
    # Remove happens only after a scheduled run; the oldest extra ones are already gone.
    assert len(before) == backup.SCHEDULED_KEEP
    make_backup(deps, target, "manual", NOW)
    assert len(folders(target)) == backup.SCHEDULED_KEEP + 1


def test_backups_of_another_pc_or_with_added_files_stay(deps, target):
    add_meeting(deps)
    other = make_backup(deps, target, "scheduled", NOW - timedelta(days=50))
    manifest_path = other.folder / backup.MANIFEST_NAME
    manifest = json.loads(manifest_path.read_text())
    manifest["owner"] = "another-pc"
    manifest_path.write_text(json.dumps(manifest))
    added = make_backup(deps, target, "scheduled", NOW - timedelta(days=40))
    (added.folder / "my notes.txt").write_text("mine")
    broken = target / f"{backup.FOLDER_PREFIX}broken"
    broken.mkdir()
    (broken / backup.MANIFEST_NAME).write_text("{")
    unrelated = target / "Holiday photos"
    unrelated.mkdir()
    for n in range(backup.SCHEDULED_KEEP + 1, 0, -1):
        make_backup(deps, target, "scheduled", NOW - timedelta(days=n))
    names = folders(target)
    for folder in (other.folder, added.folder, broken, unrelated):
        assert folder.name in names
    assert (added.folder / "my notes.txt").read_text() == "mine"


def test_the_backup_just_made_stays_even_when_older_ones_carry_a_later_time(deps, target):
    add_meeting(deps)
    for n in range(1, backup.SCHEDULED_KEEP + 1):
        make_backup(deps, target, "scheduled", NOW + timedelta(days=n))
    newest = make_backup(deps, target, "scheduled", NOW)
    assert newest.folder.is_dir()


def test_an_unknown_trigger_is_refused(deps, target):
    add_meeting(deps)
    with pytest.raises(ValueError):
        backup.BackupRun(backup.make_plan(deps.data_dir), deps.data_dir, target, trigger="sometimes")


# Through the service


def test_the_schedule_is_weekly_by_default_and_can_be_changed(deps, target):
    with client_for(deps) as client:
        body = client.get("/backup").json()
        assert body["every_days"] == 7 and body["scheduled_keep"] == backup.SCHEDULED_KEEP
        assert body["remind"] is False  # no meetings yet
        assert client.put("/backup/schedule", json={"every_days": 3}).status_code == 422
        daily = client.put("/backup/schedule", json={"every_days": 1}).json()
        assert daily["every_days"] == 1 and daily["next_due_at"] is not None
        off = client.put("/backup/schedule", json={"every_days": 0}).json()
        assert off["every_days"] == 0 and off["next_due_at"] is None
    assert Settings.load(deps.data_dir).backup_every_days == 0
    with client_for(deps) as client:
        assert "backup_every_days" not in client.get("/settings").json()


def test_the_reminder_shows_with_meetings_and_goes_after_a_backup(deps, target):
    add_meeting(deps)
    with client_for(deps) as client:
        assert client.get("/backup").json()["remind"] is True
        client.put("/backup/folder", json={"folder": str(target)})
        client.post("/backup")
        deadline = time.monotonic() + 10
        while client.get("/backup").json()["running"] is not None:
            assert time.monotonic() < deadline
            time.sleep(0.02)
        body = client.get("/backup").json()
    assert body["remind"] is False and body["last"] is not None
    due = backup.parse_time(body["next_due_at"])
    assert due is not None and due - backup.parse_time(body["last"]["created_at"]) == timedelta(days=7)


def wait_for(condition, seconds=10.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return
        time.sleep(0.02)
    raise AssertionError("timed out")


def test_the_service_makes_a_due_backup_by_itself(deps, target, monkeypatch):
    add_meeting(deps)
    deps.settings.backup_dir = str(target)
    deps.settings.save(deps.data_dir)
    monkeypatch.setattr(backup_scheduler, "FIRST_LOOK_AFTER_S", 0.0)
    monkeypatch.setattr(backup_scheduler, "CHECK_EVERY_S", 0.05)
    with client_for(deps, backup_schedule=True) as client:
        wait_for(lambda: client.get("/backup").json()["last"] is not None)
        last = client.get("/backup").json()["last"]
        # Not due again: one look later there is still one backup.
        time.sleep(0.2)
        assert len(list(target.iterdir())) == 1
    manifest = json.loads((Path(last["folder"]) / backup.MANIFEST_NAME).read_text())
    assert manifest["trigger"] == "scheduled"


def test_no_scheduled_backup_when_the_schedule_is_off(deps, target, monkeypatch):
    add_meeting(deps)
    deps.settings.backup_dir = str(target)
    deps.settings.backup_every_days = 0
    deps.settings.save(deps.data_dir)
    monkeypatch.setattr(backup_scheduler, "FIRST_LOOK_AFTER_S", 0.0)
    monkeypatch.setattr(backup_scheduler, "CHECK_EVERY_S", 0.02)
    with client_for(deps, backup_schedule=True):
        time.sleep(0.2)
    assert list(target.iterdir()) == []


def test_a_scheduled_backup_without_a_folder_waits_quietly(deps, monkeypatch):
    add_meeting(deps)
    monkeypatch.setattr(backup_scheduler, "FIRST_LOOK_AFTER_S", 0.0)
    monkeypatch.setattr(backup_scheduler, "CHECK_EVERY_S", 0.02)
    with client_for(deps, backup_schedule=True) as client:
        time.sleep(0.1)
        body = client.get("/backup").json()
    assert body["last"] is None and body["last_failure"] is None and body["remind"] is True


def test_a_due_backup_waits_while_a_meeting_records(deps, target, monkeypatch):
    add_meeting(deps)
    deps.settings.backup_dir = str(target)
    deps.settings.save(deps.data_dir)
    monkeypatch.setattr(backup_scheduler, "FIRST_LOOK_AFTER_S", 0.0)
    monkeypatch.setattr(backup_scheduler, "CHECK_EVERY_S", 0.05)
    recording = threading.Event()
    real_loop = backup_scheduler.Scheduler.loop

    def loop_once_recording(self):
        recording.wait(20)
        real_loop(self)

    monkeypatch.setattr(backup_scheduler.Scheduler, "loop", loop_once_recording)
    with client_for(deps, backup_schedule=True) as client:
        assert client.post("/recording/start").status_code == 200
        recording.set()
        time.sleep(0.3)
        assert list(target.iterdir()) == []
        client.post("/recording/stop")
        wait_for(lambda: client.get("/backup").json()["last"] is not None)


def test_a_changed_setting_ends_the_wait_after_a_refusal():
    looks = []
    setting = {"folder": "E:\\"}
    clock = Clock(stop_after=3)

    def look_then_change():
        looks.append(clock.now)
        return "refused" if len(looks) == 1 else "not_due"

    def wait(seconds):
        if looks:
            setting["folder"] = "D:\\Backups"  # chosen after the refusal
        return clock.wait(seconds)

    backup_scheduler.Scheduler(
        look_then_change,
        wait,
        first_after_s=0,
        check_every_s=900,
        retry_after_s=3600,
        monotonic=clock.monotonic,
        changed=lambda: setting["folder"],
    ).loop()
    # Without the change the next look would wait till 3600.
    assert looks == [0, 900, 1800]


def test_future_dated_scheduled_backups_do_not_push_out_the_real_ones(deps, target):
    add_meeting(deps)
    for n in range(1, backup.SCHEDULED_KEEP + 1):
        make_backup(deps, target, "scheduled", datetime(2030, 1, n, tzinfo=UTC))
    real = [make_backup(deps, target, "scheduled", NOW - timedelta(days=7 * n)) for n in range(3, -1, -1)]
    # Run at the real time: the 2030 ones go first.
    backup.prune_scheduled(target, deps.data_dir, backup.SCHEDULED_KEEP, keep=real[-1].folder)
    assert folders(target) == sorted(r.folder.name for r in real)


def test_a_full_disk_makes_room_from_the_oldest_scheduled_backup(deps, target, monkeypatch):
    add_meeting(deps)
    made = [make_backup(deps, target, "scheduled", NOW - timedelta(days=7 * n)) for n in range(4, 0, -1)]
    manual = make_backup(deps, target, "manual", NOW - timedelta(days=40))
    real_check = backup._check_space
    calls = []

    def check_space(where, needed):
        calls.append(len(list(target.iterdir())))
        if len(calls) == 1:
            raise backup.BackupRefused("There is not enough free space in the backup folder.")
        return real_check(where, needed)

    monkeypatch.setattr(backup, "_check_space", check_space)
    with pytest.raises(backup.BackupRefused):
        make_backup(deps, target, "manual", NOW)
    calls.clear()
    newest = make_backup(deps, target, "scheduled", NOW)
    names = folders(target)
    assert made[0].folder.name not in names
    assert manual.folder.name in names and newest.folder.name in names
    assert len(names) == 1 + backup.SCHEDULED_KEEP


def test_a_backup_from_the_command_line_makes_the_schedule_wait_only_till_the_next_look(deps, target):
    add_meeting(deps)
    first = backup.BackupRun(backup.make_plan(deps.data_dir), deps.data_dir, target)
    try:
        with pytest.raises(backup.BackupBusy):
            backup.BackupRun(backup.make_plan(deps.data_dir), deps.data_dir, target, trigger="scheduled")
    finally:
        first.abandon()

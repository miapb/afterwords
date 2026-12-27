import io
import sqlite3
import threading
from datetime import UTC, datetime, timedelta, timezone

import pytest

from fakes import make_deps
from meetingnotes import cli, retention, store
from meetingnotes.config import Settings
from meetingnotes.db import safety
from meetingnotes.db.connection import connect, known_version
from meetingnotes.models import RetentionRun
from test_api import add_meeting, client_for
from test_compare import database_at

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)


def at(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds")


def made_at_start(conn, meeting_id=None):
    """As if the row was made when the meeting started, not just now."""
    if meeting_id is None:
        conn.execute("UPDATE meetings SET created_at = started_at")
    else:
        conn.execute("UPDATE meetings SET created_at = started_at WHERE id = ?", (meeting_id,))


def notes_meeting(conn, days_old: float, **fields):
    started = NOW - timedelta(days=days_old)
    meeting = store.create_notes_meeting(
        conn, title="Old", space="work", engine="ollama", started_at=at(started)
    )
    made_at_start(conn, meeting.id)
    if fields:
        meeting = store.update_meeting(conn, meeting.id, **fields)
    return store.get_meeting(conn, meeting.id)


def ran_before(conn, when=NOW - timedelta(days=1)):
    """A run that trusted the clock: without one, a database whose newest meeting is older than the
    clock-jump limit looks like a wrong clock."""
    store.add_retention_run(conn, ran_at=at(when), outcome="done", archived=0, deleted=0, reason=None)


def settings(archive=None, delete=None) -> Settings:
    return Settings(archive_after_days=archive, delete_after_days=delete)


def run(deps, conn, archive=None, delete=None, **kwargs):
    return retention.run(deps, conn, settings(archive, delete), now=lambda: NOW, **kwargs)


def ids(conn) -> set[int]:
    return store.meeting_ids(conn)


def archived(conn, meeting_id) -> bool:
    return store.get_meeting(conn, meeting_id).archived_at is not None


# Rules


def test_both_rules_off_do_nothing_and_record_nothing(deps):
    conn = deps.connect()
    old = notes_meeting(conn, 5000)
    assert run(deps, conn) is None
    assert ids(conn) == {old.id} and not archived(conn, old.id)
    assert store.last_retention_run(conn) is None


def test_exactly_n_days_old_is_not_older_than_n_days(deps):
    conn = deps.connect()
    exact = notes_meeting(conn, 30)
    older = notes_meeting(conn, 30 + 1 / 86400)
    result = run(deps, conn, archive=30)
    assert (result.outcome, result.archived, result.deleted) == ("done", 1, 0)
    assert not archived(conn, exact.id) and archived(conn, older.id)


def test_start_times_with_another_offset_count_as_moments(deps):
    conn = deps.connect()
    oslo = timezone(timedelta(hours=2))
    # 30 days and one minute ago, written in local time: as a string it sorts after the UTC cutoff.
    started = (NOW - timedelta(days=30, minutes=1)).astimezone(oslo)
    meeting = store.create_notes_meeting(
        conn, title="x", space="work", engine="ollama", started_at=at(started)
    )
    young = (NOW - timedelta(days=30) + timedelta(minutes=1)).astimezone(timezone(timedelta(hours=-5)))
    other = store.create_notes_meeting(conn, title="y", space="work", engine="ollama", started_at=at(young))
    made_at_start(conn)
    run(deps, conn, archive=30)
    assert archived(conn, meeting.id) and not archived(conn, other.id)


def test_a_start_without_an_offset_or_no_date_is_left_alone(deps):
    conn = deps.connect()
    naive = store.create_notes_meeting(
        conn, title="x", space="work", engine="ollama", started_at="2020-01-01T09:00:00"
    )
    odd = store.create_notes_meeting(conn, title="y", space="work", engine="ollama", started_at="soon")
    old = notes_meeting(conn, 800)
    result = run(deps, conn, delete=365)
    assert (result.outcome, result.deleted) == ("done", 1)
    assert ids(conn) == {naive.id, odd.id}
    assert old.id not in ids(conn)


def test_kept_recording_and_busy_meetings_are_never_touched(deps):
    conn = deps.connect()
    kept = notes_meeting(conn, 400, keep=1)
    recording = notes_meeting(conn, 100, status="recording")
    processing = notes_meeting(conn, 400, status="processing")
    asking = notes_meeting(conn, 400)
    job = store.enqueue_job(conn, asking.id, step="ask", kind="ask")
    running = notes_meeting(conn, 400)
    store.update_job(conn, store.enqueue_job(conn, running.id, step="ask", kind="ask").id, state="running")
    finished = notes_meeting(conn, 400)
    store.update_job(conn, store.enqueue_job(conn, finished.id, step="ask", kind="ask").id, state="done")
    todo = retention.plan(conn, 30, 365, NOW)
    assert todo.delete_ids == [finished.id] and todo.archive_ids == []
    store.update_meeting(conn, recording.id, status="done")  # a recording would skip the whole run
    result = run(deps, conn, archive=30, delete=365)
    assert (result.archived, result.deleted) == (1, 1)
    assert ids(conn) == {kept.id, recording.id, processing.id, asking.id, running.id}
    assert archived(conn, recording.id)
    assert not any(archived(conn, x.id) for x in (kept, processing, asking, running))
    assert store.get_job(conn, job.id).state == "queued"


def test_both_rules_together_delete_the_oldest_and_archive_the_middle(deps):
    conn = deps.connect()
    oldest = notes_meeting(conn, 800)
    middle = notes_meeting(conn, 100)
    young = notes_meeting(conn, 10)
    todo = retention.plan(conn, 90, 365, NOW)
    assert (todo.archive_ids, todo.delete_ids) == ([middle.id], [oldest.id])
    result = run(deps, conn, archive=90, delete=365)
    assert (result.archived, result.deleted) == (1, 1)
    assert ids(conn) == {middle.id, young.id}
    assert archived(conn, middle.id) and not archived(conn, young.id)


def test_an_archived_meeting_is_still_deleted_by_the_delete_rule(deps):
    conn = deps.connect()
    notes_meeting(conn, 800, archived_at=at(NOW - timedelta(days=400)))
    ran_before(conn)
    assert run(deps, conn, archive=90, delete=365).deleted == 1
    assert ids(conn) == set()


def test_a_meeting_unarchived_by_hand_is_not_archived_again(deps):
    conn = deps.connect()
    meeting = notes_meeting(conn, 100, unarchived_at=at(NOW))
    assert retention.plan(conn, 30, None, NOW).archive_ids == []
    assert run(deps, conn, archive=30).archived == 0
    assert not archived(conn, meeting.id)


def test_preview_equals_what_the_run_then_does(deps):
    conn = deps.connect()
    for days in (5, 40, 41, 200, 366, 900):
        notes_meeting(conn, days)
    notes_meeting(conn, 900, keep=1)
    todo = retention.plan(conn, 40, 365, NOW)
    before = ids(conn)
    result = run(deps, conn, archive=40, delete=365)
    assert (result.archived, result.deleted) == (len(todo.archive_ids), len(todo.delete_ids)) == (2, 2)
    assert before - ids(conn) == set(todo.delete_ids)
    assert {m for m in ids(conn) if archived(conn, m)} == set(todo.archive_ids)


def test_a_meeting_made_today_with_an_old_start_is_young(deps):
    conn = deps.connect()
    backdated = store.create_notes_meeting(
        conn, title="x", space="work", engine="ollama", started_at=at(NOW - timedelta(days=730)),
    )
    made_today = at(NOW - timedelta(hours=1))
    conn.execute("UPDATE meetings SET created_at = ? WHERE id = ?", (made_today, backdated.id))
    ran_before(conn)
    assert retention.plan(conn, 30, 365, NOW) == retention.Plan(archive_ids=[], delete_ids=[])
    result = run(deps, conn, archive=30, delete=365)
    assert (result.archived, result.deleted) == (0, 0)
    assert ids(conn) == {backdated.id} and not archived(conn, backdated.id)
    # A year on, it is as old as the day it was made.
    later = NOW + timedelta(days=366)
    assert retention.plan(conn, 30, 365, later).delete_ids == [backdated.id]


def test_an_import_with_an_old_file_date_is_young(deps, tmp_path):
    import os

    from fakes import write_wav

    mic = write_wav(tmp_path / "mic.wav")
    two_years = (datetime.now(UTC) - timedelta(days=730)).timestamp()
    os.utime(mic, (two_years, two_years))
    assert cli.main(["import", str(mic), "--no-process"], deps=deps, out=io.StringIO()) == 0
    conn = deps.connect()
    [meeting] = store.list_meetings(conn)
    store.update_meeting(conn, meeting.id, status="done")
    assert datetime.fromisoformat(meeting.started_at) < datetime.now(UTC) - timedelta(days=700)
    assert retention.plan(conn, 30, 365, datetime.now(UTC)) == retention.Plan([], [])
    conn.close()


# The clock and how many at once


def test_a_clock_earlier_than_the_last_run_changes_nothing(deps):
    conn = deps.connect()
    old = notes_meeting(conn, 800)
    middle = notes_meeting(conn, 100)
    ran_before(conn, NOW + timedelta(days=2))
    result = run(deps, conn, archive=30, delete=365)
    assert (result.outcome, result.archived, result.deleted) == ("skipped_clock", 0, 0)
    assert ids(conn) == {old.id, middle.id} and not archived(conn, middle.id)
    assert safety.list_auto_backups(deps.data_dir, safety.RETENTION_PREFIX) == []


def test_a_clock_far_past_the_newest_meeting_and_the_last_run_changes_nothing(deps):
    conn = deps.connect()
    old = notes_meeting(conn, 800)
    ran_before(conn, NOW - retention.CLOCK_JUMP_LIMIT - timedelta(minutes=1))
    first = run(deps, conn, delete=365)
    assert (first.outcome, first.deleted) == ("skipped_clock", 0)
    # A skipped run's time does not make the clock look right the next day.
    second = retention.run(deps, conn, settings(delete=365), now=lambda: NOW + timedelta(days=1))
    assert second.outcome == "skipped_clock" and old.id in ids(conn)


def test_a_clock_within_the_limit_runs(deps):
    conn = deps.connect()
    notes_meeting(conn, 800)
    ran_before(conn, NOW - retention.CLOCK_JUMP_LIMIT + timedelta(minutes=1))
    assert run(deps, conn, delete=365).deleted == 1


def test_a_new_meeting_is_enough_for_the_clock_check(deps):
    conn = deps.connect()
    old = notes_meeting(conn, 800)
    notes_meeting(conn, 3)
    assert run(deps, conn, delete=365).deleted == 1 and old.id not in ids(conn)


def many(conn, old: int, young: int) -> None:
    for _ in range(old):
        notes_meeting(conn, 800)
    for _ in range(young):
        notes_meeting(conn, 100)
    ran_before(conn)


@pytest.mark.parametrize("old, young, held", [(25, 5, True), (21, 9, True), (20, 2, False), (21, 21, False)])
def test_a_run_deleting_more_than_half_and_more_than_20_waits(deps, old, young, held):
    conn = deps.connect()
    many(conn, old, young)
    result = run(deps, conn, archive=30, delete=365)
    if held:
        assert (result.outcome, result.deleted, result.archived) == ("skipped_too_many", 0, young)
        assert (result.would_delete, result.meeting_count) == (old, old + young)
        assert len(ids(conn)) == old + young
        assert safety.list_auto_backups(deps.data_dir, safety.RETENTION_PREFIX) == []
    else:
        assert (result.outcome, result.deleted) == ("done", old)


def test_allowing_the_confirmed_number_deletes_them(deps):
    conn = deps.connect()
    many(conn, 25, 5)
    assert run(deps, conn, delete=365, allow_deletes=24).outcome == "skipped_too_many"
    result = run(deps, conn, delete=365, allow_deletes=25)
    assert (result.outcome, result.deleted) == ("done", 25)
    assert len(ids(conn)) == 5


# Validation


@pytest.mark.parametrize(
    "archive, delete, ok",
    [
        (None, None, True), (7, None, True), (None, 3650, True), (30, 31, True), (6, None, False),
        (None, 3651, False), (30, 30, False), (60, 30, False),
    ],
)
def test_days_must_be_in_range_and_delete_after_archive(archive, delete, ok):
    assert (retention.days_problem(archive, delete) is None) == ok


def test_a_settings_file_with_delete_not_after_archive_turns_delete_off(tmp_path):
    (tmp_path / "settings.json").write_text(
        '{"archive_after_days": 90, "delete_after_days": 30}', encoding="utf-8"
    )
    loaded = Settings.load(tmp_path)
    assert (loaded.archive_after_days, loaded.delete_after_days) == (90, None)


@pytest.mark.parametrize("value", [6, 3651, True, "30", 1.5])
def test_a_settings_file_with_bad_days_uses_off(tmp_path, value):
    import json

    (tmp_path / "settings.json").write_text(json.dumps({"delete_after_days": value}), encoding="utf-8")
    assert Settings.load(tmp_path).delete_after_days is None


def test_settings_api_saves_refuses_and_turns_off(deps):
    with client_for(deps) as client:
        assert client.get("/settings").json()["archive_after_days"] is None
        saved = client.patch("/settings", json={"archive_after_days": 90, "delete_after_days": 365})
        assert saved.status_code == 200
        assert (saved.json()["archive_after_days"], saved.json()["delete_after_days"]) == (90, 365)
        refused = client.patch("/settings", json={"delete_after_days": 60})
        assert refused.status_code == 409 and "more days than archive" in refused.json()["detail"]
        assert client.patch("/settings", json={"archive_after_days": 6}).status_code == 422
        assert client.patch("/settings", json={"delete_after_days": None}).json()["delete_after_days"] is None
    assert Settings.load(deps.data_dir).archive_after_days == 90


# Safety


def test_a_copy_is_made_before_deleting_and_kept_from_pruning(deps):
    conn = deps.connect()
    folder = safety.auto_folder(deps.data_dir)
    folder.mkdir()
    # Copies dated after this run's (a clock once ahead): pruning keeps the newest 5 by name.
    # Copies dated after this run's (a clock once ahead): pruning keeps the newest by name, and only
    # looks at its own prefix, so the copies made before upgrades stay as they are.
    for n in range(safety.RETENTION_KEEP + 2):
        (folder / f"meetingnotes.retention.v3.2099011{n}T000000Z.db").write_bytes(b"")
    for n in range(safety.AUTO_KEEP):
        (folder / f"meetingnotes.v3.2025011{n}T000000Z.db").write_bytes(b"")
    notes_meeting(conn, 800)
    ran_before(conn)
    assert run(deps, conn, delete=365).deleted == 1
    copies = safety.list_auto_backups(deps.data_dir, safety.RETENTION_PREFIX)
    mine = [b for b in copies if b.version == known_version()]
    assert len(mine) == 1 and mine[0].path.name.startswith(f"meetingnotes.retention.v{known_version()}.")
    copy = sqlite3.connect(mine[0].path)
    assert copy.execute("SELECT COUNT(*) FROM meetings").fetchone()[0] == 1
    copy.close()
    assert len(copies) == safety.RETENTION_KEEP + 1
    assert len(safety.list_auto_backups(deps.data_dir)) == safety.AUTO_KEEP


def test_no_copy_is_made_when_nothing_is_deleted(deps):
    conn = deps.connect()
    notes_meeting(conn, 100)
    assert run(deps, conn, archive=30, delete=365).archived == 1
    assert safety.list_auto_backups(deps.data_dir, safety.RETENTION_PREFIX) == []


@pytest.mark.parametrize("error", [OSError(28, "No space left on device"), safety.CopyCheckError("bad")])
def test_a_failed_copy_changes_nothing(deps, monkeypatch, error):
    conn = deps.connect()
    old = notes_meeting(conn, 800)
    middle = notes_meeting(conn, 100)

    def broken(*args):
        raise error

    monkeypatch.setattr(safety, "copy_database" if isinstance(error, OSError) else "check_copy", broken)
    result = run(deps, conn, archive=30, delete=365)
    assert (result.outcome, result.archived, result.deleted) == ("copy_failed", 0, 0)
    assert result.reason in ("the disk is full", "the copy did not pass its check")
    assert ids(conn) == {old.id, middle.id} and not archived(conn, middle.id)
    assert safety.list_auto_backups(deps.data_dir) == []
    assert not [p for p in safety.auto_folder(deps.data_dir).iterdir() if p.suffix == ".tmp"]


def test_a_run_is_skipped_during_a_recording(deps):
    conn = deps.connect()
    old = notes_meeting(conn, 800)
    notes_meeting(conn, 0, status="recording")
    result = run(deps, conn, archive=30, delete=365)
    assert (result.outcome, result.archived, result.deleted) == ("skipped_recording", 0, 0)
    assert old.id in ids(conn) and not archived(conn, old.id)
    assert safety.list_auto_backups(deps.data_dir) == []


def test_a_recording_started_in_this_process_skips_the_run(deps):
    conn = deps.connect()
    old = notes_meeting(conn, 800)
    assert run(deps, conn, delete=365, recording=lambda: True).outcome == "skipped_recording"
    assert old.id in ids(conn)


def test_a_recording_starting_mid_run_stops_the_deletes(deps):
    conn = deps.connect()
    first, second = notes_meeting(conn, 800), notes_meeting(conn, 900)
    ran_before(conn)
    checks = iter([False, False, True])
    result = run(deps, conn, delete=365, recording=lambda: next(checks))
    assert (result.outcome, result.deleted) == ("skipped_recording", 1)
    assert ids(conn) == {second.id}
    assert first.id not in ids(conn)


def test_runs_are_logged_with_counts_only_and_trimmed(deps):
    conn = deps.connect()
    for _ in range(store.RETENTION_RUNS_KEPT + 3):
        run(deps, conn, archive=30)
    rows = conn.execute("SELECT * FROM retention_runs").fetchall()
    assert len(rows) == store.RETENTION_RUNS_KEPT
    assert set(rows[0].keys()) == {
        "id", "ran_at", "outcome", "archived", "deleted", "reason", "would_delete", "meeting_count"
    }


# The existing delete path


def test_deletes_remove_audio_and_every_related_row(deps):
    meeting_id = add_meeting(deps, processed=True)
    folder = deps.audio_dir_for(meeting_id)
    assert (folder / "mic.wav").is_file()
    conn = deps.connect()
    store.update_meeting(conn, meeting_id, started_at=at(NOW - timedelta(days=800)))
    made_at_start(conn, meeting_id)
    store.save_note(conn, meeting_id, "a note")
    store.add_other_note(conn, meeting_id, "Colleague", "their note")
    store.add_action_item(conn, meeting_id, task="Write it")
    job = store.enqueue_job(conn, meeting_id, step="ask", kind="ask")
    store.add_question(conn, meeting_id, "Why?", job.id)
    store.update_job(conn, job.id, state="done")
    store.save_export(conn, meeting_id, "file", "work", "a.md", "0" * 64)
    keep = notes_meeting(conn, 1)
    store.save_note(conn, keep.id, "a note")

    assert run(deps, conn, delete=365).deleted == 1

    assert ids(conn) == {keep.id}
    assert not folder.exists()
    tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
    for table in tables:
        columns = [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]
        if "meeting_id" in columns:
            left = conn.execute(f"SELECT COUNT(*) FROM {table} WHERE meeting_id = ?", (meeting_id,))
            assert left.fetchone()[0] == 0, table
    assert conn.execute("SELECT COUNT(*) FROM notes_fts WHERE notes_fts MATCH 'note'").fetchone()[0] == 1


def test_a_meeting_kept_after_the_plan_is_not_deleted(deps, monkeypatch):
    conn = deps.connect()
    meeting = notes_meeting(conn, 800)
    real = retention._copy_first

    def copy_then_keep(c):
        real(c)
        store.update_meeting(conn, meeting.id, keep=1)

    monkeypatch.setattr(retention, "_copy_first", copy_then_keep)
    ran_before(conn)
    assert run(deps, conn, delete=365).deleted == 0
    assert meeting.id in ids(conn)


def test_a_job_queued_between_plan_and_delete_saves_the_meeting_and_its_audio(deps, monkeypatch):
    meeting_id = add_meeting(deps, processed=True)
    conn = deps.connect()
    store.update_meeting(conn, meeting_id, started_at=at(NOW - timedelta(days=800)))
    made_at_start(conn, meeting_id)
    other = notes_meeting(conn, 900)
    ran_before(conn)
    real = retention._copy_first
    planned = []

    def copy_then_queue(c):
        real(c)
        planned.extend(retention.plan(c, None, 365, NOW).delete_ids)
        store.enqueue_job(conn, meeting_id, step="ask", kind="ask")

    monkeypatch.setattr(retention, "_copy_first", copy_then_queue)
    result = run(deps, conn, delete=365)
    assert meeting_id in planned and result.deleted == 1
    assert ids(conn) == {meeting_id} and other.id not in ids(conn)
    assert (deps.audio_dir_for(meeting_id) / "mic.wav").is_file()


def test_a_meeting_deleted_by_someone_else_meanwhile_is_skipped(deps, monkeypatch):
    conn = deps.connect()
    gone = notes_meeting(conn, 800)
    notes_meeting(conn, 900)
    ran_before(conn)
    real = retention._copy_first

    def copy_then_delete(c):
        real(c)
        store.delete_meeting(conn, gone.id)

    monkeypatch.setattr(retention, "_copy_first", copy_then_delete)
    result = run(deps, conn, delete=365)
    assert (result.outcome, result.deleted) == ("done", 1)
    assert ids(conn) == set()


# One run at a time, and failed runs


def test_a_second_run_while_one_holds_the_lock_does_nothing(deps, capsys):
    conn = deps.connect()
    old = notes_meeting(conn, 800)
    ran_before(conn)
    held = deps.retention_lock()
    assert held.acquire()
    try:
        with pytest.raises(retention.AlreadyRunning):
            run(deps, conn, delete=365)
        deps.settings.delete_after_days = 365
        code, text = cli_run(deps, "--run")
        assert code == 0 and "running already" in text
    finally:
        held.release()
    assert old.id in ids(conn)
    assert run(deps, conn, delete=365).deleted == 1


def test_the_scheduler_tries_again_soon_when_another_run_holds_the_lock():
    clock = FakeTime(stop_after=3)
    runs = []

    def run_once():
        runs.append(clock.now)
        if len(runs) == 1:
            raise retention.AlreadyRunning
        return None

    retention.Scheduler(run_once, None, now=clock, wait=clock.wait, first_after_s=60).loop()
    assert runs == [NOW + timedelta(seconds=60), NOW + timedelta(seconds=3660)]


def test_a_failed_run_is_logged_with_the_error_type_only(deps, monkeypatch):
    conn = deps.connect()
    notes_meeting(conn, 100)

    def broken(c):
        raise sqlite3.OperationalError("disk I/O error at C:/secret/path")

    monkeypatch.setattr(store, "retention_candidates", broken)
    with pytest.raises(sqlite3.OperationalError):
        run(deps, conn, archive=30)
    last = store.last_retention_run(conn)
    assert (last.outcome, last.reason, last.archived, last.deleted) == ("error", "OperationalError", 0, 0)
    # The lock was let go: the next run goes ahead.
    monkeypatch.undo()
    assert run(deps, conn, archive=30).outcome == "done"


# Scheduler


class FakeTime:
    def __init__(self, stop_after: int):
        self.now = NOW
        self.waits: list[float] = []
        self.stop_after = stop_after

    def __call__(self) -> datetime:
        return self.now

    def wait(self, seconds: float) -> bool:
        self.waits.append(seconds)
        self.now += timedelta(seconds=seconds)
        return len(self.waits) > self.stop_after


def test_scheduler_runs_after_the_start_then_once_a_day():
    clock = FakeTime(stop_after=60)
    runs: list[datetime] = []
    scheduler = retention.Scheduler(
        lambda: runs.append(clock.now), None, now=clock, wait=clock.wait, first_after_s=120,
        check_every_s=3600,
    )
    scheduler.loop()
    assert clock.waits[0] == 120
    assert runs == [NOW + timedelta(seconds=120), NOW + timedelta(seconds=120, days=1),
                    NOW + timedelta(seconds=120, days=2)]


def test_scheduler_stops_during_the_first_wait():
    runs = []
    retention.Scheduler(runs.append, None, wait=lambda s: True).loop()
    assert runs == []


def test_scheduler_tries_again_soon_after_a_run_skipped_for_a_recording():
    clock = FakeTime(stop_after=3)
    outcomes = iter(["skipped_recording", "done", "done"])
    runs = []

    def run_once():
        runs.append(clock.now)
        return RetentionRun(id=1, ran_at="t", outcome=next(outcomes), archived=0, deleted=0, reason=None)

    retention.Scheduler(run_once, None, now=clock, wait=clock.wait, first_after_s=60).loop()
    assert runs == [NOW + timedelta(seconds=60), NOW + timedelta(seconds=3660)]


def test_scheduler_keeps_going_after_a_failed_run(caplog):
    clock = FakeTime(stop_after=26)
    calls = []

    def run_once():
        calls.append(clock.now)
        raise sqlite3.OperationalError("database is locked")

    retention.Scheduler(run_once, None, now=clock, wait=clock.wait, first_after_s=0).loop()
    assert len(calls) == 2 and "retention run failed: OperationalError" in caplog.text


def test_the_service_runs_the_rules_in_the_background(deps, monkeypatch):
    conn = deps.connect()
    old = notes_meeting(conn, 800)
    ran_before(conn, datetime.now(UTC) - timedelta(days=1))
    conn.close()
    deps.settings.delete_after_days = 365
    ran = threading.Event()
    real = retention.run

    def first_run(*args, **kwargs):
        try:
            return real(*args, **kwargs)
        finally:
            ran.set()

    monkeypatch.setattr(retention, "FIRST_RUN_AFTER_S", 0.0)
    monkeypatch.setattr(retention, "run", first_run)
    with client_for(deps, retention_schedule=True) as client:
        assert ran.wait(10)
        assert client.get(f"/meetings/{old.id}").status_code == 404
        last = client.get("/retention").json()["last_run"]
        assert (last["outcome"], last["deleted"], last["archived"]) == ("done", 1, 0)


# API


def test_archive_keep_and_the_archived_filter(deps):
    first = add_meeting(deps, processed=False)
    second = add_meeting(deps, processed=False)
    with client_for(deps) as client:
        body = client.get(f"/meetings/{first}").json()["meeting"]
        assert (body["archived"], body["keep"]) == (False, False)
        changed = client.patch(f"/meetings/{first}", json={"archived": True, "keep": True}).json()
        assert (changed["archived"], changed["keep"]) == (True, True)
        assert [m["id"] for m in client.get("/meetings").json()] == [second]
        assert [m["id"] for m in client.get("/meetings?archived=only").json()] == [first]
        assert {m["id"] for m in client.get("/meetings?archived=include").json()} == {first, second}
        assert client.get("/meetings?archived=yes").status_code == 422
        assert client.get(f"/meetings/{first}").status_code == 200
        back = client.patch(f"/meetings/{first}", json={"archived": False}).json()
        assert back["archived"] is False
    conn = deps.connect()
    assert store.get_meeting(conn, first).unarchived_at is not None
    assert store.get_meeting(conn, second).unarchived_at is None
    conn.close()


def test_search_leaves_archived_meetings_out_unless_asked(deps):
    first = add_meeting(deps)
    second = add_meeting(deps)
    with client_for(deps) as client:
        client.put(f"/meetings/{first}/note", json={"body_markdown": "budget"})
        client.put(f"/meetings/{second}/note", json={"body_markdown": "budget"})
        client.patch(f"/meetings/{first}", json={"archived": True})

        def found(**extra):
            body = client.post("/search", json={"q": "budget", **extra}).json()
            return [x["meeting"]["id"] for x in body["meetings"]]

        assert found() == [second]
        assert sorted(found(archived="include")) == sorted([first, second])
        assert found(archived="only") == [first]


def test_open_action_items_of_archived_meetings_are_left_out(deps):
    first = add_meeting(deps, processed=False)
    second = add_meeting(deps, processed=False)
    conn = deps.connect()
    store.add_action_item(conn, first, task="open one")
    done = store.add_action_item(conn, first, task="done one")
    store.update_action_item(conn, first, done.id, done=True)
    store.add_action_item(conn, second, task="other")
    conn.close()
    with client_for(deps) as client:
        client.patch(f"/meetings/{first}", json={"archived": True})
        tasks = [i["task"] for i in client.get("/action-items").json()]
        assert sorted(tasks) == ["done one", "other"]
        everything = client.get("/action-items?include_archived=true").json()
        assert len(everything) == 3
        assert len(client.get(f"/action-items?meeting_id={first}").json()) == 2


def test_preview_route_counts_and_changes_nothing(deps):
    conn = deps.connect()
    now = datetime.now(UTC)
    for days in (10, 100, 800):
        store.create_notes_meeting(
            conn, title="x", space="work", engine="ollama", started_at=at(now - timedelta(days=days))
        )
    made_at_start(conn)
    revision = store.revision(conn)
    conn.close()
    with client_for(deps) as client:
        both = client.get("/retention/preview?archive_days=30&delete_days=365").json()
        assert both == {
            "archive_days": 30, "delete_days": 365, "archive_count": 1, "delete_count": 1, "problem": None
        }
        only = client.get("/retention/preview?archive_days=30").json()
        assert (only["archive_count"], only["delete_count"]) == (2, None)
        wrong = client.get("/retention/preview?archive_days=400&delete_days=365").json()
        assert "more days than archive" in wrong["problem"]
        assert client.get("/retention/preview?delete_days=3").status_code == 422
        status = client.get("/retention").json()
        assert status == {"archive_after_days": None, "delete_after_days": None, "last_run": None}
    conn = deps.connect()
    assert store.revision(conn) == revision and len(store.meeting_ids(conn)) == 3
    conn.close()


def wait_for_run(client, deps, outcome, seconds=10.0):
    """The saved result of a run that is over: it saves the result a moment before it lets go of its lock."""
    import time

    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        last = client.get("/retention").json()["last_run"]
        if last and last["outcome"] == outcome:
            held = deps.retention_lock()
            assert held.acquire(timeout=seconds), "the run never ended"
            held.release()
            return last
        time.sleep(0.05)
    raise AssertionError(f"no {outcome} run")


def test_the_run_route_deletes_the_confirmed_number_in_the_background(deps):
    conn = deps.connect()
    now = datetime.now(UTC)
    for days in [800] * 25 + [100] * 5:
        store.create_notes_meeting(
            conn, title="x", space="work", engine="ollama", started_at=at(now - timedelta(days=days))
        )
    made_at_start(conn)
    ran_before(conn, now - timedelta(days=1))
    conn.close()
    with client_for(deps) as client:
        assert client.post("/retention/run", json={"allow_deletes": 25}).status_code == 409
        client.patch("/settings", json={"delete_after_days": 365})
        assert client.post("/retention/run", json={"allow_deletes": -1}).status_code == 422
        held = deps.retention_lock()
        assert held.acquire()
        busy = client.post("/retention/run", json={"allow_deletes": 25})
        held.release()
        assert busy.status_code == 409 and "running already" in busy.json()["detail"]
        assert client.post("/retention/run", json={"allow_deletes": 10}).status_code == 202
        last = wait_for_run(client, deps, "skipped_too_many")
        assert (last["would_delete"], last["meeting_count"], last["deleted"]) == (25, 30, 0)
        assert client.post("/retention/run", json={"allow_deletes": 25}).status_code == 202
        last = wait_for_run(client, deps, "done")
        assert last["deleted"] == 25
        assert len(client.get("/meetings").json()) == 5
        status = client.get("/backup").json()
        assert (status["retention_count"], status["retention_keep"]) == (1, safety.RETENTION_KEEP)
        assert status["automatic_count"] == 0


# CLI


def cli_run(deps, *argv) -> tuple[int, str]:
    out = io.StringIO()
    code = cli.main(["retention", *argv], deps=deps, out=out)
    return code, out.getvalue()


def test_cli_preview_counts_and_run_applies_the_saved_rules(deps, capsys):
    conn = deps.connect()
    now = datetime.now(UTC)
    for days in (100, 800):
        store.create_notes_meeting(
            conn, title="Secret title", space="work", engine="ollama",
            started_at=at(now - timedelta(days=days)),
        )
    made_at_start(conn)
    conn.close()
    code, text = cli_run(deps, "--preview")
    assert code == 0 and "Both rules are off" in text
    deps.settings.archive_after_days, deps.settings.delete_after_days = 30, 365
    code, text = cli_run(deps, "--preview")
    assert code == 0
    assert "Archive after 30 days: 1 meeting(s) would be archived." in text
    assert "Delete after 365 days: 1 meeting(s) would be deleted." in text
    conn = deps.connect()
    assert len(store.meeting_ids(conn)) == 2 and store.last_retention_run(conn) is None
    conn.close()
    code, text = cli_run(deps, "--run")
    assert code == 0 and "1 meeting(s) archived, 1 deleted." in text
    assert "Secret title" not in text + capsys.readouterr().err
    assert len(safety.list_auto_backups(deps.data_dir, safety.RETENTION_PREFIX)) == 1
    assert safety.list_auto_backups(deps.data_dir) == []


def test_cli_says_what_to_check_and_how_to_go_ahead(deps, capsys):
    conn = deps.connect()
    now = datetime.now(UTC)
    for days in [800] * 22 + [100] * 2:
        store.create_notes_meeting(
            conn, title="x", space="work", engine="ollama", started_at=at(now - timedelta(days=days))
        )
    made_at_start(conn)
    ran_before(conn, now + timedelta(days=1))
    conn.close()
    deps.settings.delete_after_days = 365
    assert cli_run(deps, "--run")[0] == 1
    assert "clock looks wrong" in capsys.readouterr().err
    conn = deps.connect()
    conn.execute("DELETE FROM retention_runs")
    ran_before(conn, now - timedelta(days=1))
    conn.close()
    assert cli_run(deps, "--run")[0] == 1
    err = capsys.readouterr().err
    assert "would delete 22 of 24 meetings" in err and "retention --run --allow-many" in err
    code, text = cli_run(deps, "--run", "--allow-many")
    assert code == 0 and "0 meeting(s) archived, 22 deleted." in text
    assert cli_run(deps, "--preview", "--allow-many")[0] == 2


def test_cli_backup_list_shows_the_copies_before_deletes_on_their_own(deps):
    folder = safety.auto_folder(deps.data_dir)
    folder.mkdir()
    (folder / "meetingnotes.retention.v13.20261201T000000Z.db").write_bytes(b"x")
    out = io.StringIO()
    assert cli.main(["backup", "--list"], deps=deps, out=out) == 0
    text = out.getvalue()
    assert "No database copies made before an upgrade yet." in text
    assert "before the rules for old meetings deleted meetings" in text
    assert "meetingnotes.retention.v13." in text


def test_cli_needs_preview_or_run(deps):
    assert cli_run(deps, "--preview", "--run")[0] == 2
    assert cli_run(deps)[0] == 2


def test_cli_run_says_when_the_copy_failed(deps, monkeypatch, capsys):
    conn = deps.connect()
    store.create_notes_meeting(
        conn, title="x", space="work", engine="ollama", started_at="2020-01-01T00:00:00+00:00"
    )
    made_at_start(conn)
    ran_before(conn, datetime.now(UTC) - timedelta(days=1))
    conn.close()
    deps.settings.delete_after_days = 365

    def full(*args):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(safety, "copy_database", full)
    code, _ = cli_run(deps, "--run")
    assert code == 1
    assert "nothing was changed" in capsys.readouterr().err


# Migration 12


def test_migration_12_adds_archive_and_keep_to_a_version_11_database(tmp_path, monkeypatch):
    path = tmp_path / "old.db"
    old = database_at(path, monkeypatch, 11)
    old.executescript(
        """
        INSERT INTO meetings (id, title, started_at, space, status, engine, recorded)
          VALUES (1, 'Old', '2026-03-02T09:00:00Z', 'work', 'done', 'claude', 0);
        """
    )
    old.close()
    conn = connect(path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == known_version()
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    meeting = store.get_meeting(conn, 1)
    assert (meeting.archived_at, meeting.unarchived_at, meeting.keep) == (None, None, False)
    assert meeting.created_at == "2026-03-02T09:00:00Z"
    assert meeting.title == "Old"
    assert store.last_retention_run(conn) is None
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("UPDATE meetings SET keep = 2 WHERE id = 1")
    [copy] = safety.list_auto_backups(tmp_path)
    assert copy.version == 11
    conn.close()


def test_make_deps_data_folder_is_the_test_folder(tmp_path, monkeypatch):
    deps = make_deps(tmp_path, monkeypatch)
    assert deps.data_dir == tmp_path

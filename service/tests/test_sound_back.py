"""The sound of one meeting, copied back from a backup to transcribe the meeting again."""

import errno
import json
import shutil
import sqlite3
import threading
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from fakes import FakeEngine, make_deps, queue_wav_meeting, write_wav
from meetingnotes import backup, jobqueue, pipeline, sound_back, store
from meetingnotes.app import delete_meeting
from test_api import client_for, client_with_worker, wait_for_status
from test_backup import link_folder
from test_transcribe_again import ByLanguage, said

GONE = "2026-03-01T00:00:00+00:00"


@pytest.fixture
def app(tmp_path, monkeypatch):
    engine = FakeEngine(reply="Summary")
    return make_deps(tmp_path / "data", monkeypatch, transcriber=ByLanguage(), engine=engine)


@pytest.fixture
def db(app):
    conn = app.connect()
    yield conn
    conn.close()


@pytest.fixture
def backups(tmp_path):
    folder = tmp_path / "backups"
    folder.mkdir()
    return folder


def meeting_in_swedish(app, db, seconds=0.3):
    meeting, _ = queue_wav_meeting(app, db, title="Planning", seconds=seconds)
    write_wav(app.audio_dir_for(meeting.id) / "system.wav", seconds)
    app.job_runner(db).run_next()
    return store.get_meeting(db, meeting.id)


def back_up(app, backups):
    return backup.run_backup(backup.make_plan(app.data_dir), app.data_dir, backups).folder


def delete_sound(app, db, meeting):
    """As the app does when its time has come."""
    store.update_meeting(db, meeting.id, audio_delete_after=GONE)
    pipeline.cleanup(app.pipeline_context(db), 0, lambda p: None)
    assert not app.audio_dir_for(meeting.id).exists()
    return store.get_meeting(db, meeting.id)


def without_sound(app, db, backups):
    """A meeting whose sound is only in a backup: the meeting, its sound and the backup."""
    meeting = meeting_in_swedish(app, db)
    sound = sound_of(app, meeting)
    made = back_up(app, backups)
    return delete_sound(app, db, meeting), sound, made


def sound_of(app, meeting):
    folder = app.audio_dir_for(meeting.id)
    return {path.name: path.read_bytes() for path in folder.iterdir()} if folder.exists() else {}


def again(app, db, meeting, backups):
    job = jobqueue.transcribe_again(db, meeting.id, "no", sound_from=backups, settings=app.settings)
    app.job_runner(db).run_next()
    return store.get_job(db, job.id)


def everything(folder):
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


def test_the_sound_comes_back_and_the_meeting_is_written_in_the_chosen_language(app, db, backups):
    meeting, sound, made = without_sound(app, db, backups)
    in_backup = everything(made)
    heard = {}
    app.transcriber.hook = lambda track: heard.update(sound_of(app, meeting))

    before = datetime.now().astimezone()
    job = again(app, db, meeting, backups)

    assert (job.state, job.error) == ("done", None)
    assert heard == sound == sound_of(app, meeting)
    after = store.get_meeting(db, meeting.id)
    assert (after.status, after.language, after.audio_deleted_at) == ("done", "no", None)
    assert [text for _, text in said(db, meeting.id)][0] == "hei alle sammen"
    # Kept as long as that of a new meeting, and then it goes again.
    until = datetime.fromisoformat(after.audio_delete_after)
    assert timedelta(hours=23) < until - before < timedelta(hours=25)
    delete_sound(app, db, after)
    # The backup is only read.
    assert everything(made) == in_backup


def test_everything_else_stays_as_it_is(app, db, backups):
    meeting, _, _ = without_sound(app, db, backups)
    # All of this is newer than the backup.
    store.update_meeting(db, meeting.id, title="A better title")
    store.save_note(db, meeting.id, "written after the backup")
    other = meeting_in_swedish(app, db)
    store.save_note(db, other.id, "another meeting")
    app.settings.save(app.data_dir)
    settings = (app.data_dir / "settings.json").read_bytes()
    other_sound, other_lines = sound_of(app, other), said(db, other.id)

    assert again(app, db, meeting, backups).state == "done"

    assert store.get_meeting(db, meeting.id).title == "A better title"
    assert store.get_note(db, meeting.id) == "written after the backup"
    assert store.get_meeting(db, other.id) == other
    assert store.get_note(db, other.id) == "another meeting"
    assert (sound_of(app, other), said(db, other.id)) == (other_sound, other_lines)
    assert (app.data_dir / "settings.json").read_bytes() == settings


def test_the_newest_backup_that_has_it_is_used(app, db, backups):
    meeting = meeting_in_swedish(app, db)
    first, second = back_up(app, backups), back_up(app, backups)
    meeting = delete_sound(app, db, meeting)
    back_up(app, backups)  # made after the sound was deleted
    for made, hour in ((first, 8), (second, 9)):
        manifest = json.loads((made / "backup.json").read_text())
        manifest["created_at"] = f"2026-03-02T{hour:02}:00:00Z"
        (made / "backup.json").write_text(json.dumps(manifest))

    found = sound_back.find_sound(backups, meeting)
    assert [copy.folder.parent.parent.name for copy in found] == [second.name, first.name]
    assert found[0].size == sum(p.stat().st_size for p in (second / f"audio/{meeting.id}").iterdir())
    # The folder of one backup may be chosen as well.
    assert len(sound_back.find_sound(first, meeting)) == 1


def test_a_backup_whose_sound_has_changed_is_not_used(app, db, backups):
    meeting, _, made = without_sound(app, db, backups)
    path = made / f"audio/{meeting.id}/system.wav"
    path.write_bytes(path.read_bytes()[:-2] + b"xx")

    job = again(app, db, meeting, backups)

    assert job.state == "failed" and "has changed since the backup was made" in job.error
    assert (job.sound_from, job.sound_copied) == (str(backups), False)
    assert store.get_meeting(db, meeting.id) == meeting
    assert sound_of(app, meeting) == {} and not app.audio_dir_for(meeting.id).exists()


@pytest.mark.parametrize("fault", ["changed", "not read"])
def test_an_older_backup_helps_when_the_newest_cannot_be_used(app, db, backups, monkeypatch, fault):
    meeting = meeting_in_swedish(app, db)
    sound = sound_of(app, meeting)
    back_up(app, backups)
    back_up(app, backups)
    meeting = delete_sound(app, db, meeting)
    newest = sound_back.find_sound(backups, meeting)[0].folder / "mic.wav"
    if fault == "changed":
        newest.write_bytes(newest.read_bytes()[:-2] + b"xx")
    else:
        failing_open(monkeypatch, newest)

    job = again(app, db, meeting, backups)
    assert (job.state, job.sound_copied) == ("done", True)
    assert sound_of(app, meeting) == sound


def failing_open(monkeypatch, path):
    """A bad sector, or a file this person may not read."""
    really_open = open

    def opened(name, *args, **kwargs):
        if str(name).endswith(str(path)):
            raise PermissionError(errno.EACCES, "denied")
        return really_open(name, *args, **kwargs)

    monkeypatch.setattr(sound_back, "open", opened, raising=False)


def test_a_backup_that_cannot_be_read_is_not_taken_for_a_full_disk(app, db, backups, monkeypatch):
    meeting, _, _ = without_sound(app, db, backups)
    failing_open(monkeypatch, sound_back.find_sound(backups, meeting)[0].folder / "system.wav")
    job = again(app, db, meeting, backups)
    assert job.state == "failed" and "in the backup could not be read" in job.error
    assert store.get_meeting(db, meeting.id) == meeting and not app.audio_dir_for(meeting.id).exists()


def drop_track(made, meeting, track):
    """As when the sound was deleted while the backup was made."""
    name = f"audio/{meeting.id}/{track}.wav"
    (made / name).unlink()
    manifest = json.loads((made / "backup.json").read_text())
    manifest["files"] = [entry for entry in manifest["files"] if entry["path"] != name]
    (made / "backup.json").write_text(json.dumps(manifest))


def test_a_backup_with_one_of_two_tracks_is_not_offered(app, db, backups):
    meeting, _, made = without_sound(app, db, backups)
    drop_track(made, meeting, "system")
    assert sound_back.find_sound(backups, meeting) == []


def test_a_track_without_words_may_be_missing(app, db, backups):
    meeting = meeting_in_swedish(app, db)
    store.replace_segments(db, meeting.id, [], track="mic")
    made = back_up(app, backups)
    drop_track(made, meeting, "mic")
    assert len(sound_back.find_sound(backups, meeting)) == 1


@pytest.mark.parametrize(
    "change", ["another meeting", "gone file", "other size", "no database", "newer", "link"]
)
def test_a_backup_that_cannot_give_the_sound_is_not_offered(app, db, backups, tmp_path, change):
    meeting, _, made = without_sound(app, db, backups)
    assert len(sound_back.find_sound(backups, meeting)) == 1
    audio = made / f"audio/{meeting.id}"
    if change == "another meeting":
        # The number of a deleted meeting is given to a later one.
        db.execute("UPDATE meetings SET created_at = '2026-05-05T05:05:05+00:00' WHERE id = ?", (meeting.id,))
        meeting = store.get_meeting(db, meeting.id)
    elif change == "gone file":
        (audio / "mic.wav").unlink()
    elif change == "other size":
        write_wav(audio / "mic.wav", 0.1)
    elif change == "no database":
        (made / "meetingnotes.db").unlink()
    elif change == "newer":
        manifest = json.loads((made / "backup.json").read_text())
        manifest["schema_version"] += 1
        (made / "backup.json").write_text(json.dumps(manifest))
    elif change == "link":
        shutil.move(audio, tmp_path / "elsewhere")
        link_folder(tmp_path / "elsewhere", audio)
    assert sound_back.find_sound(backups, meeting) == []


def test_a_changed_start_time_is_still_the_same_meeting(app, db, backups):
    meeting, _, _ = without_sound(app, db, backups)
    store.update_meeting(db, meeting.id, started_at="2026-01-01T10:00:00+00:00")
    assert sound_back.find_sound(backups, store.get_meeting(db, meeting.id))


def test_a_backup_from_before_meetings_had_a_creation_time(app, db, backups):
    meeting, _, made = without_sound(app, db, backups)
    old = sqlite3.connect(made / "meetingnotes.db")
    with old:
        # The upgrade filled the creation time in from the start.
        old.execute("UPDATE meetings SET created_at = NULL, started_at = ?", (meeting.created_at,))
    old.close()
    assert sound_back.find_sound(backups, meeting)


def test_a_stop_while_it_is_copied_leaves_the_meeting_as_it_was(app, db, backups, monkeypatch):
    meeting, _, _ = without_sound(app, db, backups)
    lines = said(db, meeting.id)
    copy_file, copied = sound_back._copy_file, []

    def then_stopped(*args):
        copy_file(*args)
        copied.append(args)
        if len(copied) == 1:
            assert len(sound_of(app, meeting)) == 1
            jobqueue.stop_transcription(db, meeting.id)

    monkeypatch.setattr(sound_back, "_copy_file", then_stopped)
    jobqueue.transcribe_again(db, meeting.id, "no", sound_from=backups)
    app.job_runner(db).run_next()

    assert copied and store.get_meeting(db, meeting.id) == meeting
    assert said(db, meeting.id) == lines
    assert not app.audio_dir_for(meeting.id).exists()


def test_a_meeting_deleted_while_its_sound_is_copied_leaves_nothing(app, db, backups, monkeypatch):
    meeting, _, _ = without_sound(app, db, backups)
    copy_file = sound_back._copy_file

    def then_deleted(*args):
        copy_file(*args)
        found = store.get_meeting(db, meeting.id) if meeting.id in store.meeting_ids(db) else None
        if found:
            assert delete_meeting(app, db, found)

    monkeypatch.setattr(sound_back, "_copy_file", then_deleted)
    jobqueue.transcribe_again(db, meeting.id, "no", sound_from=backups)
    app.job_runner(db).run_next()
    assert store.meeting_ids(db) == set() and not app.audio_dir_for(meeting.id).exists()


def test_a_process_that_ends_between_the_two_tracks_copies_both_again(app, db, backups, monkeypatch):
    """The microphone alone would give a transcript that is half in the old language."""
    meeting, sound, _ = without_sound(app, db, backups)
    replace_file = sound_back.replace_file

    def killed(source, target):
        if target.name == "system.wav":
            raise KeyboardInterrupt
        replace_file(source, target)

    monkeypatch.setattr(sound_back, "replace_file", killed)
    monkeypatch.setattr(sound_back, "_remove", lambda paths: False)  # nothing runs after a kill
    job = jobqueue.transcribe_again(db, meeting.id, "no", sound_from=backups)
    with pytest.raises(KeyboardInterrupt):
        app.job_runner(db).run_next()
    assert set(sound_of(app, meeting)) == {"mic.wav", "system.wav.part"}
    assert store.get_meeting(db, meeting.id).audio_deleted_at is None

    monkeypatch.undo()
    app.job_runner(db).run_next()
    assert store.get_job(db, job.id).state == "done"
    assert sound_of(app, meeting) == sound
    texts = [text for _, text in said(db, meeting.id)]
    assert texts == ["hei alle sammen", "vi ses i morgen", "høres bra ut"]


def test_a_copy_that_another_program_holds_goes_when_it_can(app, db, backups, monkeypatch):
    """On Windows a virus scanner can hold a file that was just written."""
    meeting, _, _ = without_sound(app, db, backups)
    copy_file, unlink = sound_back._copy_file, Path.unlink

    def full_after_both(source, target, *args):
        copy_file(source, target, *args)
        if target.name == "system.wav.part":
            raise OSError(errno.ENOSPC, "No space left on device")

    def held(path, **kwargs):
        if path.name == "mic.wav.part":
            raise PermissionError(errno.EACCES, "in use")
        unlink(path, **kwargs)

    monkeypatch.setattr(sound_back, "_copy_file", full_after_both)
    monkeypatch.setattr(Path, "unlink", held)
    job = again(app, db, meeting, backups)
    # The first error is the one that is told, and the other file is gone.
    assert "the disk is full" in job.error
    assert set(sound_of(app, meeting)) == {"mic.wav.part"}
    idle(app, db)
    assert set(sound_of(app, meeting)) == {"mic.wav.part"}

    monkeypatch.undo()
    idle(app, db)
    assert not app.audio_dir_for(meeting.id).exists()


def test_the_room_for_a_meeting_that_is_being_recorded_is_left_alone(app, db, backups, monkeypatch):
    meeting, _, _ = without_sound(app, db, backups)
    now = store.create_meeting(db, title="Now", space="work", engine="ollama")
    assert store.get_meeting(db, now.id).status == "recording"
    # Enough for this one, but not for hours of the other.
    free = 300 * 1024 * 1024
    monkeypatch.setattr(sound_back.shutil, "disk_usage", lambda path: shutil._ntuple_diskusage(10, 9, free))
    job = again(app, db, meeting, backups)
    assert job.state == "failed" and "is being recorded" in job.error
    assert store.get_meeting(db, meeting.id) == meeting
    assert not app.audio_dir_for(meeting.id).exists()

    store.update_meeting(db, now.id, status="done")
    jobqueue.retry(db, meeting.id)
    app.job_runner(db).run_next()
    assert store.get_meeting(db, meeting.id).language == "no"


@pytest.mark.parametrize("then", ["retry", "ask again", "ask with the folder", "ask after a new summary"])
def test_sound_in_place_that_cannot_be_taken_away_keeps_its_date(app, db, backups, monkeypatch, then):
    meeting, _, _ = without_sound(app, db, backups)
    replace_file, unlink = sound_back.replace_file, Path.unlink

    def held_target(source, target):
        if target.name == "system.wav":
            raise PermissionError(errno.EACCES, "in use")
        replace_file(source, target)

    def held(path, **kwargs):
        if path.name == "mic.wav":
            raise PermissionError(errno.EACCES, "in use")
        unlink(path, **kwargs)

    monkeypatch.setattr(sound_back, "replace_file", held_target)
    monkeypatch.setattr(Path, "unlink", held)
    job = again(app, db, meeting, backups)
    assert (job.state, job.sound_copied) == ("failed", False)
    kept = store.get_meeting(db, meeting.id)
    assert set(sound_of(app, meeting)) == {"mic.wav"}
    assert kept.audio_deleted_at is None and kept.audio_delete_after

    # Nobody makes do with the one track.
    monkeypatch.undo()
    if then == "retry":
        jobqueue.retry(db, meeting.id)
    else:
        if "summary" in then:
            jobqueue.redo_summary(db, meeting.id)
            app.job_runner(db).run_next()
        jobqueue.transcribe_again(db, meeting.id, "no", sound_from=backups if "folder" in then else None)
    app.job_runner(db).run_next()
    assert set(sound_of(app, meeting)) == {"mic.wav", "system.wav"}
    assert store.get_meeting(db, meeting.id).language == "no"


def idle(app, db):
    """One round of a worker that has no job."""
    stop = threading.Event()
    stop.wait = lambda seconds: stop.set()
    app.job_runner(db).run_forever(stop)


@pytest.mark.parametrize("at", ["space", "write", "database", "replace"])
def test_a_full_disk_leaves_the_meeting_as_it_was(app, db, backups, monkeypatch, at):
    meeting, _, _ = without_sound(app, db, backups)
    lines = said(db, meeting.id)
    full = OSError(errno.ENOSPC, "No space left on device")
    if at == "space":
        monkeypatch.setattr(sound_back.shutil, "disk_usage", lambda path: shutil._ntuple_diskusage(10, 9, 1))
    elif at == "write":
        monkeypatch.setattr(sound_back.os, "fsync", lambda fd: (_ for _ in ()).throw(full))
    elif at == "database":
        no_room = sqlite3.OperationalError("database or disk is full")
        no_room.sqlite_errorcode = sqlite3.SQLITE_FULL
        monkeypatch.setattr(sound_back, "sound_kept_until", lambda ctx: (_ for _ in ()).throw(no_room))
    else:
        replace, done = sound_back.replace_file, []

        def second_fails(source, target):
            if done:
                raise full
            done.append(replace(source, target))

        monkeypatch.setattr(sound_back, "replace_file", second_fails)

    job = again(app, db, meeting, backups)

    assert job.state == "failed"
    assert ("not enough free space" if at == "space" else "the disk is full") in job.error
    assert store.get_meeting(db, meeting.id) == meeting
    assert said(db, meeting.id) == lines
    assert not app.audio_dir_for(meeting.id).exists()

    # A retry copies it again once there is room.
    monkeypatch.undo()
    jobqueue.retry(db, meeting.id)
    app.job_runner(db).run_next()
    assert store.get_meeting(db, meeting.id).language == "no"


def test_a_drive_that_is_gone_when_its_turn_comes(app, db, backups):
    meeting, _, _ = without_sound(app, db, backups)
    job = jobqueue.transcribe_again(db, meeting.id, "no", sound_from=backups)
    shutil.rmtree(backups)
    app.job_runner(db).run_next()
    job = store.get_job(db, job.id)
    assert job.state == "failed" and "Connect its drive" in job.error
    # The folder's name is not in what is stored and shown.
    assert "backups" not in job.error
    assert store.get_meeting(db, meeting.id) == meeting


def test_sound_that_came_back_is_not_copied_again_after_a_failure(app, db, backups):
    meeting, sound, _ = without_sound(app, db, backups)

    def broken(track):
        raise RuntimeError("driver reset")

    app.transcriber.hook = broken
    assert again(app, db, meeting, backups).state == "failed"
    kept = store.get_meeting(db, meeting.id)
    # It is there now, with a date on which it goes.
    assert sound_of(app, meeting) == sound
    assert kept.audio_deleted_at is None and kept.audio_delete_after

    shutil.rmtree(backups)
    app.transcriber.hook = None
    jobqueue.retry(db, meeting.id)
    app.job_runner(db).run_next()
    assert store.get_meeting(db, meeting.id).language == "no"


def test_sound_that_went_again_after_a_failure_is_copied_once_more(app, db, backups):
    """With 0 hours to keep the sound, it goes as soon as the job is over."""
    meeting, sound, _ = without_sound(app, db, backups)
    app.settings.audio_retention_hours = 0
    app.settings.save(app.data_dir)

    def broken(track):
        raise RuntimeError("driver reset")

    app.transcriber.hook = broken
    job = again(app, db, meeting, backups)
    idle(app, db)
    assert sound_of(app, meeting) == {}
    # The page still says that it failed, and offers Retry.
    assert (job.state, job.sound_from) == ("failed", str(backups))

    heard = {}
    app.transcriber.hook = lambda track: heard.update(sound_of(app, meeting))
    jobqueue.retry(db, meeting.id)
    app.job_runner(db).run_next()
    assert heard == sound and sound_of(app, meeting) == {}
    assert store.get_meeting(db, meeting.id).language == "no"


def test_a_meeting_with_its_own_sound_does_not_look_in_the_backup(app, db, backups):
    meeting = meeting_in_swedish(app, db)
    back_up(app, backups)
    job = jobqueue.transcribe_again(db, meeting.id, "no", sound_from=backups)
    assert job.sound_from is None


def test_half_a_copy_from_a_run_that_was_cut_off_is_deleted(app, db):
    meeting = delete_sound(app, db, meeting_in_swedish(app, db))
    kept = meeting_in_swedish(app, db)
    folder = app.audio_dir_for(meeting.id)
    folder.mkdir()
    (folder / "mic.wav.part").write_bytes(b"half")

    idle(app, db)
    assert not folder.exists()
    assert set(sound_of(app, kept)) == {"mic.wav", "system.wav"}

    folder.mkdir()
    (folder / "mic.wav.part").write_bytes(b"half")
    pipeline.delete_audio(str(folder))
    assert not folder.exists()


def test_api_says_which_backup_has_it_and_transcribes_from_there(app, db, backups):
    meeting, _, made = without_sound(app, db, backups)
    size = sum(p.stat().st_size for p in (made / f"audio/{meeting.id}").iterdir())
    url = f"/meetings/{meeting.id}"
    with client_with_worker(app) as client:
        nowhere = client.get(f"{url}/sound-in-backups").json()
        assert nowhere == {"folder": "", "folder_problem": None, "found": None}

        looked = client.get(f"{url}/sound-in-backups", params={"folder": str(backups)}).json()
        assert (looked["folder"], looked["folder_problem"]) == (str(backups), None)
        assert looked["found"]["bytes"] == size
        assert datetime.fromisoformat(looked["found"]["created_at"])

        app.settings.backup_dir = str(backups)
        assert client.get(f"{url}/sound-in-backups").json() == looked

        manifest = (made / "backup.json").read_text()
        newer = json.loads(manifest) | {"schema_version": 999}
        (made / "backup.json").write_text(json.dumps(newer))
        looked = client.get(f"{url}/sound-in-backups").json()
        assert looked["found"] is None and "made by a newer version" in looked["folder_problem"]
        (made / "backup.json").write_text(manifest)

        body = {"language": "no", "backup_folder": str(backups)}
        response = client.post(f"{url}/transcribe-again", json=body)
        assert response.status_code == 202
        assert (response.json()["language"], response.json()["from_backup"]) == ("no", True)
        assert wait_for_status(client, meeting.id, "done")["meeting"]["language"] == "no"


def test_api_refuses_in_plain_words(app, db, backups, tmp_path):
    meeting, _, made = without_sound(app, db, backups)
    url = f"/meetings/{meeting.id}"
    with client_for(app) as client:
        refused = client.post(f"{url}/transcribe-again", json={"language": "no"})
        assert refused.status_code == 409 and "was deleted" in refused.json()["detail"]
        shutil.rmtree(made)
        body = {"language": "no", "backup_folder": str(backups)}
        refused = client.post(f"{url}/transcribe-again", json=body)
        assert refused.status_code == 409 and "No backup in that folder" in refused.json()["detail"]
        assert client.get(f"{url}/sound-in-backups", params={"folder": str(backups)}).json()["found"] is None
        missing = client.get(f"{url}/sound-in-backups", params={"folder": str(tmp_path / "none")}).json()
        assert "Connect its drive" in missing["folder_problem"] and missing["found"] is None
        assert client.get(f"{url}/sound-in-backups", params={"folder": "backups"}).status_code == 422
        assert client.get("/meetings/99/sound-in-backups").status_code == 404

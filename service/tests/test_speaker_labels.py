"""Speaker labelling through the pipeline and the job queue, with a fake diarizer."""

import logging
import re
import sqlite3

import numpy as np
import pytest
import soundfile as sf

from fakes import SECRET_SPEECH, FakeDiarizer, FakeEngine, FakeTranscriber, make_ctx, summary_count, write_wav
from meetingnotes import jobqueue, pipeline, store
from meetingnotes.core.word_times import packed
from meetingnotes.db.connection import connect, known_version, migrate
from meetingnotes.jobqueue import JobRunner
from meetingnotes.models import Segment, job_steps
from meetingnotes.pipeline import PipelineError
from meetingnotes.ports import SpeakerTurn
from meetingnotes.speakers import SpeakersUnavailableError

SPEECH = {
    "mic": [Segment(0, 1000, "hello all", "mic")],
    "system": [
        Segment(1500, 3000, SECRET_SPEECH, "system"),
        Segment(3200, 5000, "second voice", "system"),
        Segment(5200, 7000, "first voice again", "system"),
    ],
}
TURNS = [
    SpeakerTurn(1400, 3100, "SPEAKER_07"),
    SpeakerTurn(3100, 5100, "SPEAKER_02"),
    SpeakerTurn(5100, 7100, "SPEAKER_07"),
]


def meeting_with_audio(conn, folder, *, tracks=("mic", "system"), seconds=1.0, **fields):
    folder.mkdir(parents=True, exist_ok=True)
    for track in tracks:
        write_wav(folder / f"{track}.wav", seconds)
    meeting = store.create_meeting(conn, title="Sync", space="work", engine="ollama", audio_dir=str(folder))
    meeting = store.update_meeting(conn, meeting.id, status="queued", **fields)
    store.enqueue_job(conn, meeting.id)
    return meeting


def runner(ctx):
    return JobRunner(ctx, is_recording=lambda: False, set_low_priority=lambda low: None)


def process(conn, tmp_path, *, diarizer=None, engine=None, label=True, **kwargs):
    ctx = make_ctx(conn, transcriber=FakeTranscriber(SPEECH), diarizer=diarizer, engine=engine)
    meeting = meeting_with_audio(conn, tmp_path / "a", label_speakers=label, **kwargs)
    assert runner(ctx).run_next()
    return ctx, store.get_meeting(conn, meeting.id)


def speakers_of(conn, meeting_id):
    return [(s.track, s.speaker) for s in store.get_segments(conn, meeting_id)]


# During processing


class FetchedFake(FakeDiarizer):
    """Its model is here only when `here`; keeps the order of what is asked of it."""

    def __init__(self, here):
        super().__init__(TURNS)
        self.here = here
        self.asked = []

    def fetch_ahead(self):
        self.asked.append("fetch")

    def is_fetching(self):
        return not self.here

    def wait_for_model(self, on_progress, seconds):
        self.asked.append(seconds)
        return self.here


def test_the_summary_does_not_wait_long_for_the_model_and_labels_can_come_later(conn, tmp_path):
    diarizer = FetchedFake(here=False)
    ctx, meeting = process(conn, tmp_path, diarizer=diarizer)
    assert diarizer.asked == ["fetch", pipeline.MODEL_WAIT_S] and diarizer.calls == []
    assert (meeting.status, meeting.labels_state) == ("done", "skipped")
    assert meeting.labels_reason == pipeline.MODEL_ON_THE_WAY
    assert summary_count(conn, meeting.id) == 1

    # Asked for by the person, it waits as long as the download takes.
    jobqueue.add_speaker_labels(conn, meeting.id)
    assert runner(ctx).run_next()
    assert store.get_meeting(conn, meeting.id).labels_state == "done"
    assert diarizer.asked == ["fetch", pipeline.MODEL_WAIT_S]


@pytest.mark.parametrize(("label", "asked"), [(True, ["fetch", pipeline.MODEL_WAIT_S]), (False, [])])
def test_the_model_is_fetched_only_for_a_meeting_that_gets_labels(conn, tmp_path, label, asked):
    diarizer = FetchedFake(here=True)
    _, meeting = process(conn, tmp_path, diarizer=diarizer, label=label)
    assert diarizer.asked == asked and meeting.labels_state == ("done" if label else None)


def test_processing_with_labels_names_the_computer_audio_speakers(conn, tmp_path):
    diarizer = FakeDiarizer(TURNS)
    ctx, meeting = process(conn, tmp_path, diarizer=diarizer)
    assert diarizer.calls == ["system.wav"]
    assert speakers_of(conn, meeting.id) == [
        ("mic", "me"),
        ("system", "Speaker 1"),
        ("system", "Speaker 2"),
        ("system", "Speaker 1"),
    ]
    assert (meeting.status, meeting.labels_state, meeting.labels_reason) == ("done", "done", None)
    assert [s.label for s in store.list_speakers(conn, meeting.id)] == ["me", "Speaker 1", "Speaker 2"]


def test_summary_gets_the_speaker_names(conn, tmp_path):
    engine = FakeEngine()
    _, meeting = process(conn, tmp_path, diarizer=FakeDiarizer(TURNS), engine=engine)
    assert "] Speaker 1: " in engine.users[0] and "] Speaker 2: " in engine.users[0]
    assert "] me: " in engine.users[0]


def test_summary_uses_renamed_speakers(conn, tmp_path):
    _, meeting = process(conn, tmp_path, diarizer=FakeDiarizer(TURNS))
    store.rename_speaker(conn, meeting.id, "Speaker 2", "Kari")
    engine = FakeEngine()
    ctx = make_ctx(conn, engine=engine)
    jobqueue.redo_summary(conn, meeting.id)
    runner(ctx).run_next()
    assert "] Kari: second voice" in engine.users[0]


def test_default_template_explains_the_speaker_names():
    from meetingnotes.core.prompts import DEFAULT_SUMMARY_TEMPLATE

    assert '"me" is the person who recorded' in DEFAULT_SUMMARY_TEMPLATE
    assert "never\ninvent a name" in DEFAULT_SUMMARY_TEMPLATE


def test_processing_with_labels_off_never_runs_the_diarizer(conn, tmp_path):
    diarizer = FakeDiarizer(TURNS)
    _, meeting = process(conn, tmp_path, diarizer=diarizer, label=False)
    assert diarizer.calls == []
    assert {s for _, s in speakers_of(conn, meeting.id)} == {"me", "others"}
    assert meeting.labels_state is None


def test_failed_labelling_still_gives_transcript_and_summary_with_the_reason(conn, tmp_path):
    diarizer = FakeDiarizer(error=SpeakersUnavailableError("No Hugging Face token is set."))
    _, meeting = process(conn, tmp_path, diarizer=diarizer)
    assert meeting.status == "done" and store.latest_job(conn, meeting.id).state == "done"
    assert meeting.labels_state == "failed"
    assert meeting.labels_reason == "SpeakersUnavailableError: No Hugging Face token is set."
    assert {s for _, s in speakers_of(conn, meeting.id)} == {"me", "others"}
    assert summary_count(conn, meeting.id) == 1


def test_unexpected_labelling_error_keeps_only_its_class_name(conn, tmp_path, caplog):
    diarizer = FakeDiarizer(error=RuntimeError(f"crashed on {SECRET_SPEECH} at C:\\Users\\x"))
    with caplog.at_level(logging.DEBUG):
        _, meeting = process(conn, tmp_path, diarizer=diarizer)
    assert (meeting.labels_state, meeting.labels_reason) == ("failed", "RuntimeError")
    assert SECRET_SPEECH not in caplog.text


def test_long_audio_is_skipped_with_a_clear_reason_and_no_diarizer_run(conn, tmp_path):
    diarizer = FakeDiarizer(TURNS)
    ctx = make_ctx(conn, transcriber=FakeTranscriber(SPEECH), diarizer=diarizer, speaker_labels_max_minutes=1)
    meeting = meeting_with_audio(conn, tmp_path / "a", seconds=61.0, label_speakers=True)
    runner(ctx).run_next()
    meeting = store.get_meeting(conn, meeting.id)
    assert diarizer.calls == [] and meeting.status == "done"
    assert meeting.labels_state == "skipped"
    assert "1-minute limit (speaker_labels_max_minutes)" in meeting.labels_reason


def test_silent_computer_audio_needs_no_diarizer(conn, tmp_path):
    diarizer = FakeDiarizer(TURNS)
    ctx = make_ctx(conn, transcriber=FakeTranscriber({"mic": SPEECH["mic"]}), diarizer=diarizer)
    meeting = meeting_with_audio(conn, tmp_path / "a", label_speakers=True)
    runner(ctx).run_next()
    assert diarizer.calls == [] and store.get_meeting(conn, meeting.id).labels_state == "done"


def test_segments_no_turn_reaches_go_to_the_speaker_before_them(conn, tmp_path):
    _, meeting = process(conn, tmp_path, diarizer=FakeDiarizer([SpeakerTurn(1400, 2000, "A")]))
    assert speakers_of(conn, meeting.id)[1:] == [("system", "Speaker 1")] * 3
    assert "others" not in [s.label for s in store.list_speakers(conn, meeting.id)]


def test_label_step_reports_progress(conn, tmp_path):
    ctx = make_ctx(conn, transcriber=FakeTranscriber(SPEECH), diarizer=FakeDiarizer(TURNS, progress_steps=4))
    meeting = meeting_with_audio(conn, tmp_path / "a", label_speakers=True)
    pipeline.transcribe(ctx, meeting.id, lambda p: None)
    values = []
    pipeline.label(ctx, meeting.id, values.append)
    assert values == sorted(values) and values[-1] == 1.0 and len(values) >= 4


def test_label_step_runs_again_after_a_crash_with_the_same_result(conn, tmp_path):
    ctx = make_ctx(conn, transcriber=FakeTranscriber(SPEECH), diarizer=FakeDiarizer(TURNS))
    meeting = meeting_with_audio(conn, tmp_path / "a", label_speakers=True)
    pipeline.transcribe(ctx, meeting.id, lambda p: None)
    pipeline.label(ctx, meeting.id, lambda p: None)
    first = store.get_segments(conn, meeting.id, raw_labels=True)
    pipeline.label(ctx, meeting.id, lambda p: None)
    assert store.get_segments(conn, meeting.id, raw_labels=True) == first


def test_no_diarizer_set_up_is_a_failed_labelling_not_a_failed_meeting(conn, tmp_path):
    ctx = make_ctx(conn, transcriber=FakeTranscriber(SPEECH))
    ctx.diarizer = None
    meeting = meeting_with_audio(conn, tmp_path / "a", label_speakers=True)
    runner(ctx).run_next()
    meeting = store.get_meeting(conn, meeting.id)
    assert meeting.status == "done" and meeting.labels_state == "failed"


# Added afterwards


def processed_without_labels(conn, tmp_path, engine=None):
    _, meeting = process(conn, tmp_path, label=False, engine=engine)
    return meeting


def test_label_job_steps():
    assert job_steps("label") == ("label", "cleanup")
    assert job_steps("label", with_summary=True) == ("label", "summarize", "cleanup")


def test_adding_labels_afterwards_labels_in_place_without_a_new_summary(conn, tmp_path):
    meeting = processed_without_labels(conn, tmp_path)
    ids_before = [s.id for s in store.get_segments(conn, meeting.id)]
    job = jobqueue.add_speaker_labels(conn, meeting.id)
    assert (job.kind, job.step, job.with_summary) == ("label", "label", False)
    assert store.get_meeting(conn, meeting.id).status == "queued"

    diarizer = FakeDiarizer(TURNS)
    runner(make_ctx(conn, diarizer=diarizer)).run_next()
    meeting = store.get_meeting(conn, meeting.id)
    assert (meeting.status, meeting.labels_state, meeting.label_speakers) == ("done", "done", True)
    assert [s.id for s in store.get_segments(conn, meeting.id)] == ids_before
    assert speakers_of(conn, meeting.id)[1:] == [
        ("system", "Speaker 1"),
        ("system", "Speaker 2"),
        ("system", "Speaker 1"),
    ]
    assert "others" not in [s.label for s in store.list_speakers(conn, meeting.id)]
    assert summary_count(conn, meeting.id) == 1
    assert store.check_search_index(conn) == []
    steps = [step for step, _ in store.step_timings(conn, meeting.id)]
    assert steps[-2:] == ["label", "cleanup"]


def test_adding_labels_with_summary_writes_a_new_version_with_the_names(conn, tmp_path):
    meeting = processed_without_labels(conn, tmp_path)
    jobqueue.add_speaker_labels(conn, meeting.id, with_summary=True)
    engine = FakeEngine()
    runner(make_ctx(conn, diarizer=FakeDiarizer(TURNS), engine=engine)).run_next()
    assert summary_count(conn, meeting.id) == 2
    assert "] Speaker 2: second voice" in engine.users[0]


def test_search_still_finds_labelled_lines_with_the_new_name(conn, tmp_path):
    meeting = processed_without_labels(conn, tmp_path)
    jobqueue.add_speaker_labels(conn, meeting.id)
    runner(make_ctx(conn, diarizer=FakeDiarizer(TURNS))).run_next()
    store.rename_speaker(conn, meeting.id, "Speaker 2", "Kari")
    page = store.search(conn, [("second",)])
    hits = page.meetings[0][2]
    assert [(h.source, h.speaker) for h in hits] == [("transcript", "Kari")]


def test_removing_one_speaker_puts_its_lines_under_others_and_keeps_the_rest(conn, tmp_path):
    meeting = processed_without_labels(conn, tmp_path)
    jobqueue.add_speaker_labels(conn, meeting.id)
    runner(make_ctx(conn, diarizer=FakeDiarizer(TURNS))).run_next()
    store.rename_speaker(conn, meeting.id, "Speaker 2", "Kari")
    before = {s.id: s.speaker for s in store.get_segments(conn, meeting.id)}
    moved = [i for i, speaker in before.items() if speaker == "Kari"]

    assert store.remove_speaker(conn, meeting.id, "Speaker 2") == len(moved) > 0
    after = {s.id: s.speaker for s in store.get_segments(conn, meeting.id)}
    assert all(after[i] == "others" for i in moved)
    assert all(after[i] == before[i] for i in before if i not in moved)
    labels = [s.label for s in store.list_speakers(conn, meeting.id)]
    assert "Speaker 2" not in labels and "Speaker 1" in labels and "others" in labels

    with pytest.raises(KeyError):
        store.remove_speaker(conn, meeting.id, "Speaker 2")
    for kept in ("me", "others"):
        with pytest.raises(ValueError, match="cannot be removed"):
            store.remove_speaker(conn, meeting.id, kept)


def test_renames_survive_labelling_again_when_the_diarizer_renumbers(conn, tmp_path):
    meeting = processed_without_labels(conn, tmp_path)
    jobqueue.add_speaker_labels(conn, meeting.id)
    runner(make_ctx(conn, diarizer=FakeDiarizer(TURNS))).run_next()
    store.rename_speaker(conn, meeting.id, "Speaker 1", "Ola")
    store.rename_speaker(conn, meeting.id, "Speaker 2", "Kari")
    store.rename_speaker(conn, meeting.id, "me", "Nora")

    renumber = {"SPEAKER_07": "SPEAKER_00", "SPEAKER_02": "SPEAKER_01"}
    swapped = [SpeakerTurn(t.start_ms, t.end_ms, renumber[t.label]) for t in TURNS]
    jobqueue.add_speaker_labels(conn, meeting.id)
    runner(make_ctx(conn, diarizer=FakeDiarizer(swapped))).run_next()
    names = [s.speaker for s in store.get_segments(conn, meeting.id)]
    assert names == ["Nora", "Ola", "Kari", "Ola"]


def test_a_voice_not_found_again_loses_its_name_and_no_one_inherits_it(conn, tmp_path):
    meeting = processed_without_labels(conn, tmp_path)
    jobqueue.add_speaker_labels(conn, meeting.id)
    runner(make_ctx(conn, diarizer=FakeDiarizer(TURNS))).run_next()
    store.rename_speaker(conn, meeting.id, "Speaker 2", "Kari")
    one_voice = [SpeakerTurn(1400, 7100, "SPEAKER_00")]
    jobqueue.add_speaker_labels(conn, meeting.id)
    runner(make_ctx(conn, diarizer=FakeDiarizer(one_voice))).run_next()
    assert {s.speaker for s in store.get_segments(conn, meeting.id, track="system")} == {"Speaker 1"}
    assert [s.label for s in store.list_speakers(conn, meeting.id)] == ["me", "Speaker 1"]


def test_failed_label_job_fails_the_job_but_leaves_the_meeting_done(conn, tmp_path):
    meeting = processed_without_labels(conn, tmp_path)
    jobqueue.add_speaker_labels(conn, meeting.id)
    error = SpeakersUnavailableError("The speaker model's terms are not accepted.")
    runner(make_ctx(conn, diarizer=FakeDiarizer(error=error))).run_next()
    job = store.latest_job(conn, meeting.id)
    assert (job.state, job.step, job.kind) == ("failed", "label", "label")
    assert job.error == "SpeakersUnavailableError: The speaker model's terms are not accepted."
    assert store.get_meeting(conn, meeting.id).status == "done"
    assert {s for _, s in speakers_of(conn, meeting.id)} == {"me", "others"}

    again = jobqueue.retry(conn, meeting.id)
    assert (again.kind, again.step) == ("label", "label")
    runner(make_ctx(conn, diarizer=FakeDiarizer(TURNS))).run_next()
    assert store.get_meeting(conn, meeting.id).labels_state == "done"


def test_summary_redo_is_allowed_after_a_failed_label_job(conn, tmp_path):
    meeting = processed_without_labels(conn, tmp_path)
    jobqueue.add_speaker_labels(conn, meeting.id)
    runner(make_ctx(conn, diarizer=FakeDiarizer(error=RuntimeError("x")))).run_next()
    assert jobqueue.redo_summary(conn, meeting.id).kind == "redo"


def test_adding_labels_is_refused_once_the_audio_is_deleted(conn, tmp_path):
    meeting = processed_without_labels(conn, tmp_path)
    pipeline.delete_audio(meeting.audio_dir)
    store.update_meeting(conn, meeting.id, audio_deleted_at="2026-03-03T09:00:00+00:00")
    with pytest.raises(ValueError, match="audio was deleted"):
        jobqueue.add_speaker_labels(conn, meeting.id)


def test_label_job_whose_audio_went_while_queued_fails_with_the_reason(conn, tmp_path):
    meeting = processed_without_labels(conn, tmp_path)
    jobqueue.add_speaker_labels(conn, meeting.id)
    store.update_meeting(conn, meeting.id, audio_deleted_at="2026-03-03T09:00:00+00:00")
    runner(make_ctx(conn)).run_next()
    job = store.latest_job(conn, meeting.id)
    assert job.state == "failed" and "audio was deleted" in job.error


@pytest.mark.parametrize(
    "setup, message",
    [
        ("unprocessed", "once processing is done"),
        ("no audio", "no audio to label"),
        ("too long", "1-minute limit"),
        ("queued", "once processing is done"),
        ("unreadable", "not a readable audio file"),
    ],
)
def test_adding_labels_is_refused_when_it_cannot_run(conn, tmp_path, setup, message):
    if setup == "unprocessed":
        meeting = meeting_with_audio(conn, tmp_path / "a")
    elif setup == "no audio":
        meeting = processed_without_labels(conn, tmp_path)
        for track in ("mic", "system"):
            (tmp_path / "a" / f"{track}.wav").unlink()
    else:
        meeting = processed_without_labels(conn, tmp_path)
        if setup == "queued":
            jobqueue.add_speaker_labels(conn, meeting.id)
        elif setup == "unreadable":
            (tmp_path / "a" / "system.wav").write_bytes(b"not audio")
        else:
            write_wav(tmp_path / "a" / "system.wav", 61)
    with pytest.raises(ValueError, match=message):
        jobqueue.add_speaker_labels(conn, meeting.id, max_minutes=1)


def test_removing_labels_puts_lines_back_under_others(conn, tmp_path):
    _, meeting = process(conn, tmp_path, diarizer=FakeDiarizer(TURNS))
    store.rename_speaker(conn, meeting.id, "me", "Nora")
    assert jobqueue.remove_speaker_labels(conn, meeting.id) == 3
    meeting = store.get_meeting(conn, meeting.id)
    assert (meeting.label_speakers, meeting.labels_state) == (False, None)
    assert [s.speaker for s in store.get_segments(conn, meeting.id)] == ["Nora", "others", "others", "others"]
    assert [s.label for s in store.list_speakers(conn, meeting.id)] == ["me", "others"]
    assert store.check_search_index(conn) == []


def test_removing_labels_is_refused_while_a_job_runs(conn, tmp_path):
    meeting = processed_without_labels(conn, tmp_path)
    jobqueue.add_speaker_labels(conn, meeting.id)
    with pytest.raises(ValueError, match="being processed"):
        jobqueue.remove_speaker_labels(conn, meeting.id)


# Migration 4


def test_migration_4_keeps_jobs_and_their_links(tmp_path, monkeypatch):
    path = tmp_path / "old.db"
    old = sqlite3.connect(path, isolation_level=None)
    old.execute("PRAGMA foreign_keys = ON")
    old.execute("PRAGMA user_version = 0")
    import meetingnotes.db.connection as connection

    files = connection.resources.files

    class UpTo3:
        def __init__(self, root):
            self.root = root

        def iterdir(self):
            return [f for f in self.root.iterdir() if f.name < "004"]

    with monkeypatch.context() as patch:
        patch.setattr(connection.resources, "files", lambda name: UpTo3(files(name)))
        assert migrate(old) == 3
    old.execute(
        "INSERT INTO meetings (id, title, started_at, space, status, engine)"
        " VALUES (1, 't', 'x', 'work', 'done', 'ollama')"
    )
    old.execute(
        "INSERT INTO jobs (id, meeting_id, step, state, created_at, engine, kind)"
        " VALUES (5, 1, 'cleanup', 'done', 'x', 'claude', 'redo')"
    )
    old.execute(
        "INSERT INTO job_step_runs (job_id, step, started_at, seconds) VALUES (5, 'summarize', 'x', 1.5)"
    )
    old.execute(
        "INSERT INTO summaries (meeting_id, engine, model, job_id, body_markdown, created_at)"
        " VALUES (1, 'claude', 'm', 5, 'body', 'x')"
    )
    old.close()

    conn = connect(path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == known_version()
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    job = store.get_job(conn, 5)
    assert (job.kind, job.engine, job.with_summary, job.state) == ("redo", "claude_api", False, "done")
    assert conn.execute("SELECT job_id FROM summaries").fetchone()[0] == 5
    assert store.step_timings(conn, 1) == [("summarize", 1.5)]
    meeting = store.get_meeting(conn, 1)
    assert (meeting.labels_state, meeting.labels_reason) == (None, None)
    before = store.revision(conn)
    store.enqueue_job(conn, 1, step="label", kind="label", with_summary=True)
    assert store.revision(conn) == before + 1
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    with pytest.raises(sqlite3.IntegrityError):
        store.enqueue_job(conn, 1, kind="nonsense")
    conn.execute("DELETE FROM meetings WHERE id = 1")
    assert conn.execute("SELECT COUNT(*) FROM job_step_runs").fetchone()[0] == 0
    conn.close()


def test_labels_state_is_checked(conn):
    meeting = store.create_meeting(conn, title="t", space="work", engine="ollama")
    with pytest.raises(sqlite3.IntegrityError):
        store.update_meeting(conn, meeting.id, labels_state="maybe")


JOB_CASES = [
    None,
    ("process", "transcribe", "queued"),
    ("process", "transcribe", "running"),
    ("process", "label", "queued"),
    ("process", "label", "running"),
    ("process", "merge", "running"),
    ("process", "cleanup", "done"),
    ("process", "summarize", "failed"),
    ("redo", "summarize", "running"),
    ("label", "label", "queued"),
]


@pytest.mark.parametrize("job", JOB_CASES)
@pytest.mark.parametrize("status", ["recording", "queued", "processing", "done", "failed"])
def test_the_switch_write_follows_the_same_rule_as_the_editable_flag(conn, status, job):
    from meetingnotes.api import labels_editable

    meeting = store.create_meeting(conn, title="x", space="work", engine="ollama")
    store.update_meeting(conn, meeting.id, status=status)
    if job:
        kind, step, state = job
        queued = store.enqueue_job(conn, meeting.id, step=step, kind=kind)
        store.update_job(conn, queued.id, state=state)
    expected = labels_editable(store.get_meeting(conn, meeting.id), store.latest_job(conn, meeting.id))
    assert store.set_label_speakers(conn, meeting.id, True) is expected
    assert store.get_meeting(conn, meeting.id).label_speakers is expected


def test_the_switch_cannot_be_set_once_the_worker_runs_the_label_step(conn):
    meeting = store.create_meeting(conn, title="x", space="work", engine="ollama")
    store.update_meeting(conn, meeting.id, status="processing")
    job = store.enqueue_job(conn, meeting.id)
    store.update_job(conn, job.id, state="running")
    assert store.set_label_speakers(conn, meeting.id, True) is True
    # The worker commits the move to the label step; from then on the switch no longer decides.
    store.update_job(conn, job.id, step="label")
    assert store.set_label_speakers(conn, meeting.id, False) is False
    assert store.get_meeting(conn, meeting.id).label_speakers is True


def version_3_database(path, monkeypatch):
    import meetingnotes.db.connection as connection

    files = connection.resources.files

    class UpTo3:
        def __init__(self, root):
            self.root = root

        def iterdir(self):
            return [f for f in self.root.iterdir() if f.name < "004"]

    old = sqlite3.connect(path, isolation_level=None)
    with monkeypatch.context() as patch:
        patch.setattr(connection.resources, "files", lambda name: UpTo3(files(name)))
        assert migrate(old) == 3
    old.execute(
        "INSERT INTO meetings (id, title, started_at, space, status, engine)"
        " VALUES (1, 't', 'x', 'work', 'done', 'ollama')"
    )
    old.close()


class OtherProcessFirst:
    """A connection that lets `other` run right before its first transaction starts."""

    def __init__(self, conn, other):
        self.conn = conn
        self.other = other

    def execute(self, sql, *args):
        if sql.startswith("BEGIN") and self.other:
            other, self.other = self.other, None
            other()
        return self.conn.execute(sql, *args)


def test_two_processes_opening_an_old_database_at_once_both_succeed(tmp_path, monkeypatch):
    path = tmp_path / "old.db"
    version_3_database(path, monkeypatch)
    first = sqlite3.connect(path, isolation_level=None)
    second = sqlite3.connect(path, isolation_level=None)
    for c in (first, second):
        c.execute("PRAGMA foreign_keys = ON")

    # The second has read version 3 and is about to migrate when the first finishes migrating.
    assert migrate(OtherProcessFirst(second, lambda: migrate(first))) == known_version()

    for c in (first, second):
        assert c.execute("PRAGMA user_version").fetchone()[0] == known_version()
        assert c.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert second.execute("SELECT labels_state FROM meetings WHERE id = 1").fetchone()[0] is None
    first.close()
    second.close()


# Several people at one microphone


ROOM = [
    Segment(0, 2000, "shall we start", "mic"),
    Segment(2500, 4500, "yes, let us", "mic"),
    Segment(5000, 7000, "first point then", "mic"),
]
ROOM_TURNS = [
    SpeakerTurn(0, 2100, "SPEAKER_00"),
    SpeakerTurn(2400, 4600, "SPEAKER_01"),
    SpeakerTurn(4900, 7100, "SPEAKER_00"),
]


class TrackDiarizer:
    """Turns per track, or per track and number of voices asked for."""

    def __init__(self, **turns):
        self.turns = turns
        self.calls = []

    def diarize(self, audio_path, *, on_progress=None, speakers=None):
        self.calls.append((audio_path.name, speakers))
        turns = self.turns.get(audio_path.stem, [])
        return turns(speakers) if callable(turns) else turns


def write_levels(path, levels):
    """A track with one loudness per stretch: (start_ms, end_ms, level)."""
    audio = np.zeros(16_000 * max(end for _, end, _ in levels) // 1000, dtype=np.float32)
    for start, end, level in levels:
        audio[16 * start : 16 * end] = level
    sf.write(str(path), audio, 16_000)


def room_meeting(conn, tmp_path, diarizer, *, call=(), levels=(0.3, 0.1, 0.3), **fields):
    speech = {"mic": ROOM, "system": list(call)}
    ctx = make_ctx(conn, transcriber=FakeTranscriber(speech), diarizer=diarizer)
    meeting = meeting_with_audio(conn, tmp_path / "a", label_speakers=True, **fields)
    write_levels(
        tmp_path / "a" / "mic.wav",
        [(s.start_ms, s.end_ms, level) for s, level in zip(ROOM, levels, strict=True)],
    )
    assert runner(ctx).run_next()
    return store.get_meeting(conn, meeting.id)


def relabel(conn, meeting, diarizer, **kwargs):
    jobqueue.add_speaker_labels(conn, meeting.id, **kwargs)
    assert runner(make_ctx(conn, diarizer=diarizer)).run_next()


def mic_speakers(conn, meeting):
    return [s.speaker for s in store.get_segments(conn, meeting.id, track="mic")]


def test_two_people_at_one_microphone_are_told_apart_and_the_loudest_is_the_user(conn, tmp_path):
    diarizer = TrackDiarizer(mic=ROOM_TURNS)
    meeting = room_meeting(conn, tmp_path, diarizer)
    assert diarizer.calls == [("mic.wav", None)]
    assert mic_speakers(conn, meeting) == ["me", "Speaker 1", "me"]
    assert meeting.labels_state == "done"
    assert [(s.label, s.on_mic) for s in store.list_speakers(conn, meeting.id)] == [
        ("me", True),
        ("Speaker 1", True),
    ]


def test_the_user_can_be_the_one_who_spoke_least(conn, tmp_path):
    meeting = room_meeting(conn, tmp_path, TrackDiarizer(mic=ROOM_TURNS), levels=(0.1, 0.3, 0.1))
    assert mic_speakers(conn, meeting) == ["Speaker 1", "me", "Speaker 1"]


def test_one_voice_at_the_microphone_stays_the_user(conn, tmp_path):
    one = [SpeakerTurn(0, 7100, "SPEAKER_00")]
    meeting = room_meeting(conn, tmp_path, TrackDiarizer(mic=one))
    assert mic_speakers(conn, meeting) == ["me"] * 3


TALK = [Segment(i * 5000, i * 5000 + 4000, f"we talk about point {i}", "mic") for i in range(5)]


def with_a_quiet_stretch(conn, tmp_path, quiet, level):
    """A short recording whose end is quiet, and in which the voice model hears a second voice there. The
    speech model writes one word over and over where nobody talks."""
    lines = [Segment(55_000 + i * 1000, 56_000 + i * 1000, word, "mic") for i, word in enumerate(quiet)]
    diarizer = TrackDiarizer(
        mic=[SpeakerTurn(0, 24_000, "SPEAKER_00"), SpeakerTurn(57_000, 60_000, "SPEAKER_01")]
    )
    speech = FakeTranscriber({"mic": TALK + lines, "system": []})
    meeting = meeting_with_audio(conn, tmp_path / "a", label_speakers=True)
    levels = [(s.start_ms, s.end_ms, 0.1) for s in TALK] + [(s.start_ms, s.end_ms, level) for s in lines]
    write_levels(tmp_path / "a" / "mic.wav", levels)
    assert runner(make_ctx(conn, transcriber=speech, diarizer=diarizer)).run_next()
    return meeting


@pytest.mark.parametrize(
    ("quiet", "level", "speakers"),
    [
        (["Takk."] * 6, 0.025, {"me"}),
        (["Takk."] * 6, 0.08, {"me", "Speaker 1"}),
        (["Hei.", "Ja.", "Ja.", "Takk.", "Ja.", "Ha det."], 0.025, {"me", "Speaker 1"}),
    ],
)
def test_one_quiet_word_over_and_over_is_nobody_but_somebody_who_talks_is(
    conn, tmp_path, quiet, level, speakers
):
    meeting = with_a_quiet_stretch(conn, tmp_path, quiet, level)
    assert set(mic_speakers(conn, meeting)) == speakers
    assert len(store.get_segments(conn, meeting.id)) == len(TALK) + 6


@pytest.mark.parametrize(
    ("quiet", "level", "left"),
    [
        (["Takk."] * 6, 0.005, 0),
        (["Takk."] * 6, 0.0, 0),
        (["Takk."] * 6, 0.025, 6),
        (["Hei.", "Ja.", "Ja.", "Ja.", "Ha det."], 0.005, 5),
    ],
)
def test_one_word_over_and_over_where_nobody_talks_is_left_out(conn, tmp_path, quiet, level, left):
    meeting = with_a_quiet_stretch(conn, tmp_path, quiet, level)
    texts = [s.text for s in store.get_segments(conn, meeting.id)]
    assert texts == [s.text for s in TALK] + quiet[:left]


def test_a_silent_microphone_run_keeps_the_user(conn, tmp_path):
    assert mic_speakers(conn, room_meeting(conn, tmp_path, TrackDiarizer(mic=[]))) == ["me"] * 3


def test_nobody_else_in_the_room_leaves_the_microphone_alone(conn, tmp_path):
    diarizer = TrackDiarizer(mic=ROOM_TURNS)
    meeting = room_meeting(conn, tmp_path, diarizer, room_voices=0)
    assert diarizer.calls == [] and mic_speakers(conn, meeting) == ["me"] * 3


def test_labelling_again_with_nobody_else_in_the_room_takes_the_found_ones_back(conn, tmp_path):
    call = [Segment(8000, 9500, "hi from the call", "system")]
    diarizer = TrackDiarizer(mic=ROOM_TURNS, system=[SpeakerTurn(8000, 9500, "SPEAKER_00")])
    meeting = room_meeting(conn, tmp_path, diarizer, call=call)
    relabel(conn, meeting, diarizer, room_voices=0)
    assert [s for _, s in speakers_of(conn, meeting.id)] == ["me", "me", "me", "Speaker 1"]


def test_a_name_given_to_the_users_voice_becomes_theirs(conn, tmp_path):
    meeting = room_meeting(conn, tmp_path, TrackDiarizer(mic=ROOM_TURNS))
    store.rename_speaker(conn, meeting.id, "Speaker 1", "Nora")
    store.clear_own_speaker(conn, meeting.id)
    store.set_own_speaker(conn, meeting.id, "Speaker 1")
    assert mic_speakers(conn, meeting) == ["Speaker 2", "Nora", "Speaker 2"]


def test_the_name_in_a_summary_goes_with_the_lines_when_another_voice_is_the_user(conn, tmp_path):
    meeting = room_meeting(conn, tmp_path, TrackDiarizer(mic=ROOM_TURNS))
    store.remember_own_name(conn, meeting.id, "Ola")
    assert store.speaker_names(conn, meeting.id).person("Ola") == "me"
    store.clear_own_speaker(conn, meeting.id)
    store.set_own_speaker(conn, meeting.id, "Speaker 1")
    assert store.own_names(conn, meeting.id) == set()
    assert store.speaker_names(conn, meeting.id).person("Ola") == "Ola"


def heard_as_two(conn, tmp_path):
    """The user is "me" and "Speaker 2"; "Speaker 1" is on the call."""
    call = [Segment(8000, 9500, "hi from the call", "system")]
    diarizer = TrackDiarizer(mic=ROOM_TURNS, system=[SpeakerTurn(8000, 9500, "SPEAKER_00")])
    return room_meeting(conn, tmp_path, diarizer, call=call), diarizer


def transcribe_again(conn, meeting, diarizer, **speech):
    jobqueue.transcribe_again(conn, meeting.id, "no")
    assert runner(make_ctx(conn, FakeTranscriber(speech), diarizer=diarizer)).run_next()


def test_who_is_not_the_user_does_not_become_them_when_the_meeting_is_transcribed_again(conn, tmp_path):
    diarizer = TrackDiarizer(mic=ROOM_TURNS)
    meeting = room_meeting(conn, tmp_path, diarizer)
    store.clear_own_speaker(conn, meeting.id)
    store.rename_speaker(conn, meeting.id, "Speaker 2", "Ola")
    before = mic_speakers(conn, meeting)
    assert before == ["Ola", "Speaker 1", "Ola"]
    # The new transcript has a line where the old one had none.
    diarizer.turns["mic"] = [*ROOM_TURNS, SpeakerTurn(8900, 10_600, "SPEAKER_00")]
    transcribe_again(conn, meeting, diarizer, mic=[*ROOM, Segment(9000, 10_500, "and one more", "mic")])
    assert mic_speakers(conn, meeting) == [*before, "Ola"]


def test_the_call_from_the_loudspeakers_makes_nobody_the_user_when_transcribed_again(conn, tmp_path):
    call = [Segment(8000, 10_000, "hi from the call", "system")]
    echo = Segment(8000, 10_000, "hi from the call", "mic")
    turns = [*ROOM_TURNS, SpeakerTurn(7900, 10_100, "SPEAKER_02")]
    diarizer = TrackDiarizer(mic=turns, system=[SpeakerTurn(8000, 10_000, "SPEAKER_00")])
    ctx = make_ctx(conn, FakeTranscriber({"mic": [*ROOM, echo], "system": call}), diarizer=diarizer)
    meeting = meeting_with_audio(conn, tmp_path / "a", label_speakers=True)
    write_levels(tmp_path / "a" / "mic.wav", [(0, 10_000, 0.1)])
    assert runner(ctx).run_next()
    store.clear_own_speaker(conn, meeting.id)
    relabel(conn, meeting, diarizer)
    *room, heard = mic_speakers(conn, meeting)
    assert heard == "me" and "me" not in room

    # Somebody in the room has a line now that was mostly the call before.
    diarizer.turns["mic"] = [
        *ROOM_TURNS, SpeakerTurn(7900, 9300, "SPEAKER_02"), SpeakerTurn(9400, 11_100, "SPEAKER_00")
    ]
    late = Segment(8900, 11_000, "that is right", "mic")
    transcribe_again(conn, meeting, diarizer, mic=[*ROOM, late], system=call)
    assert mic_speakers(conn, meeting)[:3] == room


def test_a_second_voice_of_the_user_is_added_to_theirs(conn, tmp_path):
    meeting, _ = heard_as_two(conn, tmp_path)
    store.set_own_speaker(conn, meeting.id, "Speaker 2")
    assert mic_speakers(conn, meeting) == ["me"] * 3
    assert [s.label for s in store.list_speakers(conn, meeting.id)] == ["me", "Speaker 1"]
    names = store.speaker_names(conn, meeting.id)
    assert names.person("Speaker 2") == "me" and names.person("Speaker 1") == "Speaker 1"


def test_an_added_voice_is_called_what_the_user_is_called(conn, tmp_path):
    meeting, _ = heard_as_two(conn, tmp_path)
    named = meeting_with_audio(conn, tmp_path / "b")
    store.replace_segments(conn, named.id, [Segment(0, 900, "hello", "mic", "me")])
    store.rename_speaker(conn, named.id, "me", "Kari")
    store.set_own_speaker(conn, meeting.id, "Speaker 2")
    names = store.speaker_names(conn, meeting.id)
    assert names.person("Speaker 2") == names.person("me") == "Kari"
    assert names.in_text("Speaker 2 will send it") == "Kari will send it"
    # Not when that would read as someone else in the meeting.
    store.rename_speaker(conn, meeting.id, "Speaker 1", "Kari")
    assert store.speaker_names(conn, meeting.id).in_text("Speaker 2 agreed") == "me agreed"


@pytest.mark.parametrize("own, shown", [(None, "Nora"), ("Kari", "Kari")])
def test_the_name_of_an_added_voice_is_the_users_too(conn, tmp_path, own, shown):
    meeting, _ = heard_as_two(conn, tmp_path)
    store.rename_speaker(conn, meeting.id, "me", own)
    store.rename_speaker(conn, meeting.id, "Speaker 2", "Nora")
    store.set_own_speaker(conn, meeting.id, "Speaker 2")
    assert mic_speakers(conn, meeting) == [shown] * 3
    assert store.speaker_names(conn, meeting.id).person("Nora") == shown


def test_labelling_again_after_adding_a_voice_keeps_the_user_and_tells_the_voice_apart(conn, tmp_path):
    meeting, diarizer = heard_as_two(conn, tmp_path)
    store.set_own_speaker(conn, meeting.id, "Speaker 2")
    relabel(conn, meeting, diarizer)
    assert mic_speakers(conn, meeting) == ["me", "Speaker 3", "me"]


def test_someone_else_taken_for_the_user_gets_the_lines_and_the_user_stays(conn, tmp_path):
    meeting, _ = heard_as_two(conn, tmp_path)
    store.rename_speaker(conn, meeting.id, "me", "Kari")
    store.clear_own_speaker(conn, meeting.id)
    assert mic_speakers(conn, meeting) == ["Speaker 3", "Speaker 2", "Speaker 3"]
    own = store.list_speakers(conn, meeting.id)[0]
    assert (own.is_me, own.display_name, own.on_mic) == (True, "Kari", False)
    with pytest.raises(ValueError, match="no lines"):
        store.clear_own_speaker(conn, meeting.id)
    # Pressed by mistake, the new voice is the user again.
    store.set_own_speaker(conn, meeting.id, "Speaker 3")
    assert mic_speakers(conn, meeting) == ["Kari", "Speaker 2", "Kari"]


def test_labelling_again_does_not_take_the_same_one_for_the_user(conn, tmp_path):
    """Also with a line of the call on the microphone, which is "me" without being a voice in the room."""
    call = [Segment(2400, 4600, "yes, let us", "system")]
    three = [*ROOM_TURNS[:2], SpeakerTurn(4900, 7100, "SPEAKER_02")]
    diarizer = TrackDiarizer(mic=three, system=[SpeakerTurn(2400, 4600, "SPEAKER_00")])
    meeting = room_meeting(conn, tmp_path, diarizer, call=call, levels=(0.3, 0.1, 0.2))
    assert mic_speakers(conn, meeting) == ["me", "me", "Speaker 2"]
    store.clear_own_speaker(conn, meeting.id)
    store.rename_speaker(conn, meeting.id, "Speaker 3", "Ola")
    for _ in range(2):
        relabel(conn, meeting, diarizer)
        assert mic_speakers(conn, meeting) == ["Ola", "me", "Speaker 2"]


def test_someone_else_taken_for_the_user_takes_an_added_voice_along(conn, tmp_path):
    lines = [
        Segment(0, 900, "one", "mic", "me"),
        Segment(1000, 1900, "two", "mic", "Speaker 1"),
        Segment(2000, 2900, "three", "mic", "Speaker 2"),
    ]
    meeting = meeting_with_audio(conn, tmp_path / "a")
    store.replace_segments(conn, meeting.id, lines)
    store.set_own_speaker(conn, meeting.id, "Speaker 1")
    store.clear_own_speaker(conn, meeting.id)
    store.set_own_speaker(conn, meeting.id, "Speaker 2")
    assert mic_speakers(conn, meeting) == ["Speaker 3", "Speaker 3", "me"]
    names = store.speaker_names(conn, meeting.id)
    assert (names.person("Speaker 1"), names.person("Speaker 2")) == ("Speaker 3", "me")


def test_an_added_voice_does_not_replace_the_name_typed_in_its_own_meeting(conn, tmp_path):
    meeting, _ = heard_as_two(conn, tmp_path)
    later = store.create_meeting(
        conn, title="Later", space="work", engine="ollama", started_at="2099-01-01T09:00:00+00:00"
    )
    store.replace_segments(conn, later.id, [Segment(0, 900, "hello", "mic", "me")])
    store.rename_speaker(conn, later.id, "me", "Kari")
    store.rename_speaker(conn, meeting.id, "me", "Kari B")
    store.rename_speaker(conn, meeting.id, "Speaker 2", "Kari")
    store.set_own_speaker(conn, meeting.id, "Speaker 2")
    assert mic_speakers(conn, meeting) == ["Kari B"] * 3


@pytest.mark.parametrize("name, shown", [("Nora", "me"), ("Kari", "Kari")])
def test_an_added_voice_does_not_replace_the_name_typed_in_another_meeting(conn, tmp_path, name, shown):
    meeting, _ = heard_as_two(conn, tmp_path)
    earlier = store.create_meeting(
        conn, title="Earlier", space="work", engine="ollama", started_at="2020-01-01T09:00:00+00:00"
    )
    store.replace_segments(conn, earlier.id, [Segment(0, 900, "hello", "mic", "me")])
    store.rename_speaker(conn, earlier.id, "me", "Kari")
    store.rename_speaker(conn, meeting.id, "Speaker 2", name)
    store.set_own_speaker(conn, meeting.id, "Speaker 2")
    assert store.own_name(conn) == "Kari"
    assert store.speaker_names(conn, meeting.id).person(name) == "Kari"
    assert mic_speakers(conn, meeting) == [shown] * 3


@pytest.mark.parametrize("own", [None, "Kari"])
def test_me_typed_as_the_name_of_a_voice_adds_it_to_the_user(conn, tmp_path, own):
    meeting, _ = heard_as_two(conn, tmp_path)
    store.rename_speaker(conn, meeting.id, "me", own)
    store.rename_speaker(conn, meeting.id, "Speaker 2", "Me")
    assert mic_speakers(conn, meeting) == [own or "me"] * 3
    assert store.own_name(conn) == own


def test_me_typed_in_the_users_own_field_takes_the_name_away(conn, tmp_path):
    meeting, _ = heard_as_two(conn, tmp_path)
    store.rename_speaker(conn, meeting.id, "me", "Kari")
    store.rename_speaker(conn, meeting.id, "me", "Me")
    assert store.own_name(conn) is None


def test_someone_added_by_hand_who_is_the_user_leaves_no_name_behind(conn, tmp_path):
    meeting = room_meeting(conn, tmp_path, TrackDiarizer(mic=ROOM_TURNS))
    store.add_speaker(conn, meeting.id, "Kari")
    store.rename_speaker(conn, meeting.id, "me", "Kari")
    assert store.own_names(conn, meeting.id) == set()


def test_the_number_of_people_in_the_room_counts_the_user_in(conn, tmp_path):
    diarizer = TrackDiarizer(mic=ROOM_TURNS)
    room_meeting(conn, tmp_path, diarizer, room_voices=1)
    assert diarizer.calls == [("mic.wav", 2)]


def test_room_and_call_voices_never_share_a_number(conn, tmp_path):
    call = [Segment(8000, 9500, "hi from the call", "system")]
    diarizer = TrackDiarizer(mic=ROOM_TURNS, system=[SpeakerTurn(8000, 9500, "SPEAKER_00")])
    meeting = room_meeting(conn, tmp_path, diarizer, call=call)
    assert speakers_of(conn, meeting.id) == [
        ("mic", "me"),
        ("mic", "Speaker 2"),
        ("mic", "me"),
        ("system", "Speaker 1"),
    ]
    relabel(conn, meeting, diarizer)
    assert mic_speakers(conn, meeting) == ["me", "Speaker 2", "me"]


def test_the_call_on_loudspeakers_is_not_someone_in_the_room(conn, tmp_path):
    call = [Segment(2400, 4600, "yes, let us", "system")]
    diarizer = TrackDiarizer(mic=ROOM_TURNS, system=[SpeakerTurn(2400, 4600, "SPEAKER_00")])
    meeting = room_meeting(conn, tmp_path, diarizer, call=call, levels=(0.1, 0.3, 0.1))
    assert mic_speakers(conn, meeting) == ["me"] * 3


def test_the_call_on_loudspeakers_does_not_take_the_place_of_someone_in_the_room(conn, tmp_path):
    call = [Segment(2400, 4600, "yes, let us", "system")]

    def mic(speakers):
        if speakers == 2:
            return ROOM_TURNS
        return [*ROOM_TURNS[:2], SpeakerTurn(4900, 7100, "SPEAKER_02")]

    diarizer = TrackDiarizer(mic=mic, system=[SpeakerTurn(2400, 4600, "SPEAKER_00")])
    meeting = room_meeting(conn, tmp_path, diarizer, call=call, levels=(0.3, 0.1, 0.2), room_voices=1)
    assert [c for c in diarizer.calls if c[0] == "mic.wav"] == [("mic.wav", 2), ("mic.wav", 3)]
    assert mic_speakers(conn, meeting) == ["me", "me", "Speaker 2"]


def test_the_first_answer_stays_when_the_second_look_at_the_microphone_fails(conn, tmp_path):
    call = [Segment(2400, 4600, "yes, let us", "system")]

    def mic(speakers):
        if speakers == 2:
            return ROOM_TURNS
        raise PipelineError("the other model could not be downloaded")

    diarizer = TrackDiarizer(mic=mic, system=[SpeakerTurn(2400, 4600, "SPEAKER_00")])
    meeting = room_meeting(conn, tmp_path, diarizer, call=call, levels=(0.3, 0.1, 0.2), room_voices=1)
    assert meeting.labels_state == "done"
    assert ("system", "Speaker 1") in speakers_of(conn, meeting.id)
    assert mic_speakers(conn, meeting) == ["me"] * 3


def test_a_wrong_guess_of_who_the_user_is_can_be_corrected_and_stays_so(conn, tmp_path):
    diarizer = TrackDiarizer(mic=ROOM_TURNS)
    meeting = room_meeting(conn, tmp_path, diarizer)
    store.rename_speaker(conn, meeting.id, "me", "Nora")
    store.clear_own_speaker(conn, meeting.id)
    store.set_own_speaker(conn, meeting.id, "Speaker 1")
    # A new number for the other one: "Speaker 1" in the summary was the user all along.
    assert mic_speakers(conn, meeting) == ["Speaker 2", "Nora", "Speaker 2"]
    assert store.speaker_names(conn, meeting.id).in_text("Speaker 1 agreed") == "Nora agreed"
    relabel(conn, meeting, diarizer)
    assert mic_speakers(conn, meeting) == ["Speaker 2", "Nora", "Speaker 2"]


def test_only_a_voice_on_the_microphone_can_be_the_user(conn, tmp_path):
    call = [Segment(8000, 9500, "hi from the call", "system")]
    diarizer = TrackDiarizer(mic=ROOM_TURNS, system=[SpeakerTurn(8000, 9500, "SPEAKER_00")])
    meeting = room_meeting(conn, tmp_path, diarizer, call=call)
    before = speakers_of(conn, meeting.id)
    for label in ("Speaker 1", "me"):
        with pytest.raises(ValueError, match="your microphone"):
            store.set_own_speaker(conn, meeting.id, label)
    with pytest.raises(KeyError):
        store.set_own_speaker(conn, meeting.id, "Speaker 9")
    assert speakers_of(conn, meeting.id) == before


def test_removing_labels_makes_the_microphone_the_user_again(conn, tmp_path):
    meeting = room_meeting(conn, tmp_path, TrackDiarizer(mic=ROOM_TURNS))
    jobqueue.remove_speaker_labels(conn, meeting.id)
    assert mic_speakers(conn, meeting) == ["me"] * 3
    assert [s.label for s in store.list_speakers(conn, meeting.id)] == ["me"]


def test_a_failure_on_the_microphone_leaves_the_call_unlabelled_too(conn, tmp_path):
    def broken(speakers):
        raise RuntimeError("x")

    call = [Segment(8000, 9500, "hi from the call", "system")]
    diarizer = TrackDiarizer(mic=broken, system=[SpeakerTurn(8000, 9500, "SPEAKER_00")])
    meeting = room_meeting(conn, tmp_path, diarizer, call=call)
    assert meeting.labels_state == "failed"
    assert {s for _, s in speakers_of(conn, meeting.id)} == {"me", "others"}


def test_a_recording_without_a_computer_audio_track_labels_the_room(conn, tmp_path):
    meeting = room_meeting(conn, tmp_path, TrackDiarizer(mic=ROOM_TURNS), tracks=("mic",))
    assert mic_speakers(conn, meeting) == ["me", "Speaker 1", "me"]


# Two people in one line


def spoken(text, start, end, track):
    words = re.findall(r"\s*\S+", text)
    step = (end - start) / len(words) / 1000
    said = [(w, start / 1000 + i * step, start / 1000 + (i + 1) * step) for i, w in enumerate(words)]
    return Segment(start, end, text, track, words=packed(said, text, start))


BOTH = "can you do it I will do it"


def lines_of(conn, meeting):
    return [(s.speaker, s.text) for s in store.get_segments(conn, meeting.id)]


def in_one_line(conn, tmp_path, diarizer):
    speech = {"mic": [Segment(0, 900, "hello", "mic")], "system": [spoken(BOTH, 1000, 5000, "system")]}
    ctx = make_ctx(conn, transcriber=FakeTranscriber(speech), diarizer=diarizer)
    meeting = meeting_with_audio(conn, tmp_path / "a", label_speakers=True)
    assert runner(ctx).run_next()
    return meeting


def test_two_people_in_one_line_of_the_call_get_a_line_each(conn, tmp_path):
    turns = [SpeakerTurn(1000, 3000, "SPEAKER_00"), SpeakerTurn(3000, 5000, "SPEAKER_01")]
    diarizer = FakeDiarizer(turns)
    meeting = in_one_line(conn, tmp_path, diarizer)

    cut = [("me", "hello"), ("Speaker 1", "can you do it"), ("Speaker 2", "I will do it")]
    assert lines_of(conn, meeting) == cut
    # The search finds each part once.
    found = conn.execute("SELECT count(*) FROM segments_fts WHERE segments_fts MATCH 'will'").fetchone()[0]
    assert found == 1

    ids = [s.id for s in store.get_segments(conn, meeting.id)]
    store.rename_speaker(conn, meeting.id, "Speaker 2", "Kari")
    relabel(conn, meeting, diarizer)
    assert lines_of(conn, meeting) == [*cut[:2], ("Kari", "I will do it")]
    assert [s.id for s in store.get_segments(conn, meeting.id)] == ids


def test_a_pause_before_a_word_does_not_give_it_to_the_one_before(conn, tmp_path):
    text = "fine then we also need"
    words, times = ["fine", " then", " we", " also", " need"], [1.0, 1.4, 1.8, 3.1, 3.5, 4.0]
    said = list(zip(words, times[:-1], times[1:], strict=True))
    line = Segment(1000, 4000, text, "system", words=packed(said, text, 1000))
    turns = [SpeakerTurn(1000, 2600, "SPEAKER_00"), SpeakerTurn(2700, 4000, "SPEAKER_01")]
    ctx = make_ctx(conn, transcriber=FakeTranscriber({"system": [line]}), diarizer=FakeDiarizer(turns))
    meeting = meeting_with_audio(conn, tmp_path / "a", label_speakers=True)
    assert runner(ctx).run_next()
    assert [text for _, text in lines_of(conn, meeting)] == ["fine then", "we also need"]
    assert store.get_segments(conn, meeting.id)[1].start_ms == 2600


def test_a_voice_too_brief_to_be_someone_does_not_cut_a_line(conn, tmp_path):
    turns = [SpeakerTurn(1000, 3000, "SPEAKER_00"), SpeakerTurn(3000, 4000, "SPEAKER_01")]
    speech = {"system": [spoken("one two three four five six", 1000, 4000, "system")]}
    long = spoken("so " * 40 + "on", 5000, 60_000, "system")
    speech["system"].append(long)
    diarizer = FakeDiarizer([*turns, SpeakerTurn(5000, 60_000, "SPEAKER_00")])
    ctx = make_ctx(conn, transcriber=FakeTranscriber(speech), diarizer=diarizer)
    meeting = meeting_with_audio(conn, tmp_path / "a", label_speakers=True)
    assert runner(ctx).run_next()
    assert [s for s, _ in lines_of(conn, meeting)] == ["Speaker 1", "Speaker 1"]


def test_two_people_in_one_line_of_the_microphone_get_a_line_each(conn, tmp_path, monkeypatch):
    monkeypatch.setitem(globals(), "ROOM", [spoken(BOTH, 0, 4000, "mic"), Segment(5000, 7000, "good", "mic")])
    turns = [
        SpeakerTurn(0, 2000, "SPEAKER_00"),
        SpeakerTurn(2000, 4000, "SPEAKER_01"),
        SpeakerTurn(5000, 7000, "SPEAKER_00"),
    ]
    meeting = room_meeting(conn, tmp_path, TrackDiarizer(mic=turns), levels=(0.3, 0.3))
    assert lines_of(conn, meeting) == [("me", "can you do it"), ("Speaker 1", "I will do it"), ("me", "good")]


def test_word_times_of_lines_written_while_recording_are_kept(conn, tmp_path):
    meeting = meeting_with_audio(conn, tmp_path / "a")
    line = spoken(BOTH, 1000, 5000, "system")
    store.add_live_segments(conn, meeting.id, "system", [line], 5000)
    [stored] = store.get_segments(conn, meeting.id)
    store.replace_segments(conn, meeting.id, [stored])
    [again] = store.get_segments(conn, meeting.id)
    assert again.words == stored.words == line.words

"""A processed meeting transcribed again in the language the person chose."""

from datetime import timedelta

import pytest

from fakes import (
    FakeDiarizer,
    FakeEngine,
    FakeTranscriber,
    FakeTwoLanguageTranscriber,
    make_ctx,
    make_deps,
    queue_meeting,
    write_wav,
)
from meetingnotes import jobqueue, pipeline, store
from meetingnotes.engines import EngineError
from meetingnotes.jobqueue import JobRunner
from meetingnotes.models import Segment, Sleep
from meetingnotes.ports import LiveTranscriber, SpeakerTurn
from test_api import client_for, client_with_worker, wait_for_status

SWEDISH = {
    "mic": [Segment(0, 1000, "hej allihop", "mic")],
    "system": [
        Segment(1500, 3000, "vi ses i morgon", "system"),
        Segment(3200, 5000, "det låter bra", "system"),
    ],
}
NORWEGIAN = {
    "mic": [Segment(0, 1100, "hei alle sammen", "mic")],
    "system": [
        Segment(1400, 3100, "vi ses i morgen", "system"),
        Segment(3300, 4900, "høres bra ut", "system"),
    ],
}
# As the lines above: one voice, then another.
TURNS = [SpeakerTurn(1400, 3100, "SPEAKER_00"), SpeakerTurn(3150, 5000, "SPEAKER_01")]


class ByLanguage(FakeTranscriber):
    """Hears Swedish, and writes in the language it is asked for."""

    def __init__(self, **kwargs):
        super().__init__(language="sv", **kwargs)

    def transcribe(self, audio_path, track, *, language=None, **kwargs):
        self.segments = NORWEGIAN if language == "no" else SWEDISH
        return super().transcribe(audio_path, track, language=language, **kwargs)


def runner(ctx):
    return JobRunner(ctx, is_recording=lambda: False, set_low_priority=lambda low: None)


def swedish_meeting(conn, tmp_path, *, label=False):
    """The context and a meeting that was processed in the wrong language."""
    ctx = make_ctx(conn, ByLanguage(), FakeEngine(reply="Summary"), diarizer=FakeDiarizer(TURNS))
    meeting, _ = queue_meeting(conn, tmp_path / "a")
    for track in ("mic", "system"):
        write_wav(tmp_path / "a" / f"{track}.wav", 5)
    store.update_meeting(conn, meeting.id, label_speakers=label)
    runner(ctx).run_next()
    meeting = store.get_meeting(conn, meeting.id)
    assert (meeting.status, meeting.language) == ("done", "sv")
    return ctx, meeting


def said(conn, meeting_id):
    return [(s.speaker, s.text) for s in store.get_segments(conn, meeting_id)]


def test_the_transcript_and_a_new_summary_are_written_in_the_chosen_language(conn, tmp_path):
    ctx, meeting = swedish_meeting(conn, tmp_path)
    engine = FakeEngine(reply="Again")
    ctx.engine_for = lambda name: engine

    job = jobqueue.transcribe_again(conn, meeting.id, "no")
    assert (job.kind, job.step, job.state, job.language) == ("redo", "transcribe", "queued", "no")
    assert store.get_meeting(conn, meeting.id).status == "queued"
    runner(ctx).run_next()

    after = store.get_meeting(conn, meeting.id)
    assert (after.status, after.language) == ("done", "no")
    assert said(conn, meeting.id) == [
        ("me", "hei alle sammen"),
        ("others", "vi ses i morgen"),
        ("others", "høres bra ut"),
    ]
    assert [s.body_markdown for s in store.list_summaries(conn, meeting.id)] == ["Again", "Summary"]
    assert "vi ses i morgen" in engine.users[0] and "Norwegian" in "".join(engine.calls[0])
    # Not heard again: what the person chose stays.
    assert len(ctx.transcriber.detect_calls) == 1


class Following(ByLanguage):
    """Can also follow a recording, and would hear the language again before the transcript."""

    def live_language(self, *args, **kwargs):
        raise AssertionError("the person chose the language")

    def transcribe_next(self, *args, **kwargs):
        raise AssertionError("nothing is being recorded")


def test_a_transcriber_that_follows_recordings_does_not_hear_the_language_again(conn, tmp_path):
    ctx, meeting = swedish_meeting(conn, tmp_path)
    ctx.transcriber = Following()
    assert isinstance(ctx.transcriber, LiveTranscriber)
    jobqueue.transcribe_again(conn, meeting.id, "no")
    runner(ctx).run_next()
    assert store.get_meeting(conn, meeting.id).language == "no"
    assert [call["language"] for call in ctx.transcriber.calls] == ["no", "no"]


def test_what_the_person_wrote_stays(conn, tmp_path):
    ctx, meeting = swedish_meeting(conn, tmp_path)
    tasks = "## Action items\n- [ ] Ring kommunen\n- [ ] Bestill rommet"
    ctx.engine_for = lambda name: FakeEngine(reply=tasks)
    jobqueue.redo_summary(conn, meeting.id)
    runner(ctx).run_next()
    ticked = store.list_action_items(conn, meeting_id=meeting.id)[0]
    store.update_action_item(conn, meeting.id, ticked.id, done=True)
    store.add_action_item(conn, meeting.id, task="Mine")
    store.save_note(conn, meeting.id, "my note")
    store.update_meeting(conn, meeting.id, title="My title")

    ctx.engine_for = lambda name: FakeEngine(reply="## Action items\n- [ ] Book the hall")
    jobqueue.transcribe_again(conn, meeting.id, "no")
    runner(ctx).run_next()

    assert store.get_note(conn, meeting.id) == "my note"
    assert store.get_meeting(conn, meeting.id).title == "My title"
    items = {i.task: i.done for i in store.list_action_items(conn, meeting_id=meeting.id)}
    assert items == {"Book the hall": False, "Ring kommunen": True, "Mine": False}


def test_the_old_summary_is_not_marked_with_the_new_language(conn, tmp_path):
    ctx, meeting = swedish_meeting(conn, tmp_path)
    assert meeting.text_language == "sv"
    ctx.engine_for = lambda name: FakeEngine(error=EngineError("not now"))
    jobqueue.transcribe_again(conn, meeting.id, "no")
    runner(ctx).run_next()
    after = store.get_meeting(conn, meeting.id)
    assert (after.language, after.text_language) == ("no", None)

    ctx.engine_for = lambda name: FakeEngine(reply="Again")
    jobqueue.retry(conn, meeting.id)
    runner(ctx).run_next()
    assert store.get_meeting(conn, meeting.id).text_language == "no"


@pytest.mark.parametrize("track", ["mic", "system"])
def test_the_old_transcript_stays_until_the_new_one_is_whole(conn, tmp_path, track):
    ctx, meeting = swedish_meeting(conn, tmp_path)
    before = said(conn, meeting.id)
    seen = []

    def look(now):
        if now == track:
            seen.append((said(conn, meeting.id), store.get_meeting(conn, meeting.id).language))

    ctx.transcriber.hook = look
    jobqueue.transcribe_again(conn, meeting.id, "no")
    runner(ctx).run_next()
    assert seen == [(before, "sv")]


@pytest.mark.parametrize("when", ["waiting", "mic", "system"])
def test_a_stop_leaves_the_meeting_as_it_was(conn, tmp_path, when):
    ctx, meeting = swedish_meeting(conn, tmp_path)
    first, lines = store.latest_job(conn, meeting.id), said(conn, meeting.id)
    ctx.transcriber.hook = lambda t: jobqueue.stop_transcription(conn, meeting.id) if t == when else None

    job = jobqueue.transcribe_again(conn, meeting.id, "no")
    assert jobqueue.can_stop(job)
    if when == "waiting":
        assert jobqueue.stop_transcription(conn, meeting.id).error == jobqueue.STOPPED
    assert runner(ctx).run_next() == (when != "waiting")

    # Also the day its sound goes: a stop must not keep it for good.
    assert store.get_meeting(conn, meeting.id) == meeting and meeting.audio_delete_after
    assert said(conn, meeting.id) == lines
    assert store.latest_job(conn, meeting.id) == first
    assert not runner(ctx).run_next()
    # And it can be asked for again.
    ctx.transcriber.hook = None
    jobqueue.transcribe_again(conn, meeting.id, "no")
    runner(ctx).run_next()
    assert store.get_meeting(conn, meeting.id).language == "no"


def test_a_stop_as_the_last_word_is_written_still_leaves_it_as_it_was(conn, tmp_path):
    ctx, meeting = swedish_meeting(conn, tmp_path)
    lines = said(conn, meeting.id)
    transcribe = ctx.transcriber.transcribe

    def then_stopped(path, track, **kwargs):
        written = transcribe(path, track, **kwargs)
        if track == "system":
            jobqueue.stop_transcription(conn, meeting.id)
        return written

    ctx.transcriber.transcribe = then_stopped
    jobqueue.transcribe_again(conn, meeting.id, "no")
    runner(ctx).run_next()
    assert store.get_meeting(conn, meeting.id) == meeting
    assert said(conn, meeting.id) == lines


def test_an_interrupt_after_a_stop_is_passed_on(conn, tmp_path):
    ctx, meeting = swedish_meeting(conn, tmp_path)

    def interrupted(track):
        jobqueue.stop_transcription(conn, meeting.id)
        raise KeyboardInterrupt

    ctx.transcriber.hook = interrupted
    jobqueue.transcribe_again(conn, meeting.id, "no")
    with pytest.raises(KeyboardInterrupt):
        runner(ctx).run_next()


def test_it_cannot_be_stopped_once_the_new_transcript_is_in(conn, tmp_path, monkeypatch):
    """That would leave the old summary beside it."""
    ctx, meeting = swedish_meeting(conn, tmp_path)
    transcribe = pipeline.transcribe

    def then_stopped(*args):
        transcribe(*args)
        with pytest.raises(ValueError, match="not being transcribed"):
            jobqueue.stop_transcription(conn, meeting.id)

    monkeypatch.setitem(pipeline.STEP_FUNCTIONS, "transcribe", then_stopped)
    job = jobqueue.transcribe_again(conn, meeting.id, "no")
    runner(ctx).run_next()
    assert store.get_job(conn, job.id).state == "done"
    assert len(store.list_summaries(conn, meeting.id)) == 2


def test_a_failure_leaves_the_meeting_as_it_was_and_a_retry_takes_the_same_language(conn, tmp_path):
    ctx, meeting = swedish_meeting(conn, tmp_path)
    lines = said(conn, meeting.id)

    def broken(track):
        if track == "system":
            raise RuntimeError("driver reset")

    ctx.transcriber.hook = broken
    job = jobqueue.transcribe_again(conn, meeting.id, "no")
    runner(ctx).run_next()
    failed = store.get_job(conn, job.id)
    assert (failed.state, failed.step) == ("failed", "transcribe")
    assert store.get_meeting(conn, meeting.id) == meeting
    assert said(conn, meeting.id) == lines

    ctx.transcriber.hook = None
    assert jobqueue.retry(conn, meeting.id).language == "no"
    runner(ctx).run_next()
    assert store.get_job(conn, job.id).state == "done"
    assert store.get_meeting(conn, meeting.id).language == "no"


def test_names_stay_with_their_voices(conn, tmp_path):
    ctx, meeting = swedish_meeting(conn, tmp_path, label=True)
    assert [s for s, _ in said(conn, meeting.id)] == ["me", "Speaker 1", "Speaker 2"]
    store.rename_speaker(conn, meeting.id, "Speaker 1", "Kim")
    store.rename_speaker(conn, meeting.id, "Speaker 2", "Robin")
    # The model numbers the voices anew each time.
    ctx.diarizer.turns = [SpeakerTurn(1400, 3100, "SPEAKER_01"), SpeakerTurn(3150, 5000, "SPEAKER_00")]
    jobqueue.transcribe_again(conn, meeting.id, "no")
    runner(ctx).run_next()
    assert len(ctx.diarizer.calls) == 2
    assert said(conn, meeting.id) == [
        ("me", "hei alle sammen"),
        ("Kim", "vi ses i morgen"),
        ("Robin", "høres bra ut"),
    ]


def test_names_stay_when_the_voices_cannot_be_found_again(conn, tmp_path):
    ctx, meeting = swedish_meeting(conn, tmp_path, label=True)
    store.rename_speaker(conn, meeting.id, "Speaker 1", "Kim")
    ctx.diarizer.error = RuntimeError("no model")
    jobqueue.transcribe_again(conn, meeting.id, "no")
    runner(ctx).run_next()
    assert store.get_meeting(conn, meeting.id).labels_state == "failed"
    assert [s for s, _ in said(conn, meeting.id)] == ["me", "Kim", "Speaker 2"]


def test_both_parts_of_a_line_that_is_two_now_keep_its_name(conn, tmp_path, monkeypatch):
    ctx, meeting = swedish_meeting(conn, tmp_path, label=True)
    store.rename_speaker(conn, meeting.id, "Speaker 1", "Kim")
    parts = [Segment(1400, 1900, "vi ses", "system"), Segment(2600, 3100, "i morgen", "system")]
    monkeypatch.setitem(NORWEGIAN, "system", [*parts, NORWEGIAN["system"][1]])
    ctx.diarizer.error = RuntimeError("no model")
    jobqueue.transcribe_again(conn, meeting.id, "no")
    runner(ctx).run_next()
    assert said(conn, meeting.id)[1:3] == [("Kim", "vi ses"), ("Kim", "i morgen")]


def test_the_sound_is_kept_while_it_waits_but_goes_when_it_was_to_go(conn, tmp_path):
    ctx, meeting = swedish_meeting(conn, tmp_path)
    jobqueue.transcribe_again(conn, meeting.id, "no")
    ctx.now.moment += timedelta(days=3)
    assert store.meetings_with_audio_due(conn, ctx.now().isoformat()) == []
    runner(ctx).run_next()
    after = store.get_meeting(conn, meeting.id)
    assert (after.status, after.language) == ("done", "no")
    # The person was told that date, and the last step keeps to it.
    assert after.audio_delete_after == meeting.audio_delete_after
    assert after.audio_deleted_at is not None


def test_a_track_whose_sound_is_gone_keeps_its_lines(conn, tmp_path):
    """Such as one that was damaged in a crash, or deleted while a player held the other one open."""
    ctx, meeting = swedish_meeting(conn, tmp_path)
    (tmp_path / "a" / "mic.wav").unlink()
    jobqueue.transcribe_again(conn, meeting.id, "no")
    runner(ctx).run_next()
    assert said(conn, meeting.id) == [
        ("me", "hej allihop"),
        ("others", "vi ses i morgen"),
        ("others", "høres bra ut"),
    ]


def test_it_is_refused_when_there_is_nothing_to_transcribe(conn, tmp_path):
    ctx, meeting = swedish_meeting(conn, tmp_path)
    for unknown in ("", "xx", "nn", "se", "Norwegian"):
        with pytest.raises(ValueError, match="cannot write"):
            jobqueue.transcribe_again(conn, meeting.id, unknown)
    jobqueue.transcribe_again(conn, meeting.id, "no")
    with pytest.raises(ValueError, match="once processing is done"):
        jobqueue.transcribe_again(conn, meeting.id, "da")
    runner(ctx).run_next()
    store.update_meeting(conn, meeting.id, audio_deleted_at="2026-01-01T00:00:00+00:00")
    with pytest.raises(ValueError, match="audio was deleted"):
        jobqueue.transcribe_again(conn, meeting.id, "da")
    # Sound that somebody removed by hand is gone just the same.
    store.update_meeting(conn, meeting.id, audio_deleted_at=None)
    for file in (tmp_path / "a").iterdir():
        file.unlink()
    with pytest.raises(ValueError, match="audio was deleted"):
        jobqueue.transcribe_again(conn, meeting.id, "da")
    typed = store.create_notes_meeting(conn, title="Notes", space="work", engine="ollama")
    with pytest.raises(ValueError, match="no recording"):
        jobqueue.transcribe_again(conn, typed.id, "da")


def test_an_answer_never_points_to_a_new_line_by_an_old_number(conn, tmp_path):
    ctx, meeting = swedish_meeting(conn, tmp_path)
    old = [s.id for s in store.get_segments(conn, meeting.id)]
    jobqueue.transcribe_again(conn, meeting.id, "no")
    runner(ctx).run_next()
    assert len(store.get_segments(conn, meeting.id)) == 3
    assert store.segments_by_id(conn, meeting.id, old) == {}


def test_api_lists_the_languages_and_transcribes_again(tmp_path, monkeypatch):
    deps = make_deps(tmp_path, monkeypatch, transcriber=ByLanguage())
    conn = deps.connect()
    meeting, _ = queue_meeting(conn, tmp_path / "a")
    for _ in range(2):
        other = store.create_meeting(conn, title="Other", space="work", engine="ollama")
        store.update_meeting(conn, other.id, status="done", language="no")
        store.replace_segments(conn, other.id, NORWEGIAN["mic"])
    conn.close()
    url = f"/meetings/{meeting.id}"
    with client_with_worker(deps) as client:
        wait_for_status(client, meeting.id, "done")
        languages = client.get(f"{url}/transcript-languages").json()
        names = [language["name"] for language in languages]
        assert names == sorted(names) and {"Norwegian", "Swedish", "English"} <= set(names)
        assert "Nynorsk" not in names
        assert [language["code"] for language in languages if language["usual"]] == ["no"]

        response = client.post(f"{url}/transcribe-again", json={"language": "no"})
        assert response.status_code == 202
        job = response.json()
        assert (job["kind"], job["language"], job["can_stop"]) == ("redo", "no", True)
        assert (job["step"], job["step_count"]) == ("transcribe", 5)
        detail = wait_for_status(client, meeting.id, "done")
        assert detail["meeting"]["language"] == "no"
        assert "hei alle sammen" in client.get(f"{url}/transcript").json()["text"]


def test_api_refuses_in_plain_words(deps):
    conn = deps.connect()
    typed = store.create_notes_meeting(conn, title="Notes", space="work", engine="ollama")
    conn.close()
    with client_for(deps) as client:
        refused = client.post(f"/meetings/{typed.id}/transcribe-again", json={"language": "no"})
        assert refused.status_code == 409 and "no recording" in refused.json()["detail"]
        assert client.post("/meetings/99/transcribe-again", json={"language": "no"}).status_code == 404
        assert client.get("/meetings/99/transcript-languages").status_code == 404
        assert client.post(f"/meetings/{typed.id}/transcribe-again", json={}).status_code == 422


def test_the_other_language_is_noted_after_transcribing_again(conn, tmp_path):
    ctx, meeting = swedish_meeting(conn, tmp_path)
    store.update_meeting(conn, meeting.id, second_language="en")
    # That the PC slept is of the recording, not of its words.
    slept = Sleep(after_ms=120_000, slept_ms=60_000, at_ms=120_000)
    store.add_sleep(conn, meeting.id, slept)
    ctx.transcriber = FakeTwoLanguageTranscriber("sv")
    jobqueue.transcribe_again(conn, meeting.id, "en")
    runner(ctx).run_next()
    after = store.get_meeting(conn, meeting.id)
    assert (after.language, after.second_language) == ("en", "sv")
    assert store.sleeps(conn, meeting.id) == [slept]
    assert ctx.transcriber.second_calls == [(["mic.wav", "system.wav"], "en", 0)]

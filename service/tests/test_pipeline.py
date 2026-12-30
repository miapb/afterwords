from datetime import timedelta

import pytest

from fakes import (
    SECRET_SUMMARY,
    T0,
    Clock,
    FakeEngine,
    FakeTranscriber,
    FakeTwoLanguageTranscriber,
    make_ctx,
    make_meeting,
    queue_meeting,
)
from meetingnotes import pipeline, store
from meetingnotes.models import ALL_STEPS


def progress_log():
    values: list[float] = []
    return values, values.append


def test_every_step_has_a_function():
    assert tuple(pipeline.STEP_FUNCTIONS) == ALL_STEPS


def test_transcribe_detects_language_and_stores_it(conn, tmp_path):
    transcriber = FakeTranscriber(language="de")
    meeting = make_meeting(conn, tmp_path / "a")
    pipeline.transcribe(make_ctx(conn, transcriber), meeting.id, lambda p: None)
    assert transcriber.detect_calls == [["mic.wav", "system.wav"]]
    assert store.get_meeting(conn, meeting.id).language == "de"
    assert {c["language"] for c in transcriber.calls} == {"de"}


@pytest.mark.parametrize("detected, stored", [("nn", "no"), ("nb", "no"), ("NO", "no"), ("en", "en")])
def test_transcribe_stores_norwegian_variants_as_no(conn, tmp_path, detected, stored):
    transcriber = FakeTranscriber(language=detected)
    meeting = make_meeting(conn, tmp_path / "a")
    pipeline.transcribe(make_ctx(conn, transcriber), meeting.id, lambda p: None)
    assert store.get_meeting(conn, meeting.id).language == stored
    assert {c["language"] for c in transcriber.calls} == {stored}


def test_transcribe_respects_preset_language(conn, tmp_path):
    transcriber = FakeTranscriber(language="nb")
    meeting = make_meeting(conn, tmp_path / "a", language="en")
    pipeline.transcribe(make_ctx(conn, transcriber), meeting.id, lambda p: None)
    assert transcriber.detect_calls == []
    assert store.get_meeting(conn, meeting.id).language == "en"
    assert {c["language"] for c in transcriber.calls} == {"en"}


def test_transcribe_passes_word_list_as_hotwords(conn, tmp_path):
    store.set_words(conn, ["Acme", "RINF"])
    transcriber = FakeTranscriber()
    meeting = make_meeting(conn, tmp_path / "a")
    pipeline.transcribe(make_ctx(conn, transcriber), meeting.id, lambda p: None)
    assert [c["hotwords"] for c in transcriber.calls] == [["Acme", "RINF"]] * 2


def test_transcribe_stores_segments_per_track(conn, tmp_path):
    meeting = make_meeting(conn, tmp_path / "a")
    pipeline.transcribe(make_ctx(conn), meeting.id, lambda p: None)
    assert len(store.get_segments(conn, meeting.id, track="mic")) == 2
    assert len(store.get_segments(conn, meeting.id, track="system")) == 1
    assert all(s.speaker is None for s in store.get_segments(conn, meeting.id, raw_labels=True))


def test_transcribe_splits_progress_across_tracks(conn, tmp_path):
    meeting = make_meeting(conn, tmp_path / "a")
    values, on_progress = progress_log()
    pipeline.transcribe(make_ctx(conn), meeting.id, on_progress)
    assert values == [0.25, 0.5, 0.75, 1.0, 1.0]


def test_transcribe_with_only_one_track(conn, tmp_path):
    transcriber = FakeTranscriber()
    meeting = make_meeting(conn, tmp_path / "a", tracks=("mic",))
    values, on_progress = progress_log()
    pipeline.transcribe(make_ctx(conn, transcriber), meeting.id, on_progress)
    assert [c["track"] for c in transcriber.calls] == ["mic"]
    assert transcriber.detect_calls == [["mic.wav"]]
    assert values[:2] == [0.5, 1.0]


def test_transcribe_without_any_track_fails(conn, tmp_path):
    meeting = make_meeting(conn, tmp_path / "a", tracks=())
    with pytest.raises(pipeline.NoAudioError):
        pipeline.transcribe(make_ctx(conn), meeting.id, lambda p: None)


def test_transcribe_without_audio_dir_fails(conn):
    meeting = store.create_meeting(conn, title="Sync", space="work", engine="ollama")
    with pytest.raises(pipeline.NoAudioError):
        pipeline.transcribe(make_ctx(conn), meeting.id, lambda p: None)


def test_transcribe_sets_audio_delete_after_from_retention(conn, tmp_path):
    meeting = make_meeting(conn, tmp_path / "a")
    pipeline.transcribe(make_ctx(conn, retention=24), meeting.id, lambda p: None)
    expected = (T0 + timedelta(hours=24)).isoformat(timespec="seconds")
    assert store.get_meeting(conn, meeting.id).audio_delete_after == expected


def test_transcribe_twice_gives_the_same_rows(conn, tmp_path):
    meeting = make_meeting(conn, tmp_path / "a")
    ctx = make_ctx(conn)
    pipeline.transcribe(ctx, meeting.id, lambda p: None)
    first = store.get_segments(conn, meeting.id)
    pipeline.transcribe(ctx, meeting.id, lambda p: None)
    assert store.get_segments(conn, meeting.id) == first


def test_label_is_a_no_op_when_labelling_is_off(conn, tmp_path):
    meeting = make_meeting(conn, tmp_path / "a")
    ctx = make_ctx(conn)
    pipeline.transcribe(ctx, meeting.id, lambda p: None)
    before = store.get_segments(conn, meeting.id)
    values, on_progress = progress_log()
    pipeline.label(ctx, meeting.id, on_progress)
    assert store.get_segments(conn, meeting.id) == before
    assert values == [1.0]


def test_merge_labels_tracks_and_orders_by_time(conn, tmp_path):
    meeting = make_meeting(conn, tmp_path / "a")
    ctx = make_ctx(conn)
    pipeline.transcribe(ctx, meeting.id, lambda p: None)
    pipeline.merge(ctx, meeting.id, lambda p: None)
    segments = store.get_segments(conn, meeting.id)
    assert [(s.start_ms, s.speaker) for s in segments] == [(0, "me"), (1500, "others"), (5000, "me")]


def test_merge_twice_gives_the_same_rows(conn, tmp_path):
    meeting = make_meeting(conn, tmp_path / "a")
    ctx = make_ctx(conn)
    pipeline.transcribe(ctx, meeting.id, lambda p: None)
    pipeline.merge(ctx, meeting.id, lambda p: None)
    first = store.get_segments(conn, meeting.id)
    pipeline.merge(ctx, meeting.id, lambda p: None)
    assert store.get_segments(conn, meeting.id) == first
    labels = [r[0] for r in conn.execute("SELECT label FROM speakers ORDER BY label")]
    assert labels == ["me", "others"]


def run_until_summary(conn, meeting_id, ctx):
    for step in ("transcribe", "label", "merge"):
        pipeline.STEP_FUNCTIONS[step](ctx, meeting_id, lambda p: None)


def test_summarize_stores_summary_with_template_and_notes(conn, tmp_path):
    engine = FakeEngine()
    meeting = make_meeting(conn, tmp_path / "a")
    store.save_note(conn, meeting.id, "remember the budget")
    store.enqueue_job(conn, meeting.id)
    ctx = make_ctx(conn, engine=engine)
    run_until_summary(conn, meeting.id, ctx)
    pipeline.summarize(ctx, meeting.id, lambda p: None)
    summary = store.latest_summary(conn, meeting.id)
    template_id, _ = store.get_template(conn, "summary")
    assert (summary.engine, summary.model, summary.template_id) == ("fake", "fake-1", template_id)
    assert summary.body_markdown == SECRET_SUMMARY
    assert "remember the budget" in engine.users[0]


@pytest.mark.parametrize(
    ("prompt", "other"), [("Write everything in English.", 1), ("Skriv på norsk.", 0), ("Notes, please.", 0)]
)
def test_a_summary_asked_for_in_another_language_is_not_in_the_meetings(conn, tmp_path, prompt, other):
    meeting = make_meeting(conn, tmp_path / "a")
    store.enqueue_job(conn, meeting.id)
    ctx = make_ctx(conn)
    run_until_summary(conn, meeting.id, ctx)
    store.update_meeting(conn, meeting.id, language="no")
    store.seed_templates(conn)
    conn.execute("UPDATE templates SET prompt = ? WHERE kind = 'summary'", (prompt,))
    pipeline.summarize(ctx, meeting.id, lambda p: None)
    after = store.get_meeting(conn, meeting.id)
    assert (after.language, after.other_language) == ("no", other)
    assert after.text_language == (None if other else "no")

    # As after the update that added it: worked out from the summary's type, once.
    conn.execute("UPDATE meetings SET other_language = NULL")
    assert store.get_meeting(conn, meeting.id).text_language == "no"
    assert store.backfill_other_language(conn) == 1
    assert store.get_meeting(conn, meeting.id) == after
    # Later starts have nothing to write, and must not keep others from writing.
    asked = []
    conn.set_trace_callback(asked.append)
    assert store.backfill_other_language(conn) == 0
    conn.set_trace_callback(None)
    assert [sql.split()[0] for sql in asked] == ["SELECT"]


def test_summarize_without_speech_stores_nothing(conn, tmp_path):
    engine = FakeEngine()
    meeting = make_meeting(conn, tmp_path / "a")
    store.enqueue_job(conn, meeting.id)
    ctx = make_ctx(conn, FakeTranscriber(segments={}), engine)
    run_until_summary(conn, meeting.id, ctx)
    values, on_progress = progress_log()
    pipeline.summarize(ctx, meeting.id, on_progress)
    assert store.latest_summary(conn, meeting.id) is None
    assert engine.users == []
    assert values == [1.0]


def test_summarize_rerun_for_the_same_job_adds_no_second_summary(conn, tmp_path):
    engine = FakeEngine()
    meeting = make_meeting(conn, tmp_path / "a")
    store.enqueue_job(conn, meeting.id)
    ctx = make_ctx(conn, engine=engine)
    run_until_summary(conn, meeting.id, ctx)
    pipeline.summarize(ctx, meeting.id, lambda p: None)
    pipeline.summarize(ctx, meeting.id, lambda p: None)
    assert conn.execute("SELECT COUNT(*) FROM summaries").fetchone()[0] == 1
    assert len(engine.users) == 1


def test_summarize_for_a_newer_job_adds_a_new_summary(conn, tmp_path):
    meeting = make_meeting(conn, tmp_path / "a")
    store.enqueue_job(conn, meeting.id)
    ctx = make_ctx(conn)
    run_until_summary(conn, meeting.id, ctx)
    pipeline.summarize(ctx, meeting.id, lambda p: None)
    redo = store.enqueue_job(conn, meeting.id, step="summarize")
    pipeline.summarize(ctx, meeting.id, lambda p: None)
    assert conn.execute("SELECT COUNT(*) FROM summaries").fetchone()[0] == 2
    assert store.latest_summary(conn, meeting.id).job_id == redo.id


def test_summarize_records_the_job_that_made_it(conn, tmp_path):
    meeting = make_meeting(conn, tmp_path / "a")
    job = store.enqueue_job(conn, meeting.id)
    ctx = make_ctx(conn)
    run_until_summary(conn, meeting.id, ctx)
    pipeline.summarize(ctx, meeting.id, lambda p: None)
    assert store.latest_summary(conn, meeting.id).job_id == job.id
    assert store.job_has_summary(conn, job.id)


def transcribed_meeting(conn, folder, ctx, **fields):
    meeting = make_meeting(conn, folder, **fields)
    pipeline.transcribe(ctx, meeting.id, lambda p: None)
    return meeting


def test_cleanup_with_retention_zero_deletes_audio_now(conn, tmp_path):
    ctx = make_ctx(conn, retention=0)
    folder = tmp_path / "a"
    meeting = transcribed_meeting(conn, folder, ctx)
    pipeline.cleanup(ctx, meeting.id, lambda p: None)
    assert not folder.exists()
    assert store.get_meeting(conn, meeting.id).audio_deleted_at == T0.isoformat(timespec="seconds")


def test_cleanup_with_retention_24_keeps_audio_until_due(conn, tmp_path):
    clock = Clock()
    ctx = make_ctx(conn, retention=24, clock=clock)
    folder = tmp_path / "a"
    meeting = transcribed_meeting(conn, folder, ctx)
    pipeline.cleanup(ctx, meeting.id, lambda p: None)
    assert (folder / "mic.wav").exists()
    assert store.get_meeting(conn, meeting.id).audio_deleted_at is None

    clock.moment = T0 + timedelta(hours=24)
    pipeline.cleanup(ctx, meeting.id, lambda p: None)
    assert not folder.exists()
    assert store.get_meeting(conn, meeting.id).audio_deleted_at is not None


def test_cleanup_sweeps_an_older_meeting_when_its_time_is_up(conn, tmp_path):
    clock = Clock()
    ctx = make_ctx(conn, retention=24, clock=clock)
    old = transcribed_meeting(conn, tmp_path / "old", ctx)
    clock.moment = T0 + timedelta(hours=25)
    new = transcribed_meeting(conn, tmp_path / "new", ctx)
    pipeline.cleanup(ctx, new.id, lambda p: None)
    assert not (tmp_path / "old").exists()
    assert (tmp_path / "new" / "mic.wav").exists()
    assert store.get_meeting(conn, old.id).audio_deleted_at is not None
    assert store.get_meeting(conn, new.id).audio_deleted_at is None


def test_cleanup_tolerates_files_already_gone(conn, tmp_path):
    ctx = make_ctx(conn, retention=0)
    folder = tmp_path / "a"
    meeting = transcribed_meeting(conn, folder, ctx)
    (folder / "mic.wav").unlink()
    (folder / "system.wav").unlink()
    folder.rmdir()
    pipeline.cleanup(ctx, meeting.id, lambda p: None)
    assert store.get_meeting(conn, meeting.id).audio_deleted_at is not None


def test_cleanup_deletes_only_the_two_track_files(conn, tmp_path):
    ctx = make_ctx(conn, retention=0)
    folder = tmp_path / "a"
    meeting = transcribed_meeting(conn, folder, ctx)
    (folder / "keep.txt").write_text("x")
    (folder / "sub").mkdir()
    (folder / "sub" / "mic.wav").write_bytes(b"")
    pipeline.cleanup(ctx, meeting.id, lambda p: None)
    assert sorted(p.name for p in folder.iterdir()) == ["keep.txt", "sub"]
    assert (folder / "sub" / "mic.wav").exists()


def test_cleanup_leaves_a_folder_named_like_a_track(conn, tmp_path):
    folder = tmp_path / "a"
    (folder / "mic.wav").mkdir(parents=True)
    assert pipeline.delete_audio(str(folder)) == 0
    assert (folder / "mic.wav").is_dir()


def test_cleanup_marks_meeting_without_audio_dir(conn):
    ctx = make_ctx(conn, retention=0)
    meeting = store.create_meeting(conn, title="Sync", space="work", engine="ollama")
    store.update_meeting(conn, meeting.id, audio_delete_after=T0.isoformat(timespec="seconds"))
    pipeline.cleanup(ctx, meeting.id, lambda p: None)
    assert store.get_meeting(conn, meeting.id).audio_deleted_at is not None


def test_cleanup_twice_is_harmless(conn, tmp_path):
    ctx = make_ctx(conn, retention=0)
    meeting = transcribed_meeting(conn, tmp_path / "a", ctx)
    pipeline.cleanup(ctx, meeting.id, lambda p: None)
    deleted_at = store.get_meeting(conn, meeting.id).audio_deleted_at
    ctx.now = Clock(T0 + timedelta(hours=1))
    pipeline.cleanup(ctx, meeting.id, lambda p: None)
    assert store.get_meeting(conn, meeting.id).audio_deleted_at == deleted_at


def test_cleanup_skips_audio_it_cannot_delete_and_retries_later(conn, tmp_path, monkeypatch):
    clock = Clock()
    ctx = make_ctx(conn, retention=0, clock=clock)
    locked = transcribed_meeting(conn, tmp_path / "locked", ctx)
    other = transcribed_meeting(conn, tmp_path / "other", ctx)
    real_delete = pipeline.delete_audio

    def delete_audio(audio_dir):
        if audio_dir == str(tmp_path / "locked"):
            raise PermissionError("in use")
        return real_delete(audio_dir)

    monkeypatch.setattr(pipeline, "delete_audio", delete_audio)
    pipeline.cleanup(ctx, other.id, lambda p: None)
    assert store.get_meeting(conn, locked.id).audio_deleted_at is None
    assert store.get_meeting(conn, other.id).audio_deleted_at is not None

    monkeypatch.setattr(pipeline, "delete_audio", real_delete)
    pipeline.cleanup(ctx, other.id, lambda p: None)
    assert not (tmp_path / "locked").exists()


def test_summarize_asks_the_engine_about_the_decisions_and_survives_its_failure(conn, tmp_path):
    from meetingnotes import decisions

    series = decisions.create_series(conn, "Customer X")
    earlier = store.create_meeting(
        conn, title="Earlier", space="work", engine="ollama", started_at="2020-01-01T09:00:00+00:00"
    )
    decisions.set_meeting_series(conn, earlier.id, series.id)
    standing = decisions.record(conn, earlier.id, kind="agreed", body="Delivery by 20 December.")

    def reply(system, user):
        if "<standing>" not in user:
            return "## Decisions\n- Leveransen flyttes til januar.\n"
        if fail:
            raise RuntimeError("engine went away")
        return "1: changed 1"

    for fail in (False, True):
        meeting = make_meeting(conn, tmp_path / str(fail))
        decisions.set_meeting_series(conn, meeting.id, series.id)
        store.enqueue_job(conn, meeting.id)
        ctx = make_ctx(conn, engine=FakeEngine(reply=reply))
        run_until_summary(conn, meeting.id, ctx)
        pipeline.summarize(ctx, meeting.id, lambda p: None)
        assert store.latest_summary(conn, meeting.id) is not None and not conn.in_transaction
        found = decisions.meeting_decisions(conn, meeting.id).found
        assert [f.suggestion for f in found] == (
            [None] if fail else [decisions.text.Suggestion(standing.decision_id, "changed")]
        )


def test_the_summary_is_asked_for_in_the_language_that_was_spoken(conn, tmp_path):
    for spoken, name in (("nb", "Norwegian"), ("en", "English")):
        engine = FakeEngine()
        ctx = make_ctx(conn, FakeTranscriber(language=spoken), engine)
        meeting = make_meeting(conn, tmp_path / spoken)
        run_until_summary(conn, meeting.id, ctx)
        pipeline.summarize(ctx, meeting.id, lambda p: None)
        assert f"The meeting was held in {name}. Write everything in {name}," in engine.calls[0][1]


def test_the_summary_has_the_name_the_person_typed_in_another_meeting(conn, tmp_path):
    def summarized(name: str, reply: str, *renamed: tuple[str, str]) -> tuple[int, str]:
        meeting = make_meeting(conn, tmp_path / name)
        engine = FakeEngine(reply=reply)
        ctx = make_ctx(conn, engine=engine)
        run_until_summary(conn, meeting.id, ctx)
        for label, display_name in renamed:
            store.rename_speaker(conn, meeting.id, label, display_name)
        pipeline.summarize(ctx, meeting.id, lambda p: None)
        return meeting.id, engine.calls[0][1]

    first, sent = summarized("first", "## Action items\n- Send it - me - not stated\n")
    assert "] me: " in sent and "in the first person" in sent
    (item,) = store.list_action_items(conn)
    store.update_action_item(conn, first, item.id, done=True)
    summarized("named", "x", ("me", "Kari"))

    _, sent = summarized("after", "x")
    assert "] Kari: " in sent and "] me: " not in sent
    assert "in the first person" not in sent
    # Someone else of that name would be taken for the person.
    _, sent = summarized("namesake", "x", ("others", "kari"))
    assert "] me: " in sent and "] kari: " in sent and "in the first person" in sent

    # The first meeting again: the task is still the person's, with its tick.
    ctx = make_ctx(conn, engine=FakeEngine(reply="## Action items\n- Send it - Kari - not stated\n"))
    pipeline.summarize(ctx, first, lambda p: None)
    (again,) = [i for i in store.list_action_items(conn) if i.meeting_id == first]
    assert (again.id, again.owner, again.done, again.owner_is_participant) == (item.id, "Kari", True, True)
    # The page itself still has "me" where the person gave no name.
    assert {s.speaker for s in store.get_segments(conn, first)} == {"me", "others"}


def named_and_summarized(conn, tmp_path, *, room=False):
    """A meeting where Karri typed their name, and a later one summarized with it."""
    named = make_meeting(conn, tmp_path / "named")
    summarized = make_meeting(conn, tmp_path / "summarized")
    tasks = "- Send it - Karri - not stated\n- Call Ola - Karri og Ola - not stated\n"
    engine = FakeEngine(reply=f"## Action items\n{tasks}")
    ctx = make_ctx(conn, engine=engine)
    for meeting in (named, summarized):
        run_until_summary(conn, meeting.id, ctx)
    store.rename_speaker(conn, named.id, "me", "Karri")
    if room:
        # Someone else in the room, and their voice was taken for the person's.
        first, *_ = store.get_segments(conn, summarized.id)
        store.set_segment_speakers(conn, summarized.id, {first.id: "Speaker 1"})
    pipeline.summarize(ctx, summarized.id, lambda p: None)
    return named.id, summarized.id, engine


def test_tasks_stay_the_persons_after_they_correct_or_take_away_their_name(conn, tmp_path):
    named, summarized, _ = named_and_summarized(conn, tmp_path)

    def owners():
        return [(i.owners, i.owner_is_participant) for i in store.list_action_items(conn)]

    assert owners() == [(["Karri"], True), (["Karri", "Ola"], False)]
    store.rename_speaker(conn, named, "me", "Kari")
    assert owners() == [(["Kari"], True), (["Kari", "Ola"], False)]
    assert len(store.list_action_items(conn, owner="Kari")) == 2
    # A name in the meeting itself comes first.
    store.rename_speaker(conn, summarized, "me", "Kari Berg")
    assert owners()[0] == (["Kari Berg"], True)
    store.rename_speaker(conn, summarized, "me", None)
    store.rename_speaker(conn, named, "me", None)
    assert owners()[0][0] == ["me"]
    # Someone else who has the name now is that one.
    store.rename_speaker(conn, summarized, "others", "Karri")
    assert owners()[0] == (["Karri"], True)


def test_a_redo_after_the_name_was_corrected_keeps_the_ticks(conn, tmp_path):
    named, summarized, _ = named_and_summarized(conn, tmp_path)
    item = store.list_action_items(conn)[0]
    store.update_action_item(conn, summarized, item.id, done=True)
    store.rename_speaker(conn, named, "me", "Kari")
    tasks = "- Send it - Kari - not stated\n- Send it - Ola - not stated\n"
    engine = FakeEngine(reply=f"## Action items\n{tasks}")
    pipeline.summarize(make_ctx(conn, engine=engine), summarized, lambda p: None)
    assert "] Kari: " in engine.users[0] and "Karri" not in engine.users[0]
    assert {i.owner: i.done for i in store.list_action_items(conn)} == {"Kari": True, "Ola": False}


def test_the_name_is_on_the_own_voice_when_the_voices_in_the_room_are_told_apart(conn, tmp_path):
    _, _, engine = named_and_summarized(conn, tmp_path, room=True)
    sent = engine.calls[0][1]
    assert "] Karri: " in sent and "] Speaker 1: " in sent and "] me: " not in sent


def test_transcribe_notes_a_second_language_before_the_words(conn, tmp_path):
    transcriber = FakeTwoLanguageTranscriber("no", language="en")
    meeting = make_meeting(conn, tmp_path / "a")
    values, on_progress = progress_log()
    pipeline.transcribe(make_ctx(conn, transcriber), meeting.id, on_progress)
    assert transcriber.second_calls == [(["mic.wav", "system.wav"], "en", 0)]
    assert store.get_meeting(conn, meeting.id).second_language == "no"
    assert values == [0.0, 0.0, 0.25, 0.5, 0.75, 1.0, 1.0]


@pytest.mark.parametrize("fault", [MemoryError("no memory"), RuntimeError("no device"), ValueError("no")])
def test_a_fault_while_looking_for_a_second_language_costs_nothing_else(conn, tmp_path, fault):
    meeting = make_meeting(conn, tmp_path / "a")
    ctx = make_ctx(conn, FakeTwoLanguageTranscriber(fault, language="en"))
    pipeline.transcribe(ctx, meeting.id, lambda p: None)
    assert store.get_meeting(conn, meeting.id).second_language is None
    assert store.get_segments(conn, meeting.id)


def test_a_stop_while_looking_for_a_second_language_stops_the_transcription(conn, tmp_path):
    class StoppedError(Exception):
        pass

    def on_progress(value):
        raise StoppedError

    transcriber = FakeTwoLanguageTranscriber("no", language="en")
    meeting = make_meeting(conn, tmp_path / "a")
    with pytest.raises(StoppedError):
        pipeline.transcribe(make_ctx(conn, transcriber), meeting.id, on_progress)
    assert transcriber.calls == []


@pytest.mark.parametrize(("before", "kept"), [("en", "fr"), (None, None)])
def test_the_look_for_a_second_language_is_not_repeated_when_the_process_ended(
    conn, tmp_path, before, kept
):
    transcriber = FakeTwoLanguageTranscriber("no", language="en")
    meeting, job = queue_meeting(conn, tmp_path / "a")
    store.update_meeting(conn, meeting.id, language=before, second_language="fr")
    store.update_job(conn, job.id, attempts=2)
    pipeline.transcribe(make_ctx(conn, transcriber), meeting.id, lambda p: None)
    assert transcriber.second_calls == [] and transcriber.calls
    assert store.get_meeting(conn, meeting.id).second_language == kept

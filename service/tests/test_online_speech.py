"""Speech turned into text by a service. The service here is invented, and so is every word it hears."""
import json
import logging
import re
import types

import httpx
import numpy as np
import pytest
import soundfile as sf

from fakes import FakeDiarizer, FakeEngine, FakeTranscriber, make_ctx, queue_meeting, write_wav
from meetingnotes import jobqueue, online_speech, pipeline, sent, store, usage
from meetingnotes.config import Settings
from meetingnotes.core.prices import CallUsage
from meetingnotes.db.connection import connect
from meetingnotes.jobqueue import JobRunner
from meetingnotes.live import LiveTranscript
from meetingnotes.ports import SpeakerTurn
from meetingnotes.soniox import Left, Leftovers, Soniox, SpeechKeyRefused, SpeechServiceError, key_mark
from test_api import client_for
from test_compare import database_at

KEY = "sk-test-" + "Zq9" * 8
OTHER_KEY = "sk-test-" + "Wx7" * 8
FILE = "84c32fc6-4fb5-4e7a-b656-b5ec70493753"
JOB = "73d4357d-cad2-4338-a60d-ec6f2044f721"
TOKENS = [
    {"text": "Hei", "start_ms": 100, "end_ms": 400, "confidence": 0.9, "language": "no"},
    {"text": " al", "start_ms": 400, "end_ms": 500, "confidence": 0.9, "language": "no"},
    {"text": "le.", "start_ms": 500, "end_ms": 800, "confidence": 0.9, "language": "no"},
]


class Service:
    """Stands in for Soniox. answers: what a "METHOD path" gives instead, used up one at a time."""

    def __init__(self):
        # Each with the key it was sent with, without which the service does not know it.
        self.held: dict[str, str] = {}
        self.asked: list[str] = []
        self.bodies: list[dict] = []
        self.sounds: list[bytes] = []
        self.states = ["queued", "processing", "completed"]
        self.tokens = TOKENS
        self.answers: dict[str, list] = {}

    def __call__(self, request):
        assert request.url.host == "api.soniox.com" and request.url.scheme == "https"
        key = request.headers["authorization"].removeprefix("Bearer ")
        assert key in (KEY, OTHER_KEY)
        path = request.url.path.removeprefix("/v1/")
        asked = f"{request.method} {path}"
        body = request.read()
        self.asked.append(asked)
        if self.answers.get(asked):
            answer = self.answers[asked].pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer
        if asked == "GET models":
            return httpx.Response(200, json={"models": []})
        if asked == "POST files":
            self.sounds.append(body)
            self.held[f"files/{FILE}"] = key
            return httpx.Response(201, json={"id": FILE})
        if asked == "POST transcriptions":
            self.bodies.append(json.loads(body))
            self.held[f"transcriptions/{JOB}"] = key
            return httpx.Response(201, json={"id": JOB, "status": "queued"})
        if asked == f"GET transcriptions/{JOB}":
            return httpx.Response(200, json={"status": self.states.pop(0), "error_message": "secret words"})
        if asked == f"GET transcriptions/{JOB}/transcript":
            return httpx.Response(200, json={"tokens": self.tokens})
        if request.method == "DELETE" and self.held.get(path) == key:
            del self.held[path]
            return httpx.Response(204)
        return httpx.Response(404, json={"error_type": "not_found"})


@pytest.fixture
def service():
    return Service()


@pytest.fixture
def left(tmp_path):
    return Leftovers(tmp_path / "left")


@pytest.fixture
def client(service, left):
    return soniox_for(service, left)


def soniox_for(service, left, key=KEY, **more):
    server = httpx.Client(transport=httpx.MockTransport(service))
    return Soniox(key, left, **more, client=server, sleep=lambda s: None)


def write(client, **changes):
    asked = {"hints": ["no"], "only_hints": False, "terms": [], "on_progress": lambda p: None,
             "on_sending": lambda: None}  # fmt: skip
    return client.transcribe(b"fLaC sound", 10.0, **(asked | changes))


def refused(status, kind="x"):
    return httpx.Response(status, json={"error_type": kind, "message": "secret words"})


# The service


def test_words_come_back_and_nothing_stays_there(service, client, left):
    seen = []
    tokens = write(client, on_progress=seen.append)
    assert [(t.text, t.start_s, t.end_s, t.language) for t in tokens][:2] == [
        ("Hei", 0.1, 0.4, "no"), (" al", 0.4, 0.5, "no")
    ]  # fmt: skip
    assert service.held == {} and left.all() == []
    assert seen == sorted(seen) and 0 <= seen[0] and seen[-1] < 1


def test_only_the_sound_the_languages_and_the_words_are_sent(service, client):
    write(client, hints=["no", "xx"], terms=["Nordlys"])
    assert service.bodies == [
        {
            "model": "stt-async-v6",
            "file_id": FILE,
            "enable_language_identification": True,
            "language_hints": ["no"],
            "language_hints_strict": False,
            "context": {"terms": ["Nordlys"]},
        }
    ]
    [sound] = service.sounds
    assert b'filename="speech.flac"' in sound and sound.count(b"Content-Disposition") == 1


def test_a_word_list_that_is_too_long_is_cut(service, client):
    write(client, hints=[], terms=["a" * 99] * 200)
    assert len(service.bodies[0]["context"]["terms"]) == 80
    assert "language_hints" not in service.bodies[0]


@pytest.mark.parametrize(
    ("status", "words"),
    [(402, "credit"), (403, "may not"), (429, "busy"), (400, "HTTP 400"), (302, "HTTP 302")],
)
def test_a_refusal_says_what_to_do_and_never_repeats_the_service(service, client, status, words, caplog):
    caplog.set_level(logging.DEBUG)
    service.answers["POST transcriptions"] = [refused(status)]
    with pytest.raises(SpeechServiceError, match=words) as caught:
        write(client)
    assert service.held == {}
    for text in (str(caught.value), caplog.text):
        assert "secret" not in text and KEY not in text


def test_a_refused_key_is_told_apart(service, client):
    service.answers["GET models"] = [refused(401)]
    with pytest.raises(SpeechKeyRefused):
        client.check()
    client.check()


@pytest.mark.parametrize("state", ["error", "failed"])
def test_a_failure_there_deletes_the_sound(service, client, left, state):
    service.states = ["queued", state]
    with pytest.raises(SpeechServiceError, match="could not turn") as caught:
        write(client)
    assert "secret" not in str(caught.value)
    assert service.held == {} and left.all() == []


def test_a_short_loss_of_the_network_while_it_works_does_no_harm(service, client):
    service.answers[f"GET transcriptions/{JOB}"] = [httpx.ConnectError("gone"), refused(503), refused(429)]
    assert len(write(client)) == 3


def test_a_long_loss_of_the_network_ends_it(service, left):
    now = iter(range(0, 100_000, 60))
    client = Soniox(
        KEY, left, client=httpx.Client(transport=httpx.MockTransport(service)), sleep=lambda s: None,
        clock=lambda: next(now),
    )  # fmt: skip
    service.answers[f"GET transcriptions/{JOB}"] = [httpx.ConnectError("gone")] * 50
    with pytest.raises(SpeechServiceError, match="could not be reached"):
        write(client)


def test_it_is_not_waited_for_without_end(service, left):
    now = iter(range(0, 100_000, 600))
    client = Soniox(
        KEY, left, client=httpx.Client(transport=httpx.MockTransport(service)), sleep=lambda s: None,
        clock=lambda: next(now),
    )  # fmt: skip
    service.states = ["processing"] * 50
    with pytest.raises(SpeechServiceError, match="within an hour"):
        write(client)
    assert service.held == {}


class Stopped(Exception):
    pass


@pytest.mark.parametrize("after", [0, 3])
def test_a_stop_ends_the_upload_or_the_wait_and_deletes(service, client, after):
    told = []

    def stop(part):
        told.append(part)
        if len(told) > after:
            raise Stopped

    with pytest.raises(Stopped):
        write(client, on_progress=stop)
    assert service.held == {}


def paths(left):
    return [one.path for one in left.all()]


def test_what_could_not_be_deleted_is_deleted_later(service, client, left):
    service.answers[f"DELETE files/{FILE}"] = [httpx.ConnectError("gone"), refused(503)]
    write(client)
    assert paths(left) == [f"files/{FILE}"] and list(service.held) == [f"files/{FILE}"]
    client.delete_leftovers()
    assert paths(left) == [f"files/{FILE}"]
    client.delete_leftovers()
    assert left.all() == [] and service.held == {}


def test_one_that_is_refused_does_not_hold_up_the_others(service, client, left):
    for path in ("files/a", "files/b"):
        service.held[path] = KEY
        left.add(Left(path, key_mark(KEY)))
    service.answers["DELETE files/a"] = [refused(409)]
    client.delete_leftovers()
    assert paths(left) == ["files/a"] and list(service.held) == ["files/a"]


def test_what_another_key_sent_is_left_to_that_key(service, left):
    service.held[f"files/{FILE}"] = KEY
    left.add(Left(f"files/{FILE}", key_mark(KEY)))
    soniox_for(service, left, OTHER_KEY).delete_leftovers()
    assert paths(left) == [f"files/{FILE}"] and service.asked == []


def test_what_is_gone_already_or_a_month_old_is_forgotten(service, client, left, tmp_path):
    left.add(Left(f"files/{FILE}", key_mark(KEY)))
    client.delete_leftovers()
    assert left.all() == []
    left.add(Left("files/old", key_mark(KEY)))
    [note] = (tmp_path / "left").iterdir()
    assert KEY not in note.read_text(encoding="utf-8")
    aged = json.loads(note.read_text(encoding="utf-8")) | {"since": "2026-01-01T00:00:00+00:00"}
    note.write_text(json.dumps(aged), encoding="utf-8")
    assert left.all() == [] and not note.exists()


@pytest.mark.parametrize("text", ["", "[]", "{", '{"path": "files/a"}'])
def test_a_broken_note_does_not_stop_the_app(left, tmp_path, text):
    left.add(Left("files/b", "k"))
    (tmp_path / "left" / "broken.json").write_text(text, encoding="utf-8")
    assert left.all() == [Left("files/b", "k")]


def test_a_language_the_service_does_not_know_is_not_sent(service, client):
    with pytest.raises(SpeechServiceError, match="on this PC"):
        write(client, hints=["xx"], only_hints=True)
    assert service.asked == []


@pytest.mark.parametrize("found", ["../models", "", None, 7])
def test_an_id_that_is_not_one_never_becomes_an_address(service, client, found):
    service.answers["POST files"] = [httpx.Response(201, json={"id": found})]
    with pytest.raises(SpeechServiceError):
        write(client)
    assert service.asked == ["POST files"]


@pytest.mark.parametrize(
    "answer", [{}, {"tokens": 3}, {"tokens": [{"start_ms": 1, "end_ms": 2}]}, {"tokens": [1]}]
)
def test_an_answer_of_another_shape_is_a_failure_in_our_words(service, client, answer):
    service.answers[f"GET transcriptions/{JOB}/transcript"] = [httpx.Response(200, json=answer)]
    with pytest.raises(SpeechServiceError, match="does not know"):
        write(client)
    assert service.held == {}


# A meeting


def speech(audio, gain):
    return [(1.0, 2.0)]


@pytest.fixture
def meeting(conn, tmp_path, service, left):
    """A context that sends to the service, and a recorded meeting in the queue. chosen can be emptied."""
    choice = [True]
    online = online_speech.OnlineTranscriber(
        soniox_for(service, left), still_chosen=lambda: bool(choice), speech=speech
    )
    ctx = make_ctx(conn, FakeTranscriber(), FakeEngine(reply="Summary"), diarizer=FakeDiarizer(
        [SpeakerTurn(1000, 2000, "SPEAKER_00")]
    ), transcription="soniox")  # fmt: skip
    ctx.online = lambda: online
    made, _ = queue_meeting(conn, tmp_path / "a")
    for track in ("mic", "system"):
        write_wav(tmp_path / "a" / f"{track}.wav", 5)
    service.states = ["completed"] * 4
    return types.SimpleNamespace(ctx=ctx, id=made.id, choice=choice)


def run(ctx):
    JobRunner(ctx, is_recording=lambda: False, set_low_priority=lambda low: None).run_next()


def lines(conn, meeting_id):
    return [(s.track, s.text, s.start_ms) for s in store.get_segments(conn, meeting_id)]


def test_a_meeting_is_written_by_the_service(conn, meeting, service):
    store.set_words(conn, ["Nordlys"])
    run(meeting.ctx)
    after = store.get_meeting(conn, meeting.id)
    assert (after.status, after.language) == ("done", "no")
    assert sorted(lines(conn, meeting.id)) == [("mic", "Hei alle.", 1100), ("system", "Hei alle.", 1100)]
    assert after.audio_delete_after is not None
    assert meeting.ctx.transcriber.calls == [] and meeting.ctx.transcriber.detect_calls == []
    assert service.held == {} and len(service.sounds) == 2
    assert service.bodies[0]["context"] == {"terms": ["Nordlys"]}


def test_only_the_speech_leaves_the_pc(meeting, service, tmp_path):
    run(meeting.ctx)
    body = service.sounds[0]
    start = body.index(b"fLaC")
    (tmp_path / "sent.flac").write_bytes(body[start : body.rindex(b"\r\n--")])
    sound, rate = sf.read(tmp_path / "sent.flac", dtype="int16")
    assert (rate, len(sound)) == (16000, 16000) and np.abs(sound).max() > 0


def test_where_the_sound_went_and_what_it_cost_is_kept(conn, meeting):
    run(meeting.ctx)
    assert sent.of_meeting(conn, meeting.id)[0] == sent.Service(
        "Soniox (api.soniox.com)", "api.soniox.com", text=False, sound=True
    )
    [by_purpose] = [p for p in usage.by_purpose(conn, None, None) if p.purpose == "transcription"]
    assert (by_purpose.runs, by_purpose.answers, by_purpose.audio_ms, by_purpose.uncounted) == (1, 2, 2000, 0)
    assert by_purpose.cost_usd == pytest.approx(2 / 3600 * 0.10)


def test_a_failure_sends_nothing_elsewhere_and_this_pc_can_do_it(conn, meeting, service):
    service.answers["POST transcriptions"] = [refused(402)]
    run(meeting.ctx)
    job = store.latest_job(conn, meeting.id)
    assert (job.state, job.step) == ("failed", "transcribe") and "credit" in job.error
    assert meeting.ctx.transcriber.calls == [] and lines(conn, meeting.id) == []
    assert service.held == {}
    # It was sent all the same.
    assert [s.sound for s in sent.of_meeting(conn, meeting.id)] == [True]

    asked = len(service.asked)
    assert jobqueue.retry(conn, meeting.id, on_this_pc=True).on_this_pc
    run(meeting.ctx)
    assert store.get_meeting(conn, meeting.id).status == "done"
    assert len(meeting.ctx.transcriber.calls) == 2 and len(service.asked) == asked


def test_no_more_is_sent_once_the_person_goes_back_to_this_pc(conn, meeting, service):
    first = iter([None])

    def answer(request):
        reply = service(request)
        if request.url.path.endswith("/transcript") and next(first, 1) is None:
            meeting.choice.clear()
        return reply

    meeting.ctx.online()._client._client = httpx.Client(transport=httpx.MockTransport(answer))
    run(meeting.ctx)
    job = store.latest_job(conn, meeting.id)
    assert job.state == "failed" and "nothing more was sent" in job.error
    assert len(service.sounds) == 1 and service.held == {} and lines(conn, meeting.id) == []


def test_an_upload_is_cut_short_when_the_person_goes_back_to_this_pc(conn, meeting, service, monkeypatch):
    monkeypatch.setattr(online_speech, "CHOICE_EVERY_S", 0)
    meeting.choice.clear()
    run(meeting.ctx)
    assert service.sounds == [] and sent.of_meeting(conn, meeting.id) == []


def test_sound_of_a_lost_upload_counts_as_sent_without_a_cost(conn, meeting, service):
    service.answers["POST files"] = [httpx.ReadError("gone")]
    run(meeting.ctx)
    assert store.latest_job(conn, meeting.id).state == "failed"
    assert [s.sound for s in sent.of_meeting(conn, meeting.id)] == [True]
    [row] = [p for p in usage.by_purpose(conn, None, None) if p.purpose == "transcription"]
    assert (row.audio_ms, row.unpriced, row.cost_usd or 0) == (1000, 1, 0)


def test_trying_again_goes_to_the_service(conn, meeting, service):
    service.answers["POST files"] = [refused(503)]
    run(meeting.ctx)
    assert not jobqueue.retry(conn, meeting.id).on_this_pc
    run(meeting.ctx)
    assert store.get_meeting(conn, meeting.id).status == "done" and meeting.ctx.transcriber.calls == []


def test_a_failure_halfway_changes_nothing(conn, meeting, service):
    service.states = ["completed", "error"]
    run(meeting.ctx)
    assert store.latest_job(conn, meeting.id).state == "failed" and lines(conn, meeting.id) == []


def test_another_language_goes_to_the_service_as_the_only_one(conn, meeting, service):
    run(meeting.ctx)
    jobqueue.transcribe_again(conn, meeting.id, "sv")
    service.states = ["completed"] * 2
    run(meeting.ctx)
    after = store.get_meeting(conn, meeting.id)
    assert (after.status, after.language) == ("done", "sv")
    assert service.bodies[-1]["language_hints"] == ["sv"] and service.bodies[-1]["language_hints_strict"]


def test_silence_is_not_sent(conn, meeting, service, tmp_path):
    for track in ("mic", "system"):
        sf.write(tmp_path / "a" / f"{track}.wav", np.zeros(16000, dtype=np.int16), 16000)
    run(meeting.ctx)
    assert service.asked == [] and store.get_meeting(conn, meeting.id).status == "done"
    assert sent.of_meeting(conn, meeting.id) == []


def test_nothing_is_transcribed_while_recording(meeting):
    meeting.ctx.transcriber = None
    assert LiveTranscript(meeting.ctx).step() is False


# The choice


@pytest.fixture
def chosen(deps, fake_keyring, service, monkeypatch):
    def made(key, left, **more):
        return soniox_for(service, left, key, **more)

    monkeypatch.setattr(online_speech, "Soniox", made)
    return deps


def test_this_pc_is_the_standard_and_needs_no_key(deps, fake_keyring):
    assert online_speech.transcriber(deps.settings, deps.data_dir) is None
    with client_for(deps) as api:
        found = api.get("/speech-service").json()
        assert (found["chosen"], found["key_set"], found["host"]) == (False, False, "api.soniox.com")
        assert api.get("/settings").json()["transcription"] == "this_pc"


def test_a_service_is_chosen_only_with_a_key(chosen, service, fake_keyring):
    with client_for(chosen) as api:
        assert api.put("/speech-service", json={"transcription": "soniox"}).status_code == 409
        saved = api.put("/speech-service/key", json={"key": KEY}).json()
        assert saved["checked"] and saved["service"]["key_set"] and not saved["service"]["chosen"]
        assert KEY not in json.dumps(saved) and service.asked == ["GET models"]
        assert api.put("/speech-service", json={"transcription": "soniox"}).json()["chosen"]
        assert api.get("/settings").json()["transcription"] == "soniox"
        assert online_speech.transcriber(chosen.settings, chosen.data_dir) is not None

        gone = api.delete("/speech-service/key").json()
        assert not gone["chosen"] and not gone["key_set"] and fake_keyring == {}
        assert api.get("/settings").json()["transcription"] == "this_pc"


def test_a_refused_key_is_not_saved(chosen, service, fake_keyring):
    service.answers["GET models"] = [refused(401)]
    with client_for(chosen) as api:
        answer = api.put("/speech-service/key", json={"key": KEY})
        assert answer.status_code == 409 and KEY not in answer.text and fake_keyring == {}


def test_a_key_is_saved_when_the_service_cannot_be_asked(chosen, service):
    service.answers["GET models"] = [httpx.ConnectError("gone")]
    with client_for(chosen) as api:
        saved = api.put("/speech-service/key", json={"key": KEY}).json()
        assert saved["service"]["key_set"] and not saved["checked"]


def left_there(deps, service, path=f"files/{FILE}", key=KEY):
    service.held[path] = key
    Leftovers(deps.data_dir / online_speech.LEFTOVERS_NAME).add(Left(path, key_mark(key)))


@pytest.mark.parametrize("replaced", [True, False])
def test_the_old_key_is_kept_until_what_it_sent_is_deleted(chosen, service, fake_keyring, replaced):
    left_there(chosen, service)
    with client_for(chosen) as api:
        api.put("/speech-service/key", json={"key": KEY})
        if replaced:
            api.put("/speech-service/key", json={"key": OTHER_KEY})
        else:
            api.delete("/speech-service/key")
        now = api.get("/speech-service").json()
        assert (now["key_set"], now["sound_left"]) == (replaced, True)
    assert KEY in fake_keyring.values() and service.held
    service.answers[f"DELETE files/{FILE}"] = [httpx.ConnectError("gone")]
    online_speech.delete_leftovers(chosen.data_dir)
    assert KEY in fake_keyring.values() and online_speech.is_sound_left(chosen.data_dir)
    online_speech.delete_leftovers(chosen.data_dir)
    assert service.held == {} and not online_speech.is_sound_left(chosen.data_dir)
    assert list(fake_keyring.values()) == ([OTHER_KEY] if replaced else [])


def test_every_old_key_with_something_left_is_kept(chosen, service, fake_keyring):
    online_speech.save_key("soniox", KEY, chosen.data_dir)
    left_there(chosen, service, "files/a", KEY)
    online_speech.save_key("soniox", OTHER_KEY, chosen.data_dir)
    left_there(chosen, service, "files/b", OTHER_KEY)
    online_speech.delete_key("soniox", chosen.data_dir)
    assert sorted(fake_keyring.values()) == sorted([KEY, OTHER_KEY])
    online_speech.delete_leftovers(chosen.data_dir)
    assert service.held == {} and fake_keyring == {}


def test_an_old_key_goes_after_a_month_with_what_it_was_kept_for(chosen, service, fake_keyring):
    online_speech.save_key("soniox", KEY, chosen.data_dir)
    left_there(chosen, service)
    online_speech.delete_key("soniox", chosen.data_dir)
    [note] = (chosen.data_dir / online_speech.LEFTOVERS_NAME).glob("*.json")
    aged = json.loads(note.read_text(encoding="utf-8")) | {"since": "2026-01-01T00:00:00+00:00"}
    note.write_text(json.dumps(aged), encoding="utf-8")
    online_speech.delete_leftovers(chosen.data_dir)
    assert fake_keyring == {}


def test_a_key_removed_during_an_upload_still_deletes_what_it_sent(chosen, service, fake_keyring, tmp_path):
    online_speech.save_key("soniox", KEY, chosen.data_dir)
    chosen.settings.transcription = "soniox"
    chosen.settings.save(chosen.data_dir)
    online = online_speech.transcriber(chosen.settings, chosen.data_dir)
    service.answers[f"DELETE files/{FILE}"] = [httpx.ConnectError("gone")]
    write(online._client, on_sending=lambda: online_speech.delete_key("soniox", chosen.data_dir))
    assert list(service.held) == [f"files/{FILE}"] and list(fake_keyring.values()) == [KEY]
    online_speech.delete_leftovers(chosen.data_dir)
    assert service.held == {} and fake_keyring == {}


def test_the_saved_choice_is_what_counts_while_sending(chosen, service, fake_keyring):
    online_speech.save_key("soniox", KEY, chosen.data_dir)
    chosen.settings.transcription = "soniox"
    chosen.settings.save(chosen.data_dir)
    online = online_speech.transcriber(chosen.settings, chosen.data_dir)
    assert online._still_chosen()
    Settings().save(chosen.data_dir)
    assert not online._still_chosen()
    (chosen.data_dir / "settings.json").write_text("{", encoding="utf-8")
    assert not online._still_chosen()


def test_without_its_key_a_chosen_service_says_so(chosen, fake_keyring):
    chosen.settings.transcription = "soniox"
    with pytest.raises(pipeline.PipelineError, match=re.escape("Settings > Transcription")):
        online_speech.transcriber(chosen.settings, chosen.data_dir)


# The database


def test_migration_50_keeps_what_was_used_and_counts_it_in_the_revision(tmp_path, monkeypatch):
    path = tmp_path / "old.db"
    old = database_at(path, monkeypatch, 49)
    old.executescript(
        """
        INSERT INTO meetings (id, title, started_at, space, status, engine, recorded)
          VALUES (1, 'Old', '2026-12-02T09:00:00Z', 'work', 'done', 'claude_api', 1);
        INSERT INTO jobs (id, meeting_id, step, state, created_at)
          VALUES (1, 1, 'cleanup', 'done', '2026-12-02T10:00:00Z');
        INSERT INTO engine_usage (id, created_at, meeting_id, job_id, run, purpose, engine,
            engine_display_name, model, input_tokens, output_tokens, cost_usd, cost_basis, destination)
          VALUES (7, '2026-12-02T10:00:00Z', 1, 1, 'r', 'ask', 'openai', 'Example', 'm', 10, 2, 0.5, 'list',
            'Example (api.example.com)');
        """
    )
    before = tuple(old.execute("SELECT * FROM engine_usage").fetchone())
    old.close()
    conn = connect(path)
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert tuple(conn.execute("SELECT * FROM engine_usage").fetchone()) == (*before, None)
    assert store.get_job(conn, 1).on_this_pc is False
    was = store.revision(conn)
    usage.record(conn, CallUsage("m", None, None, 0.1, "list"), purpose="transcription", engine="soniox",
                 engine_display_name="Soniox", meeting_id=1, job_id=1, run="s", audio_ms=5)  # fmt: skip
    assert store.revision(conn) > was and usage.totals(conn, None, None).audio_ms == 5
    conn.close()


def test_the_real_detector_sends_no_silence():
    pytest.importorskip("openvino")
    assert online_speech.speech_in(np.zeros(5 * 16000, dtype=np.float32), 1.0) == []

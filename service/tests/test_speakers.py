"""The API and CLI for speaker labels, and the token older versions could save. No model, no network."""

import io
import logging
import sys
import threading
import types

import pytest

from fakes import FakeDiarizer, keyring_errors, make_deps, write_wav
from meetingnotes import api, cli, speakers, store
from meetingnotes.models import Segment
from meetingnotes.ports import SpeakerTurn
from meetingnotes.speakers import remove_old_token
from test_api import add_meeting, client_for, client_with_worker, wait_for_status

TOKEN = "hf_" + "A1b2C3d4" * 4


@pytest.fixture
def keyring_store(monkeypatch):
    saved = {}

    class PasswordDeleteError(Exception):
        pass

    def delete_password(service, name):
        if (service, name) not in saved:
            raise PasswordDeleteError(name)
        del saved[(service, name)]

    module = types.ModuleType("keyring")
    module.get_password = lambda service, name: saved.get((service, name))
    module.set_password = lambda service, name, value: saved.__setitem__((service, name), value)
    module.delete_password = delete_password
    module.errors = keyring_errors(PasswordDeleteError)
    monkeypatch.setitem(sys.modules, "keyring", module)
    return saved


# The Hugging Face token of versions up to 0.3.0


def test_the_old_token_is_removed_and_other_secrets_stay(keyring_store, caplog):
    caplog.set_level(logging.DEBUG)
    keyring_store[("MeetingNotes", "huggingface_token")] = TOKEN
    keyring_store[("MeetingNotes", "logseq_api_token")] = "kept"
    remove_old_token()
    remove_old_token()
    assert keyring_store == {("MeetingNotes", "logseq_api_token"): "kept"}
    assert TOKEN not in caplog.text


def test_a_failing_credential_store_does_not_stop_the_start(monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)

    def fail(*args):
        raise OSError(f"backend failed for {TOKEN}")

    module = types.ModuleType("keyring")
    module.get_password = lambda service, name: TOKEN
    module.delete_password = fail
    module.errors = keyring_errors(KeyError)
    monkeypatch.setitem(sys.modules, "keyring", module)
    remove_old_token()
    monkeypatch.setitem(sys.modules, "keyring", None)
    remove_old_token()
    assert TOKEN not in caplog.text and "OSError" in caplog.text


def test_serving_removes_the_old_token(deps, monkeypatch):
    called = threading.Event()
    monkeypatch.setattr(speakers, "remove_old_token", called.set)
    api.serve(deps, out=io.StringIO(), run=lambda server, sock: None)
    assert called.wait(5)


# API


def test_api_settings_carry_the_speaker_defaults(deps):
    with client_for(deps) as client:
        body = client.patch(
            "/settings", json={"label_speakers_default": True, "speaker_labels_max_minutes": 90}
        )
        assert body.status_code == 200
        assert (
            body.json()["label_speakers_default"] is True and body.json()["speaker_labels_max_minutes"] == 90
        )
        assert client.patch("/settings", json={"speaker_labels_max_minutes": 601}).status_code == 422


def test_api_meeting_switch_is_editable_until_processing_labels(deps):
    meeting_id = add_meeting(deps, processed=False)
    with client_for(deps) as client:
        meeting = client.get(f"/meetings/{meeting_id}").json()["meeting"]
        assert meeting["label_speakers_editable"] is True and meeting["labels_state"] is None
        patched = client.patch(f"/meetings/{meeting_id}", json={"label_speakers": True})
        assert patched.status_code == 200 and patched.json()["label_speakers"] is True
    conn = deps.connect()
    deps.job_runner(conn).run_next()
    conn.close()
    with client_for(deps) as client:
        meeting = client.get(f"/meetings/{meeting_id}").json()["meeting"]
        assert meeting["label_speakers_editable"] is False
        response = client.patch(f"/meetings/{meeting_id}", json={"label_speakers": False})
        assert response.status_code == 409 and "addSpeakerLabels" in response.json()["detail"]
        # A refused switch refuses the whole change.
        response = client.patch(f"/meetings/{meeting_id}", json={"label_speakers": False, "title": "New"})
        assert response.status_code == 409
        meeting = client.get(f"/meetings/{meeting_id}").json()["meeting"]
        assert meeting["title"] != "New" and meeting["label_speakers"] is True


def test_api_add_labels_afterwards_runs_a_label_job(tmp_path, monkeypatch):
    diarizer = FakeDiarizer([SpeakerTurn(0, 2000, "SPEAKER_00")])
    deps = make_deps(tmp_path, monkeypatch, diarizer=diarizer)
    meeting_id = system_meeting(deps)
    with client_with_worker(deps) as client:
        response = client.post(f"/meetings/{meeting_id}/speaker-labels", json={"with_summary": True})
        assert response.status_code == 202
        job = response.json()
        assert (job["kind"], job["step"], job["with_summary"], job["step_index"], job["step_count"]) == (
            "label",
            "label",
            True,
            0,
            3,
        )
        body = wait_for_status(client, meeting_id, "done")
        assert body["meeting"]["job"]["state"] == "done"
        assert body["meeting"]["labels_state"] == "done" and body["meeting"]["label_speakers"] is True
        speakers_ = client.get(f"/meetings/{meeting_id}/speakers").json()
        assert [s["label"] for s in speakers_] == ["Speaker 1"]
        removed = client.delete(f"/meetings/{meeting_id}/speaker-labels")
        assert removed.status_code == 200 and removed.json()["labels_state"] is None
        assert [s["label"] for s in client.get(f"/meetings/{meeting_id}/speakers").json()] == ["others"]


def test_api_labels_again_looks_for_the_number_of_voices_the_person_gave(tmp_path, monkeypatch):
    diarizer = FakeDiarizer([SpeakerTurn(0, 2000, "SPEAKER_00")])
    deps = make_deps(tmp_path, monkeypatch, diarizer=diarizer)
    meeting_id = system_meeting(deps)
    with client_with_worker(deps) as client:
        for bad in (0, 31):
            refused = client.post(f"/meetings/{meeting_id}/speaker-labels", json={"other_voices": bad})
            assert refused.status_code == 422
        url = f"/meetings/{meeting_id}/speaker-labels"
        assert client.post(url, json={"other_voices": 3}).status_code == 202
        assert wait_for_status(client, meeting_id, "done")["meeting"]["other_voices"] == 3
        assert diarizer.speakers == 3
        # Without a number the labelling finds out again.
        assert client.post(f"/meetings/{meeting_id}/speaker-labels", json={}).status_code == 202
        assert wait_for_status(client, meeting_id, "done")["meeting"]["other_voices"] is None
        assert diarizer.speakers is None


def test_api_takes_the_number_of_people_in_the_room_until_labelling(deps):
    with client_for(deps) as client:
        client.post("/recording/start")
        meeting_id = client.get("/meetings").json()[0]["id"]
        url = f"/meetings/{meeting_id}"
        for bad in (-1, 31):
            assert client.patch(url, json={"room_voices": bad}).status_code == 422
        assert client.patch(url, json={"room_voices": 1}).json()["room_voices"] == 1
        assert client.patch(url, json={"room_voices": None}).json()["room_voices"] is None
        client.post("/recording/stop")
        conn = deps.connect()
        store.update_meeting(conn, meeting_id, status="done")
        conn.execute("UPDATE jobs SET state = 'done'")
        conn.close()
        assert client.patch(url, json={"room_voices": 2}).status_code == 409


def test_api_says_which_voice_is_the_user(deps):
    conn = deps.connect()
    meeting = store.create_meeting(conn, title="Room", space="work", engine="ollama")
    store.update_meeting(conn, meeting.id, status="done")
    lines = [
        Segment(0, 900, "hi", "mic", "me"),
        Segment(1000, 1900, "hello", "mic", "Speaker 1"),
        Segment(2000, 2900, "bye", "mic", "Speaker 2"),
    ]
    store.replace_segments(conn, meeting.id, lines)
    conn.close()
    with client_for(deps) as client:
        url = f"/meetings/{meeting.id}/speakers"
        assert client.post(f"{url}/Speaker 7/own").status_code == 404
        assert client.post(f"{url}/me/own").status_code == 409
        joined = client.post(f"{url}/Speaker 1/own").json()
        assert [s["label"] for s in joined] == ["me", "Speaker 2"]
        own = f"/meetings/{meeting.id}/own-speaker"
        cleared = client.delete(own).json()
        assert [(s["label"], s["is_me"], s["on_mic"]) for s in cleared] == [
            ("me", True, False),
            ("Speaker 2", False, True),
            ("Speaker 3", False, True),
        ]
        assert client.delete(own).status_code == 409
        assert client.delete("/meetings/99/own-speaker").status_code == 404


def test_api_plays_a_clip_of_a_speaker_while_the_audio_is_kept(tmp_path, monkeypatch):
    import base64
    import io

    import soundfile as sf

    deps = make_deps(tmp_path, monkeypatch, diarizer=FakeDiarizer([SpeakerTurn(0, 2000, "SPEAKER_00")]))
    meeting_id = system_meeting(deps)
    write_wav(deps.audio_dir_for(meeting_id) / "system.wav", 5.0)
    with client_for(deps) as client:
        label = client.get(f"/meetings/{meeting_id}/speakers").json()[0]["label"]
        clip = client.get(f"/meetings/{meeting_id}/speakers/{label}/clip")
        assert clip.status_code == 200
        audio, rate = sf.read(io.BytesIO(base64.b64decode(clip.json()["wav_base64"])))
        assert rate == 16000 and len(audio) == 24000
        assert client.get(f"/meetings/{meeting_id}/speakers/nobody/clip").status_code == 404
        added = client.post(f"/meetings/{meeting_id}/speakers", json={"name": "Kari"}).json()
        silent = next(s["label"] for s in added if s["added"])
        assert client.get(f"/meetings/{meeting_id}/speakers/{silent}/clip").status_code == 409
        client.post("/recording/start")
        recording = client.get(f"/meetings/{meeting_id}/speakers/{label}/clip")
        client.post("/recording/stop")
        assert recording.status_code == 409 and "recording" in recording.json()["detail"]
        conn = deps.connect()
        store.update_meeting(conn, meeting_id, audio_deleted_at=store.now_iso())
        conn.close()
        gone = client.get(f"/meetings/{meeting_id}/speakers/{label}/clip")
        assert gone.status_code == 409 and "deleted" in gone.json()["detail"]


def test_api_add_labels_is_409_once_audio_is_gone(deps):
    meeting_id = system_meeting(deps)
    conn = deps.connect()
    store.update_meeting(conn, meeting_id, audio_deleted_at="2026-03-03T09:00:00+00:00")
    conn.close()
    with client_for(deps) as client:
        response = client.post(f"/meetings/{meeting_id}/speaker-labels")
        assert response.status_code == 409 and "audio was deleted" in response.json()["detail"]
        assert client.post("/meetings/999/speaker-labels").status_code == 404


def test_api_start_recording_takes_the_switch(deps):
    with client_for(deps) as client:
        client.post("/recording/start", json={"label_speakers": True})
        meeting_id = client.get("/recording/status").json()["meeting_id"]
        client.post("/recording/stop")
        assert client.get(f"/meetings/{meeting_id}").json()["meeting"]["label_speakers"] is True


def system_meeting(deps):
    """A processed meeting with only computer audio, labelling off."""
    conn = deps.connect()
    try:
        meeting = store.create_meeting(conn, title="Sync", space="work", engine="ollama")
        folder = deps.audio_dir_for(meeting.id)
        folder.mkdir(parents=True)
        write_wav(folder / "system.wav", 1.0)
        store.update_meeting(conn, meeting.id, audio_dir=str(folder), status="queued")
        store.enqueue_job(conn, meeting.id)
        deps.job_runner(conn).run_next()
    finally:
        conn.close()
    return meeting.id


# CLI


def run(deps, *argv, stdin=""):
    out = io.StringIO()
    code = cli.main(list(argv), deps=deps, stdin=io.StringIO(stdin), out=out)
    return code, out.getvalue()


def test_cli_label_a_processed_meeting(tmp_path, monkeypatch):
    deps = make_deps(tmp_path, monkeypatch, diarizer=FakeDiarizer([SpeakerTurn(0, 2000, "SPEAKER_00")]))
    meeting_id = system_meeting(deps)
    code, out = run(deps, "speakers", "label", str(meeting_id))
    assert code == 0 and "Done" in out
    conn = deps.connect()
    assert store.get_meeting(conn, meeting_id).labels_state == "done"
    conn.close()
    assert run(deps, "speakers", "label", "999")[0] == 1


def test_cli_import_takes_the_switch(deps, tmp_path):
    (tmp_path / "in").mkdir()
    mic = write_wav(tmp_path / "in" / "mic.wav", 1.0)
    code, _ = run(deps, "import", str(mic), "--label-speakers", "--no-process")
    assert code == 0
    conn = deps.connect()
    assert store.list_meetings(conn)[0].label_speakers is True
    conn.close()


def test_api_module_exposes_the_speaker_routes():
    paths = api.openapi_schema()["paths"]
    assert {"/speakers", "/meetings/{meeting_id}/speaker-labels"} <= set(paths)

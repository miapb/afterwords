import os
import shutil
import time
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from meetingnotes import audio_import, cli, store
from test_api import client_for, client_with_worker, wait_for_status
from test_media_decode import MEDIA, needs_decoder


def tone(path, *, seconds=2.0, rate=44_100, channels=2, **kwargs):
    t = np.arange(round(seconds * rate)) / rate
    wave = (0.2 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
    sf.write(path, np.stack([wave] * channels, axis=1), rate, **kwargs)
    return path


def test_route_needs_the_token(deps):
    with client_for(deps) as client:
        assert TestClient(client.app).post("/meetings/import", json={"path": "C:/a.wav"}).status_code == 401


def sample(folder, name):
    """A 2 s tone under this name; the kinds soundfile cannot write are copies of files in media/."""
    path = folder / name
    if path.suffix in (".m4a", ".mp4"):
        return Path(shutil.copyfile(MEDIA / f"tone{path.suffix}", path))
    return tone(path)


@pytest.mark.parametrize(
    "name",
    [
        "call.wav",
        "call.flac",
        "call.ogg",
        "call.mp3",
        pytest.param("call.m4a", marks=needs_decoder),
        pytest.param("call.mp4", marks=needs_decoder),
    ],
)
def test_imports_a_file_as_one_16k_track_and_queues_it(deps, tmp_path, name):
    source = sample(tmp_path, name)
    # Half a second to spare: AAC adds up to a tenth of silence.
    stamp = datetime(2026, 11, 28, 10, 0, 2, 500_000, tzinfo=UTC).timestamp()
    os.utime(source, (stamp, stamp))
    before = source.read_bytes()
    with client_for(deps) as client:
        response = client.post("/meetings/import", json={"path": str(source), "space": "personal"})
    assert response.status_code == 201
    meeting = response.json()
    assert meeting["title"] == "Import call" and meeting["space"] == "personal"
    assert meeting["status"] == "queued" and meeting["recorded"] is True
    assert meeting["started_at"].startswith("2026-11-28T10:00:00")
    assert abs(meeting["duration_ms"] - 2000) < 150
    track = deps.audio_dir_for(meeting["id"]) / "system.wav"
    info = sf.info(str(track))
    assert (info.samplerate, info.channels, info.subtype) == (16_000, 1, "PCM_16")
    assert not (deps.audio_dir_for(meeting["id"]) / "mic.wav").exists()
    assert source.read_bytes() == before
    assert list((deps.data_dir / audio_import.TEMP_DIR).iterdir()) == []
    conn = deps.connect()
    try:
        assert [job.meeting_id for job in store.active_jobs(conn)] == [meeting["id"]]
    finally:
        conn.close()


def test_takes_title_start_type_and_speaker_labels_from_the_request(deps, tmp_path):
    source = tone(tmp_path / "call.wav", rate=16_000, channels=1)
    body = {
        "path": str(source),
        "title": "Board meeting",
        "started_at": "2026-11-20T09:00:00+01:00",
        "label_speakers": True,
    }
    with client_for(deps) as client:
        retro = next(t["id"] for t in client.get("/templates").json() if t["label"] == "Retro")
        meeting = client.post("/meetings/import", json=body | {"type_id": retro}).json()
        assert client.post("/meetings/import", json=body | {"type_id": 999}).status_code == 404
    assert meeting["type_id"] == retro
    assert meeting["title"] == "Board meeting" and meeting["label_speakers"] is True
    assert meeting["started_at"].startswith("2026-11-20T08:00:00")


def test_an_imported_file_is_processed_like_a_recording(deps, tmp_path):
    source = tone(tmp_path / "call.wav")
    with client_with_worker(deps) as client:
        meeting = client.post("/meetings/import", json={"path": str(source)}).json()
        wait_for_status(client, meeting["id"], "done")


@pytest.mark.parametrize(
    "make, sentence",
    [
        (lambda folder: folder / "missing.wav", "The file was not found."),
        (lambda folder: folder, "The file was not found."),
        (
            lambda folder: _text(folder / "call.docx"),
            "Only WAV, MP3, FLAC, OGG, M4A, MP4 files can be imported.",
        ),
        (lambda folder: _text(folder / "call.wav"), "The file could not be read as audio."),
        (lambda folder: tone(folder / "empty.wav", seconds=0), "The file holds no audio."),
        (lambda folder: _text(folder / "call.mp4"), "The file could not be read as audio."),
        (lambda folder: _cut_off(folder / "call.mp4"), "The file is not complete."),
        (
            lambda folder: Path(shutil.copyfile(MEDIA / "silent.mp4", folder / "f.mp4")),
            "The file holds no audio.",
        ),
    ],
)
def test_refuses_what_it_cannot_import_without_leaving_a_meeting(deps, tmp_path, make, sentence):
    path = make(tmp_path)
    with client_for(deps) as client:
        response = client.post("/meetings/import", json={"path": str(path)})
        assert response.status_code == 409
        detail = response.json()["detail"]
        assert detail.startswith(sentence) and str(tmp_path) not in detail
        assert client.get("/meetings").json() == []
    assert not (deps.data_dir / "audio").exists()


def test_refuses_a_relative_path_and_a_file_that_is_too_long(deps, tmp_path, monkeypatch):
    source = tone(tmp_path / "call.wav")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(audio_import, "MAX_HOURS", 0)
    with client_for(deps) as client:
        relative = client.post("/meetings/import", json={"path": "call.wav"})
        assert relative.json()["detail"] == "The file was not found."
        long = client.post("/meetings/import", json={"path": str(source)})
        assert long.status_code == 409 and "longer than 0 hours" in long.json()["detail"]


def test_stops_reading_at_the_cap_when_the_header_says_less(tmp_path, monkeypatch):
    source = tone(tmp_path / "call.wav")
    monkeypatch.setattr(audio_import, "MAX_HOURS", 0)
    with pytest.raises(audio_import.AudioImportError, match="longer than 0 hours"):
        audio_import._convert(source, tmp_path / "out.wav")


@needs_decoder
def test_stops_reading_a_phone_recording_at_the_cap(tmp_path, monkeypatch):
    monkeypatch.setattr(audio_import, "MAX_HOURS", 0)
    with pytest.raises(audio_import.AudioImportError, match="longer than 0 hours"):
        audio_import._convert(MEDIA / "tone.m4a", tmp_path / "out.wav")


def test_a_failure_after_the_move_leaves_no_meeting_and_no_track(deps, tmp_path, monkeypatch):
    source = tone(tmp_path / "call.wav")

    def broken(*args, **kwargs):
        raise OSError("disk gone")

    monkeypatch.setattr(store, "enqueue_job", broken)
    with client_for(deps) as client:
        response = client.post("/meetings/import", json={"path": str(source)})
        assert response.status_code == 409
        assert response.json()["detail"] == "The audio could not be copied into the app."
        assert client.get("/meetings").json() == []
    assert list((deps.data_dir / "audio").rglob("*.wav")) == []
    assert list((deps.data_dir / audio_import.TEMP_DIR).iterdir()) == []


def test_a_phone_recording_that_is_too_long_is_refused_before_it_is_decoded(deps, tmp_path, monkeypatch):
    monkeypatch.setattr(audio_import, "MAX_HOURS", 0)
    monkeypatch.setattr(audio_import, "_convert", lambda *args: pytest.fail("it was decoded"))
    with client_for(deps) as client:
        response = client.post("/meetings/import", json={"path": str(MEDIA / "tone.m4a")})
    assert response.status_code == 409 and "longer than 0 hours" in response.json()["detail"]


def test_removes_the_copy_a_stopped_import_left_but_not_one_being_made(tmp_path):
    folder = tmp_path / audio_import.TEMP_DIR
    audio_import.delete_leftovers(tmp_path)
    folder.mkdir()
    left, running = tone(folder / "left.wav"), tone(folder / "running.wav")
    two_hours_ago = time.time() - 7200
    os.utime(left, (two_hours_ago, two_hours_ago))
    audio_import.delete_leftovers(tmp_path)
    assert list(folder.iterdir()) == [running]


def test_a_start_of_the_app_removes_the_copy_a_stopped_import_left(deps):
    folder = deps.data_dir / audio_import.TEMP_DIR
    folder.mkdir()
    left = tone(folder / "left.wav")
    two_hours_ago = time.time() - 7200
    os.utime(left, (two_hours_ago, two_hours_ago))
    cli._maintain(deps, recover=True)
    assert list(folder.iterdir()) == []


def _cut_off(path):
    path.write_bytes((MEDIA / "tone.mp4").read_bytes()[:6000])
    return path


def _text(path):
    path.write_text("not audio", encoding="utf-8")
    return path


def test_refuses_a_rate_that_no_sound_has(deps, tmp_path):
    odd = tone(tmp_path / "odd.wav", rate=audio_import.MAX_RATE + 1, seconds=0.01)
    high = tone(tmp_path / "high.wav", rate=768_000, seconds=0.5)
    with client_for(deps) as client:
        refused = client.post("/meetings/import", json={"path": str(odd)})
        taken = client.post("/meetings/import", json={"path": str(high)})
        assert len(client.get("/meetings").json()) == 1
    assert refused.status_code == 409 and "could not be read as audio" in refused.json()["detail"]
    assert taken.status_code == 201
    assert list((deps.data_dir / audio_import.TEMP_DIR).iterdir()) == []


def test_refuses_such_a_rate_from_a_decoder_too(tmp_path, monkeypatch):
    block = np.zeros((10, 1), dtype=np.float32)
    monkeypatch.setattr(audio_import, "_blocks", lambda source: (part for part in [(block, 2_147_483_647)]))
    with pytest.raises(audio_import.AudioImportError, match="could not be read as audio"):
        audio_import._convert(tmp_path / "odd.m4a", tmp_path / "out.wav")

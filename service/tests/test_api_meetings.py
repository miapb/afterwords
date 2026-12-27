import json
import sqlite3
import threading
import time
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from fakes import SECRET_SPEECH, SECRET_SUMMARY, FakeEngine, make_deps, queue_wav_meeting
from meetingnotes import app, store
from meetingnotes.models import STEPS
from test_api import add_meeting, client_for, client_with_worker, wait_for_status

NEW_ROUTES = [
    ("GET", "/events/state"),
    ("GET", "/recording/levels"),
    ("PATCH", "/meetings/1"),
    ("DELETE", "/meetings/1"),
    ("PUT", "/meetings/1/tags/1"),
    ("DELETE", "/meetings/1/tags/1"),
    ("GET", "/meetings/1/summary"),
    ("PUT", "/meetings/1/summary"),
    ("GET", "/meetings/1/summaries"),
    ("POST", "/meetings/1/summaries"),
    ("GET", "/meetings/1/summaries/1"),
    ("GET", "/meetings/1/speakers"),
    ("PUT", "/meetings/1/speakers/me"),
    ("GET", "/tags"),
    ("POST", "/tags"),
    ("PATCH", "/tags/1"),
    ("DELETE", "/tags/1"),
    ("GET", "/settings"),
    ("PATCH", "/settings"),
    ("GET", "/settings/devices"),
    ("GET", "/engines"),
    ("GET", "/words"),
    ("PUT", "/words"),
    ("GET", "/templates"),
    ("GET", "/templates/1"),
    ("PATCH", "/templates/1"),
    ("POST", "/templates/1/reset"),
]

ME = {"label": "me", "display_name": None, "is_me": True, "added": False, "on_mic": True}


def set_started(deps, meeting_id, started_at):
    conn = deps.connect()
    store.update_meeting(conn, meeting_id, started_at=started_at)
    conn.close()


def make_tag(client, name="Kunde", color=None):
    response = client.post("/tags", json={"name": name, "color": color})
    assert response.status_code == 201
    return response.json()


@pytest.mark.parametrize("method, path", NEW_ROUTES)
def test_new_routes_need_the_token(deps, method, path):
    with client_for(deps) as client:
        assert TestClient(client.app).request(method, path).status_code == 401


# Listing and filters


def test_list_items_carry_tags_job_and_length(deps):
    meeting_id = add_meeting(deps)
    with client_for(deps) as client:
        tag = make_tag(client)
        client.put(f"/meetings/{meeting_id}/tags/{tag['id']}")
        [item] = client.get("/meetings").json()
    assert item["title"] == "Sync" and item["engine"] == "ollama" and item["status"] == "done"
    assert item["tags"] == [{"id": tag["id"], "name": "Kunde", "color": None, "meeting_count": 1}]
    assert item["job"]["state"] == "done" and item["job"]["step"] == "cleanup"
    assert item["job"]["step_index"] == len(STEPS) - 1 and item["job"]["step_count"] == len(STEPS)
    assert item["started_at"].endswith("Z")


def test_list_shows_step_and_progress_of_a_queued_job(deps):
    meeting_id = add_meeting(deps, processed=False)
    conn = deps.connect()
    job = store.latest_job(conn, meeting_id)
    store.update_job(conn, job.id, state="running", step="merge", progress=0.4)
    conn.close()
    with client_for(deps) as client:
        [item] = client.get("/meetings").json()
    assert item["job"]["step"] == "merge" and item["job"]["step_index"] == 2
    assert item["job"]["progress"] == pytest.approx(0.4)


def test_list_filters_by_space_status_tag_and_dates(deps):
    # Processed first: the runner takes the oldest queued job.
    new = add_meeting(deps, title="New", space="personal")
    old = add_meeting(deps, title="Old", processed=False)
    set_started(deps, old, "2026-03-01T08:00:00+00:00")
    set_started(deps, new, "2026-03-02T08:00:00+00:00")
    with client_for(deps) as client:
        tag = make_tag(client)
        client.put(f"/meetings/{old}/tags/{tag['id']}")

        def titles(**params):
            response = client.get("/meetings", params=params)
            assert response.status_code == 200
            return [m["title"] for m in response.json()]

        assert titles() == ["New", "Old"]
        assert titles(space="personal") == ["New"]
        assert titles(status="queued") == ["Old"]
        assert titles(tag_id=tag["id"]) == ["Old"]
        assert titles(tag_id=999) == []
        # Local midnight in Oslo is 23:00 UTC the day before; the offset is honoured.
        assert titles(**{"from": "2026-03-02T00:00:00+01:00"}) == ["New"]
        assert titles(**{"to": "2026-03-02T08:00:00Z"}) == ["Old"]
        assert titles(**{"from": "2026-03-01T00:00:00Z", "to": "2026-03-03T00:00:00Z"}) == ["New", "Old"]


def test_list_rejects_bad_filters(deps):
    with client_for(deps) as client:
        assert client.get("/meetings", params={"from": "2026-03-01T00:00:00"}).status_code == 422
        assert client.get("/meetings", params={"to": "yesterday"}).status_code == 422
        assert client.get("/meetings", params={"status": "lost"}).status_code == 422
        assert client.get("/meetings", params={"tag_id": "x"}).status_code == 422


def test_meeting_detail_lists_speakers(deps):
    meeting_id = add_meeting(deps)
    with client_for(deps) as client:
        body = client.get(f"/meetings/{meeting_id}").json()
    assert body["speakers"] == [ME]
    assert body["meeting"]["tags"] == []


# Editing


def test_patch_changes_title_space_engine_and_moves_the_end_with_the_start(deps):
    meeting_id = add_meeting(deps, processed=False)
    conn = deps.connect()
    store.update_meeting(
        conn, meeting_id, started_at="2026-03-02T09:00:00+00:00", ended_at="2026-03-02T09:30:00+00:00"
    )
    conn.close()
    with client_for(deps) as client:
        response = client.patch(
            f"/meetings/{meeting_id}",
            json={"title": "  Planning ", "space": "personal", "engine": "claude_api",
                  "started_at": "2026-03-02T11:00:00+01:00"},
        )
        assert response.status_code == 200
        body = response.json()
    assert (body["title"], body["space"], body["engine"]) == ("Planning", "personal", "claude_api")
    assert body["started_at"] == "2026-03-02T10:00:00Z"
    assert body["ended_at"] == "2026-03-02T10:30:00Z"


def test_patch_with_only_a_title_keeps_the_rest(deps):
    meeting_id = add_meeting(deps, processed=False)
    with client_for(deps) as client:
        before = client.get(f"/meetings/{meeting_id}").json()["meeting"]
        after = client.patch(f"/meetings/{meeting_id}", json={"title": "Ny"}).json()
    assert after["title"] == "Ny"
    assert {k: after[k] for k in ("started_at", "space", "engine")} == {
        k: before[k] for k in ("started_at", "space", "engine")
    }


@pytest.mark.parametrize(
    "body",
    [
        {"title": ""},
        {"title": "   "},
        {"title": None},
        {"space": "Not a key"},
        {"engine": "gpt"},
        {"engine": None},
        {"started_at": "2026-03-02T09:00:00"},
        {"status": "done"},
        {"audio_dir": "C:/x"},
    ],
)
def test_patch_rejects_invalid_or_non_editable_fields(deps, body):
    meeting_id = add_meeting(deps, processed=False)
    with client_for(deps) as client:
        assert client.patch(f"/meetings/{meeting_id}", json=body).status_code == 422


def test_patch_unknown_meeting_is_404(deps):
    with client_for(deps) as client:
        assert client.patch("/meetings/9", json={"title": "x"}).status_code == 404


# Deleting


def test_delete_removes_the_meeting_and_its_audio(deps):
    meeting_id = add_meeting(deps, processed=False)
    folder = deps.audio_dir_for(meeting_id)
    assert (folder / "mic.wav").is_file()
    with client_for(deps) as client:
        client.put(f"/meetings/{meeting_id}/note", json={"body_markdown": "x"})
        response = client.delete(f"/meetings/{meeting_id}")
        assert response.status_code == 204 and response.content == b""
        assert client.get(f"/meetings/{meeting_id}").status_code == 404
        assert client.delete(f"/meetings/{meeting_id}").status_code == 404
        assert client.get("/meetings").json() == []
    assert not folder.exists()
    conn = deps.connect()
    assert conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM notes").fetchone()[0] == 0
    conn.close()


def test_delete_is_refused_while_recording_or_processing(deps):
    with client_for(deps) as client:
        recording = client.post("/recording/start").json()["meeting_id"]
        assert client.delete(f"/meetings/{recording}").status_code == 409
        client.post("/recording/stop")

        conn = deps.connect()
        job = store.latest_job(conn, recording)
        store.update_job(conn, job.id, state="running")
        conn.close()
        assert client.delete(f"/meetings/{recording}").status_code == 409
        assert (deps.audio_dir_for(recording) / "mic.wav").is_file()


def test_delete_succeeds_when_the_audio_is_in_use_and_the_next_start_removes_it(deps, monkeypatch, caplog):
    meeting_id = add_meeting(deps, processed=False)
    folder = deps.audio_dir_for(meeting_id)

    def locked(audio_dir):
        raise PermissionError(f"{audio_dir} is in use")

    monkeypatch.setattr("meetingnotes.app.delete_audio", locked)
    with client_for(deps) as client:
        assert client.delete(f"/meetings/{meeting_id}").status_code == 204
        assert client.get(f"/meetings/{meeting_id}").status_code == 404
    assert (folder / "mic.wav").is_file()
    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert f"meeting {meeting_id} audio left behind" in logged and str(folder) not in logged

    monkeypatch.undo()
    conn = deps.connect()
    assert app.delete_orphan_audio(deps, conn) == 1
    conn.close()
    assert not folder.exists()


def test_delete_removes_the_row_before_the_audio(deps, monkeypatch):
    meeting_id = add_meeting(deps, processed=False)

    def broken(conn, meeting_id, **kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(store, "delete_meeting", broken)
    with client_for(deps) as client:
        with pytest.raises(sqlite3.OperationalError):
            client.delete(f"/meetings/{meeting_id}")
    assert (deps.audio_dir_for(meeting_id) / "mic.wav").is_file()


# Tags


def test_tag_create_list_rename_color_and_delete(deps):
    first = add_meeting(deps, processed=False)
    second = add_meeting(deps, processed=False)
    with client_for(deps) as client:
        tag = make_tag(client, " Kunde ", "#AABBCC")
        assert (tag["name"], tag["color"], tag["meeting_count"]) == ("Kunde", "#aabbcc", 0)
        other = make_tag(client, "admin")
        for meeting_id in (first, second):
            client.put(f"/meetings/{meeting_id}/tags/{tag['id']}")
        client.put(f"/meetings/{first}/tags/{tag['id']}")
        listed = client.get("/tags").json()
        assert [(t["name"], t["meeting_count"]) for t in listed] == [("admin", 0), ("Kunde", 2)]

        renamed = client.patch(f"/tags/{tag['id']}", json={"name": "Kunder"}).json()
        assert renamed["name"] == "Kunder" and renamed["color"] == "#aabbcc"
        cleared = client.patch(f"/tags/{tag['id']}", json={"color": None}).json()
        assert cleared["color"] is None and cleared["name"] == "Kunder"

        assert client.delete(f"/tags/{other['id']}").status_code == 204
        assert client.delete(f"/tags/{tag['id']}").status_code == 204
        assert client.get("/tags").json() == []
        assert client.get(f"/meetings/{first}").json()["meeting"]["tags"] == []


def test_tag_names_are_unique_ignoring_case(deps):
    with client_for(deps) as client:
        make_tag(client, "Kunde")
        assert client.post("/tags", json={"name": "kunde"}).status_code == 409
        other = make_tag(client, "Intern")
        assert client.patch(f"/tags/{other['id']}", json={"name": "KUNDE"}).status_code == 409


@pytest.mark.parametrize(
    "body",
    [{"name": ""}, {"name": "x" * 51}, {"name": "a", "color": "red"}, {"name": "a", "color": "#12345"},
     {"name": "a", "extra": 1}, {}],
)
def test_tag_create_validates(deps, body):
    with client_for(deps) as client:
        assert client.post("/tags", json=body).status_code == 422


def test_tag_routes_answer_404_for_unknown_ids(deps):
    meeting_id = add_meeting(deps, processed=False)
    with client_for(deps) as client:
        tag = make_tag(client)
        assert client.patch("/tags/99", json={"name": "x"}).status_code == 404
        assert client.delete("/tags/99").status_code == 404
        assert client.put(f"/meetings/{meeting_id}/tags/99").status_code == 404
        assert client.put(f"/meetings/99/tags/{tag['id']}").status_code == 404
        assert client.delete(f"/meetings/{meeting_id}/tags/99").status_code == 404


def test_assign_is_idempotent_and_remove_returns_the_rest(deps):
    meeting_id = add_meeting(deps, processed=False)
    with client_for(deps) as client:
        a, b = make_tag(client, "a"), make_tag(client, "b")
        client.put(f"/meetings/{meeting_id}/tags/{a['id']}")
        tags = client.put(f"/meetings/{meeting_id}/tags/{a['id']}").json()
        assert [t["name"] for t in tags] == ["a"]
        tags = client.put(f"/meetings/{meeting_id}/tags/{b['id']}").json()
        assert [t["name"] for t in tags] == ["a", "b"]
        tags = client.delete(f"/meetings/{meeting_id}/tags/{a['id']}").json()
        assert [t["name"] for t in tags] == ["b"]
        assert client.delete(f"/meetings/{meeting_id}/tags/{a['id']}").status_code == 200


# Summaries


def test_latest_summary_and_versions(deps):
    meeting_id = add_meeting(deps)
    with client_for(deps) as client:
        latest = client.get(f"/meetings/{meeting_id}/summary").json()
        assert latest["body_markdown"] == SECRET_SUMMARY
        versions = client.get(f"/meetings/{meeting_id}/summaries").json()
        assert [v["id"] for v in versions] == [latest["id"]]
        assert "body_markdown" not in versions[0]
        assert versions[0]["engine"] == "fake" and versions[0]["model"] == "fake-1"
        one = client.get(f"/meetings/{meeting_id}/summaries/{latest['id']}").json()
        assert one == latest


def test_an_edited_summary_is_a_new_version_that_later_edits_change(deps):
    meeting_id = add_meeting(deps)
    with client_for(deps) as client:
        first = client.get(f"/meetings/{meeting_id}/summary").json()
        edit = {"base_id": first["id"], "body_markdown": "## Summary\n\nEDITED-TEXT by hand"}
        saved = client.put(f"/meetings/{meeting_id}/summary", json=edit)
        assert saved.status_code == 200
        assert saved.json()["body_markdown"] == edit["body_markdown"]
        assert client.get(f"/meetings/{meeting_id}/summary").json() == saved.json()
        versions = client.get(f"/meetings/{meeting_id}/summaries").json()
        assert [v["engine"] for v in versions] == ["edited", "fake"]
        assert versions[0]["engine_display_name"] == "Edited by hand"
        # An edit made on a version that is no longer the latest is refused, and nothing is stored.
        assert client.put(f"/meetings/{meeting_id}/summary", json=edit).status_code == 409
        empty = edit | {"body_markdown": ""}
        assert client.put(f"/meetings/{meeting_id}/summary", json=empty).status_code == 422
        # Autosave goes on in the edited version; the engine's version stays as it was.
        more = {"base_id": saved.json()["id"], "body_markdown": "## Summary\n\nEDITED-TEXT twice"}
        again = client.put(f"/meetings/{meeting_id}/summary", json=more).json()
        assert (again["id"], again["body_markdown"]) == (saved.json()["id"], more["body_markdown"])
        assert len(client.get(f"/meetings/{meeting_id}/summaries").json()) == 2
        kept = client.get(f"/meetings/{meeting_id}/summaries/{first['id']}").json()
        assert kept["body_markdown"] == first["body_markdown"]
        assert client.post("/search", json={"q": "twice"}).json()["total"] == 1


def test_summary_routes_answer_404(deps):
    other = add_meeting(deps)
    unprocessed = add_meeting(deps, processed=False)
    with client_for(deps) as client:
        assert client.get(f"/meetings/{unprocessed}/summary").status_code == 404
        assert client.get(f"/meetings/{unprocessed}/summaries").json() == []
        summary_id = client.get(f"/meetings/{other}/summary").json()["id"]
        # A summary is only found under its own meeting.
        assert client.get(f"/meetings/{unprocessed}/summaries/{summary_id}").status_code == 404
        assert client.get("/meetings/99/summaries").status_code == 404
        assert client.post("/meetings/99/summaries").status_code == 404
        edit = {"base_id": 1, "body_markdown": "text"}
        assert client.put("/meetings/99/summary", json=edit).status_code == 404
        assert client.put(f"/meetings/{unprocessed}/summary", json=edit).status_code == 404


def test_redo_keeps_earlier_versions_uses_the_override_and_the_notes(tmp_path, monkeypatch):
    engines = {"ollama": FakeEngine(reply="first"), "claude_api": FakeEngine(reply="second")}
    engines["claude_api"].name = "claude_api"
    deps = make_deps(tmp_path, monkeypatch)
    deps.engine_for = lambda name: engines[name]
    meeting_id = add_meeting(deps)
    with client_with_worker(deps) as client:
        client.put(f"/meetings/{meeting_id}/note", json={"body_markdown": "NOTE-POINT one"})
        response = client.post(f"/meetings/{meeting_id}/summaries", json={"engine": "claude_api"})
        assert response.status_code == 202
        job = response.json()
        assert (job["step"], job["state"], job["engine"]) == ("summarize", "queued", "claude_api")
        wait_for_status(client, meeting_id, "done")
        versions = client.get(f"/meetings/{meeting_id}/summaries").json()
        assert [v["engine"] for v in versions] == ["claude_api", "fake"]
        assert client.get(f"/meetings/{meeting_id}/summary").json()["body_markdown"] == "second"
        # The meeting keeps its own engine; the override was for that job only.
        assert client.get(f"/meetings/{meeting_id}").json()["meeting"]["engine"] == "ollama"
    assert "NOTE-POINT one" in engines["claude_api"].users[-1]


def test_redo_without_body_uses_the_meeting_engine(deps):
    meeting_id = add_meeting(deps)
    with client_for(deps) as client:
        job = client.post(f"/meetings/{meeting_id}/summaries").json()
        assert job["engine"] is None
        assert client.get(f"/meetings/{meeting_id}").json()["meeting"]["status"] == "queued"


def test_redo_is_refused_while_queued_or_without_a_transcript(deps):
    processed = add_meeting(deps)
    unprocessed = add_meeting(deps, processed=False)
    with client_for(deps) as client:
        assert client.post(f"/meetings/{unprocessed}/summaries").status_code == 409
        assert client.post(f"/meetings/{processed}/summaries").status_code == 202
        assert client.post(f"/meetings/{processed}/summaries").status_code == 409
        assert client.post(f"/meetings/{processed}/summaries", json={"engine": "gpt"}).status_code == 422


# Transcript and speakers


def test_rename_speaker_changes_the_transcript_and_can_be_reset(deps):
    meeting_id = add_meeting(deps)
    with client_for(deps) as client:
        response = client.put(f"/meetings/{meeting_id}/speakers/me", json={"display_name": " Host "})
        assert response.json() == ME | {"display_name": "Host"}
        body = client.get(f"/meetings/{meeting_id}/transcript").json()
        assert body["segments"][0]["speaker"] == "Host"
        assert body["text"].splitlines()[0] == f"[00:00:00] Host: {SECRET_SPEECH}"
        assert (ME | {"display_name": "Host"}) in body["speakers"]
        client.put(f"/meetings/{meeting_id}/speakers/me", json={"display_name": None})
        assert client.get(f"/meetings/{meeting_id}/transcript").json()["segments"][0]["speaker"] == "me"
        assert client.get(f"/meetings/{meeting_id}/speakers").json()[0]["display_name"] is None


def test_rename_speaker_validates_and_answers_404(deps):
    meeting_id = add_meeting(deps)
    with client_for(deps) as client:
        def rename(path, body):
            return client.put(path, json=body).status_code

        assert rename(f"/meetings/{meeting_id}/speakers/S9", {"display_name": "x"}) == 404
        assert rename("/meetings/99/speakers/me", {"display_name": "x"}) == 404
        assert rename(f"/meetings/{meeting_id}/speakers/me", {"display_name": ""}) == 422
        assert rename(f"/meetings/{meeting_id}/speakers/me", {}) == 422
        assert client.get("/meetings/99/speakers").status_code == 404


def test_someone_can_be_added_to_a_meeting_and_removed_again(deps):
    meeting_id = add_meeting(deps)
    with client_for(deps) as client:
        response = client.post(f"/meetings/{meeting_id}/speakers", json={"name": " Kari "})
        assert response.status_code == 201
        added = response.json()[1]
        assert (added["display_name"], added["added"], added["is_me"]) == ("Kari", True, False)
        assert client.get(f"/meetings/{meeting_id}").json()["speakers"] == response.json()
        assert client.post(f"/meetings/{meeting_id}/speakers", json={"name": "kari"}).status_code == 409
        assert client.post(f"/meetings/{meeting_id}/speakers", json={"name": ""}).status_code == 422
        assert client.post("/meetings/99/speakers", json={"name": "Kari"}).status_code == 404
        # Named as the user's own speaker, the two become one.
        merged = client.put(f"/meetings/{meeting_id}/speakers/{added['label']}", json={"display_name": "me"})
        assert merged.json() == ME
        again = client.post(f"/meetings/{meeting_id}/speakers", json={"name": "Ola"}).json()[1]
        left = client.delete(f"/meetings/{meeting_id}/speakers/{again['label']}").json()
        assert [s["label"] for s in left] == ["me"]


def test_remove_speaker_answers_404_and_409(deps):
    meeting_id = add_meeting(deps)
    with client_for(deps) as client:
        assert client.delete(f"/meetings/{meeting_id}/speakers/S9").status_code == 404
        assert client.delete("/meetings/99/speakers/me").status_code == 404
        response = client.delete(f"/meetings/{meeting_id}/speakers/me")
        assert response.status_code == 409
        assert response.json()["detail"] == "that speaker cannot be removed"
        assert [s["label"] for s in client.get(f"/meetings/{meeting_id}/speakers").json()][0] == "me"


# Live state


def test_state_snapshot_shows_recording_jobs_and_a_changing_revision(deps):
    with client_for(deps) as client:
        idle = client.get("/events/state").json()
        assert idle["recording"]["active"] is False and idle["jobs"] == [] and idle["worker"] is False

        started = client.post("/recording/start").json()
        during = client.get("/events/state").json()
        assert during["recording"]["meeting_id"] == started["meeting_id"]
        assert during["recording"]["state"] == "recording" and "paused" not in during["recording"]
        assert during["revision"] > idle["revision"]

        client.post("/recording/pause")
        assert client.get("/events/state").json()["recording"]["state"] == "paused"
        client.post("/recording/stop")
        after = client.get("/events/state").json()
        assert [j["meeting_id"] for j in after["jobs"]] == [started["meeting_id"]]
        assert after["jobs"][0]["state"] == "queued" and after["jobs"][0]["step"] == "transcribe"
        assert after["revision"] > during["revision"]


def test_revision_ignores_progress_and_notes_but_counts_tags(deps):
    meeting_id = add_meeting(deps, processed=False)
    with client_for(deps) as client:
        revision = client.get("/events/state").json()["revision"]
        conn = deps.connect()
        store.update_job(conn, store.latest_job(conn, meeting_id).id, progress=0.5)
        conn.close()
        client.put(f"/meetings/{meeting_id}/note", json={"body_markdown": "x"})
        assert client.get("/events/state").json()["revision"] == revision
        assert client.get("/events/state").json()["jobs"][0]["progress"] == pytest.approx(0.5)
        make_tag(client)
        assert client.get("/events/state").json()["revision"] == revision + 1


@pytest.mark.parametrize(
    "step, known",
    [("transcribe", True), ("label", True), ("merge", False), ("summarize", False), ("cleanup", True)],
)
def test_a_job_says_whether_its_step_has_measurable_progress(deps, step, known):
    meeting_id = add_meeting(deps, processed=False)
    conn = deps.connect()
    store.update_job(conn, store.latest_job(conn, meeting_id).id, state="running", step=step, progress=0.3)
    conn.close()
    with client_for(deps) as client:
        [job] = client.get("/events/state").json()["jobs"]
    assert job["progress_known"] is known
    assert job["progress"] == pytest.approx(0.3)


def level_events(response):
    for line in response.iter_lines():
        if line.startswith("data: "):
            yield json.loads(line.removeprefix("data: "))


def test_levels_stream_is_empty_without_a_recording(deps):
    with client_for(deps) as client, client.stream("GET", "/recording/levels") as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        assert list(level_events(response)) == []


def test_levels_stream_numbers_while_recording_and_ends_when_it_stops(deps):
    with client_for(deps) as client:
        client.post("/recording/start")
        with client.stream("GET", "/recording/levels") as response:
            events = level_events(response)
            first = next(events)
            assert set(first) == {"mic", "system"}
            for source in first.values():
                assert set(source) == {"level", "signal"}
                assert 0.0 <= source["level"] <= 1.0 and source["signal"] is True
            next(events)
            stopper = threading.Timer(0.05, lambda: client.post("/recording/stop"))
            stopper.start()
            rest = list(events)
            stopper.join()
        assert len(rest) < 50


def test_recording_stop_returns_the_full_meeting(deps):
    with client_for(deps) as client:
        client.post("/recording/start", json={"title": "Daily", "engine": "claude_api"})
        stopped = client.post("/recording/stop").json()
    assert stopped["meeting"]["title"] == "Daily" and stopped["meeting"]["engine"] == "claude_api"
    assert stopped["meeting"]["tags"] == [] and stopped["job"]["step_index"] == 0


# Errors never echo text


def test_validation_errors_do_not_echo_the_input(deps):
    meeting_id = add_meeting(deps, processed=False)
    secret = "NOTE-TEXT " * 10
    with client_for(deps) as client:
        too_long = client.put(f"/meetings/{meeting_id}/note", json={"body_markdown": secret * 20_000})
        assert too_long.status_code == 422
        assert "NOTE-TEXT" not in too_long.text
        wrong_type = client.put(f"/meetings/{meeting_id}/note", json={"body_markdown": [secret]})
        assert wrong_type.status_code == 422 and "NOTE-TEXT" not in wrong_type.text
        broken = client.put(
            f"/meetings/{meeting_id}/note", content=b'{"body_markdown": "NOTE-TEXT', headers={
                "Content-Type": "application/json"}
        )
        assert broken.status_code == 422 and "NOTE-TEXT" not in broken.text
        issue = wrong_type.json()["detail"][0]
        assert set(issue) == {"loc", "msg", "type"}


def test_cors_allows_patch_and_delete_for_an_allowed_origin(deps):
    origin = "http://localhost:5173"
    with client_for(deps, allowed_origins=[origin]) as client:
        for method in ("PATCH", "DELETE"):
            preflight = TestClient(client.app).options(
                "/tags/1", headers={"Origin": origin, "Access-Control-Request-Method": method}
            )
            assert preflight.status_code == 200
            assert method in preflight.headers["access-control-allow-methods"]


def test_dates_are_utc_with_z(deps):
    meeting_id = add_meeting(deps)
    with client_for(deps) as client:
        summary = client.get(f"/meetings/{meeting_id}/summary").json()
    created = datetime.fromisoformat(summary["created_at"])
    assert summary["created_at"].endswith("Z") and created.tzinfo is not None
    assert created.astimezone(UTC).year >= 2026


def plant_settings(deps, **values):
    (deps.data_dir / "settings.json").write_text(json.dumps(values), encoding="utf-8")


def test_bad_values_in_settings_json_never_break_the_api(tmp_path, monkeypatch, caplog):
    deps = make_deps(tmp_path, monkeypatch, settings=None)
    plant_settings(
        deps, default_engine="Claude ", default_space="Mitt Arbeid", audio_retention_hours="soon",
        ollama_num_ctx=True, ollama_model=7,
    )
    deps = make_deps(tmp_path, monkeypatch)
    assert deps.settings.default_engine == "claude_api" and deps.settings.default_space == "personal"
    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert "invalid default_space" in logged and "Arbeid" not in logged
    with client_for(deps) as client:
        assert client.get("/settings").status_code == 200
        assert client.patch("/settings", json={"ollama_model": "x"}).status_code == 200
        meeting_id = client.post("/recording/start").json()["meeting_id"]
        client.post("/recording/stop")
        assert client.get(f"/meetings/{meeting_id}").json()["meeting"]["engine"] == "claude_api"
        assert client.get("/meetings").status_code == 200
    saved = json.loads((deps.data_dir / "settings.json").read_text(encoding="utf-8"))
    assert saved["default_engine"] == "claude_api"


def test_a_job_with_an_unknown_step_does_not_break_the_api(deps):
    meeting_id = add_meeting(deps, processed=False)
    conn = deps.connect()
    store.update_job(conn, store.latest_job(conn, meeting_id).id, step="translate", state="failed")
    conn.close()
    with client_for(deps) as client:
        [item] = client.get("/meetings").json()
        assert item["job"]["step"] == "translate" and item["job"]["step_index"] is None
        assert client.get(f"/meetings/{meeting_id}").status_code == 200
        assert client.get("/events/state").status_code == 200


def test_has_audio_follows_the_files_and_audio_dir_is_not_shown(deps):
    meeting_id = add_meeting(deps, processed=False)
    with client_for(deps) as client:
        item = client.get("/meetings").json()[0]
        assert item["has_audio"] is True and "audio_dir" not in item
        (deps.audio_dir_for(meeting_id) / "mic.wav").unlink()
        assert client.get("/meetings").json()[0]["has_audio"] is False
        assert "audio_dir" not in client.get(f"/meetings/{meeting_id}").json()["meeting"]


def test_redo_answers_409_with_a_reason_after_a_failed_job(tmp_path, monkeypatch):
    deps = make_deps(tmp_path, monkeypatch, engine=FakeEngine(error=RuntimeError("down")))
    meeting_id = add_meeting(deps)
    with client_for(deps) as client:
        response = client.post(f"/meetings/{meeting_id}/summaries")
        assert response.status_code == 409 and "retry it first" in response.json()["detail"]


def test_redo_is_accepted_again_after_a_failed_redo(tmp_path, monkeypatch):
    engine = FakeEngine()
    deps = make_deps(tmp_path, monkeypatch, engine=engine)
    meeting_id = add_meeting(deps)
    with client_with_worker(deps) as client:
        engine.error = RuntimeError("down")
        client.post(f"/meetings/{meeting_id}/summaries")
        deadline = time.monotonic() + 10
        while client.get(f"/meetings/{meeting_id}").json()["meeting"]["job"]["state"] != "failed":
            assert time.monotonic() < deadline
            time.sleep(0.05)
        engine.error = None
        response = client.post(f"/meetings/{meeting_id}/summaries", json={"engine": "ollama"})
        assert response.status_code == 202 and response.json()["kind"] == "redo"


def test_a_failed_redo_shows_on_the_meetings_job_and_the_meeting_stays_done(tmp_path, monkeypatch):
    engine = FakeEngine()
    deps = make_deps(tmp_path, monkeypatch, engine=engine)
    meeting_id = add_meeting(deps)
    with client_with_worker(deps) as client:
        engine.error = RuntimeError("down")
        client.post(f"/meetings/{meeting_id}/summaries")
        deadline = time.monotonic() + 10
        # The worker writes the job's failure and the meeting's status one after the other.
        while True:
            meeting = client.get(f"/meetings/{meeting_id}").json()["meeting"]
            if meeting["job"]["state"] == "failed" and meeting["status"] != "processing":
                break
            assert time.monotonic() < deadline
            time.sleep(0.05)
        assert meeting["status"] == "done"
        assert meeting["job"]["kind"] == "redo" and meeting["job"]["error"] == "RuntimeError"
        assert client.get(f"/meetings/{meeting_id}/summary").json()["body_markdown"] == SECRET_SUMMARY


def test_a_waiting_transcription_is_stopped_and_queued_again(deps):
    conn = deps.connect()
    try:
        meeting, _ = queue_wav_meeting(deps, conn)
    finally:
        conn.close()
    with client_for(deps) as client:
        job = client.get(f"/meetings/{meeting.id}").json()["meeting"]["job"]
        assert (job["can_stop"], job["stopped"]) == (True, False)
        stopped = client.post(f"/meetings/{meeting.id}/stop-transcription").json()
        assert (stopped["state"], stopped["stopped"], stopped["can_stop"]) == ("failed", True, False)
        assert client.post(f"/meetings/{meeting.id}/stop-transcription").status_code == 409
        assert client.get(f"/meetings/{meeting.id}").json()["meeting"]["has_audio"] is True
        again = client.post(f"/meetings/{meeting.id}/retry").json()
        assert (again["state"], again["stopped"], again["can_stop"]) == ("queued", False, True)
        assert client.post("/meetings/99/stop-transcription").status_code == 404

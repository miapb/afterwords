import json

import pytest

from fakes import make_deps
from meetingnotes import store
from meetingnotes.app import AudioUnavailableError
from meetingnotes.config import Settings
from meetingnotes.core.prompts import DEFAULT_SUMMARY_TEMPLATE
from meetingnotes.engines import status as engine_status
from test_api import client_for


def saved_settings(deps) -> dict:
    return json.loads((deps.data_dir / "settings.json").read_text(encoding="utf-8"))


def test_get_settings_shows_only_the_editable_ones(deps):
    with client_for(deps) as client:
        body = client.get("/settings").json()
    assert body["default_engine"] == "claude_api" and body["default_space"] == "personal"
    assert "ollama_num_ctx" not in body
    assert body["label_speakers_default"] is False and body["speaker_labels_max_minutes"] == 180


def test_patch_settings_saves_and_applies_at_once(deps):
    with client_for(deps) as client:
        response = client.patch(
            "/settings",
            json={"default_space": "work", "default_engine": "ollama", "audio_retention_hours": 2,
                  "ollama_model": " llama3.1:8b ", "mic_device": "Headset Microphone"},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["default_space"] == "work" and body["ollama_model"] == "llama3.1:8b"
        assert deps.settings.default_engine == "ollama" and deps.settings.mic_device == "Headset Microphone"
        # A new recording takes the new defaults.
        meeting_id = client.post("/recording/start").json()["meeting_id"]
        client.post("/recording/stop")
        meeting = client.get(f"/meetings/{meeting_id}").json()["meeting"]
        assert (meeting["space"], meeting["engine"]) == ("work", "ollama")
    saved = saved_settings(deps)
    assert saved["audio_retention_hours"] == 2
    # Settings the API does not edit are kept as they were.
    assert saved["ollama_num_ctx"] == Settings().ollama_num_ctx


@pytest.mark.parametrize(
    "body",
    [
        {"ollama_num_ctx": 4096},
        {"speaker_labels_max_minutes": 0},
        {"label_speakers_default": "maybe"},
        {"nonsense": 1},
        {"default_engine": "gpt"},
        {"default_engine": None},
        {"audio_retention_hours": -1},
        {"audio_retention_hours": 48},
        {"default_language": "Norsk"},
        {"openvino_device": "GPU; rm"},
        {"openvino_model": ""},
        {"ollama_url": "http://192.168.1.5:11434"},
        {"ollama_url": "ftp://127.0.0.1"},
        {"mic_device": "x" * 301},
        {"default_space": "Not a key"},
    ],
)
def test_patch_settings_rejects_invalid_and_non_editable_values(deps, body):
    with client_for(deps) as client:
        assert client.patch("/settings", json=body).status_code == 422
    assert not (deps.data_dir / "settings.json").exists()


def test_patch_settings_reports_a_save_failure_without_the_path(deps, monkeypatch):
    def refuse(self, directory=None):
        raise PermissionError(f"{directory} is read-only")

    monkeypatch.setattr(Settings, "save", refuse)
    with client_for(deps) as client:
        response = client.patch("/settings", json={"default_space": "work"})
    assert response.status_code == 503 and str(deps.data_dir) not in response.text
    assert deps.settings.default_space == "personal"


def test_devices_lists_mic_and_system(deps):
    with client_for(deps) as client:
        body = client.get("/settings/devices").json()
    assert body == {
        "available": True, "reason": None, "mic": ["Headset Microphone"], "system": ["Headset Earphone"],
        "mic_device": "", "system_device": "",
    }


def test_devices_is_empty_with_a_reason_without_audio_support(tmp_path, monkeypatch):
    deps = make_deps(tmp_path, monkeypatch)

    def missing():
        raise AudioUnavailableError("audio support is not installed: run `uv sync --extra audio`")

    deps.list_devices = missing
    with client_for(deps) as client:
        body = client.get("/settings/devices").json()
    assert body["available"] is False and "uv sync --extra audio" in body["reason"]
    assert body["mic"] == [] and body["system"] == []


def test_devices_survives_a_device_error(tmp_path, monkeypatch):
    deps = make_deps(tmp_path, monkeypatch)

    def broken():
        raise OSError("C:/secret/path failed")

    deps.list_devices = broken
    with client_for(deps) as client:
        body = client.get("/settings/devices").json()
    assert body["available"] is False and "secret" not in body["reason"]


def test_words_get_and_replace(deps):
    with client_for(deps) as client:
        assert client.get("/words").json() == {"words": []}
        body = client.put("/words", json={"words": ["  Acme Rail ", "KPI", "KPI"]}).json()
        assert body == {"words": ["Acme Rail", "KPI"]}
        assert client.put("/words", json={"words": []}).json() == {"words": []}
        assert client.put("/words", json={"words": [""]}).status_code == 422
        assert client.put("/words", json={"words": ["x" * 101]}).status_code == 422
        assert client.put("/words", json={}).status_code == 422


def test_templates_list_update_and_reset(deps):
    with client_for(deps) as client:
        templates = client.get("/templates").json()
        assert [t["kind"] for t in templates] == [
            "summary", "code_insights", "combine", "ask", "resolve", *["summary"] * 5
        ]
        summary = templates[0]
        assert summary["is_default"] and summary["has_default"]
        assert summary["prompt"] == DEFAULT_SUMMARY_TEMPLATE

        changed = client.patch(f"/templates/{summary['id']}", json={"prompt": "Kort, takk."}).json()
        assert changed["prompt"] == "Kort, takk." and changed["is_default"] is False
        assert client.get(f"/templates/{summary['id']}").json()["prompt"] == "Kort, takk."
        reset = client.post(f"/templates/{summary['id']}/reset").json()
        assert reset["prompt"] == DEFAULT_SUMMARY_TEMPLATE and reset["is_default"]

        assert client.patch(f"/templates/{summary['id']}", json={"prompt": ""}).status_code == 422
        assert client.patch(f"/templates/{summary['id']}", json={"prompt": "x" * 50_001}).status_code == 422
        assert client.get("/templates/99").status_code == 404
        assert client.patch("/templates/99", json={"prompt": "x"}).status_code == 404
        assert client.post("/templates/99/reset").status_code == 404


def test_reset_is_refused_for_a_template_without_a_default(deps):
    conn = deps.connect()
    conn.execute("INSERT INTO templates (name, kind, prompt) VALUES ('Mine', 'summary', 'p')")
    template_id = conn.execute("SELECT id FROM templates WHERE name = 'Mine'").fetchone()[0]
    conn.close()
    with client_for(deps) as client:
        assert client.get(f"/templates/{template_id}").json()["has_default"] is False
        assert client.post(f"/templates/{template_id}/reset").status_code == 409


def test_an_edited_template_is_used_by_the_next_summary(deps):
    conn = deps.connect()
    template_id, _ = store.get_template(conn, "summary")
    conn.close()
    with client_for(deps) as client:
        client.patch(f"/templates/{template_id}", json={"prompt": "Kort, takk."})
    conn = deps.connect()
    assert store.get_template(conn, "summary") == (template_id, "Kort, takk.")
    conn.close()


def test_engines_report_what_is_missing(deps, monkeypatch):
    monkeypatch.setattr(engine_status, "anthropic_sdk_installed", lambda: False)
    with client_for(deps) as client:
        ollama, claude, *_ = client.get("/engines").json()
    assert (ollama["name"], ollama["label"], ollama["usable"]) == ("ollama", "free", False)
    assert ollama["reason"] == "No Ollama model is chosen."
    assert (claude["name"], claude["label"], claude["usable"]) == ("claude_api", "fast", False)
    assert claude["reason"] == "The Claude API-key engine is not installed in this app."
    assert claude["hint"] == "uv sync --extra claude-api"


def test_engines_report_usable_when_ready(deps, monkeypatch):
    seen = []

    def models(url):
        seen.append(url)
        return ["llama3.1:latest"]

    monkeypatch.setattr(engine_status, "ollama_models", models)
    deps.settings.ollama_model = "llama3.1"
    with client_for(deps) as client:
        ollama, claude, *_ = client.get("/engines").json()
    assert ollama["usable"] is True and ollama["reason"] is None and ollama["model"] == "llama3.1"
    assert claude["name"] == "claude_api"
    assert seen == ["http://127.0.0.1:11434"]


def test_ollama_status_reasons(monkeypatch):
    def down(url):
        raise engine_status.OllamaUnreachable("ConnectError")

    settings = Settings(ollama_model="qwen3")
    monkeypatch.setattr(engine_status, "ollama_models", down)
    assert "not running" in engine_status.ollama_status(settings).reason
    monkeypatch.setattr(engine_status, "ollama_models", lambda url: ["llama3.1:8b"])
    status = engine_status.ollama_status(settings)
    assert status.reason == "The model qwen3 is not downloaded in Ollama yet."
    assert status.hint == "ollama pull qwen3"
    remote = Settings(ollama_model="qwen3", ollama_url="http://10.0.0.2:11434")
    assert "is not this PC" in engine_status.ollama_status(remote).reason


def test_patch_settings_keeps_edits_made_to_the_file_while_running(deps):
    with client_for(deps) as client:
        Settings(ollama_model="edited-by-hand", ollama_num_ctx=16384).save(deps.data_dir)
        assert client.patch("/settings", json={"default_space": "work"}).status_code == 200
        assert client.get("/settings").json()["ollama_model"] == "edited-by-hand"
    saved = saved_settings(deps)
    assert saved["ollama_model"] == "edited-by-hand" and saved["ollama_num_ctx"] == 16384
    assert saved["default_space"] == "work" and deps.settings.ollama_num_ctx == 16384


def test_patch_settings_refuses_a_broken_file(deps):
    (deps.data_dir / "settings.json").write_text("{broken", encoding="utf-8")
    with client_for(deps) as client:
        response = client.patch("/settings", json={"default_space": "work"})
    assert response.status_code == 503 and str(deps.data_dir) not in response.text


@pytest.mark.parametrize(
    "body",
    [
        {"openvino_model": "\\\\server\\share\\model"},
        {"openvino_model": "//server/share/model"},
    ],
)
def test_patch_settings_refuses_network_paths_for_models(deps, body):
    with client_for(deps) as client:
        response = client.patch("/settings", json=body)
    assert response.status_code == 422 and "network paths" in response.text


def test_patch_settings_accepts_local_model_folders(deps):
    with client_for(deps) as client:
        body = {"openvino_model": "C:\\models\\whisper"}
        response = client.patch("/settings", json=body)
    assert response.status_code == 200


def test_a_new_default_engine_is_followed_by_meetings_on_the_old_default(deps):
    with client_for(deps) as client:
        on_default = client.post("/meetings", json={"title": "A"}).json()["id"]
        chosen = client.post("/meetings", json={"title": "B", "engine": "ollama"}).json()["id"]
        assert client.patch("/settings", json={"default_engine": "claude_api"}).status_code == 200
        engines = {i: client.get(f"/meetings/{i}").json()["meeting"]["engine"] for i in (on_default, chosen)}
        assert engines == {on_default: "claude_api", chosen: "ollama"}


def test_meetings_on_a_local_default_do_not_follow_to_an_engine_elsewhere(deps):
    with client_for(deps) as client:
        client.patch("/settings", json={"default_engine": "ollama"})
        local = client.post("/meetings", json={"title": "A"}).json()["id"]
        client.patch("/settings", json={"default_engine": "claude_api"})
        assert client.get(f"/meetings/{local}").json()["meeting"]["engine"] == "ollama"
        client.patch("/settings", json={"default_engine": "ollama"})
        assert client.get(f"/meetings/{local}").json()["meeting"]["engine"] == "ollama"

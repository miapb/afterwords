import json
import logging
import os

import pytest

from meetingnotes import config
from meetingnotes.config import Settings


def write(tmp_path, **values):
    (tmp_path / "settings.json").write_text(json.dumps(values), encoding="utf-8")


def test_load_normalises_case_and_whitespace(tmp_path):
    write(
        tmp_path, default_engine=" Ollama ", default_space="WORK",
        default_language=" NO ", ollama_model=" qwen3 ",
    )
    s = Settings.load(tmp_path)
    assert (s.default_engine, s.default_space) == ("ollama", "work")
    assert (s.default_language, s.ollama_model) == ("no", "qwen3")


@pytest.mark.parametrize(
    "key, value",
    [
        ("default_engine", "gpt"),
        ("default_engine", 3),
        ("default_space", None),
        ("default_language", "norsk"),
        ("audio_retention_hours", -1),
        ("audio_retention_hours", "24"),
        ("audio_retention_hours", True),
        ("stop_after_silence_min", 4),
        ("stop_after_silence_min", 121),
        ("stop_after_silence_min", True),
        ("notice_calls", "no"),
        ("ask_at_meetings", "yes"),
        ("calls_left_alone", "Zoom"),
        ("calls_left_alone", ["Zoom", 3]),
        ("calls_left_alone", [" "]),
        ("ollama_timeout_s", 0),
        ("label_speakers_default", "yes"),
        ("ollama_url", 11434),
        ("backup_dir", "Backups"),
        ("backup_dir", 3),
    ],
)
def test_load_takes_the_default_for_an_invalid_value_and_logs_only_the_key(tmp_path, caplog, key, value):
    caplog.set_level(logging.WARNING)
    write(tmp_path, **{key: value, "ollama_model": "kept"})
    loaded = Settings.load(tmp_path)
    assert getattr(loaded, key) == getattr(Settings(), key)
    assert loaded.ollama_model == "kept"
    assert caplog.messages == [f"settings.json: invalid {key}, using the default"]


def test_speaker_labels_are_on_until_someone_turns_them_off(tmp_path):
    assert Settings.load(tmp_path).label_speakers_default is True
    # Every version before 0.4.0 wrote "off" into the file, whether or not anyone had chosen it.
    write(tmp_path, label_speakers_default=False, ollama_model="kept")
    loaded = Settings.load(tmp_path)
    assert (loaded.label_speakers_default, loaded.ollama_model) == (True, "kept")
    loaded.label_speakers_default = False
    loaded.save(tmp_path)
    assert Settings.load(tmp_path).label_speakers_default is False


def test_load_keeps_valid_numbers_and_ignores_unknown_keys(tmp_path):
    write(tmp_path, audio_retention_hours=48, ollama_timeout_s=30, unknown="x")
    loaded = Settings.load(tmp_path)
    assert loaded.audio_retention_hours == 48 and loaded.ollama_timeout_s == 30.0


def test_a_file_that_names_a_removed_engine_loads_without_a_warning(tmp_path, caplog):
    caplog.set_level(logging.WARNING)
    write(
        tmp_path, transcriber="faster-whisper", whisper_model="small", whisper_batch_size=1,
        speaker_backend="pyannote", speaker_model="pyannote/speaker-diarization-community-1",
        ollama_model="kept",
    )
    loaded = Settings.load(tmp_path)
    assert loaded == Settings(ollama_model="kept", setup_done=True) and caplog.messages == []
    loaded.save(tmp_path)
    saved = json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))
    assert not {"transcriber", "speaker_backend"} & set(saved)


def test_load_refuses_a_file_that_is_not_an_object(tmp_path):
    (tmp_path / "settings.json").write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError):
        Settings.load(tmp_path)


def test_save_retries_a_briefly_locked_file_and_leaves_no_temp_file(tmp_path, monkeypatch):
    real = os.replace
    calls = []

    def flaky(source, target):
        calls.append(1)
        if len(calls) < 3:
            raise PermissionError("in use")
        real(source, target)

    monkeypatch.setattr(config.os, "replace", flaky)
    monkeypatch.setattr(config, "REPLACE_WAIT_S", 0)
    Settings(ollama_model="m").save(tmp_path)
    assert len(calls) == 3 and Settings.load(tmp_path).ollama_model == "m"
    assert [p.name for p in tmp_path.iterdir()] == ["settings.json"]


def test_save_gives_up_after_a_few_tries_and_cleans_up(tmp_path, monkeypatch):
    def locked(source, target):
        raise PermissionError("in use")

    monkeypatch.setattr(config.os, "replace", locked)
    monkeypatch.setattr(config, "REPLACE_WAIT_S", 0)
    with pytest.raises(PermissionError):
        Settings().save(tmp_path)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("value", ["relative/folder", "\\\\server\\share", "//server/share", 3])
def test_export_folders_must_be_local_and_absolute(tmp_path, value):
    write(tmp_path, export_dir=value, logseq_graph_dir=value)
    s = Settings.load(tmp_path)
    assert (s.export_dir, s.logseq_graph_dir) == ("", "")


def test_export_folders_are_kept_trimmed(tmp_path):
    folder = str(tmp_path / "Exports")
    write(tmp_path, export_dir=f" {folder} ", logseq_graph_dir="")
    s = Settings.load(tmp_path)
    assert (s.export_dir, s.logseq_graph_dir) == (folder, "")


def test_a_settings_file_with_the_code_tab_still_loads_and_drops_it(tmp_path):
    write(tmp_path, code_tab=True, default_language="no", backup_every_days=1)
    settings = Settings.load(tmp_path)
    assert (settings.default_language, settings.backup_every_days) == ("no", 1)
    settings.save(tmp_path)
    assert "code_tab" not in json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    ("saved", "used"),
    [("NPU", "GPU"), (" npu ", "GPU"), ("NPU.0", "GPU"), ("CPU", "CPU"), ("GPU.1", "GPU.1")],
)
def test_the_npu_chosen_in_an_earlier_version_becomes_the_graphics(tmp_path, saved, used):
    write(tmp_path, openvino_device=saved)
    assert Settings.load(tmp_path).openvino_device == used

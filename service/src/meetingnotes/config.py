"""Settings. Nothing here may assume one machine or one account: every path and model is a setting."""
import json
import logging
import os
import re
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

from platformdirs import user_data_dir

from meetingnotes.models import ENGINE_NAMES

log = logging.getLogger(__name__)

APP_NAME = "MeetingNotes"
ENV_DATA_DIR = "MEETINGNOTES_DATA_DIR"
# Set for the worker once this processor refused an instruction of the speech model.
ENV_PLAIN_CPU = "MEETINGNOTES_PLAIN_CPU"
# Where speech becomes text: here, or at a service (online_speech.py).
TRANSCRIPTION = ("this_pc", "soniox")
LOGSEQ_CONTENTS = ("executive", "summary", "all")
# The choices for backup_every_days: off, daily, weekly.
BACKUP_EVERY_DAYS = (0, 1, 7)
# Bounds of the retention settings, in days.
RETENTION_MIN_DAYS = 7
RETENTION_MAX_DAYS = 3650
# Bounds of stop_after_silence_min when it is on (0 is off).
SILENCE_STOP_MIN = 5
SILENCE_STOP_MAX = 120
# Programs in calls_left_alone, and the length of a name there.
CALLS_LEFT_ALONE_MAX = 100
PROGRAM_NAME_MAX = 60
REPLACE_TRIES = 5
REPLACE_WAIT_S = 0.05


def data_dir() -> Path:
    path = Path(os.environ.get(ENV_DATA_DIR) or user_data_dir(APP_NAME, appauthor=False))
    path.mkdir(parents=True, exist_ok=True)
    return path


@dataclass
class Settings:
    default_space: str = "personal"
    default_engine: str = "claude_api"
    label_speakers_default: bool = True
    # A file saved while labels were off from the start does not have this.
    labels_from_start: bool = True
    # Longer audio is not labelled (the meeting is still processed), to bound the CPU time.
    speaker_labels_max_minutes: int = 180
    audio_retention_hours: int = 24
    # Stops a recording when the computer audio of a call has been silent this long; 0 is off.
    # The others in a call are often quiet for a minute or two, so shorter limits are refused.
    stop_after_silence_min: int = 0
    # The line on the recording page that asks to tell the others about the recording.
    remind_to_tell_others: bool = True
    # Look at which program uses the microphone, to notice a call (calls.py).
    notice_calls: bool = True
    # Programs that are never taken for a call, by the names the app shows.
    calls_left_alone: list[str] = field(default_factory=list)
    # A calendar is connected; its link is in the credential store (calendar_link.py).
    calendar_connected: bool = False
    # Ask to record when a meeting in the calendar starts without a call (meeting_question.py).
    ask_at_meetings: bool = False
    # Archive or delete meetings older than this many days; None is off (the default). Delete must
    # be more days than archive when both are set.
    archive_after_days: int | None = None
    delete_after_days: int | None = None
    # Meeting language when no speech is found to detect it from.
    default_language: str = "en"

    # "this_pc", or the service that the person has agreed to send the sound of all meetings to.
    transcription: str = "this_pc"
    # Transcribe a recording while it runs, as far as this PC keeps up.
    live_transcript: bool = True
    # Hugging Face repo id or a local folder with an OpenVINO Whisper model.
    openvino_model: str = "OpenVINO/whisper-large-v3-turbo-int8-ov"
    # Commit of a Hugging Face model; empty takes the latest. Change it together with openvino_model.
    openvino_model_revision: str = "b568445dd5dc8c695bde596f8acbb4694fd6ba64"
    # OpenVINO device name; CPU is used when the model cannot be loaded on it.
    openvino_device: str = "GPU"

    ollama_url: str = "http://127.0.0.1:11434"
    ollama_model: str = ""
    ollama_num_ctx: int = 8192
    ollama_timeout_s: float = 900.0
    # Claude with the person's own API key (the claude_api engine); the key is in the credential store.
    claude_api_model: str = "claude-sonnet-5-6"
    # The newer model the person was offered and said no to; it is not offered again.
    claude_api_declined_model: str = ""
    claude_api_timeout_s: float = 600.0
    # Any OpenAI-compatible service (the openai engine), e.g. https://api.example.com/v1 or a local
    # server such as http://127.0.0.1:1234/v1. The key, if it needs one, is in the credential store.
    openai_base_url: str = ""
    openai_model: str = ""
    # Shown instead of the host name; empty shows the host.
    openai_name: str = ""
    # The model's context window, which the service does not report.
    openai_context_tokens: int = 32768
    openai_timeout_s: float = 600.0
    # The first-run setup was finished (an engine was chosen).
    setup_done: bool = False

    mic_device: str = ""
    system_device: str = ""

    # Empty is an "AfterWords" folder in the user's Documents, found when exporting.
    export_dir: str = ""
    # A Logseq graph folder; empty turns the Logseq export off.
    logseq_graph_dir: str = ""
    # An Obsidian vault folder; empty turns that export off.
    obsidian_vault_dir: str = ""
    # Logseq's local API server, for database graphs. Only an address on this PC is used.
    logseq_api_url: str = "http://127.0.0.1:12315"
    # The database graph the person chose; an export writes only while this graph is open in Logseq.
    logseq_db_graph: str = ""
    # What a Logseq export holds: the summary's first section, the whole summary, or every part.
    logseq_content: str = "summary"
    # Where "Back up now" writes; a network share is allowed here, unlike the export folders.
    backup_dir: str = ""
    # Days between scheduled full backups to backup_dir: 7 (weekly, the default), 1 (daily) or 0 (off).
    backup_every_days: int = 7

    @classmethod
    def load(cls, directory: Path | None = None) -> "Settings":
        """Read settings.json. A field with an invalid value takes its default; a broken file raises."""
        path = (directory or data_dir()) / "settings.json"
        if not path.exists():
            return cls()
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("settings.json must hold a JSON object")
        defaults = cls()
        values = {}
        for f in fields(cls):
            if f.name not in raw:
                continue
            value = _clean(f.name, raw[f.name], getattr(defaults, f.name))
            if value is _INVALID:
                # The key only: a value can be a path or a device name.
                log.warning("settings.json: invalid %s, using the default", f.name)
                continue
            values[f.name] = value
        archive, delete = values.get("archive_after_days"), values.get("delete_after_days")
        if delete is not None and archive is not None and delete <= archive:
            # Off rather than a guess: deleting is the one that cannot be undone.
            log.warning("settings.json: delete_after_days is not more than archive_after_days, delete is off")
            values["delete_after_days"] = None
        if "setup_done" not in raw:
            # A file saved before the first-run setup existed: this install was set up already.
            values["setup_done"] = True
        if "labels_from_start" not in raw:
            # Every save wrote the whole file, so "off" there says nothing about what the person chose.
            values.pop("label_speakers_default", None)
        return cls(**values)

    def save(self, directory: Path | None = None) -> None:
        path = (directory or data_dir()) / "settings.json"
        # Replace in one step: the worker process may read the file at any moment.
        scratch = path.with_name(path.name + ".tmp")
        try:
            scratch.write_bytes(json.dumps(asdict(self), indent=2).encode("utf-8"))
            replace_file(scratch, path)
        finally:
            scratch.unlink(missing_ok=True)


def replace_file(source: Path, target: Path) -> None:
    # On Windows a reader (antivirus, the worker) holding the file open makes os.replace fail briefly.
    for attempt in range(REPLACE_TRIES):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if attempt == REPLACE_TRIES - 1:
                raise
            time.sleep(REPLACE_WAIT_S)


_INVALID = object()
_LANGUAGE = re.compile(r"^[a-z]{2,3}$")


def _choice(options: tuple[str, ...]) -> Callable[[Any], Any]:
    def check(value: Any) -> Any:
        if not isinstance(value, str):
            return _INVALID
        value = value.strip().lower()
        return value if value in options else _INVALID

    return check


def _one_of(options: tuple[int, ...]) -> Callable[[Any], Any]:
    def check(value: Any) -> Any:
        if isinstance(value, bool) or not isinstance(value, int) or value not in options:
            return _INVALID
        return value

    return check


def _language(value: Any) -> Any:
    if not isinstance(value, str):
        return _INVALID
    value = value.strip().lower()
    return value if _LANGUAGE.match(value) else _INVALID


def _int_at_least(minimum: int) -> Callable[[Any], Any]:
    def check(value: Any) -> Any:
        # bool is an int in Python; true in a number field is a mistake.
        if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
            return _INVALID
        return value

    return check


def _days_or_off(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        return _INVALID
    return value if RETENTION_MIN_DAYS <= value <= RETENTION_MAX_DAYS else _INVALID


def _silence_minutes(value: Any) -> Any:
    if isinstance(value, bool) or not isinstance(value, int):
        return _INVALID
    return value if value == 0 or SILENCE_STOP_MIN <= value <= SILENCE_STOP_MAX else _INVALID


def each_once(names: list[str]) -> list[str]:
    """Without those that differ only in case from one before them."""
    found: dict[str, str] = {}
    for name in names:
        found.setdefault(name.casefold(), name)
    return list(found.values())


def _program_names(value: Any) -> Any:
    if not isinstance(value, list) or len(value) > CALLS_LEFT_ALONE_MAX:
        return _INVALID
    if not all(isinstance(name, str) and 0 < len(name.strip()) <= PROGRAM_NAME_MAX for name in value):
        return _INVALID
    return each_once([name.strip() for name in value])


def _positive_number(value: Any) -> Any:
    if isinstance(value, bool) or not isinstance(value, int | float) or value <= 0:
        return _INVALID
    return float(value)


def is_local_folder(value: str) -> bool:
    """An absolute folder path on this PC; a network share would send the files off it."""
    return not value.startswith(("\\\\", "//")) and Path(value).is_absolute()


def _folder(value: Any) -> Any:
    if not isinstance(value, str):
        return _INVALID
    value = value.strip()
    return value if not value or is_local_folder(value) else _INVALID


def _any_folder(value: Any) -> Any:
    if not isinstance(value, str):
        return _INVALID
    value = value.strip()
    return value if not value or Path(value).is_absolute() else _INVALID


_SPACE_KEY = re.compile(r"[a-z0-9-]{1,40}")


def _space_key(value: Any) -> Any:
    # Whether the space exists is the database's to say; a missing one falls back to the first space.
    if not isinstance(value, str):
        return _INVALID
    value = value.strip().lower()
    return value if _SPACE_KEY.fullmatch(value) else _INVALID


def _base_url(value: Any) -> Any:
    if not isinstance(value, str):
        return _INVALID
    if not value.strip():
        return ""
    from meetingnotes.engines.openai_compat import check_base_url

    try:
        return check_base_url(value).url
    except ValueError:
        return _INVALID


def is_npu(device: str) -> bool:
    return device.strip().upper().split(".")[0] == "NPU"


def _speech_device(value: Any) -> Any:
    """The NPU was a choice up to 0.5. Who chose it gets the graphics, or the processor where that fails."""
    if not isinstance(value, str):
        return _INVALID
    return Settings.openvino_device if is_npu(value) else value.strip()


_CHECKS: dict[str, Callable[[Any], Any]] = {
    "default_space": _space_key,
    "default_engine": _choice(ENGINE_NAMES),
    "default_language": _language,
    "transcription": _choice(TRANSCRIPTION),
    "audio_retention_hours": _int_at_least(0),
    "stop_after_silence_min": _silence_minutes,
    "calls_left_alone": _program_names,
    "archive_after_days": _days_or_off,
    "delete_after_days": _days_or_off,
    "speaker_labels_max_minutes": _int_at_least(1),
    "ollama_num_ctx": _int_at_least(1),
    "ollama_timeout_s": _positive_number,
    "claude_api_timeout_s": _positive_number,
    "openai_timeout_s": _positive_number,
    "openai_context_tokens": _int_at_least(4096),
    "openai_base_url": _base_url,
    "export_dir": _folder,
    "logseq_graph_dir": _folder,
    "obsidian_vault_dir": _folder,
    "logseq_content": _choice(LOGSEQ_CONTENTS),
    "backup_dir": _any_folder,
    "backup_every_days": _one_of(BACKUP_EVERY_DAYS),
    "openvino_device": _speech_device,
}


def _clean(name: str, value: Any, default: Any) -> Any:
    check = _CHECKS.get(name)
    if check is not None:
        return check(value)
    if isinstance(default, bool):
        return value if isinstance(value, bool) else _INVALID
    if isinstance(default, str):
        return value.strip() if isinstance(value, str) else _INVALID
    return value

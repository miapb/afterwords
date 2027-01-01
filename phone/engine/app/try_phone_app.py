"""What `test_phone_app.py` runs, one part for each process."""

import json
import math
import struct
import sys
import threading
import time
import traceback
import wave
from pathlib import Path
from typing import Any

import phone_app
import phone_speech

from meetingnotes import silero  # noqa: F401  (its model file is needed)

SUMMARY = """## Summary
The group talked about the release.

## Decisions
- The release ships in March.

## Action items
- [ ] Write the release notes (owner: Emma, due: not stated)
"""
KEY = "sk-invented-000000000000"


class Native:
    """The phone, invented."""

    def __init__(self, folder: Path) -> None:
        self.folder, self.recordings = folder, folder / "recordings"
        self.recordings.mkdir(parents=True, exist_ok=True)
        self.running = ""
        self.open, self.model, self.online = True, True, True
        self.keys: dict[str, str] = {}
        self.asked: list[tuple[str, str]] = []
        self.lines: list[str] = []
        self.loaded = False
        self.count = 0

    def recordings_dir(self) -> str:
        return str(self.recordings)

    def recorder_start(self) -> str:
        self.count += 1
        self.running = str(1_798_700_000_000 + self.count)
        return self.running

    def recorder_resume(self) -> None: ...

    def write(self, name: str, seconds: int = 20) -> dict[str, Any]:
        with wave.open(str(self.recordings / f"{name}.wav"), "wb") as out:
            out.setparams((1, 2, 16_000, 0, "NONE", ""))
            # The hum of a voice, so that something is heard.
            out.writeframes(
                b"".join(
                    struct.pack("<h", int(8000 * math.sin(i * 0.05) * (1 + math.sin(i * 0.0008)) / 2))
                    for i in range(16_000 * seconds)
                )
            )
        meta = {"id": name, "started_at": int(name), "samples": 16_000 * seconds, "end": "stopped"}
        (self.recordings / f"{name}.json").write_text(json.dumps(meta))
        return meta

    def recorder_stop(self) -> str:
        name, self.running = self.running, ""
        path = self.recordings / f"{name}.json"
        return path.read_text() if path.exists() else json.dumps(self.write(name))

    def recorder_status(self) -> str:
        on = bool(self.running)
        state = "recording" if on else "idle"
        now = {"state": state, "id": self.running or None, "duration_ms": 1000 if on else 0, "level": 0.5}
        return json.dumps({**now, "mic_silent": False})

    def recorder_list(self) -> str:
        found = [p.with_suffix(".json") for p in self.recordings.glob("*.wav") if p.stem != self.running]
        return json.dumps([json.loads(p.read_text()) for p in found])

    def recorder_forget(self, name: str) -> None:
        for path in self.recordings.glob(f"{name}.*"):
            path.unlink()

    def secret_get(self, name: str) -> str | None:
        return self.keys.get(name)

    def secret_set(self, name: str, value: str) -> None:
        self.keys[name] = value

    def secret_delete(self, name: str) -> None:
        self.keys.pop(name, None)

    def may_work(self) -> bool:
        return self.open and not self.running

    def work_begins(self) -> None: ...

    def work_ended(self) -> None: ...

    def model_is_loaded(self, loaded: bool) -> None:
        self.loaded = loaded

    def model_is_here(self) -> bool:
        return self.model

    def model_path(self) -> str:
        return "model-turbo.bin"

    def model_bytes(self) -> int:
        return 574_041_195

    def download_state(self) -> str:
        return json.dumps({"running": False, "progress": None, "error": None})

    def download_start(self) -> None:
        self.model = True

    def log(self, line: str) -> None:
        self.lines.append(line)

    def http(self, *asked: Any) -> Any:
        try:
            return self._answer(*asked)
        except ConnectionError:
            raise
        except Exception:
            traceback.print_exc()
            raise

    def _answer(self, method: str, url: str, headers: Any, body: bytes, _seconds: float) -> Any:
        if not self.online:
            raise ConnectionError("invented")
        self.asked.append((method, url))
        assert ("authorization", f"Bearer {KEY}") in [(k.lower(), v) for k, v in headers]
        if "/models" in url:
            answer = {"data": [], "has_more": False, "first_id": None, "last_id": None}
            return 200, [("content-type", "application/json")], json.dumps(answer).encode()
        asked = json.loads(body)
        text = "Release talk" if "<summary>" in json.dumps(asked["messages"]) else SUMMARY
        usage = {"input_tokens": 10, "output_tokens": 10}
        message = {"id": "m", "type": "message", "role": "assistant", "model": asked["model"], "content": []}
        events = [
            {"type": "message_start", "message": {**message, "stop_reason": None, "usage": usage}},
            {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text}},
            {"type": "content_block_stop", "index": 0},
            {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 10}},
            {"type": "message_stop"},
        ]
        lines = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)
        return 200, [("content-type", "text/event-stream")], lines.encode()


class Pipeline:
    """The speech model, invented."""

    runs = 0
    answered: list[Any] = []
    before_run: Any = None

    def __init__(self, _path: str) -> None: ...

    def get_tokenizer(self) -> Any:
        return self

    def generate(self, audio: Any, *, max_new_tokens: int | None = None, **asked: Any) -> phone_speech.Answer:
        Pipeline.runs += 1
        if Pipeline.before_run:
            Pipeline.before_run()
        Pipeline.answered.append((audio.tobytes(), max_new_tokens, str(asked)))
        if max_new_tokens == 1:
            return phone_speech.Answer("no")
        words = [phone_speech.SaidWord(1.0, 1.5, " Hei"), phone_speech.SaidWord(1.5, 2.0, " alle")]
        return phone_speech.Answer("no", [phone_speech.Chunk(1.0, 2.0, " Hei alle")], words)


def ask(method: str, path: str, body: Any = None) -> Any:
    headers = [("content-type", "application/json")] if body is not None else []
    data = json.dumps(body).encode() if body is not None else b""
    status, _, answer = phone_app.request(method, path, headers, data)
    assert status < 300, (method, path, status, answer)
    return json.loads(answer) if answer else None


def wait(what: Any, seconds: float = 30) -> Any:
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        if found := what():
            return found
        time.sleep(0.05)
    raise AssertionError("waited too long")


def begin(native: Native) -> None:
    phone_speech.WhisperPipeline = Pipeline
    phone_app.speech_probabilities = lambda audio, _path: [0.9] * -(-len(audio) // 512)
    phone_app.IDLE_S = 0.1
    phone_app.start(native, str(native.folder / "data"))


def record() -> int:
    ask("POST", "/recording/start", {})
    assert ask("GET", "/recording/status")["state"] == "recording"
    return ask("POST", "/recording/stop")["meeting"]["id"]


def text_of(meeting_id: int) -> str:
    return json.dumps(ask("GET", f"/meetings/{meeting_id}/transcript"), ensure_ascii=False)


def done(meeting_id: int) -> Any:
    detail = ask("GET", f"/meetings/{meeting_id}")
    assert detail["meeting"]["status"] != "failed", json.dumps(detail["meeting"])
    return detail if detail["meeting"]["status"] == "done" else None


def whole_way(native: Native) -> None:
    begin(native)
    ask("PUT", "/engines/claude_api/key", {"key": KEY})
    assert KEY in native.keys.values()
    ask("PATCH", "/settings", {"default_engine": "claude_api"})
    meeting = record()
    detail = wait(lambda: done(meeting))
    assert "Hei alle" in text_of(meeting)
    assert detail["meeting"]["language"] == "no" or "no" in json.dumps(detail["meeting"])
    assert "about the release" in json.dumps(detail["summary"]), detail["summary"]
    items = ask("GET", "/action-items")
    assert "release notes" in json.dumps(items)
    assert all(url.startswith("https://api.anthropic.com/") for _, url in native.asked)
    assert not list(native.recordings.iterdir())
    assert (native.folder / f"data/audio/{meeting}/mic.wav").is_file()
    wait(lambda: not native.loaded)
    log = "\n".join(native.lines)
    assert KEY not in log and "Hei" not in log and "release" not in log


def cut_off_and_goes_on(native: Native) -> None:
    """The app is left while the model runs, and opened again."""
    begin(native)

    def leave() -> None:
        # The first answer is known, then the second is cut off.
        if Pipeline.runs == 2:
            native.open = False
            raise phone_speech.SpeechError("stopped")

    Pipeline.before_run = leave
    meeting = record()
    wait(lambda: not native.open)
    wait(lambda: not native.loaded)
    runs = Pipeline.runs
    time.sleep(0.5)
    assert Pipeline.runs == runs, "it went on while the app was closed"
    Pipeline.before_run = None
    native.open = True
    phone_app.changed()
    wait(lambda: "Hei alle" in text_of(meeting))
    assert len(Pipeline.answered) == len(set(Pipeline.answered)), "what was known already was asked again"
    wait(lambda: not (native.folder / "data" / phone_app.PARTS).exists())


def left_during_the_summary(native: Native) -> None:
    """The line is cut while the summary is written, and that is no fault of the network."""
    begin(native)
    ask("PUT", "/engines/claude_api/key", {"key": KEY})
    answer = native._answer

    def leave(*_asked: Any) -> Any:
        native.open = False
        raise ConnectionError("invented")

    native._answer = leave
    meeting = record()
    wait(lambda: not native.open)
    time.sleep(0.5)
    assert ask("GET", f"/meetings/{meeting}")["meeting"]["status"] != "failed"
    native._answer, native.open = answer, True
    phone_app.changed()
    assert "release" in json.dumps(wait(lambda: done(meeting))["summary"])


def older_recordings(native: Native) -> None:
    """From the first test app, and one whose meeting was left recording when the app was ended."""
    native.write("1798600000000")
    native.write("1798700000099")
    data = native.folder / "data"
    from datetime import UTC, datetime

    from meetingnotes import store
    from meetingnotes.app import build_deps

    deps = build_deps(data)
    conn = deps.connect()
    left = store.create_meeting(conn, title="Left", space="personal", engine="claude_api")
    folder = deps.audio_dir_for(left.id)
    store.update_meeting(conn, left.id, audio_dir=str(folder))
    conn.close()
    folder.mkdir(parents=True)
    (folder / "phone.json").write_text(json.dumps({"id": "1798700000099"}))
    begin(native)
    meetings = ask("GET", "/meetings")
    assert len(meetings) == 2
    older = next(m for m in meetings if m["id"] != left.id)
    assert older["started_at"][:16] == datetime.fromtimestamp(1_798_600_000, UTC).isoformat()[:16]
    assert older["duration_ms"] == 20_000
    for meeting in meetings:
        wait(lambda meeting=meeting: "Hei alle" in text_of(meeting["id"]))
    assert not list(native.recordings.iterdir())


def moved_app(native: Native) -> None:
    """An update gives the app another folder on an iPhone."""
    from meetingnotes import store
    from meetingnotes.app import build_deps

    data = native.folder / "data"
    conn = build_deps(data).connect()
    meeting = store.create_notes_meeting(conn, title="Old", space="personal", engine="claude_api")
    store.update_meeting(conn, meeting.id, audio_dir=f"/somewhere/else/audio/{meeting.id}")
    conn.close()
    begin(native)
    conn = build_deps(data).connect()
    assert store.get_meeting(conn, meeting.id).audio_dir == str(data / "audio" / str(meeting.id))


def ends_by_itself(native: Native) -> None:
    begin(native)
    ask("POST", "/recording/start", {})
    phone_app.changed()
    assert ask("GET", "/recording/status")["active"]
    native.write(native.running)
    ended, native.running = native.running, ""
    native.recorder_stop = lambda: (native.recordings / f"{ended}.json").read_text()
    phone_app.changed()
    assert not ask("GET", "/recording/status")["active"]
    assert ask("GET", "/meetings")[0]["duration_ms"] == 20_000


def no_model(native: Native) -> None:
    """A recording waits for the speech model and is written when it has come."""
    native.model = False
    begin(native)
    meeting = record()
    time.sleep(0.5)
    assert ask("GET", f"/meetings/{meeting}")["meeting"]["status"] == "queued"
    assert not ask("GET", "/speech-model")["present"]
    ask("POST", "/speech-model/download")
    wait(lambda: "Hei alle" in text_of(meeting))


def nobody_talks(native: Native) -> None:
    """What the tests on the phones record: a beep, with no speech model and no key."""
    begin(native)
    phone_app.speech_probabilities = lambda audio, _path: [0.0] * -(-len(audio) // 512)
    meeting = record()
    wait(lambda: done(meeting))
    assert Pipeline.runs == 0 and not native.asked


def failures(native: Native) -> None:
    """Without a network the transcript is there, and the summary says why it is not."""
    begin(native)
    ask("PUT", "/engines/claude_api/key", {"key": KEY})
    native.online = False
    meeting = record()
    wait(lambda: ask("GET", f"/meetings/{meeting}")["meeting"]["status"] == "failed", 60)
    assert "Hei alle" in text_of(meeting)
    assert "could not be reached" in json.dumps(ask("GET", f"/meetings/{meeting}"))
    status, _, _ = phone_app.request("GET", "/meetings/999", [], b"")
    assert status == 404
    # The service trusts nothing but its own way in.
    status, _, _ = phone_app.request("GET", "/meetings", [("Authorization", "Bearer wrong")], b"")
    assert status == 200


def apple_trial(native: Native) -> None:
    """Apple's model, invented: it is left halfway, asks for a rest, and once has no end to its answer."""
    import phone_apple_trial as trial

    trial.LOOK_S = trial.REST_S = 0.01
    begin(native)
    assert phone_app.request("GET", trial.PATH, [], b"")[0] == 404, "a phone without the model shows nothing"
    native.model_state = lambda: json.dumps({"state": "available", "context": 4096, "system": "27.1"})
    asked: list[int] = []
    shared: list[str] = []

    def ask_model(system: str, user: str) -> str:
        asked.append(len(system) + len(user))
        told = {"tokens": 1000, "seconds": 1.0, "heat": 0, "battery": 0.9}
        if len(asked) == 1:
            native.open = False
            threading.Timer(0.2, lambda: setattr(native, "open", True)).start()
            return json.dumps(told | {"error": "rateLimited"})
        if len(asked) in (2, 3):
            return json.dumps(told | {"error": "rateLimited" if len(asked) == 2 else "contextSizeExceeded"})
        return json.dumps(told | {"text": SUMMARY})

    native.ask_model = ask_model
    native.share = lambda file, name: shared.append(Path(file).read_text(encoding="utf-8"))
    assert ask("POST", trial.PATH)["running"]
    wait(lambda: not ask("GET", trial.PATH)["running"])
    state = ask("PUT", trial.PATH)
    assert state["result"] and state["done"] == state["of"] > 15, state
    rows = [json.loads(row) for row in shared[0].splitlines()]
    assert len(rows) == state["of"] + 1
    assert all("release" in row["summary"] for row in rows[1:]), rows[1]
    assert max(asked) <= (4096 - trial.ANSWER_TOKENS - trial.EXTRA_TOKENS) * trial.CHARS_PER_TOKEN
    # Nothing of it ends up among the meetings.
    assert ask("GET", "/meetings") == []


if __name__ == "__main__":
    globals()[sys.argv[1]](Native(Path(sys.argv[2])))
    # The threads of the app never end.
    import os

    os._exit(0)

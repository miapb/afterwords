"""The trial of Apple's own model (issue 744): it summarizes invented meetings on the phone, and the person shares
the answers, which `quality/summaries/apple_trial.py` counts on a PC. It reads nothing that was recorded."""

import json
import logging
import threading
import time
from pathlib import Path
from typing import Any

from meetingnotes.core.summarize import SummarizeError, summarize_text
from meetingnotes.engines import AnswerCutOff, EngineError

log = logging.getLogger(__name__)

PATH = "/apple-trial"
MEETINGS = Path(__file__).with_name("phone_apple_trial.json")
# Kept free for the answer, and for what Apple adds to a question itself.
ANSWER_TOKENS, EXTRA_TOKENS = 1100, 100
CHARS_PER_TOKEN = 3
LOOK_S = 1.0
# The phone asks for a rest when it got too much at once.
REST_S, RESTS = 30.0, 6


class Stopped(Exception):
    pass


class AppleEngine:
    name, model, host, is_local = "apple", "Apple", "", True

    def __init__(self, native: Any, context_tokens: int, stop: threading.Event) -> None:
        self._native, self._stop = native, stop
        room = context_tokens - ANSWER_TOKENS - EXTRA_TOKENS
        self.max_input_chars = room * CHARS_PER_TOKEN
        self.on_usage = None
        self.answers: list[dict[str, Any]] = []

    def input_limit(self, _max_output_tokens: int | None = None) -> int:
        return self.max_input_chars

    def complete(self, system: str, user: str, **_limits: int | None) -> str:
        rests = 0
        while True:
            while not self._native.may_work():
                if self._stop.wait(LOOK_S):
                    raise Stopped
            if self._stop.is_set():
                raise Stopped
            answer = json.loads(self._native.ask_model(system, user))
            text, error = answer.pop("text", None), answer.get("error")
            self.answers.append(answer | {"read": len(system) + len(user), "wrote": len(text or "")})
            if text:
                return text
            # It was left halfway: that says nothing about the model.
            if not self._native.may_work():
                continue
            if error in ("rateLimited", "concurrentRequests") and rests < RESTS:
                rests += 1
                if self._stop.wait(REST_S):
                    raise Stopped
                continue
            # There is no limit on the answer but the model's whole room, so this is an answer without an end.
            if error in ("contextSizeExceeded", "exceededContextWindowSize"):
                raise AnswerCutOff("Apple's model")
            raise EngineError(f"no answer: {error}")


class Trial:
    def __init__(self, native: Any, data_dir: Path) -> None:
        self._native, self._file = native, data_dir / "apple-trial.txt"
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._done, self._of = 0, 0

    def answer(self, method: str) -> tuple[int, list[tuple[str, str]], bytes]:
        """What the interface asks: GET for how it goes, POST to start, DELETE to stop, PUT to share."""
        try:
            state = json.loads(self._native.model_state())
        except (AttributeError, OSError):
            return 404, [], b"{}"
        running = self._thread is not None and self._thread.is_alive()
        if method == "POST" and not running and state["state"] == "available":
            self._stop.clear()
            self._done, self._of = 0, len(json.loads(MEETINGS.read_text(encoding="utf-8")))
            self._thread = threading.Thread(target=self._run, args=(state,), name="apple-trial", daemon=True)
            self._thread.start()
            running = True
        elif method == "DELETE":
            self._stop.set()
        elif method == "PUT" and self._file.exists():
            self._native.share(str(self._file), "AfterWords trial.txt")
        now = {
            "state": state["state"],
            "running": running,
            "done": self._done,
            "of": self._of,
            "result": self._file.exists() and not running,
        }
        return 200, [("content-type", "application/json")], json.dumps(now).encode()

    def _run(self, state: dict[str, Any]) -> None:
        with self._file.open("w", encoding="utf-8") as out:
            print(json.dumps(state), file=out, flush=True)
            self._native.work_begins()
            try:
                for asked in json.loads(MEETINGS.read_text(encoding="utf-8")):
                    print(json.dumps(self._one(state, asked), ensure_ascii=False), file=out, flush=True)
                    self._done += 1
            except Stopped:
                log.info("the trial was stopped")
            except Exception as exc:
                log.error("the trial ended: %s", type(exc).__name__)
                print(json.dumps({"ended": type(exc).__name__}), file=out)
            finally:
                self._native.work_ended()

    def _one(self, state: dict[str, Any], asked: dict[str, str]) -> dict[str, Any]:
        engine = AppleEngine(self._native, state["context"], self._stop)
        began = time.monotonic()
        said: dict[str, Any] = {"name": asked["name"], "way": asked["way"]}
        try:
            said["summary"] = summarize_text(
                engine, asked["prompt"], asked["text"], "", asked["about"], asked["language"]
            )
        except (EngineError, SummarizeError) as exc:
            said["error"] = str(exc)
        return said | {"seconds": round(time.monotonic() - began), "answers": engine.answers}

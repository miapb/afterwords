"""Summaries by a model that AfterWords runs itself on this PC, with no key and no other program.

The model takes about 12 GB of memory, so it is loaded for the first answer of a job and gone after its
last one, there is never more than one, and it makes room for a recording.
"""
import logging
import os
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

from meetingnotes import runtime
from meetingnotes.core.prices import CallUsage
from meetingnotes.core.text_size import text_size
from meetingnotes.engines import AnswerCutOff, EngineConfigError, EngineError, EngineWaits, TextTooLong
from meetingnotes.engines.catalog import ModelChoice
from meetingnotes.engines.local_server import LocalServer, ServerFailed, sees_graphics
from meetingnotes.engines.ollama import input_chars
from meetingnotes.engines.openai_compat import OpenAICompatibleEngine
from meetingnotes.locks import FileLock
from meetingnotes.modelfiles import ModelFile

log = logging.getLogger(__name__)

DISPLAY_NAME = "On this PC"
MODEL_NAME = "Gemma 4 26B"
MODEL_FILE = ModelFile(
    # A fixed revision: this address gives the file that is checked here, also when its maker changes it.
    url="https://huggingface.co/unsloth/gemma-4-26B-A4B-it-GGUF/resolve/"
    "c099eb48e663fd284577b04978a94ffccb261841/"
    "gemma-4-26B-A4B-it-UD-IQ2_M.gguf",
    size=10_014_755_296,
    sha256="3fe245f4436ab44c103291222e81c514e53ca382871b555df24fea11e36b3c3a",
    keep=(("gemma-4-26B-A4B-it-UD-IQ2_M.gguf",) * 2,),
)
# For development and tests: another program or model than the app's own.
ENV_PROGRAM = "MEETINGNOTES_LLAMA_SERVER"
ENV_MODEL = "MEETINGNOTES_SUMMARY_MODEL"
PROGRAM_FOLDER = "llama"
LOCK_NAME = "summary-model.lock"
# In the model's folder while the person wants it: with it, the next start of the app goes on downloading.
WANTED = "wanted"
# What the mark says when that download has failed: it is tried again at the next start of the app.
HELD_UP = b"held up"
CONTEXT_TOKENS = 8192
# One answer can take many minutes on a PC without a graphics chip that helps.
TIMEOUT_S = 3600.0
# How long a job waits for a test of the engine to be done.
LOCK_WAIT_S = 900.0
LOOK_S = 0.5
# A program that crashes breaks the connection a moment before it has ended.
ENDING_S = 2.0

NO_PROGRAM = "This version of AfterWords cannot run a summary model on this PC."
NO_MODEL = "The model is not downloaded yet."
NO_MODEL_FOR_JOB = f"{NO_MODEL} Download it in Settings > Engines, or choose another engine."
DOWNLOADING = "The model is being downloaded."
BUSY = "The model on this PC is writing already. Try again when it is done."
RECORDING = "The model on this PC waits until the recording has stopped."
TOO_LONG = "This meeting is too long for the model on this PC. Choose another engine for it."
FAILED = "The model on this PC stopped. Close other programs to free memory, then try again."


def program_path() -> Path | None:
    """The llama.cpp server that came with the app."""
    chosen = os.environ.get(ENV_PROGRAM, "").strip()
    name = "llama-server.exe" if sys.platform == "win32" else "llama-server"
    if chosen:
        path = Path(chosen)
    elif runtime.installed_build():
        path = Path(sys.base_prefix) / PROGRAM_FOLDER / name
    else:
        return None
    return path if path.is_file() else None


def models_folder(data_dir: Path) -> Path:
    return data_dir / "models" / "summary"


def model_path(data_dir: Path) -> Path | None:
    chosen = os.environ.get(ENV_MODEL, "").strip()
    if chosen:
        return Path(chosen) if Path(chosen).is_file() else None
    path = models_folder(data_dir) / MODEL_FILE.names[0]
    try:
        # Its content is checked when it is downloaded: reading 10 GB takes too long to do each time.
        return path if path.stat().st_size == MODEL_FILE.size else None
    except OSError:
        return None


def is_on_its_way(data_dir: Path) -> bool:
    """The model is being downloaded: what needs it waits, also while there is no connection. After a download
    that failed nothing waits, so that the person is told and can choose another engine."""
    if program_path() is None or model_path(data_dir) is not None:
        return False
    try:
        return (models_folder(data_dir) / WANTED).read_bytes() != HELD_UP
    except OSError:
        return False


def not_ready(data_dir: Path) -> str | None:
    """Why the engine cannot run now, or None."""
    if program_path() is None:
        return NO_PROGRAM
    if model_path(data_dir) is not None:
        return None
    return DOWNLOADING if is_on_its_way(data_dir) else NO_MODEL


class LocalEngine:
    name = "local"
    model = MODEL_NAME
    is_local = True
    host = ""
    # Set when the graphics chip did not work, for as long as this process runs.
    _graphics_failed = False

    def __init__(
        self,
        data_dir: Path,
        *,
        context_tokens: int = CONTEXT_TOKENS,
        timeout_s: float = TIMEOUT_S,
        server: Callable[..., LocalServer] = LocalServer,
        graphics: Callable[[Path], bool] = sees_graphics,
    ) -> None:
        self.context_tokens = context_tokens
        self.max_input_chars = input_chars(context_tokens)
        self.on_usage: Callable[[CallUsage], None] | None = None
        self.hold: Callable[[], bool] | None = None
        self.lock_wait_s = LOCK_WAIT_S
        self._data_dir = data_dir
        self._timeout_s = timeout_s
        self._new_server = server
        self._sees_graphics = graphics
        self._lock = FileLock(data_dir / LOCK_NAME)
        self._server: LocalServer | None = None

    def input_limit(self, max_output_tokens: int | None = None) -> int:
        return input_chars(self.context_tokens, max_output_tokens)

    def models(self) -> list[ModelChoice]:
        return [ModelChoice(MODEL_NAME, MODEL_NAME, recommended=True)]

    def complete(
        self, system: str, user: str, *, max_output_tokens: int | None = None, room: int | None = None
    ) -> str:
        size = text_size(system, user)
        limit = self.input_limit(room if max_output_tokens is None else max_output_tokens)
        if size > limit:
            raise EngineError(f"Input counts as {size} chars, over this engine's limit of {limit}")
        try:
            while True:
                try:
                    server = self._ready()
                    return self._ask(server, system, user, max_output_tokens, room)
                except ServerFailed as exc:
                    graphics = self._server is not None and self._server.graphics
                    self._stop_server()
                    log.warning("the summary model stopped: %s", exc)
                    if not graphics:
                        raise EngineError(FAILED) from None
                    # Often too little memory on the chip, or its driver. The processor is slower.
                    LocalEngine._graphics_failed = True
        except EngineError as exc:
            if isinstance(exc, EngineWaits):
                self.close()
            raise
        except BaseException:
            # The app is being closed.
            self.close()
            raise

    def close(self) -> None:
        self._stop_server()
        self._lock.release()

    def _stop_server(self) -> None:
        server, self._server = self._server, None
        if server is not None:
            server.stop()

    def _look(self) -> None:
        if self.hold is not None and self.hold():
            raise EngineWaits(RECORDING)

    def _ready(self) -> LocalServer:
        self._look()
        if self._server is not None:
            if self._server.alive:
                return self._server
            raise ServerFailed("the program ended between two answers")
        program, model = program_path(), model_path(self._data_dir)
        if model is None and is_on_its_way(self._data_dir):
            raise EngineWaits(DOWNLOADING)
        if program is None or model is None:
            raise EngineConfigError(NO_PROGRAM if program is None else NO_MODEL_FOR_JOB)
        deadline = time.monotonic() + self.lock_wait_s
        while not self._lock.acquire():
            if time.monotonic() >= deadline:
                raise EngineError(BUSY)
            self._look()
            time.sleep(LOOK_S)
        graphics = not LocalEngine._graphics_failed and self._sees_graphics(program)
        try:
            self._server = self._new_server(
                program, model, context_tokens=self.context_tokens, graphics=graphics
            )
        except OSError as exc:
            log.error("the summary model's program could not be started: %s", type(exc).__name__)
            raise EngineError(FAILED) from None
        self._server.wait_until_ready(self._look)
        return self._server

    def _ask(
        self, server: LocalServer, system: str, user: str, max_output_tokens: int | None, room: int | None
    ) -> str:
        """The answer is waited for on a thread of its own, so that this one can look at the recording and
        be stopped."""
        client = OpenAICompatibleEngine(
            server.base_url,
            self.model,
            server.key,
            display_name="The model on this PC",
            context_tokens=self.context_tokens,
            timeout_s=self._timeout_s,
        )
        # Told on this thread: whoever listens writes to the database.
        used: list[CallUsage] = []
        client.on_usage = used.append
        answers: list[str] = []
        errors: list[Exception] = []

        def ask() -> None:
            try:
                answers.append(
                    client.complete(system, user, max_output_tokens=max_output_tokens, room=room)
                )
            except Exception as exc:
                errors.append(exc)

        thread = threading.Thread(target=ask, name="summary-model", daemon=True)
        started = time.monotonic()
        thread.start()
        while thread.is_alive():
            thread.join(LOOK_S)
            if thread.is_alive():
                self._look()
        for usage in used:
            if self.on_usage is not None:
                self.on_usage(usage)
        if errors:
            error = errors[0]
            if isinstance(error, TextTooLong):
                raise EngineError(TOO_LONG)
            if isinstance(error, AnswerCutOff):
                raise error
            if server.ends_within(ENDING_S):
                raise ServerFailed("the program ended while it was writing")
            if server.graphics and not used and time.monotonic() - started < self._timeout_s:
                # The chip or its driver can fail while the program goes on. An answer that is no good, or
                # that took too long, says nothing about the chip.
                raise ServerFailed(f"no answer: {type(error).__name__}")
            raise error
        return answers[0]

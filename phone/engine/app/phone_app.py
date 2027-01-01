"""AfterWords' own service inside the phone app. The app's Rust code starts it once with `start`, hands it
the requests of the interface with `request` and tells it with `changed` that a recording ended or that the
app was opened or left. There is no port: nothing but this app can reach it.

`native` is what the phone does for the service. `phone/service/src/native.rs` has it."""

import asyncio
import dataclasses
import gc
import json
import logging
import secrets as random
import threading
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import unquote

import phone_apple_trial
import phone_net
import phone_recorder
import phone_speech
from phone_speech_parts import Interrupted, Parts, forget
from phone_voices import speech_probabilities

from meetingnotes import app as service
from meetingnotes import secrets, silero, transcribe_openvino
from meetingnotes.api import create_app
from meetingnotes.config import Settings
from meetingnotes.pipeline import cleanup
from meetingnotes.ports import ModelPresence, Progress
from meetingnotes.speech_download import DownloadState
from meetingnotes.transcribe import TranscriberUnavailableError
from meetingnotes.transcribe_openvino import OpenVinoTranscriber

log = logging.getLogger(__name__)

IDLE_S = 5.0
START_S = 60.0
PARTS = "speech-parts"
# What differs from a PC. The sound is kept for longer while this is a test app: it may be the only copy.
FIRST_SETTINGS = {
    "audio_retention_hours": 30 * 24,
    "backup_every_days": 0,
    "label_speakers_default": False,
    "live_transcript": False,
    "notice_calls": False,
}


class PhoneTranscriber(OpenVinoTranscriber):
    """The PC's transcriber around whisper.cpp."""

    def __init__(self, settings: Settings, data_dir: Path, native: Any) -> None:
        self._native = native

        def open_model(path: str, _device: str, _properties: dict[str, str]) -> Parts:
            native.model_is_loaded(True)
            if not native.may_work():
                native.model_is_loaded(False)
                raise Interrupted
            return Parts(phone_speech.WhisperPipeline(path), data_dir / PARTS, native.may_work)

        super().__init__(
            settings, pipeline_factory=open_model, resolve_model=lambda *_: str(native.model_path())
        )

    def model_presence(self) -> ModelPresence:
        here = self._native.model_is_here()
        return ModelPresence(here, 0 if here else self._native.model_bytes())

    def download_model(self, on_progress: Progress | None = None) -> None:
        raise TranscriberUnavailableError("Download the speech model first, in Settings.")

    def let_go(self) -> None:
        """Out of memory. An iPhone ends an app that keeps the graphics chip after it was left."""
        with self._lock:
            self._pipe = None
        # What was cut off can hold on to it.
        gc.collect()
        self._native.model_is_loaded(False)


class PhoneWorker:
    """Runs the jobs on a thread of its own, one at a time. It waits while something is recorded, and on an
    iPhone while the app is not open. A phone app can't start a process as the PC's service does."""

    def __init__(self, deps: service.Deps, native: Any) -> None:
        self._deps, self._native = deps, native
        self._stop, self._look = threading.Event(), threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._work, name=phone_net.WORKER, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._look.set()
        if self._thread is not None:
            self._thread.join(5)

    def is_alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def look(self) -> None:
        self._look.set()

    def _work(self) -> None:
        conn = self._deps.connect()
        try:
            while not self._stop.is_set():
                try:
                    worked = self._step(conn)
                except Interrupted:
                    log.info("the work was cut off and goes on later")
                    worked = False
                except Exception as exc:
                    log.error("worker loop error: %s", type(exc).__name__)
                    worked = False
                if not worked:
                    self._deps.transcriber.let_go()
                    self._look.wait(IDLE_S)
                self._look.clear()
        finally:
            conn.close()

    def _step(self, conn: Any) -> bool:
        if not self._native.may_work():
            return False
        runner = self._deps.job_runner(conn)
        waiting = conn.execute(
            "SELECT step FROM jobs WHERE state IN ('queued', 'running') ORDER BY id LIMIT 1"
        ).fetchone()
        if waiting is None:
            cleanup(runner.ctx, 0, lambda _part: None)
            return False
        # Without the model the job would fail. It waits for the download, which wakes this.
        if waiting[0] == "transcribe" and not self._native.model_is_here():
            return False
        self._native.work_begins()
        try:
            worked = runner.run_next()
        finally:
            self._native.work_ended()
        forget(self._deps.data_dir / PARTS)
        return worked


class PhoneDownload:
    """The phone fetches the speech model itself."""

    def __init__(self, native: Any) -> None:
        self._native = native

    def state(self) -> DownloadState:
        return DownloadState(**json.loads(self._native.download_state()))

    def start(self) -> None:
        self._native.download_start()

    def stop(self) -> None:
        pass


class NoCalls:
    """A phone doesn't let an app know of calls."""

    def start(self) -> None: ...

    def stop(self) -> None: ...

    def current(self) -> None: ...

    def to_record(self) -> None: ...

    def to_stop(self) -> None: ...

    def recording_started(self, call_id: int) -> None: ...

    def answer(self, call_id: int) -> None: ...

    def keep_recording(self, call_id: int) -> None: ...


class _Log(logging.Handler):
    def __init__(self, native: Any) -> None:
        super().__init__(logging.INFO)
        self._native = native

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self._native.log(self.format(record))
        except Exception:
            self.handleError(record)


class Service:
    def __init__(self, native: Any, data_dir: Path) -> None:
        self._native = native
        data_dir.mkdir(parents=True, exist_ok=True)
        if not (data_dir / "settings.json").exists():
            dataclasses.replace(Settings(), **FIRST_SETTINGS).save(data_dir)
        _keep_keys_on_the_phone(native)
        phone_net.use(native)
        transcribe_openvino.speech_probabilities = _voices

        def transcriber(settings: Settings, folder: Path) -> PhoneTranscriber:
            return PhoneTranscriber(settings, folder, native)

        settings = Settings.load(data_dir)
        deps = service.build_deps(data_dir, settings, transcriber=transcriber(settings, data_dir))
        deps.diarizer = None
        deps.make_recorder = self._recorder
        # Which microphone is in use is the phone's own choice.
        deps.list_devices = lambda: SimpleNamespace(mic=(), system=())
        conn = deps.connect()
        try:
            phone_recorder.move_home(deps, conn)
            phone_recorder.take_over_cut_off(native, deps, conn)
            service.recover(deps, conn)
            service.delete_orphan_audio(deps, conn)
        finally:
            conn.close()
        self._recording: phone_recorder.PhoneRecorder | None = None
        self._worker = PhoneWorker(deps, native)
        self._trial = phone_apple_trial.Trial(native, data_dir)
        self._token = random.token_urlsafe(32)
        self._app = create_app(
            deps,
            self._token,
            run_jobs=False,
            worker=self._worker,
            daily_copies=True,
            retention_schedule=True,
            speech_download=PhoneDownload(native),
            calls=NoCalls(),
        )
        self._loop = asyncio.new_event_loop()
        self._ready = threading.Event()
        self._fault: BaseException | None = None
        threading.Thread(target=self._serve, name="service", daemon=True).start()
        if not self._ready.wait(START_S):
            raise TimeoutError("the service did not start")
        if self._fault is not None:
            raise self._fault

    def _recorder(self, audio_dir: Path) -> phone_recorder.PhoneRecorder:
        self._recording = phone_recorder.PhoneRecorder(self._native, audio_dir)
        return self._recording

    def _serve(self) -> None:
        asyncio.set_event_loop(self._loop)
        try:
            # Never left: a phone ends an app without a word, and what is saved is safe.
            self._lifespan = self._app.router.lifespan_context(self._app)
            self._loop.run_until_complete(self._lifespan.__aenter__())
        except BaseException as exc:
            self._fault = exc
            return
        finally:
            self._ready.set()
        self._loop.run_forever()

    def request(
        self, method: str, path: str, headers: list[tuple[str, str]], body: bytes
    ) -> tuple[int, list[tuple[str, str]], bytes]:
        return asyncio.run_coroutine_threadsafe(self._ask(method, path, headers, body), self._loop).result()

    async def _ask(
        self, method: str, path: str, headers: list[tuple[str, str]], body: bytes
    ) -> tuple[int, list[tuple[str, str]], bytes]:
        path, _, query = path.partition("?")
        if path == "/recording/levels":
            # It never ends, and a request here has one answer. The interface asks for the status instead.
            return 404, [], b""
        if path == phone_apple_trial.PATH:
            return await asyncio.to_thread(self._trial.answer, method)
        given = [(k.lower(), v) for k, v in headers if k.lower() not in ("authorization", "host", "origin")]
        given += [("authorization", f"Bearer {self._token}"), ("host", "127.0.0.1")]
        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": method,
            "scheme": "http",
            "path": unquote(path),
            "raw_path": path.encode(),
            "query_string": query.encode(),
            "root_path": "",
            "headers": [(k.encode("latin-1"), v.encode("latin-1")) for k, v in given],
            "client": ("127.0.0.1", 0),
            "server": ("127.0.0.1", 80),
        }
        waiting = [{"type": "http.request", "body": body, "more_body": False}]
        status, answer, parts = 500, [], []
        done = asyncio.Event()

        async def receive() -> dict[str, Any]:
            if waiting:
                return waiting.pop()
            await done.wait()
            return {"type": "http.disconnect"}

        async def send(message: Any) -> None:
            nonlocal status, answer
            if message["type"] == "http.response.start":
                status = message["status"]
                answer = [(k.decode("latin-1"), v.decode("latin-1")) for k, v in message["headers"]]
            elif message["type"] == "http.response.body":
                parts.append(message.get("body", b""))
                if not message.get("more_body"):
                    done.set()

        await self._app(scope, receive, send)
        return status, answer, b"".join(parts)

    def changed(self) -> None:
        self._worker.look()
        recorder = self._recording
        if recorder is not None and recorder.ended_by_itself():
            self._recording = None
            status, _, _ = self.request("POST", "/recording/stop", [], b"")
            log.info("the recording ended by itself (%d)", status)


def _voices(audio: Any) -> Any:
    return speech_probabilities(audio, silero.MODEL_PATH)


def _keep_keys_on_the_phone(native: Any) -> None:
    def named(use: Callable[..., Any]) -> Callable[..., Any]:
        def call(name: str, *value: str) -> Any:
            if not name.strip():
                raise ValueError("Secret name must not be empty")
            return use(name, *value)

        return call

    secrets.get_secret = named(native.secret_get)
    secrets.set_secret = named(native.secret_set)
    secrets.delete_secret = named(native.secret_delete)


_service: Service | None = None


def start(native: Any, data_dir: str) -> None:
    global _service
    # A phone gives a thread less than Python needs for the service's models.
    threading.stack_size(8 << 20)
    handler = _Log(native)
    handler.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
    logging.getLogger().addHandler(handler)
    logging.getLogger().setLevel(logging.INFO)
    # They write whole addresses.
    for name in CHATTY:
        logging.getLogger(name).setLevel(logging.WARNING)
    if hasattr(native, "speech_calls"):
        phone_speech.use_calls(native.speech_calls())
    _service = Service(native, Path(data_dir))


CHATTY = ("httpx", "httpx2", "httpcore", "httpcore2", "anthropic")


def request(method: str, path: str, headers: list[tuple[str, str]], body: bytes) -> Any:
    assert _service is not None
    return _service.request(method, path, headers, body)


def changed() -> None:
    if _service is not None:
        _service.changed()

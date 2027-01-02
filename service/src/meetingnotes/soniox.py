"""Soniox, a service that turns speech into text: one sound in, its words with their times out.

https://docs.soniox.com/stt/async/async-transcription. The sound and the text stay there until they are
deleted, so both are, also after a failure. What could not be deleted is kept in a list and tried again.
Errors name the service and the status only, as in engines.httpcall."""
import hashlib
import io
import json
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

from meetingnotes.config import replace_file
from meetingnotes.core.online_speech import Token
from meetingnotes.pipeline import PipelineError

log = logging.getLogger(__name__)

NAME = "soniox"
DISPLAY_NAME = "Soniox"
HOST = "api.soniox.com"
DESTINATION = f"{DISPLAY_NAME} ({HOST})"
URL = f"https://{HOST}/v1"
MODEL = "stt-async-v6"
# https://soniox.com/pricing, 2027-01-02: "about", as it charges by tokens of sound and text.
USD_PER_HOUR = 0.10
# It takes 5 hours in one file.
LONGEST_SOUND_S = 4 * 3600.0
# The word list and all else it is told may be about 10,000 characters.
MAX_TERMS_CHARS = 8000
LANGUAGES = frozenset(
    "af sq ar az eu be bn bs bg ca zh hr cs da nl en et fi fr gl de el gu he hi hu is id it ja kn kk ko lv lt"
    " mk ms ml mr no fa pl pt pa ro ru sr sk sl es su sw sv tl ta te th tr uk ur uz vi cy".split()
)
TIMEOUT = httpx.Timeout(60.0, connect=15.0)
SHORT_TIMEOUT = httpx.Timeout(10.0)
# How much of the work the upload is, for the progress; the rest is the wait for the text.
UPLOAD_SHARE = 0.5
# The wait is far shorter than the sound is long; this is only for the progress.
USUAL_SPEED = 30.0
POLL_S = 1.0
# The network or the service can be gone for so long while the service works.
MAX_SILENT_S = 300.0
LONGEST_WAIT_S = 3600.0
MAX_ANSWER_BYTES = 200 * 2**20
# Soniox deletes what is left by itself after so many days.
KEPT_DAYS = 30
_ID = re.compile(r"[0-9a-fA-F-]{8,64}")

StillWanted = Callable[[float], None]


class SpeechServiceError(PipelineError):
    """The message is ours: it names the service and what the person can do, never what was said."""


class SpeechKeyRefused(SpeechServiceError):
    pass


@dataclass(frozen=True)
class Left:
    path: str
    # Which key it was sent with: to another one the service says that it isn't there.
    key: str


class Leftovers:
    """Sound and text that are still at Soniox, a small file for each, so that the app finds them again after
    it was stopped. They hold no key and nothing of a meeting."""

    def __init__(self, folder: Path) -> None:
        self._folder = folder

    def all(self) -> list[Left]:
        oldest = datetime.now(UTC) - timedelta(days=KEPT_DAYS)
        found = []
        for file in sorted(self._folder.glob("*.json")) if self._folder.is_dir() else []:
            try:
                data = json.loads(file.read_text(encoding="utf-8"))
                left = Left(str(data["path"]), str(data["key"]))
                if datetime.fromisoformat(data["since"]) > oldest and self._file(left.path) == file:
                    found.append(left)
                else:
                    file.unlink(missing_ok=True)
            except (OSError, ValueError, TypeError, KeyError) as exc:
                log.warning("a note of what is left at Soniox could not be read: %s", type(exc).__name__)
        return found

    def old_keys(self) -> list[str]:
        """The marks of the keys that are kept only for what is left."""
        return [file.stem for file in self._folder.glob("*.key")] if self._folder.is_dir() else []

    def note_old_key(self, mark: str) -> None:
        self._folder.mkdir(exist_ok=True)
        (self._folder / f"{mark}.key").touch()

    def forget_old_key(self, mark: str) -> None:
        (self._folder / f"{mark}.key").unlink(missing_ok=True)

    def add(self, left: Left) -> None:
        since = datetime.now(UTC).isoformat(timespec="seconds")
        note = json.dumps({"path": left.path, "key": left.key, "since": since})
        try:
            self._folder.mkdir(exist_ok=True)
            scratch = self._file(left.path).with_suffix(".tmp")
            scratch.write_text(note, encoding="utf-8")
            replace_file(scratch, self._file(left.path))
        except OSError as exc:
            log.warning("a note of what is at Soniox was not saved: %s", type(exc).__name__)

    def remove(self, left: Left) -> None:
        try:
            self._file(left.path).unlink(missing_ok=True)
        except OSError as exc:
            log.warning("a note of what was at Soniox was not removed: %s", type(exc).__name__)

    def _file(self, path: str) -> Path:
        return self._folder / f"{re.sub(r'[^0-9a-zA-Z-]', '_', path)}.json"


def key_mark(key: str) -> str:
    """Tells keys apart without holding one. Slow on purpose: it is kept in a plain file."""
    return hashlib.scrypt(key.encode(), salt=b"afterwords soniox", n=2**14, r=8, p=1, dklen=8).hex()


class _Upload(io.BytesIO):
    """Tells when the first of it is taken and how far it is read, and can be stopped between two reads."""

    def __init__(self, data: bytes, on_first: Callable[[], None], told: StillWanted) -> None:
        super().__init__(data)
        self._on_first: Callable[[], None] | None = on_first
        self._told = told
        self._size = max(1, len(data))

    def read(self, size: int | None = -1, /) -> bytes:
        self._told(self.tell() / self._size)
        if self._on_first is not None:
            first, self._on_first = self._on_first, None
            first()
        return super().read(size)


class Soniox:
    def __init__(
        self,
        key: str,
        leftovers: Leftovers,
        *,
        on_left: Callable[[], None] = lambda: None,
        client: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        # Told when something is there that only this key can delete.
        self._on_left = on_left
        self._leftovers = leftovers
        self._mark = key_mark(key)
        self._client = client or httpx.Client()
        self._headers = {"Authorization": f"Bearer {key}"}
        self._sleep = sleep
        self._clock = clock

    def check(self) -> None:
        """Asks for the list of models, with the key and nothing else. Raises SpeechKeyRefused when the key is
        no good."""
        self._ok(self._send("GET", "models", timeout=SHORT_TIMEOUT))

    def transcribe(
        self,
        flac: bytes,
        seconds: float,
        *,
        hints: list[str],
        only_hints: bool,
        terms: list[str],
        on_progress: StillWanted,
        on_sending: Callable[[], None],
    ) -> list[Token]:
        """on_progress raises when the person stopped the job. on_sending is told when the first of the
        sound leaves this PC."""
        known = [code for code in hints if code in LANGUAGES]
        if only_hints and not known:
            raise SpeechServiceError(f"{DISPLAY_NAME} cannot write this language. Transcribe it on this PC.")
        # Nothing but the sound: the name of the file says nothing either.
        upload = _Upload(flac, on_sending, lambda part: on_progress(part * UPLOAD_SHARE))
        answer = self._ok(self._send("POST", "files", files={"file": ("speech.flac", upload, "audio/flac")}))
        file = Left(f"files/{_id(answer)}", self._mark)
        self._leftovers.add(file)
        ours = [file]
        try:
            self._on_left()
            body: dict[str, Any] = {
                "model": MODEL,
                "file_id": _id(answer),
                "enable_language_identification": True,
            }
            if known:
                body |= {"language_hints": known, "language_hints_strict": only_hints}
            if terms := _that_fit(terms):
                body["context"] = {"terms": terms}
            made = self._ok(self._send("POST", "transcriptions", json=body))
            job = f"transcriptions/{_id(made)}"
            left = Left(job, self._mark)
            self._leftovers.add(left)
            ours.insert(0, left)
            self._wait(job, seconds, on_progress)
            return _tokens(self._ok(self._send("GET", f"{job}/transcript")))
        finally:
            for left in ours:
                self._delete(left)

    def delete_leftovers(self) -> None:
        """Those that were sent with this key. Never raises. Stops when the service can't be reached."""
        for left in self._leftovers.all():
            if left.key == self._mark and self._delete(left) is None:
                return

    def _wait(self, job: str, seconds: float, on_progress: StillWanted) -> None:
        began = heard = self._clock()
        while True:
            now = self._clock()
            waited = now - began
            done = waited / (waited + max(5.0, seconds / USUAL_SPEED))
            on_progress(UPLOAD_SHARE + (1 - UPLOAD_SHARE) * done * 0.95)
            if waited > LONGEST_WAIT_S:
                raise SpeechServiceError(f"{DISPLAY_NAME} did not finish within an hour. Try again later.")
            try:
                response = self._send("GET", job)
                if response.status_code == 429 or response.status_code >= 500:
                    raise SpeechServiceError(f"{DISPLAY_NAME} answered with HTTP {response.status_code}.")
            except SpeechServiceError:
                # It works on meanwhile.
                if now - heard > MAX_SILENT_S:
                    raise
                self._sleep(POLL_S)
                continue
            heard = now
            state = self._ok(response)
            if state.get("status") == "completed":
                return
            if state.get("status") in ("error", "failed"):
                log.warning("soniox could not transcribe: %s", _code(state))
                raise SpeechServiceError(f"{DISPLAY_NAME} could not turn the sound into text.")
            self._sleep(POLL_S)

    def _delete(self, left: Left) -> bool | None:
        """Whether it is gone, None without an answer. Never raises: the text is here, or the person is shown
        the first failure."""
        try:
            response = self._send("DELETE", left.path, timeout=SHORT_TIMEOUT)
        except SpeechServiceError:
            log.warning("sound or text left at Soniox, tried again later")
            return None
        if response.is_success or response.status_code == 404:
            self._leftovers.remove(left)
            return True
        log.warning("sound or text left at Soniox, tried again later: HTTP %d", response.status_code)
        return False

    def _send(
        self, method: str, path: str, *, timeout: httpx.Timeout = TIMEOUT, **content: Any
    ) -> httpx.Response:
        try:
            with self._client.stream(
                method, f"{URL}/{path}", headers=self._headers, timeout=timeout, **content
            ) as response:
                chunks, size = [], 0
                for chunk in response.iter_bytes():
                    size += len(chunk)
                    if size > MAX_ANSWER_BYTES:
                        raise SpeechServiceError(f"{DISPLAY_NAME} sent too large an answer.")
                    chunks.append(chunk)
                return httpx.Response(response.status_code, content=b"".join(chunks))
        except httpx.ConnectError:
            raise SpeechServiceError(
                f"{DISPLAY_NAME} could not be reached. Check the network, then try again."
            ) from None
        except httpx.HTTPError as exc:
            log.warning("soniox request failed: %s", type(exc).__name__)
            raise SpeechServiceError(f"The connection to {DISPLAY_NAME} was lost. Try again.") from None

    def _ok(self, response: httpx.Response) -> dict[str, Any]:
        try:
            data = response.json()
        except ValueError:
            data = None
        if response.is_success and isinstance(data, dict):
            return data
        status, code = response.status_code, _code(data)
        log.warning("soniox answered with HTTP %d %s", status, code)
        if status == 401:
            raise SpeechKeyRefused(
                f"{DISPLAY_NAME} refused the key. Save a new one in Settings > Transcription."
            )
        if status == 403:
            raise SpeechServiceError(f"The {DISPLAY_NAME} key may not do this. Make one with full access.")
        if status == 402:
            raise SpeechServiceError(
                f"The {DISPLAY_NAME} account has no credit left, or reached its monthly limit."
            )
        if status == 429:
            raise SpeechServiceError(
                f"{DISPLAY_NAME} is busy, or your account is at its limit. Try again later."
            )
        raise SpeechServiceError(f"{DISPLAY_NAME} answered with HTTP {status}. Try again later.")


def _code(data: Any) -> str:
    """The kind of error, which Soniox keeps to fixed names; never its message."""
    code = data.get("error_type") if isinstance(data, dict) else None
    return code if isinstance(code, str) and re.fullmatch(r"[a-z_]{1,50}", code) else ""


def _id(answer: dict[str, Any]) -> str:
    found = answer.get("id")
    # It becomes a part of an address.
    if not isinstance(found, str) or not _ID.fullmatch(found):
        raise SpeechServiceError(f"{DISPLAY_NAME} gave an answer that the app does not know.")
    return found


def _that_fit(terms: list[str]) -> list[str]:
    kept, size = [], 0
    for term in terms:
        size += len(term) + 1
        if size > MAX_TERMS_CHARS:
            log.info("the word list is too long for Soniox: %d of %d words sent", len(kept), len(terms))
            break
        kept.append(term)
    return kept


def _tokens(answer: dict[str, Any]) -> list[Token]:
    out = []
    try:
        for token in answer["tokens"]:
            if token.get("start_ms") is None or token.get("end_ms") is None:
                continue
            language = token.get("language")
            start = float(token["start_ms"]) / 1000
            out.append(
                Token(
                    str(token["text"]),
                    start,
                    max(start, float(token["end_ms"]) / 1000),
                    language if isinstance(language, str) else None,
                )
            )
    except (KeyError, TypeError, ValueError, AttributeError):
        raise SpeechServiceError(f"{DISPLAY_NAME} gave an answer that the app does not know.") from None
    return out

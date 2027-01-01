"""Local summaries through Ollama's HTTP chat API. Only loopback URLs are accepted."""
import ipaddress
import json
import logging
import time
from collections.abc import Callable, Iterable, Iterator
from math import ceil
from urllib.parse import urlsplit

import httpx

from meetingnotes.core.prices import CallUsage, count
from meetingnotes.core.text_size import text_size
from meetingnotes.engines import (
    AnswerCutOff,
    EngineConfigError,
    EngineError,
    catalog,
    report_usage,
)
from meetingnotes.engines.catalog import ModelChoice

log = logging.getLogger(__name__)

# Tokens kept free for the model's answer and the chat template's own tokens.
RESERVED_TOKENS = 2560
# The chat template's own tokens, when the answer's room is given per call.
TEMPLATE_TOKENS = 512
# Norwegian tokenises worse than English; 3 chars per token keeps both inside num_ctx. The characters of
# scripts that take more tokens count for more: core/text_size.
CHARS_PER_TOKEN = 3
MIN_NUM_CTX = 4096
# The first word comes only when the model has read everything. Measured with qwen3:14b on four processor
# cores: 7 tokens a second. A slower PC gets the time it needs too.
SLOWEST_READING = 2  # tokens a second
LONGEST_READING_S = 7200.0


def input_chars(num_ctx: int, max_output_tokens: int | None = None) -> int:
    reserved = RESERVED_TOKENS if max_output_tokens is None else TEMPLATE_TOKENS + max_output_tokens
    return max(num_ctx - reserved, 0) * CHARS_PER_TOKEN


def tokens_left(num_ctx: int, size: int) -> int:
    """What is left of the context for the answer to a request of this text_size, counted on the safe side."""
    return num_ctx - TEMPLATE_TOKENS - ceil(size / CHARS_PER_TOKEN)


# What Ollama says when the program that runs the model has ended by itself, before or during the answer. What
# follows these words differs between systems and causes.
_MODEL_STOPPED = ("unexpectedly stopped", "error was encountered while running the model")
# And when it can't be started again. A first request can fail so for other causes, and then shows them.
_NOT_STARTED = ("runner process has terminated", "model failed to load")


class _ModelStopped(EngineError):
    pass


def _says(error: str, any_of: Iterable[str]) -> bool:
    return any(words in error.lower() for words in any_of)


def check_loopback_url(url: str) -> str:
    parts = urlsplit(url.strip())
    if parts.scheme not in ("http", "https"):
        raise EngineConfigError("The Ollama address must start with http:// or https://.")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise EngineConfigError("The Ollama address must not contain a user name or password.")
    host = (parts.hostname or "").lower()
    if not is_loopback_host(host):
        raise EngineConfigError(
            f"The Ollama address {host} is not this PC. The local engine only talks to "
            "127.0.0.1, localhost or ::1, so a transcript never leaves the PC."
        )
    try:
        _ = parts.port
    except ValueError as exc:
        raise EngineConfigError("The Ollama address has an invalid port.") from exc
    return f"{parts.scheme}://{parts.netloc}{parts.path}".rstrip("/")


def is_loopback_host(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class OllamaEngine:
    name = "ollama"
    is_local = True

    def __init__(
        self,
        url: str,
        model: str,
        *,
        num_ctx: int = 8192,
        timeout_s: float = 900.0,
        client: httpx.Client | None = None,
    ) -> None:
        if num_ctx < MIN_NUM_CTX:
            raise EngineConfigError(f"num_ctx must be at least {MIN_NUM_CTX}, got {num_ctx}")
        self.base_url = check_loopback_url(url)
        self.model = model.strip()
        self.num_ctx = num_ctx
        self.max_input_chars = input_chars(num_ctx)
        self.on_usage: Callable[[CallUsage], None] | None = None
        self._cloud_check = catalog.CloudCheck()
        self._timeout = httpx.Timeout(timeout_s, connect=5.0)
        # trust_env=False: an HTTP(S)_PROXY setting must not route a transcript through a proxy.
        self._client = client or httpx.Client(timeout=self._timeout, trust_env=False)

    def input_limit(self, max_output_tokens: int | None = None) -> int:
        return input_chars(self.num_ctx, max_output_tokens)

    def models(self) -> list[ModelChoice]:
        """The models downloaded in Ollama."""
        try:
            response = self._client.get(f"{self.base_url}/api/tags", timeout=self._timeout)
            response.raise_for_status()
            data = response.json()
        except (httpx.HTTPError, ValueError):
            raise EngineError(f"Ollama is not running at {self.base_url}. Start it and try again.") from None
        items = data.get("models") if isinstance(data, dict) else None
        return catalog.from_ollama_tags(items if isinstance(items, list) else [])

    def complete(
        self, system: str, user: str, *, max_output_tokens: int | None = None, room: int | None = None
    ) -> str:
        if not self.model:
            raise EngineError("No Ollama model is chosen. Choose one in settings.")
        size = text_size(system, user)
        limit = self.input_limit(room if max_output_tokens is None else max_output_tokens)
        if size > limit:
            # Ollama would silently cut the start of the prompt to fit num_ctx.
            raise EngineError(f"Input counts as {size} chars, over this engine's limit of {limit}")
        options: dict[str, int] = {"num_ctx": self.num_ctx}
        if max_output_tokens is not None:
            options["num_predict"] = max_output_tokens
        elif room is not None:
            # For an Ollama from before "shift", which drops the start of the text when the context is full.
            options["num_predict"] = tokens_left(self.num_ctx, size)
        else:
            # A model that repeats itself would never end: Ollama has no limit of its own.
            options["num_predict"] = self.num_ctx
        body = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            # Word by word, so that a slow model is waited for as long as it writes.
            "stream": True,
            # A thinking model would spend the answer's tokens on reasoning and return no text.
            "think": False,
            # Text and answer share num_ctx. When that is full, Ollama drops half of the text without a word
            # and the model writes on. With this the answer ends as cut off.
            "shift": False,
            "options": options,
        }
        self._cloud_check.refuse(self._client, self.base_url, self.model)
        started = time.monotonic()
        reading_s = min(size / CHARS_PER_TOKEN / SLOWEST_READING, LONGEST_READING_S)
        reading_s = max(self._timeout.read, reading_s)
        try:
            answer = self._post(body, reading_s)
        except _ModelStopped:
            # Ollama keeps what it has read in memory, up to 8 GB, and can run out of it halfway through a
            # long meeting. The next request starts the model again, with that memory free.
            log.warning("ollama's model stopped; asking once more")
            try:
                answer = self._post(body, reading_s)
            except EngineError as exc:
                if not _says(str(exc), _MODEL_STOPPED + _NOT_STARTED):
                    raise
                raise EngineError(
                    "The model in Ollama stopped and could not go on, probably because this PC has too little"
                    " free memory for it. Close other programs and try again, or choose a smaller model or"
                    " another engine."
                ) from None
        report_usage(self.on_usage, lambda: self._usage(answer))
        text = self._parse(answer)
        elapsed = time.monotonic() - started
        chars_in = len(system) + len(user)
        log.info("ollama call done: %d chars in, %d chars out, %.1f s", chars_in, len(text), elapsed)
        return text

    def _post(self, body: dict, reading_s: float) -> dict:
        """The answer put together: its last line, with the text of all of them. It gives up when nothing has
        come for reading_s, and from the first word on for the engine's own limit."""
        url = f"{self.base_url}/api/chat"
        waited_s = reading_s
        timeout = httpx.Timeout(reading_s, connect=5.0)
        try:
            with self._client.stream("POST", url, json=body, timeout=timeout) as response:
                if response.status_code == 200:
                    # Ollama sends this with the first word. httpx has no other way to change the limit.
                    waited_s = response.request.extensions["timeout"]["read"] = self._timeout.read
                    return _joined(_lines(response))
                response.read()
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            raise EngineError(f"Ollama is not running at {self.base_url}. Start it and try again.") from exc
        except httpx.TimeoutException as exc:
            raise EngineError(
                f"Ollama sent nothing for {_duration(waited_s)}. Restart Ollama and try again, or choose a"
                " smaller model or another engine."
            ) from exc
        except httpx.HTTPError as exc:
            raise EngineError(f"Ollama request failed: {type(exc).__name__}") from exc
        if response.status_code == 404:
            raise EngineError(
                f"The Ollama model {self.model} is not downloaded yet. Download it in Ollama first."
            )
        if response.status_code == 400 and "think" in body and "think" in _error_text(response).lower():
            # An older Ollama, or a model that refuses the setting.
            return self._post({key: value for key, value in body.items() if key != "think"}, reading_s)
        if response.status_code == 500 and _says(_error_text(response), _MODEL_STOPPED):
            raise _ModelStopped(_error_text(response))
        raise EngineError(f"Ollama returned HTTP {response.status_code}: {_error_text(response)}")

    def _usage(self, data: dict) -> CallUsage:
        # Ollama passes a model with a "cloud" tag on to its own paid service.
        cloud = self.model.lower().endswith((":cloud", "-cloud"))
        return CallUsage(
            self.model,
            count(data.get("prompt_eval_count")),
            count(data.get("eval_count")),
            None if cloud else 0.0,
            "unknown" if cloud else "local",
        )

    @staticmethod
    def _parse(data: dict) -> str:
        content = data["message"]["content"]
        # First: a model that thinks can use all the room for that, and write nothing.
        if data.get("done_reason") == "length":
            raise AnswerCutOff("Ollama")
        if not content.strip():
            raise EngineError("Ollama returned an empty answer")
        return content.strip()


def _lines(response: httpx.Response) -> Iterator[bytes]:
    """Its own iter_lines also splits at signs that can stand inside a text."""
    rest = b""
    for chunk in response.iter_bytes():
        *whole, rest = (rest + chunk).split(b"\n")
        yield from whole
    yield rest


def _joined(lines: Iterable[bytes]) -> dict:
    """The last line of an answer that came word by word, with the whole text in it."""
    words: list[str] = []
    kept = open(f"/tmp/answers/{time.strftime('%d-%H%M%S')}.txt", "w", encoding="utf-8", buffering=1)
    for line in lines:
        if not line.strip():
            continue
        try:
            data = json.loads(line)
        except ValueError as exc:
            raise EngineError("Ollama sent a response that is not JSON") from exc
        if not isinstance(data, dict):
            raise EngineError("Ollama sent an unexpected response")
        if data.get("error"):
            error = str(data["error"])[:300]
            raise (_ModelStopped if _says(error, _MODEL_STOPPED) else EngineError)(f"Ollama error: {error}")
        message = data.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if isinstance(content, str):
            words.append(content)
            kept.write(content)
            kept.flush()
        if data.get("done"):
            kept.write(f"\n[{data.get('done_reason')}, read {data.get('prompt_eval_count')}, wrote {data.get('eval_count')}]\n")
            kept.close()
            return {**data, "message": {"content": "".join(words)}}
    # Half a summary must not pass for a whole one.
    raise EngineError("Ollama stopped in the middle of its answer. Try again.")


def _duration(seconds: float) -> str:
    return f"{seconds:.0f} s" if seconds < 120 else f"{seconds / 60:.0f} minutes"


def _error_text(response: httpx.Response) -> str:
    try:
        error = response.json().get("error")
    except (ValueError, AttributeError):
        error = None
    return str(error)[:300] if error else "no details"

"""One JSON call to a model service, shared by the engines that use an API key.

Errors name the service and the status only: httpx's own messages and the service's error text are
never passed on, so neither the key (in the request headers) nor any prompt text can reach a job's
error or the log.
"""
import email.utils
import logging
import re
import time
from collections.abc import Callable
from datetime import UTC, datetime

import httpx

from meetingnotes.engines import EngineError

log = logging.getLogger(__name__)

# One retry after a 429, and only when the service asks for a wait no longer than this.
MAX_RETRY_WAIT_S = 30.0
DEFAULT_RETRY_WAIT_S = 2.0
# Words in one case joined by _ . or -, as error codes are; anything else could be a token.
_SAFE_CODE = re.compile(r"^(?:[a-z]+(?:[_.\-][a-z0-9]+)*|[A-Z]+(?:[_.\-][A-Z0-9]+)*)$")
MAX_RESPONSE_BYTES = 4 * 2**20
_TOO_LONG = re.compile(
    r"context.length|context.window|maximum context|prompt is too long|too many (input )?tokens"
    r"|input is too long|reduce the length|available context size",
    re.IGNORECASE,
)


def retry_wait(response: httpx.Response) -> float | None:
    """Seconds the service asks to wait, from Retry-After (seconds or an HTTP date)."""
    value = response.headers.get("retry-after", "").strip()
    if not value:
        return DEFAULT_RETRY_WAIT_S
    try:
        return max(float(value), 0.0)
    except ValueError:
        pass
    try:
        when = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return max((when - datetime.now(UTC)).total_seconds(), 0.0)


def post_json(
    client: httpx.Client,
    url: str,
    *,
    headers: dict[str, str],
    body: dict,
    timeout: httpx.Timeout,
    provider: str,
    sleep: Callable[[float], None] = time.sleep,
    waits: bool = True,
) -> httpx.Response:
    """With waits, a 429 is tried once more when the service says to try again soon."""
    for attempt in range(2):
        try:
            response = _send(client, "POST", url, headers, body, timeout, provider)
        except httpx.HTTPError as exc:
            raise _failed(exc, timeout, provider) from None
        if response.status_code == 429 and attempt == 0 and waits:
            wait = retry_wait(response)
            if wait is not None and wait <= MAX_RETRY_WAIT_S:
                log.info("%s rate limit: retrying once in %.1f s", provider, wait)
                sleep(wait)
                continue
        return response
    return response


def get_json(
    client: httpx.Client, url: str, *, headers: dict[str, str], timeout: httpx.Timeout, provider: str
) -> httpx.Response:
    try:
        return _send(client, "GET", url, headers, None, timeout, provider)
    except httpx.HTTPError as exc:
        raise _failed(exc, timeout, provider) from None


def _failed(exc: httpx.HTTPError, timeout: httpx.Timeout, provider: str) -> EngineError:
    if isinstance(exc, httpx.ConnectError):
        return EngineError(f"{provider} could not be reached. Check the address and network.")
    if isinstance(exc, httpx.TimeoutException):
        return EngineError(f"{provider} did not answer within {timeout.read:.0f} s")
    return EngineError(f"{provider} request failed: {type(exc).__name__}")


def _send(
    client: httpx.Client,
    method: str,
    url: str,
    headers: dict[str, str],
    body: dict | None,
    timeout: httpx.Timeout,
    provider: str,
) -> httpx.Response:
    """The answer, read up to MAX_RESPONSE_BYTES (after decompression); a larger one is not kept."""
    request = client.build_request(method, url, json=body, headers=headers, timeout=timeout)
    response = client.send(request, stream=True)
    try:
        declared = response.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > MAX_RESPONSE_BYTES:
            raise _too_large(provider, response)
        chunks, size = [], 0
        for chunk in response.iter_bytes():
            size += len(chunk)
            if size > MAX_RESPONSE_BYTES:
                raise _too_large(provider, response)
            chunks.append(chunk)
    finally:
        response.close()
    # Already decoded: the copy must not claim an encoding or the original length.
    dropped = ("content-encoding", "content-length")
    kept = [(k, v) for k, v in response.headers.multi_items() if k not in dropped]
    return httpx.Response(response.status_code, headers=kept, content=b"".join(chunks), request=request)


def _too_large(provider: str, response: httpx.Response) -> EngineError:
    log.warning(
        "%s answer over %d bytes (HTTP %d), not read", provider, MAX_RESPONSE_BYTES, response.status_code
    )
    limit = MAX_RESPONSE_BYTES // 2**20
    return EngineError(f"{provider} sent an answer larger than {limit} MB; it was not read")


def error_code(response: httpx.Response, key: str | None = None) -> str | None:
    """The service's error code or type, only when it is plainly an identifier such as
    invalid_api_key; never its message, and nothing that holds the key or looks like a token."""
    error = _error(response)
    for name in ("code", "type"):
        value = error.get(name)
        if isinstance(value, str) and _safe_code(value, key):
            return value
    return None


def _safe_code(value: str, key: str | None) -> bool:
    if len(value) > 40 or not _SAFE_CODE.match(value) or sum(c.isdigit() for c in value) > 3:
        return False
    if any(len(part) > 24 for part in re.split(r"[_.\-]", value)):
        return False
    if key and (value.lower() in key.lower() or key.lower() in value.lower()):
        return False
    return True


def is_too_long(response: httpx.Response) -> bool:
    """The service refused the input as longer than the model's context. Read here, never passed on."""
    error = _error(response)
    text = " ".join(str(error.get(k, "")) for k in ("code", "type", "message"))
    return bool(_TOO_LONG.search(text))


def needs_credit(response: httpx.Response) -> bool:
    """The account has no credit left: HTTP 402, or OpenAI's code on a 429."""
    return response.status_code == 402 or "insufficient_quota" in _codes(response)


def lacks_permission(response: httpx.Response) -> bool:
    """The key is good, but was made without the right to do this. OpenAI can say so with a 401 too."""
    message = _error(response).get("message")
    return isinstance(message, str) and "insufficient permissions" in message.lower()


def over_minute_limit(response: httpx.Response) -> bool:
    """One request alone is over the plan's tokens per minute, which Groq answers with a 413."""
    return response.status_code == 413 and "rate_limit_exceeded" in _codes(response)


def _codes(response: httpx.Response) -> tuple[object, object]:
    error = _error(response)
    return error.get("code"), error.get("type")


def wants_completion_tokens(response: httpx.Response) -> bool:
    """A 400 saying max_tokens is not supported here and max_completion_tokens is wanted instead."""
    error = _error(response)
    text = " ".join(str(error.get(k, "")) for k in ("code", "message")).lower()
    if "max_completion_tokens" in text:
        return True
    return error.get("param") == "max_tokens" and ("unsupported" in text or "not supported" in text)


def _error(response: httpx.Response) -> dict:
    try:
        data = response.json()
    except ValueError:
        return {}
    error = data.get("error") if isinstance(data, dict) else None
    if isinstance(error, dict):
        return error
    if isinstance(error, str):
        return {"message": error}
    return {}


def status_text(response: httpx.Response, key: str | None = None) -> str:
    code = error_code(response, key)
    return f"HTTP {response.status_code}" + (f" ({code})" if code else "")

"""Summaries through any OpenAI-compatible chat completions API: a hosted service or a local server."""
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx

from meetingnotes.core.prices import (
    OPENAI_HOST,
    OPENAI_PRICES,
    OPENROUTER_HOST,
    CallUsage,
    CostBasis,
    Tokens,
    amount,
    cost,
    count,
)
from meetingnotes.core.text_size import text_size
from meetingnotes.engines import (
    AnswerCutOff,
    EngineConfigError,
    EngineError,
    KeyRefused,
    TextTooLong,
    catalog,
    report_usage,
    without_thoughts,
)
from meetingnotes.engines.catalog import ModelChoice
from meetingnotes.engines.httpcall import (
    get_json,
    is_too_long,
    lacks_permission,
    needs_credit,
    over_minute_limit,
    post_json,
    status_text,
    wants_completion_tokens,
)
from meetingnotes.engines.ollama import MIN_NUM_CTX, input_chars, is_loopback_host, tokens_left

log = logging.getLogger(__name__)

# Hosts whose models refuse max_tokens and want max_completion_tokens, learnt from a 400 this run.
COMPLETION_TOKEN_HOSTS: set[str] = set()
# How a service refuses a limit over what the model writes, the credit left or the tokens per minute.
# OpenRouter has no provider (404) when none writes that much.
REFUSES_THE_LIMIT = (400, 402, 404, 413, 422, 429)
# Most models write this much, and the older ones the least.
LONG_ANSWER_TOKENS = 32_768
SHORT_ANSWER_TOKENS = 4096


@dataclass(frozen=True)
class Endpoint:
    url: str
    host: str
    is_local: bool
    # scheme://host:port, what a stored key and a queued job are tied to.
    origin: str


def check_base_url(url: str) -> Endpoint:
    """The service's base URL, such as https://api.example.com/v1. Errors name the host at most: a
    URL can hold a key."""
    parts = urlsplit(url.strip())
    if parts.scheme not in ("http", "https"):
        raise EngineConfigError("The service address must start with https:// (or http:// on this PC)")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise EngineConfigError("The service address must not contain a user name, password or key")
    if parts.query or parts.fragment:
        raise EngineConfigError("The service address must not have a query (?...) or a fragment (#...)")
    host = (parts.hostname or "").lower()
    if not host:
        raise EngineConfigError("The service address has no host name")
    try:
        port = parts.port
    except ValueError:
        raise EngineConfigError(f"The service address for {host} has an invalid port") from None
    local = is_loopback_host(host)
    if parts.scheme != "https" and not local:
        raise EngineConfigError(
            f"The service address for {host} must use https://; plain http is only allowed on this PC"
        )
    origin = origin_of(parts.scheme, host, port)
    return Endpoint(f"{parts.scheme}://{parts.netloc}{parts.path}".rstrip("/"), host, local, origin)


def origin_of(scheme: str, host: str, port: int | None) -> str:
    if port is None:
        port = 443 if scheme == "https" else 80
    return f"{scheme}://{f'[{host}]' if ':' in host else host}:{port}"


class OpenAICompatibleEngine:
    name = "openai"

    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: str | None,
        *,
        display_name: str = "",
        context_tokens: int = 32768,
        timeout_s: float = 600.0,
        client: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not base_url.strip():
            raise EngineConfigError("No service address is set.")
        if context_tokens < MIN_NUM_CTX:
            raise EngineConfigError(f"The context size must be at least {MIN_NUM_CTX} tokens.")
        endpoint = check_base_url(base_url)
        self.base_url = endpoint.url
        self.host = endpoint.host
        self.is_local = endpoint.is_local
        self._origin = endpoint.origin
        self._cloud_check = catalog.CloudCheck()
        self.provider = display_name.strip() or self.host
        self.model = model.strip()
        self.context_tokens = context_tokens
        self.max_input_chars = input_chars(context_tokens)
        self._key = (api_key or "").strip() or None
        self._timeout = httpx.Timeout(timeout_s, connect=10.0)
        self._sleep = sleep
        self.on_usage: Callable[[CallUsage], None] | None = None
        # A local server is never reached through a proxy; a hosted one may need the PC's proxy.
        self._client = client or httpx.Client(timeout=self._timeout, trust_env=not self.is_local)

    def input_limit(self, max_output_tokens: int | None = None) -> int:
        return input_chars(self.context_tokens, max_output_tokens)

    def complete(
        self, system: str, user: str, *, max_output_tokens: int | None = None, room: int | None = None
    ) -> str:
        if not self.model:
            raise EngineError(f"No model is chosen for {self.provider}.")
        if self._key is None and not self.is_local:
            raise EngineError(f"No API key is set for {self.provider}. Add it in settings.")
        size = text_size(system, user)
        fits = self.input_limit(room if max_output_tokens is None else max_output_tokens)
        if size > fits:
            raise EngineError(f"Input counts as {size} chars, over this engine's limit of {fits}")
        if self.is_local:
            # Ollama answers at an OpenAI-style address too.
            self._cloud_check.refuse(self._client, self._origin, self.model)
        body: dict = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "stream": False,
        }
        started = time.monotonic()
        if room is None or max_output_tokens is not None:
            response = self._ask(body, max_output_tokens)
        else:
            response = self._ask_with_room(body, room, tokens_left(self.context_tokens, size))
        self._check_status(response)
        report_usage(self.on_usage, lambda: self._usage(response))
        text = self._parse(response)
        log.info(
            "openai-compatible call to %s done: %d chars in, %d chars out, %.1f s",
            self.host, len(system) + len(user), len(text), time.monotonic() - started,
        )
        return text

    def _ask_with_room(self, body: dict, room: int, left: int) -> httpx.Response:
        """A limit is always named, since some services stop at about 1,000 tokens without one. One that is
        refused is lowered. The service has then written nothing, so no answer is paid for twice."""
        first = min(left, max(room, LONG_ANSWER_TOKENS))
        response = self._ask(body, first)
        lower = sorted({room, min(room, SHORT_ANSWER_TOKENS)} - {first}, reverse=True)
        for limit in lower:
            # A smaller limit does not help an account without credit, which OpenAI says with a 429.
            refused = response.status_code
            if refused not in REFUSES_THE_LIMIT or (refused == 429 and needs_credit(response)):
                break
            log.info("%s refused with HTTP %d; retrying with a lower limit", self.host, refused)
            # The last may be the only one a small plan allows, so it can wait for the next minute.
            response = self._ask(body, limit, waits=limit == lower[-1])
        return response

    def _ask(self, body: dict, max_output_tokens: int | None, *, waits: bool = True) -> httpx.Response:
        headers = self._headers()
        if max_output_tokens is not None:
            field = "max_completion_tokens" if self.host in COMPLETION_TOKEN_HOSTS else "max_tokens"
            body = {**body, field: max_output_tokens}
        response = self._post(headers, body, waits)
        if response.status_code == 400 and "max_tokens" in body and wants_completion_tokens(response):
            log.info("%s wants max_completion_tokens; retrying once with it", self.host)
            COMPLETION_TOKEN_HOSTS.add(self.host)
            body["max_completion_tokens"] = body.pop("max_tokens")
            response = self._post(headers, body, waits)
        return response

    def models(self) -> list[ModelChoice]:
        """The models the service offers this key, as it lists them. Sends the key and nothing else."""
        if self._key is None and not self.is_local:
            raise EngineError(f"No API key is set for {self.provider}. Add it in settings.")
        # OpenRouter's plain list is public, so it would say nothing about the key.
        path = "/models/user" if self.host == OPENROUTER_HOST else "/models"
        response = get_json(
            self._client,
            f"{self.base_url}{path}",
            headers=self._headers(),
            timeout=self._timeout,
            provider=self.provider,
        )
        status = response.status_code
        if status != 200:
            shown = status_text(response, self._key)
            log.warning("model list of %s failed: %s", self.host, shown)
            if status == 401 and not lacks_permission(response):
                raise KeyRefused(f"{self.provider}: the key was refused ({shown}). Check the key.")
            if status in (401, 403):
                raise EngineError(f"{self.provider} does not let this key list the models ({shown}).")
            if status == 404:
                raise EngineError(f"{self.provider} has no list of models at this address (HTTP 404).")
            raise EngineError(f"{self.provider} returned {shown}")
        try:
            data = response.json()
        except ValueError:
            raise EngineError(f"{self.provider} sent a response that is not JSON") from None
        items = data.get("data") if isinstance(data, dict) else data
        if not isinstance(items, list):
            raise EngineError(f"{self.provider} sent an unexpected response")
        models = catalog.from_openai_list(items, self.host)
        return [m for m in models if not (self.is_local and catalog.is_ollama_cloud(m.id))]

    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "application/json"}
        if self._key:
            headers["Authorization"] = f"Bearer {self._key}"
        return headers

    def _post(self, headers: dict[str, str], body: dict, waits: bool) -> httpx.Response:
        return post_json(
            self._client,
            f"{self.base_url}/chat/completions",
            headers=headers,
            body=body,
            timeout=self._timeout,
            provider=self.provider,
            sleep=self._sleep,
            waits=waits,
        )

    def _check_status(self, response: httpx.Response) -> None:
        status = response.status_code
        if status == 200:
            return
        shown = status_text(response, self._key)
        log.warning("openai-compatible call to %s failed: %s", self.host, shown)
        if status in (401, 403):
            refused = KeyRefused if status == 401 else EngineError
            raise refused(
                f"{self.provider}: the key was refused ({shown}). Check the key in settings."
            )
        if status == 404:
            raise EngineError(
                f"{self.provider} does not know the model {self.model}, or the address is wrong (HTTP 404)."
            )
        if needs_credit(response):
            raise EngineError(
                f"{self.provider}: there is no credit left on this account ({shown}). Add credit on the"
                " service's billing page."
            )
        if over_minute_limit(response):
            raise EngineError(
                f"{self.provider}: this text is over what your plan allows per minute ({shown}). Choose"
                " another model, or a paid plan at the service."
            )
        if status == 429:
            raise EngineError(
                f"{self.provider}: rate limit or quota reached ({shown}). Try again later."
            )
        if status == 413 or (status == 400 and is_too_long(response)):
            raise TextTooLong(
                f"The text is too long for this model at {self.provider}. Set the engine's context size"
                " to the model's real one."
            )
        raise EngineError(f"{self.provider} returned {shown}")

    def _usage(self, response: httpx.Response) -> CallUsage:
        try:
            data = response.json()
        except ValueError:
            data = None
        data = data if isinstance(data, dict) else {}
        used = data.get("usage")
        used = used if isinstance(used, dict) else {}
        prompt, output = count(used.get("prompt_tokens")), count(used.get("completion_tokens"))
        price, basis = self._cost(data, used, prompt, output)
        return CallUsage(self.model, prompt, output, price, basis)

    def _cost(
        self, data: dict, used: dict, prompt: int | None, output: int | None
    ) -> tuple[float | None, CostBasis]:
        if self.is_local:
            return 0.0, "local"
        price: float | None = None
        if self.host == OPENROUTER_HOST:
            # It answers with what it charged, in credits of one US dollar. With the person's own key at
            # the model's maker, that maker's bill comes on top.
            price = amount(used.get("cost"))
            if price is not None and used.get("is_byok"):
                details = used.get("cost_details")
                details = details if isinstance(details, dict) else {}
                upstream = amount(details.get("upstream_inference_cost"))
                price = None if upstream is None else price + upstream
            return price, "unknown" if price is None else "reported"
        # The list holds the standard prices; a faster or slower tier has its own.
        standard = data.get("service_tier") in (None, "default", "standard")
        if self.host == OPENAI_HOST and standard and prompt is not None and output is not None:
            details = used.get("prompt_tokens_details")
            details = details if isinstance(details, dict) else {}
            cached = min(count(details.get("cached_tokens")) or 0, prompt)
            written = min(count(details.get("cache_write_tokens")) or 0, prompt - cached)
            price = cost(
                OPENAI_PRICES, [Tokens(self.model, prompt - cached - written, output, cached, written)]
            )
        return price, "unknown" if price is None else "list"

    def _parse(self, response: httpx.Response) -> str:
        try:
            data = response.json()
        except ValueError:
            raise EngineError(f"{self.provider} sent a response that is not JSON") from None
        choices = data.get("choices") if isinstance(data, dict) else None
        choice = choices[0] if isinstance(choices, list) and choices else None
        if not isinstance(choice, dict):
            raise EngineError(f"{self.provider} sent an unexpected response")
        finish = choice.get("finish_reason")
        if finish == "length":
            raise AnswerCutOff(self.provider)
        if finish == "content_filter":
            raise EngineError(f"{self.provider} withheld the answer (content filter)")
        message = choice.get("message")
        message = message if isinstance(message, dict) else {}
        refusal = message.get("refusal")
        if isinstance(refusal, str) and refusal.strip():
            # Its text is not passed on: it can quote the request.
            raise EngineError(f"{self.provider} declined to answer this request (refusal)")
        text = without_thoughts(_text(message.get("content")))
        if not text:
            raise EngineError(f"{self.provider} returned an empty answer")
        return text


def _text(content: object) -> str:
    # Some servers send the content as a list of parts.
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = [p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text"]
        return "\n\n".join(p.strip() for p in parts if isinstance(p, str) and p.strip())
    return ""

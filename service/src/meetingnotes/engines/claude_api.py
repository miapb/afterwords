"""Summaries through the Anthropic Messages API with the person's own API key, using the official SDK."""
import logging
import re
import time
from collections.abc import Callable
from typing import Any

from meetingnotes.core.prices import CLAUDE_PRICES, CallUsage, Tokens, cost
from meetingnotes.core.text_size import text_size
from meetingnotes.engines import AnswerCutOff, EngineError, KeyRefused, report_usage
from meetingnotes.engines.catalog import ModelChoice, ModelOffer

log = logging.getLogger(__name__)

# 200k-token context at ~3 chars per token, minus room for the answer.
MAX_INPUT_CHARS = 450_000
API_BASE_URL = "https://api.anthropic.com"
API_HOST = "api.anthropic.com"
DEFAULT_MODEL = "claude-sonnet-5-6"
# Models with a newer one of the same kind, at the same price per token, that takes the same request.
# Settings keep the model they were saved with, so the newer one is offered, never switched to.
SUCCESSORS = {
    "claude-sonnet-5-5": ModelOffer("claude-sonnet-5-6", "Sonnet 5.6", "Sonnet 5.5"),
}
PROVIDER = "Claude (API key)"
INSTALL_COMMAND = "uv sync --extra claude-api"
NOT_INSTALLED = "The Claude API-key engine is not installed in this app (the anthropic package is missing)."
# Streamed, so a long answer cannot hit the HTTP timeout; thinking shares this room with the answer.
MAX_TOKENS = 64000
EFFORT = "high"
MAX_RETRIES = 2
# On a refusal the API re-runs the request on a fallback model it picks by the refusal's category.
FALLBACK_BETA = "server-side-fallback-2026-07-01"
_TOO_LONG = re.compile(r"prompt is too long|too many (input )?tokens|context window", re.IGNORECASE)
_NO_CREDIT = re.compile(r"credit balance", re.IGNORECASE)
_SPEND_LIMIT = re.compile(r"specified API usage limits", re.IGNORECASE)
# What the API asks for when a key belongs to the whole organization instead of one workspace.
_NEEDS_WORKSPACE = "anthropic-workspace-id"
_CATEGORY = re.compile(r"^[a-z_]{1,40}$")


def load_sdk() -> Any:
    try:
        import anthropic
    except ImportError:
        raise EngineError(NOT_INSTALLED) from None
    # The SDK's debug log holds the request body, so the prompt; keep it quiet whatever ANTHROPIC_LOG says.
    logging.getLogger("anthropic").setLevel(logging.INFO)
    return anthropic


class ClaudeApiEngine:
    name = "claude_api"
    is_local = False
    host = API_HOST
    provider = PROVIDER
    max_input_chars = MAX_INPUT_CHARS

    def __init__(
        self,
        model: str,
        api_key: str | None,
        *,
        timeout_s: float = 600.0,
        max_retries: int = MAX_RETRIES,
        fallback: bool = True,
        http_client: Any = None,
    ) -> None:
        self.model = model.strip() or DEFAULT_MODEL
        self._key = (api_key or "").strip() or None
        self._timeout_s = timeout_s
        self._max_retries = max_retries
        self._fallback = fallback
        self._http_client = http_client
        self.on_usage: Callable[[CallUsage], None] | None = None

    def input_limit(self, max_output_tokens: int | None = None) -> int:
        return self.max_input_chars

    def client(self) -> Any:
        sdk = load_sdk()
        # base_url is explicit so ANTHROPIC_BASE_URL cannot send the key elsewhere; the SDK's own
        # client follows redirects, ours does not.
        http_client = self._http_client or sdk.DefaultHttpxClient(follow_redirects=False)
        return sdk.Anthropic(
            api_key=self._key,
            base_url=API_BASE_URL,
            timeout=sdk.Timeout(self._timeout_s, connect=10.0),
            max_retries=self._max_retries,
            http_client=http_client,
            open_telemetry=False,
        )

    def models(self) -> list[ModelChoice]:
        """The models this key can use that take the request complete() sends. Sends the key and nothing
        else."""
        if self._key is None:
            raise EngineError("No Claude API key is set. Add it in settings.")
        sdk = load_sdk()
        try:
            listed = list(self.client().models.list(limit=100))
        except sdk.AnthropicError as exc:
            raise _error(sdk, exc, self.model) from None
        return [
            ModelChoice(
                id=info.id,
                name=info.display_name or info.id,
                context_tokens=info.max_input_tokens,
                recommended=info.id == DEFAULT_MODEL,
            )
            for info in listed
            if info.lifecycle != "retired" and _takes_our_request(info.capabilities)
        ]

    def complete(
        self, system: str, user: str, *, max_output_tokens: int | None = None, room: int | None = None
    ) -> str:
        if self._key is None:
            raise EngineError("No Claude API key is set. Add it in settings.")
        size = text_size(system, user)
        if size > self.max_input_chars:
            limit = self.max_input_chars
            raise EngineError(f"Input counts as {size} chars, over this engine's limit of {limit}")
        sdk = load_sdk()
        fallback = {"betas": [FALLBACK_BETA], "fallbacks": "default"} if self._fallback else {}
        started = time.monotonic()
        try:
            with self.client().beta.messages.stream(
                model=self.model,
                max_tokens=MAX_TOKENS,
                system=system,
                messages=[{"role": "user", "content": user}],
                thinking={"type": "adaptive"},
                output_config={"effort": EFFORT},
                **fallback,
            ) as stream:
                message = stream.get_final_message()
        except sdk.AnthropicError as exc:
            raise _error(sdk, exc, self.model) from None
        report_usage(self.on_usage, lambda: _usage(message))
        text = _answer(message)
        if any(getattr(i, "type", None) == "fallback_message" for i in message.usage.iterations or []):
            log.info("claude api answer came from the fallback model %s", message.model)
        elapsed = time.monotonic() - started
        chars_in = len(system) + len(user)
        log.info("claude api call done: %d chars in, %d chars out, %.1f s", chars_in, len(text), elapsed)
        return text


def _usage(message: Any) -> CallUsage:
    used = message.usage
    # With a fallback the usage itself covers only the last model asked; the list covers every one.
    parts = [i for i in used.iterations or [] if i.type in ("message", "fallback_message")] or [used]
    answers = [
        Tokens(
            model=getattr(part, "model", None) or message.model,
            input=part.input_tokens,
            output=part.output_tokens,
            cached=part.cache_read_input_tokens or 0,
            cache_write=part.cache_creation_input_tokens or 0,
        )
        for part in parts
    ]
    price = cost(CLAUDE_PRICES, answers)
    if price is not None and used.inference_geo == "us":
        # A workspace can be set to stay in the US, which costs a tenth more.
        price *= 1.1
    return CallUsage(
        message.model,
        sum(a.prompt for a in answers),
        sum(a.output for a in answers),
        price,
        "unknown" if price is None else "list",
    )


def _error(sdk: Any, exc: Exception, model: str) -> EngineError:
    """Our own sentence for an SDK error. The SDK's text can hold the request or the service's answer,
    so it is never passed on."""
    status = getattr(exc, "status_code", None)
    log.warning("claude api call failed: %s%s", type(exc).__name__, f" (HTTP {status})" if status else "")
    if isinstance(exc, sdk.AuthenticationError):
        return KeyRefused("Claude: the key was refused (HTTP 401). Check the API key in settings.")
    if isinstance(exc, sdk.PermissionDeniedError):
        return EngineError("Claude: the key was refused for this request (HTTP 403).")
    if isinstance(exc, sdk.PaymentRequiredError):
        return EngineError("Claude refused the call because of billing on this API key (HTTP 402).")
    if isinstance(exc, sdk.NotFoundError):
        return EngineError(f"Claude does not know the model {model}, or this key cannot use it (HTTP 404).")
    if isinstance(exc, sdk.ContentTooLargeError):
        return EngineError("The text is too long for this Claude model (HTTP 413).")
    if isinstance(exc, sdk.RateLimitError):
        return EngineError("Claude rate limit or spend limit reached (HTTP 429). Try again later.")
    if isinstance(exc, sdk.BadRequestError):
        message = _message(exc)
        if _TOO_LONG.search(message):
            return EngineError("The text is too long for this Claude model.")
        if _NO_CREDIT.search(message):
            return EngineError(
                "Claude: there is no credit left on this API account. Buy credits in the Claude Console."
                " A Claude subscription does not cover API use."
            )
        if _SPEND_LIMIT.search(message):
            return EngineError("Claude: the spend limit set in the Claude Console is reached.")
        if _NEEDS_WORKSPACE in message:
            return EngineError(
                "Claude: this key is for a whole organization. Create a key whose scope is one workspace."
            )
        return EngineError("Claude refused the request as invalid (HTTP 400).")
    if isinstance(exc, sdk.InternalServerError):
        return EngineError(f"Claude is overloaded or failed (HTTP {status}). Try again later.")
    if isinstance(exc, sdk.APIStatusError):
        return EngineError(f"Claude returned HTTP {status}.")
    if isinstance(exc, sdk.APITimeoutError):
        return EngineError("Claude did not answer in time.")
    if isinstance(exc, sdk.APIConnectionError):
        return EngineError("Claude could not be reached. Check the network.")
    return EngineError(f"Claude call failed: {type(exc).__name__}")


def _takes_our_request(capabilities: Any) -> bool:
    """Adaptive thinking and the effort level; a model that does not say is kept."""
    if capabilities is None:
        return True
    return capabilities.thinking.types.adaptive.supported and getattr(capabilities.effort, EFFORT).supported


def _message(exc: Exception) -> str:
    # Read only to recognise a known problem; never passed on.
    body = getattr(exc, "body", None)
    error = body.get("error") if isinstance(body, dict) else None
    message = error.get("message") if isinstance(error, dict) else None
    return message if isinstance(message, str) else ""


def _answer(message: Any) -> str:
    if message.stop_reason == "refusal":
        details = getattr(message, "stop_details", None)
        category = getattr(details, "category", None)
        shown = f", {category}" if isinstance(category, str) and _CATEGORY.match(category) else ""
        raise EngineError(f"Claude declined to answer this request (refusal{shown}).")
    if message.stop_reason == "max_tokens":
        raise AnswerCutOff("Claude")
    parts = [block.text for block in message.content if getattr(block, "type", None) == "text"]
    text = "\n\n".join(p.strip() for p in parts if p.strip())
    if not text:
        raise EngineError("Claude returned an empty answer")
    return text

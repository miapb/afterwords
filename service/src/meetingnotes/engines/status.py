"""The summary engines: what each is called, where it sends the text, and whether it can run now.
Only servers on this PC are contacted; a hosted service is reached only by an explicit test."""
import dataclasses
import importlib.util
import logging
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import httpx

from meetingnotes import runtime
from meetingnotes.config import Settings, data_dir
from meetingnotes.engines import AnswerCutOff, EngineConfigError, EngineError, KeyRefused, get_engine
from meetingnotes.engines import keys as engine_keys
from meetingnotes.engines import local as local_model
from meetingnotes.engines.catalog import ModelOffer, cloud_refusal, is_ollama_cloud
from meetingnotes.engines.claude_api import API_HOST, INSTALL_COMMAND, MAX_INPUT_CHARS, SUCCESSORS
from meetingnotes.engines.claude_api import PROVIDER as CLAUDE_API_PROVIDER
from meetingnotes.engines.ollama import check_loopback_url
from meetingnotes.engines.ollama import input_chars as ollama_input_chars
from meetingnotes.engines.openai_compat import Endpoint, check_base_url, origin_of
from meetingnotes.models import ENGINE_NAMES
from meetingnotes.ports import HeavyEngine

log = logging.getLogger(__name__)

# The interface's names for the engines.
ENGINE_LABELS = {"ollama": "free", "claude_api": "fast", "openai": "custom", "local": "built_in"}
PROBE_TIMEOUT_S = 2.0
# Per call and for the whole test.
TEST_TIMEOUT_S = 30.0
# The model on this PC is loaded for a test first.
LOCAL_TEST_TIMEOUT_S = 300.0
# A fixed prompt with no user text, so a test sends nothing of the person's.
TEST_SYSTEM = "You are a connection test. Answer with one word."
TEST_USER = "Reply with the word OK."
TEST_OUTPUT_TOKENS = 64
# PATCH /engines/{name} and `engines set`: the fields and the settings they change, per engine.
SETTING_FIELDS: dict[str, dict[str, str]] = {
    "ollama": {"model": "ollama_model", "context_tokens": "ollama_num_ctx"},
    "claude_api": {"model": "claude_api_model", "declined_model": "claude_api_declined_model"},
    "openai": {
        "model": "openai_model",
        "base_url": "openai_base_url",
        "display_name": "openai_name",
        "context_tokens": "openai_context_tokens",
    },
    "local": {},
}
CONTEXT_TOKENS = {
    "ollama": lambda s: s.ollama_num_ctx,
    "openai": lambda s: s.openai_context_tokens,
}
KEY_CHECKED_LATER = "Test checks the key and your credit."
KEY_REFUSED = "The key was refused. Check it and save a new one, or press Test if this one should work."


@dataclass(frozen=True)
class EngineStatus:
    name: str
    label: str
    is_local: bool
    model: str
    usable: bool
    reason: str | None = None
    note: str | None = None
    # A command that fixes the reason, for the CLI and for people who want it; never in the sentence.
    hint: str | None = None
    display_name: str = ""
    # Who gets the text: "this PC", or the service and its host.
    destination: str = "this PC"
    host: str | None = None
    uses_key: bool = False
    key_set: bool = False
    key_from_env: bool = False
    base_url: str | None = None
    context_tokens: int | None = None
    # The key comes from the environment and the person has not chosen this engine in the app yet.
    needs_choice: bool = False
    # False: the engine cannot be set up here, as its library is not in this app or the PC has too little memory.
    included: bool = True
    # A newer model to offer instead of the one in use.
    offer: ModelOffer | None = None


@dataclass(frozen=True)
class TestResult:
    ok: bool
    reason: str | None
    elapsed_ms: int


class OllamaUnreachable(Exception):
    pass


def openai_endpoint(settings: Settings) -> Endpoint | None:
    try:
        return check_base_url(settings.openai_base_url) if settings.openai_base_url.strip() else None
    except EngineConfigError:
        return None


def is_local(settings: Settings, name: str) -> bool:
    """Whether the engine keeps the text on this PC, from the settings now."""
    if name in ("ollama", "local"):
        return True
    if name == "openai":
        endpoint = openai_endpoint(settings)
        return endpoint is not None and endpoint.is_local
    return False


def display_name(settings: Settings, name: str) -> str:
    if name == "ollama":
        return "Ollama on this PC"
    if name == "claude_api":
        return CLAUDE_API_PROVIDER
    if name == "local":
        return local_model.DISPLAY_NAME
    endpoint = openai_endpoint(settings)
    return settings.openai_name.strip() or (endpoint.host if endpoint else "OpenAI-compatible service")


def destination(settings: Settings, name: str) -> tuple[str, str | None]:
    """Who receives the text, in words, and the host it goes to."""
    if name in ("ollama", "local"):
        return "this PC", None
    if name == "claude_api":
        return f"Anthropic ({API_HOST})", API_HOST
    endpoint = openai_endpoint(settings)
    if endpoint is None:
        return "an OpenAI-compatible service (no address set)", None
    if endpoint.is_local:
        return f"this PC ({endpoint.host})", endpoint.host
    shown = settings.openai_name.strip()
    return (f"{shown} ({endpoint.host})" if shown else endpoint.host), endpoint.host


def went_to(stored: str | None, host: str) -> bool:
    """Whether what destination() said when a text was written names this host. The name before it is the
    person's own and can change; nothing stored (an older version, or edited by hand) is not known."""
    return stored is not None and (stored == host or stored.endswith(f" ({host})"))


def destination_key(settings: Settings, name: str) -> str:
    """Where the engine sends the text now, as scheme://host:port, for fixing it on a queued job."""
    if name == "claude_api":
        return f"https://{API_HOST}:443"
    if name == "openai":
        endpoint = openai_endpoint(settings)
        return endpoint.origin if endpoint else ""
    if name == "local":
        return "this-pc"
    try:
        parts = urlsplit(check_loopback_url(settings.ollama_url))
        return origin_of(parts.scheme, parts.hostname or "", parts.port)
    except (EngineConfigError, ValueError):
        return ""


def with_context_size(settings: Settings, updates: dict) -> dict:
    """The updates, with the standard context size when they move the OpenAI-compatible engine to another
    service without giving one: the old service's size says nothing about the new one's models."""
    size = "openai_context_tokens"
    before = destination_key(settings, "openai")
    if not before or "openai_base_url" not in updates or size in updates:
        return updates
    if destination_key(dataclasses.replace(settings, **updates), "openai") == before:
        return updates
    return {**updates, size: Settings.openai_context_tokens}


def input_limit(settings: Settings, name: str, max_output_tokens: int | None = None) -> int:
    """What the engine would accept, from the settings alone, as its input_limit says."""
    if name == "ollama":
        return ollama_input_chars(settings.ollama_num_ctx, max_output_tokens)
    if name == "openai":
        return ollama_input_chars(settings.openai_context_tokens, max_output_tokens)
    if name == "local":
        return ollama_input_chars(local_model.CONTEXT_TOKENS, max_output_tokens)
    return MAX_INPUT_CHARS


def engine_model(settings: Settings, name: str) -> str:
    models = {
        "ollama": settings.ollama_model,
        "claude_api": settings.claude_api_model,
        "openai": settings.openai_model,
        "local": local_model.MODEL_NAME,
    }
    return models[name].strip()


def ollama_models(base_url: str) -> list[str]:
    try:
        # trust_env=False: never through a proxy.
        with httpx.Client(timeout=PROBE_TIMEOUT_S, trust_env=False) as client:
            response = client.get(f"{base_url}/api/tags")
            response.raise_for_status()
            return [m.get("name", "") for m in response.json().get("models", [])]
    except (httpx.HTTPError, ValueError, AttributeError) as exc:
        raise OllamaUnreachable(type(exc).__name__) from None


def local_server_reachable(base_url: str) -> bool:
    """A local OpenAI-compatible server answers its model list (any answer below 500, also 401). Never
    used for a hosted service, and never with the key."""
    try:
        with httpx.Client(timeout=PROBE_TIMEOUT_S, trust_env=False) as client:
            return client.get(f"{base_url}/models").status_code < 500
    except httpx.HTTPError:
        return False


def anthropic_sdk_installed() -> bool:
    return importlib.util.find_spec("anthropic") is not None


def included(name: str) -> bool:
    """Whether this app has the engine's library or program."""
    if name == "claude_api":
        return anthropic_sdk_installed()
    if name == "local":
        return local_model.program_path() is not None
    return True


def _status(
    settings: Settings,
    name: str,
    reason: str | None,
    note: str | None = None,
    hint: str | None = None,
    included: bool = True,
    **extra: Any,
) -> EngineStatus:
    where, host = destination(settings, name)
    return EngineStatus(
        name=name,
        label=ENGINE_LABELS[name],
        is_local=is_local(settings, name),
        model=engine_model(settings, name),
        usable=reason is None,
        reason=reason,
        note=note,
        hint=hint,
        display_name=display_name(settings, name),
        destination=where,
        host=host,
        base_url=settings.openai_base_url if name == "openai" else None,
        context_tokens=CONTEXT_TOKENS[name](settings) if name in CONTEXT_TOKENS else None,
        included=included,
        **extra,
    )


def ollama_status(settings: Settings) -> EngineStatus:
    model = settings.ollama_model.strip()
    try:
        url = check_loopback_url(settings.ollama_url)
    except EngineConfigError as exc:
        return _status(settings, "ollama", str(exc))
    if not model:
        return _status(settings, "ollama", "No Ollama model is chosen.")
    if is_ollama_cloud(model):
        return _status(settings, "ollama", cloud_refusal(model))
    try:
        names = ollama_models(url)
    except OllamaUnreachable:
        return _status(settings, "ollama", f"Ollama is not running at {url}.")
    if model not in names and f"{model}:latest" not in names:
        reason = f"The model {model} is not downloaded in Ollama yet."
        return _status(settings, "ollama", reason, hint=f"ollama pull {model}")
    return _status(settings, "ollama", None)


def model_offer(settings: Settings) -> ModelOffer | None:
    offer = SUCCESSORS.get(engine_model(settings, "claude_api"))
    return None if offer is None or offer.model == settings.claude_api_declined_model else offer


def setting_updates(name: str, changes: dict[str, Any]) -> dict[str, Any]:
    """The settings that these fields of one engine change."""
    allowed = SETTING_FIELDS[name]
    updates = {allowed[field]: value for field, value in changes.items()}
    chosen = SUCCESSORS.get(str(updates.get("claude_api_model", "")).strip())
    if chosen is not None:
        # Picked by the person, not left over from an old default, so the newer one is not offered.
        updates.setdefault("claude_api_declined_model", chosen.model)
    return updates


def needs_choice(settings: Settings, name: str) -> bool:
    """Whether the key comes from the environment and no engine has been chosen in the app yet. Such a key
    writes no summary by itself."""
    return (
        name == "claude_api"
        and not settings.setup_done
        and engine_keys.stored_key(name, settings) is None
        and engine_keys.env_key(name) is not None
    )


def claude_api_status(settings: Settings) -> EngineStatus:
    key_set, problem = engine_keys.key_state("claude_api", settings)
    from_env = not key_set and engine_keys.env_key("claude_api") is not None
    if from_env:
        key_set, problem = True, None
    extra = {"uses_key": True, "key_set": key_set, "key_from_env": from_env}
    extra["needs_choice"] = from_env and not settings.setup_done
    if not anthropic_sdk_installed():
        reason = "The Claude API-key engine is not installed in this app."
        hint = None if runtime.installed_build() else INSTALL_COMMAND
        return _status(settings, "claude_api", reason, hint=hint, included=False, **extra)
    if problem:
        return _status(settings, "claude_api", problem, **extra)
    if not key_set:
        if os.environ.get("ANTHROPIC_API_KEY", "").strip():
            reason = "ANTHROPIC_API_KEY is set but does not look like an API key."
            return _status(settings, "claude_api", reason, **extra)
        return _status(settings, "claude_api", "No Claude API key is set.", **extra)
    if not from_env and engine_keys.was_refused("claude_api", settings):
        return _status(settings, "claude_api", KEY_REFUSED, **extra)
    return _status(settings, "claude_api", None, KEY_CHECKED_LATER, offer=model_offer(settings), **extra)


def openai_status(settings: Settings, *, probe: bool = True) -> EngineStatus:
    if not settings.openai_base_url.strip():
        return _status(settings, "openai", "No service address is set.", uses_key=True)
    try:
        endpoint = check_base_url(settings.openai_base_url)
    except EngineConfigError as exc:
        return _status(settings, "openai", str(exc), uses_key=True)
    key_set, problem = engine_keys.key_state("openai", settings)
    extra = {"uses_key": True, "key_set": key_set}
    no_model = None if settings.openai_model.strip() else "No model is chosen."
    if endpoint.is_local:
        if is_ollama_cloud(settings.openai_model):
            return _status(settings, "openai", cloud_refusal(settings.openai_model.strip()), **extra)
        # A local server often needs no key.
        if probe and not local_server_reachable(endpoint.url):
            reason = f"No server answers at {endpoint.url}. Start it and try again."
            return _status(settings, "openai", reason, **extra)
        refused = KEY_REFUSED if key_set and engine_keys.was_refused("openai", settings) else None
        return _status(settings, "openai", refused or no_model, **extra)
    # The key first: the models are listed with it.
    if problem:
        return _status(settings, "openai", problem, **extra)
    if not key_set:
        return _status(settings, "openai", f"No API key is set for {endpoint.host}.", **extra)
    if engine_keys.was_refused("openai", settings):
        return _status(settings, "openai", KEY_REFUSED, **extra)
    if no_model:
        return _status(settings, "openai", no_model, **extra)
    return _status(settings, "openai", None, KEY_CHECKED_LATER, **extra)


def local_status(settings: Settings) -> EngineStatus:
    reason = local_model.not_ready(data_dir())
    too_small = None
    if reason == local_model.NO_MODEL:
        from meetingnotes import summary_model

        too_small = summary_model.too_little_memory(summary_model.memory_bytes())
    return _status(settings, "local", too_small or reason, included=included("local") and not too_small)


def engine_status(settings: Settings, name: str) -> EngineStatus:
    if name == "ollama":
        return ollama_status(settings)
    if name == "claude_api":
        return claude_api_status(settings)
    if name == "local":
        return local_status(settings)
    return openai_status(settings)


def engine_statuses(settings: Settings) -> list[EngineStatus]:
    """The model on this PC is left out of an app without its program: it cannot be set up there."""
    return [engine_status(settings, name) for name in ENGINE_NAMES if name != "local" or included(name)]


def run_test(settings: Settings, name: str, *, hold: Callable[[], bool] | None = None) -> TestResult:
    """Send one fixed, tiny prompt, with one deadline for the whole test, retries included. The reason
    never holds a key or any text. With hold, the model on this PC makes room when it says True."""
    short = dataclasses.replace(
        settings,
        ollama_timeout_s=TEST_TIMEOUT_S,
        claude_api_timeout_s=TEST_TIMEOUT_S,
        openai_timeout_s=TEST_TIMEOUT_S,
    )
    limit_s = LOCAL_TEST_TIMEOUT_S if name == "local" else TEST_TIMEOUT_S
    started = time.monotonic()
    outcome: list[str | None] = []
    over = threading.Event()

    def stop() -> bool:
        return over.is_set() or (hold is not None and hold())

    # A daemon thread: a call that outlives the deadline is left to its own timeout, not waited for. The
    # model on this PC stops then, and its memory is free again.
    worker = threading.Thread(target=lambda: outcome.append(_try(short, name, stop)), daemon=True)
    worker.start()
    worker.join(limit_s)
    over.set()
    reason = outcome[0] if outcome else f"No answer within {limit_s:.0f} s."
    elapsed = int((time.monotonic() - started) * 1000)
    log.info("engine test %s: %s in %d ms", name, "ok" if reason is None else "failed", elapsed)
    return TestResult(reason is None, reason, elapsed)


def _try(settings: Settings, name: str, hold: Callable[[], bool]) -> str | None:
    key = engine_keys.stored_key(name, settings)
    engine = None
    try:
        engine = get_engine(name, settings)
        if isinstance(engine, HeavyEngine):
            # A summary that is being written can take longer than the person waits here.
            engine.lock_wait_s = 0
            engine.hold = hold
        engine.complete(TEST_SYSTEM, TEST_USER, max_output_tokens=TEST_OUTPUT_TOKENS)
    except AnswerCutOff:
        # A thinking model can use the small answer room up; the service did answer.
        pass
    except KeyRefused as exc:
        engine_keys.note_check(name, settings, key, works=False)
        return str(exc)
    except EngineError as exc:
        return str(exc)
    except Exception as exc:
        return f"The test failed: {type(exc).__name__}"
    finally:
        if isinstance(engine, HeavyEngine):
            engine.close()
    engine_keys.note_check(name, settings, key, works=True)
    return None

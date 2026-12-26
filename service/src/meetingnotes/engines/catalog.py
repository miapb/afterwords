"""The models a service offers, for choosing one from a list: which of them can write summaries, and which
one to suggest."""
import dataclasses
import logging
import re
from dataclasses import dataclass

import httpx

from meetingnotes.config import Settings
from meetingnotes.engines import EngineError, KeyRefused, get_engine
from meetingnotes.engines import keys as engine_keys

log = logging.getLogger(__name__)

LIST_TIMEOUT_S = 15.0
TAGS_TIMEOUT_S = 5.0
MAX_NAME_CHARS = 200
OPENAI_HOST = "api.openai.com"
# What we suggest per service, best first; only a model the service lists is suggested. Checked against
# the services' own model pages in December 2026.
RECOMMENDED: dict[str, tuple[str, ...]] = {
    OPENAI_HOST: ("gpt-6.2-sol",),
    "openrouter.ai": ("anthropic/claude-sonnet-5.6", "anthropic/claude-sonnet-5.5", "openai/gpt-6.2-sol"),
    "api.groq.com": ("openai/gpt-oss-120b",),
    "api.mistral.ai": ("mistral-medium-latest",),
}
RECOMMENDED_OLLAMA = "qwen3:14b"
# Models for something else than chat; the services do not mark them in one shared way.
_NOT_CHAT = re.compile(
    r"embed|whisper|transcri|(^|[-_/])(tts|stt|ocr)([-_/]|$)|orpheus|audio|realtime|speech|moderation"
    r"|(prompt|llama)-guard|safeguard|dall-e|sora|(^|[-_/])image|rerank",
    re.IGNORECASE,
)
# At OpenAI: models only its Responses API serves, other tools' models, old completion models, and the
# dated copies of a model that is listed under its plain name too.
_NOT_AT_OPENAI = re.compile(
    r"codex|-pro($|-)|-live($|-)|search|deep-research|computer-use|instruct|^(davinci|babbage)"
    r"|-\d{4}-\d{2}-\d{2}$|-\d{4}(-preview)?$"
)


# OpenAI's list does not say it; its model pages give all of GPT-6 the same window.
_GPT_6 = re.compile(r"^gpt-6([.-]|$)")
GPT_6_CONTEXT = 1_050_000


@dataclass(frozen=True)
class ModelChoice:
    id: str
    name: str
    # The most the model reads at once, when the service says so.
    context_tokens: int | None = None
    recommended: bool = False


@dataclass(frozen=True)
class ModelOffer:
    """A newer model to offer to someone who uses an older one."""

    model: str
    name: str
    current_name: str


@dataclass(frozen=True)
class ModelList:
    models: tuple[ModelChoice, ...] = ()
    # Why there is no list, in one sentence.
    reason: str | None = None


def list_models(settings: Settings, name: str) -> ModelList:
    """Asks the engine's service what it offers, with the stored key: also a free check of the key."""
    short = dataclasses.replace(
        settings,
        ollama_timeout_s=LIST_TIMEOUT_S,
        claude_api_timeout_s=LIST_TIMEOUT_S,
        openai_timeout_s=LIST_TIMEOUT_S,
    )
    key = engine_keys.stored_key(name, short)
    try:
        models = get_engine(name, short).models()
    except KeyRefused as exc:
        engine_keys.note_check(name, short, key, works=False)
        return ModelList(reason=str(exc))
    except EngineError as exc:
        return ModelList(reason=str(exc))
    except Exception as exc:
        log.warning("models of %s not listed: %s", name, type(exc).__name__)
        return ModelList(reason=f"The models could not be listed ({type(exc).__name__}).")
    return ModelList(tuple(sorted(models, key=lambda model: not model.recommended)))


def from_openai_list(items: list, host: str) -> list[ModelChoice]:
    """The chat models of an OpenAI-style model list, newest first. The fields past `id` differ per
    service and are read when they are there."""
    kept = [item for item in items if isinstance(item, dict) and _can_chat(item, host)]
    kept.sort(key=lambda item: -(_number(item.get("created")) or 0))
    ids = {item["id"] for item in kept}
    suggested = next((id for id in RECOMMENDED.get(host, ()) if id in ids), None)
    choices: dict[str, ModelChoice] = {}
    for item in kept:
        name = item.get("name")
        choices.setdefault(
            item["id"],
            ModelChoice(
                id=item["id"],
                name=name[:MAX_NAME_CHARS] if isinstance(name, str) and name.strip() else item["id"],
                context_tokens=_context(item, host),
                recommended=item["id"] == suggested,
            ),
        )
    return list(choices.values())


def is_ollama_cloud(name: str) -> bool:
    """Ollama's cloud models run on its servers, and the engines on this PC promise that the text stays."""
    return name.strip().lower().endswith(("-cloud", ":cloud"))


def cloud_refusal(name: str) -> str:
    return f"The model {name} runs on Ollama's servers, not on this PC. Choose another model."


class CloudCheck:
    """For an engine that keeps the text on this PC: refuses a model that Ollama passes on to its own
    servers. Its name says so, or, for a copy under another name, Ollama's list does."""

    def __init__(self) -> None:
        self._listed = False

    def refuse(self, client: httpx.Client, root: str, model: str) -> None:
        """Raises before any text is sent. Another program than Ollama has no such list, and when the list
        can't be read the call itself says what is wrong."""
        if is_ollama_cloud(model):
            raise EngineError(cloud_refusal(model))
        if self._listed:
            return
        try:
            data = client.get(f"{root}/api/tags", timeout=TAGS_TIMEOUT_S).json()
        except (httpx.HTTPError, ValueError):
            return
        items = data.get("models") if isinstance(data, dict) else None
        names = {model.lower(), f"{model.lower()}:latest"}
        for item in items if isinstance(items, list) else []:
            if isinstance(item, dict) and item.get("remote_host") and str(item.get("name")).lower() in names:
                raise EngineError(cloud_refusal(model))
        self._listed = True


def from_ollama_tags(items: list) -> list[ModelChoice]:
    choices = []
    for item in items:
        name = item.get("name") if isinstance(item, dict) else None
        if not _is_id(name) or _NOT_CHAT.search(name):
            continue
        if item.get("remote_host") or is_ollama_cloud(name):
            continue
        choices.append(ModelChoice(name, name, recommended=name == RECOMMENDED_OLLAMA))
    return choices


def _can_chat(item: dict, host: str) -> bool:
    model_id = item.get("id")
    if not _is_id(model_id) or _NOT_CHAT.search(model_id):
        return False
    if host == OPENAI_HOST and _NOT_AT_OPENAI.search(model_id):
        return False
    # Groq
    if item.get("active") is False:
        return False
    # OpenRouter, whose batch copies do not answer right away.
    if model_id.endswith(":batch"):
        return False
    architecture = item.get("architecture")
    outputs = architecture.get("output_modalities") if isinstance(architecture, dict) else None
    if isinstance(outputs, list) and outputs != ["text"]:
        return False
    # Mistral: also lists each model once per name it has.
    capabilities = item.get("capabilities")
    if isinstance(capabilities, dict) and capabilities.get("completion_chat") is False:
        return False
    if item.get("deprecation"):
        return False
    aliases = item.get("aliases")
    named_latest = isinstance(aliases, list) and any(str(a).endswith("-latest") for a in aliases)
    return model_id.endswith("-latest") or not named_latest


def _context(item: dict, host: str) -> int | None:
    if host == OPENAI_HOST and _GPT_6.match(item["id"]):
        return GPT_6_CONTEXT
    fields = ("context_length", "context_window", "max_context_length")
    return next((n for field in fields if (n := _number(item.get(field)))), None)


def _is_id(value: object) -> bool:
    return isinstance(value, str) and 0 < len(value) <= MAX_NAME_CHARS and value.isprintable()


def _number(value: object) -> int | None:
    return int(value) if isinstance(value, int | float) and value > 0 else None

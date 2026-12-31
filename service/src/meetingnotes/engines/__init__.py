"""Summary engines. Each provider is one small module; add a new one to get_engine."""
import logging
import re
from collections.abc import Callable

from meetingnotes.config import Settings
from meetingnotes.core.prices import CallUsage
from meetingnotes.models import ENGINE_NAMES
from meetingnotes.ports import CutOff, SummaryEngine

__all__ = [
    "ENGINE_NAMES",
    "AnswerCutOff",
    "EngineConfigError",
    "EngineError",
    "EngineWaits",
    "TextTooLong",
    "KeyRefused",
    "get_engine",
    "report_usage",
    "without_thoughts",
]

log = logging.getLogger(__name__)
# Some models think in writing, also when they are asked not to, and some write only the end tag, on a line of
# its own. A tag further on in a line can be from the meeting, and what stands before it is kept.
_THOUGHTS = re.compile(r"\A(?:\s*<think>.*?</think>|.*?^[ \t]*</think>)", re.DOTALL | re.MULTILINE)


class EngineError(RuntimeError):
    """A summary call failed for a reason the user can act on. The message never holds prompt text."""


class EngineConfigError(EngineError, ValueError):
    """A summary engine setting is invalid."""


class EngineWaits(EngineError):
    """The engine makes room for a recording, or its model is still being downloaded. Nothing is wrong: the
    job runs again after it."""


class TextTooLong(EngineError):
    """The text does not fit what the model reads at once."""


class KeyRefused(EngineError):
    """The service does not accept the key at all. Not for a service that could not be reached, nor for a
    good key that may not list the models."""


class AnswerCutOff(EngineError, CutOff):
    """The model stopped at its answer length limit."""

    def __init__(self, engine: str) -> None:
        super().__init__(
            f"{engine} stopped at its answer length limit; the answer was cut off. Choose a model or an"
            " engine with room for longer answers."
        )


def report_usage(tell: Callable[[CallUsage], None] | None, read: Callable[[], CallUsage]) -> None:
    """Tells what an answer used. Never raises: the answer is there and paid for, and must not be lost
    because a service words its counts in a new way."""
    if tell is None:
        return
    try:
        tell(read())
    except Exception as exc:
        log.warning("engine usage not counted: %s", type(exc).__name__)


def without_thoughts(answer: str) -> str:
    """The answer alone, when a model wrote its thoughts before it."""
    return _THOUGHTS.sub("", answer).strip()


def get_engine(name: str, settings: Settings) -> SummaryEngine:
    # Imported here so a provider's module (and its optional SDK) loads only when chosen.
    if name == "ollama":
        from meetingnotes.engines.ollama import OllamaEngine

        return OllamaEngine(
            settings.ollama_url,
            settings.ollama_model,
            num_ctx=settings.ollama_num_ctx,
            timeout_s=settings.ollama_timeout_s,
        )
    if name == "claude_api":
        from meetingnotes.engines.claude_api import ClaudeApiEngine
        from meetingnotes.engines.keys import read_key

        return ClaudeApiEngine(
            settings.claude_api_model, read_key(name, settings), timeout_s=settings.claude_api_timeout_s
        )
    if name == "openai":
        from meetingnotes.engines.keys import read_key
        from meetingnotes.engines.openai_compat import OpenAICompatibleEngine

        return OpenAICompatibleEngine(
            settings.openai_base_url,
            settings.openai_model,
            read_key(name, settings),
            display_name=settings.openai_name,
            context_tokens=settings.openai_context_tokens,
            timeout_s=settings.openai_timeout_s,
        )
    if name == "local":
        from meetingnotes.config import data_dir
        from meetingnotes.engines.local import LocalEngine

        return LocalEngine(data_dir())
    raise EngineConfigError(f"Unknown summary engine {name!r}; valid names: {', '.join(ENGINE_NAMES)}")

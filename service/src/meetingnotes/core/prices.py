"""What an engine's answer cost, from the tokens the service counted and the prices it publishes.

The prices are US dollars per million tokens, before tax and without any discount the person's account
has, so a cost made from them is an estimate. When a price changes here, change PRICES_CHECKED too.
"""
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from typing import Literal

CostBasis = Literal["list", "reported", "local", "unknown"]

# The day the lists below were compared with the services' own pages:
# https://platform.claude.com/docs/en/about-claude/pricing and
# https://developers.openai.com/api/docs/pricing
PRICES_CHECKED = date(2026, 12, 24)

OPENAI_HOST = "api.openai.com"
OPENROUTER_HOST = "openrouter.ai"


@dataclass(frozen=True)
class Price:
    input: float
    output: float
    cached: float
    # Writing to the prompt cache for a short time, where the service charges for it.
    cache_write: float | None = None


@dataclass(frozen=True)
class Tiered:
    """A price that depends on how long the whole prompt is."""

    up_to: int
    short: Price
    long: Price


@dataclass(frozen=True)
class Tokens:
    """One answer's tokens as billed. The three kinds of input do not overlap."""

    model: str
    input: int
    output: int
    cached: int = 0
    cache_write: int = 0

    @property
    def prompt(self) -> int:
        return self.input + self.cached + self.cache_write


@dataclass(frozen=True)
class CallUsage:
    """What one answer used. Tokens are None when the service did not say, the cost when its price is
    not known. The input counts everything sent, cached or not."""

    model: str
    input_tokens: int | None
    output_tokens: int | None
    cost_usd: float | None
    basis: CostBasis


def _claude(price: float, output: float, cached: float) -> Price:
    return Price(price, output, cached, price * 1.25)


CLAUDE_PRICES: dict[str, Price | Tiered] = {
    "claude-fable-5-2": _claude(8, 40, 0.20),
    "claude-mythos-5-2": _claude(8, 40, 0.20),
    "claude-fable-5-1": _claude(10, 50, 0.25),
    "claude-mythos-5-1": _claude(10, 50, 0.25),
    "claude-fable-5": _claude(10, 50, 1),
    "claude-mythos-5": _claude(10, 50, 1),
    "claude-opus-5-6": _claude(4, 20, 0.20),
    "claude-opus-5-5": _claude(4, 20, 0.20),
    "claude-opus-5": _claude(5, 25, 0.50),
    "claude-opus-4-8": _claude(5, 25, 0.50),
    "claude-opus-4-7": _claude(5, 25, 0.50),
    "claude-opus-4-6": _claude(5, 25, 0.50),
    "claude-opus-4-5": _claude(5, 25, 0.50),
    "claude-sonnet-5-6": _claude(2, 10, 0.10),
    "claude-sonnet-5-5": _claude(2, 10, 0.10),
    "claude-sonnet-5": _claude(2, 10, 0.20),
    "claude-sonnet-4-6": _claude(3, 15, 0.30),
    "claude-haiku-5-5": Tiered(100_000, _claude(0.10, 0.50, 0.01), _claude(0.50, 2.50, 0.05)),
    "claude-haiku-4-5": _claude(1, 5, 0.10),
}


def _openai(price: float, output: float, cached: float) -> Tiered:
    # A prompt over the limit costs twice as much in and one and a half times as much out, all of it.
    write = price * 1.25
    return Tiered(
        272_000, Price(price, output, cached, write), Price(price * 2, output * 1.5, cached * 2, write * 2)
    )


OPENAI_PRICES: dict[str, Price | Tiered] = {
    "gpt-6.3-astra": _openai(8, 40, 0.40),
    "gpt-6.2-astra": _openai(8, 40, 0.40),
    "gpt-6.2-sol": _openai(2, 10, 0.10),
    "gpt-6.1-terra": _openai(1, 5, 0.05),
    "gpt-6-luna": _openai(0.10, 0.50, 0.01),
    "gpt-6-astra": _openai(10, 50, 1),
    "gpt-6.1-sol": _openai(2, 10, 0.10),
    "gpt-6-sol": _openai(2, 10, 0.20),
    "gpt-5.6-sol": _openai(5, 30, 0.50),
    "gpt-5.6-terra": _openai(2, 12, 0.20),
    "gpt-5.6-luna": _openai(0.20, 1.20, 0.02),
    "gpt-5.5": _openai(5, 30, 0.50),
    "gpt-5.4": _openai(2.50, 15, 0.25),
    "gpt-5.4-mini": Price(0.75, 4.50, 0.075),
    "gpt-5.4-nano": Price(0.20, 1.25, 0.02),
    "gpt-5.2": Price(1.75, 14, 0.175),
    "gpt-5.1": Price(1.25, 10, 0.125),
    "gpt-4.1": Price(2, 8, 0.50),
    "gpt-4.1-mini": Price(0.40, 1.60, 0.10),
    "gpt-4o": Price(2.50, 10, 1.25),
    "gpt-4o-mini": Price(0.15, 0.60, 0.075),
}

# Services add the release date to a model's name: claude-haiku-4-5-20251001, gpt-4o-2024-08-06.
_RELEASE = re.compile(r"-(?:\d{8}|\d{4}-\d{2}-\d{2})$")


def cost(prices: dict[str, Price | Tiered], answers: Iterable[Tokens]) -> float | None:
    """The answers' cost together, None when the price of any of them is not known. A model is matched on
    its whole name: a longer one, such as gpt-4o-audio, is another model with another price."""
    total = 0.0
    for tokens in answers:
        price = prices.get(tokens.model) or prices.get(_RELEASE.sub("", tokens.model))
        if isinstance(price, Tiered):
            price = price.short if tokens.prompt <= price.up_to else price.long
        if price is None or (tokens.cache_write and price.cache_write is None):
            return None
        total += (
            tokens.input * price.input
            + tokens.output * price.output
            + tokens.cached * price.cached
            + tokens.cache_write * (price.cache_write or 0)
        )
    return total / 1_000_000


def count(value: object) -> int | None:
    """A token count from a service's answer; None for anything that is not one."""
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def amount(value: object) -> float | None:
    """A cost from a service's answer; None for anything that is not one."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if 0 <= value < 1_000_000 else None

"""Names in place of "Speaker N" in text written before the speakers were named. The stored text keeps
the labels, so names can be given, corrected and taken away at any time."""

import re
from collections.abc import Mapping
from dataclasses import dataclass, field

from meetingnotes.core.action_items import match_key
from meetingnotes.core.speakers import SPEAKER_PREFIX
from meetingnotes.core.summary_lines import plain_hyphens
from meetingnotes.core.summary_words import pattern
from meetingnotes.models import ME_LABEL

# "Speaker 1/2" and "Speaker 1-3" are several people; a name for the first would be wrong.
_LABEL = r"(?<!\w)speaker[ \u00a0](\d{1,4})(?!\w|[/–‐‑-]\d)"
_SEPARATOR = r"\s*(?:,(?:\s*(?:and|og|&)(?=\s))?|/|&|(?<=\s)(?:and|og)(?=\s))\s*"
_ONE = re.compile(_LABEL, re.IGNORECASE)
_SEVERAL = re.compile(f"{_LABEL}(?:{_SEPARATOR}{_LABEL})+", re.IGNORECASE)
_ME = re.compile(pattern("me_pattern"), re.IGNORECASE)


@dataclass(frozen=True)
class SpeakerNames:
    """names maps a label ("Speaker 4") to what is shown for it; me is the user's own name, if given, and
    earlier what the summary may call them besides, in small letters and with plain hyphens."""

    names: Mapping[str, str] = field(default_factory=dict)
    me: str | None = None
    earlier: frozenset[str] = frozenset()

    def _name(self, match: re.Match[str]) -> str:
        return self.names.get(f"{SPEAKER_PREFIX}{match[1]}", match[0])

    def _names(self, match: re.Match[str]) -> str:
        """A list of labels, with someone who had several of them named once."""
        whole = match[0]
        out = ""
        seen: set[str] = set()
        end = 0
        for one in _ONE.finditer(whole):
            name = self._name(one)
            if name not in seen:
                out += (whole[end : one.start()] if seen else "") + name
                seen.add(name)
            end = one.end()
        return out

    def in_text(self, text: str) -> str:
        if not self.names:
            return text
        return _ONE.sub(self._name, _SEVERAL.sub(self._names, text))

    def is_earlier(self, name: str) -> bool:
        return plain_hyphens(name).strip().casefold() in self.earlier

    def person(self, name: str) -> str:
        """A field that holds a person: also "me", which in running text is only a word."""
        if self.is_earlier(name):
            return self.me or ME_LABEL
        if self.me and self.is_me(name):
            return self.me
        return self.in_text(name)

    @staticmethod
    def is_me(name: str) -> bool:
        """Whether it is a word for the user in a language of the summaries: "me", or "jeg"."""
        return bool(_ME.fullmatch(name.strip()))

    @classmethod
    def may_be_me_or_a_name(cls, name: str) -> bool:
        """ "Meg" is Norwegian for "me", and "Jag" starts a Swedish line, but both can be somebody's name."""
        return name.strip() == "Meg" or (cls.is_me(name.casefold()) and not cls.is_me(name))

    def key(self, key: str) -> str:
        """A match_key as it is with the names put in, so a line is the same before and after naming."""
        if not self.names:
            return key
        return _ONE.sub(lambda m: match_key(self._name(m)), key)


def labels_in(text: str) -> set[str]:
    return {f"{SPEAKER_PREFIX}{number}" for number in _ONE.findall(text)}

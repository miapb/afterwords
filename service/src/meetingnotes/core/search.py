"""Search queries and snippets. The user's text never reaches FTS5 as syntax: it is cut into words,
and each word goes in as a quoted string with a prefix star. The index takes a whole sentence without
spaces for one word, so in scripts written that way the text itself is searched too."""
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from meetingnotes.core.markdown_links import replace_links

MAX_QUERY_CHARS = 200
MAX_TERMS = 12
SNIPPET_CHARS = 180

# Scripts written without spaces between words: Thai, Lao, Burmese, Khmer, Japanese and Chinese. With
# their vowel and tone marks, which are not letters to Python. Keep in step with ui/src/lib/search.ts.
_NO_SPACES = (
    "\u0e01-\u0e3a\u0e40-\u0e4e\u0e81-\u0ece\u0edc-\u0edf\u1000-\u1049\u1050-\u109f\u1780-\u17d3"
    "\u3005-\u3007\u3041-\u309f\u30a1-\u30fa\u30fc-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
    "\uff66-\uff9f\U00020000-\U0003ffff"
)
_HAS_NO_SPACES = re.compile(f"[{_NO_SPACES}]")
# Letters and digits, as the unicode61 tokenizer splits them; "_" separates words there too.
_WORD = re.compile(rf"(?:[^\W_]|[{_NO_SPACES}])+")
_BETWEEN_WORDS = rf"(?:(?![{_NO_SPACES}])[\W_])+"
_WORD_START = rf"(?:(?<=[{_NO_SPACES}])|(?<![^\W_]))"
_WORD_REST = rf"(?:(?![{_NO_SPACES}])[^\W_])*"
_QUOTED = re.compile(r'"([^"]*)"?')
_LINE_MARK = re.compile(r"^\s*(?:#+|>|[-*+]|\d+[.)])\s+")
_EMPHASIS = re.compile(r"[*`]+")


@dataclass(frozen=True)
class Part:
    text: str
    match: bool


def words(text: str) -> list[str]:
    return [w.lower() for w in _WORD.findall(text)]


def parse_query(raw: str) -> list[tuple[str, ...]]:
    """Phrases to match, all required. Words in double quotes stay together as one phrase."""
    phrases: list[tuple[str, ...]] = []
    count = 0
    position = 0
    text = raw[:MAX_QUERY_CHARS]
    pieces: list[tuple[str, bool]] = []
    for quoted in _QUOTED.finditer(text):
        pieces.append((text[position : quoted.start()], False))
        pieces.append((quoted.group(1), True))
        position = quoted.end()
    pieces.append((text[position:], False))
    for piece, together in pieces:
        found = words(piece)
        groups = [tuple(found)] if together and found else [(w,) for w in found]
        for group in groups:
            group = group[: MAX_TERMS - count]
            if not group:
                return phrases
            phrases.append(group)
            count += len(group)
    return phrases


# The languages of these scripts, as a meeting stores its language.
LANGUAGES_WITHOUT_SPACES = ("ja", "zh", "yue", "th", "lo", "my", "km")


def without_spaces(phrase: Sequence[str]) -> bool:
    """Whether a phrase has a word in a script without spaces, which can stand anywhere in a sentence."""
    return any(_HAS_NO_SPACES.search(word) for word in phrase)


def anywhere(phrase: Sequence[str]) -> re.Pattern[str]:
    """Finds a phrase anywhere in a text with sentences without spaces, whatever the case. Around a word in
    Latin letters, only a character of these scripts counts as a space: "zoom" is found in 来週のZoom会議."""
    parts = [("" if _HAS_NO_SPACES.search(word) else _WORD_START) + re.escape(word) for word in phrase]
    end = "" if _HAS_NO_SPACES.search(phrase[-1]) else _WORD_REST
    return re.compile(_BETWEEN_WORDS.join(parts) + end, re.IGNORECASE)


def finder(phrases: Sequence[tuple[str, ...]]) -> Callable[[str], bool]:
    """Whether a text has sentences without spaces, and every phrase. The index finds the rest."""
    patterns = [anywhere(phrase) for phrase in phrases]
    each = terms(phrases)

    def has_phrases(text: str) -> bool:
        lowered = text.lower()  # Most texts lack a word, and this shows it many times faster.
        return (
            all(word in lowered for word in each)
            and bool(_HAS_NO_SPACES.search(text))
            and all(p.search(text) for p in patterns)
        )

    return has_phrases


def match_expression(phrases: Sequence[tuple[str, ...]]) -> str | None:
    """An FTS5 MATCH string. Every phrase's last word matches as a prefix, as while typing."""
    if not phrases:
        return None
    return " AND ".join('"' + " ".join(p) + '"*' for p in phrases)


def names_match(names: Sequence[str], phrases: Sequence[tuple[str, ...]]) -> bool:
    """Whether a meeting's names (title, series, tags) have every phrase, each one whole in some name.
    Reads words as the search in the texts does."""
    return bool(phrases) and all(any(_match_spans(name, [p]) for name in names) for p in phrases)


def terms(phrases: Sequence[tuple[str, ...]]) -> list[str]:
    seen: list[str] = []
    for phrase in phrases:
        for word in phrase:
            if word not in seen:
                seen.append(word)
    return seen


def plain_line(markdown: str, phrases: Sequence[tuple[str, ...]]) -> str:
    """The first line of a Markdown text that matches, without Markdown marks but with every word the
    index holds (a link keeps its address), so the line always shows what matched. When no single line
    matches, as for a phrase across a line break, the whole text in one line."""
    lines = []
    for raw in markdown.splitlines():
        line = _plain(raw)
        if not line:
            continue
        if _match_spans(line, phrases):
            return line
        lines.append(line)
    return " ".join(lines)


def _plain(line: str) -> str:
    line = replace_links(line, lambda label, target: f"{label} ({target})")
    line = _LINE_MARK.sub("", line)
    return " ".join(_EMPHASIS.sub("", line).split())


def _match_spans(text: str, phrases: Sequence[tuple[str, ...]]) -> list[tuple[int, int]]:
    """Where the search matched: a phrase's words in a row, each exact but the last, which is a prefix.
    In a text with sentences without spaces a phrase matches anywhere, and only its own words are marked."""
    if _HAS_NO_SPACES.search(text):
        return _joined([m.span() for phrase in phrases for m in anywhere(phrase).finditer(text)])
    words = list(_WORD.finditer(text))
    lowered = [w.group().lower() for w in words]
    marked: set[int] = set()
    for phrase in phrases:
        *exact, last = phrase
        for i in range(len(words) - len(phrase) + 1):
            if lowered[i + len(exact)].startswith(last) and all(
                lowered[i + k] == word for k, word in enumerate(exact)
            ):
                marked.update(range(i, i + len(phrase)))
    return [words[i].span() for i in sorted(marked)]


def _joined(spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """In order, with those that overlap made one."""
    joined: list[tuple[int, int]] = []
    for start, end in sorted(spans):
        if joined and start < joined[-1][1]:
            joined[-1] = joined[-1][0], max(joined[-1][1], end)
        else:
            joined.append((start, end))
    return joined


def snippet(text: str, phrases: Sequence[tuple[str, ...]], width: int = SNIPPET_CHARS) -> list[Part]:
    """A short piece of text around the first match, cut at spaces, with the matching words marked."""
    text = " ".join(text.split())
    spans = _match_spans(text, phrases)
    start, end = 0, len(text)
    if len(text) > width:
        first = spans[0][0] if spans else 0
        start = max(0, first - width // 3)
        if start > 0:
            space = text.find(" ", start)
            start = space + 1 if 0 <= space < first else start
        end = min(len(text), start + width)
        if end < len(text):
            space = text.rfind(" ", start, end)
            end = space if space > (spans[0][1] if spans else start) else end
    parts: list[Part] = []
    if start > 0:
        parts.append(Part("…", False))
    position = start
    for a, b in spans:
        if b <= start or a >= end:
            continue
        a, b = max(a, start), min(b, end)
        if a > position:
            parts.append(Part(text[position:a], False))
        parts.append(Part(text[a:b], True))
        position = b
    if position < end:
        parts.append(Part(text[position:end], False))
    if end < len(text):
        parts.append(Part("…", False))
    return _merge(parts)


def _merge(parts: list[Part]) -> list[Part]:
    merged: list[Part] = []
    for part in parts:
        if merged and merged[-1].match == part.match and not part.match:
            merged[-1] = Part(merged[-1].text + part.text, False)
        else:
            merged.append(part)
    return merged

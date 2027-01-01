"""The lines of a meeting summary, each with the kind of section it is in. No engine is asked.
Section names are known in the languages of summary_words.py."""
import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Literal

from meetingnotes.core.markdown_links import replace_links
from meetingnotes.core.summary_words import VERSION, every

SectionKind = Literal["action", "decision", "question", "topic"]


@lru_cache
def _sections(version: int) -> dict[str, SectionKind | None]:
    """Section names and their kinds, as that version of the words knew them."""
    names: dict[str, SectionKind | None] = dict.fromkeys(every("other", version))
    for kind in ("action", "decision", "question", "topic"):
        names.update(dict.fromkeys(every(kind, version), kind))
    return names


_HEADING = re.compile(r"(#{1,6})\s+")
_INDENT = re.compile(r"\s{0,3}(?=#)")
_BOLD_LINE = re.compile(r"^\s*(?:\d+[.)]\s*)?\*\*([^*]{1,60})\*\*\s*+:?\s*+$")
_PLAIN_HEADING = re.compile(r"^\s*(?:\d+[.)]\s*)?([^\W\d][\w /&'’-]{1,40}?)\s*:\s*$")
PSEUDO_LEVEL = 7
# The first version of the words from which a hyphen can be any of the three.
_ALL_HYPHENS = 4
# The first version from which "Points d'action:" is a heading without any marks.
_APOSTROPHES = 5
BULLET = re.compile(r"^\s*(?:[-*+•]|\d+[.)])\s+(?:\[[ xX]\]\s+)?(.+)$")


@dataclass(frozen=True)
class SummaryLine:
    index: int
    text: str
    # The kind of section the line is in; a heading line starts its own section.
    section: SectionKind | None
    # The section's name, lowercased, when the line is a heading.
    heading: str | None = None
    # Inside a code fence, or the fence line itself.
    fenced: bool = False
    # A heading's level: 1 to 6 for "#" headings, PSEUDO_LEVEL for a bold line or "Name:".
    level: int | None = None


def summary_lines(summary_markdown: str, version: int = VERSION) -> list[SummaryLine]:
    """Every line of a summary with the section it belongs to. Text before the first heading is a topic."""
    lines: list[SummaryLine] = []
    section: SectionKind | None = "topic"
    in_fence = False
    for index, raw in enumerate(summary_markdown.splitlines()):
        if raw.lstrip().startswith(("```", "~~~")):
            in_fence = not in_fence
            lines.append(SummaryLine(index, raw, section, fenced=True))
            continue
        if in_fence:
            lines.append(SummaryLine(index, raw, section, fenced=True))
            continue
        found = _section_name(as_read(raw, version), version) if raw.strip() else None
        heading, level = found if found else (None, None)
        if heading is not None:
            section = section_kind(heading, version)
        lines.append(SummaryLine(index, raw, section, heading, level=level))
    return lines


def section_kind(name: str, version: int = VERSION) -> SectionKind | None:
    """The kind of a known section name; "topic" for any other heading."""
    return _sections(version).get(_section_of(name, version), "topic")


def is_known_section(name: str, version: int = VERSION) -> bool:
    return _section_of(name, version) in _sections(version)


def _section_of(name: str, version: int) -> str:
    """ "Decisions (agreed)" is the decisions; the versions before 3 did not know that. A note after another
    name is a part of it, but see is_action_heading in action_items.py."""
    bare = without_note(name).strip()
    return bare if version >= 3 and _sections(version).get(bare) == "decision" else name


def without_note(text: str) -> str:
    """The text without a note in brackets at its end: "Friday (tentative)" is "Friday"."""
    end = text.rstrip()
    if not end.endswith(")"):
        return text
    # From the first "(" after the ")" before, found without a regex, which is slow on many "(".
    start = end.find("(", end.rfind(")", 0, -1) + 1)
    return text if start == -1 else end[:start].rstrip()


def heading(line: str) -> tuple[int, str] | None:
    """The level and the text of "## Decisions ##". The end is not in the pattern, where a long row of spaces
    or # inside the heading would be tried in every way."""
    start = _HEADING.match(line)
    return (len(start[1]), line[start.end() :].rstrip().rstrip("#").rstrip()) if start else None


def _section_name(line: str, version: int) -> tuple[str, int] | None:
    indent = _INDENT.match(line)
    if indent and (found := heading(line[indent.end() :])):
        level, name = found
        return _bare_name(name), level
    for pattern in (_BOLD_LINE, _PLAIN_HEADING):
        if match := pattern.match(line):
            name = _bare_name(match[1])
            is_section = pattern is _BOLD_LINE or (
                is_known_section(name, version)
                and (version >= _APOSTROPHES or not re.search("['’]", name))
            )
            return (name, PSEUDO_LEVEL) if is_section else None
    return None


def _bare_name(name: str) -> str:
    return re.sub(r"^\d+[.)]\s*", "", re.sub(r"[*_:#`]", "", name)).strip().lower()


def plain_hyphens(text: str) -> str:
    """With "-" for the hyphens "‐" and "‑", which look the same and which some models write: "2026‑12‑18"."""
    return text.replace("\u2010", "-").replace("\u2011", "-")


def as_read(line: str, version: int) -> str:
    """A line of a summary as that version of the words read it."""
    return plain_hyphens(line) if version >= _ALL_HYPHENS else line


def plain_text(text: str) -> str:
    # Emphasis marks go; the underscores inside snake_case names stay.
    text = replace_links(text, lambda label, _: label)
    text = re.sub(r"\*\*|__|`|(?<!\w)[*_](?=\S)|(?<=\S)[*_](?!\w)", "", text)
    return " ".join(text.split())


_FENCE = re.compile(r"^[ \t]*(`{3,}|~{3,})(.*)$")
# A few marks at most: nobody nests deeper on one line, and a long row of them would take long to read.
_LIST_MARKS = re.compile(r"^[ \t]*(?:(?:[-*+]|\d+[.)])[ \t]+){1,20}")


def fence_after(line: str, fence: str) -> str:
    """The mark of the code block that is open after this line, "" for none; fence is the one open before it.
    A block can begin right after a list mark. It ends only at its own mark, and a line such as ```word``` is
    text."""
    match = _FENCE.match(line if fence else _LIST_MARKS.sub("", line, count=1))
    if not match:
        return fence
    mark, rest = match.groups()
    if fence:
        return "" if mark.startswith(fence) and not rest.strip() else fence
    return "" if mark[0] == "`" and "`" in rest else mark

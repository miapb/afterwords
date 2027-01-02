"""Action items from a meeting summary, without an engine: the action items section's lines split into
task, owner and due as the template asks ("task - owner - deadline"), or as small models write it. Nothing
is guessed: a line that does not split cleanly is all task. The words it goes by are in summary_words.py,
for every language."""
import re
import unicodedata
from calendar import monthrange
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from functools import lru_cache
from itertools import pairwise, zip_longest

from meetingnotes.core.summary_lines import (
    BULLET,
    PSEUDO_LEVEL,
    SummaryLine,
    as_read,
    is_known_section,
    plain_hyphens,
    plain_text,
    section_kind,
    summary_lines,
    without_note,
)
from meetingnotes.core.summary_words import (
    DUTCH,
    LANGUAGES,
    NONE_SENTENCES,
    VERSION,
    every,
    numbered,
    pattern,
)

MAX_TASK_CHARS = 500
MAX_FIELD_CHARS = 100
# An owner or a deadline is a few words; a longer part means the dashes were part of the task.
MAX_OWNER_WORDS = 6
MAX_DUE_WORDS = 8
# In "Kari - Send the offer - next month", where the last part may also be more about the task.
MAX_SHORT_DUE_WORDS = 3
# A deadline without a year this long before the meeting is next year's ("by 10 January" in December).
PAST_DAYS_FOR_NEXT_YEAR = 31
# "28 December - 3 January" is a span over the new year; with more days between them the second day is before
# the first.
MAX_DAYS_OVER_NEW_YEAR = 183
# A sub-heading over a group of items is taken as their owner only when it is this short.
MAX_LABEL_WORDS = 4
MAX_LABEL_CHARS = 40


def _any(field: str, version: int = VERSION) -> str:
    return "|".join(re.escape(word) for word in every(field, version))


@lru_cache
def _labelled(version: int) -> re.Pattern:
    """A task with its owner and deadline in brackets: "Send the offer (owner: Kari, deadline: Friday)"."""
    # The first version knew fewer words for the deadline here than elsewhere.
    due = "deadline|due|frist" if version == 1 else _any("due_label", version)
    return re.compile(
        rf"^(?P<task>.+?)\s*\(\s*(?:{_any('owner_label', version)})\s*:\s*(?P<owner>[^,;()]+?)\s*[,;]\s*"
        rf"(?:{due})\s*:\s*(?P<due>[^()]+?)\s*\)\s*\.?$",
        re.IGNORECASE,
    )


@lru_cache
def _label(field: str, version: int) -> re.Pattern:
    """The name of a part in front of it, such as "Owner:"."""
    return re.compile(rf"^(?:{_any(field, version)})\s*:\s*", re.IGNORECASE)


_OWNER_LABEL = _label("owner_label", VERSION)
_DUE_LABEL = _label("due_label", VERSION)
_DUE_IN_BRACKETS = re.compile(rf"\(\s*(?:{_any('due_label')})\s*:", re.IGNORECASE)
_SEPARATOR = re.compile(r"\s+[-–—|]\s+")
# Also of two after each other, as around an empty cell.
_DASH = re.compile(r"(?<!\S)[-–—|](?!\S)")
_TABLE_ROW = re.compile(r"^\s*\|(.*)\|\s*$")
_TABLE_RULE = re.compile(r"^[\s|:-]+$")
_OTHER_BREAKS = re.compile(r"\r(?!\n)|[\v\f\x1c-\x1e\x85\u2028\u2029]")
_LIST_MARK = re.compile(r"^\s*(?:[-*+•]\s+|#+\s+)?")
_ROW_NUMBER = re.compile(r"^#?(\d{1,3})[.)]?$")
_LAST_BRACKET = re.compile(r"\(([^()]*)\)\.?$")
# Signs that say nothing in a summary, as they stand inside [...] in a pattern.
_LAYOUT = r"""*_`#\[\](){}|\-‐‑–—:;,.…!'"“”„«»‘’<>\\•"""
# A group label that names a time, a reason or a sentence is not an owner.
_NOT_AN_OWNER = re.compile(rf"[.,;!?]|^(?:{pattern('not_owner_pattern')})\b", re.IGNORECASE)
_GENERIC_LABELS = frozenset(every("group"))
_MARKS = re.compile(r"[*_`~\[\]()\"“”«»]")
_UNCLEAR = re.compile(rf"[(?]|\b(?:{pattern('unsure_pattern')})\b", re.IGNORECASE)
_SPEAKER_LABEL = re.compile(rf"{pattern('me_pattern')}|{pattern('speaker_pattern')}", re.IGNORECASE)
_TEAM = re.compile(rf"(?:{pattern('team_pattern')})(?:\s+\d{{1,2}})?", re.IGNORECASE)
_NOT_A_TEAM = re.compile(rf"\b(?:{pattern('not_team_pattern')})\b", re.IGNORECASE)
_BRACKET_SEPARATOR = re.compile(r"\s+[-–—|]\s+|\s*[,;]\s*")
_AND = re.compile(rf"\s*[,/]\s*|\s+[&+]\s+|\s+(?:{pattern('and_pattern')})\s+", re.IGNORECASE)
# "And" in French and Dutch, and "a" in Norwegian: "Bestill et Teams-rom" names nobody.
_MAYBE_AN_ARTICLE = re.compile(r"\s(?:et|en)\s", re.IGNORECASE)
# What a name may have in small letters after its first word: "Dr. van der Berg".
_NAME_PARTICLES = frozenset("af al av bin da de del den der di dos du el la le ten ter van von zu".split())
_GERMAN_THE = frozenset({"das", "den", "der"})
_NO_WORDS = frozenset({"", "-", "--", "—", "–", "?"})
_ARTICLES = frozenset(every("articles"))
_IT = frozenset(every("it"))
# A space, and what a name can stand in: "the 'Spring' plan", but not "A-Team" or "part a, b and c".
_TO_NEXT_WORD = re.compile(r"\s+[\"'“”„‘’«»(]*")
# German "an den Kunden" is "to the customer", and "Review section 2 a with the board" has a section "2 a".
_BEFORE = {
    "an": re.compile(r"[aeiouhAEIOUH]|[A-Z]{2}|8|1[18]\b"),
    "a": re.compile(
        r"(?!(?:with|for|from|to|by|before|until|the|this|next|today|tomorrow)\b(?![-‐‑]))[^\Waeio]|one\b|eu"
    ),
}
# The first version of the words from which a line is read in more shapes than "task - owner - deadline".
_MORE_SHAPES = 3
# A day that says nothing, to find out whether a text names a date at all. Its year has a 29 February and a
# week 53.
_ANY_DAY = date(2020, 1, 6)
# The first version of the words that knows whole sentences that say so.
_WHOLE_SENTENCES = 4


@lru_cache
def _none_words(version: int) -> tuple[frozenset[str], re.Pattern, re.Pattern]:
    """What stands for nothing, the short lines that say there are none, and the whole sentences."""
    return (
        frozenset({*every("missing", version), *_NO_WORDS} - {""}),
        re.compile(rf"^(?:{_any('none', version)})(?:\s+(?:{_any('none_rest', version)})){{0,4}}$"),
        re.compile("|".join(words.pattern for words in NONE_SENTENCES if words.version <= version)),
    )


@lru_cache
def _not_stated(version: int) -> frozenset[str]:
    return frozenset(every("not_stated", version))


# The first version from which "### Follow-up" under the action items is a part of them.
_INNER_HEADINGS = 4
# The first version that finds the action items under a heading that is no known name for them.
_ANY_HEADING = 5
_TO_DO = re.compile(pattern("to_do_pattern"))
_BESIDE_ACTION = frozenset(every("beside_action"))
# Words in the name of a section.
_IS_DONE, _HAS_DATES, _IS_TALK, _IS_STILL, _HAS_TASKS = (
    re.compile(rf"(?<!\w)(?:{pattern(field)})(?!\w)")
    for field in ("done_pattern", "date_pattern", "talk_pattern", "still_pattern", "task_pattern")
)
_NONE_OF = re.compile(rf"(?:{'|'.join(map(re.escape, every('none')))}) (.+)")
_AND_IN_NAME = re.compile(r" ?[,/&+] ?| (?:and|og|och|und|et|en) ")
# "✅ Action items" has a symbol in front.
_SYMBOLS = re.compile(r"^[\W_]+")
# The first version that reads the deadline in "Kari (Friday)".
_DAY_IN_BRACKETS = 4
# The first version that knows the user in "Jag bokar skolan".
_FIRST_ME = 4
# The first version that knows the user in "me (the one who recorded)".
_ME_WITH_NOTE = 4
# The first version that knows that "Jeg vil at Lena booker skolen" is not for the one who wants it.
_WANTS_OF_OTHERS = 4
# The first version that knows whose it is in "Kari (with help from Ola)".
_NOTE_AFTER_OWNER = 5
_WHO_AND_NOTE = re.compile(
    rf"(?P<who>(?:(?:{_any('owner_label')})\s*:\s*)?[^():]+?)\s*\((?P<note>[^()]+)\)(?P<rest>\s*\.?|\s*:\s.*)",
    re.IGNORECASE,
)
# In small letters, as "Met" is not "with" in "Kari (Met Office)".
_WITH_HELP = re.compile(rf"(?:{pattern('with_pattern')})\s+\w")
# "Unless Ola can" and "with Ola as the owner".
_NOT_ONLY_HELP = re.compile(
    rf"\b(?:(?:{pattern('not_help_pattern')})\b|{_any('owner_label')})", re.IGNORECASE
)
_WANTS = re.compile(rf"\s+(?:{pattern('wants_pattern')})\b", re.IGNORECASE)
_ME = re.compile(pattern("me_pattern"), re.IGNORECASE)
# Only where it is all that says who it is for, or starts the line: "Book a demo with Meg (the recorder)"
# is about her. The "me" in the note is in small letters, since "me (Meg)" can be two people.
_WORD_WITH_NOTE = re.compile(
    r"(?P<before>(?:^(?:\[[ xX]\])?|(?:^|\s)[-–—|]\s|(?P<open>\()|"
    rf"(?:(?<=[\s(;,])|^)(?:{_any('owner_label')})\s*:)[\s*_]*)"
    rf"(?P<word>[^\W\d_]{{1,4}})[*_]*\s*\([\s«»\"'“”„‘’*_]*(?:(?-i:{pattern('me_pattern')})|"
    rf"{pattern('recorded_pattern')})[\s«»\"'“”„‘’*_]*\)[*_]*",
    re.IGNORECASE,
)
_AFTER_OWNER = re.compile(r"\s*(?:\.?$|[-–—|](?:\s|$)|[,;)(:])")
_AFTER_OWNER_IN_LIST = re.compile(r"\s*(?:(?:[,;]|[-–—|]\s)[^()]*)?\)\s*\.?$")
_WHO_AND_WHEN = re.compile(
    r"(?P<task>.*?)(?P<dash>\s[-–—|]\s+|^)(?P<who>(?:(?!\s[-–—|]\s)[^()])+?)\s*\((?P<due>[^()]+)\)"
    r"(?:\s[-–—|]\s+(?P<last>[^()]*?))?\s*\.?"
)
_TABLE_HEADERS = {
    name: column
    for column in ("task", "owner", "due")
    for name in every(f"{column}_column")
}
_DUTCH_TASK_HEADS = frozenset(DUTCH.listed("task_column"))
# Without "deadline", which English has too.
_DUTCH_OTHER_HEADS = frozenset({*DUTCH.listed("owner_column"), *DUTCH.listed("due_column")} - {"deadline"})
# Over the numbers of a table's rows.
_NUMBER_HEADS = frozenset({"", "#", "no", "no.", "nr", "nr."})


@dataclass(frozen=True)
class Due:
    date: date | None
    # Worked out from the meeting's date ("Friday", "next week"), not written as a date, or not all that
    # was said ("10 January at 12").
    approximate: bool = False


@dataclass(frozen=True)
class ExtractedItem:
    task: str
    owner: str | None
    due_text: str | None
    due: Due
    # The line of the summary it was read from, by its number, and as read_again takes it: the group label
    # over it, if any, a line break, and the line without its bullet. A row has its table's head before it.
    line: int = field(default=-1, compare=False)
    read_from: str = field(default="", compare=False)
    # What the line itself has as its owner, sure or not, whatever the label over it.
    named: str | None = field(default=None, compare=False)
    # The end of the task when it stands where the owner should: "de Vries" in "Testing - de Vries - Monday",
    # where nobody knows the name. Empty for "Testing - not stated".
    maybe_owner: str | None = field(default=None, compare=False)
    # What the line says after the owner of who helps, which stands at the end of the task in brackets.
    note: str = field(default="", compare=False)

    @property
    def task_alone(self) -> str:
        """The task without the note on who helps."""
        return self.task.removesuffix(f" ({self.note})")

    @property
    def first_part(self) -> str:
        """The task up to its first dash, when it has one."""
        return _DASH.split(self.task)[0]


@dataclass(frozen=True)
class Extraction:
    items: list[ExtractedItem]
    # The lines of each action items section, its heading first. None when the text breaks lines anywhere but
    # at LF or CRLF: the interface counts lines only at those, and must leave out the same ones.
    sections: list[list[SummaryLine]]
    # Whether a heading is one of the known names, and not only like one, or known by its lines.
    has_known_name: bool = True

    def listed(
        self, pages: Mapping[int, list["OnPage"]], shown: Callable[[str], str] = str
    ) -> list[tuple[int, int]]:
        """The line ranges (start, end exclusive) of the sections that the list can stand in for: those that
        say nothing that the page does not say with the items. pages has the items that a line can be, by the
        line's number; shown gives a line as the page shows it."""
        return [
            (lines[0].index, lines[-1].index + 1)
            for lines in self.sections
            if _is_on_page([replace(line, text=shown(line.text)) for line in lines], pages)
        ]


def meeting_date(started_at: str) -> date:
    """The meeting's day on this PC's clock."""
    return datetime.fromisoformat(started_at).astimezone().date()


def match_key(task: str) -> str:
    """The task as it is compared across summary versions: case, marks, spacing and punctuation dropped."""
    text = unicodedata.normalize("NFKC", task).casefold()
    return " ".join(re.findall(r"\w+", text))


def without_articles(task: str) -> tuple[str, frozenset[str]]:
    """The match_key without "the" and "a", and those left out that can also be "it": "Send den til Ola" is
    not "Send det til Ola". Inside the task a capital makes it a name: "Book room A" is not "Book a room"."""
    text = unicodedata.normalize("NFKC", task)
    words = list(re.finditer(r"\w+", text))
    kept: list[str] = []
    left_out: set[str] = set()
    for place, (word, after) in enumerate(zip_longest(words, words[1:])):
        said = word[0].casefold() if place == 0 and word[0].istitle() else word[0]
        is_article = said in _ARTICLES and after and _TO_NEXT_WORD.fullmatch(text[word.end() : after.start()])
        if is_article and (said not in _BEFORE or _BEFORE[said].match(text, after.start())):
            left_out.add(said)
        else:
            kept.append(said.casefold())
    return " ".join(kept), _IT & left_out


def extract(
    summary_markdown: str, day: date, people: frozenset[str] = frozenset(), version: int = VERSION
) -> Extraction:
    """The items of every action items section. A line that starts with one of the people (as name_starts
    gives them) is theirs. With an earlier version, the lines and tasks are those that a run which went by
    that version of the words found; their owners and deadlines can differ."""
    lines = summary_lines(summary_markdown, version)
    sections, has_known_name = _task_sections(lines, people, version)
    items = [item for section in sections for item in _section_items(section[1:], day, people, version)]
    return Extraction(items, [] if _OTHER_BREAKS.search(summary_markdown) else sections, has_known_name)


def without_not_stated(summary_markdown: str, day: date, people: frozenset[str] = frozenset()) -> str:
    """The summary with "not stated" left out of its action items: "Send it - Kari" for "Send it - Kari - not
    stated". The model has to write it, since the parts of a line are told apart by it, but nobody needs to
    read it. The lines keep their numbers."""
    found = extract(summary_markdown, day, people)
    if not found.sections:
        return summary_markdown
    # As the lines are numbered: only at LF and CRLF.
    parts = re.split(r"(\r?\n)", summary_markdown)
    for number in {item.line for item in found.items}:
        parts[number * 2] = line_without_not_stated(parts[number * 2])
    return "".join(parts)


def line_without_not_stated(line: str) -> str:
    """One line, or the task that was read from one, without "not stated" where the owner and the deadline
    stand: in the last two parts between dashes, in brackets at the end, or in the cells of a table."""
    if _TABLE_ROW.match(line):
        return "|".join(" " if _says_not_stated(cell) else cell for cell in line.split("|"))
    left = _without_last_parts(_without_in_brackets(line))
    # Never half of a pair of marks, as when "**" stands in front of a part that goes.
    return left if _open_marks(left) == _open_marks(line) else line


def _open_marks(line: str) -> tuple[int, int, int]:
    return (
        len(re.findall(r"\*+", line)) % 2,
        line.count("(") - line.count(")"),
        line.count("[") - line.count("]"),
    )


def _says_not_stated(part: str) -> bool:
    said = _DUE_LABEL.sub("", _OWNER_LABEL.sub("", plain_text(part).strip()))
    return _simple(said) in _not_stated(VERSION)


def _without_in_brackets(line: str) -> str:
    """ "Send it - Kari" for "Send it - Kari (deadline: not stated)"."""
    before, bracket, after = line.rpartition("(")
    inside, closing, end = after.partition(")")
    if not bracket or not closing or end.strip(" .*_"):
        return line
    first, *rest = re.split(rf"({_BRACKET_SEPARATOR.pattern})", inside)
    parts = [("", first), *zip(rest[::2], rest[1::2], strict=True)]
    said = [(sign, part) for sign, part in parts if not _says_not_stated(part)]
    if len(said) == len(parts):
        return line
    text = "".join(part if i == 0 else sign + part for i, (sign, part) in enumerate(said))
    return f"{before}({text}){end}" if said else before.rstrip() + end


def _without_last_parts(line: str) -> str:
    task, *rest = re.split(rf"({_SEPARATOR.pattern})", line)
    pairs = list(zip(rest[::2], rest[1::2], strict=True))
    for place in range(max(0, len(pairs) - 2), len(pairs)):
        dash, part = pairs[place]
        if _says_not_stated(part):
            # "**Send it - Kari - not stated**": the marks that end what began before this part stay.
            marks = re.search(r"[*_]*$", part.rstrip(" ."))[0]
            pairs[place] = ("", "" if part.lstrip().startswith(marks) else marks)
    return task + "".join(dash + part for dash, part in pairs)


def _task_sections(
    lines: list[SummaryLine], people: frozenset[str], version: int
) -> tuple[list[list[SummaryLine]], bool]:
    """The action items sections, each with its heading first, and whether their names are known. A model can
    put them under any name. So when there is no heading that is known, one that says the same in other words
    counts, and without that too, the lines tell."""
    names = {i: line.heading for i, line in enumerate(lines) if line.heading is not None}
    found = _sections_at([i for i in names if is_action_heading(names[i], version)], lines, version)
    if found or version < _ANY_HEADING:
        return found, True
    if found := _sections_at([i for i in names if _is_task_name(names[i])], lines, version):
        return found, False
    as_asked = [
        i for i, end in pairwise([*names, len(lines)])
        if _can_be_tasks(names[i]) and _are_as_asked(lines[i + 1 : end], people, version)
    ]
    return _sections_at(as_asked, lines, version, parts=set(as_asked)), False


def _sections_at(
    starts: list[int], lines: list[SummaryLine], version: int, parts: Collection[int] | None = None
) -> list[list[SummaryLine]]:
    """The sections with these headings. One that is within the section before it is a part of that. With
    parts, a section has no other heading in it than these."""
    sections: list[list[SummaryLine]] = []
    end = 0
    for start in starts:
        level = lines[start].level
        if start < end or level is None:
            continue
        end = start + 1
        while end < len(lines) and not _ends_section(lines[end], level, version):
            if parts is not None and lines[end].heading is not None and end not in parts:
                break
            end += 1
        sections.append(lines[start:end])
    return sections


def _are_as_asked(lines: list[SummaryLine], people: frozenset[str], version: int) -> bool:
    """Whether the lines are what the template asks for, "task - owner - deadline", or a table of it: half of
    them say who in that place, and one is surely such a line. "Fair - Berlin - 12 March" alone is not."""
    said: list[tuple[bool, bool]] = []
    columns: list[str] = []
    in_table = False
    indent: int | None = None
    for line in lines:
        raw = as_read(line.text, version)
        row = None if line.fenced else _TABLE_ROW.match(raw)
        was_table, in_table = in_table, bool(row)
        if row:
            cells = _cells(row.group(1))
            if not was_table:
                columns = _columns(cells, version)
            elif not _TABLE_RULE.match(row.group(1)):
                fields = dict(zip(columns, cells, strict=False))
                has_owner = "owner" in fields
                said.append(
                    _are_who_and_when(fields["owner"], fields.get("due", ""), people, version) if has_owner
                    else (False, False)
                )
            continue
        bullet = BULLET.match(raw)
        depth = len(raw) - len(raw.lstrip())
        if bullet and indent is None:
            indent = depth
        is_nested = bullet and depth > indent + 1
        text = bullet.group(1) if bullet else raw.strip()
        if text and not line.fenced and not is_nested and not says_no_tasks(text, version):
            said.append(_says_who_and_when(text, people, version))
    return any(sure for _, sure in said) and 2 * sum(who for who, _ in said) >= len(said)


def _says_who_and_when(text: str, people: frozenset[str], version: int) -> tuple[bool, bool]:
    """What _are_who_and_when says of the last two parts of a line."""
    plain = only_me(plain_text(text).strip(), version)
    if labelled := _labelled(version).match(plain):
        return _are_who_and_when(labelled["owner"], labelled["due"], people, version)
    dashes = _between_parts(plain, people, version)
    if len(dashes) < 2:
        return False, False
    who = _OWNER_LABEL.sub("", plain[dashes[-2].end() : dashes[-1].start()]).strip()
    return _are_who_and_when(who, plain[dashes[-1].end() :], people, version)


def _are_who_and_when(who: str, when: str, people: frozenset[str], version: int) -> tuple[bool, bool]:
    """Whether someone or nobody stands where the template has the owner, and whether nothing else can be
    meant: it is someone the app knows, with a day, or one of the two is "not stated", as the template asks.
    "Workshop - Oslo - tbd" can be an event."""
    owner, not_stated = _simple(who), _not_stated(version)
    if who.strip() and owner not in _none_words(version)[0] and not _is_who(who, people, version):
        return False, False
    is_said = owner in not_stated or _simple(_DUE_LABEL.sub("", when)) in not_stated
    return True, is_said or (is_known(who, people) and _is_when(when))


def _can_be_tasks(heading: str) -> bool:
    """Whether lines under the heading can be action items when they look like it: it is not the name of
    another section, or about what is done, dates, ideas and the like."""
    name = _bare_heading(heading)
    if is_known_section(name) or _IS_TALK.search(name):
        return False
    # "Preparations (completed)" says so in the note.
    is_other = _IS_DONE.search(heading) or (_HAS_DATES.search(name) and not _HAS_TASKS.search(name))
    return not is_other or bool(_IS_STILL.search(heading))


def _bare_heading(heading: str) -> str:
    """The name without a note after it and a symbol before it."""
    return _SYMBOLS.sub("", " ".join(without_note(heading).split()))


def _is_task_name(heading: str) -> bool:
    """Whether a heading that is no known name says the same in other words: "Points to complete", or some of
    the names with what goes with them, "Tasks & owners"."""
    name = _bare_heading(heading)
    first, *others = _AND_IN_NAME.split(name)
    return _names_tasks(name) or (
        _names_tasks(first) and all(_names_tasks(other) or other in _BESIDE_ACTION for other in others)
    )


def _names_tasks(name: str) -> bool:
    return section_kind(name) == "action" or bool(_TO_DO.fullmatch(name))


def says_no_tasks(text: str, version: int = VERSION) -> bool:
    """Whether a line of the action items says that there are none, also by a name for them: "Nothing to
    follow up". Among the decisions, "No measures to take" can be one."""
    if is_none_line(text, version):
        return True
    if version < _ANY_HEADING:
        return False
    # Also "No points to complete - not stated - not stated".
    missing = _none_words(version)[0]
    parts = map(_simple, _SEPARATOR.split(" ".join(plain_hyphens(text).split())))
    said = [part for part in parts if part not in missing]
    none = _NONE_OF.fullmatch(said[0]) if len(said) == 1 else None
    return bool(none) and _names_tasks(none[1])


def read_again(read_from: str, day: date, people: frozenset[str]) -> ExtractedItem | None:
    """How the line of an item is read now, without the other lines of its group: a label that is no owner
    because another line names someone is one here."""
    label, _, text = read_from.partition("\n")
    heading = f"### {label}\n" if label else ""
    # A table's head and one row of it, or a line.
    lines = text if "\n" in text else f"- {text}"
    items = extract(f"## Action items\n{heading}{lines}", day, people).items
    return items[0] if len(items) == 1 else None


def is_action_heading(name: str, version: int = VERSION) -> bool:
    """An action items heading, also with a note in brackets: "Action items (task - owner - deadline)"."""
    return "action" in (section_kind(name, version), section_kind(without_note(name).strip(), version))


def _ends_section(line, level: int, version: int) -> bool:
    # Sub-headings group the items (often by owner); a heading as high, or a known section, ends it.
    if line.heading is None or line.level is None:
        return False
    if is_action_heading(line.heading, version):
        # "# Follow-up" can be the title of the whole summary, with "## Action items" as one part of it.
        return line.level <= level or level == 1 or version < _INNER_HEADINGS
    return line.level <= level or is_known_section(line.heading, version)


def _is_about_the_group(line: SummaryLine, level: int, has_text: bool) -> bool:
    """Whether "To-dos" under the label "Kari" is still about Kari. A bold line or "To-dos:" has no level of
    its own, so after a task of Kari's, or "None", it can just as well be about everyone."""
    return line.level > level and not (has_text and line.level == PSEUDO_LEVEL)


def _section_items(
    lines: list[SummaryLine], day: date, people: frozenset[str], version: int
) -> list[ExtractedItem]:
    items: list[ExtractedItem] = []
    # The open table's columns; empty for a table without a task column, which holds no items.
    columns: list[str] = []
    head = ""
    in_table = False
    indent: int | None = None
    # The group label above the items since it with its level, and where they start in items.
    label: str | None = None
    level = 0
    group_start = 0
    # The first item since the last heading: under "Kari" and then "To-dos", it is not the group's first.
    part_start = 0
    # Whether anything but headings stands under the label yet.
    has_text = False
    # The lines whose owner is only the first word of their sentence.
    said: set[int] = set()

    def close_group() -> None:
        group = items[group_start:]
        owner = _label_owner(label, people, version) if label else None
        if owner is None:
            return
        # "Kari gets the list" under the label "Ola" is Ola's; "Send the list - Kari - Friday" is not.
        others = {item.line for item in group if item.owner and not _is_first_name(item.owner, owner)}
        known = is_known(owner, people)
        # The label may be a topic, such as "Budget", and is one when a line under it names someone else. The
        # items that nobody is named for are still theirs when it is someone the app knows.
        if others - said and not known:
            return
        kept = others - said if known else others
        items[part_start:] = [
            item if item.line in kept else replace(item, owner=owner) for item in items[part_start:]
        ]

    for line in lines:
        raw = as_read(line.text, version)
        if line.heading is not None and not line.fenced:
            close_group()
            in_table = False
            part_start = len(items)
            if is_action_heading(line.heading, version):
                indent = None
                if label and _is_about_the_group(line, level, has_text):
                    continue
                # "Follow-up" is no one's name.
                label = None
            else:
                label = _label_text(raw)
            level = line.level
            group_start = part_start
            has_text = False
            continue
        row = _TABLE_ROW.match(raw)
        was_table, in_table = in_table, bool(row)
        has_text = has_text or bool(raw.strip())
        if not raw.strip() or line.fenced:
            continue
        if row:
            if _TABLE_RULE.match(row.group(1)):
                continue
            cells = _cells(row.group(1))
            if not was_table:
                columns, head = _columns(cells, version), raw.strip()
            elif columns and (item := _table_item(cells, columns, day, people, version)):
                read_from = f"{label or ''}\n{head}\n{raw.strip()}"
                items.append(replace(item, line=line.index, read_from=read_from))
            continue
        bullet = BULLET.match(raw)
        if bullet:
            depth = len(raw) - len(raw.lstrip())
            if indent is None:
                indent = depth
            if depth > indent + 1:
                # A nested point belongs to the item above; it is not an item of its own.
                continue
            text = bullet.group(1)
        else:
            text = raw.strip()
        if says_no_tasks(text, version) or (_is_sample(text) and version >= _MORE_SHAPES):
            continue
        read = _read_line(text, people, version, bool(label and _label_owner(label, people, version)))
        # A plain sentence such as "These were agreed:" is not an item.
        if read.task and (bullet or not read.sentence):
            due = parse_due(read.due, day)
            read_from = f"{label or ''}\n{text}"
            items.append(
                ExtractedItem(
                    read.task, read.owner, read.due, due, line.index, read_from,
                    read.owner or read.unsure, read.in_task, read.note,
                )
            )
            if read.said:
                said.add(line.index)
    close_group()
    return items


# What the list says of a section's lines


@dataclass(frozen=True)
class OnPage:
    """What the page says of an item. A deadline that is a date is shown as that day, without the words it was
    said in, and any other in its words."""

    task: str
    owner: str | None
    due_text: str | None
    due: Due

    def says(self, words: Counter[str], label: Counter[str]) -> bool:
        """Whether it has these words, and those of the label over it as its owner."""
        owner, due = self.owner or "", self.due_text or ""
        if self.due.date and not self.due.approximate and not _is_day_alone(due, self.due.date):
            due = ""
        # A label "Berg" is not Kari Berg, but "Kari" is.
        names = [owner, *(part for name in _AND.split(owner) for part in (name, name.partition(" ")[0]))]
        is_owner = not label or any(label == _words(name) for name in names)
        return is_owner and words <= _words(f"{self.task} {owner} {due}")


def says_all(text: str, task: str, owner: str | None, due_text: str | None) -> bool:
    """Whether an item with these parts has every word that the text says."""
    return OnPage(task, owner, due_text, Due(None)).says(_words_said(text), Counter())


def _is_day_alone(text: str, day: date) -> bool:
    """Whether the date says as much as these words: "by Friday 18 December" and "tomorrow", but not "before
    18 December", "18 December (draft)" or "tonight"."""
    if "~" in text:
        # Struck out.
        return False
    text = plain_hyphens(text)
    value = _BY.sub("", _simple(text))
    if value in _WHOLE_DAYS or _simple(text) in _WHOLE_DAYS:
        return True
    if weekday := _LEADING_WEEKDAY.match(value):
        if _WEEKDAYS[re.match(_WEEKDAY, value)[0]] != day.weekday():
            return False
        value = value[weekday.end() :]
    return any(written.match(value) for written in (_ISO, _DAY_MONTH, _MONTH_DAY, _DOTTED, _SLASHED))


def _is_on_page(section: list[SummaryLine], pages: Mapping[int, list[OnPage]]) -> bool:
    """Whether the page says all that a section says, with the items of its lines."""
    head, *lines = section
    if not _is_bare_heading(head):
        return False
    # The words of the group label above, until an item under it has them.
    waiting = label = Counter()
    level = 0
    has_text = False
    columns: list[str] | None = None
    # The number that the last label, line and table row had.
    last_label = last_line = last_row = 0
    stands_in = False
    is_empty = not any(line.index in pages for line in lines)
    for line in lines:
        text = _LIST_MARK.sub("", plain_hyphens(line.text))
        if line.heading is not None and not line.fenced:
            text, last_label = _without_place(_LIST_NUMBER, text, last_label)
            columns = None
            is_inner = is_action_heading(line.heading) and _is_bare_heading(line)
            if is_inner and label:
                if _is_about_the_group(line, level, has_text):
                    continue
                if line.level > level:
                    # The list does not say that these stand under someone.
                    return False
            if waiting:
                return False
            level = line.level
            label = Counter() if is_inner else _words_said(text)
            waiting = label
            has_text = False
            continue
        has_text = has_text or bool(line.text.strip())
        text, last_line = _without_place(_LIST_NUMBER, text, last_line)
        row = _TABLE_ROW.match(text)
        if not row:
            columns = None
        elif columns is None:
            columns = [_column_name(name) for name in _cells(row.group(1))]
            kinds = _column_kinds(columns)
            if any(not kind and name not in _NUMBER_HEADS for name, kind in zip(columns, kinds, strict=True)):
                return False
            continue
        else:
            cells = row.group(1).split("|")
            for i, name in enumerate(columns if len(columns) == len(cells) else []):
                if name in _NUMBER_HEADS:
                    cells[i], last_row = _without_place(_ROW_NUMBER, cells[i].strip(), last_row)
            text = " | ".join(cells)
        if line.index in pages:
            said = _words_said(text)
            if not any(item.says(said, label) for item in pages[line.index]):
                return False
            waiting = Counter()
            stands_in = True
        elif _words(text) and not _is_sample(text):
            if _words_said(text) and not (is_empty and says_no_tasks(text)):
                return False
            # "None" is what the empty list says too.
            stands_in = True
    # There is nothing to show in the place of an empty section.
    return stands_in and not waiting


def _is_bare_heading(line: SummaryLine) -> bool:
    """The name of a section and nothing else; "Action items (task - owner - deadline)" says no more."""
    name = line.heading or ""
    note = name[len(without_note(name)) :].strip(" ()")
    return section_kind(name) == "action" or (_is_sample(note) if note else _is_task_name(name))


def _without_place(number: re.Pattern, text: str, last: int) -> tuple[str, int]:
    """The text without the number in front that is only its place, 1 or one more than the last, and that
    place."""
    match = number.match(text)
    if not match or int(match[1]) not in (1, last + 1):
        return text, last
    return text[match.end() :], int(match[1])


def _words_said(text: str) -> Counter[str]:
    """The words of a line, without the parts that only say that something is missing and the names of the
    others, such as "Owner:"."""
    text = only_me(" ".join(text.split()))
    if (inside := _LAST_BRACKET.search(text)) and len(parts := _BRACKET_SEPARATOR.split(inside[1])) > 1:
        text = " - ".join([text[: inside.start()], *parts])
    text = _DUE_IN_BRACKETS.sub("(", text)
    said = Counter()
    for part in _DASH.split(text):
        part = _DUE_LABEL.sub("", _OWNER_LABEL.sub("", part.strip()))
        # "No decisions yet" on the line of a task, under it or over it is about that task.
        if not is_none_line(part, sentences=False):
            said += _words(part)
    return said


def _words(text: str) -> Counter[str]:
    """How often each word, number and sign is in a text, without case and without the marks that only lay
    it out."""
    return Counter(re.findall(rf"[^\W_]+|[^\w\s{_LAYOUT}]", unicodedata.normalize("NFKC", text).casefold()))


def _is_first_name(name: str, whole: str) -> bool:
    """Whether the name is the whole one, or the first name of that one person."""
    name, whole = name.casefold(), whole.casefold()
    return name == whole or (whole.startswith(f"{name} ") and not _AND.search(whole))


def may_be_same(owner: str, other: str) -> bool:
    """Whether two owners share a person, as far as their names tell: "Berg" and "Kari Berg", "Kari" and
    "probably Kari", or "Ola" and "Kari og Ola", but not "Anne" and "Anne-Marie"."""
    names, others = (
        [set(re.findall(r"[\w'-]+", plain_hyphens(name.casefold().replace("’", "'"))))
         for name in _AND.split(who)]
        for who in (owner, other)
    )
    return any(one <= two or two <= one for one in names if one for two in others if two)


def _label_text(raw: str) -> str:
    text = plain_text(raw.strip().strip("#").strip()).strip().rstrip(":").strip()
    return _LIST_NUMBER.sub("", text)


def _label_owner(label: str, people: frozenset[str], version: int) -> str | None:
    """A group label ("Speaker 1") as the owner of its items; None for a generic word ("Other"), a time
    ("Next week") or anything longer than a name."""
    label = only_me(_OWNER_LABEL.sub("", label).strip(), version)
    simple = _simple(label)
    if simple in _GENERIC_LABELS:
        # Also when it is a name: "Andra" is "Others" in Swedish.
        return None
    if label in people:
        return label
    if not label or len(label) > MAX_LABEL_CHARS or len(label.split()) > MAX_LABEL_WORDS:
        return None
    if simple in _none_words(version)[0] or _NOT_AN_OWNER.search(label):
        return None
    if parse_due(label, _ANY_DAY).date is not None or _WEEKDAY_ONLY.match(simple):
        return None
    return None if _may_be_article(label, people) else sure_owner(label, people, version)


def _cells(row: str) -> list[str]:
    return [plain_text(cell).strip() for cell in row.split("|")]


def _column_name(head: str) -> str:
    # French has a space before the colon: "Responsable :".
    return head.lower().rstrip(":").rstrip()


def _column_kinds(names: list[str]) -> list[str]:
    """What the names over a table's columns stand for: "task", "owner", "due" or nothing."""
    kinds = {name: _TABLE_HEADERS.get(name, "") for name in names}
    if "taken" in kinds and "task" not in kinds.values() and not _DUTCH_OTHER_HEADS.isdisjoint(names):
        # The tasks in Dutch, and what is taken in English: "Task | Owner | Taken".
        kinds["taken"] = "task"
    elif "wie" in kinds and _DUTCH_TASK_HEADS.isdisjoint(names):
        # Who in Dutch, and how in German.
        kinds["wie"] = ""
    return [kinds[name] for name in names]


def _columns(heads: list[str], version: int) -> list[str]:
    """What each column of a table is: "task", "owner", "due" or nothing. Empty without a task."""
    names = [_column_name(head) for head in heads]
    columns = _column_kinds(names)
    known = {*every("task_column", version), *(["taken"] if version >= DUTCH.version else [])}
    if not any(name in known and column == "task" for name, column in zip(names, columns, strict=True)):
        return []
    # Of two heads for the same, such as "Action" and "Task", an item has only the last.
    return [column if column not in columns[i:] else "" for i, column in enumerate(columns, start=1)]


def _table_item(
    cells: list[str], columns: list[str], day: date, people: frozenset[str], version: int
) -> ExtractedItem | None:
    if len(cells) != len(columns):
        text = " | ".join(c for c in cells if c)
        return ExtractedItem(_clip(text, MAX_TASK_CHARS), None, None, Due(None)) if text else None
    fields = {name: cell for name, cell in zip(columns, cells, strict=True) if name}
    task = fields["task"]
    if not task or says_no_tasks(task, version):
        return None
    who, due_text = only_me(fields.get("owner", ""), version), _present(fields.get("due", ""), version)
    if version >= _DAY_IN_BRACKETS and due_text is None and (said := _WHO_AND_WHEN.fullmatch(who)):
        is_all = not said["dash"] and said["last"] is None
        if is_all and _is_who(said["who"], people, version) and _is_when(said["due"]):
            who, due_text = said["who"], _present(_DUE_LABEL.sub("", said["due"]), version)
    owner, note = sure_owner(who, people, version), ""
    if version >= _NOTE_AFTER_OWNER and not owner and (noted := _WHO_AND_NOTE.fullmatch(who)):
        name = noted["who"].strip()
        if not noted["rest"].strip(" .") and _is_help(noted["note"]) and _is_who(name, people, version):
            owner, note = sure_owner(name, people, version), noted["note"].strip()
            task = f"{task} ({note})"
    due = parse_due(due_text, day)
    named = owner or _present(who, version)
    return ExtractedItem(_clip(task, MAX_TASK_CHARS), owner, due_text, due, named=named, note=note)


def is_none_line(text: str, version: int = VERSION, sentences: bool = True) -> bool:
    """Whether it says that there are none, as an earlier version of the words would tell, also in a whole
    sentence."""
    # The versions before the sentences count as the one that brought them.
    missing, none_line, none_sentence = _none_words(max(version, _WHOLE_SENTENCES))
    simple = _simple(text)
    if simple in missing or none_line.match(simple):
        return True
    if version < _WHOLE_SENTENCES or not sentences:
        return False
    # Also "None - not stated - not stated" and "No tasks were assigned - not stated - not stated".
    parts = _SEPARATOR.split(" ".join(plain_hyphens(text).split()))
    said = [part for part in map(_simple, parts) if part not in missing]
    if len(said) == 1:
        return bool(none_line.match(said[0]) or none_sentence.fullmatch(said[0]))
    return not said


@dataclass(frozen=True)
class _Line:
    task: str
    owner: str | None = None
    due: str | None = None
    # What stands where the owner should, when it is not sure that it is one.
    unsure: str | None = None
    # The same, when it is still in the task because it can be a part of it. Empty when it says nobody.
    in_task: str | None = None
    # Not in any of the shapes with an owner or a deadline.
    sentence: bool = False
    # The owner is only what the sentence starts with.
    said: bool = False
    # Who helps, as it stands at the end of the task.
    note: str = ""


def name_starts(names: Iterable[str], version: int = VERSION) -> frozenset[str]:
    """What a line about one of these people can start with: the whole name, and the first name."""
    whole = {" ".join(as_read(name, version).split()) for name in names}
    first = {name.split()[0] for name in whole if name}
    # A whole name can be of any kind, such as "Kari (Sales)" and "de Vries".
    return frozenset(
        name for name in whole | first if len(name) > 1 and (name in whole or _is_name(name))
    )


def _read_line(text: str, people: frozenset[str], version: int, has_label: bool = False) -> _Line:
    """has_label tells that a label over the line can say who it is for."""
    plain = only_me(plain_text(text).strip(), version)
    line = _read_parts(plain, people, version)
    if version >= _DAY_IN_BRACKETS and (apart := _day_apart(plain, people, version, has_label)):
        other = _read_parts(apart, people, version)
        if other.owner and (line.owner or other.owner).casefold() == other.owner.casefold():
            return other
    if version >= _NOTE_AFTER_OWNER and not line.owner:
        for without, who, note in _notes_apart(plain, people, version, has_label):
            other = _read_parts(without, people, version)
            if other.owner and other.owner.casefold() == who.casefold():
                return replace(other, task=_clip(f"{other.task} ({note})", MAX_TASK_CHARS), note=note)
    return line


def _read_parts(plain: str, people: frozenset[str], version: int) -> _Line:
    parts = _SEPARATOR.split(plain)
    if labelled := _labelled(version).match(plain):
        line = _in_order(labelled["task"], labelled["owner"], labelled["due"], people, version)
        if line and version < _MORE_SHAPES and len(parts) == 1:
            line = replace(line, sentence=not _was_found(labelled["owner"], labelled["due"], version))
    elif version < _MORE_SHAPES:
        line = _in_order(*parts, people, version) if len(parts) == 3 else None
    else:
        line = _bracketed(plain, people, version) or _dashed(plain, people, version)
        if line is None:
            line = _starts_with_owner(plain, people, version, sentence=len(parts) == 1)
        elif not line.owner and not line.unsure and (first := _starts_with_owner(line.task, people, version)):
            # "Kari sends the offer - Friday".
            line = replace(first, due=line.due)
    if line:
        return line
    in_task = "" if len(parts) == 2 and _is_missing(parts[1], version) else None
    return _Line(_clip(plain, MAX_TASK_CHARS), in_task=in_task, sentence=len(parts) == 1)


def _day_apart(plain: str, people: frozenset[str], version: int, has_label: bool) -> str | None:
    """ "Send the offer - Kari (Friday)" as "Send the offer - Kari - Friday". Nothing else in brackets after a
    name is a deadline: "Kari (unclear)", "me (or Kari)". Someone the app does not know is only taken from
    "task - owner (deadline)", as "Oslo (Friday)" and "Tomorrow (Friday)" look like that too."""
    said = _WHO_AND_WHEN.fullmatch(plain)
    if not said or not said["dash"] or not is_nothing(said["last"], version) or not _is_when(said["due"]):
        return None
    task, who = said["task"], said["who"]
    if not _is_owner(who, people) and (has_label or not _can_be_for(who, task, people, version)):
        return None
    return f"{task}{said['dash']}{who} - {said['due']}"


def _can_be_for(who: str, task: str, people: frozenset[str], version: int) -> bool:
    """Whether the task before it can be for someone that the app does not know."""
    # "Jonas - Testing (Friday)": Jonas may be who it is for.
    is_names = not is_known(task, people) and all(" " not in n and _is_name(n) for n in _AND.split(task))
    return not is_names and not _SEPARATOR.search(task) and _is_who(who, people, version)


def _notes_apart(
    plain: str, people: frozenset[str], version: int, has_label: bool
) -> Iterable[tuple[str, str, str]]:
    """The line without the note after someone in it, with that name and the note, for each part that can say
    who: "Bake the cake - Kari (with help from Ola)", "Kari (with Ola): bake the cake". Someone the app does
    not know is only taken from "task - owner (note)", as in _day_apart."""
    edges = [0, *(edge for dash in _SEPARATOR.finditer(plain) for edge in dash.span()), len(plain)]
    parts = list(zip(edges[::2], edges[1::2], strict=True))
    # Who it is stands first or in one of the last two, however many dashes the task has.
    for start, end in dict.fromkeys([parts[0], *parts[-2:]]):
        said = _WHO_AND_NOTE.fullmatch(plain, start, end)
        if not said or not _is_help(said["note"]):
            continue
        named = said["who"].strip()
        before = plain[: edges[edges.index(start) - 1]] if start else ""
        # In "Lena Berg - Testing (with Ola)" Lena Berg may be who it is for.
        is_after_task = before and not has_label and not all(map(_is_name, _AND.split(before)))
        if _is_owner(named, people) or (is_after_task and _can_be_for(named, before, people, version)):
            without = f"{plain[:start]}{said['who']}{said['rest']}{plain[end:]}"
            yield without, _OWNER_LABEL.sub("", named), said["note"].strip()


def _is_help(note: str) -> bool:
    """Whether the note after a name only says who helps. After "Kari (or Ola)", "Kari (Ola)" and
    "Kari (sales)" it can be somebody else's, so those name nobody."""
    is_unsure = _UNCLEAR.search(note) or _NOT_ONLY_HELP.search(note)
    return bool(_WITH_HELP.match(note.strip())) and not is_unsure


def _is_who(value: str, people: frozenset[str], version: int) -> bool:
    """Whether it is someone and no day: "Tomorrow", "Next Fri", "Mitte Januar", "EOD"."""
    if is_known(value, people):
        return True
    if not sure_owner(value, people, version) or value.isupper() or _WEEKDAY_ONLY.match(_simple(value)):
        return False
    days = _DAY_NAMES | _MONTHS.keys()
    if any(word.casefold() in days and word not in _MONTHS_AND_NAMES for word in value.split()):
        return False
    return all(parse_due(part, _ANY_DAY).date is None for part in (value, *_AND.split(value)))


def _is_when(value: str) -> bool:
    if label := _DUE_LABEL.match(value):
        # Not "deadline: Friday, owner: Lena".
        return not re.search(r"[^\W\d]\s*:", value[label.end() :])
    return _is_clear_day(value)


def _was_found(owner: str, due: str, version: int) -> bool:
    """Whether the versions before _MORE_SHAPES took one of the two, by the words that they knew: a deadline,
    or an owner that is one person or a label."""
    missing = {*every("missing", version), *_NO_WORDS}
    if _simple(due) not in missing:
        return True
    unsure = rf"[(?/]|\b(?:{pattern('unsure_pattern', version)})\b"
    if _simple(owner) in missing or re.search(unsure, owner, re.IGNORECASE):
        return False
    labels = f"{pattern('me_pattern', version)}|{pattern('speaker_pattern', version)}"
    if re.fullmatch(labels, owner, re.IGNORECASE):
        return True
    words = owner.split()
    return len(words) <= 3 and all(w[0].isupper() and re.sub("[.-]", "", w).isalpha() for w in words)


def _in_order(task: str, owner: str, due: str, people: frozenset[str], version: int) -> _Line | None:
    task = task.strip().rstrip(" :;,")
    owner = _label("owner_label", version).sub("", owner.strip())
    due = _label("due_label", version).sub("", due.strip()).rstrip(" .;")
    if not task or len(owner.split()) > MAX_OWNER_WORDS or len(due.split()) > MAX_DUE_WORDS:
        return None
    name = sure_owner(owner, people, version)
    unsure = None if name else _present(owner, version)
    return _Line(_clip(task, MAX_TASK_CHARS), name, _present(due, version), unsure)


def _bracketed(plain: str, people: frozenset[str], version: int) -> _Line | None:
    """ "Send the offer (Kari - Friday)" or "(Kari, Friday)": only when it is sure who and when, since
    brackets hold all kinds of things, such as "(Friday, 4 December)" and "(Oslo, 14 January)"."""
    task, bracket, inside = plain.rstrip(" .").rpartition("(")
    parts = _BRACKET_SEPARATOR.split(inside[:-1].strip()) if inside.endswith(")") else []
    if not bracket or len(parts) != 2 or ")" in inside[:-1] or _SEPARATOR.search(task):
        return None
    owner, due = parts
    if is_known(owner, people) or _OWNER_LABEL.match(owner):
        is_sure = _is_clear_day(due) or _is_missing(due, version)
    else:
        owner, is_sure = "", _is_missing(owner, version) and _is_clear_day(due)
    return _in_order(task, owner, due, people, version) if is_sure else None


def _dashed(plain: str, people: frozenset[str], version: int) -> _Line | None:
    """The parts between dashes: "task - owner - deadline", also with the owner first, with more dashes in
    the task, or with one of the two left out."""
    dashes = _between_parts(plain, people, version)
    edges = [0, *(edge for dash in dashes for edge in dash.span()), len(plain)]
    parts = [plain[start:end] for start, end in zip(edges[::2], edges[1::2], strict=True)]
    if len(parts) == 1:
        return None
    first, last = parts[0], parts[-1]
    starts = is_known(first, people)
    names_first = all(_is_name(name) for name in _AND.split(first))
    starts_with_names = names_first and not _may_be_article(first, people)
    if len(parts) == 2:
        if _is_owner(last, people):
            return _in_order(first, last, "", people, version)
        if starts:
            # "Kari - Friday" has no task.
            return _in_order(last, first, "", people, version) if not _is_clear_day(last) else None
        is_due = _DUE_LABEL.match(last) or _is_clear_day(last)
        return _in_order(first, "", last, people, version) if is_due else None
    middle = _OWNER_LABEL.sub("", parts[-2])
    before_last = plain[: dashes[-1].start()]
    closed = _is_clear_day(last) or _is_missing(last, version)
    if starts and not is_known(middle, people) and not _is_missing(middle, version):
        # "Kari - Send the offer - next month", and "Kari - Send the offer - when Berg has seen it".
        short = len(last.split()) <= MAX_SHORT_DUE_WORDS and not is_known(last, people)
        closed = closed or (len(parts) == 3 and short)
        rest = (before_last if closed else plain)[dashes[0].end() :]
        return _in_order(rest, first, last if closed else "", people, version)
    may_be_first = sure_owner(first, people, version) or _is_missing(first, version)
    is_task = may_be_first and _may_be_article(middle, people)
    sure = None if is_task else sure_owner(middle, people, version)
    is_owner = sure or _is_missing(middle, version) or _UNCLEAR.search(middle)
    if not starts and not _OWNER_LABEL.match(parts[-2]):
        is_day = _is_clear_day(middle) or _is_day_span(middle)
        if _is_owner(last, people):
            if is_day or _is_missing(middle, version) or _DUE_LABEL.match(middle):
                # "Send the offer - Friday - Kari".
                return _in_order(plain[: dashes[-2].start()], last, middle, people, version)
            if not is_owner and not starts_with_names:
                # "Send the offer - to the customer - Kari".
                return _in_order(before_last, last, "", people, version)
        elif is_day and len(parts) == 3 and not starts_with_names and not _is_clear_day(last):
            # "Send the offer - Friday - Urgent": who or what comes last is not known.
            line = _in_order(first, "", middle, people, version)
            return replace(line, unsure=_present(last, version)) if line else None
    if len(parts) == 3:
        if names_first and not is_owner:
            # "Jonas - Send the offer - Friday": Jonas may be a person or a topic, so both stay in the task.
            line = _in_order(before_last, "", last, people, version) if closed else None
            return replace(line, in_task=middle) if line and _may_be_name(middle) else line
        line = _in_order(*parts, people, version)
        # "alle - Sjekke en Tesla - en uke": the middle is the task, and no owner.
        return replace(line, owner=None, unsure=middle) if line and is_task else line
    if (
        is_known(middle, people)
        or _OWNER_LABEL.match(parts[-2])
        or (closed and (sure_owner(middle, people, version) or _is_missing(middle, version)))
    ):
        return _in_order(plain[: dashes[-2].start()], middle, last, people, version)
    return None


def _between_parts(plain: str, people: frozenset[str], version: int) -> list[re.Match[str]]:
    """The dashes between the parts of a line. The one in "the hotel 10 - 12 January" or "Monday - Friday" is
    within a part."""
    found: list[re.Match[str]] = []
    dashes = list(_SEPARATOR.finditer(plain))
    for dash, following in zip_longest(dashes, dashes[1:]):
        part = plain[found[-1].end() if found else 0 : dash.start()]
        # Never the whole rest of the line: copied for each dash, a long one takes far longer than its parts.
        next_part = plain[dash.end() : following.start() if following else None]
        after = plain[dash.end() : dash.end() + MAX_FIELD_CHARS]
        # "Send it - Team 2 - 12 January": the template has the owner there.
        in_owner_place = len(dashes) == 2 and len(found) == 1 and _is_clear_day(plain[dash.end() :])
        if in_owner_place:
            first = plain[: found[0].start()]
            in_owner_place = not is_known(first, people) and not _is_name(first)
        # "Budget - Team 2 - 12 January", but not "Gather team 2 - 12 January".
        is_team = found and _TEAM.fullmatch(part) and _is_clear_day(next_part)
        if is_team and not is_known(plain[: found[0].start()], people):
            found.append(dash)
        elif not _is_span(part, next_part, after, people, version, in_owner_place):
            found.append(dash)
    return found


def _is_span(
    part: str, who: str, after: str, people: frozenset[str], version: int, in_owner_place: bool
) -> bool:
    """Whether the dash between them is within a span of days or numbers. `who` is what stands after it until
    the next dash, and `after` the start of all that does."""
    days = _MONTHS.keys() | _WEEKDAYS.keys()
    if part in people or (sure_owner(who, people, version) and who.lower() not in days):
        # "The invoice for May - Jan-Erik - Friday".
        return False
    end = part[-MAX_FIELD_CHARS:]
    if any(first.search(end) and last.match(after) for first, last in _WEEKDAY_SPANS):
        return True
    if _ENDS_WITH_SPEAKERS.search(end) or _OWNER_LABEL.sub("", part) in _MONTHS_AND_NAMES:
        # "Send it - Speaker 1 and 2 - 12 January", and "Send it - Jan - mars".
        return False
    days = [(first.search(end), last.match(after)) for first, last in _DAY_SPANS]
    if any(first and last and _runs_forward(first[0], last[0]) for first, last in days):
        return True
    numbers = [first.search(end) for first, last in _NUMBER_SPANS if last.match(after)]
    return any(number and (not in_owner_place or number.start() == 0) for number in numbers)


def _runs_forward(first: str, last: str) -> bool:
    """Whether a span can go from the one day to the other: "28 December - 3 January" does, over the new year,
    but the deadline in "the meeting 20 January - 15 January" and "version 16.2 - 20 January" is no end of a
    span."""
    if re.fullmatch(r"\d{1,2}\.\d{1,2}", first) and re.search(r"[^\W\d_]", last):
        return False
    start, end = (parse_due(day, _ANY_DAY).date for day in (first, last))
    if not start or not end:
        return True
    if _HAS_YEAR.search(first) and _HAS_YEAR.search(last):
        return start < end
    days = end.timetuple().tm_yday - start.timetuple().tm_yday
    return days > 0 or days + 366 <= MAX_DAYS_OVER_NEW_YEAR


def _starts_with_owner(
    plain: str, people: frozenset[str], version: int, sentence: bool = False
) -> _Line | None:
    """ "Kari sends the offer" and "Kari: send the offer" are Kari's; the first stays as it is."""
    match = _start(people, version >= _FIRST_ME).match(plain)
    if not match:
        return None
    if match["said"] and version >= _WANTS_OF_OTHERS and is_wish_of(match["said"], plain):
        return None
    task = plain[match.end() :].strip() if match["colon"] else plain
    # "Jag" alone would be somebody with that name.
    owner = match["owner"] or (match["first_me"] or "").casefold() or match["said"]
    if match["short_me"]:
        # "J'envoie la liste".
        owner = "je"
    return _Line(_clip(task, MAX_TASK_CHARS), owner, sentence=sentence, said=not match["colon"])


@lru_cache(maxsize=64)
def _start(people: frozenset[str], has_first_me: bool) -> re.Pattern:
    names = "|".join(re.escape(name) for name in sorted(people, key=len, reverse=True)) or r"(?!)"
    # The last + stops the search from trying every way to read a long list of names.
    several = rf"(?:{names})(?:(?:{_AND.pattern})(?:{names}))*+"
    speaker = rf"(?i:{pattern('speaker_pattern')})"
    # Only before a word that says what someone does: "Mark the tickets" and "Kari or Ola sends it" name
    # nobody. "I" is another word in Danish, so "me" goes with the words of its own language.
    does = rf"(?=\s+(?:%s)\b(?!['’]|\s+(?:{pattern('unsure_pattern')})\b))"
    me = "|".join(rf"(?i:{w.me_pattern}){does % w.does_pattern}" for w in LANGUAGES if w.me_pattern)
    first_me = "|".join(
        w.first_me_pattern + does % w.does_pattern for w in LANGUAGES if w.first_me_pattern and has_first_me
    ) or r"(?!)"
    return re.compile(
        rf"(?P<owner>{several}|(?i:{pattern('me_pattern')})|{speaker})(?P<colon>\s*:(?=\s+\S))"
        rf"|(?P<said>(?:{several}|{speaker}(?<=\d)){does % pattern('does_pattern')}|{me}"
        rf"|(?P<first_me>{first_me})|(?P<short_me>{pattern('short_me_pattern')})"
        # "J'envoie peut-être la liste" is unsure.
        rf"(?!\S+\s+(?:{pattern('unsure_pattern')})\b))"
    )


def starts_with(task: str, owner: str) -> bool:
    """Whether the task is a sentence that begins with its owner, also with "J'" for "je"."""
    is_short = owner.casefold() == "je" and re.match(pattern("short_me_pattern"), task)
    return bool(is_short or re.match(rf"{re.escape(owner)}(?!\w)", task, re.IGNORECASE))


def is_wish_of(owner: str, task: str) -> bool:
    """Whether the task is what the owner wants somebody else to do: "Jeg vil at Lena booker skolen"."""
    return task.startswith(owner) and bool(_WANTS.match(task, len(owner)))


def only_me(text: str, version: int = VERSION) -> str:
    """The text with "me" for "me (the one who recorded)" and "Jeg («me»)", which say no more than that."""
    if version < _ME_WITH_NOTE:
        return text

    def me(match: re.Match[str]) -> str:
        word = match["word"]
        after = _AFTER_OWNER_IN_LIST if match["open"] else _AFTER_OWNER
        if match.start() > 0 and not after.match(text, match.end()):
            return match[0]
        # "Jag" and "Meg" can be names, but not with such a note. "EG" is a company.
        if word == "Meg" or (not _ME.fullmatch(word) and not word.isupper()):
            word = word.casefold()
        return match["before"] + word if _ME.fullmatch(word) else match[0]

    return _WORD_WITH_NOTE.sub(me, text)


def is_known(value: str, people: frozenset[str]) -> bool:
    """Whether the value is surely who: people of the meetings, or labels a transcript line starts with."""
    value = value.strip()
    return value in people or all(n in people or _SPEAKER_LABEL.fullmatch(n) for n in _AND.split(value))


def _may_be_article(value: str, people: frozenset[str]) -> bool:
    """Whether "Julien et Camille" may as well be a Norwegian task, as nobody knows any of the two:
    "Bestille et Teams-rom"."""
    return bool(_MAYBE_AN_ARTICLE.search(value)) and not any(is_known(n, people) for n in _AND.split(value))


def _is_owner(value: str, people: frozenset[str]) -> bool:
    return bool(_OWNER_LABEL.match(value)) or is_known(value, people)


def _is_missing(value: str, version: int) -> bool:
    return bool(value.strip()) and is_nothing(value, version)


def _is_clear_day(value: str) -> bool:
    """Whether the value can only be a deadline: not "1.2" or "3 days", and not "Tor", who may be a person."""
    value = _DUE_LABEL.sub("", value)
    # The end of "(Monday - Friday)" is not one either.
    whole = value.count("(") == value.count(")") and len(value.split()) <= MAX_DUE_WORDS
    bare = _simple(without_note(value) or value)
    return whole and parse_due(value, _ANY_DAY).date is not None and not _MAYBE_A_DAY.match(bare)


def _is_day_span(value: str) -> bool:
    """ "Monday - Friday" and "10 - 12 January", and nothing more than that."""
    first, *rest = _SEPARATOR.split(value, maxsplit=1)
    return bool(rest) and _is_clear_day(rest[0]) and (re.fullmatch(_NUMBER, first) or _is_clear_day(first))


def _is_sample(text: str) -> bool:
    """The template's own "task - owner - deadline", which small models copy."""
    names = [_simple(part).strip("<>") for part in _SEPARATOR.split(plain_text(text))]
    return [_TABLE_HEADERS.get(name) for name in names] == ["task", "owner", "due"]


def sure_owner(value: str, people: frozenset[str] = frozenset(), version: int = VERSION) -> str | None:
    """Who the summary was sure of, as names alone, one or more, or a team: "Kari (unclear)", "probably
    Kari" or "Kari took the lead" is no owner. One of the people is, whatever the name is like."""
    value = value.strip()
    if value in people:
        return _clip(value, MAX_FIELD_CHARS)
    names = _AND.split(value)
    if any(name not in people and (_UNCLEAR.search(name) or not _is_person(name)) for name in names):
        return None
    return _present(value, version)


def people_in(owner: str, people: Collection[str] = ()) -> list[str]:
    """The people of an owner, each alone: "Kari og Ola" is two. What someone typed can be any text, and
    there only a comma is sure to be between two. people are names of any kind, in small letters and with
    plain hyphens."""
    is_known = lambda name: plain_hyphens(name).casefold() in people  # noqa: E731
    if is_known(owner.strip()):
        return [owner.strip()]
    names = _AND.split(owner.strip())
    if all(is_known(name) or _is_person(plain_hyphens(name)) for name in names):
        return names
    return [name for part in owner.split(",") if (name := part.strip())]


def each_person(owner: str, name_of: Callable[[str], str], people: Collection[str] = ()) -> str:
    """The owner with each of its people under another name, once each, and the words between them kept."""
    several = len(people_in(owner, people)) > 1
    parts = re.split(f"({_AND.pattern})", owner, flags=re.IGNORECASE) if several else [owner]
    text = ""
    seen: set[str] = set()
    for i in range(0, len(parts), 2):
        name = name_of(parts[i])
        if name.casefold() not in seen:
            text += (parts[i - 1] if text else "") + name
            seen.add(name.casefold())
    return text


def _is_person(value: str) -> bool:
    if _TEAM.fullmatch(value):
        return not _NOT_A_TEAM.search(value)
    return _is_name(value) and value.casefold() not in _DAY_NAMES


def is_one_name(value: str) -> bool:
    """Whether it looks like somebody's name, and not like a team, everyone or "Speaker 1"."""
    is_team = _TEAM.fullmatch(value) or _SPEAKER_LABEL.fullmatch(value) or value.casefold() in _GENERIC_LABELS
    return not is_team and _is_person(value)


def _is_name(value: str) -> bool:
    """One to three capitalised words, or a label a transcript line starts with."""
    if _SPEAKER_LABEL.fullmatch(value):
        return True
    words = [w for i, w in enumerate(value.split()) if i == 0 or w not in _NAME_PARTICLES]
    return 0 < len(words) <= 3 and all(
        w[0].isupper() and re.sub(r"[.'’-]", "", w).isalpha() for w in words
    )


def _may_be_name(value: str) -> bool:
    """ "de Vries": a name after words that names can start with, but not "marketing", nor "der Einkauf",
    which is German for "the purchase"."""
    words = value.split()
    if words and words[0] in _GERMAN_THE:
        return False
    while words and words[0] in _NAME_PARTICLES:
        del words[0]
    return bool(words) and _is_name(" ".join(words))


def is_nothing(value: str | None, version: int = VERSION) -> bool:
    """Whether an owner or a deadline only says that there is none: "not stated"."""
    return _present(value or "", version) is None


def _present(value: str, version: int) -> str | None:
    value = value.strip()
    if not value or _simple(value) in _none_words(version)[0]:
        return None
    return _clip(value, MAX_FIELD_CHARS)


def _simple(text: str) -> str:
    text = _MARKS.sub("", plain_text(text)).strip().rstrip(".!:;,").strip().lower()
    return " ".join(text.split())


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


# Due dates

_MONTHS = {name: number + 1 for name, number in numbered("months").items()}
_WEEKDAYS = numbered("weekdays")
_NUMBERS = {name: number + 1 for name, number in numbered("numbers").items()}
# The short forms are left out, since Tor is a name too.
_DAY_NAMES = frozenset(name for name in _WEEKDAYS if len(name) > 4)
_MONTH = "|".join(sorted(_MONTHS, key=len, reverse=True))
_WEEKDAY = "|".join(sorted(_WEEKDAYS, key=len, reverse=True))
_ORDINAL = pattern("ordinal_pattern")
_PREFIX = re.compile(rf"^(?:{_any('by')}|{_any('before')})\s+")
_BY = re.compile(rf"^(?:(?:{_any('by')})\s+)+")
# A number in front of one of these is not the place in a list, nor is one in front of a small letter:
# "10. januar", "2. Quartal" and "1. utkast".
_LIST_NUMBER = re.compile(
    rf"^\s*(\d{{1,3}})[.)]\s+(?![^\W\d_A-ZÀ-ÖØ-ÞŒ]|(?i:{_MONTH}|{pattern('period_pattern')})\b)"
)
_ISO = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_HAS_YEAR = re.compile(r"\d{4}|[./]\d{1,2}[./]\d{2}")
_DAY_MONTH = re.compile(rf"^(\d{{1,2}})(?:{_ORDINAL}|\.)?\s+(?:of\s+)?({_MONTH})\.?,?(?:\s+(\d{{4}}))?$")
_MONTH_DAY = re.compile(rf"^({_MONTH})\.?\s+(\d{{1,2}})(?:{_ORDINAL})?,?(?:\s+(\d{{4}}))?$")
_DOTTED = re.compile(r"^(\d{1,2})\.(\d{1,2})(?:\.(\d{4}|\d{2}))?$")
_SLASHED = re.compile(r"^(\d{1,2})/(\d{1,2})(?:/(\d{4}))?$")
# Also "Freitag, den 8. Januar" and "fredag den 8. januar".
_LEADING_WEEKDAY = re.compile(rf"^(?:{_WEEKDAY})\.?,?\s+(?:de[nm]\s+)?(?=\d|{_MONTH})")
_NEXT = pattern("next_pattern")
_WEEKDAY_ONLY = re.compile(rf"^(?:(?:{_NEXT}|{pattern('this_pattern')})\s+)?({_WEEKDAY})$")
_NEXT_WEEKDAY = re.compile(rf"^(?:{_NEXT})\s")
_WEEK_UNITS = frozenset(every("week_unit"))
_IN_SPAN = re.compile(
    rf"^(?:{_any('within')}|{pattern('within_pattern')})?\s*(\d{{1,2}}|{'|'.join(_NUMBERS)})\s+({_any('day_unit')}|{_any('week_unit')})$"
)
_MAYBE_A_DAY = re.compile(
    rf"^(?:\d{{1,2}}[./]\d{{1,2}}|(?:\d{{1,2}}|{'|'.join(_NUMBERS)})\s+(?:{_any('day_unit')}|{_any('week_unit')})"
    rf"|{'|'.join(_WEEKDAYS.keys() - _DAY_NAMES)})$"
)


def _span(first: str, last: str) -> tuple[re.Pattern, re.Pattern]:
    """The two sides of a dash that is within a span."""
    return re.compile(rf"(?<![\w.,:/])(?:{first})$", re.IGNORECASE), re.compile(last, re.IGNORECASE)


_NUMBER = rf"\d{{1,2}}(?:{_ORDINAL})?\.?"
_MONTH_NAME = rf"(?:{_MONTH})\b\.?"
_OF_MONTH = rf"\s+(?:of\s+)?{_MONTH_NAME}(?:,?\s+\d{{4}})?"
_ANY_WEEK = rf"(?:{pattern('week_number_pattern')})\s*\d{{1,2}}"
# Any day that parse_due reads, also with its weekday.
_DAY = (
    rf"(?:(?:{_WEEKDAY})\b\.?,?\s+(?:de[nm]\s+)?)?(?:{_NUMBER}{_OF_MONTH}|\d{{4}}-\d{{2}}-\d{{2}}"
    rf"|{_MONTH_NAME}\s+{_NUMBER}(?:,?\s+\d{{4}})?|\d{{1,2}}([./])\d{{1,2}}(?:\1(?:\d{{4}}|\d{{2}}))?\.?)"
)
_DAY_SPANS = (
    _span(_DAY, rf"{_DAY}|{_NUMBER}(?![.,:/-]?\d)"),
    _span(r"\d{1,2}\.", r"\d{1,2}\.\d{1,2}\b"),
    _span(_ANY_WEEK, _ANY_WEEK),
    _span(pattern("time_pattern"), rf"(?:{pattern('time_pattern')})\b"),
    # But "the budget for January - Jan - Friday" is Jan's.
    _span(rf"{_MONTH_NAME}(?:\s+\d{{4}})?", rf"(?!(?-i:Jan)\s+[-–—|]\s){_MONTH_NAME}(?!\s+\d{{1,2}}\b)"),
)
_WEEKDAY_SPANS = tuple(
    _span(rf"(?:{days})\b\.?(?:,?\s+(?:de[nm]\s+)?{_NUMBER}(?:{_OF_MONTH})?)?", rf"(?:{days})\b")
    # Both long or both short. Tor may be a person, and tor is not.
    for days in ("|".join(_DAY_NAMES), rf"(?!(?-i:Tor)\b)(?:{'|'.join(_WEEKDAYS.keys() - _DAY_NAMES)})")
)
_MONTHS_AND_NAMES = frozenset({"Jan", "April", "Avril", "May", "Mai", "Mei", "June", "August"})
_ANY_NUMBER = rf"\d+(?::\d\d|{_ORDINAL})?\.?"
_NUMBER_SPANS = (
    _span(_NUMBER, rf"{_NUMBER}{_OF_MONTH}"),
    # "10:00 - 11:30" and "50 - 100 people", but not "500 - 12 January" or "part 2 - 12.01.2027".
    _span(_ANY_NUMBER, rf"{_ANY_NUMBER}(?![.,:/-]?\d|{_OF_MONTH}\b)"),
)
_ENDS_WITH_SPEAKERS = re.compile(
    rf"\b(?:{pattern('speaker_pattern')})(?<=\d)(?:(?:{_AND.pattern})\d+)*$", re.IGNORECASE
)
_WEEK_NUMBER = re.compile(rf"^(?:{pattern('week_number_pattern')})\s*(\d{{1,2}})$")
_END_OF = re.compile(rf"^(?:{pattern('end_of_pattern')})\s+({_MONTH})$")
_BEFORE_CHRISTMAS = re.compile(rf"^(?:{pattern('before_christmas_pattern')})$")
_TIME = re.compile(rf",?\s+(?:{pattern('time_pattern')})$")
_NEXT_WEEK = re.compile(rf"^(?:{pattern('next_week_pattern')})$")
_THIS_WEEK = re.compile(rf"^(?:{pattern('this_week_pattern')})$")
_END_OF_MONTH = re.compile(rf"^(?:{pattern('end_of_month_pattern')})$")
_WHOLE_DAYS = {
    word: days
    for days, field in enumerate(("today", "tomorrow", "day_after_tomorrow"))
    for word in every(field)
}
_RELATIVE_DAYS = _WHOLE_DAYS | dict.fromkeys(every("part_of_today"), 0)


def parse_due(text: str | None, day: date) -> Due:
    """The date a deadline names, when that is clear. Weekdays and weeks are counted from the meeting's
    day and marked approximate; anything else, such as "soon" or 3/4, gets no date."""
    if not text:
        return Due(None)
    # "Friday (tentative)" is Friday.
    value = whole = _simple(without_note(text) or text)
    while (stripped := _PREFIX.sub("", value)) != value:
        value = stripped
    value = _LEADING_WEEKDAY.sub("", value)

    if match := _ISO.match(value):
        return Due(_date(int(match[1]), int(match[2]), int(match[3])))
    if match := _DAY_MONTH.match(value):
        return Due(_day_month(int(match[1]), _MONTHS[match[2]], match[3], day))
    if match := _MONTH_DAY.match(value):
        return Due(_day_month(int(match[2]), _MONTHS[match[1]], match[3], day))
    if match := _DOTTED.match(value):
        return Due(_day_month(int(match[1]), int(match[2]), match[3], day))
    if match := _SLASHED.match(value):
        first, second = int(match[1]), int(match[2])
        if first > 12 >= second:
            return Due(_day_month(first, second, match[3], day))
        if second > 12 >= first:
            return Due(_day_month(second, first, match[3], day))
        if first == second:
            return Due(_day_month(first, first, match[3], day))
        return Due(None)
    for said in (value, whole):
        if said in _RELATIVE_DAYS:
            return Due(day + timedelta(days=_RELATIVE_DAYS[said]))
    if match := _WEEKDAY_ONLY.match(value):
        if _NEXT_WEEKDAY.match(value):
            # The coming one or the one in the week after: either could be meant.
            return Due(None)
        ahead = (_WEEKDAYS[match[1]] - day.weekday() - 1) % 7 + 1
        return Due(day + timedelta(days=ahead), approximate=True)
    if _NEXT_WEEK.match(value) or _NEXT_WEEK.match(whole):
        return Due(day + timedelta(days=7 - day.weekday() + 4), approximate=True)
    if _THIS_WEEK.match(value):
        return Due(max(day, day + timedelta(days=4 - day.weekday())), approximate=True)
    if _END_OF_MONTH.match(value):
        return Due(day.replace(day=monthrange(day.year, day.month)[1]), approximate=True)
    # Also as it was written: "inden for to uger" starts with a word that goes before a day too.
    if match := _IN_SPAN.match(value) or _IN_SPAN.match(whole):
        count = int(match[1]) if match[1].isdigit() else _NUMBERS[match[1]]
        unit = 7 if match[2] in _WEEK_UNITS else 1
        return Due(day + timedelta(days=count * unit), approximate=True)
    if match := _WEEK_NUMBER.match(value):
        friday = _soonest(day, lambda year: _friday(year, int(match[1])))
        return Due(friday, approximate=friday is not None)
    if match := _END_OF.match(value):
        month = _MONTHS[match[1]]
        last = _soonest(day, lambda year: date(year, month, monthrange(year, month)[1]))
        return Due(last, approximate=True)
    if _BEFORE_CHRISTMAS.match(whole):
        return Due(_soonest(day, lambda year: date(year, 12, 23), past_days=0), approximate=True)
    # "Monday morning" and "10 January at 12" are more than the day alone.
    if (without_time := _TIME.sub("", value)) != value:
        due = parse_due(without_time, day)
        return replace(due, approximate=due.date is not None)
    return Due(None)


def _friday(year: int, week: int) -> date | None:
    try:
        return date.fromisocalendar(year, week, 5)
    except ValueError:
        return None


def _soonest(
    meeting: date, in_year: Callable[[int], date | None], past_days: int = PAST_DAYS_FOR_NEXT_YEAR
) -> date | None:
    """The day in the meeting's year, or in the next one when it was too long before the meeting."""
    found = in_year(meeting.year)
    return in_year(meeting.year + 1) if found and (meeting - found).days > past_days else found


def _date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _day_month(day_of_month: int, month: int, year: str | None, meeting: date) -> date | None:
    if year:
        full = int(year) + (2000 if len(year) == 2 else 0)
        return _date(full, month, day_of_month)
    found = _date(meeting.year, month, day_of_month)
    if found is None and month == 2 and day_of_month == 29:
        found = _date(meeting.year + 1, month, day_of_month)
    if found is not None and found < meeting - timedelta(days=PAST_DAYS_FOR_NEXT_YEAR):
        found = _date(meeting.year + 1, month, day_of_month)
    return found

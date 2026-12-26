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

from meetingnotes.core.code_match import (
    BULLET,
    SummaryLine,
    is_known_section,
    plain_text,
    section_kind,
    summary_lines,
    without_note,
)
from meetingnotes.core.summary_words import LANGUAGES, VERSION, every, numbered, pattern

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
_TASK_LABEL = _label("task_column", VERSION)
# Between "Owner: Kari" and "Deadline: Friday" on one line.
_BETWEEN_LABELS = re.compile(
    rf"(?:\s+[-–—|]\s+|\s*[,;]\s*)(?=(?:{_any('owner_label')}|{_any('due_label')})\s*:)", re.IGNORECASE
)
_DETAIL_LABEL = _label("detail_label", VERSION)
# "Action item 1", with the task itself in a line under it.
_NUMBERED_TASK = re.compile(rf"(?:(?:{_any('task_column')})\s+)?#?\d+", re.IGNORECASE)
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
_LAYOUT = r"""*_`#\[\](){}|\-–—:;,.…!'"“”„«»‘’<>\\•"""
_LABEL_HASHES = re.compile(r"^\s*#+\s*|\s*#+\s*$")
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
MISSING = frozenset({*every("missing"), *_NO_WORDS} - {""})
# The first version of the words from which a line is read in more shapes than "task - owner - deadline".
_MORE_SHAPES = 3
# The first version that takes the owner and the deadline on the lines under a task as the task's.
_LINES_UNDER = 4
# A day that says nothing, to find out whether a text names a date at all. Its year has a 29 February and a
# week 53.
_ANY_DAY = date(2020, 1, 6)
_NONE_LINE = re.compile(rf"^(?:{_any('none')})(?:\s+(?:{_any('none_rest')})){{0,4}}$")
_TABLE_HEADERS = {
    name: column
    for column in ("task", "owner", "due")
    for name in every(f"{column}_column")
}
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
    # The lines under it that have its owner and deadline.
    lines_under: tuple[int, ...] = field(default=(), compare=False)
    # The end of the task when it stands where the owner should: "de Vries" in "Testing - de Vries - Monday",
    # where nobody knows the name. Empty for "Testing - not stated".
    maybe_owner: str | None = field(default=None, compare=False)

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

    def listed(
        self, pages: Mapping[int, list["OnPage"]], shown: Callable[[str], str] = str
    ) -> list[tuple[int, int]]:
        """The line ranges (start, end exclusive) of the sections that the list can stand in for: those that
        say nothing that the page does not say with the items. pages has the items that a line can be, by the
        line's number; shown gives a line as the page shows it."""
        under = {at: pages[item.line] for item in self.items for at in item.lines_under}
        return [
            (lines[0].index, lines[-1].index + 1)
            for lines in self.sections
            if _is_on_page([replace(line, text=shown(line.text)) for line in lines], pages, under)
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
    for place, (word, after) in enumerate(zip(words, [*words[1:], None], strict=True)):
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
    that version of the words found; their owners and deadlines are not."""
    items: list[ExtractedItem] = []
    sections: list[list[SummaryLine]] = []
    lines = summary_lines(summary_markdown, version)
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.heading is None or line.level is None or not is_action_heading(line.heading, version):
            i += 1
            continue
        end = i + 1
        while end < len(lines) and not _ends_section(lines[end], line.level, version):
            end += 1
        items.extend(_section_items(lines[i + 1 : end], day, people, version))
        sections.append(lines[i:end])
        i = end
    return Extraction(items, [] if _OTHER_BREAKS.search(summary_markdown) else sections)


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
    return (
        line.level <= level
        or is_known_section(line.heading, version)
        or is_action_heading(line.heading, version)
    )


def _section_items(
    lines: list[SummaryLine], day: date, people: frozenset[str], version: int
) -> list[ExtractedItem]:
    items: list[ExtractedItem] = []
    # The open table's columns; empty for a table without a task column, which holds no items.
    columns: list[str] = []
    head = ""
    in_table = False
    indent: int | None = None
    # The group label above the items since it, and where they start in items.
    label: str | None = None
    group_start = 0
    label_rank = (0, False)
    # The lines whose owner is only the first word of their sentence.
    said: set[int] = set()
    under = _lines_under(lines, people) if version >= _LINES_UNDER else {}
    with_a_task = {at for of_task in under.values() for at in of_task.places}

    def close_group() -> None:
        group = items[group_start:]
        owner = _label_owner(label, people) if label else None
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
        items[group_start:] = [item if item.line in kept else replace(item, owner=owner) for item in group]

    for place, line in enumerate(lines):
        if place in with_a_task:
            continue
        raw = line.text
        of_task = under.get(place)
        is_heading = line.heading is not None and not line.fenced
        if is_heading:
            # "**Book the room**" with its owner under it is a task, and can stand under "### Kari".
            rank = (line.level or 0, bool(_LIST_NUMBER.match(raw)))
            if not of_task or label is None or rank <= label_rank:
                close_group()
                label, label_rank = None if of_task else _label_text(raw), rank
                group_start = len(items)
            in_table = False
            if not of_task:
                continue
        row = _TABLE_ROW.match(raw)
        was_table, in_table = in_table, bool(row)
        if not raw.strip() or line.fenced:
            continue
        if row:
            if _TABLE_RULE.match(row.group(1)):
                continue
            cells = _cells(row.group(1))
            if not was_table:
                columns, head = _columns(cells, version), raw.strip()
            elif columns and (item := _table_item(cells, columns, day, people)):
                read_from = f"{label or ''}\n{head}\n{raw.strip()}"
                items.append(replace(item, line=line.index, read_from=read_from))
            continue
        bullet = None if is_heading else BULLET.match(raw)
        if bullet:
            depth = _depth(raw)
            if indent is None:
                indent = depth
            if depth > indent + 1:
                # A nested point belongs to the item above; it is not an item of its own.
                continue
            text = bullet.group(1)
        else:
            text = _label_text(raw) if is_heading else raw.strip()
        if is_none_line(text) or (_is_sample(text) and version >= _MORE_SHAPES):
            continue
        read = _read_line(text, people, version)
        lines_under: tuple[int, ...] = ()
        if of_task:
            read = of_task.added_to(read, people)
            text = "\n".join([f"**{text}**" if is_heading else f"- {text}", *of_task.texts])
            lines_under = of_task.lines
        # A plain sentence such as "These were agreed:" is not an item.
        if read.task and (bullet or of_task or not read.sentence):
            due = parse_due(read.due, day)
            read_from = f"{label or ''}\n{text}"
            items.append(
                ExtractedItem(
                    read.task, read.owner, read.due, due, line.index, read_from,
                    read.owner or read.unsure, lines_under, read.in_task,
                )
            )
            if read.said:
                said.add(line.index)
    close_group()
    return items


# A task with its owner and deadline on lines of their own:
#   1. **Book the room**
#      - Owner: Kari
#      - Deadline: Friday


@dataclass(frozen=True)
class _Under:
    owner: str
    due: str
    # These lines as they stand, without what lays them out, and their numbers in the summary.
    texts: tuple[str, ...]
    lines: tuple[int, ...]
    # The places in the section of all lines that say more of the task and are no items.
    places: tuple[int, ...]

    def added_to(self, read: "_Line", people: frozenset[str]) -> "_Line":
        """What the task's own line says goes before what is under it."""
        task = _TASK_LABEL.sub("", read.task)
        named = "" if read.said else read.owner
        owner, due = named or self.owner or read.owner or read.unsure or "", read.due or self.due
        # Without the one of the two that is a sentence.
        for parts in ((owner, due), (owner, ""), ("", due)):
            if line := _in_order(task, *parts, people):
                return replace(line, said=read.said and not self.owner)
        return read


def _depth(raw: str) -> int:
    return len(raw) - len(raw.lstrip())


def _without_marks(raw: str) -> str:
    """A line without its bullet and what lays it out."""
    bullet = BULLET.match(raw)
    return plain_text(bullet.group(1) if bullet else raw).strip()


def _labelled_parts(raw: str) -> dict[str, str]:
    """The owner and the deadline of a line that has nothing else: "Owner: Kari, Deadline: Friday"."""
    found: dict[str, str] = {}
    for part in _BETWEEN_LABELS.split(_without_marks(raw)):
        for name, label in (("owner", _OWNER_LABEL), ("due", _DUE_LABEL)):
            if (match := label.match(part)) and name not in found:
                found[name] = part[match.end() :].strip()
                break
        else:
            return {}
    return found


def _lines_under(lines: list[SummaryLine], people: frozenset[str]) -> dict[int, _Under]:
    """The tasks of a section that have their owner or deadline on lines under them, by their place in it."""
    found: dict[int, _Under] = {}
    last = -1
    # Whether such lines can be no further in than their task. The first point of each group tells.
    is_even: bool | None = None
    for place, line in enumerate(lines):
        if place <= last or not line.text.strip():
            continue
        if line.heading is not None:
            is_even = None
        elif is_even is None and (BULLET.match(line.text) or _labelled_parts(line.text)):
            is_even = _is_even(lines, place)
        if under := _under(lines, place, people, bool(is_even)):
            found[place] = under
            last = under.places[-1]
    return found


def _is_even(lines: list[SummaryLine], place: int) -> bool:
    """Whether a point has its owner or deadline right after it, no further in than itself. When the first one
    has not, such a line can be over the points after it, or of all points before it."""
    if _is_part(lines[place]):
        return False
    depth = _depth(lines[place].text)
    for line in lines[place + 1 :]:
        if line.heading is not None or not line.text.strip() or abs(_depth(line.text) - depth) > 1:
            return False
        if not _DETAIL_LABEL.match(_without_marks(line.text)):
            return bool(_labelled_parts(line.text))
    return False


def _is_part(line: SummaryLine) -> bool:
    """An owner, a deadline or a word on a task, and no task itself."""
    return bool(_labelled_parts(line.text) or _DETAIL_LABEL.match(_without_marks(line.text)))


def _under(
    lines: list[SummaryLine], place: int, people: frozenset[str], is_even: bool
) -> _Under | None:
    """What stands under a point, or under a line in bold or a heading that is a task and no label of a group:
    it has its owner or deadline before any other point. Lines that are no further in than a point are of it
    only with is_even, and only right after it."""
    task = lines[place]
    is_heading = task.heading is not None
    if task.fenced or not (is_heading or BULLET.match(task.text)) or _is_part(task):
        return None
    name = _label_text(task.text)
    if is_heading and (
        not name or name in people or _simple(name) in _GENERIC_LABELS or _NUMBERED_TASK.fullmatch(name)
    ):
        return None
    depth = _depth(task.text)
    parts: dict[str, str] = {}
    of_parts: list[SummaryLine] = []
    places: list[int] = []
    # How far in the last line is that has neither, since the ones further in are about that line.
    other: int | None = None
    is_right_after = is_even
    is_group = False
    for at, line in enumerate(lines[place + 1 :], start=place + 1):
        if not line.text.strip():
            is_right_after = False
            continue
        if line.heading is not None or line.fenced or _TABLE_ROW.match(line.text):
            # "### Marketing" with "**Book the room**" under it.
            is_group = is_heading and (line.level or 0) > (task.level or 0)
            break
        here = _depth(line.text)
        is_further_in = here > depth + 1
        if not is_heading and not is_further_in and (not is_right_after or here < depth):
            break
        is_of_other = other is not None and here > other + 1
        said = {} if is_of_other else _labelled_parts(line.text)
        if said.keys() & parts.keys():
            return None
        if said:
            parts |= said
            of_parts.append(line)
            places.append(at)
        elif is_of_other or _DETAIL_LABEL.match(_without_marks(line.text)):
            places.append(at)
            other = other if is_of_other else here
        elif is_further_in and not is_heading:
            # A point under a point is no item.
            other, is_right_after = here, False
        else:
            is_group = is_heading
            break
    if not parts or (is_group and len(parts) == 1):
        # "Owner: Kari" can also be of the group: all points after it.
        return None
    texts = tuple(f"- {_without_marks(line.text)}" for line in of_parts)
    return _Under(
        parts.get("owner", ""), parts.get("due", ""), texts, tuple(line.index for line in of_parts),
        tuple(places),
    )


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
    value = _BY.sub("", _simple(text))
    if value in _WHOLE_DAYS or _simple(text) in _WHOLE_DAYS:
        return True
    if weekday := _LEADING_WEEKDAY.match(value):
        if _WEEKDAYS[re.match(_WEEKDAY, value)[0]] != day.weekday():
            return False
        value = value[weekday.end() :]
    return any(written.match(value) for written in (_ISO, _DAY_MONTH, _MONTH_DAY, _DOTTED, _SLASHED))


def _is_on_page(
    section: list[SummaryLine], pages: Mapping[int, list[OnPage]], under: Mapping[int, list[OnPage]]
) -> bool:
    """Whether the page says all that a section says, with the items of its lines, and in under of the lines
    that say more of an item."""
    head, *lines = section
    if not _is_bare_heading(head):
        return False
    # The words of the group label above, until an item under it has them.
    waiting = label = Counter()
    columns: list[str] | None = None
    # The number that the last label, line and table row had.
    last_label = last_line = last_row = 0
    stands_in = False
    # Whether the last heading or line in bold is a task itself.
    is_task_over = False
    for line in lines:
        text = _LIST_MARK.sub("", line.text)
        if line.heading is not None and not line.fenced and line.index not in pages:
            if waiting:
                return False
            text, last_label = _without_place(_LIST_NUMBER, text, last_label)
            waiting = label = _words_said(text)
            columns = None
            is_task_over = False
            continue
        text, last_line = _without_place(_LIST_NUMBER, text, last_line)
        row = _TABLE_ROW.match(text)
        if not row:
            columns = None
        elif columns is None:
            columns = [name.lower().rstrip(":") for name in _cells(row.group(1))]
            if any(name not in _TABLE_HEADERS and name not in _NUMBER_HEADS for name in columns):
                return False
            continue
        else:
            cells = row.group(1).split("|")
            for i, name in enumerate(columns if len(columns) == len(cells) else []):
                if name in _NUMBER_HEADS:
                    cells[i], last_row = _without_place(_ROW_NUMBER, cells[i].strip(), last_row)
            text = " | ".join(cells)
        of_items = under if line.index in under else pages
        if line.index in of_items:
            said = _words_said(text)
            if not any(item.says(said, label) for item in of_items[line.index]):
                return False
            if line.heading is not None:
                is_task_over = True
            elif is_task_over and line.index not in under:
                # The points after "**Release**, Owner: Kari, Deadline: Friday" can be parts of it, and hers.
                return False
            waiting = Counter()
            stands_in = True
        elif _words(text) and not _is_sample(text):
            if _words_said(text):
                return False
            # "None" is what the empty list says too.
            stands_in = True
    # There is nothing to show in the place of an empty section.
    return stands_in and not waiting


def _is_bare_heading(line: SummaryLine) -> bool:
    """The name of a section and nothing else; "Action items (task - owner - deadline)" says no more."""
    name = line.heading or ""
    return section_kind(name) == "action" or _is_sample(name[len(without_note(name)) :].strip(" ()"))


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
    text = " ".join(text.split())
    if (inside := _LAST_BRACKET.search(text)) and len(parts := _BRACKET_SEPARATOR.split(inside[1])) > 1:
        text = " - ".join([text[: inside.start()], *parts])
    said = Counter()
    # Also of "**Owner:** Kari".
    for between_dashes in _DASH.split(re.sub(r"\*+|__+", "", text)):
        for part in _BETWEEN_LABELS.split(between_dashes.strip()):
            for label in (_TASK_LABEL, _OWNER_LABEL, _DUE_LABEL):
                part = label.sub("", part)
            if not is_none_line(part):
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
        # "‐" and "‑" are hyphens too, and some models write them.
        [set(re.findall(r"[\w'-]+", re.sub("[‐‑]", "-", name.casefold().replace("’", "'"))))
         for name in _AND.split(who)]
        for who in (owner, other)
    )
    return any(one <= two or two <= one for one in names if one for two in others if two)


def _label_text(raw: str) -> str:
    text = plain_text(_LABEL_HASHES.sub("", raw.strip())).strip().rstrip(":").strip()
    return _LIST_NUMBER.sub("", text)


def _label_owner(label: str, people: frozenset[str]) -> str | None:
    """A group label ("Speaker 1") as the owner of its items; None for a generic word ("Other"), a time
    ("Next week") or anything longer than a name."""
    label = _OWNER_LABEL.sub("", label).strip()
    simple = _simple(label)
    if simple in _GENERIC_LABELS:
        # Also when it is a name: "Andra" is "Others" in Swedish.
        return None
    if label in people:
        return label
    if not label or len(label) > MAX_LABEL_CHARS or len(label.split()) > MAX_LABEL_WORDS:
        return None
    if simple in MISSING or _NOT_AN_OWNER.search(label):
        return None
    if parse_due(label, _ANY_DAY).date is not None or _WEEKDAY_ONLY.match(simple):
        return None
    return sure_owner(label, people)


def _cells(row: str) -> list[str]:
    return [plain_text(cell).strip() for cell in row.split("|")]


def _columns(heads: list[str], version: int) -> list[str]:
    """What each column of a table is: "task", "owner", "due" or nothing. Empty without a task."""
    names = [head.lower().rstrip(":") for head in heads]
    if not any(name in every("task_column", version) for name in names):
        return []
    columns = [_TABLE_HEADERS.get(name, "") for name in names]
    # Of two heads for the same, such as "Action" and "Task", an item has only the last.
    return [column if column not in columns[i:] else "" for i, column in enumerate(columns, start=1)]


def _table_item(
    cells: list[str], columns: list[str], day: date, people: frozenset[str]
) -> ExtractedItem | None:
    if len(cells) != len(columns):
        text = " | ".join(c for c in cells if c)
        return ExtractedItem(_clip(text, MAX_TASK_CHARS), None, None, Due(None)) if text else None
    fields = {name: cell for name, cell in zip(columns, cells, strict=True) if name}
    task = fields["task"]
    if not task or is_none_line(task):
        return None
    owner = sure_owner(fields.get("owner", ""), people)
    due_text = _present(fields.get("due", ""))
    due = parse_due(due_text, day)
    named = owner or _present(fields.get("owner", ""))
    return ExtractedItem(_clip(task, MAX_TASK_CHARS), owner, due_text, due, named=named)


def is_none_line(text: str) -> bool:
    simple = _simple(text)
    return simple in MISSING or bool(_NONE_LINE.match(simple))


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


def name_starts(names: Iterable[str]) -> frozenset[str]:
    """What a line about one of these people can start with: the whole name, and the first name."""
    whole = {" ".join(name.split()) for name in names}
    first = {name.split()[0] for name in whole if name}
    # A whole name can be of any kind, such as "Kari (Sales)" and "de Vries".
    return frozenset(
        name for name in whole | first if len(name) > 1 and (name in whole or _is_name(name))
    )


def _read_line(text: str, people: frozenset[str], version: int) -> _Line:
    plain = plain_text(text).strip()
    parts = _SEPARATOR.split(plain)
    if labelled := _labelled(version).match(plain):
        line = _in_order(labelled["task"], labelled["owner"], labelled["due"], people, version)
        if line and version < _MORE_SHAPES and len(parts) == 1:
            line = replace(line, sentence=not _was_found(labelled["owner"], labelled["due"], version))
    elif version < _MORE_SHAPES:
        line = _in_order(*parts, people, version) if len(parts) == 3 else None
    else:
        line = _bracketed(plain, people) or _dashed(plain, people)
        if line is None:
            line = _starts_with_owner(plain, people, sentence=len(parts) == 1)
        elif not line.owner and not line.unsure and (first := _starts_with_owner(line.task, people)):
            # "Kari sends the offer - Friday".
            line = replace(first, due=line.due)
    if line:
        return line
    in_task = "" if len(parts) == 2 and _is_missing(parts[1]) else None
    return _Line(_clip(plain, MAX_TASK_CHARS), in_task=in_task, sentence=len(parts) == 1)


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


def _in_order(
    task: str, owner: str, due: str, people: frozenset[str], version: int = VERSION
) -> _Line | None:
    task = task.strip().rstrip(" :;,")
    owner = _label("owner_label", version).sub("", owner.strip())
    due = _label("due_label", version).sub("", due.strip()).rstrip(" .;")
    if not task or len(owner.split()) > MAX_OWNER_WORDS or len(due.split()) > MAX_DUE_WORDS:
        return None
    name = sure_owner(owner, people)
    unsure = None if name else _present(owner)
    return _Line(_clip(task, MAX_TASK_CHARS), name, _present(due), unsure)


def _bracketed(plain: str, people: frozenset[str]) -> _Line | None:
    """ "Send the offer (Kari - Friday)" or "(Kari, Friday)": only when it is sure who and when, since
    brackets hold all kinds of things, such as "(Friday, 4 December)" and "(Oslo, 14 January)"."""
    task, bracket, inside = plain.rstrip(" .").rpartition("(")
    parts = _BRACKET_SEPARATOR.split(inside[:-1].strip()) if inside.endswith(")") else []
    if not bracket or len(parts) != 2 or ")" in inside[:-1] or _SEPARATOR.search(task):
        return None
    owner, due = parts
    if not is_known(owner, people) and not _OWNER_LABEL.match(owner):
        return _in_order(task, "", due, people) if _is_missing(owner) and _is_clear_day(due) else None
    return _in_order(task, owner, due, people) if _is_clear_day(due) or _is_missing(due) else None


def _dashed(plain: str, people: frozenset[str]) -> _Line | None:
    """The parts between dashes: "task - owner - deadline", also with the owner first, with more dashes in
    the task, or with one of the two left out."""
    dashes = _between_parts(plain, people)
    edges = [0, *(edge for dash in dashes for edge in dash.span()), len(plain)]
    parts = [plain[start:end] for start, end in zip(edges[::2], edges[1::2], strict=True)]
    if len(parts) == 1:
        return None
    first, last = parts[0], parts[-1]
    starts = is_known(first, people)
    names_first = all(_is_name(name) for name in _AND.split(first))
    if len(parts) == 2:
        if _is_owner(last, people):
            return _in_order(first, last, "", people)
        if starts:
            # "Kari - Friday" has no task.
            return _in_order(last, first, "", people) if not _is_clear_day(last) else None
        return _in_order(first, "", last, people) if _DUE_LABEL.match(last) or _is_clear_day(last) else None
    middle = _OWNER_LABEL.sub("", parts[-2])
    before_last = plain[: dashes[-1].start()]
    closed = _is_clear_day(last) or _is_missing(last)
    if starts and not is_known(middle, people) and not _is_missing(middle):
        # "Kari - Send the offer - next month", and "Kari - Send the offer - when Berg has seen it".
        short = len(last.split()) <= MAX_SHORT_DUE_WORDS and not is_known(last, people)
        closed = closed or (len(parts) == 3 and short)
        rest = (before_last if closed else plain)[dashes[0].end() :]
        return _in_order(rest, first, last if closed else "", people)
    is_owner = sure_owner(middle, people) or _is_missing(middle) or _UNCLEAR.search(middle)
    if not starts and not _OWNER_LABEL.match(parts[-2]):
        is_day = _is_clear_day(middle) or _is_day_span(middle)
        if _is_owner(last, people):
            if is_day or _is_missing(middle) or _DUE_LABEL.match(middle):
                # "Send the offer - Friday - Kari".
                return _in_order(plain[: dashes[-2].start()], last, middle, people)
            if not is_owner and not names_first:
                # "Send the offer - to the customer - Kari".
                return _in_order(before_last, last, "", people)
        elif is_day and len(parts) == 3 and not names_first and not _is_clear_day(last):
            # "Send the offer - Friday - Urgent": who or what comes last is not known.
            line = _in_order(first, "", middle, people)
            return replace(line, unsure=_present(last)) if line else None
    if len(parts) == 3:
        if names_first and not is_owner:
            # "Jonas - Send the offer - Friday": Jonas may be a person or a topic, so both stay in the task.
            line = _in_order(before_last, "", last, people) if closed else None
            return replace(line, in_task=middle) if line and _may_be_name(middle) else line
        return _in_order(*parts, people)
    if (
        is_known(middle, people)
        or _OWNER_LABEL.match(parts[-2])
        or (closed and (sure_owner(middle, people) or _is_missing(middle)))
    ):
        return _in_order(plain[: dashes[-2].start()], middle, last, people)
    return None


def _between_parts(plain: str, people: frozenset[str]) -> list[re.Match[str]]:
    """The dashes between the parts of a line. The one in "the hotel 10 - 12 January" or "Monday - Friday" is
    within a part."""
    found: list[re.Match[str]] = []
    dashes = list(_SEPARATOR.finditer(plain))
    for dash in dashes:
        part = plain[found[-1].end() if found else 0 : dash.start()]
        after = plain[dash.end() :]
        # "Send it - Team 2 - 12 January": the template has the owner there.
        in_owner_place = len(dashes) == 2 and len(found) == 1 and _is_clear_day(after)
        if in_owner_place:
            first = plain[: found[0].start()]
            in_owner_place = not is_known(first, people) and not _is_name(first)
        # "Budget - Team 2 - 12 January", but not "Gather team 2 - 12 January".
        is_team = found and _TEAM.fullmatch(part) and _is_clear_day(_SEPARATOR.split(after, maxsplit=1)[0])
        if is_team and not is_known(plain[: found[0].start()], people):
            found.append(dash)
        elif not _is_span(part, after, people, in_owner_place):
            found.append(dash)
    return found


def _is_span(part: str, after: str, people: frozenset[str], in_owner_place: bool) -> bool:
    """Whether the dash between them is within a span of days or numbers."""
    who = _SEPARATOR.split(after, maxsplit=1)[0]
    if part in people or (sure_owner(who, people) and who.lower() not in _MONTHS.keys() | _WEEKDAYS.keys()):
        # "The invoice for May - Jan-Erik - Friday".
        return False
    end = part[-MAX_FIELD_CHARS:]
    after = after[:MAX_FIELD_CHARS]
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


def _starts_with_owner(plain: str, people: frozenset[str], sentence: bool = False) -> _Line | None:
    """ "Kari sends the offer" and "Kari: send the offer" are Kari's; the first stays as it is."""
    match = _start(people).match(plain)
    if not match:
        return None
    task = plain[match.end() :].strip() if match["colon"] else plain
    owner = match["owner"] or match["said"]
    return _Line(_clip(task, MAX_TASK_CHARS), owner, sentence=sentence, said=not match["colon"])


@lru_cache(maxsize=64)
def _start(people: frozenset[str]) -> re.Pattern:
    names = "|".join(re.escape(name) for name in sorted(people, key=len, reverse=True)) or r"(?!)"
    # The last + stops the search from trying every way to read a long list of names.
    several = rf"(?:{names})(?:(?:{_AND.pattern})(?:{names}))*+"
    speaker = rf"(?i:{pattern('speaker_pattern')})"
    # Only before a word that says what someone does: "Mark the tickets" and "Kari or Ola sends it" name
    # nobody. "I" is another word in Danish, so "me" goes with the words of its own language.
    does = rf"(?=\s+(?:%s)\b(?!['’]|\s+(?:{pattern('unsure_pattern')})\b))"
    me = "|".join(rf"(?i:{w.me_pattern}){does % w.does_pattern}" for w in LANGUAGES if w.me_pattern)
    return re.compile(
        rf"(?P<owner>{several}|(?i:{pattern('me_pattern')})|{speaker})(?P<colon>\s*:(?=\s+\S))"
        rf"|(?P<said>(?:{several}|{speaker}(?<=\d)){does % pattern('does_pattern')}|{me})"
    )


def is_known(value: str, people: frozenset[str]) -> bool:
    """Whether the value is surely who: people of the meetings, or labels a transcript line starts with."""
    value = value.strip()
    return value in people or all(n in people or _SPEAKER_LABEL.fullmatch(n) for n in _AND.split(value))


def _is_owner(value: str, people: frozenset[str]) -> bool:
    return bool(_OWNER_LABEL.match(value)) or is_known(value, people)


def _is_missing(value: str) -> bool:
    return bool(value.strip()) and _present(value) is None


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


def sure_owner(value: str, people: frozenset[str] = frozenset()) -> str | None:
    """Who the summary was sure of, as names alone, one or more, or a team: "Kari (unclear)", "probably
    Kari" or "Kari took the lead" is no owner. One of the people is, whatever the name is like."""
    value = value.strip()
    if value in people:
        return _clip(value, MAX_FIELD_CHARS)
    names = _AND.split(value)
    if any(name not in people and (_UNCLEAR.search(name) or not _is_person(name)) for name in names):
        return None
    return _present(value)


def people_in(owner: str, people: Collection[str] = ()) -> list[str]:
    """The people of an owner, each alone: "Kari og Ola" is two. What someone typed can be any text, and
    there only a comma is sure to be between two. people are names of any kind, in small letters."""
    if owner.strip().casefold() in people:
        return [owner.strip()]
    names = _AND.split(owner.strip())
    if all(name.casefold() in people or _is_person(name) for name in names):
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


def _present(value: str) -> str | None:
    value = value.strip()
    if not value or _simple(value) in MISSING:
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
    rf"^\s*(\d{{1,3}})[.)]\s+(?![^\W\d_A-ZÆØÅÄÖÜÉ]|(?i:{_MONTH}|{pattern('period_pattern')})\b)"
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
    rf"^(?:{_any('within')})?\s*(\d{{1,2}}|{'|'.join(_NUMBERS)})\s+({_any('day_unit')}|{_any('week_unit')})$"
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
_MONTHS_AND_NAMES = frozenset({"Jan", "April", "May", "Mai", "June", "August"})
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

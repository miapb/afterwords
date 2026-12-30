"""Compare and combine notes: the request to the summary engine and a strict reader for its answer.

Pure: the caller loads the notes and the transcript and stores the result. Everything the model
returns is untrusted text. It is checked, capped and kept as text; nothing in it is followed."""
import difflib
import hashlib
import json
import re
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from math import ceil

from meetingnotes.core.merge import format_timestamp
from meetingnotes.core.text_size import text_size
from meetingnotes.models import Segment

MAX_AUTHOR_CHARS = 100
MAX_OTHER_NOTE_CHARS = 100_000
MAX_OTHER_NOTES = 20
OWN_AUTHOR = "Me"
# What the prompt says instead of OWN_AUTHOR, so "Me" does not end up in the shared draft.
OWN_AUTHOR_IN_PROMPT = "the person who asked for this comparison (name not given)"
# Names that would read as the owner in the prompt.
RESERVED_AUTHORS = frozenset({"me", "you", "myself"})

MAX_REPLY_CHARS = 300_000
MAX_DRAFT_CHARS = 100_000
MAX_POINT_CHARS = 2_000
MAX_COMMENT_CHARS = 1_000
MAX_ITEMS = 200
MAX_CLAIMS = 10
MAX_REFS = 20
RESULT_VERSION = 1
# Tokens an answer needs for each character it is written from. A comparison says most of the notes twice, in
# its points and in the combined draft: an invented one of two notes with 600 words each took 3,541. An update
# writes the draft once.
COMPARISON_TOKENS_PER_CHAR = 0.5
UPDATE_TOKENS_PER_CHAR = 0.4
# Kept free for any answer when the engine has it, and enough to try long notes, since many models say them in
# fewer words.
ANSWER_ROOM = 4096
# The least, for short notes that would not fit otherwise.
MIN_ANSWER_ROOM = 2048
EDITED_SINCE_QUEUED = "The combined notes were edited after this run was started. Start a new comparison."

# The parser depends on this, so it is added after the editable template and cannot be edited away.
OUTPUT_FORMAT = """\
Answer in exactly this format and nothing else:

<comparison>
{"shared": [{"point": "...", "sources": ["N1", "N2"]}],
 "only_in_one": [{"point": "...", "source": "N2"}],
 "disagreements": [{"topic": "...",
   "claims": [{"source": "N1", "claim": "..."}, {"source": "N2", "claim": "..."}],
   "transcript": {"lines": [123], "supports": "N1", "comment": "..."}}]}
</comparison>
<combined>
The combined notes in Markdown.
</combined>

Rules for the comparison:
- It is JSON. A source is a note id as given below (such as N1), never an author's name.
- The note marked owner="yes" is the own note of the person who asked for this comparison. Every
  other note is someone else's, whatever its author is called.
- In "point", "claim" and "topic", keep the note's own wording (quote or shorten lightly); leave
  "I" and "my" as written.

Rules for the combined notes:
- They are one neutral document for a third reader. Never write "Me", "I", "my", "the owner" or a
  note id such as N1 in them, and do not say who noted what.
- Mark a disagreement in place with both values: "(to confirm: A or B)".
- For an action the person who asked took on, use their name if a note gives it, otherwise
  "(owner to confirm)".
- "lines" are the numbers after # at the start of transcript lines. "supports" is the id of the note
  whose claim those lines support, or null. Use "lines": [] and "supports": null when the
  transcript does not settle it or when there is no transcript.
- Use empty lists when there is nothing to put in them."""

_TAGS = r"(?:transcript|notes?|comparison|combined|choices?)"
# Zero-width and direction marks: invisible, but they can hide a tag or turn text around.
_INVISIBLE = re.compile("[؜᠎​-‏‪-‮⁠-⁤⁦-⁩﻿]")
# Replacing "<" (also a fullwidth or small one) with a lookalike keeps material from closing or
# opening a block of the request.
_BLOCK_TAG = re.compile(rf"[<＜﹤](?=\s*[/／]?\s*{_TAGS}\b)", re.IGNORECASE)
_SAFE_LT = "‹"
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_SPACES = re.compile(r"\s+")

_OPEN = re.compile(r"<\s*comparison\s*>", re.IGNORECASE)
_BEFORE_JSON = re.compile(r"\s*(?:```[A-Za-z]*\s*)?")
_CLOSE = re.compile(r"\s*(?:```\s*)?<\s*/\s*comparison\s*>", re.IGNORECASE)
_DRAFT_OPEN = re.compile(r"<\s*combined\s*>", re.IGNORECASE)
_DRAFT_CLOSE = re.compile(r"<\s*/\s*combined\s*>", re.IGNORECASE)
_FENCED = re.compile(r"\A```[A-Za-z]*[ \t]*\n(.*)\n[ \t]*```\Z", re.DOTALL)
_LABEL = re.compile(r"^N\d{1,3}$")
_REF = re.compile(r"^#?(\d{1,18})$")


class CompareError(ValueError):
    """Notes cannot be compared, or the model's answer cannot be read. The message holds no text."""


# Input


def clean_author(text: str) -> str:
    """An author name on one line, without control characters. ValueError when empty or too long."""
    name = _SPACES.sub(" ", strip_invisible(_CONTROL.sub("", text))).strip()
    if not name:
        raise ValueError("the author name is empty")
    if len(name) > MAX_AUTHOR_CHARS:
        raise ValueError(f"the author name is longer than {MAX_AUTHOR_CHARS} characters")
    if name.casefold() in RESERVED_AUTHORS:
        raise ValueError('"Me", "You" and "Myself" stand for the owner; use the name of who wrote the notes')
    return name


def strip_invisible(text: str) -> str:
    return _INVISIBLE.sub("", text)


def notes_fingerprint(own: str, others: Iterable[tuple[int, str, str]]) -> str:
    """Changes when the owner's note or any added note is added, changed or deleted."""
    data = json.dumps([own, sorted(others)], ensure_ascii=False)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class NoteInput:
    label: str
    # None for the owner's own note.
    note_id: int | None
    author: str
    text: str


def label_notes(own: str, others: Iterable[tuple[int, str, str]]) -> list[NoteInput]:
    """The notes that have text, labelled N1, N2, ...: the owner's own first, then (id, author, text)."""
    notes: list[NoteInput] = []
    if own.strip():
        notes.append(NoteInput("N1", None, OWN_AUTHOR, own.strip()))
    for note_id, author, text in others:
        if text.strip():
            notes.append(NoteInput(f"N{len(notes) + 1}", note_id, author, text.strip()))
    return notes


def _room_beside(what: str, size: int, needed: int, input_limit: Callable[[int], int]) -> int:
    """The tokens the engine has for the answer beside a request of size characters: the usual room or those
    needed, else what it can do with. CompareError when what was written is too long for that."""
    wanted = max(needed, ANSWER_ROOM)
    if size <= input_limit(wanted):
        return wanted
    room = min(max(needed, MIN_ANSWER_ROOM), ANSWER_ROOM)
    limit = max(input_limit(room), 0)
    if size > limit:
        raise CompareError(
            f"{what} are too long for this engine: {size} characters with the instructions, over this"
            f" engine's limit of {limit}. Shorten them, or choose an engine that can read more at once."
        )
    return room


def _neutralise(text: str) -> str:
    return _BLOCK_TAG.sub(_SAFE_LT, strip_invisible(text))


def transcript_lines(segments: Sequence[Segment]) -> str:
    """One line per segment, led by its id, so the answer can point at the lines it relies on."""
    lines = []
    for s in segments:
        if s.id is not None and s.text.strip():
            text = _SPACES.sub(" ", s.text).strip()
            lines.append(f"#{s.id} [{format_timestamp(s.start_ms)}] {s.speaker or 'others'}: {text}")
    return "\n".join(lines)


def system_prompt(template: str) -> str:
    return f"{template.rstrip()}\n\n{OUTPUT_FORMAT}"


def build_user_message(notes: Sequence[NoteInput], transcript: str = "") -> str:
    blocks = [
        f'<note id="{n.label}" owner="{"yes" if n.note_id is None else "no"}">\n'
        f"Author: {OWN_AUTHOR_IN_PROMPT if n.note_id is None else _neutralise(n.author)}\n\n"
        f"{_neutralise(n.text)}\n</note>"
        for n in notes
    ]
    if transcript.strip():
        blocks.append(f"<transcript>\n{_neutralise(transcript)}\n</transcript>")
    else:
        blocks.append("There is no transcript for this meeting.")
    return "\n\n".join(blocks)


@dataclass(frozen=True)
class CompareRequest:
    system: str
    user: str
    notes: tuple[NoteInput, ...]
    # The segment ids the model was shown; only these may be cited.
    segment_ids: frozenset[int]
    # Tokens kept free for the answer.
    room: int

    @property
    def transcript_used(self) -> bool:
        return bool(self.segment_ids)


def build_request(
    template: str,
    notes: Sequence[NoteInput],
    segments: Sequence[Segment],
    input_limit: Callable[[int], int],
) -> CompareRequest:
    """The request with the transcript when it fits the engine, else without it. input_limit says how many
    characters the engine takes with room for an answer of so many tokens."""
    if len(notes) < 2:
        raise CompareError("comparing needs at least two notes with text")
    system = system_prompt(template)
    transcript = transcript_lines(segments)
    needed = ceil(COMPARISON_TOKENS_PER_CHAR * text_size(*(n.text for n in notes)))
    room = max(needed, ANSWER_ROOM)
    if transcript:
        user = build_user_message(notes, transcript)
        if text_size(system, user) <= input_limit(room):
            ids = frozenset(s.id for s in segments if s.id is not None and s.text.strip())
            return CompareRequest(system, user, tuple(notes), ids, room)
    user = build_user_message(notes)
    room = _room_beside("the notes", text_size(system, user), needed, input_limit)
    return CompareRequest(system, user, tuple(notes), frozenset(), room)


# Answer


@dataclass(frozen=True)
class Point:
    text: str
    sources: tuple[str, ...]


@dataclass(frozen=True)
class Claim:
    source: str
    text: str


@dataclass(frozen=True)
class Evidence:
    lines: tuple[int, ...]
    supports: str | None
    comment: str


@dataclass(frozen=True)
class Disagreement:
    topic: str
    claims: tuple[Claim, ...]
    evidence: Evidence


@dataclass(frozen=True)
class CompareResult:
    shared: tuple[Point, ...]
    only_in_one: tuple[Point, ...]
    disagreements: tuple[Disagreement, ...]
    draft: str
    # Items or references dropped or changed because they did not hold up; for the log.
    repaired: int
    dropped_refs: int


def parse_reply(reply: str, labels: Iterable[str], segment_ids: Iterable[int]) -> CompareResult:
    """Reads the model's answer, or raises CompareError saying what was wrong with it."""
    if len(reply) > MAX_REPLY_CHARS:
        raise CompareError(f"the answer is longer than {MAX_REPLY_CHARS} characters")
    # The last one: a model may echo the format before its answer.
    opens = list(_OPEN.finditer(reply))
    if not opens:
        raise CompareError("the answer has no <comparison> block")
    opened = opens[-1]
    start = _BEFORE_JSON.match(reply, opened.end()).end()
    try:
        data, end = json.JSONDecoder().raw_decode(reply, start)
    # ValueError also covers an integer over Python's digit limit.
    except (ValueError, RecursionError):
        raise CompareError("the comparison is not valid JSON; the answer may have been cut off") from None
    closed = _CLOSE.match(reply, end)
    if closed is None:
        raise CompareError("the comparison block is not closed after its JSON")
    rest = reply[closed.end():]
    draft_opens = list(_DRAFT_OPEN.finditer(rest))
    if not draft_opens:
        raise CompareError("the answer has no <combined> block; it may have been cut off")
    if len(draft_opens) > 1:
        raise CompareError("the answer has more than one <combined> block after its comparison")
    draft_open = draft_opens[0]
    # The last closing tag, so a draft that mentions the tag keeps its text.
    draft_closes = list(_DRAFT_CLOSE.finditer(rest, draft_open.end()))
    if not draft_closes:
        raise CompareError("the combined draft is not closed; the answer may have been cut off")
    draft = _unfence(strip_invisible(_CONTROL.sub("", rest[draft_open.end() : draft_closes[-1].start()])))
    if not draft:
        raise CompareError("the combined draft is empty")
    if draft == _FORMAT_DRAFT:
        raise CompareError("the answer repeats the format instead of filling it in")
    if len(draft) > MAX_DRAFT_CHARS:
        raise CompareError(f"the combined draft is longer than {MAX_DRAFT_CHARS} characters")
    result = _Reader(set(labels), set(segment_ids)).read(data, draft)
    if not (result.shared or result.only_in_one or result.disagreements):
        raise CompareError("the comparison holds no usable points")
    return result


_FORMAT_DRAFT = "The combined notes in Markdown."


_LABEL_TOKEN = re.compile(r"(?<![\w-])N\d{1,3}(?![\w-])")


def labels_in_draft(draft: str, labels: Iterable[str]) -> int:
    """How often the draft names a note by its label; for the log only, the draft is kept as written."""
    known = set(labels)
    return sum(1 for m in _LABEL_TOKEN.finditer(draft) if m.group() in known)


def _is_placeholder(text: str) -> bool:
    # The format's "..." copied instead of a point.
    return not text.strip(".… ")


def _unfence(text: str) -> str:
    text = text.strip().replace("\r\n", "\n")
    match = _FENCED.match(text)
    return match.group(1).strip() if match else text


class _Reader:
    def __init__(self, labels: set[str], segment_ids: set[int]) -> None:
        self.labels = labels
        self.segment_ids = segment_ids
        self.repaired = 0
        self.dropped_refs = 0

    def read(self, data: object, draft: str) -> CompareResult:
        if not isinstance(data, dict):
            raise CompareError("the comparison has the wrong shape: it is not a JSON object")
        shared: list[Point] = []
        only: list[Point] = []
        for key in ("shared", "only_in_one"):
            for item in self._items(data, key):
                point = self._point(item)
                if point is None:
                    continue
                (shared if len(point.sources) > 1 else only).append(point)
                if (len(point.sources) > 1) != (key == "shared"):
                    self.repaired += 1
        disagreements = [d for d in map(self._disagreement, self._items(data, "disagreements")) if d]
        return CompareResult(
            shared=tuple(shared[:MAX_ITEMS]),
            only_in_one=tuple(only[:MAX_ITEMS]),
            disagreements=tuple(disagreements),
            draft=draft,
            repaired=self.repaired,
            dropped_refs=self.dropped_refs,
        )

    def _items(self, data: dict, key: str) -> list:
        value = data.get(key)
        if value is None:
            return []
        if not isinstance(value, list):
            raise CompareError(f"the comparison has the wrong shape: {key} is not a list")
        if len(value) > MAX_ITEMS:
            self.repaired += len(value) - MAX_ITEMS
        return value[:MAX_ITEMS]

    def _text(self, value: object, cap: int) -> str | None:
        if not isinstance(value, str):
            return None
        text = strip_invisible(_CONTROL.sub("", value)).strip()
        if _is_placeholder(text):
            return None
        if len(text) > cap:
            self.repaired += 1
            text = text[: cap - 1].rstrip() + "…"
        return text or None

    def _source(self, value: object) -> str | None:
        if not isinstance(value, str):
            return None
        label = value.strip().upper()
        return label if _LABEL.match(label) and label in self.labels else None

    def _point(self, item: object) -> Point | None:
        if not isinstance(item, dict):
            self.repaired += 1
            return None
        text = self._text(item.get("point"), MAX_POINT_CHARS)
        given = item.get("sources", item.get("source"))
        raw = given if isinstance(given, list) else [given]
        sources = tuple(dict.fromkeys(s for s in map(self._source, raw[:MAX_CLAIMS]) if s))
        if text is None or not sources:
            self.repaired += 1
            return None
        if len(sources) != len(raw):
            self.repaired += 1
        return Point(text, sources)

    def _disagreement(self, item: object) -> Disagreement | None:
        if not isinstance(item, dict) or not isinstance(item.get("claims"), list):
            self.repaired += 1
            return None
        claims: list[Claim] = []
        for raw in item["claims"][:MAX_CLAIMS]:
            source = self._source(raw.get("source")) if isinstance(raw, dict) else None
            text = self._text(raw.get("claim"), MAX_POINT_CHARS) if isinstance(raw, dict) else None
            if source is None or text is None:
                self.repaired += 1
                continue
            claims.append(Claim(source, text))
        if len({c.source for c in claims}) < 2:
            self.repaired += 1
            return None
        topic = self._text(item.get("topic"), MAX_POINT_CHARS) or ""
        return Disagreement(topic, tuple(claims), self._evidence(item.get("transcript"), claims))

    def _evidence(self, value: object, claims: list[Claim]) -> Evidence:
        if not isinstance(value, dict):
            return Evidence((), None, "")
        raw = value.get("lines")
        refs: list[int] = []
        for ref in raw if isinstance(raw, list) else []:
            number = _ref(ref)
            if number is None or number not in self.segment_ids:
                self.dropped_refs += 1
            elif number not in refs and len(refs) < MAX_REFS:
                refs.append(number)
        supports = self._source(value.get("supports"))
        # Without a line to point at, or for a note that made no claim here, nothing is settled.
        if not refs or supports not in {c.source for c in claims}:
            if supports is not None:
                self.repaired += 1
            supports = None
        comment = (self._text(value.get("comment"), MAX_COMMENT_CHARS) or "") if self.segment_ids else ""
        return Evidence(tuple(refs), supports, comment)


def _ref(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and (match := _REF.match(value.strip())):
        return int(match.group(1))
    return None


# Storage


def to_json(result: CompareResult, notes: Sequence[NoteInput], transcript_used: bool) -> str:
    """The stored form: labels with the note each stood for, then the checked items."""
    return json.dumps(
        {
            "version": RESULT_VERSION,
            "transcript_used": transcript_used,
            "sources": [
                {"label": n.label, "note_id": n.note_id, "author": n.author, "mine": n.note_id is None}
                for n in notes
            ],
            "shared": [{"text": p.text, "sources": list(p.sources)} for p in result.shared],
            "only_in_one": [{"text": p.text, "sources": list(p.sources)} for p in result.only_in_one],
            "disagreements": [
                {
                    "topic": d.topic,
                    "claims": [{"source": c.source, "text": c.text} for c in d.claims],
                    "transcript": {
                        "lines": list(d.evidence.lines),
                        "supports": d.evidence.supports,
                        "comment": d.evidence.comment,
                    },
                }
                for d in result.disagreements
            ],
        },
        ensure_ascii=False,
    )


# Choices: the owner settles disagreements, and the combined draft is updated with them


EDITED_SINCE_UPDATE_QUEUED = "The combined notes changed after this update was started. Update them again."
PER_RECORDING = "(per the recording)"
# Blocks of the draft one settled disagreement may change; it can be named in a few places.
LINES_PER_CHANGE = 3
# Characters any update may change on top of what the choices explain: punctuation, a joining word.
CHARS_SLACK = 40
CHANGED_TOO_MUCH = "The answer changed more than your choices; nothing was saved. Try again."
CHANGED_NOTHING = "The answer left out your choices; nothing was saved. Try again."
_TO_CONFIRM = "(to confirm: ... or ...)"

# The parser depends on this, so it is added after the editable template and cannot be edited away.
CHOICES_OUTPUT_FORMAT = """\
Answer in exactly this format and nothing else:

<combined>
The whole updated notes in Markdown.
</combined>"""

_CHOICES_FORMAT_DRAFT = "The whole updated notes in Markdown."


def suggested_claim(sources: Sequence[str], supports: str | None) -> int | None:
    """The position of the one claim the recording supports; None when it supports none, or a note
    that made more than one claim here."""
    found = [i for i, source in enumerate(sources) if supports is not None and source == supports]
    return found[0] if len(found) == 1 else None


# One claim's position, or several positions kept open with the rest left out; None keeps all.
Choice = int | tuple[int, ...] | None


def applied_choices(choices: Mapping[int, Choice]) -> dict[int, int | tuple[int, ...]]:
    """The choices that change the notes, by disagreement: "keep both" writes the same as no choice."""
    return {d: c for d, c in sorted(choices.items()) if c is not None}


def choices_to_json(choices: Mapping[int, int | tuple[int, ...]]) -> str:
    return json.dumps(sorted(choices.items()))


def choices_from_json(text: str | None) -> dict[int, int | tuple[int, ...]]:
    if not text:
        return {}
    return {int(d): int(c) if isinstance(c, int) else tuple(c) for d, c in json.loads(text)}


@dataclass(frozen=True)
class Resolution:
    topic: str
    claims: tuple[str, ...]
    # Position in claims; None keeps the disagreement open.
    chosen: int | None
    # The chosen claim is the one the recording supports.
    per_recording: bool
    # Positions kept open while the other claims are left out; empty unless several were picked.
    among: tuple[int, ...] = ()


def _one_line(text: str) -> str:
    # A claim on one line cannot pose as a choice of its own.
    return _neutralise(_SPACES.sub(" ", text).strip())


# A tag split by invisible characters still reads as a tag to a model, so they may sit inside it.
_GAP = rf"[\s{_INVISIBLE.pattern[1:-1]}]*"
_TAG_NAME = re.compile(rf"{_GAP}[/／]?{_GAP}{_TAGS}\b", re.IGNORECASE)
_DRAFT_TAG = re.compile(rf"[<＜﹤](?={_TAG_NAME.pattern})", re.IGNORECASE)


def neutralise_draft(draft: str) -> str:
    """The draft as sent for an update: block tags made harmless, and nothing else changed, so an
    emoji joined with U+200D stays whole."""
    return _DRAFT_TAG.sub(_SAFE_LT, draft)


def restore_draft_tags(draft: str, original: str) -> str:
    """Puts back the block tags the person wrote, which were neutralised for the model. Only tag
    strings that were in the original come back, and only when that cannot be mistaken for text."""
    found: dict[str, set[str]] = {}
    for match in _DRAFT_TAG.finditer(original):
        name = _TAG_NAME.match(original, match.end())
        if name:
            tag = original[match.start() : name.end()]
            found.setdefault(_SAFE_LT + tag[1:], set()).add(tag)
    for neutral, tags in found.items():
        if len(tags) == 1 and neutral not in original:
            draft = draft.replace(neutral, next(iter(tags)))
    return draft


def build_choices_message(draft: str, resolutions: Sequence[Resolution]) -> str:
    items = []
    for n, r in enumerate(resolutions, 1):
        lines = [f"Disagreement {n}: {_one_line(r.topic) or '(no topic)'}", "Claims:"]
        lines += [f"- {_one_line(c)}" for c in r.claims]
        if r.among:
            kept = "; ".join(f'"{_one_line(r.claims[i])}"' for i in r.among)
            lines.append(
                f'Choice: keep it open as "{_TO_CONFIRM}" with only these values: {kept}.'
                " Leave the other values out."
            )
        elif r.chosen is None:
            lines.append(f'Choice: none. Keep it open as "{_TO_CONFIRM}" with both values.')
        else:
            mark = f' Mark it "{PER_RECORDING}" once.' if r.per_recording else " Add no mark."
            lines.append(f'Choice: "{_one_line(r.claims[r.chosen])}".{mark}')
        items.append("\n".join(lines))
    return (
        f"<combined>\n{neutralise_draft(draft)}\n</combined>\n\n"
        f"<choices>\n{chr(10).join(items) if items else 'None.'}\n</choices>"
    )


def build_choices_request(
    template: str, draft: str, resolutions: Sequence[Resolution], input_limit: Callable[[int], int]
) -> tuple[str, str, int]:
    """(system, user, tokens kept free for the answer) for updating the draft with the choices;
    CompareError when it does not fit."""
    system = f"{template.rstrip()}\n\n{CHOICES_OUTPUT_FORMAT}"
    user = build_choices_message(draft, resolutions)
    needed = ceil(UPDATE_TOKENS_PER_CHAR * text_size(draft))
    return system, user, _room_beside("the combined notes", text_size(system, user), needed, input_limit)


_BLOCK_START = re.compile(r"\s*(?:#{1,6}\s|[-*+]\s|\d{1,9}[.)]\s|>|```|\|)")
_HEADING = re.compile(r"\s*#{1,6}\s")


def draft_blocks(text: str) -> list[str]:
    """Paragraphs, headings and list items with their spaces collapsed, so re-wrapping a sentence
    changes nothing."""
    blocks: list[list[str]] = []
    open_block = False
    for line in text.splitlines():
        if not line.strip():
            open_block = False
        elif open_block and not _BLOCK_START.match(line):
            blocks[-1].append(line)
        else:
            blocks.append([line])
            open_block = not _HEADING.match(line)
    return [_SPACES.sub(" ", " ".join(b)).strip() for b in blocks]


def _opcodes(a: list[str], b: list[str]) -> list[tuple[str, int, int, int, int]]:
    return difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes()


def _changed_blocks(a: list[str], b: list[str]) -> int:
    return sum(max(i2 - i1, j2 - j1) for tag, i1, i2, j1, j2 in _opcodes(a, b) if tag != "equal")


def changed_blocks(before: str, after: str) -> int:
    return _changed_blocks(draft_blocks(before), draft_blocks(after))


# Shorter runs of the same characters are chance, not kept text.
_KEPT_RUN = 4


def _changed_chars(a: list[str], b: list[str]) -> int:
    total = 0
    for tag, i1, i2, j1, j2 in _opcodes(a, b):
        if tag == "equal":
            continue
        old, new = "\n".join(a[i1:i2]), "\n".join(b[j1:j2])
        chars = difflib.SequenceMatcher(None, old, new, autojunk=False)
        kept = sum(m.size for m in chars.get_matching_blocks() if m.size >= _KEPT_RUN)
        total += len(old) + len(new) - 2 * kept
    return total


def changed_chars(before: str, after: str) -> int:
    """Characters removed plus characters added, over the blocks that differ."""
    return _changed_chars(draft_blocks(before), draft_blocks(after))


def change_budget(changed: Sequence[Resolution]) -> int:
    """Characters the changed choices can explain: their claims, the open wording and the mark, once
    taken out and once written."""
    per = (sum(len(c) for c in r.claims) + len(_TO_CONFIRM) + len(PER_RECORDING) for r in changed)
    return 2 * sum(per) + CHARS_SLACK


_WORD = re.compile(r"[^\W_]{4,}")
# Words a question shares with a disagreement's topic and claims before it counts as asking it.
_QUESTION_WORDS = 2


def _words(text: str) -> set[str]:
    return set(_WORD.findall(text.casefold()))


def _answered_questions(a: list[str], b: list[str], changed: Sequence[Resolution]) -> set[int]:
    """Blocks of the draft the reply removed because a chosen claim answers them: one per chosen
    claim, each a question or in a section that is then empty, and asking about that disagreement
    more than about any other changed one."""
    left = Counter(b)
    gone = {i for i, block in enumerate(a) if not _HEADING.match(block) and left[block] == 0}
    # Sections whose heading went too: their blocks went with them.
    sections: list[tuple[bool, list[int]]] = [(False, [])]
    for i, block in enumerate(a):
        if _HEADING.match(block):
            sections.append((left[block] == 0, []))
        else:
            sections[-1][1].append(i)
    emptied = {i for dropped, s in sections if dropped and all(j in gone for j in s) for i in s}
    topics = [_words(" ".join((r.topic, *r.claims))) for r in changed]
    answered: set[int] = set()
    used: set[int] = set()
    for i in sorted(gone):
        if not (a[i].endswith("?") or i in emptied):
            continue
        scores = [len(_words(a[i]) & t) for t in topics]
        best = max(scores, default=0)
        if best < _QUESTION_WORDS or scores.count(best) > 1:
            continue
        r = scores.index(best)
        if changed[r].chosen is None or r in used:
            continue
        used.add(r)
        answered.add(i)
    return answered


def _without_answered(a: list[str], b: list[str], changed: Sequence[Resolution]) -> list[str]:
    """The draft's blocks less the answered questions, and less a heading left with nothing under it."""
    answered = _answered_questions(a, b, changed)
    left = Counter(b)
    sections: list[tuple[int | None, list[int]]] = [(None, [])]
    for i, block in enumerate(a):
        if _HEADING.match(block):
            sections.append((i, []))
        else:
            sections[-1][1].append(i)
    kept: list[str] = []
    for heading, under in sections:
        emptied = bool(under) and all(j in answered for j in under)
        if heading is not None and not (emptied and left[a[heading]] == 0):
            kept.append(a[heading])
        kept += [a[j] for j in under if j not in answered]
    return kept


def _drops_a_question(before: list[str], after: list[str]) -> bool:
    """A question left out that the choices do not answer."""
    deleted = (b for tag, i1, i2, _, _ in _opcodes(before, after) if tag == "delete" for b in before[i1:i2])
    return any(b.endswith("?") for b in deleted)


def parse_updated_draft(reply: str, current: str, changed: Sequence[Resolution]) -> str:
    """The updated draft from the model's answer, or CompareError. The answer may change only what
    the changed choices explain; the person's own text, block tags included, comes back as written."""
    if len(reply) > MAX_REPLY_CHARS:
        raise CompareError(f"the answer is longer than {MAX_REPLY_CHARS} characters")
    # The last opening tag: a model may echo the format first. The last closing one: the draft may
    # mention the tag.
    opens = list(_DRAFT_OPEN.finditer(reply))
    if not opens:
        raise CompareError("the answer has no <combined> block; it may have been cut off")
    closes = list(_DRAFT_CLOSE.finditer(reply, opens[-1].end()))
    if not closes:
        raise CompareError("the updated notes are not closed; the answer may have been cut off")
    draft = _unfence(_CONTROL.sub("", reply[opens[-1].end() : closes[-1].start()]))
    if not draft or draft == _CHOICES_FORMAT_DRAFT:
        raise CompareError("the updated notes are empty")
    if len(draft) > MAX_DRAFT_CHARS:
        raise CompareError(f"the updated notes are longer than {MAX_DRAFT_CHARS} characters")
    after = draft_blocks(draft)
    # A question a chosen claim answers may go, with its heading when nothing is left under it.
    before = _without_answered(draft_blocks(neutralise_draft(current)), after, changed)
    changes = len(changed)
    # Leaving values out always shows; an unchanged answer followed the template's "keep it open".
    if before == after and any(r.among for r in changed):
        raise CompareError(CHANGED_NOTHING)
    if (
        _changed_blocks(before, after) > LINES_PER_CHANGE * max(changes, 1)
        or _changed_chars(before, after) > change_budget(changed)
        or len(before) - len(after) > changes
        or any(h not in after for h in before if _HEADING.match(h))
        or _drops_a_question(before, after)
    ):
        raise CompareError(CHANGED_TOO_MUCH)
    return restore_draft_tags(draft, current)

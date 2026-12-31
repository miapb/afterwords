"""Questions about one meeting: the request to the summary engine and a reader for its answer.

Pure: the caller loads the material, ranks the transcript lines for a long meeting and stores the
result. The answer is untrusted text; the lines it cites are checked against the lines it was shown."""
import re
import sys
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from itertools import zip_longest

from meetingnotes.core.compare import strip_invisible
from meetingnotes.core.merge import format_timestamp
from meetingnotes.core.search import words
from meetingnotes.core.text_size import text_size
from meetingnotes.models import Segment

MAX_QUESTION_CHARS = 2_000
MAX_QUESTIONS = 200
MAX_REPLY_CHARS = 100_000
MAX_ANSWER_CHARS = 20_000
MAX_CITATIONS = 20
# Tokens kept free for the answer.
ANSWER_ROOM = 2048
# Earlier questions sent with a follow-up: the newest ones, as many as fit both caps.
MAX_HISTORY_PAIRS = 6
MAX_HISTORY_CHARS = 8_000
MAX_HISTORY_ANSWER_CHARS = 2_000
# Lines either side of a search hit, so the hit is read in its context.
NEIGHBOURS = 2
MAX_SEARCH_TERMS = 12
# Lines to pick excerpts from when a meeting is too long to send whole.
MAX_SEARCH_HITS = 200
# Below this much room for transcript lines, earlier questions are left out to make room.
MIN_EXCERPT_CHARS = 2_000

# The reader depends on this, so it is added after the editable template and cannot be edited away.
OUTPUT_FORMAT = """\
Answer in exactly this format and nothing else:

<answer>
The answer in Markdown.
</answer>
<lines>[123, 456]</lines>

Rules for the answer:
- "lines" are the numbers after # at the start of the transcript lines the answer relies on. Use []
  when it relies on none of them, or when there is no transcript.
- Do not write line numbers in the answer itself.
- If the material does not answer the question, say so plainly in the answer instead of guessing."""

PARTIAL_NOTE = (
    "The meeting is too long to send whole: only the transcript lines that match the question are given,"
    " with the lines around them. … marks lines left out."
)

_FORMAT_ANSWER = "The answer in Markdown."
_GAP = "…"
_TAGS = r"(?:transcript|notes?|summary|earlier|question|answer|lines)"
_BLOCK_TAG = re.compile(rf"[<＜﹤](?=\s*[/／]?\s*{_TAGS}\b)", re.IGNORECASE)
_SAFE_LT = "‹"
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_SPACES = re.compile(r"\s+")
# Thai, Lao, Burmese and Khmer, Japanese and Chinese.
_NO_SPACES = re.compile(r"[\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3041-\u30ff\u3400-\u4dbf\u4e00-\u9fff]+")
_ANSWER_OPEN = re.compile(r"<\s*answer\s*>", re.IGNORECASE)
_ANSWER_CLOSE = re.compile(r"<\s*/\s*answer\s*>", re.IGNORECASE)
_LINES = re.compile(r"<\s*lines\s*>(.*?)(?:<\s*/\s*lines\s*>|\Z)", re.IGNORECASE | re.DOTALL)
_REF = re.compile(r"#?(\d{1,18})")
# "(#12, #14)" or "[#12]" written into the answer despite the rules: kept as citations, taken out.
_INLINE_REFS = re.compile(r"[ \t]*[\[(]\s*#\d{1,18}(?:\s*[,;]\s*#?\d{1,18})*\s*[\])]")
_FENCED = re.compile(r"\A```[A-Za-z]*[ \t]*\n(.*)\n[ \t]*```\Z", re.DOTALL)

# Words that say nothing about what is asked, in English and Norwegian.
STOP_WORDS = frozenset(
    """
    a about after all also am an and any are as at be been before but by can could did do does done
    for from get got had has have he her him his how i if in into is it its me my no not of on or our
    out over said say says she so than that the their them then there these they this those to up us
    was we were what when where which who whom why will with would you your
    av at da de dem den denne dere det dette du eller en er et for fra han har hadde hun hva hvem hvor
    hvordan hvorfor hvilke hvilken i ikke jeg kan med meg men mot nå når og om oss på sa seg sin skal
    som så til var vi vil ble blir blitt
    """.split()
)


class AskError(ValueError):
    """The meeting cannot be asked about, or the answer cannot be read. The message holds no text."""


def clean_question(text: str) -> str:
    """The question without control or invisible characters. ValueError when empty or too long."""
    question = strip_invisible(_CONTROL.sub("", text)).strip()
    if not question:
        raise ValueError("the question is empty")
    if len(question) > MAX_QUESTION_CHARS:
        raise ValueError(f"the question is longer than {MAX_QUESTION_CHARS} characters")
    return question


def search_terms(question: str) -> list[str]:
    """The question's words worth looking up in the transcript, in order, without filler words."""
    return _worth_finding(question)[:MAX_SEARCH_TERMS]


def _worth_finding(question: str) -> list[str]:
    found = dict.fromkeys(words(question))
    return [word for word in found if word not in STOP_WORDS and (len(word) > 1 or word.isdigit())]


def match_expression(terms: Sequence[str]) -> str | None:
    """An FTS5 MATCH string where any term counts, each as the start of a word."""
    return " OR ".join(f'"{t}"*' for t in terms) or None


def rank_by_pairs(question: str, lines: Sequence[tuple[int, str]]) -> list[int]:
    """The ids of the lines that share pairs of characters with the question, the rarest pairs first. For
    scripts without spaces between words, where the search takes a whole sentence for one word."""
    wanted = _pairs(question)
    if not wanted:
        return []
    shared = {segment_id: wanted & _pairs(line) for segment_id, line in lines}
    holding = Counter(pair for pairs in shared.values() for pair in pairs)
    scores = {segment_id: sum(1 / holding[p] for p in pairs) for segment_id, pairs in shared.items() if pairs}
    return sorted(scores, key=lambda segment_id: -scores[segment_id])


def rank_by_words(question: str, lines: Sequence[tuple[int, str]]) -> list[int]:
    """The ids of the lines that share words with a question of more words than the search takes, the rarest
    words first, and of two such lines the shorter one. The small words of most languages are not left out,
    but nearly every line has them, so what the question is about counts more, wherever it stands in it."""
    wanted = _worth_finding(question)
    if len(wanted) <= MAX_SEARCH_TERMS:
        return []
    length: dict[int, int] = {}
    holding: defaultdict[str, set[int]] = defaultdict(set)
    for segment_id, line in lines:
        said = words(line)
        length[segment_id] = len(said)
        for word in said:
            holding[word].add(segment_id)
    known = sorted(holding)
    scores: Counter[int] = Counter()
    for start in wanted:
        begin_with_it = known[bisect_left(known, start) : bisect_right(known, start + chr(sys.maxunicode))]
        found = {segment_id for word in begin_with_it for segment_id in holding[word]}
        for segment_id in found:
            scores[segment_id] += 1 / len(found)
    average = sum(length.values()) / max(len(length), 1)
    best = sorted(scores, key=lambda segment_id: -scores[segment_id] / (average + length[segment_id]))
    return best[:MAX_SEARCH_HITS]


def _pairs(text: str) -> set[str]:
    return {run[i : i + 2] for run in _NO_SPACES.findall(text) for i in range(len(run) - 1)}


@dataclass(frozen=True)
class Exchange:
    question: str
    answer: str


@dataclass(frozen=True)
class AskRequest:
    system: str
    user: str
    # The segment ids the model was shown; only these may be cited.
    segment_ids: frozenset[int]
    # Only parts of the transcript were sent.
    partial: bool
    lines_sent: int
    lines_total: int
    history_sent: int


def _neutralise(text: str) -> str:
    return _BLOCK_TAG.sub(_SAFE_LT, strip_invisible(text))


def _lines(segments: Sequence[Segment]) -> list[tuple[int, str]]:
    found = []
    for s in segments:
        if s.id is not None and s.text.strip():
            text = _SPACES.sub(" ", s.text).strip()
            found.append((s.id, f"#{s.id} [{format_timestamp(s.start_ms)}] {s.speaker or 'others'}: {text}"))
    return found


def _history(exchanges: Sequence[Exchange]) -> list[str]:
    """The newest exchanges that fit the caps, oldest first."""
    kept: list[str] = []
    size = 0
    for exchange in reversed(exchanges[-MAX_HISTORY_PAIRS:]):
        answer = exchange.answer.strip()
        if len(answer) > MAX_HISTORY_ANSWER_CHARS:
            answer = answer[: MAX_HISTORY_ANSWER_CHARS - 1].rstrip() + _GAP
        block = f"Question: {exchange.question.strip()}\nAnswer: {answer}"
        if size + len(block) > MAX_HISTORY_CHARS:
            break
        kept.insert(0, block)
        size += len(block)
    return kept


def build_user_message(
    question: str, notes: str, summary: str, transcript: str, *, partial: bool, history: Sequence[str] = ()
) -> str:
    blocks = [
        f"<summary>\n{_neutralise(summary.strip())}\n</summary>"
        if summary.strip()
        else "There is no summary of this meeting.",
        f"<notes>\n{_neutralise(notes.strip())}\n</notes>"
        if notes.strip()
        else "The person wrote no notes for this meeting.",
    ]
    if transcript:
        note = f"{PARTIAL_NOTE}\n" if partial else ""
        blocks.append(f"<transcript>\n{note}{_neutralise(transcript)}\n</transcript>")
    elif partial:
        blocks.append(f"<transcript>\n{PARTIAL_NOTE}\nNo line matches the question.\n</transcript>")
    else:
        blocks.append("There is no transcript of this meeting.")
    if history:
        earlier = "\n\n".join(_neutralise(h) for h in history)
        blocks.append(
            f"Earlier questions about this meeting, oldest first:\n<earlier>\n{earlier}\n</earlier>"
        )
    blocks.append(f"<question>\n{_neutralise(question)}\n</question>")
    return "\n\n".join(blocks)


def select_lines(lines: Sequence[tuple[int, str]], ranked: Iterable[int], budget: int) -> list[int]:
    """Positions of the lines to send, in time order: each ranked hit with its neighbours, best hits
    first, as long as they fit in the budget, counted as text_size does (gap marks included)."""
    position = {segment_id: i for i, (segment_id, _) in enumerate(lines)}
    chosen: set[int] = set()
    used = 0
    for segment_id in ranked:
        hit = position.get(segment_id)
        if hit is None or hit in chosen:
            continue
        near = range(max(hit - NEIGHBOURS, 0), min(hit + NEIGHBOURS + 1, len(lines)))
        group = [p for p in near if p not in chosen]
        # A gap mark may come before and after each new group.
        cost = sum(text_size(lines[p][1]) + 1 for p in group) + 2 * (len(_GAP) + 1)
        if used + cost > budget:
            group = [hit]
            cost = text_size(lines[hit][1]) + 1 + 2 * (len(_GAP) + 1)
            if used + cost > budget:
                continue
        chosen.update(group)
        used += cost
    return sorted(chosen)


def _excerpt(lines: Sequence[tuple[int, str]], positions: Sequence[int]) -> str:
    out: list[str] = []
    previous = -1
    for p in positions:
        if p != previous + 1:
            out.append(_GAP)
        out.append(lines[p][1])
        previous = p
    if positions and positions[-1] != len(lines) - 1:
        out.append(_GAP)
    return "\n".join(out)


def build_request(
    template: str,
    question: str,
    segments: Sequence[Segment],
    *,
    notes: str,
    summary: str,
    history: Sequence[Exchange],
    max_input_chars: int,
    ranked: Iterable[int] = (),
) -> AskRequest:
    """The whole transcript when it fits the engine; otherwise the lines that match the question best,
    with their neighbours. The summary and notes always go along; earlier questions only while there is
    room for them."""
    lines = _lines(segments)
    if not lines and not notes.strip():
        raise AskError("there is no transcript and there are no notes to answer from")
    system = f"{template.rstrip()}\n\n{OUTPUT_FORMAT}"
    earlier = _history(history)

    def size(transcript: str, partial: bool, kept: Sequence[str]) -> int:
        user = build_user_message(question, notes, summary, transcript, partial=partial, history=kept)
        return text_size(system, user)

    whole = "\n".join(line for _, line in lines)
    for kept in (earlier[i:] for i in range(len(earlier) + 1)):
        if size(whole, False, kept) <= max_input_chars:
            user = build_user_message(question, notes, summary, whole, partial=False, history=kept)
            ids = frozenset(i for i, _ in lines)
            return AskRequest(system, user, ids, False, len(lines), len(lines), len(kept))

    by_pairs = rank_by_pairs(question, lines)
    if by_words := rank_by_words(question, [(s.id, s.text) for s in segments if s.id is not None]):
        # In turn, so that what the search finds best has room too: a chance word can be rarer than the topic.
        turns = zip_longest(by_words, ranked, by_pairs)
        ranked = [hit for turn in turns for hit in turn if hit is not None]
    else:
        ranked = [*ranked, *by_pairs]
    kept = earlier
    while True:
        budget = max_input_chars - size("", True, kept)
        if budget >= MIN_EXCERPT_CHARS or not kept:
            break
        kept = kept[1:]
    if budget < 0:
        raise AskError(
            "the notes and the summary are too long for this engine."
            " Choose an engine that can read more at once."
        )
    positions = select_lines(lines, ranked, budget)
    excerpt = _excerpt(lines, positions)
    user = build_user_message(question, notes, summary, excerpt, partial=True, history=kept)
    ids = frozenset(lines[p][0] for p in positions)
    return AskRequest(system, user, ids, True, len(positions), len(lines), len(kept))


@dataclass(frozen=True)
class Answer:
    text: str
    # Checked against the lines the model was shown, in the order it gave them.
    citations: tuple[int, ...]
    # References to lines it was not shown, dropped; for the log.
    dropped: int


def parse_reply(reply: str, segment_ids: Iterable[int]) -> Answer:
    """Reads the model's answer, or raises AskError saying what was wrong with it. A reply without the
    answer block is taken as the answer itself, since some models leave the tags out."""
    if len(reply) > MAX_REPLY_CHARS:
        raise AskError(f"the answer is longer than {MAX_REPLY_CHARS} characters")
    text = strip_invisible(_CONTROL.sub("", reply)).replace("\r\n", "\n")
    refs: list[str] = []
    # The last block: a model may echo the format before its answer.
    opens = list(_ANSWER_OPEN.finditer(text))
    if opens:
        rest = text[opens[-1].end():]
        close = _ANSWER_CLOSE.search(rest)
        lines_block = _LINES.search(rest, close.end() if close else 0)
        end = close.start() if close else (lines_block.start() if lines_block else len(rest))
        body = rest[:end]
    else:
        lines_block = None
        for found in _LINES.finditer(text):
            lines_block = found
        body = text[: lines_block.start()] + text[lines_block.end():] if lines_block else text
    if lines_block:
        refs.extend(_REF.findall(lines_block.group(1)))
    for inline in _INLINE_REFS.finditer(body):
        refs.extend(_REF.findall(inline.group()))
    body = _unfence(_INLINE_REFS.sub("", body))
    if not body or body == _FORMAT_ANSWER:
        raise AskError("the answer is empty")
    if len(body) > MAX_ANSWER_CHARS:
        body = body[: MAX_ANSWER_CHARS - 1].rstrip() + _GAP
    known = set(segment_ids)
    citations: list[int] = []
    dropped = 0
    for ref in refs:
        number = int(ref)
        if number not in known:
            dropped += 1
        elif number not in citations and len(citations) < MAX_CITATIONS:
            citations.append(number)
    return Answer(body, tuple(citations), dropped)


def _unfence(text: str) -> str:
    text = text.strip()
    match = _FENCED.match(text)
    return match.group(1).strip() if match else text

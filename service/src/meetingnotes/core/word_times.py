"""When each word of a line was said, so the line can be cut between two of them."""

import json
from collections.abc import Sequence
from dataclasses import replace
from typing import NamedTuple

from meetingnotes.models import Segment

# A word as the speech model gives it: its text with the space before it, and its start and end in seconds.
SpokenWord = tuple[str, float, float]
# The model counts a pause before a word as part of the word. It was said in the last part of that time.
LONGEST_WORD_MS = 500
# A line that starts longer than this before its first word starts too early: the model can count seconds of
# silence or noise as part of a line.
LONGEST_LEAD_MS = 1000
# A word that was heard twice in the same sound ended at the same time, give or take this much. Measured: at
# most 80 ms. Somebody who says a word again takes longer.
SAME_SOUND_MS = 200


class Word(NamedTuple):
    # Where its text ends in the line.
    until: int
    start_ms: int
    end_ms: int


def words_per_line(lines: Sequence[str], words: Sequence[SpokenWord]) -> list[list[SpokenWord]]:
    """The words of each line. Empty for a line whose text they do not make up, and for those after it."""
    out: list[list[SpokenWord]] = []
    at = 0
    for line in lines:
        first, length = at, 0
        while at < len(words) and length < len(line):
            length += len(words[at][0])
            at += 1
        if "".join(word[0] for word in words[first:at]) != line:
            break
        out.append(list(words[first:at]))
    return out + [[] for _ in lines[len(out) :]]


def _begin_ms(start: float, end: float) -> int:
    return max(round(start * 1000), round(end * 1000) - LONGEST_WORD_MS)


def _are_of(words: Sequence[SpokenWord], text: str) -> bool:
    return bool(words) and "".join(word[0] for word in words).strip() == text


def said_from(words: Sequence[SpokenWord], text: str, start_ms: int, end_ms: int) -> int:
    """When the line starts: where the model says, or at its first word when that comes much later."""
    if not _are_of(words, text):
        return start_ms
    begin_ms = _begin_ms(*words[0][1:])
    return begin_ms if start_ms + LONGEST_LEAD_MS < begin_ms < end_ms else start_ms


def packed(words: Sequence[SpokenWord], text: str, start_ms: int) -> str | None:
    """For Segment.words, or None when these are not the words of the text. The times count from the
    start of the line, so a line can be moved in time."""
    if not _are_of(words, text):
        return None
    said = "".join(word[0] for word in words)
    until = len(said.lstrip()) - len(said)
    out = []
    for word, start, end in words:
        until += len(word)
        out.append(Word(min(max(until, 0), len(text)), _begin_ms(start, end), round(end * 1000)))
    return _pack(out, start_ms)


def _pack(words: Sequence[Word], start_ms: int) -> str:
    return json.dumps(
        [[w.until, w.start_ms - start_ms, w.end_ms - start_ms] for w in words], separators=(",", ":")
    )


def words_of(segment: Segment) -> list[Word]:
    """Empty when the times are not known, or not those of this text."""
    words = [
        Word(until, segment.start_ms + start, segment.start_ms + end)
        for until, start, end in json.loads(segment.words or "[]")
    ]
    return words if words and words[-1].until == len(segment.text) else []


def cut(segment: Segment, at: Sequence[int]) -> list[Segment]:
    """The line in pieces, a new one from each of these words on. Every piece has the id of the line."""
    words = words_of(segment)

    # The first and last words can reach outside the line, and a piece must not pass the next line.
    def inside(ms: int) -> int:
        return min(max(ms, segment.start_ms), segment.end_ms)

    pieces = []
    for first, last in zip([0, *at], [*at, len(words)], strict=True):
        begin = words[first - 1].until if first else 0
        text = segment.text[begin : words[last - 1].until]
        begin += len(text) - len(text.lstrip())
        text = text.strip()
        start_ms = inside(words[first].start_ms) if first else segment.start_ms
        end_ms = inside(words[last - 1].end_ms) if last < len(words) else segment.end_ms
        pieces.append(
            replace(
                segment,
                start_ms=start_ms,
                end_ms=max(start_ms, end_ms),
                text=text,
                words=_pack(
                    [w._replace(until=min(max(w.until - begin, 0), len(text))) for w in words[first:last]],
                    start_ms,
                ),
            )
        )
    return pieces


def without_words_heard_twice(lines: Sequence[Segment], before: Segment | None) -> list[Segment]:
    """The lines, without the words at their start that the line before them has too, of the same sound.

    Where a recording is written in parts, the next part starts where the model says that a line began. That
    can be a little early, and then the end of the line before it is heard once more. The time of each word
    tells: somebody who says the same words again says them later."""
    left = list(lines)
    while before is not None and left:
        words = words_of(left[0])
        again = _heard_twice(before, left[0])
        if not again:
            break
        if again < len(words):
            left[0] = cut(left[0], [again])[1]
            break
        del left[0]
    return left


def _heard_twice(before: Segment, line: Segment) -> int:
    """How many words at the start of the line are the last words of the line before it, of the same sound."""
    known = _said(before)
    words = _said(line)
    same = [at for at, (text, end_ms) in enumerate(words) if text and _is_among(text, end_ms, known)]
    # Between them can be a word that was heard only the second time. When most are such words, the same
    # word is there by chance.
    if not same or 2 * len(same) <= same[-1] + 1:
        return 0
    until = same[-1] + 1
    while until < len(words) and not words[until][0]:
        # A dash of its own goes with the word before it.
        until += 1
    return until


def _is_among(text: str, end_ms: int, known: Sequence[tuple[str, int]]) -> bool:
    return any(text == other and abs(end_ms - other_ms) <= SAME_SOUND_MS for other, other_ms in known)


def _said(segment: Segment) -> list[tuple[str, int]]:
    """Each word without its punctuation and capitals, and when it ended."""
    out = []
    begin = 0
    for word in words_of(segment):
        text = segment.text[begin : word.until]
        out.append(("".join(ch for ch in text if ch.isalnum()).casefold(), word.end_ms))
        begin = word.until
    return out

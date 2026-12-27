"""When each word of a line was said, so the line can be cut between two of them."""

import json
from collections.abc import Sequence
from dataclasses import replace
from itertools import pairwise
from typing import NamedTuple

from meetingnotes.core.merge import JOIN_GAP_MS
from meetingnotes.models import Segment

# A word as the speech model gives it: its text with the space before it, and its start and end in seconds.
SpokenWord = tuple[str, float, float]
# The model counts a pause before a word as part of the word. It was said in the last part of that time.
LONGEST_WORD_MS = 500
# A line that starts longer than this before its first word starts too early: the model can count seconds of
# silence or noise as part of a line.
LONGEST_LEAD_MS = 1000
# A word that was heard twice in the same sound ended at the same time, give or take this much. Measured for
# the last word of a line at 511 cuts: 0 to 200 ms when it was heard twice, 700 ms or more when it was not.
SAME_SOUND_MS = 250
DASHES = ("-", "–", "—")


class Word(NamedTuple):
    # Where its text ends in the line.
    until: int
    start_ms: int
    end_ms: int


def words_per_line(lines: Sequence[str], words: Sequence[SpokenWord]) -> list[list[SpokenWord]]:
    """The words of each line. Empty for a line whose text they do not make up, and for those after it."""
    out: list[list[SpokenWord]] = []
    left = list(words)
    at = 0
    for line in lines:
        first, rest = at, line
        while rest and at < len(left):
            word = left[at][0]
            if rest.startswith(word):
                rest = rest[len(word) :]
                at += 1
            elif word.startswith(rest) and not (rest[-1].isalnum() and word[len(rest)].isalnum()):
                left[at : at + 1] = _parted(left[at], len(rest))
            else:
                break
        if rest:
            break
        out.append(left[first:at])
    return out + [[] for _ in lines[len(out) :]]


def _parted(word: SpokenWord, at: int) -> list[SpokenWord]:
    """The last word of a line and the first of the next, which the model gives as one word when there is no
    space between them: "and..." and "...then". One was said when the time of both began, the other when it
    ended."""
    text, start, end = word
    middle = (start + end) / 2
    longest = LONGEST_WORD_MS / 1000
    return [(text[:at], start, min(start + longest, middle)), (text[at:], max(end - longest, middle), end)]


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


def cut_at_pauses(segment: Segment) -> list[Segment]:
    """The line, cut where two of its words are as far apart as lines that are shown apart.

    The model can write what somebody says before and after another person's answer as one line. The answer
    is a line of the other track, and as one line all of it would stand before the answer."""
    words = words_of(segment)
    pauses = []
    for at, (before, word) in enumerate(pairwise(words), 1):
        # The model can place a word outside its line, and cut moves it inside. A piece that begins at the end
        # would be a later line for the transcribe step.
        pause_ms = word.start_ms - max(before.end_ms, segment.start_ms)
        # The model gives "l'été" and "to-day" as two words each.
        new_word = segment.text[before.until : before.until + 1].isspace()
        if pause_ms >= JOIN_GAP_MS and word.start_ms < segment.end_ms and new_word:
            pauses.append(at)
    return cut(segment, pauses) if pauses else [segment]


def without_words_heard_twice(lines: Sequence[Segment], before: Segment | None) -> list[Segment]:
    """The lines, without the words at their start that the line before them has too, of the same sound.

    Where a recording is written in parts, the next part starts where the model says that a line began. That
    can be a little early, and then the end of the line before it is heard once more. The time of each word
    tells: somebody who says the same words again says them later."""
    again = _heard_twice(before, lines[0]) if before is not None and lines else 0
    if not again:
        return list(lines)
    rest = cut(lines[0], [again])[1:] if again < len(words_of(lines[0])) else []
    if any(piece.start_ms >= piece.end_ms for piece in rest):
        # A line has to begin before the end of its part, or the transcribe step takes it for a later one.
        return list(lines)
    return [*rest, *lines[1:]]


def _heard_twice(before: Segment, line: Segment) -> int:
    """How many words at the start of the line are the last words of the line before it, of the same sound."""
    known = [said for said in _said(before) if said[0] not in DASHES]
    words = _said(line)
    last = next((at for at, said in enumerate(words) if _is_among(said, known[-1:])), None)
    if last is None:
        return 0
    until = last + 1
    # Between them can be a word that was heard only the second time. When most are such words, the last word
    # is the same by chance.
    if 2 * sum(_is_among(said, known) for said in words[:until]) <= until:
        return 0
    while until < len(words) and words[until][0] in DASHES:
        until += 1
    return until


def _is_among(said: tuple[str, Word], known: Sequence[tuple[str, Word]]) -> bool:
    """Whether one of them is the same word in the same sound. A word that is said again begins only when the
    first has ended, also when it is a short one that ends soon after it."""
    text, word = said
    return any(
        text == other
        and abs(word.end_ms - heard.end_ms) <= SAME_SOUND_MS
        and word.start_ms < heard.end_ms
        and heard.start_ms < word.end_ms
        for other, heard in known
    )


def _said(segment: Segment) -> list[tuple[str, Word]]:
    """Each word without its punctuation and capitals. A sign of its own, such as %, is a word too."""
    out = []
    begin = 0
    for word in words_of(segment):
        text = segment.text[begin : word.until].strip()
        out.append(("".join(ch for ch in text if ch.isalnum()).casefold() or text, word))
        begin = word.until
    return out

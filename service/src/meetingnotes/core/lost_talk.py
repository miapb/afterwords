"""Talk that the speech model left out. It can write one short line, or only dots, for half a minute in which
much was said. No line tells about it, but there is speech without a word."""

from collections.abc import Sequence
from itertools import pairwise
from typing import NamedTuple

from meetingnotes.core.loops import words_in
from meetingnotes.core.speech_windows import Region
from meetingnotes.core.word_times import LONGEST_WORD_MS, SpokenWord

# So much speech without a word is talk that the model left out.
LOST_TALK_S = 2.5
# So many words at one end of a line can have a time on the other side of what the model left out.
FEW_WORDS = 3
# A word that is heard from another starting point ends at the same time, give or take this much. Of 3,000
# words in seven languages, 99 % were less than 0.2 s apart.
WORD_TIME_OFF_S = 0.5
_SENTENCE_ENDS = (".", "!", "?", "…")


class Line(NamedTuple):
    """A line as the speech model gives it, in seconds, with its words when it gave their times too."""

    start: float
    end: float
    text: str
    words: list[SpokenWord]


def when_said(word: SpokenWord) -> Region:
    """The model counts a pause before a word as part of it."""
    return max(word[1], word[2] - LONGEST_WORD_MS / 1000), word[2]


def wordless(lines: list[Line], window: Region) -> list[Region]:
    """Where no word is written for LOST_TALK_S or more. A line without word times counts as full."""
    parts = []
    until = window[0]
    for line in lines:
        times = [when_said(word) for word in _loose(line)[1]]
        if not line.words and words_in(line.text):
            times = [(line.start, line.end)]
        for start, end in times:
            if start - until >= LOST_TALK_S:
                parts.append((until, start))
            until = max(until, end)
    return [*parts, (until, window[1])] if window[1] - until >= LOST_TALK_S else parts


def around(lines: list[Line], part: Region, found: Sequence[Line] = ()) -> tuple[list[Line], list[Line]]:
    """The lines before and after a part without words. A line around it is cut in two. The first or last
    words of a line that stand in the part go to the others, or away when they were found there."""
    before, after = [], []
    for line in lines:
        if not line.words or line.end <= part[0] or line.start >= part[1]:
            (before if line.end <= part[0] or line.start < part[0] else after).append(line)
            continue
        first, words, last = _loose(line)
        there = [word for word in words if when_said(word)[1] <= part[0]]
        rest = [word for word in words if when_said(word)[0] >= part[1]]
        if there:
            own = _of([*first, *there, *([] if rest or _is_in(last, found) else _at(part[0], last))])
            before.append(own._replace(start=min(line.start, own.start)))
        if rest:
            start = when_said(rest[0])[0]
            own = _of([*([] if there or _is_in(first, found) else _at(start, first)), *rest, *last])
            after.append(own._replace(end=max(line.end, own.end)))
    return before, after


def said_in(lines: list[Line], part: Region) -> list[Line]:
    """The lines with only the words of this part. Without word times nobody knows, so those stay out."""
    cut = ([word for word in _spoken(line) if part[0] < sum(when_said(word)) / 2 < part[1]] for line in lines)
    return [_within(_of(words), part) for words in cut if words]


def without_seams(found: list[Line], before: list[Line], after: list[Line]) -> list[Line]:
    """The lines without the words at their two ends that stand beside them already, of the same sound."""
    words = [word for line in found for word in line.words]
    first = _shared([word for line in before for word in line.words], words)
    last = _shared(words, [word for line in after for word in line.words])
    kept = []
    at = 0
    for line in found:
        own = [word for n, word in enumerate(line.words, at) if first <= n < len(words) - last]
        at += len(line.words)
        if own:
            kept.append(line if own == line.words else _of(own))
    return kept


def all_words(lines: list[Line]) -> list[str]:
    return words_in(" ".join(line.text for line in lines))


def _spoken(line: Line) -> list[SpokenWord]:
    """The words of a line. A sign that the model gives as a word of its own, such as "...", goes with the
    word before it."""
    words: list[SpokenWord] = []
    for word in line.words:
        if words_in(word[0]):
            words.append(word)
        elif words:
            text, start, end = words[-1]
            words[-1] = text + word[0], start, end
    return words


def _loose(line: Line) -> tuple[list[SpokenWord], list[SpokenWord], list[SpokenWord]]:
    """The first words of a line, the others, and the last ones. The model can count talk that it left out as
    part of the line after it or before it. The first or last words of that line then have a time on the other
    side of the talk, in the middle of a sentence."""
    words = _spoken(line)
    times = [when_said(word) for word in words]
    apart = [
        at
        for at, ((_, end), (start, _)) in enumerate(pairwise(times), 1)
        if start - end >= LOST_TALK_S and not words[at - 1][0].rstrip().endswith(_SENTENCE_ENDS)
    ]
    few = min(FEW_WORDS, len(words) // 2)
    begin = max((at for at in apart if at <= few), default=0)
    end = min((at for at in apart if at > begin and len(words) - at <= few), default=len(words))
    return words[:begin], words[begin:end], words[end:]


def _is_in(words: list[SpokenWord], found: Sequence[Line]) -> bool:
    """Whether these words were found where they stand."""
    others = [word for line in found for word in line.words]
    pieces = (others[at : at + len(words)] for at in range(len(others)))
    return bool(words) and any(_is_same_sound(words, piece) for piece in pieces if piece)


def _shared(words: list[SpokenWord], others: list[SpokenWord]) -> int:
    """How many words at the end of the one are the first of the other."""
    most = min(len(words), len(others))
    return next((n for n in range(most, 0, -1) if _is_same_sound(words[-n:], others[:n])), 0)


def _is_same_sound(words: list[SpokenWord], others: list[SpokenWord]) -> bool:
    """Whether they are the same words at about the same time. Somebody who says them again does so later."""
    # Words that were moved to the side all have the same time, that of their first or last one.
    if min(abs(words[at][2] - others[at][2]) for at in (0, -1)) > WORD_TIME_OFF_S:
        return False
    said, other = (words_in("".join(word[0] for word in each)) for each in (words, others))
    return said == other


def _at(time: float, words: list[SpokenWord]) -> list[SpokenWord]:
    return [(text, time, time) for text, _, _ in words]


def _of(words: list[SpokenWord]) -> Line:
    """The line that these words make up."""
    return Line(when_said(words[0])[0], words[-1][2], "".join(word[0] for word in words), words)


def _within(line: Line, part: Region) -> Line:
    return line._replace(start=max(line.start, part[0]), end=min(line.end, part[1]))

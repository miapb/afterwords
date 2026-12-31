"""Talk that the speech model left out. It can write one short line, or only dots, for half a minute in which
much was said. No line tells about it, but there is speech without a word."""

from itertools import pairwise
from typing import NamedTuple

from meetingnotes.core.loops import words_in
from meetingnotes.core.speech_windows import Region
from meetingnotes.core.word_times import LONGEST_WORD_MS, SpokenWord

# So much speech without a word is talk that the model left out.
LOST_TALK_S = 2.5
# So many words at one end of a line can have a time on the other side of what the model left out.
FEW_WORDS = 3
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
        if line.words:
            _, words, _ = _loose(line)
            times = [when_said(word) for word in words if words_in(word[0])]
        else:
            times = [(line.start, line.end)] if words_in(line.text) else []
        for start, end in times:
            if start - until >= LOST_TALK_S:
                parts.append((until, start))
            until = max(until, end)
    return [*parts, (until, window[1])] if window[1] - until >= LOST_TALK_S else parts


def around(lines: list[Line], part: Region) -> tuple[list[Line], list[Line]]:
    """The lines before and after a part without words. A line around it is cut in two."""
    before, after = [], []
    for line in lines:
        if not line.words or line.end <= part[0] or line.start >= part[1]:
            (before if line.start < part[0] else after).append(line)
            continue
        first, words, last = _loose(line)
        there = [word for word in words if when_said(word)[1] <= part[0]]
        rest = [word for word in words if when_said(word)[0] >= part[1]]
        if there:
            beside = [] if rest else _at(part[0], last)
            start = min(line.start, when_said(there[0])[0])
            before.append(_of([*_at(start, first), *there, *beside], start, part[0]))
        if rest:
            start = when_said(rest[0])[0]
            beside = [] if there else _at(start, first)
            after.append(_of([*beside, *rest, *_at(line.end, last)], start, max(start, line.end)))
    return before, after


def said_in(lines: list[Line], part: Region) -> list[Line]:
    """The lines with only the words of this part. Without word times nobody knows, so those stay out."""
    cut = ([word for word in line.words if part[0] < sum(when_said(word)) / 2 < part[1]] for line in lines)
    return [
        _of(words, max(when_said(words[0])[0], part[0]), min(words[-1][2], part[1])) for words in cut if words
    ]


def without_seams(found: list[Line], before: list[Line], after: list[Line]) -> list[Line]:
    """The lines without the words at their two ends that stand beside them already."""
    words = [word for line in found for word in line.words]
    there, next_to_it = all_words(before), all_words(after)
    some = range(FEW_WORDS, 0, -1)
    first = next((n for n in some if _is_end(there, _said(words[:n]))), 0)
    last = next((n for n in some if _is_end(next_to_it[::-1], _said(words[-n:])[::-1])), 0)
    kept = []
    at = 0
    for line in found:
        own = [word for n, word in enumerate(line.words, at) if first <= n < len(words) - last]
        at += len(line.words)
        if own:
            kept.append(line if own == line.words else _of(own, when_said(own[0])[0], own[-1][2]))
    return [line for line in kept if words_in(line.text)]


def all_words(lines: list[Line]) -> list[str]:
    return words_in(" ".join(line.text for line in lines))


def _loose(line: Line) -> tuple[list[SpokenWord], list[SpokenWord], list[SpokenWord]]:
    """The first words of a line, the others, and the last ones. The model can count talk that it left out as
    part of the line after it or before it. The first or last words of that line then have a time on the other
    side of the talk, in the middle of a sentence."""
    words = line.words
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


def _at(time: float, words: list[SpokenWord]) -> list[SpokenWord]:
    return [(text, time, time) for text, _, _ in words]


def _of(words: list[SpokenWord], start: float, end: float) -> Line:
    return Line(start, end, "".join(word[0] for word in words), words)


def _said(words: list[SpokenWord]) -> list[str]:
    return words_in("".join(word[0] for word in words))


def _is_end(words: list[str], of: list[str]) -> bool:
    return bool(of) and words[-len(of) :] == of

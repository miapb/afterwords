"""What a service on the internet gets to hear of a track, and its words back in the time of the track.

Only the stretches with speech are sent, one after the other in one sound, with a short silence between."""
from collections import Counter
from collections.abc import Iterable, Sequence
from itertools import pairwise
from typing import NamedTuple

import numpy as np

from meetingnotes.core.lost_talk import Line
from meetingnotes.core.speech_windows import Region
from meetingnotes.core.word_times import SpokenWord

# Between two stretches, so that the last word of one and the first of the next are not heard as one.
SILENCE_S = 1.0
# A line ends with its sentence, or here when the sentence goes on.
LONGEST_LINE_S = 20.0
_SENTENCE_ENDS = (".", "?", "!", "…", "。", "？", "！")
_CLOSING = "\"'”’»)]"
# Chinese, Japanese and Thai have no spaces between words.
_WITHOUT_SPACES = (("\u0e00", "\u0e7f"), ("\u3040", "\u30ff"), ("\u3400", "\u9fff"), ("\uf900", "\ufaff"))


class Token(NamedTuple):
    """A word or a piece of one, as a service gives it. A new word starts with a space."""

    text: str
    start_s: float
    end_s: float
    language: str | None = None


class Piece(NamedTuple):
    """A stretch of the track, and where it begins in the sound that is sent."""

    at: float
    start: float
    end: float


def plan_sound(stretches: Sequence[Region], longest_s: float) -> list[list[Piece]]:
    """The pieces of each sound to send, none of them longer than longest_s."""
    sounds: list[list[Piece]] = []
    at = 0.0
    for start, end in stretches:
        while end > start:
            part = min(end, start + longest_s)
            if not sounds or at + part - start > longest_s:
                sounds.append([])
                at = 0.0
            sounds[-1].append(Piece(at, start, part))
            at += part - start + SILENCE_S
            start = part
    return sounds


def sound_of(audio: np.ndarray, pieces: Sequence[Piece], rate: int) -> np.ndarray:
    """The pieces as 16-bit samples with silence between them."""
    length = round((pieces[-1].at + pieces[-1].end - pieces[-1].start) * rate)
    out = np.zeros(length, dtype=np.int16)
    for piece in pieces:
        part = audio[round(piece.start * rate) : round(piece.end * rate)]
        first = round(piece.at * rate)
        part = part[: length - first]
        out[first : first + len(part)] = np.clip(np.rint(part * 32767.0), -32768, 32767)
    return out


def in_track(tokens: Iterable[Token], pieces: Sequence[Piece]) -> list[tuple[int, Token]]:
    """The tokens with the times of the track, each with the number of the piece it was said in. A time in
    the silence between two pieces belongs to the nearest one."""
    out = []
    for token in tokens:
        middle = (token.start_s + token.end_s) / 2
        number = min(range(len(pieces)), key=lambda n: _away(middle, pieces[n]))
        piece = pieces[number]

        def moved(seconds: float, piece: Piece = piece) -> float:
            return min(max(piece.start + seconds - piece.at, piece.start), piece.end)

        start = moved(token.start_s)
        out.append((number, token._replace(start_s=start, end_s=max(start, moved(token.end_s)))))
    return out


def _away(seconds: float, piece: Piece) -> float:
    return max(piece.at - seconds, seconds - (piece.at + piece.end - piece.start), 0.0)


def lines_of(tokens: Iterable[tuple[int, Token]]) -> list[Line]:
    """Lines as the speech model on the PC gives them: a sentence each, with the time of every word."""
    words: list[tuple[int, SpokenWord]] = []
    space = ""
    for number, token in tokens:
        if not token.text.strip():
            # The space before the next word can come by itself.
            space = token.text[:1]
            continue
        token = token._replace(text=space + token.text)
        space = ""
        if words and words[-1][0] == number and not _starts_word(words[-1][1][0], token.text):
            text, start, end = words[-1][1]
            words[-1] = (number, (text + token.text, start, max(end, token.end_s)))
        else:
            words.append((number, (token.text, token.start_s, token.end_s)))
    if not words:
        return []
    lines: list[list[SpokenWord]] = [[words[0][1]]]
    for (number, before), (next_number, word) in pairwise(words):
        too_long = word[2] - lines[-1][0][1] > LONGEST_LINE_S
        if number != next_number or too_long or _ends_sentence(before[0], word[0]):
            lines.append([])
        lines[-1].append(word)
    return [Line(said[0][1], said[-1][2], "".join(word[0] for word in said).strip(), said) for said in lines]


def _starts_word(before: str, text: str) -> bool:
    return text[:1].isspace() or before[-1:].isspace() or (_alone(before[-1:]) and _alone(text[:1]))


def _alone(char: str) -> bool:
    return any(first <= char <= last for first, last in _WITHOUT_SPACES)


def _ends_sentence(word: str, after: str) -> bool:
    # A small letter after it goes on: "f.eks. en".
    return word.rstrip().rstrip(_CLOSING).endswith(_SENTENCE_ENDS) and not after.strip()[:1].islower()


def spoken_language(tokens: Iterable[Token]) -> str | None:
    """The language that most was said in."""
    said: Counter[str] = Counter()
    for token in tokens:
        if token.language:
            said[token.language] += sum(char.isalnum() for char in token.text)
    return max(said, key=lambda code: said[code]) if said else None

"""Where the speech model got stuck. In a line, it writes a few words, or a piece of a word, again and again
until it may write no more, and what was said meanwhile is lost. Or it writes one line many times in a row,
also in a quiet stretch where nobody talks."""

import re
import zlib
from unicodedata import normalize

# Whisper's own threshold for text that is one phrase repeated in a loop.
MAX_COMPRESSION_RATIO = 2.4
# The longest piece that comes again and again, in letters.
LONGEST_PIECE = 200
# Somebody can say the same words this often, in letters. A stuck line goes on until the model may write no
# more, which is hundreds of letters.
MOST_SAID = 200
# Nobody says so many letters in a second for long, or in one word.
FASTEST_TALK = 25
LONGEST_WORD = 60
# The same line so many times in a row is hardly ever what somebody said.
STUCK_LINES = 4

_AGAIN = re.compile(rf"(.{{1,{LONGEST_PIECE}}}?)\1{{3,}}", re.DOTALL)
_SPACE = re.compile(r"\s")
# The words of a line, without its signs.
_WORDS = re.compile(r"[^\W_]+")


def words_in(text: str) -> list[str]:
    return _WORDS.findall(normalize("NFC", text).casefold())


def is_repetitive(text: str) -> bool:
    data = text.encode("utf-8")
    return bool(data) and len(data) / len(zlib.compress(data)) > MAX_COMPRESSION_RATIO


def said_before_a_loop(text: str) -> str | None:
    """The line until the words come again, or until the word in which the model got stuck. None for a line
    without such a loop. What people say again a few times is none."""
    run = max(_AGAIN.finditer(text), key=lambda found: len(found[0]), default=None)
    if run is None or not is_repetitive(run[0]):
        return None
    if _SPACE.search(run[1]):
        # The loop can begin inside a word, so the first time ends with the word in which it comes again.
        end = _SPACE.search(text, run.start() + len(run[1]))
        return text[: end.start()] if end else None
    spaces = [space.start() for space in _SPACE.finditer(text, 0, run.start() + 1)]
    return text[: spaces[-1]] if spaces else ""


def can_be_said(text: str, seconds: float) -> bool:
    fast = len(text) > max(MOST_SAID, seconds * FASTEST_TALK)
    return not fast and max(map(len, text.split()), default=0) <= LONGEST_WORD

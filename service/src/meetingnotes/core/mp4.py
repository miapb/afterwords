"""The index of an MP4 file (M4A is one too): is the file whole, and how much sound does it hold.

The file is boxes in boxes, each with its size and a name of four letters (ISO 14496-12). Nothing is
decoded here. The files come from anywhere, so no size in them is believed before it is checked.
"""

import struct
from collections import Counter
from collections.abc import Iterator
from typing import BinaryIO

_Span = tuple[int, int]  # where a box's content starts and ends

_NOT_AUDIO = "The file could not be read as audio."
_NOT_COMPLETE = "The file is not complete. Copy it to this PC again."
_TOO_MANY = "The file has too many parts to read. Convert it to MP3 or WAV first."
# What a file has beside each other at its top. Anything else past the last box is a tag that some
# program added, not a part that is missing.
_TOP = {b"moov", b"mdat", b"moof", b"mfra", b"sidx", b"styp", b"free", b"skip", b"wide", b"uuid", b"meta"}
_NO_NAME = bytes(4)
# What a decoder doesn't look inside for the index: the sound itself, and what is only skipped.
_NO_INDEX = {b"mdat", b"free", b"skip", b"wide", b"uuid"}
# The table of an 8-hour recording with a different length for every piece takes 11 MB.
_MAX_TABLE = 32 * 1024 * 1024
# In the whole file. An 8-hour recording with two boxes for every single coded piece has 2.7 million.
_MAX_BOXES = 5_000_000
# All that a decoder looks inside, together. That recording has about 280 MB of it with a picture too.
_MAX_INDEX = 384 * 1024 * 1024


class Mp4Error(ValueError):
    """The file cannot be used; the message is a plain sentence."""


class _File:
    """The file, and how many boxes may still be read in it, wherever they are."""

    def __init__(self, file: BinaryIO) -> None:
        self._file = file
        self._boxes_left = _MAX_BOXES

    def read(self, at: int, size: int) -> bytes:
        self._file.seek(at)
        return self._file.read(size)

    def count_box(self) -> None:
        self._boxes_left -= 1
        if self._boxes_left < 0:
            raise Mp4Error(_TOO_MANY)


def sound_length_s(source: BinaryIO, size: int) -> float:
    """Seconds of sound in the first sound track, without its gaps; 0 when the index does not say, as
    in a file written piece by piece. Mp4Error when the file is something else, has no sound, ends
    before its contents do, or has too many parts."""
    file = _File(source)
    try:
        index, in_pieces, blank = _top(file, size)
        # A copy that stopped can have its full size already, with nothing in the rest.
        if blank and (index is None or in_pieces):
            raise Mp4Error(_NOT_COMPLETE)
        if index is None:
            raise Mp4Error(_NOT_AUDIO)
        return _first_sound_s(file, index)
    except struct.error:
        raise Mp4Error(_NOT_AUDIO) from None


def _top(file: _File, size: int) -> tuple[_Span | None, bool, bool]:
    """(the index, is the sound in pieces with an index each, is there a blank part)"""
    if _read(file, 4, ">4s")[0] != b"ftyp":
        raise Mp4Error(_NOT_AUDIO)
    index, in_pieces, start, index_size = None, False, 0, 0
    while size - start >= 8:
        name, content, end = _box(file, start, size)
        if name == _NO_NAME and size - end < 8:
            return index, in_pieces, True
        if end > size and (name in _TOP or index is None):
            raise Mp4Error(_NOT_COMPLETE)
        if name not in _NO_INDEX:
            index_size += min(end, size) - start
        if index_size > _MAX_INDEX:
            raise Mp4Error(_TOO_MANY)
        if name == b"moov":
            index = (content, end)
        in_pieces = in_pieces or name == b"moof"
        start = end
    return index, in_pieces, False


def _first_sound_s(file: _File, index: _Span) -> float:
    for name, track in _boxes(file, index):
        if name != b"trak":
            continue
        media = _find(file, track, b"mdia")
        handler = media and _find(file, media, b"hdlr")
        if not handler or _read(file, handler[0] + 8, ">4s")[0] != b"soun":
            continue
        header = _find(file, media, b"mdhd")
        pieces = _find(file, media, b"minf", b"stbl", b"stts")
        if not header or not pieces:
            return 0.0
        scale, length = _scale_and_length(file, header)
        sound = _without_gaps(file, pieces)
        if not scale or not sound:
            return 0.0
        seconds = sound / scale
        movie = _find(file, index, b"mvhd")
        edits = _find(file, track, b"edts", b"elst")
        if movie and edits and (shown := _shown(file, edits)):
            # A trimmed recording holds more than a player plays. Its gaps may all be in what is played.
            movie_scale, _ = _scale_and_length(file, movie)
            gaps = max(0.0, length / scale - seconds)
            seconds = min(seconds, max(0.0, shown / movie_scale - gaps)) if movie_scale else 0.0
        return seconds
    raise Mp4Error("The file holds no audio.")


def _without_gaps(file: _File, table: _Span) -> int:
    """The length of the coded pieces together, in the track's units. The table says when each piece is
    followed by the next, so a recorder that left out a pause has one very long piece there."""
    counts: Counter[int] = Counter()
    for count, length in _rows(file, table, ">II"):
        counts[length] += count
    if not counts:
        return 0
    usual = counts.most_common(1)[0][0]
    return sum(count * min(length, usual) for length, count in counts.items())


def _shown(file: _File, table: _Span) -> int:
    """How long a player plays the track, in the movie's units; 0 when it plays all of it."""
    long = _read(file, table[0], ">B")[0] == 1
    lengths = [length for length, start, _ in _rows(file, table, ">QqI" if long else ">IiI") if start != -1]
    return sum(lengths) if all(lengths) else 0


def _rows(file: _File, table: _Span, layout: str) -> Iterator[tuple]:
    start, end = table
    count = _read(file, start + 4, ">I")[0]
    size = count * struct.calcsize(layout)
    if start + 8 + size > end or size > _MAX_TABLE:
        raise Mp4Error(_NOT_AUDIO)
    return struct.iter_unpack(layout, file.read(start + 8, size))


def _scale_and_length(file: _File, header: _Span) -> tuple[int, int]:
    """(units a second, length in units) of a movie header or a media header."""
    start = header[0]
    if _read(file, start, ">B")[0] == 1:
        return _read(file, start + 20, ">IQ")
    return _read(file, start + 12, ">II")


def _find(file: _File, inside: _Span, *names: bytes) -> _Span | None:
    """The first box of this name, in the first of the one before, and so on."""
    for name in names:
        found = next((span for box, span in _boxes(file, inside) if box == name), None)
        if found is None:
            return None
        inside = found
    return inside


def _boxes(file: _File, inside: _Span) -> Iterator[tuple[bytes, _Span]]:
    start, limit = inside
    while limit - start >= 8:
        name, content, end = _box(file, start, limit)
        if end > limit:
            raise Mp4Error(_NOT_AUDIO)
        yield name, (content, end)
        start = end


def _box(file: _File, start: int, limit: int) -> tuple[bytes, int, int]:
    """(name, where its content starts, where it says it ends)"""
    file.count_box()
    size, name = _read(file, start, ">I4s")
    content = start + 8
    if size == 1:
        size, content = _read(file, content, ">Q")[0], start + 16
    elif size == 0:
        size = limit - start
    if start + size < content:
        raise Mp4Error(_NOT_AUDIO)
    return name, content, start + size


def _read(file: _File, at: int, layout: str) -> tuple:
    return struct.unpack(layout, file.read(at, struct.calcsize(layout)))

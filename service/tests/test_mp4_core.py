import io
import struct
import time
from pathlib import Path

import pytest

from meetingnotes.core import mp4
from meetingnotes.core.mp4 import Mp4Error, sound_length_s

MEDIA = Path(__file__).parent / "media"
FTYP = b"\0\0\0\x10ftypM4A \0\0\0\0"
PIECE = 1024  # units of sound in one coded piece of AAC


def box(name, *content):
    data = b"".join(content)
    return struct.pack(">I4s", len(data) + 8, name) + data


def movie(*tracks, scale=1000):
    return box(b"moov", box(b"mvhd", struct.pack(">IIIII", 0, 0, 0, scale, 0)), *tracks)


def track(pieces=(), *, kind=b"soun", scale=PIECE, plays=None, long=False):
    """A track of (count, length) pieces, of one second each unless told otherwise. `plays` holds
    (length in thousandths, where it starts in the track, -1 for nothing) for a trimmed one."""
    length = sum(count * each for count, each in pieces)
    if long:
        header = struct.pack(">IQQIQ", 1 << 24, 0, 0, scale, length)
        edits = [struct.pack(">QqI", shown, start, 1 << 16) for shown, start in plays or ()]
    else:
        header = struct.pack(">IIIII", 0, 0, 0, scale, length)
        edits = [struct.pack(">IiI", shown, start, 1 << 16) for shown, start in plays or ()]
    table = struct.pack(">II", 0, len(pieces)) + b"".join(struct.pack(">II", *piece) for piece in pieces)
    media = box(
        b"mdia",
        box(b"mdhd", header),
        box(b"hdlr", bytes(8), kind, bytes(12)),
        box(b"minf", box(b"stbl", box(b"stts", table))),
    )
    if not edits:
        return box(b"trak", media)
    return box(
        b"trak", box(b"edts", box(b"elst", bytes([long, 0, 0, 0, 0, 0, 0, len(edits)]), *edits)), media
    )


def length(data):
    return sound_length_s(io.BytesIO(data), len(data))


@pytest.mark.parametrize("name, seconds", [("tone.m4a", 2), ("tone.mp4", 2), ("lossless.m4a", 0.2)])
def test_reads_the_length_of_real_files(name, seconds):
    assert length((MEDIA / name).read_bytes()) == pytest.approx(seconds, abs=0.07)


@pytest.mark.parametrize("long", [False, True])
def test_takes_the_sound_track_and_not_the_picture(long):
    picture = track([(99, PIECE)], kind=b"vide", long=long)
    assert length(FTYP + movie(picture, track([(60, PIECE)], long=long))) == 60


def test_a_pause_that_a_recorder_left_out_is_no_sound():
    # 20 s, a piece followed by 30 s of nothing, 19 s, and a last piece that is half as long.
    pieces = [(20, PIECE), (1, 31 * PIECE), (19, PIECE), (1, PIECE // 2)]
    assert length(FTYP + movie(track(pieces))) == 40.5


@pytest.mark.parametrize("long", [False, True])
def test_a_trimmed_recording_holds_what_is_played_of_it(long):
    trimmed = track([(3600, PIECE)], plays=[(600_000, 5 * PIECE)], long=long)
    assert length(FTYP + movie(trimmed)) == 600


def test_a_late_start_is_not_counted_as_sound():
    late = track([(60, PIECE)], plays=[(20_000, -1), (30_000, 0)])
    assert length(FTYP + movie(late)) == 30


def test_a_trimmed_recording_with_a_pause_is_not_said_to_hold_too_much():
    # All 20 s of the pause can be inside the 30 s that are played.
    assert length(FTYP + movie(track([(39, PIECE), (1, 21 * PIECE)], plays=[(30_000, 0)]))) == 10


def test_an_index_without_pieces_does_not_say_the_length():
    pieces = box(b"moof", b"index of a piece") + box(b"mdat", b"sound")
    assert length(FTYP + movie(track()) + pieces) == 0


@pytest.mark.parametrize(
    "data",
    [
        FTYP + movie(track([(5, PIECE)])) + box(b"mdat", bytes(100))[:-1],
        FTYP + struct.pack(">I4sQ", 1, b"mdat", 5_000_000_000) + bytes(100),
        # The full size is there, but the copy stopped: the index at the end, or a file in pieces.
        FTYP + box(b"mdat", b"sound") + bytes(100),
        FTYP + movie(track()) + box(b"moof", b"index of a piece") + box(b"mdat", b"sound") + bytes(100),
        # The same, stopped inside the first eight bytes of a part.
        FTYP + movie(track()) + box(b"moof", b"index of a piece") + b"\0\0\x40" + bytes(100),
        FTYP + movie(track()) + box(b"moof", b"index of a piece") + b"\0\0\0\x40" + bytes(100),
        FTYP + movie(track()) + box(b"moof", b"index of a piece") + b"\0\0\0\x40" + bytes(64),
    ],
)
def test_says_when_a_copy_stopped_halfway(data):
    with pytest.raises(Mp4Error, match="not complete"):
        length(data)


@pytest.mark.parametrize("tail", [bytes(100), b"TAG" + b"a title".ljust(125, b"\0"), b"\n"])
def test_what_a_program_added_at_the_end_does_no_harm(tail):
    assert length(FTYP + box(b"mdat", b"sound") + movie(track([(5, PIECE)])) + tail) == 5


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"RIFF....WAVE",
        FTYP,
        FTYP + box(b"mdat", b"sound"),
        FTYP + b"\0\0\0\x03moov",
        # Boxes that say they are larger than the one they are in.
        FTYP + box(b"moov", struct.pack(">I4s", 5000, b"trak"), bytes(8)),
        FTYP + box(b"moov", struct.pack(">I4sQ", 1, b"trak", (1 << 64) - 1), bytes(8)),
        # A table that says it has more rows than fit.
        FTYP + movie(track([(5, PIECE)])).replace(b"stts" + bytes(7), b"stts" + bytes(4) + b"\xff" * 3),
    ],
)
def test_refuses_what_is_no_whole_index(data):
    with pytest.raises(Mp4Error, match="could not be read as audio"):
        length(data)


def test_says_when_there_is_no_sound():
    with pytest.raises(Mp4Error, match="holds no audio"):
        length(FTYP + movie(track([(5, PIECE)], kind=b"vide")))


@pytest.mark.parametrize(
    "data",
    [
        FTYP + box(b"free") * 200 + movie(track([(5, PIECE)])),
        # Few beside each other, but many together.
        FTYP + movie(*[track([(5, PIECE)], kind=b"vide")] * 40, track([(5, PIECE)])),
    ],
)
def test_gives_up_on_a_file_with_too_many_parts(monkeypatch, data):
    assert length(data) == 5
    monkeypatch.setattr(mp4, "_MAX_BOXES", 100)
    with pytest.raises(Mp4Error, match="too many parts to read. Convert it to MP3 or WAV"):
        length(data)
    assert length(FTYP + box(b"free") * 50 + movie(track([(5, PIECE)]))) == 5


def test_gives_up_on_a_file_with_too_large_an_index(monkeypatch):
    sound = movie(track([(5, PIECE)]))
    # All of it counts, also what is not read here and every index of a file in pieces.
    behind = FTYP + movie(track([(5, PIECE)]), box(b"free", bytes(1000)))
    in_pieces = FTYP + sound + box(b"moof", bytes(100)) * 10
    # What is left at the end, and what is after a part without a name.
    left = FTYP + sound + struct.pack(">I4s", 5000, b"trak") + bytes(1000)
    after = FTYP + sound + box(bytes(4), b"part") + box(b"moof", bytes(1000))
    files = (behind, in_pieces, left, after)
    assert [length(data) for data in files] == [5] * 4
    monkeypatch.setattr(mp4, "_MAX_INDEX", 1000)
    for data in files:
        with pytest.raises(Mp4Error, match="too many parts to read. Convert it to MP3 or WAV"):
            length(data)
    assert length(FTYP + box(b"mdat", bytes(5000)) + box(b"free", bytes(5000)) + sound + bytes(5000)) == 5


def test_eight_hours_in_pieces_of_a_second_are_not_too_many_parts():
    pieces = (box(b"moof", b"index of a piece") + box(b"mdat", b"sound")) * (8 * 3600)
    assert length(FTYP + movie(track()) + pieces) == 0


def test_a_file_made_to_be_slow_is_not():
    inside = b"".join(struct.pack(">I4s", 1 << 20, b"trak") for _ in range(20_000))
    started = time.perf_counter()
    with pytest.raises(Mp4Error):
        length(FTYP + box(b"moov", inside))
    assert time.perf_counter() - started < 2

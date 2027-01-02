from collections.abc import Sequence
from dataclasses import dataclass, replace

from meetingnotes.models import ME_LABEL, OTHERS_LABEL, Segment
from meetingnotes.ports import TrackTranscript

JOIN_GAP_MS = 2000
# One speaker talking without a pause would otherwise give a single line with one timestamp.
MAX_LINE_CHARS = 600

_DEFAULT_LABELS = {"mic": ME_LABEL, "system": OTHERS_LABEL}
_TRACK_ORDER = {"mic": 0, "system": 1}


def merge_tracks(tracks: list[TrackTranscript]) -> list[Segment]:
    keyed: list[tuple[int, int, int, Segment]] = []
    index = 0
    for track in tracks:
        for segment in track.segments:
            text = segment.text.strip()
            if not text:
                continue
            speaker = segment.speaker or _DEFAULT_LABELS[track.track]
            merged = replace(segment, text=text, speaker=speaker)
            keyed.append((segment.start_ms, _TRACK_ORDER[track.track], index, merged))
            index += 1
    keyed.sort(key=lambda item: item[:3])
    return [item[3] for item in keyed]


def with_track_labels(segments: list[Segment]) -> list[Segment]:
    """Lines not merged yet, such as those of a running recording, named by their track."""
    return [s if s.speaker else replace(s, speaker=_DEFAULT_LABELS[s.track]) for s in segments]


def moved(segments: list[Segment], by_ms: int) -> list[Segment]:
    if not by_ms:
        return segments
    return [replace(s, start_ms=s.start_ms + by_ms, end_ms=s.end_ms + by_ms) for s in segments]


def format_timestamp(ms: int) -> str:
    seconds = max(ms, 0) // 1000
    return f"{seconds // 3600:02d}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"


@dataclass(frozen=True)
class Turn:
    """What one person said without a longer pause."""

    speaker: str | None
    start_ms: int
    text: str
    # The segments it is made of, by their places.
    parts: range


def turns(segments: Sequence[Segment]) -> list[Turn]:
    found: list[Turn] = []
    first = end_ms = length = 0

    def turn(stop: int) -> Turn:
        start = segments[first]
        text = " ".join(s.text for s in segments[first:stop])
        return Turn(start.speaker, start.start_ms, text, range(first, stop))

    for i, segment in enumerate(segments):
        if (
            i > first
            and segment.speaker == segments[first].speaker
            and segment.start_ms - end_ms < JOIN_GAP_MS
            and length + 1 + len(segment.text) <= MAX_LINE_CHARS
        ):
            length += 1 + len(segment.text)
            end_ms = max(end_ms, segment.end_ms)
            continue
        if i > first:
            found.append(turn(i))
        first, end_ms, length = i, segment.end_ms, len(segment.text)
    if segments:
        found.append(turn(len(segments)))
    return found


def format_transcript(segments: Sequence[Segment]) -> str:
    return "\n".join(f"[{format_timestamp(t.start_ms)}] {t.speaker}: {t.text}" for t in turns(segments))

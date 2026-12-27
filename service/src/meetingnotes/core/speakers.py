"""Which speaker said each transcript segment, from the speaker turns found in the same audio."""

from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence
from dataclasses import replace
from itertools import groupby

from meetingnotes.core.loops import STUCK_LINES, words_in
from meetingnotes.core.word_times import Word, cut, words_of
from meetingnotes.models import ME_LABEL, OTHERS_LABEL, Segment
from meetingnotes.ports import SpeakerTurn

# Turns this short are mostly crosstalk or a cough; they decide a segment only when nothing longer overlaps.
MIN_TURN_MS = 300
# A segment that no turn overlaps takes the nearest turn within this distance, else no speaker.
MAX_GAP_MS = 1000
SPEAKER_PREFIX = "Speaker "
# A line is cut where another voice says at least this much. With less, the turns, which are not exact to
# the word, would cut good lines.
MIN_CUT_WORDS = 3
MIN_CUT_MS = 500
# The model leaves fragments of a voice as speakers of their own: a found speaker who said less
# than MIN_SPEAKER_MS in total, and less than MINOR_SHARE of what the longest one said, is not told apart.
MIN_SPEAKER_MS = 30_000
MINOR_SHARE = 0.1
# The microphone also picks up a call played on loudspeakers. A voice heard there this much of its time
# while the call had speech is the call, not someone in the room.
ECHO_SHARE = 0.7


def assign_speakers(
    segments: Sequence[Segment | Word],
    turns: Sequence[SpeakerTurn],
    *,
    min_turn_ms: int = MIN_TURN_MS,
    max_gap_ms: int = MAX_GAP_MS,
) -> list[str | None]:
    """The turn label for each segment: the speaker with the most overlap in total.

    A segment that spans two speakers goes to the one who spoke most of it: see cut_at_voices.
    """
    usable = [t for t in turns if t.end_ms > t.start_ms]
    long_turns = [t for t in usable if t.end_ms - t.start_ms >= min_turn_ms]
    return [_speaker_for(s, long_turns, usable, max_gap_ms) for s in segments]


def cut_at_voices(segments: Sequence[Segment], turns: Sequence[SpeakerTurn]) -> list[Segment]:
    """The segments, with those in which the voice changes cut there. The pieces keep the id of their
    segment. One without word times stays whole."""
    pieces: list[Segment] = []
    for segment in segments:
        near = [
            t
            for t in turns
            if t.start_ms < segment.end_ms + MAX_GAP_MS and t.end_ms > segment.start_ms - MAX_GAP_MS
        ]
        words = words_of(segment) if len({t.label for t in near}) > 1 else []
        pieces += cut(segment, _voice_changes(segment, words, near)) if words else [segment]
    return pieces


def labelled(
    segments: Sequence[Segment], pieces: Sequence[Segment], labels: Sequence[str]
) -> list[list[Segment]]:
    """Each segment with its label, in as few pieces as the labels of its pieces from cut_at_voices need:
    one, unless two voices in it got labels of their own."""
    lines: list[list[Segment]] = []
    of_piece = zip(pieces, labels, strict=True)
    for segment, (_, own) in zip(segments, groupby(of_piece, key=lambda item: item[0].id), strict=True):
        starts: list[int] = []
        names: list[str] = []
        said = 0
        for piece, label in own:
            if not names or names[-1] != label:
                starts.append(said)
                names.append(label)
            said += len(words_of(piece))
        parts = cut(segment, starts[1:]) if len(names) > 1 else [segment]
        lines.append([replace(part, speaker=name) for part, name in zip(parts, names, strict=True)])
    return lines


def _voice_changes(segment: Segment, words: list[Word], turns: list[SpeakerTurn]) -> list[int]:
    """The words from which on somebody else talks."""
    main, *heard = assign_speakers([segment, *words], turns)
    own = [t for t in turns if t.label == main]
    for i, word in enumerate(words):
        # The line's own voice goes on, so the other one only talks at the same time: "yes", "mm".
        meanwhile = sum(max(0, min(word.end_ms, t.end_ms) - max(word.start_ms, t.start_ms)) for t in own)
        if heard[i] is None or 2 * meanwhile > word.end_ms - word.start_ms:
            heard[i] = main
    voices: list[str | None] = []
    for voice, run in groupby(range(len(words)), key=heard.__getitem__):
        said = list(run)
        long = words[said[-1]].end_ms - words[said[0]].start_ms >= MIN_CUT_MS
        voices += [voice if long and len(said) >= MIN_CUT_WORDS else main] * len(said)
    return [i for i in range(1, len(voices)) if voices[i] != voices[i - 1]]


def _speaker_for(
    segment: Segment | Word, long_turns: list[SpeakerTurn], turns: list[SpeakerTurn], max_gap_ms: int
) -> str | None:
    for candidates in (long_turns, turns):
        label = _largest_overlap(segment, candidates)
        if label is not None:
            return label
    return _nearest(segment, turns, max_gap_ms)


def _largest_overlap(segment: Segment | Word, turns: list[SpeakerTurn]) -> str | None:
    total: dict[str, int] = defaultdict(int)
    first: dict[str, int] = {}
    for turn in turns:
        overlap = min(segment.end_ms, turn.end_ms) - max(segment.start_ms, turn.start_ms)
        if overlap > 0:
            total[turn.label] += overlap
            first[turn.label] = min(first.get(turn.label, turn.start_ms), turn.start_ms)
    if not total:
        return None
    # Equal overlap: the speaker who started first.
    return max(total, key=lambda label: (total[label], -first[label]))


def _nearest(segment: Segment | Word, turns: list[SpeakerTurn], max_gap_ms: int) -> str | None:
    best: tuple[int, int, str] | None = None
    for turn in turns:
        gap = max(turn.start_ms - segment.end_ms, segment.start_ms - turn.end_ms, 0)
        if gap <= max_gap_ms and (best is None or (gap, turn.start_ms) < best[:2]):
            best = (gap, turn.start_ms, turn.label)
    return best[2] if best else None


def drop_minor_speakers(found: Sequence[str | None], weights: Sequence[int]) -> list[str | None]:
    """The found speakers, with None for those too brief beside the others to trust."""
    total: dict[str, int] = defaultdict(int)
    for label, weight in zip(found, weights, strict=True):
        if label is not None:
            total[label] += weight
    floor = min(MIN_SPEAKER_MS, max(total.values(), default=0) * MINOR_SHARE)
    return [label if label is not None and total[label] >= floor else None for label in found]


def drop_made_up_speakers(
    segments: Sequence[Segment], found: Sequence[str | None]
) -> list[str | None]:
    """The found speakers, with None for a voice that says nothing but one line over and over.

    The speech model writes such rows in a quiet stretch where nobody talks, and what little sound is there
    can get a voice of its own. Somebody who only says yes now and then has pauses between."""
    made_up = {i for row in rows_of_one_line(segments) for i in row}
    people = {label for i, label in enumerate(found) if i not in made_up}
    return [label if label in people else None for label in found]


def rows_of_one_line(segments: Sequence[Segment]) -> list[list[int]]:
    """Where one line comes STUCK_LINES times or more, right after each other: the places of those lines."""
    rows: list[list[int]] = []
    for i, segment in enumerate(segments):
        last = segments[i - 1] if i else None
        near = last is not None and segment.start_ms - last.end_ms <= MAX_GAP_MS
        if last is not None and near and words_in(segment.text) == words_in(last.text):
            rows[-1].append(i)
        else:
            rows.append([i])
    return [row for row in rows if len(row) >= STUCK_LINES]


def fill_gaps(found: Sequence[str | None]) -> list[str | None]:
    """Each segment without a speaker takes the one before it, or the one after at the start.

    A line the model could not place is most often the same voice going on, and a leftover
    "others" beside the speakers that were found reads as an extra person.
    """
    filled = list(found)
    last: str | None = None
    for i, label in enumerate(filled):
        if label is None:
            filled[i] = last
        else:
            last = label
    first = next((label for label in filled if label is not None), None)
    return [label if label is not None else first for label in filled]


def final_labels(
    previous: Sequence[str | None],
    found: Sequence[str | None],
    weights: Sequence[int],
    reserved: Collection[str] = (),
) -> list[str | None]:
    """Stored labels for newly found speakers, per segment.

    A found speaker who said most of what an earlier "Speaker N" said keeps that label, so a rename
    stays with the same voice when a meeting is labelled again. Each earlier label goes to one found
    speaker at most. The others get "Speaker N" numbers no earlier label used, in order of first
    appearance, so no one inherits another person's name. reserved holds more labels not to give out:
    those a summary still speaks of.
    """
    if not len(previous) == len(found) == len(weights):
        raise ValueError("previous, found and weights must have the same length")
    shared: dict[tuple[str, str], int] = defaultdict(int)
    for old, new, weight in zip(previous, found, weights, strict=True):
        if new is not None and old is not None and old not in (ME_LABEL, OTHERS_LABEL):
            shared[(new, old)] += max(weight, 1)

    mapping: dict[str, str] = {}
    used: set[str] = set()
    for (new, old), _ in sorted(shared.items(), key=lambda item: (-item[1], item[0])):
        if new not in mapping and old not in used:
            mapping[new] = old
            used.add(old)

    taken = {label for label in previous if label is not None} | used | set(reserved)
    number = 0
    for new in found:
        if new is None or new in mapping:
            continue
        number += 1
        while f"{SPEAKER_PREFIX}{number}" in taken:
            number += 1
        mapping[new] = f"{SPEAKER_PREFIX}{number}"
        taken.add(mapping[new])
    return [mapping[new] if new is not None else None for new in found]


def echoed_voices(
    segments: Sequence[Segment], found: Sequence[str | None], call: Sequence[Segment]
) -> set[str]:
    """The voices on the microphone that are the call coming out of the loudspeakers."""
    spoken = _joined([(s.start_ms, s.end_ms) for s in call])
    total: dict[str, int] = defaultdict(int)
    during: dict[str, int] = defaultdict(int)
    for segment, label in zip(segments, found, strict=True):
        if label is None:
            continue
        total[label] += segment.end_ms - segment.start_ms
        during[label] += _during(segment, spoken)
    return {label for label, ms in total.items() if ms > 0 and during[label] >= ms * ECHO_SHARE}


def without_echo(mic: Sequence[Segment], call: Sequence[Segment]) -> list[Segment]:
    """The microphone's lines, those of the person that can be the call instead, coming out of the
    loudspeakers, with no speaker: they are "me" too, and say nothing about who the person is."""
    spoken = _joined([(s.start_ms, s.end_ms) for s in call])
    return [
        replace(s, speaker=None)
        if s.speaker == ME_LABEL and _during(s, spoken) >= (s.end_ms - s.start_ms) * ECHO_SHARE
        else s
        for s in mic
    ]


def _during(segment: Segment, spans: list[tuple[int, int]]) -> int:
    return sum(max(min(segment.end_ms, end) - max(segment.start_ms, start), 0) for start, end in spans)


def _joined(spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    joined: list[tuple[int, int]] = []
    for start, end in sorted(spans):
        if joined and start <= joined[-1][1]:
            joined[-1] = (joined[-1][0], max(joined[-1][1], end))
        else:
            joined.append((start, end))
    return joined


def own_voice(
    previous: Sequence[str | None],
    found: Sequence[str | None],
    weights: Sequence[int],
    loudness: Mapping[str, float],
) -> str | None:
    """Which voice on the microphone is the person who recorded.

    When the microphone was told apart before, the one with most of the lines that were theirs, so a
    correction made by hand stays: none when no line was theirs. Otherwise the loudest: the microphone is
    on their PC.
    """
    voices = sorted({label for label in found if label is not None})
    if not voices:
        return None
    if any(label not in (None, ME_LABEL) for label in previous):
        mine: dict[str, int] = defaultdict(int)
        for old, new, weight in zip(previous, found, weights, strict=True):
            if old == ME_LABEL and new is not None:
                mine[new] += max(weight, 1)
        return max(voices, key=lambda label: mine[label]) if mine else None
    return max(voices, key=lambda label: loudness.get(label, 0.0))

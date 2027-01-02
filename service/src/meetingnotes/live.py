"""The transcript of a recording while it runs, one short stretch at a time between the worker's jobs.

It only reads what the recorder has written, so nothing here can hold up or damage a recording. What is
done is kept, and the transcribe step goes on from there. A PC that cannot keep up stops trying, and the
rest is transcribed after the recording.

A finished stretch is up to half a minute old. The newest words are what was said after it: written again
every couple of seconds while somebody speaks, shown on the screen, and never part of the transcript.
"""
import logging
import math
import struct
import time
from collections.abc import Callable, Sequence
from pathlib import Path

import numpy as np

from meetingnotes import online_speech, store
from meetingnotes.core.language import normalize_language
from meetingnotes.core.merge import moved
from meetingnotes.core.speech_level import gain_for, loud_level
from meetingnotes.core.word_times import without_words_heard_twice
from meetingnotes.models import Meeting, Segment, Track
from meetingnotes.pipeline import TRACK_FILES, PipelineContext, track_paths
from meetingnotes.ports import LivePiece, LiveTranscriber, LoadsAhead
from meetingnotes.recorder.core import LATE_S, SIGNAL_PEAK, TARGET_RATE
from meetingnotes.transcribe import take_call_out

log = logging.getLogger(__name__)

SAMPLE_BYTES = 2
# The most audio looked at in one go, so catching up stays in short stretches.
READ_S = 120.0
# Detecting the language waits for this much speech, or for READ_S of audio with less in it.
DETECT_SPEECH_S = 15.0
# The language is heard again each time the recording is twice as long as at the last time, until it was heard
# in this much of it. After that it is only heard once more for the finished transcript.
LANGUAGE_SURE_S = 300.0
# It is heard in this many pieces of a recording, of this length and from all of it.
LANGUAGE_PIECES = 3
LANGUAGE_PIECE_S = 60.0
# Silence is passed over in steps of this, to not write to the database at every look.
SKIP_S = 10.0
# Late sound can still take the place of a silence of this length. Shorter ones are pauses between words. A
# line that begins this much after one, or less, is the first after it.
GAP_S = 0.5
# Behind by this much, and no closer for GIVE_UP_AFTER_S: this PC cannot keep up.
MAX_LAG_S = 180.0
GIVE_UP_AFTER_S = 120.0
MAX_FAILURES = 3
# How often to look for new words, and how often they are written while somebody speaks. The model is at
# work on them for a third of the time at most.
LOOK_S = 1.0
NEWEST_EVERY_S = 2.0
NEWEST_REST = 3.0
# After SLOW_PASSES in a row that took longer than this, the newest words would come late and cost too
# much. They wait, twice as long each time: a PC can also be busy for only a moment.
SLOW_PASS_S = 2.0
SLOW_PASSES = 2
PAUSE_S = 60.0
# The microphone's last seconds before the ones that are written. They tell how the call reaches it.
LEAD_S = 10.0
# Taking the call out of the microphone rests this many times as long as it took, while that is no more
# than NEWEST_EVERY_S, and NEWEST_REST after that.
CLEAN_REST = 8.0
# The microphone hears the PC's sound a little after it was played.
ECHO_S = 1.0


class NewestPace:
    """When the newest words are due again, by how long the speech model takes on this PC."""

    def __init__(self) -> None:
        self.due_at = 0.0
        # False when this PC is too slow for them, for now.
        self.keeps_up = True
        # True once this PC has shown that it is fast enough for them.
        self.quick = False
        self._looked_at = 0.0
        self._spent_s = 0.0
        self._first = True
        self._slow = 0
        self._paused = False
        self._pauses = 0

    def look(self, now: float) -> bool:
        """Whether they are due. Then the next look is LOOK_S away, or further once passed() is told."""
        if now < self.due_at:
            return False
        self._looked_at, self._spent_s, self._paused = now, 0.0, False
        self.due_at = now + LOOK_S
        return True

    def cleaned(self, took_s: float) -> None:
        """The microphone was read, and the call taken out of it, in took_s."""
        self._spent_s += took_s
        rest = max(NEWEST_REST * took_s, min(CLEAN_REST * took_s, NEWEST_EVERY_S))
        self.due_at = max(self.due_at, self._looked_at + rest)

    def look_again(self) -> None:
        """A stretch was finished, and the newest words are after it. A pause goes on."""
        if self.keeps_up:
            self.due_at = self._looked_at

    def passed(self, took_s: float) -> None:
        """The model wrote newest words, in took_s."""
        if self._first:
            # It loaded the model too, which says nothing about the next one.
            self._first, self.due_at = False, self._looked_at + took_s
            return
        self._spent_s += took_s
        self.due_at = self._looked_at + max(NEWEST_EVERY_S, NEWEST_REST * self._spent_s)
        self.quick = took_s <= SLOW_PASS_S
        if self.quick:
            self.keeps_up, self._slow, self._pauses = True, 0, 0
            return
        self._slow += 1
        if self._slow >= SLOW_PASSES:
            self.keeps_up = False
            # Both tracks in one look are one pause.
            self._pauses += not self._paused
            self._paused = True
            self.due_at = self._looked_at + self._spent_s + PAUSE_S * 2 ** (self._pauses - 1)


class LiveTranscript:
    """Drives one worker's live work. step() does at most one stretch, so a waiting job is not held up."""

    def __init__(self, ctx: PipelineContext, clock: Callable[[], float] = time.monotonic) -> None:
        self.ctx = ctx
        self._clock = clock
        # A deleted meeting's id goes to the next one, so the id alone does not tell two recordings apart.
        self._recording: tuple[int, str | None] | None = None
        self._failures = 0
        self._least_lag: tuple[float, float] | None = None
        self._heard_s = 0.0
        # How much of the recording its language was heard in, and from where on.
        self._language_s = self._language_from = 0.0
        # The loudest each track has been: how quiet a track is does not show in a piece of it.
        self._levels: dict[Track, float] = {}
        # How late the microphone last heard the call.
        self._delay: int | None = None
        self._pace = NewestPace()
        # Where the speech behind the newest words ended.
        self._heard: dict[Track, float] = {}
        # How far a track is written while its lines cannot go into the transcript yet.
        self._drafted: dict[Track, float] = {}
        self._following = False

    def rest_s(self) -> float:
        """How long the worker can wait before the next step. Infinite when no newest words are due."""
        return max(0.0, self._pace.due_at - self._clock()) if self._following else math.inf

    def step(self) -> bool:
        """True when a stretch was transcribed, so there may be more to do at once."""
        self._following = False
        transcriber = self.ctx.transcriber
        # A service gets the sound after the meeting, and writes all of it.
        if online_speech.chosen(self.ctx.settings):
            return False
        if not self.ctx.settings.live_transcript or not isinstance(transcriber, LiveTranscriber):
            return False
        meeting = next(iter(store.meetings_recording(self.ctx.conn)), None)
        # A model is never downloaded during a meeting.
        if meeting is None or not transcriber.model_presence().present:
            return False
        new = (meeting.id, meeting.created_at) != self._recording
        if new:
            self._start(meeting)
        done = store.live_transcript(self.ctx.conn, meeting.id)
        if done is not None and done.state == "off":
            return False
        self._following = True
        try:
            if new and isinstance(transcriber, LoadsAhead):
                # Before the first words are there, so that they need not wait for it.
                store.set_live_busy(self.ctx.conn, meeting.id, True)
                transcriber.load()
                store.set_live_busy(self.ctx.conn, meeting.id, False)
            return self._step(transcriber, meeting)
        except Exception as exc:
            self._failures += 1
            self._following = False
            log.warning("meeting %d live transcript failed: %s", meeting.id, type(exc).__name__)
            if self._failures >= MAX_FAILURES:
                self._give_up(meeting.id, "it kept failing")
            else:
                store.set_live_busy(self.ctx.conn, meeting.id, False)
            return False

    def _start(self, meeting: Meeting) -> None:
        self._recording = (meeting.id, meeting.created_at)
        self._failures = 0
        self._least_lag = None
        self._heard_s = 0.0
        self._language_s = self._language_from = 0.0
        self._levels = {}
        self._delay = None
        self._pace = NewestPace()
        self._heard = {}
        self._drafted = {}
        done = store.live_transcript(self.ctx.conn, meeting.id)
        if done is not None and done.busy:
            # It would end the worker again. The recording is written after Stop.
            self._give_up(meeting.id, "the speech model ended the worker")

    def _step(self, transcriber: LiveTranscriber, meeting: Meeting) -> bool:
        conn = self.ctx.conn
        position = self._position(meeting)
        paths = track_paths(meeting.audio_dir)
        recorded = {track: recorded_s(paths[track]) for track in TRACK_FILES if track in paths}
        if self._too_slow(max((recorded[t] - position[t] for t in recorded), default=0.0)):
            self._give_up(meeting.id, "this PC does not keep up")
            return False
        language = meeting.language
        if not language:
            self._find_language(transcriber, meeting, paths, position)
            language = store.get_meeting(conn, meeting.id).language
            position = self._position(meeting)
        elif self._pace.quick and self._language_due(max(recorded.values(), default=0.0)):
            language = self._hear_language_again(transcriber, meeting, paths, language)
            position = self._position(meeting)
        words = store.get_words(conn)
        newest = self._pace.look(self._clock())
        began = self._clock()
        gaps, audio = {}, {}
        for track in recorded:
            # The gaps first, as the recorder writes on: one that is filled by now does no harm.
            gaps[track] = open_gaps(paths[track])
            audio[track] = self._read(paths, track, position[track])
        if newest:
            self._pace.cleaned(self._clock() - began)
        gains = {track: self._gain(track, audio[track]) for track in recorded}
        # A quiet microphone, or nobody has spoken into it yet: raising what it hears of the others would
        # write their words as the person's own.
        unsure = {track: gains[track] > 1.0 and recorded[track] < READ_S for track in recorded}
        # Without the language, or on such a track, the lines are only for the screen.
        drafts = {track: unsure[track] or not language for track in recorded}
        # Lines for the transcript go first, then the track that is furthest behind.
        for track in sorted(recorded, key=lambda t: (drafts[t], position[t] - recorded[t])):
            gain, draft = gains[track], drafts[track]
            start = max(position[track], self._drafted.get(track, 0.0)) if draft else position[track]
            sound = audio[track][round((start - position[track]) * TARGET_RATE) :]
            if unsure[track] and track == "mic" and "system" in paths and _has_sound(paths["system"], start):
                gain = 1.0
            began = self._clock()
            piece = transcriber.transcribe_next(
                sound,
                track,
                language=language or None,
                hotwords=words,
                gain=gain,
                heard=self._heard.get(track, 0.0) - start if newest else None,
                on_model=lambda: store.set_live_busy(conn, meeting.id, True),
            )
            if piece.newest is not None:
                self._failures = 0
                self._pace.passed(self._clock() - began)
                self._heard[track] = start + piece.heard
            elif piece.transcribed:
                self._pace.look_again()
            self._save(meeting, track, start, piece, gaps[track], draft=draft)
            if piece.transcribed:
                self._failures = 0
                return True
        return False

    def _save(
        self,
        meeting: Meeting,
        track: Track,
        start_s: float,
        piece: LivePiece,
        gaps: list[tuple[float, float]],
        *,
        draft: bool,
    ) -> None:
        conn = self.ctx.conn
        start_ms = round(start_s * 1000)
        written = moved(piece.segments, start_ms)
        if written and not draft:
            written = self._after_last(meeting, track, written)
        done_s = before_gap(gaps, start_s, piece, written)
        passed_on = piece.transcribed or done_s - start_s >= SKIP_S
        newest, from_s = piece.newest, piece.newest_from
        if draft and passed_on:
            self._drafted[track] = done_s
        if not passed_on and newest is None:
            return
        with store.transaction(conn):
            store.set_live_busy(conn, meeting.id, False)
            if draft and piece.transcribed:
                newest, from_s = piece.segments + (newest or []), 0.0
            elif not draft and passed_on:
                end_ms = start_ms + round(piece.seconds * 1000)
                store.add_live_segments(conn, meeting.id, track, written, round(done_s * 1000), end_ms)
            if newest is not None:
                # Without a pass over them, the words after a finished stretch stay as they were.
                until_s = piece.seconds if piece.newest is None else piece.heard
                span_ms = start_ms + round(from_s * 1000), start_ms + round(until_s * 1000)
                lines = self._after_last(meeting, track, moved(newest, start_ms))
                store.set_live_newest(conn, meeting.id, track, lines, span_ms, keeps_up=self._pace.keeps_up)

    def _after_last(self, meeting: Meeting, track: Track, lines: list[Segment]) -> list[Segment]:
        return without_words_heard_twice(lines, store.last_line(self.ctx.conn, meeting.id, track))

    def _position(self, meeting: Meeting) -> dict[Track, float]:
        """How far each track is transcribed."""
        done = store.live_transcript(self.ctx.conn, meeting.id)
        return {
            "mic": done.mic_ms / 1000 if done else 0.0,
            "system": done.system_ms / 1000 if done else 0.0,
        }

    def _read(self, paths: dict[Track, Path], track: Track, start_s: float) -> np.ndarray:
        audio, self._delay = read_own(paths, track, start_s, self._delay)
        return audio

    def _find_language(
        self,
        transcriber: LiveTranscriber,
        meeting: Meeting,
        paths: dict[Track, Path],
        position: dict[Track, float],
    ) -> None:
        conn = self.ctx.conn
        heard_s = sum(recorded_s(path) for path in paths.values())
        if heard_s - self._heard_s < SKIP_S:
            return
        self._heard_s = heard_s
        tracks = {track: self._read(paths, track, position[track]) for track in paths}
        full = any(len(audio) >= READ_S * TARGET_RATE for audio in tracks.values())
        heard = [(audio, self._gain(track, audio) if full else 1.0) for track, audio in tracks.items()]
        store.set_live_busy(conn, meeting.id, True)
        known = store.known_languages(conn, meeting.id)
        speech_s = 0.0 if full else DETECT_SPEECH_S
        language = transcriber.live_language(heard, speech_s, known, slow_pass_s=SLOW_PASS_S)
        store.set_live_busy(conn, meeting.id, False)
        if language is not None:
            store.update_meeting(conn, meeting.id, language=normalize_language(language))
            self._language_s = max(len(audio) for audio in tracks.values()) / TARGET_RATE
            self._language_from = min(position[track] for track in paths)
            log.info("meeting %d live transcript: language found", meeting.id)
        elif full:
            # A long silence at the start: go on after it, but keep what a word may have begun in.
            for track, audio in tracks.items():
                end_s = position[track] + max(0.0, len(audio) / TARGET_RATE - SKIP_S)
                store.add_live_segments(conn, meeting.id, track, [], round(end_s * 1000))

    def _language_due(self, recorded: float) -> bool:
        return self._language_s < LANGUAGE_SURE_S and recorded - self._language_from >= 2 * self._language_s

    def _hear_language_again(
        self, transcriber: LiveTranscriber, meeting: Meeting, paths: dict[Track, Path], language: str
    ) -> str:
        conn = self.ctx.conn
        self._language_s = max(recorded_s(path) for path in paths.values()) - self._language_from
        store.set_live_busy(conn, meeting.id, True)
        known = store.known_languages(conn, meeting.id)
        heard = heard_language(transcriber, paths, known, language, self._language_from, SLOW_PASS_S)
        store.set_live_busy(conn, meeting.id, False)
        if heard == language:
            return language
        store.write_again_in(conn, meeting.id, heard)
        self._heard, self._drafted, self._least_lag = {}, {}, None
        log.info("meeting %d live transcript: another language, written again", meeting.id)
        return heard

    def _gain(self, track: Track, audio: np.ndarray) -> float:
        self._levels[track] = max(self._levels.get(track, 0.0), loud_level(audio))
        return gain_for(self._levels[track])

    def _too_slow(self, lag_s: float) -> bool:
        if lag_s <= MAX_LAG_S:
            self._least_lag = None
            return False
        now = self._clock()
        if self._least_lag is None or lag_s < self._least_lag[0]:
            self._least_lag = (lag_s, now)
        return now - self._least_lag[1] > GIVE_UP_AFTER_S

    def _give_up(self, meeting_id: int, why: str) -> None:
        store.end_live_transcript(self.ctx.conn, meeting_id)
        log.info("meeting %d live transcript ended (%s), the rest comes later", meeting_id, why)


def heard_language(
    transcriber: LiveTranscriber,
    paths: dict[Track, Path],
    known: Sequence[str],
    current: str | None = None,
    from_s: float = 0.0,
    slow_pass_s: float | None = None,
) -> str | None:
    """The language of a recording, or of one so far, by pieces from all of it after from_s. current is what
    it is being written in, and stays unless the pieces say something else for sure."""
    levels: dict[Track, float] = {}
    pieces: list[tuple[Track, np.ndarray]] = []
    longest = max((recorded_s(path) for path in paths.values()), default=0.0) - from_s
    if longest <= LANGUAGE_PIECES * LANGUAGE_PIECE_S:
        spans = [(from_s, longest)]
    else:
        # What is said at the start may be only greetings, so it comes last.
        rest_s = longest - LANGUAGE_PIECE_S
        starts = [from_s + rest_s * i / (LANGUAGE_PIECES - 1) for i in range(LANGUAGE_PIECES)]
        spans = [(start_s, LANGUAGE_PIECE_S) for start_s in (*starts[1:], starts[0])]
    for start_s, length_s in spans:
        for track, path in paths.items():
            audio = read_track(path, start_s, length_s)
            levels[track] = max(levels.get(track, 0.0), loud_level(audio))
            pieces.append((track, audio))
    heard = [(audio, gain_for(levels[track])) for track, audio in pieces]
    language = transcriber.live_language(heard, 0.0, known, current, slow_pass_s) or current
    return normalize_language(language) if language else None


def recorded_s(path: Path) -> float:
    """Seconds of sound in a track that is still being written. Its header says 0 until it is closed."""
    try:
        size = path.stat().st_size
    except OSError:
        return 0.0
    return max(0, size - _header_bytes(path)) / SAMPLE_BYTES / TARGET_RATE


def read_track(path: Path, start_s: float, most_s: float) -> np.ndarray:
    """Up to most_s of a track that is still being written, from start_s. The file is open only
    for the read, so it never stands in the way of the recorder or of deleting the audio."""
    first = round(start_s * TARGET_RATE) * SAMPLE_BYTES
    try:
        header = _header_bytes(path)
        with open(path, "rb") as f:
            f.seek(header + first)
            data = f.read(round(most_s * TARGET_RATE) * SAMPLE_BYTES)
    except OSError:
        return np.zeros(0, dtype=np.float32)
    whole = len(data) - len(data) % SAMPLE_BYTES
    return np.frombuffer(data[:whole], dtype="<i2").astype(np.float32) / 32768.0


def open_gaps(path: Path) -> list[tuple[float, float]]:
    """Where sound can still come in a track that is being written: a device that held it back delivers it
    late, and it takes the place of the silence that the recorder put in for it. That is exactly zero."""
    start_s = max(0.0, recorded_s(path) - 2 * LATE_S)
    silent = read_track(path, start_s, 2 * LATE_S) == 0
    edges = np.flatnonzero(np.diff(silent, prepend=False, append=False)) / TARGET_RATE
    return [
        (start_s + max(first, last - LATE_S), start_s + last)
        for first, last in zip(edges[::2], edges[1::2], strict=True)
        if last - first >= GAP_S and len(silent) / TARGET_RATE - last < LATE_S
    ]


def before_gap(
    gaps: list[tuple[float, float]], start_s: float, piece: LivePiece, lines: list[Segment]
) -> float:
    """How far a track is done after a piece from start_s: up to the first gap. But lines behind a gap would
    then be written twice, so with those it is only done up to a gap that the piece ends in or right after.
    The transcribe step leaves out lines that begin after it, so all of them have to begin before the gap."""
    end_s = start_s + piece.seconds
    last_ms = max((line.start_ms for line in lines), default=0)
    for first, last in gaps:
        behind = end_s >= last + GAP_S or last_ms >= round(first * 1000)
        if start_s < first < end_s and not (piece.transcribed and behind):
            return first
    return end_s


def read_own(
    paths: dict[Track, Path], track: Track, start_s: float, delay: int | None = None
) -> tuple[np.ndarray, int | None]:
    """Up to READ_S of a track from start_s: the microphone without the call that it heard, as
    load_track gives it afterwards. Also how late the call was heard in it: delay is what that last was."""
    if track != "mic" or "system" not in paths:
        return read_track(paths[track], start_s, READ_S), delay
    lead_s = min(start_s, LEAD_S)
    mic, call = (read_track(paths[t], start_s - lead_s, lead_s + READ_S) for t in ("mic", "system"))
    if 0 < len(mic) - len(call) < TARGET_RATE:
        # The tracks are written one after the other, so the last moment of the call may be missing.
        mic = mic[: len(call)].copy()
    found = take_call_out(mic, call, delay)
    return mic[round(lead_s * TARGET_RATE) :], delay if found is None else found


def _has_sound(path: Path, start_s: float) -> bool:
    """Whether the PC played anything that the microphone may have picked up since start_s."""
    return loud_level(read_track(path, max(0.0, start_s - ECHO_S), READ_S)) >= SIGNAL_PEAK


def _header_bytes(path: Path) -> int:
    """Where the samples start: after the 'data' chunk's own header."""
    with open(path, "rb") as f:
        head = f.read(4096)
    at = 12
    while at + 8 <= len(head):
        if head[at : at + 4] == b"data":
            return at + 8
        size = struct.unpack("<I", head[at + 4 : at + 8])[0]
        at += 8 + size + (size & 1)
    return len(head)

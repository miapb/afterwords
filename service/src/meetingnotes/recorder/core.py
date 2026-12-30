"""Two-track recorder logic: timeline alignment, pause, device loss. No audio library imports.

Both tracks follow one clock-driven timeline: a track that delivers no data (loopback while nothing
plays, a device that vanished) is padded with silence up to the clock, so a sample index means the
same moment in mic.wav and system.wav.

A device can also hold its sound back for a moment, on a busy PC for example, and then deliver it all.
That sound takes the place of the silence that was put in for it.
"""
import gc
import logging
import math
import shutil
import sys
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal, Protocol

import numpy as np
import soundfile as sf

from meetingnotes.awake import keep_awake
from meetingnotes.models import Track

log = logging.getLogger(__name__)

TARGET_RATE = 16_000
# Data lags the clock by the device latency; padding only beyond this keeps late data from landing
# after silence. It also caps how far a track may run ahead of the clock (device clock drift).
SLACK_S = 0.1
# A device can deliver nothing for a moment and then all it held back. This much of the newest sound can still
# move into the silence put in for it. Longer than any device is waited for (MIC_STALL_S in pulse.py).
LATE_S = 5.0
RETRY_FIRST_S = 0.5
RETRY_MAX_S = 5.0
_PAD_CHUNK = TARGET_RATE * 10
# Level meters: a block's peak on a dB scale from this floor (0) to full scale (1).
LEVEL_FLOOR_DB = -60.0
# A meter falls from full to empty in about two thirds of a second, so speech reads as movement.
LEVEL_FALL_PER_S = 1.5
# Below this peak (-80 dBFS) a source counts as silent: a muted microphone sends zeros or near it.
SIGNAL_PEAK = 1e-4
# Silence this long means no signal. The others in a call can be quiet for a while; a muted
# microphone should show soon.
NO_SIGNAL_S: dict[Track, float] = {"mic": 5.0, "system": 15.0}
# Computer audio counts as a call once it has carried this much sound: a notification is far less.
CALL_SOUND_S = 60.0

def pc_clock() -> float:
    """Seconds that also count while the PC sleeps, as the ordinary clock does on Windows only."""
    if sys.platform == "linux":
        return time.clock_gettime(time.CLOCK_BOOTTIME)
    return time.monotonic()


# The clock counts while the PC sleeps. A gap this long between two polls is sleep, not sound, and is
# cut as a pause is: padding it would write hours of silence at once.
ASLEEP_S = 60.0

# With less free space than this, a failed write is put down to a full disk: the audio library does
# not pass on the reason.
DISK_FULL_BYTES = 1024 * 1024

State = Literal["idle", "recording", "paused", "stopped"]
SaveProblem = Literal["disk_full", "other"]


class DeviceLost(Exception):
    pass


class RecorderStateError(RuntimeError):
    pass


class AudioSource(Protocol):
    """A capture device.

    open() resolves the device (again, after a loss) and returns its sample rate. read() returns all
    frames available now without blocking, float32 shaped (frames,) or (frames, channels), possibly
    empty. Any exception from open() or read() means the device is gone; the recorder closes it and
    retries open() later.
    """

    def open(self) -> int: ...

    def read(self) -> np.ndarray: ...

    def close(self) -> None: ...


@dataclass(frozen=True)
class RecorderStatus:
    state: State
    elapsed_ms: int
    mic_active: bool
    system_active: bool
    # Why the audio is not being saved right now; None when it is.
    save_problem: SaveProblem | None = None


@dataclass(frozen=True)
class Slept:
    # The place in the recording.
    at_ms: int
    began: datetime
    slept_ms: int


@dataclass(frozen=True)
class SourceLevel:
    level: float
    # False when the source gave no sound above the floor for its NO_SIGNAL_S, or is not open.
    signal: bool


@dataclass(frozen=True)
class RecorderLevels:
    mic: SourceLevel
    system: SourceLevel


@dataclass(frozen=True)
class RecordingResult:
    mic_path: Path
    system_path: Path
    duration_ms: int


def to_mono(samples: np.ndarray) -> np.ndarray:
    data = np.asarray(samples, dtype=np.float32)
    if data.ndim == 2:
        data = data.mean(axis=1, dtype=np.float32)
    return data.reshape(-1)


def peak_level(peak: float) -> float:
    if peak <= 0.0:
        return 0.0
    return min(1.0, max(0.0, 1.0 - 20.0 * math.log10(peak) / LEVEL_FLOOR_DB))


class LowPass:
    """Takes out the tones a lower rate cannot hold. Left in, they fold back into the speech as noise, and the
    voice model then takes two people for one.

    Small blocks give the same samples as one large one. Nothing moves in time, so the last HELD_BACK samples
    of the lower rate wait for the next block, or flush().
    """

    HELD_BACK = 16

    def __init__(self, source_rate: int, target_rate: int):
        # 40 dB down from half the target rate, less than 1 dB below 3/8 of it.
        self._reach = round(self.HELD_BACK * source_rate / target_rate)
        at = np.arange(-self._reach, self._reach + 1)
        taps = np.sinc(0.87 * target_rate / source_rate * at) * np.kaiser(len(at), 8.0)
        self._taps = (taps / taps.sum()).astype(np.float32)
        self._heard = np.zeros(self._reach, dtype=np.float32)

    def process(self, block: np.ndarray) -> np.ndarray:
        heard = np.concatenate((self._heard, block))
        self._heard = heard[-2 * self._reach :]
        if len(heard) < len(self._taps):
            return np.zeros(0, dtype=np.float32)
        return np.convolve(heard, self._taps, "valid")

    def flush(self) -> np.ndarray:
        return self.process(np.zeros(self._reach, dtype=np.float32))


class LinearResampler:
    """Streaming linear interpolation; keeps its phase across blocks so block edges leave no seams.

    To a lower rate, the sound has to go through a LowPass first.
    """

    def __init__(self, source_rate: int, target_rate: int = TARGET_RATE):
        self.source_rate = source_rate
        self._step = source_rate / target_rate
        self._pos = 0.0  # next output position, in input-sample units relative to this block's start
        self._prev: float | None = None

    def process(self, block: np.ndarray) -> np.ndarray:
        n = len(block)
        if n == 0:
            return np.zeros(0, dtype=np.float32)
        if self._prev is None:
            ext, offset = block, 0
        else:
            ext, offset = np.concatenate(([self._prev], block)).astype(np.float32), 1
        last = n - 1
        self._prev = float(block[-1])
        if self._pos > last:
            self._pos -= n
            return np.zeros(0, dtype=np.float32)
        count = int(np.floor((last - self._pos) / self._step)) + 1
        positions = self._pos + np.arange(count) * self._step
        out = np.interp(positions + offset, np.arange(len(ext)), ext)
        self._pos = positions[-1] + self._step - n
        return out.astype(np.float32)


def _length(piece: np.ndarray | int) -> int:
    return piece if isinstance(piece, int) else len(piece)


class TrackWriter:
    """16 kHz mono 16-bit WAV, fed with blocks at any device rate."""

    def __init__(self, path: Path, rate: int = TARGET_RATE):
        self.path = path
        self.rate = rate
        self.frames = 0
        self._resampler: LinearResampler | None = None
        self._low_pass: LowPass | None = None
        # A recording ends where its clock says, a file with its last sample.
        self._to_the_end = False
        # The newest LATE_S, oldest first: sound, or the length of a silence put in for sound that did not
        # come. Empty when there is no such silence.
        self._newest: deque[np.ndarray | int] = deque()
        self._file = sf.SoundFile(path, "w", samplerate=rate, channels=1, subtype="PCM_16")

    def write(
        self,
        samples: np.ndarray,
        source_rate: int,
        *,
        end_at: int | None = None,
        joined: bool = False,
        earliest: int | None = None,
        limit: int | None = None,
    ) -> int:
        """Append a block; with end_at, pad first so the block ends there, unless it is joined to the one
        before. A block that is too long to end there was held back: it goes where silence was put in for it.
        A block that is only late may end as early as `earliest`, when no silence is left then. What still
        reaches past limit is dropped, oldest first."""
        if self._resampler is None or self._resampler.source_rate != source_rate:
            self._write_held_back()
            self._resampler = LinearResampler(source_rate, self.rate)
            self._low_pass = LowPass(source_rate, self.rate) if source_rate > self.rate else None
        self._to_the_end = end_at is None and limit is None
        mono = to_mono(samples)
        if self._low_pass is not None:
            mono = self._low_pass.process(mono)
        out = self._resampler.process(mono)
        held_back = LowPass.HELD_BACK if self._low_pass else 0
        over = 0 if end_at is None else self.frames + len(out) - (end_at - held_back)
        # How much earlier than end_at.
        spare = 0 if end_at is None or earliest is None else max(0, end_at - held_back - earliest)
        if end_at is not None and not joined and over <= 0:
            quiet = self._newest[-1] if self._newest and isinstance(self._newest[-1], int) else 0
            if quiet and quiet - over <= spare:
                # Sound that came late, and not a quiet spell: it belongs right after the last one.
                over = 1
            else:
                self.pad_to(self.frames - over)
        moved, room = self._take_silence(over, len(out), spare)
        if limit is not None:
            out = out[max(0, len(out) - room - max(0, limit - self.frames)) :]
        if room:
            self._move(moved, room, out)
        else:
            self._append(out)
            self._remember(out)
        return len(out)

    def restart_stream(self) -> None:
        # A reopened device is not continuous with the old one, so interpolating across would be wrong.
        self._resampler = None
        self.settle()

    def settle(self) -> None:
        """Nothing that comes from now on belongs before this moment."""
        self._newest.clear()

    def pad_to(self, frames: int) -> None:
        while self.frames < frames:
            count = min(frames - self.frames, _PAD_CHUNK)
            self._append(np.zeros(count, dtype=np.float32))
            self._remember(count)

    def close(self) -> None:
        if self._file.closed:
            return
        try:
            self._write_held_back()
        finally:
            self._file.close()

    def _write_held_back(self) -> None:
        if self._to_the_end and self._low_pass is not None and self._resampler is not None:
            self._append(self._resampler.process(self._low_pass.flush()))

    def _remember(self, piece: np.ndarray | int) -> None:
        newest = self._newest
        if isinstance(piece, int):
            if newest and isinstance(newest[-1], int):
                piece += newest.pop()
            newest.append(min(piece, int(LATE_S * self.rate)))
        elif newest and len(piece):
            newest.append(piece)
        # Sound can only move into a silence before it, so a silence is always first.
        while newest and (
            not isinstance(newest[0], int) or sum(map(_length, newest)) - newest[0] >= LATE_S * self.rate
        ):
            newest.popleft()

    def _take_silence(self, over: int, late: int, spare: int) -> tuple[list[np.ndarray], int]:
        """Finds `over` samples of silence, the newest first, for a late block. Returns the sound after them,
        which has to move to that much earlier, and how many there are: never more than the block has.
        When no more than `spare` would be left of a silence, all of it goes."""
        over = min(over, late)
        moved: list[np.ndarray] = []
        room = 0
        while self._newest and room < over:
            piece = self._newest.pop()
            if not isinstance(piece, int):
                moved.insert(0, piece)
                continue
            take = min(piece, over - room)
            if piece - take <= spare:
                # The device lagged the clock by this much before it stalled as well, so no hole stays.
                take = min(piece, late - room)
            room += take
            if piece > take:
                self._newest.append(piece - take)
        if not room:
            self._newest.extend(moved)
            moved = []
        return moved, room

    def _move(self, moved: list[np.ndarray], room: int, late: np.ndarray) -> None:
        """Write the sound after a silence again, `room` samples earlier, and the late block after it."""
        sound = np.concatenate((*moved, late))
        old = room + sum(map(len, moved))
        start = self.frames - old
        try:
            # First what makes the file longer: when the disk is full, the rest then stays as it was.
            self._append(sound[old:])
            self._file.seek(start)
            self._file.write(np.clip(sound[:old], -1.0, 1.0))
        except Exception:
            # What was taken out of _newest is still in the file.
            self.settle()
            raise
        finally:
            self._file.seek(self.frames)
        self._remember(sound)

    def _append(self, data: np.ndarray) -> int:
        if len(data):
            try:
                self._file.write(np.clip(data, -1.0, 1.0))
            except Exception:
                # A full disk can take part of a block: go back, so the next write lands on a whole sample.
                self._file.seek(self.frames)
                raise
            self.frames += len(data)
        return len(data)


@dataclass
class _Track:
    name: Track
    source: AudioSource
    writer: TrackWriter | None = None
    rate: int = 0
    active: bool = False
    retry_at: float = 0.0
    lost: bool = False  # not closed yet
    backoff: float = RETRY_FIRST_S
    starved: bool = False
    # Frames that the newest sound was behind the clock, up to the slack.
    lag: int = 0
    # (level, when, last sound): replaced as one tuple, so levels() reads it without the lock.
    meter: tuple[float, float, float] = (0.0, 0.0, 0.0)
    sounded_s: float = 0.0
    opened_at: float = 0.0


@contextmanager
def _set_aside() -> Iterator[None]:
    """What exists now is left alone by Python's garbage collector in the meantime. Now and then it goes
    through all of it, 65 to 110 ms in which no other thread runs. Windows drops the sound of that moment
    (#576)."""
    gc.freeze()
    try:
        yield
    finally:
        gc.unfreeze()


class Recorder:
    """Records mic and system audio to out_dir/mic.wav and out_dir/system.wav on one timeline.

    With poll_interval=None no thread is started and the caller drives it with step(), as tests do.
    """

    def __init__(
        self,
        out_dir: Path,
        mic: AudioSource,
        system: AudioSource,
        clock: Callable[[], float] = pc_clock,
        *,
        poll_interval: float | None = 0.05,
    ):
        self.out_dir = Path(out_dir)
        self._clock = clock
        self._poll_interval = poll_interval
        self._tracks = (_Track("mic", mic), _Track("system", system))
        self._state: State = "idle"
        self._banked_s = 0.0
        self._since: float | None = None
        self._polled_at = 0.0
        self._sleeps: tuple[Slept, ...] = ()
        self._lock = threading.RLock()
        self._halt = threading.Event()
        self._thread: threading.Thread | None = None
        self._slack = int(SLACK_S * TARGET_RATE)
        self._save_problem: SaveProblem | None = None

    def start(self) -> None:
        with self._lock:
            self._require("start", "idle")
            self.out_dir.mkdir(parents=True, exist_ok=True)
            try:
                for track in self._tracks:
                    track.writer = TrackWriter(self.out_dir / f"{track.name}.wav")
            except Exception:
                self._close_writers()
                raise
            now = self._clock()
            for track in self._tracks:
                self._open(track, now)
                track.meter = (0.0, now, now)
            self._since = self._polled_at = now
            self._state = "recording"
        if self._poll_interval is not None:
            self._thread = threading.Thread(target=self._run, name="recorder", daemon=True)
            self._thread.start()

    def pause(self) -> None:
        with self._lock:
            self._require("pause", "recording")
            now = self._clock()
            self._poll(now)
            now = self._polled_at
            self._banked_s = self._elapsed_s(now)
            self._since = None
            self._state = "paused"
            self._pad_tracks(self._target(now))
            for track in self._tracks:
                # What a device still holds back can be from the pause.
                track.writer.settle()

    def resume(self) -> None:
        with self._lock:
            self._require("resume", "paused")
            now = self._clock()
            self._drain(now)
            for track in self._tracks:
                track.meter = (0.0, now, now)
            self._since = self._polled_at = now
            self._state = "recording"

    def stop(self) -> RecordingResult:
        with self._lock:
            self._require("stop", "recording", "paused")
            now = self._clock()
            if self._state == "recording":
                self._poll(now)
                now = self._polled_at
                self._banked_s = self._elapsed_s(now)
                self._since = None
            self._state = "stopped"
        self._halt.set()
        if self._thread is not None:
            self._thread.join()
        with self._lock:
            mic, system = self._tracks
            # Equal length: the clock target, or the longer track if one ran ahead within the slack.
            final = max(self._target(now), mic.writer.frames, system.writer.frames)
            try:
                if not self._pad_tracks(final):
                    # What was saved is kept: a full disk must not make the recording impossible to stop.
                    final = max(mic.writer.frames, system.writer.frames)
            finally:
                self._close_writers()
                for track in self._tracks:
                    if track.active:
                        self._close_source(track)
            log.info("recording stopped, %d frames per track", final)
            return RecordingResult(mic.writer.path, system.writer.path, final * 1000 // TARGET_RATE)

    def status(self) -> RecorderStatus:
        with self._lock:
            live = self._state in ("recording", "paused")
            mic, system = self._tracks
            return RecorderStatus(
                state=self._state,
                elapsed_ms=round(self._elapsed_s(self._clock()) * 1000),
                mic_active=live and mic.active,
                system_active=live and system.active,
                save_problem=self._save_problem if live else None,
            )

    def sleeps(self) -> tuple[Slept, ...]:
        """When the PC slept, oldest first. Not while the recording was paused."""
        return self._sleeps

    def levels(self) -> RecorderLevels | None:
        """The meters, or None when not recording. Takes no lock: it must never hold up the poll."""
        state = self._state
        if state not in ("recording", "paused"):
            return None
        now = self._clock()
        mic, system = (self._source_level(track, now, state == "paused") for track in self._tracks)
        return RecorderLevels(mic=mic, system=system)

    def call_quiet_s(self) -> float | None:
        """Seconds since the computer audio last carried sound, once it has carried a call's worth
        (CALL_SOUND_S). None before that, while paused, while its device is lost and when not
        recording: none of those says a call has ended."""
        system = self._tracks[1]
        if self._state != "recording" or not system.active or system.sounded_s < CALL_SOUND_S:
            return None
        # Time while the device was lost is not quiet either.
        # Up to the last poll: before the first one after a sleep, the clock is hours ahead.
        return max(0.0, self._polled_at - max(system.meter[2], system.opened_at))

    def _source_level(self, track: _Track, now: float, paused: bool) -> SourceLevel:
        if paused:
            return SourceLevel(level=0.0, signal=True)
        level, at, heard = track.meter
        return SourceLevel(
            level=max(0.0, level - LEVEL_FALL_PER_S * max(0.0, now - at)),
            signal=now - heard < NO_SIGNAL_S[track.name],
        )

    def step(self) -> None:
        """One poll: read both sources, pad to the clock, retry lost sources."""
        with self._lock:
            now = self._clock()
            if self._state == "recording":
                self._poll(now)
            elif self._state == "paused":
                self._drain(now)

    def _run(self) -> None:
        # An open microphone keeps Windows awake, but there may be none.
        with keep_awake(), _set_aside():
            while not self._halt.wait(self._poll_interval):
                try:
                    self.step()
                except Exception as exc:
                    # Never the end of the recording: the next poll tries again.
                    self._note_save("other", exc)

    def _require(self, action: str, *states: State) -> None:
        if self._state not in states:
            raise RecorderStateError(f"cannot {action}: recorder is {self._state}")

    def _elapsed_s(self, now: float) -> float:
        running = now - self._since if self._since is not None else 0.0
        return self._banked_s + max(0.0, running)

    def _target(self, now: float) -> int:
        return round(self._elapsed_s(now) * TARGET_RATE)

    def _poll(self, now: float) -> None:
        self._skip_sleep(now)
        failure: Exception | None = None
        for track in self._tracks:
            if track.active:
                block = self._read(track, now)
                # Reading can take a while on a busy PC, and the block has the sound of that time too.
                self._skip_sleep(self._clock())
                try:
                    self._measure(track, block, self._polled_at)
                except Exception as exc:
                    # A meter must never stop the poll: that would end the recording.
                    log.debug("%s level failed: %s", track.name, type(exc).__name__)
            target = self._target(self._polled_at)
            try:
                if track.active:
                    if block is not None and len(block):
                        end_at = self._newest_end(track, target)
                        track.writer.write(
                            block,
                            track.rate,
                            end_at=end_at,
                            joined=not track.starved,
                            earliest=target - self._slack,
                            limit=target + self._slack,
                        )
                        track.starved = False
                        track.lag = min(max(0, target - track.writer.frames), self._slack)
                    elif track.writer.frames < target - self._slack:
                        # Quiet, and not one block that is late: that belongs right after the last one.
                        track.starved = True
                track.writer.pad_to(target - self._slack if track.active else target)
            except Exception as exc:
                # The next poll tries again. The gap becomes silence, so later sound keeps its time.
                track.starved = True
                failure = exc
        self._mend(self._polled_at)
        self._note_save(self._save_problem_kind() if failure else None, failure)

    def _newest_end(self, track: _Track, target: int) -> int:
        """Where a block ends that is not late. It is the newest audio, so at the clock. But the microphone
        may lag the clock by up to the slack, and what it hears of the computer's sound must not come before
        that sound (core/echo.py), so the computer's track then lags as much."""
        mic = self._tracks[0]
        return target - mic.lag if track is not mic and mic.active else target

    def _skip_sleep(self, now: float) -> None:
        before, gap = self._polled_at, now - self._polled_at
        if gap < ASLEEP_S or self._since is None:
            self._polled_at = now
            return
        for track in self._tracks:
            # Nor was it quiet all that time. This comes before the poll's own time, which call_quiet_s() reads
            # without the lock.
            level, at, heard = track.meter
            track.meter = (level, at + gap, heard + gap)
            track.opened_at += gap
        self._polled_at = now
        began = datetime.now(UTC) - timedelta(seconds=gap)
        self._sleeps += (Slept(round(self._elapsed_s(before) * 1000), began, round(gap * 1000)),)
        self._since += gap
        for track in self._tracks:
            # What comes now is from after the sleep.
            track.writer.settle()
        log.info("no poll for %.0f s, the PC was likely asleep: left out of the recording", gap)

    def _pad_tracks(self, frames: int) -> bool:
        """False when a track could not be saved; the other one still is."""
        failure: Exception | None = None
        for track in self._tracks:
            try:
                track.writer.pad_to(frames)
            except Exception as exc:
                failure = exc
        self._note_save(self._save_problem_kind() if failure else None, failure)
        return failure is None

    def _save_problem_kind(self) -> SaveProblem:
        try:
            return "disk_full" if shutil.disk_usage(self.out_dir).free < DISK_FULL_BYTES else "other"
        except OSError:
            return "other"

    def _note_save(self, problem: SaveProblem | None, exc: Exception | None = None) -> None:
        # Logged once per spell: a poll runs 20 times a second.
        if problem is not None and self._save_problem is None:
            log.error("recording is not being saved (%s, %s), retrying", problem, type(exc).__name__)
        elif problem is None and self._save_problem is not None:
            log.info("recording is being saved again")
        self._save_problem = problem

    def _measure(self, track: _Track, block: np.ndarray | None, now: float) -> None:
        level, at, heard = track.meter
        level = max(0.0, level - LEVEL_FALL_PER_S * max(0.0, now - at))
        if block is not None and block.size:
            # max/min instead of abs(): no copy of the block.
            peak = max(float(block.max()), -float(block.min()))
            if peak >= SIGNAL_PEAK:
                heard = now
                track.sounded_s += len(block) / track.rate
            level = max(level, peak_level(peak))
        track.meter = (level, now, heard)

    def _drain(self, now: float) -> None:
        # Paused time is cut from both tracks: whatever arrives meanwhile is discarded.
        for track in self._tracks:
            if track.active:
                self._read(track, now)
        self._mend(now)

    def _mend(self, now: float) -> None:
        """Closes a device that was lost, and opens it again when it is time. Both can take a second, so
        they come after the reading: the other device's sound of that time belongs to the next poll."""
        for track in self._tracks:
            if track.active:
                continue
            if track.lost:
                self._close_source(track)
                track.lost = False
            elif now >= track.retry_at:
                self._open(track, now)

    def _read(self, track: _Track, now: float) -> np.ndarray | None:
        try:
            return track.source.read()
        except Exception as exc:
            log.warning("%s source lost (%s), retrying", track.name, type(exc).__name__)
            track.active = False
            track.lost = True
            track.backoff = RETRY_FIRST_S
            track.retry_at = now + track.backoff
            return None

    def _open(self, track: _Track, now: float) -> None:
        try:
            rate = int(track.source.open())
            if rate <= 0:
                raise DeviceLost(f"invalid sample rate {rate}")
        except Exception as exc:
            track.active = False
            track.retry_at = now + track.backoff
            log.warning(
                "%s source unavailable (%s), retry in %.1f s", track.name, type(exc).__name__, track.backoff
            )
            track.backoff = min(track.backoff * 2, RETRY_MAX_S)
            return
        track.rate = rate
        track.opened_at = now
        track.active = True
        track.backoff = RETRY_FIRST_S
        track.starved = True
        track.lag = 0
        track.writer.restart_stream()
        log.info("%s source open at %d Hz", track.name, rate)

    def _close_source(self, track: _Track) -> None:
        try:
            track.source.close()
        except Exception as exc:
            log.debug("%s source close failed: %s", track.name, type(exc).__name__)

    def _close_writers(self) -> None:
        for track in self._tracks:
            if track.writer is not None:
                track.writer.close()

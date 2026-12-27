"""The microphone's sound without what the others in a call said through the loudspeakers.

The computer's own track holds what came out of the loudspeakers, so what it left in the microphone can
be worked out: how late it came, and how the loudspeaker, the room and the microphone changed it. That is
taken away, and what remains is the people in the room, nearly all of it also when they talk at the same
time.

Three steps for each stretch of BLOCK_S:
1. find_delay: how far the microphone is behind, and whether the call is in it at all. A headset that
   leaks nothing leaves the microphone exactly as it was recorded. The tracks can slip against each other
   in the middle of it, and find_steps says when and how far.
2. _echo: for each frequency, the mix of the computer's last frames that explains the microphone best.
   Moments that it cannot explain, such as the person talking, count for little.
3. _own_share: what a cheap loudspeaker adds cannot be worked out that way. What usually remains while the
   call plays is taken off, and moments that still follow its ups and downs become silence, or the speech
   model would write words for them.

quality/echo.py measures it with real loudspeakers and microphones.
"""
from collections.abc import Iterable, Iterator
from dataclasses import dataclass

import numpy as np

SAMPLE_RATE = 16_000
WIN = 1024
HOP = 256
PAD = WIN - HOP
BLOCK_S = 30.0
AGAIN_S = 5.0
# Sound before and after a stretch that is looked at with it, so an echo from just before it is known, and a
# slip near its end.
LEAD_S = 1.0
# The microphone against the computer's sound, in seconds. Bluetooth loudspeakers are late, and the clocks
# of two devices can drift apart. Before EARLIEST_S it is the person's own voice, played back by the PC,
# unless the echo has moved there: less than SLIP_S since it was last heard. A track that loses a little
# sound comes that much earlier, and the recorder lets it be as much as its SLACK_S.
OWN_VOICE_S = -0.3
EARLIEST_S = -0.03
LATEST_S = 0.8
SLIP_S = 0.1
# The delay is looked for in pieces of this many samples, 2 s, and each counts the same: the call shows in
# those where the person says nothing.
PIECE = 32768
# A delay that differs by less, 2 ms, is the same: clocks drift, and a room has more than one way for sound.
SAME_DELAY = 32
# How far the best delay stands out from the others. In 156 pairs of sounds without an echo it was about 6
# at most for 30 s and 7 for 5 s. With one, on 78 real devices, it was above 12 for 19 of 20.
CLEAR_PEAK = 10.0
# One PIECE without an echo came to 14 at most, in 880 of them, and one in 100 was above CLEAR_PEAK. So a
# delay counts when two in a row have it, or when it is the first or the last and as clear as this.
# The first can also have the delay of the sound before.
CLEAR_ALONE = 20.0
# Slips must explain the microphone this much better than one delay, on the scale of _left. One slip after
# 0.7 s of speech gave 0.005, and a delay that was not there less than 0.001.
BETTER = 0.001
# Frames of the computer's sound that one microphone frame can hold: 32 ms before the delay to 210 after, as
# a room goes on sounding.
TAPS = 16
TAPS_BEFORE = 2
ROUNDS = 2
# The echo of one frame dies out by this much per frame (16 ms) at most.
FADE = 0.7
# What is left counts as the person's from this many times the usual rest of the echo.
CLEARLY_MORE = 4.0
# The rest of the echo is at most this many times the echo that was worked out.
AT_MOST = 10.0
# A moment follows the call from this likeness on, less when most of the sound there was echo.
LIKE_THE_CALL = 0.9
LESS_ECHO = 0.02
LIKENESS_FRAMES = 40
LEVEL_FRAMES = 20
MUTE_FRAMES = 3
# Nobody in the room spoke while the call played when the loudest moment of that is this much quieter without
# the echo, 22 dB. One short word, on 33 real devices, was above it unless the echo had already hidden it.
NOBODY = 0.08
MOMENT_S = 0.1
SPEECH_HZ = (200, 4000)
SPEECH_BANDS = 18
# Below this the computer played nothing.
SILENT_PEAK = 1e-3
# And below this much of its loudest sound only the hiss of somebody's microphone, 30 dB.
HISS = 0.03

_WINDOW = np.sqrt(np.hanning(WIN + 1)[:-1]).astype(np.float32)
_OVERLAP = float((_WINDOW**2)[::HOP].sum())


@dataclass(frozen=True)
class Delay:
    samples: int
    peak: float


@dataclass(frozen=True)
class Step:
    """From this sample of the microphone on, the call is samples late in it."""

    start: int
    samples: int


def without_echo(mic: np.ndarray, call: np.ndarray) -> np.ndarray:
    """mic without what call left in it. The same array when there is nothing to take away."""
    own = mic.copy()
    return mic if take_out(own, call) is None else own


def take_out(mic: np.ndarray, call: np.ndarray, last: int | None = None) -> int | None:
    """without_echo in the array itself, as a long meeting is large. call may be 16-bit samples. last is
    the delay of the echo in the sound before, if known. Returns the last delay here, or None when there
    was nothing to take away."""
    size, lead = round(BLOCK_S * SAMPLE_RATE), round(LEAD_S * SAMPLE_RATE)
    found = None
    before = mic[:0]
    for start in range(0, len(mic), size):
        end = min(start + size, len(mic))
        # A short last stretch is worked out together with the sound before it, as it was recorded.
        first = max(0, min(start - lead, end - size))
        recorded = np.concatenate([before[len(before) - (start - first) :], mic[start : end + lead]])
        played = _samples(call[first : end + lead])
        steps = find_steps(recorded, played, last)
        before = recorded[: end - first][-size:]
        if steps:
            found = last = [step.samples for step in steps if step.start < end - first][-1]
            own = _clean(recorded, played, steps)
            # The sound after the stretch told where the tracks slip. It says nothing of who spoke in it.
            own, played, recorded = (sound[: end - first] for sound in (own, played, recorded))
            own = _again(own, played, last)
            playing = _playing(played, len(own), SAMPLE_RATE)
            if _loudest(own[playing]) < NOBODY * _loudest(recorded[playing]):
                own[playing] = 0
            mic[start:end] = own[start - first :]
    return found


def _loudest(audio: np.ndarray) -> float:
    """The level of the loudest MOMENT_S. One short word is enough for it."""
    size = round(MOMENT_S * SAMPLE_RATE)
    pieces = audio[: len(audio) // size * size].reshape(-1, size)
    return float(np.sqrt(np.square(pieces).mean(axis=1).max(initial=0.0)))


def last_delay(mic: np.ndarray, call: np.ndarray) -> int | None:
    """The delay that take_out would return, without taking anything away."""
    size = round(BLOCK_S * SAMPLE_RATE)
    last = None
    for start in range(0, len(mic), size):
        steps = find_steps(mic[start : start + size], _samples(call[start : start + size]), last)
        if steps:
            last = steps[-1].samples
    return last


def _samples(audio: np.ndarray) -> np.ndarray:
    return audio.astype(np.float32) / 32768 if audio.dtype == np.int16 else audio


def _again(mic: np.ndarray, call: np.ndarray, last: int) -> np.ndarray:
    """The delay can change within a stretch, when the recorder has to start a track again. The call is
    then still in part of it."""
    size, lead = round(AGAIN_S * SAMPLE_RATE), round(LEAD_S * SAMPLE_RATE)
    for end in range(len(mic), 0, -size):
        start = max(0, end - size)
        first = max(0, start - lead)
        delay = find_delay(mic[start:end], call[start:end], last)
        if delay.peak >= CLEAR_PEAK and end - start == size:
            one = [Step(0, delay.samples)]
            mic[start:end] = _clean(mic[first:end], call[first:end], one)[start - first :]
    return mic


def own_moments(mic: np.ndarray, call: np.ndarray, rate: int = SAMPLE_RATE) -> np.ndarray:
    """The sound of mic from when the computer played nothing, which is no echo."""
    return mic[~_playing(call, len(mic), rate)]


def _playing(call: np.ndarray, length: int, rate: int) -> np.ndarray:
    """For each of length samples, whether a sound to hear was played then, in steps of half a second."""
    size = rate // 2
    count = -(-length // size)
    padded = np.zeros(count * size, dtype=np.float32)
    padded[: len(call)] = np.abs(_samples(call[: len(padded)]))
    peaks = padded.reshape(count, size).max(axis=1)
    played = peaks >= max(SILENT_PEAK, HISS * peaks.max(initial=0.0))
    # What was played just before can still be in the room.
    played[1:] |= played[:-1].copy()
    return np.repeat(played, size)[:length]


def find_delay(mic: np.ndarray, call: np.ndarray, last: int | None = None) -> Delay:
    """Where the two tracks match best, by the shape of the sound and not by how loud it is. last is the
    delay of the echo in the sound before, if known."""
    return _best_of_all(_matches(mic, call), last)


def find_steps(mic: np.ndarray, call: np.ndarray, last: int | None = None) -> list[Step]:
    """The delays of the call in the microphone, one after the other, and no step when it is not in there.
    last is the delay in the sound before, if known."""
    matches = list(_matches(mic, call))
    delay = _best_of_all(matches, last)
    steps = _slips(mic, call, matches, last)
    if delay.peak < CLEAR_PEAK:
        # Two delays, half of the time each, can hide each other.
        return steps if len(steps) > 1 else []
    one = [Step(0, delay.samples)]
    if len(steps) < 2:
        return one
    # In a room where the delay is hard to tell, one for all of it can still be the better answer.
    left = [_left(mic, _as_heard(call, option, len(mic))) for option in (one, steps)]
    return steps if left[1] < left[0] - BETTER else one


def _slips(
    mic: np.ndarray, call: np.ndarray, matches: list[tuple[int, np.ndarray]], last: int | None
) -> list[Step]:
    """Where the delay changes, and to what. The recorder sets a track to the clock again after a silence,
    or when the PC was busy, and the two then slip against each other in one moment."""
    clear: list[tuple[int, Delay]] = []
    known = [] if last is None else [last]
    for start, match in matches:
        delay = _best(match, _earliest(last))
        if delay.peak >= CLEAR_PEAK:
            clear.append((start, delay))
            last = delay.samples if last is None else last
    steps: list[Step] = []
    between: list[tuple[int, int]] = []
    before = 0
    for i, (start, delay) in enumerate(clear):
        beside = [other.samples for _, other in clear[max(0, i - 1) : i] + clear[i + 1 : i + 2]]
        beside += known if i == 0 else []
        alone = not any(_same(delay.samples, other) for other in beside)
        if alone and (delay.peak < CLEAR_ALONE or 0 < i < len(clear) - 1):
            continue
        if not steps:
            steps.append(Step(0, delay.samples))
        elif not _same(delay.samples, steps[-1].samples):
            between.append((before, min(start + PIECE, len(mic))))
            steps.append(Step(sum(between[-1]) // 2, delay.samples))
        before = start
    return _moments(mic, call, steps, between) if between else steps


def _same(one: int, other: int) -> bool:
    return abs(one - other) <= SAME_DELAY


def _moments(
    mic: np.ndarray, call: np.ndarray, steps: list[Step], between: list[tuple[int, int]]
) -> list[Step]:
    """steps, each from the moment, between its two samples, where its delay begins to explain the
    microphone better than the one before."""
    heard = _spectrum(mic)
    mix = _mix(heard, _taps(_spectrum(_as_heard(call, steps, len(mic)))))
    loudness = np.square(np.abs(heard)).mean(axis=0) + 1e-12

    def left(delay: int, first: int, last: int) -> np.ndarray:
        taps = _taps(_spectrum(_shifted(call, delay, len(mic))))[:, :, first:last]
        rest = heard[first:last] - np.einsum("fkt,fk->ft", taps, mix).T
        return (np.square(np.abs(rest)) / loudness).sum(axis=1)

    moved = steps[:1]
    for step, (start, end) in zip(steps[1:], between, strict=True):
        start = max(start, moved[-1].start)
        first, last = _frame(start), _frame(end)
        better = np.cumsum(left(step.samples, first, last) - left(moved[-1].samples, first, last))
        at = (first + int(better.argmax()) + 1) * HOP - PAD + WIN // 2 if better.max(initial=0) > 0 else start
        moved.append(Step(at, step.samples))
    return moved


def _matches(mic: np.ndarray, call: np.ndarray) -> Iterator[tuple[int, np.ndarray]]:
    """How the two match in each PIECE where the computer played something, by frequency."""
    length = min(len(mic), len(call))
    # Sound that does not swing around zero would match where the two tracks begin and end.
    mic, call = (sound[:length] - sound[:length].mean() if length else sound for sound in (mic, call))
    hz = np.fft.rfftfreq(2 * PIECE, 1 / SAMPLE_RATE)
    speech = (hz > SPEECH_HZ[0]) & (hz < 6000)
    for start in range(0, max(length - PIECE // 2, 1), PIECE // 2):
        heard, played = (sound[start : start + PIECE] for sound in (mic, call))
        if len(played) < PIECE // 2 or float(np.abs(played).max()) < SILENT_PEAK:
            continue
        window = np.hanning(len(played))
        cross = np.fft.rfft(heard * window, 2 * PIECE) * np.conj(np.fft.rfft(played * window, 2 * PIECE))
        yield start, np.where(speech, cross / (np.abs(cross) + 1e-12), 0)


def _best_of_all(matches: Iterable[tuple[int, np.ndarray]], last: int | None) -> Delay:
    total = np.zeros(PIECE + 1, dtype=np.complex128)
    for _, match in matches:
        total += match
    return _best(total, _earliest(last))


def _earliest(last: int | None) -> float:
    earliest = EARLIEST_S * SAMPLE_RATE
    if last is None:
        return earliest
    # Never further than both tracks can slip, or it would move on to the person's own voice step by step.
    return min(earliest, max(last - SLIP_S * SAMPLE_RATE, -2 * SLIP_S * SAMPLE_RATE))


def _best(match: np.ndarray, earliest: float) -> Delay:
    delays = np.arange(round(OWN_VOICE_S * SAMPLE_RATE), round(LATEST_S * SAMPLE_RATE))
    found = np.abs(np.fft.irfft(match)[delays])
    best = int(found.argmax())
    peak = float(found[best] / (np.sqrt(np.mean(found**2)) + 1e-12))
    echo = np.isfinite(peak) and delays[best] >= earliest
    return Delay(int(delays[best]), peak if echo else 0.0)


def _left(mic: np.ndarray, call: np.ndarray) -> float:
    """How much is left of mic without call. By its logarithm, so that a loud person does not decide it."""
    heard = _spectrum(mic)
    power = np.square(np.abs(heard - _echo(heard, _spectrum(call))))
    return float(np.log(power + 1e-3 * power.mean(axis=0) + 1e-10).mean())


def _clean(mic: np.ndarray, call: np.ndarray, steps: list[Step]) -> np.ndarray:
    heard = _spectrum(mic)
    played = _spectrum(_as_heard(call, steps, len(mic)))
    echo = _echo(heard, played)
    rest = heard - echo
    around = _faded(np.abs(played) ** 2)
    frames = [_frame(step.start) for step in steps[1:]]
    slips = [slice(max(0, frame - WIN // HOP), frame + TAPS) for frame in frames]
    return _sound(rest * _own_share(heard, rest, echo, around, slips), len(mic))


def _frame(at: int) -> int:
    """The frame that is centred on a sample."""
    return (at + PAD - WIN // 2) // HOP


def _as_heard(call: np.ndarray, steps: list[Step], length: int) -> np.ndarray:
    """The call as late as the microphone heard it, with every slip of the two tracks."""
    out = _shifted(call, steps[0].samples, length)
    for step in steps[1:]:
        out[step.start :] = _shifted(call, step.samples, length)[step.start :]
    return out


def _shifted(audio: np.ndarray, by: int, length: int) -> np.ndarray:
    out = np.zeros(length, dtype=np.float32)
    source = audio[max(0, -by) : max(0, length - by)]
    first = max(0, by)
    out[first : first + len(source)] = source
    return out


def _spectrum(audio: np.ndarray) -> np.ndarray:
    count = -(-(len(audio) + PAD) // HOP)
    padded = np.zeros(PAD + count * HOP + PAD, dtype=np.float32)
    padded[PAD : PAD + len(audio)] = audio
    frames = np.lib.stride_tricks.sliding_window_view(padded, WIN)[::HOP]
    return np.fft.rfft(frames * _WINDOW, axis=1).astype(np.complex64)


def _sound(spectrum: np.ndarray, length: int) -> np.ndarray:
    frames = np.fft.irfft(spectrum, WIN, axis=1).astype(np.float32) * _WINDOW
    out = np.zeros(len(frames) * HOP + WIN, dtype=np.float32)
    step = WIN // HOP
    for k in range(step):
        part = frames[k::step]
        out[k * HOP : k * HOP + part.size] += part.reshape(-1)
    return out[PAD : PAD + length] / _OVERLAP


def _echo(heard: np.ndarray, played: np.ndarray) -> np.ndarray:
    """What of played is in heard."""
    taps = _taps(played)
    return np.einsum("fkt,fk->ft", taps, _mix(heard, taps)).T


def _taps(played: np.ndarray) -> np.ndarray:
    """The frames of played that one frame of the microphone can hold, by frequency, tap and frame."""
    count, bins = played.shape
    padded = np.zeros((bins, count + TAPS), dtype=np.complex64)
    first = TAPS - 1 - TAPS_BEFORE
    padded[:, first : first + count] = played.T
    return np.lib.stride_tricks.sliding_window_view(padded, count, axis=1)[:, :TAPS]


def _mix(heard: np.ndarray, taps: np.ndarray) -> np.ndarray:
    """How much of each tap is in heard: weighted least squares, each frequency by itself."""
    target = heard.T
    # Frames overlap by three quarters, so every second one says nearly the same.
    known, wanted = taps[:, :, ::2].copy(), target[:, ::2]
    rest, mix = wanted, None
    for _ in range(ROUNDS):
        power = np.abs(rest) ** 2
        power[:, 1:-1] = (power[:, :-2] + power[:, 1:-1] + power[:, 2:]) / 3
        weight = 1 / (power + 1e-3 * power.mean(axis=1, keepdims=True) + 1e-10)
        weighted = known * weight[:, None]
        # vecdot, not a matrix product: that would start a thread on every core for each small one.
        square = np.vecdot(weighted[:, :, None], known[:, None])
        size = np.trace(square, axis1=1, axis2=2).real / TAPS
        square += (1e-3 * size + 1e-9)[:, None, None] * np.eye(TAPS, dtype=np.float32)
        mix = np.linalg.solve(square, np.vecdot(weighted, wanted[:, None])[..., None])[..., 0]
        rest = wanted - np.einsum("fkt,fk->ft", known, mix)
    return mix


def _faded(power: np.ndarray) -> np.ndarray:
    out = np.empty_like(power)
    last = np.zeros(power.shape[1], dtype=power.dtype)
    for i, frame in enumerate(power):
        last = np.maximum(frame, last * FADE)
        out[i] = last
    return out


def _own_share(
    heard: np.ndarray, rest: np.ndarray, echo: np.ndarray, around: np.ndarray, slips: list[slice]
) -> np.ndarray:
    """How much of rest to keep, from 0 to 1, for each moment and frequency. In slips a track has
    just lost or gained a moment, and what was worked out can miss as much as the loudest echo there."""
    left = np.abs(rest) ** 2
    # What usually remains of the call while it plays, as the person talks only some of that time. A person
    # who talks all the time is far louder than AT_MOST allows.
    playing = around >= np.maximum(np.median(around, axis=0), 1e-6 * around.max())
    ratio = np.where(playing, left / (around + 1e-12), np.nan)
    usual = np.zeros(left.shape[1], dtype=left.dtype)
    some = playing.any(axis=0)
    usual[some] = np.nanmedian(ratio[:, some], axis=0)
    echoed = _faded(np.abs(echo) ** 2)
    remains = np.minimum(usual * around, AT_MOST * echoed)
    for slip in slips:
        # Instead of the usual rest, not on top of it: with real loudspeakers that kept more of the person.
        remains[slip] = echoed[slip].max(axis=0, initial=0)
    share = np.maximum(1 - CLEARLY_MORE * remains / (left + 1e-12), 0)

    call_bands = _bands(around)
    likeness = _likeness(_bands(left), call_bands)
    kept = _sums(_bands(share * left).sum(axis=1), LEVEL_FRAMES)
    before = _sums(_bands(np.abs(heard) ** 2).sum(axis=1), LEVEL_FRAMES)
    kept_db = 10 * np.log10(kept / (before + 1e-12) + 1e-4)
    level = call_bands.sum(axis=1)
    follows = (likeness - LESS_ECHO * kept_db > LIKE_THE_CALL) & (level > 1e-3 * np.quantile(level, 0.95))
    share[_sums(follows, MUTE_FRAMES) > 0.5] = 0
    return share


def _bands(power: np.ndarray) -> np.ndarray:
    low, high = (round(hz * WIN / SAMPLE_RATE) for hz in SPEECH_HZ)
    edges = np.unique(np.geomspace(low, high, SPEECH_BANDS + 1).astype(int))
    return np.add.reduceat(power[:, :high], edges[:-1], axis=1).astype(np.float64)


def _likeness(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """How alike the ups and downs of two sounds are around each moment, from -1 to 1."""
    a, b = _ups_and_downs(a), _ups_and_downs(b)
    both, one, other = (_sums(x.sum(axis=1), LIKENESS_FRAMES) for x in (a * b, a * a, b * b))
    return both / np.sqrt(one * other + 1e-9)


def _ups_and_downs(bands: np.ndarray) -> np.ndarray:
    level = np.log(bands + 1e-3 * bands.mean(axis=0) + 1e-10)
    count = _sums(np.ones(len(level)), LIKENESS_FRAMES)[:, None]
    return level - _sums(level, LIKENESS_FRAMES) / count


def _sums(values: np.ndarray, frames: int) -> np.ndarray:
    """The sum over frames before and after each moment."""
    edge = ((frames + 1, frames), *((0, 0),) * (values.ndim - 1))
    total = np.cumsum(np.pad(values.astype(np.float64), edge), axis=0)
    return total[2 * frames + 1 :] - total[: -2 * frames - 1]

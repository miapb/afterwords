"""Local transcription with an OpenVINO Whisper model. Only speech found by voice detection reaches it."""
import contextlib
import inspect
import logging
import os
import re
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from importlib import metadata
from itertools import groupby, pairwise, zip_longest
from math import ceil
from pathlib import Path
from typing import Any, NamedTuple

import numpy as np

from meetingnotes.config import ENV_PLAIN_CPU, Settings
from meetingnotes.core.invented import is_invented_credit
from meetingnotes.core.language import (
    AGREEING_VOTES,
    Vote,
    agree,
    is_other_language,
    normalize_language,
    second_language,
    settle,
)
from meetingnotes.core.loops import (
    FASTEST_TALK,
    MOST_SAID,
    STUCK_LINES,
    can_be_said,
    is_repetitive,
    said_before_a_loop,
    words_in,
)
from meetingnotes.core.merge import moved
from meetingnotes.core.speech_bass import with_bass
from meetingnotes.core.speech_level import quiet_gain
from meetingnotes.core.speech_timestamps import SpeechOptions, speech_timestamps
from meetingnotes.core.speech_windows import (
    MAX_GAP_S,
    MAX_WINDOW_S,
    Region,
    clean_regions,
    map_chunks,
    plan_windows,
)
from meetingnotes.core.word_times import SpokenWord, words_per_line
from meetingnotes.models import Track
from meetingnotes.ports import LivePiece, ModelPresence, Progress, TrackTranscript
from meetingnotes.silero import speech_probabilities
from meetingnotes.transcribe import (
    SAMPLE_RATE,
    TranscriberUnavailableError,
    collect_segments,
    empty_transcript,
    is_silent,
    load_rest,
    load_track,
    openvino_missing,
    unique_words,
)

log = logging.getLogger(__name__)

FALLBACK_DEVICE = "CPU"
# What OpenVINO writes in the folder for compiled models: the models, and programs for the graphics.
COMPILED_FILES = (".blob", ".cl_cache")
# How much of a recording is looked through for speech before the model's first download.
EARLY_SPEECH_S = 120.0
# Language is detected from up to this many windows of speech per track. Each costs a full pass of the
# model (about 17 s on a processor with 4 cores), so it ends once two of them agree on a language that is
# no surprise, or three on another. When there are few, their halves are heard too: with poor sound they
# differ from the whole.
DETECT_WINDOWS = 3
DETECT_AT_MOST = 6
NO_DOUBT_VOTES = 3
# Shorter pieces say little about the language.
SHORTEST_HALF_S = 3.0
# Two short greetings are not enough to agree on.
AGREEING_SPEECH_S = 15.0
# A second language in the meeting is looked for in this many parts of it, all tracks together.
OTHER_LANGUAGE_PARTS = 4
# With what is heard to be sure, which only takes place when there is a sign of one.
OTHER_LANGUAGE_AT_MOST = 6
# Pauses shorter than this stay inside a region, so a region ends only at a real pause.
MIN_SILENCE_MS = 2000
SPEECH_PAD_MS = 400
# While recording: speech without a pause is written once there is this much of it, and this much
# silence is kept before what comes next, as a word may have begun in it.
LIVE_CUT_S = 25.0
LIVE_TAIL_S = 2.0
# The newest words are written again once there is this much more speech.
LIVE_NEW_S = 0.5
# The word list goes in front of every window and shares the model's 448 tokens with the text:
# at about 380 the text was cut short, at about 440 the pipeline refuses the call.
HOTWORD_TOKENS = 150
# So many windows in a row that fail only with word times mean that the model or device cannot give them.
WORD_TIME_REFUSALS = 3
# When it gets stuck in what it hears again, the next try begins at least this much later.
LOOP_STEP_S = 1.0
MAX_TRIES = 3
# Talk is about this fast, where the times of the words are not known.
LETTERS_PER_S = 15
# When somebody did say it so often, the model can answer with a few other words the second time.
NEW_WORDS = 5
# An ordinary word that joins the word list to see whether listed words were really said.
EXTRA_WORD = "umbrella"
# How far the times of a line can be off: the model often rounds them to whole seconds and more.
LINE_TIME_OFF_S = 5.0
# Shorter sound is not looked at: a made-up line stands for seconds of talk, and for next to nothing the
# model makes up a line without the list too.
SHORTEST_STRETCH_S = 0.5
# So much speech without a word is talk that the model left out.
LOST_TALK_S = 2.5
LONGEST_WORD_S = 0.7
# What it left out is heard again with so many seconds of what stands before and after it.
OTHER_STARTS_S = ((0, 0), (3, 0), (0, 6), (12, 0))
# The words beside it can be heard as part of it.
NEAR_S = 3.0
# So many words at one end of a line can have a time on the other side of what the model left out.
FEW_WORDS = 3
# Each check has the model hear lines that stand together once or twice more, or what comes after a stuck line
# up to MAX_TRIES times, and Stop can wait for all of them. After so many in one window the lines stay as they
# are, but for a line nobody can have said.
MAX_CHECKS = 5
# A window longer than the model's 30 s is decoded in passes; each moves on at its last full segment,
# about 25 s of meeting speech. The streamer is called once per pass, without timestamps.
PASS_ADVANCE_S = 25.0
# The model counts in steps of 0.02 s and hears a longer window in passes of 30 s. With half a step left after
# a pass, asking for word times reads outside the pipeline's memory and ends the process.
MODEL_STEP = round(0.02 * SAMPLE_RATE)
# No word is said in less.
SHORTEST_WORD_S = 0.1
MODEL_FILES = (
    "openvino_encoder_model.xml",
    "openvino_encoder_model.bin",
    "openvino_decoder_model.xml",
    "openvino_decoder_model.bin",
    "openvino_tokenizer.xml",
    "openvino_tokenizer.bin",
    "openvino_detokenizer.xml",
    "openvino_detokenizer.bin",
    "config.json",
    "generation_config.json",
    "preprocessor_config.json",
)
_REPO_ID = re.compile(r"[\w-][\w.-]*/[\w.-]+")

# Size of the default model at its pinned revision (openvino_model_revision), all files: said before
# the first download, which only then lists the files with their sizes.
DEFAULT_MODEL_BYTES = 828_096_445
# snapshot_download's bars of the bytes written to disk and of the bytes received. The received ones
# move first: a file is put together on disk only once its first parts are here.
WRITTEN_BAR = "huggingface_hub.snapshot_download"
RECEIVED_BAR = "huggingface_hub.snapshot_download.transfer"
# Received bytes alone never look finished: they can be more than the files hold.
RECEIVED_MAX = 0.99
OFFLINE = (
    "The speech model is not on this PC yet, and downloads from Hugging Face are turned off on this PC "
    "by the HF_HUB_OFFLINE setting. Remove that setting (or set it to 0), then retry."
)
# Models seen complete in the cache, by repo id and revision: live-state polls check only until then.
_present: set[tuple[str, str | None]] = set()
_check_failed = False

PipelineFactory = Callable[[str, str, dict[str, str]], Any]
SpeechDetector = Callable[[np.ndarray], list[Region]]
FileKey = tuple[str, int, int]
ModelResolver = Callable[[str, str, Progress | None], str]


class RawSegment(NamedTuple):
    start: float
    end: float
    text: str
    words: list[SpokenWord]


class OpenVinoTranscriber:
    def __init__(
        self,
        settings: Settings,
        *,
        cache_dir: Path | None = None,
        pipeline_factory: PipelineFactory | None = None,
        speech_regions: SpeechDetector | None = None,
        resolve_model: ModelResolver | None = None,
    ) -> None:
        self._settings = settings
        self._cache_dir = cache_dir
        self._cleared = False
        self._pipeline_factory = pipeline_factory or _default_pipeline_factory
        self._speech_regions = speech_regions or silero_regions
        self._resolve_model = resolve_model or resolve_model_path
        self._lock = threading.RLock()
        self._model_path: str | None = None
        self._pipe: Any = None
        self._fell_back = False
        self._processor_only = False
        self._warned: set[str] = set()
        # Speech found while detecting the language, for the transcription of the same files after it.
        self._found: dict[FileKey, list[Region]] = {}
        self._streaming = True
        # Windows in a row that failed with word times and not without.
        self._refusals = 0
        self._download_progress: Progress | None = None
        self.device: str | None = None

    def model_presence(self) -> ModelPresence:
        return model_presence(self._settings)

    def download_model(self, on_progress: Progress | None = None) -> None:
        """Fetches the speech model now when it is not on this PC, instead of at the first transcription."""
        resolve_model_path(self._settings.openvino_model, self._settings.openvino_model_revision, on_progress)

    def prepare(self, on_progress: Progress | None = None) -> None:
        # The model is fetched only once speech needs it, so a silent meeting needs no download.
        with self._lock:
            self._download_progress = on_progress

    def use_processor(self) -> None:
        """No other device from now on, for one whose driver ends the whole process: no error comes back
        then to fall back on."""
        with self._lock:
            if self.device != FALLBACK_DEVICE:
                self._pipe, self.device = None, None
            self._processor_only = True

    def detect_meeting_language(self, paths: list[Path], known: Sequence[str] = ()) -> str:
        """The language heard across the tracks, in stretches from all of the recording."""
        self._start_call()
        self._found.clear()
        heard: list[list[tuple[np.ndarray, float]]] = []
        for path in paths:
            audio = load_track(path)
            if is_silent(audio):
                continue
            windows = self._found[file_key(path)] = self._windows(audio)
            heard.append(detection_samples(audio, windows))
        language = settle(self._hear(in_turn(heard), known), known) or self._settings.default_language
        log.info("meeting language %s from %d tracks", language, len(paths))
        return language

    def second_language(
        self, paths: list[Path], language: str, still_wanted: Callable[[], None], known: Sequence[str] = ()
    ) -> str | None:
        """The language that a part of the meeting seems to be in, when it is written in another one."""
        self._start_call()
        # One track at a time in memory: an hour of one is 230 MB.
        found: list[tuple[Path, list[Region]]] = []
        for path in paths:
            audio = load_track(path)
            if is_silent(audio):
                continue
            key = file_key(path)
            if key not in self._found:
                self._found[key] = self._windows(audio)
            found.append((path, language_stretches(self._found[key])))
        votes: list[dict[int, Vote]] = [{} for _ in found]
        picked = [longest_of_parts(stretches, OTHER_LANGUAGE_PARTS // len(found)) for _, stretches in found]
        passes = 0

        def hear(track: int, wanted: Iterable[int]) -> str | None:
            nonlocal passes
            path, stretches = found[track]
            audio = None
            for n in wanted:
                if n in votes[track] or not 0 <= n < len(stretches) or passes == OTHER_LANGUAGE_AT_MOST:
                    continue
                still_wanted()
                audio = load_track(path) if audio is None else audio
                start, end = stretches[n]
                passes += 1
                for vote in self._vote(stretch_audio(audio, (start, end)), end - start):
                    votes[track][n] = vote
                if other := second_language(votes, language, known):
                    return other
            return None

        def beside(track: int, step: int) -> list[int]:
            heard = {n: votes[track][n][0] for n in picked[track] if n in votes[track]}
            return [n + step for n, code in heard.items() if is_other_language(code, language)]

        # First all of the meeting, then what is beside a stretch in another language.
        rounds = (lambda t: picked[t], lambda t: beside(t, 1), lambda t: beside(t, -1))
        other = next((o for of in rounds for t in range(len(found)) if (o := hear(t, of(t)))), None)
        log.info("second language %s, from %d stretches", other, passes)
        return other

    def transcribe(
        self,
        audio_path: Path,
        track: Track,
        *,
        language: str | None = None,
        hotwords: list[str] | None = None,
        on_progress: Progress | None = None,
        start_s: float = 0.0,
    ) -> TrackTranscript:
        self._start_call()
        if start_s:
            audio, gain = load_rest(audio_path, start_s)
        else:
            audio, gain = load_track(audio_path), None
        fallback = normalize_language(language) if language else self._settings.default_language
        if is_silent(audio):
            return empty_transcript(track, fallback, on_progress)
        windows = self._found.pop(file_key(audio_path), None)
        if gain is not None:
            windows = self._raised_windows(audio, gain)
        elif windows is None:
            windows = self._windows(audio)
        if language is None:
            language = settle(self._hear(detection_samples(audio, windows))) or fallback
        language = normalize_language(language)
        if not windows:
            return empty_transcript(track, language, on_progress)

        duration = len(audio) / SAMPLE_RATE
        report = rising(on_progress) if on_progress else None
        at_position = (lambda seconds: report(seconds / duration)) if report else None
        raw = self._run(audio, windows, language, hotwords or [], at_position)
        segments = moved(collect_segments(raw, track, duration, report), round(start_s * 1000))
        log.info(
            "transcribed track %s: %d segments in %d windows, language %s",
            track,
            len(segments),
            len(windows),
            language,
        )
        return TrackTranscript(track=track, language=language, segments=segments)

    def live_language(
        self,
        tracks: list[tuple[np.ndarray, float]],
        speech_s: float,
        known: Sequence[str] = (),
        current: str | None = None,
        slow_pass_s: float | None = None,
    ) -> str | None:
        heard = [
            detection_samples(audio, self._raised_windows(audio, gain))
            for audio, gain in tracks
            if not is_silent(audio)
        ]
        samples = in_turn(heard)
        if not samples or sum(seconds for _, seconds in samples) < speech_s:
            return None
        # A first guess that the person has not used before is no more to be expected than any other.
        expected = [current] if current and (not known or current in known) else known
        votes = self._hear(samples, expected, slow_pass_s)
        return settle(votes, known, current) if votes else None

    def transcribe_next(
        self,
        audio: np.ndarray,
        track: Track,
        *,
        language: str | None,
        hotwords: list[str] | None = None,
        gain: float = 1.0,
        heard: float | None = None,
        on_model: Callable[[], None] | None = None,
    ) -> LivePiece:
        """The first stretch of speech that has ended, or, when somebody talks on, its first lines: the
        last line is left for the next call, since a cut may have fallen inside it. That is also how
        the model itself moves on through long audio, so the text is the same as afterwards.
        What is left, or a stretch too short to be finished, are the newest words."""
        duration = len(audio) / SAMPLE_RATE
        windows = [] if is_silent(audio) else self._raised_windows(audio, gain)
        if not windows:
            return LivePiece([], max(0.0, duration - LIVE_TAIL_S), transcribed=False)
        start, end = windows[0]
        talks_on = end - start > MAX_WINDOW_S
        # Speech that follows within the gap would have joined this window.
        ended = len(windows) > 1 or duration - end >= MAX_GAP_S
        finished = talks_on or ended or end - start >= LIVE_CUT_S
        spoken = end = min(end, start + MAX_WINDOW_S)
        if not finished and (heard is None or spoken - max(heard, start) < LIVE_NEW_S):
            return LivePiece([], max(0.0, start - LIVE_TAIL_S), transcribed=False)
        if on_model:
            on_model()
        raw = list(self._run(audio, [(start, end)], language, hotwords or [], finished=finished))
        left: list[RawSegment] = []
        if not finished:
            raw, left, end = [], raw, start
        elif (talks_on or not ended) and len(raw) > 1 and raw[-1].start > start:
            raw, left, end = raw[:-1], raw[-1:], raw[-1].start
        return LivePiece(
            collect_segments(raw, track, duration, None),
            end if finished else max(0.0, start - LIVE_TAIL_S),
            transcribed=finished,
            # After a pause comes the next stretch, which is the next call's.
            newest=None if heard is None or ended else collect_segments(left, track, duration, None),
            newest_from=end,
            heard=spoken,
        )

    def _raised_windows(self, audio: np.ndarray, gain: float) -> list[Region]:
        regions = self._speech_regions(audio)
        if gain > 1.0:
            # Only voice detection hears the raised copy; the model levels its input itself. What was
            # found at the recorded level always stays.
            regions = regions + self._speech_regions(np.clip(audio * np.float32(gain), -1.0, 1.0))
        return plan_windows(regions, len(audio) / SAMPLE_RATE)

    def _start_call(self) -> None:
        with self._lock:
            self._warned.clear()
            self._streaming = True
            self._refusals = 0
            if self._fell_back:
                # A device that failed during the last call gets another chance.
                self._pipe, self.device, self._fell_back = None, None, False

    def _windows(self, audio: np.ndarray) -> list[Region]:
        self._fetch_model_early(audio)
        duration = len(audio) / SAMPLE_RATE
        gain = quiet_gain(audio)
        if gain > 1.0:
            log.info("quiet track: raised %.0f times to find the speech", gain)
        windows = self._raised_windows(audio, gain)
        log.info("speech windows: %.0f s of %.0f s", sum(e - s for s, e in windows), duration)
        return windows

    def _hear(
        self,
        samples: list[tuple[np.ndarray, float]],
        expected: Sequence[str] = (),
        slow_pass_s: float | None = None,
    ) -> list[Vote]:
        """The language of each stretch, until there is no doubt or none are left. When a pass takes longer
        than slow_pass_s, only as many as it takes for two to agree. For settle that is too few for a
        neighbour of the person's own language, so that waits for the finished transcript."""
        votes: list[Vote] = []
        slow = False
        samples = samples[:DETECT_AT_MOST]
        for sample in samples:
            began = time.perf_counter()
            votes += self._vote(*sample)
            slow = slow_pass_s is not None and time.perf_counter() - began > slow_pass_s
            languages = {language for language, _ in votes}
            no_surprise = slow or not expected or languages <= set(expected)
            if (
                len(languages) == 1
                and len(votes) >= (AGREEING_VOTES if no_surprise else NO_DOUBT_VOTES)
                and sum(seconds for _, seconds in votes) >= AGREEING_SPEECH_S
            ):
                return votes
        for audio, seconds in sorted(samples, key=lambda s: -s[1]):
            likeliest = settle(votes)
            if (
                slow
                or len(votes) >= DETECT_AT_MOST
                or likeliest is None
                or likeliest in expected
                or agree(votes, likeliest, least=NO_DOUBT_VOTES)
            ):
                break
            if seconds >= 2 * SHORTEST_HALF_S:
                for half in np.array_split(audio, 2):
                    votes += self._vote(half, seconds / 2)
        return votes

    def _vote(self, audio: np.ndarray, seconds: float) -> list[Vote]:
        # The language token comes before any text, so one new token is enough. With word times the engine
        # can crash on it, which ends the whole process, so they are off here.
        answer = self._generate(audio, {"task": "transcribe", "max_new_tokens": 1, "word_timestamps": False})
        language = language_code(answer.language)
        return [(language, seconds)] if language else []

    def _run(
        self,
        audio: np.ndarray,
        windows: list[Region],
        language: str | None,
        words: list[str],
        at_position: Callable[[float], None] | None = None,
        *,
        finished: bool = True,
    ) -> Iterator[RawSegment]:
        kwargs: dict[str, Any] = {"task": "transcribe", "return_timestamps": True}
        if language is not None:
            # Without one, the model guesses it from the sound of each window.
            kwargs["language"] = f"<|{normalize_language(language)}|>"
        hotwords = self._hotwords(words)
        if hotwords:
            # The pipeline refuses hotwords=None.
            kwargs["hotwords"] = hotwords
        for window in windows:
            lines = self._lines(audio, window, kwargs, at_position)
            if "hotwords" in kwargs and any(is_repetitive(line.text) for line in lines):
                # The model can get stuck repeating a listed word until the token limit.
                self._warn_once(
                    "loop", "openvino text repeated in a loop with the word list, window redone without it"
                )
                lines = self._lines(audio, window, without_words(kwargs), at_position)
            elif "hotwords" in kwargs:
                lines = self._without_invented(lines, audio, window, kwargs, at_position)
            lines = self._without_loops(lines, audio, window, kwargs, at_position)
            lines = self._without_repeats(lines, audio, window, kwargs, at_position)
            if finished:
                lines = self._with_lost_talk(lines, audio, window, kwargs, at_position)
            yield from without_afterword(lines, window, len(audio) / SAMPLE_RATE)

    def _lines(
        self,
        audio: np.ndarray,
        window: Region,
        kwargs: dict[str, Any],
        at_position: Callable[[float], None] | None,
    ) -> list[RawSegment]:
        sound = whole_steps(window_audio(audio, window))
        # A window of one pass is reported by its chunks; only longer ones need the streamer.
        long = len(sound) > round(MAX_WINDOW_S * SAMPLE_RATE)
        passes = PassCounter(window, at_position) if at_position and long else None
        answer = self._generate(sound, kwargs, passes)
        chunks, words = answer.chunks or [], getattr(answer, "words", None) or []
        spans = map_chunks([(c.start_ts, c.end_ts) for c in chunks], window)
        times = map_chunks([(w.start_ts, w.end_ts) for w in words], window)
        spoken = [(w.word, *time) for w, time in zip(words, times, strict=True)]
        per_line = words_per_line([c.text for c in chunks], spoken)
        return [
            RawSegment(start, end, chunk.text, said)
            for chunk, (start, end), said in zip(chunks, spans, per_line, strict=True)
        ]

    def _without_invented(
        self,
        lines: list[RawSegment],
        audio: np.ndarray,
        window: Region,
        kwargs: dict[str, Any],
        at_position: Callable[[float], None] | None,
    ) -> list[RawSegment]:
        """The lines, with the talk itself instead of listed words that nobody said.

        For sound the model cannot make out, such as talk under loud music, it answers with the word list or
        a piece of it. With the list turned around and another word in it that answer changes, while words
        that were said stay. When it changes, the stretch is written without the list."""
        hotwords = kwargs["hotwords"]
        turned = ", ".join([*hotwords.split(", ")[::-1], EXTRA_WORD])
        runs = [list(run) for _, run in groupby(lines, lambda line: only_listed_words(line.text, hotwords))]
        kept: list[RawSegment] = []
        checks = 0
        for at, run in enumerate(runs):
            before = runs[at - 1][-1] if at else None
            after = runs[at + 1][0] if at + 1 < len(runs) else None
            # From the line before to the line after, since talk that was lost has no line.
            start = min(before.end, run[0].start) if before else window[0]
            end = after.start if after else window[1]
            if (
                only_listed_words(run[0].text, hotwords)
                and end - start >= SHORTEST_STRETCH_S
                and checks < MAX_CHECKS
            ):
                checks += 1
                near = max(start - LINE_TIME_OFF_S, window[0]), min(end + LINE_TIME_OFF_S, window[1])
                again = self._lines(audio, near, kwargs | {"hotwords": turned}, at_position)
                around = before.text if before else "", after.text if after else ""
                if not is_said_again(all_words(run), again, turned, *around):
                    self._warn_once("listed", "openvino wrote listed words that nobody said, written again")
                    run = self._lines(audio, (start, end), without_words(kwargs), at_position)
            kept += run
        return kept

    def _without_loops(
        self,
        lines: list[RawSegment],
        audio: np.ndarray,
        window: Region,
        kwargs: dict[str, Any],
        at_position: Callable[[float], None] | None,
    ) -> list[RawSegment]:
        """The lines, with the talk itself instead of the same words over and over within one of them.

        A model that is stuck in a line writes until it may write no more, and what was said until the next
        line is lost. So that is heard once more, from where the words come again. When somebody can have
        said them that often, the line stays unless the model now hears something else."""
        kept: list[RawSegment] = []
        stuck = 0
        for at, line in enumerate(lines):
            before = said_before_a_loop(line.text)
            if before is None:
                kept.append(line)
                continue
            stuck += 1
            after = lines[at + 1] if at + 1 < len(lines) else None
            # A line that the model never ended gets the end of the window, which can be minutes later.
            end = min(line.end, after.start if after else line.end, line.start + MAX_WINDOW_S)
            rest = time_after(line, before), after.start if after else window[1]
            again, stuck_again = [], True
            if stuck <= MAX_CHECKS:
                again, stuck_again = self._past_loops(audio, rest, before, kwargs, at_position)
            known = f"{line.text} {after.text}" if after else line.text
            # What a stuck model writes is no reason to take words away that somebody can have said.
            other_words = not stuck_again and says_more(again, known)
            if can_be_said(line.text, end - line.start) and not other_words:
                kept.append(line)
                continue
            self._warn_once("loop inside", "openvino got stuck in a line, the rest of it written again")
            kept += [until(line, before), *again]
        return kept

    def _past_loops(
        self,
        audio: np.ndarray,
        part: Region,
        said: str,
        kwargs: dict[str, Any],
        at_position: Callable[[float], None] | None,
    ) -> tuple[list[RawSegment], bool]:
        """The lines of this part, after the line that had these words before it got stuck, and whether the
        model got stuck again. What comes after such a place is heard again, a few times."""
        begin, end = part
        kept: list[RawSegment] = []
        tries = 0
        stuck = False
        while tries < MAX_TRIES and end - begin >= SHORTEST_STRETCH_S:
            tries += 1
            for line in self._lines(audio, (begin, end), without_words(kwargs), at_position):
                before = said_before_a_loop(line.text)
                if before is None or is_short_and_can_be_said(line):
                    kept.append(line)
                    continue
                stuck = True
                # The same words once more are of the same place.
                if words_in(before) != words_in(said):
                    kept.append(until(line, before))
                said = before
                later = max(time_after(line, before), begin + LOOP_STEP_S)
                if tries < MAX_TRIES and end - later >= SHORTEST_STRETCH_S:
                    begin = later
                    break
                # Without another try, what the model wrote after it is all there is.
            else:
                break
        return kept, stuck

    def _without_repeats(
        self,
        lines: list[RawSegment],
        audio: np.ndarray,
        window: Region,
        kwargs: dict[str, Any],
        at_position: Callable[[float], None] | None,
    ) -> list[RawSegment]:
        """The lines, with the talk itself instead of one line over and over.

        The model can get stuck on a line and write it again and again while other things are said. That part
        is heard once more, from the first repeat to the next other line. When that gives hardly anything
        else, somebody said it so often, or the model can do no better, and the lines stay."""
        runs = [list(run) for _, run in groupby(lines, lambda line: words_in(line.text))]
        kept: list[RawSegment] = []
        checks = 0
        for at, run in enumerate(runs):
            after = runs[at + 1][0] if at + 1 < len(runs) else None
            end = after.start if after else window[1]
            # What stands in the last moment of a window after such lines is made up too.
            to_the_end = window[1] - end < SHORTEST_STRETCH_S
            if to_the_end:
                end = window[1]
            if (
                len(run) >= STUCK_LINES
                and words_in(run[0].text)
                and end - run[1].start >= SHORTEST_STRETCH_S
                and checks < MAX_CHECKS
            ):
                checks += 1
                again = self._lines(audio, (run[1].start, end), without_words(kwargs), at_position)
                # The next line can begin before its time, and is not lost.
                known = run[0].text if to_the_end or not after else f"{run[0].text} {after.text}"
                if says_more(again, known):
                    self._warn_once("stuck", "openvino wrote one line over and over, that part written again")
                    # Two lines that begin together are of the same sound.
                    kept += (run[:1] if run[0].start < run[1].start else []) + again
                    if to_the_end:
                        break
                    continue
            kept += run
        return kept

    def _with_lost_talk(
        self,
        lines: list[RawSegment],
        audio: np.ndarray,
        window: Region,
        kwargs: dict[str, Any],
        at_position: Callable[[float], None] | None,
    ) -> list[RawSegment]:
        """The lines, and the talk that the model left out.

        It can write one short sentence, or only dots, for half a minute in which much was said. No line tells
        about it, but there is speech without a word."""
        if not any(line.words for line in lines):
            return lines
        looked_until = window[0]
        for _ in range(MAX_CHECKS):
            close = [with_words_together(line) for line in lines]
            silent = (part for part in wordless(close, window) if part[0] >= looked_until)
            part = next((part for part in silent if self._talk_in(audio, part) >= LOST_TALK_S), None)
            if part is None:
                break
            found = self._heard_twice(close, audio, window, part, kwargs, at_position)
            if found:
                self._warn_once("lost", "openvino left out what was said, that part written again")
                lines = put_in(lines, found, part)
            looked_until = found[-1].end if found else part[1]
        return lines

    def _heard_twice(
        self,
        lines: list[RawSegment],
        audio: np.ndarray,
        window: Region,
        part: Region,
        kwargs: dict[str, Any],
        at_position: Callable[[float], None] | None,
    ) -> list[RawSegment]:
        """What is said in this part. The model often hears from one starting point what it leaves out from
        another, and makes up words too, but not the same ones twice. After two times without any it is
        most likely no talk."""
        words = [word for line in lines for word in line.words if words_in(word[0])]
        spoken = [when_said(word) for word in words]
        begin, stop = part[0] - NEAR_S, part[1] + NEAR_S
        known = " ".join(word[0] for word in words if word[2] > begin and word[1] < stop)
        said_before = words_in(" ".join(word[0] for word in words if word[2] <= part[0]))
        heard: list[list[RawSegment]] = []
        tried: set[Region] = set()
        for before, after in OTHER_STARTS_S:
            start = min((at for at, _ in spoken if part[0] - before <= at < part[0]), default=part[0])
            end = max((at for _, at in spoken if part[1] < at <= part[1] + after), default=part[1])
            around = max(start, window[0]), min(end, window[1], start + MAX_WINDOW_S)
            if around in tried:
                continue
            tried.add(around)
            again = said_in(self._lines(audio, around, without_words(kwargs), at_position), part)
            again = without_first(again, said_before[-1:])
            if not is_other_talk(again, known):
                if not heard and len(tried) > 1:
                    break
                continue
            alike = [other for other in heard if is_alike(again, other)]
            if alike:
                return max(again, *alike, key=lambda found: len(all_words(found)))
            heard.append(again)
        return []

    def _talk_in(self, audio: np.ndarray, part: Region) -> float:
        """How many seconds of this part are speech."""
        return sum(end - start for start, end in self._speech_regions(window_audio(audio, part)))

    def _hotwords(self, words: list[str]) -> str | None:
        words = unique_words(words)
        if not words:
            return None
        with self._lock:
            tokenizer = self._pipeline().get_tokenizer()
            kept: list[str] = []
            for word in words:
                if token_count(tokenizer, ", ".join([*kept, word])) > HOTWORD_TOKENS:
                    break
                kept.append(word)
        if len(kept) < len(words):
            log.info("hotwords: kept %d of %d (token limit)", len(kept), len(words))
        return ", ".join(kept) or None

    def _generate(
        self, audio: np.ndarray, kwargs: dict[str, Any], passes: "PassCounter | None" = None
    ) -> Any:
        with self._lock:
            pipe = self._pipeline()
            if passes is not None and self._streaming:
                passes.restart()
                try:
                    result = self._ask(pipe, audio, kwargs, passes)
                except Exception as exc:
                    passes.raise_error()
                    # The pipeline documents its streamer for short audio only; a version that refuses
                    # it must not cost the transcript, so the same call goes on below without one.
                    self._streaming = False
                    self._warn_once(
                        "streamer",
                        "openvino failed with progress reporting (%s), going on without it",
                        type(exc).__name__,
                    )
                else:
                    passes.raise_error()
                    return result
            try:
                return self._ask(pipe, audio, kwargs)
            except Exception as exc:
                error = exc
            if "hotwords" in kwargs:
                # Dropped for the rest of the track: a list the model refuses fails every window.
                del kwargs["hotwords"]
                self._warn_once(
                    "hotwords",
                    "openvino failed with the word list (%s), going on without it",
                    type(error).__name__,
                )
                try:
                    return self._ask(pipe, audio, kwargs)
                except Exception as exc:
                    error = exc
            return self._retry_on_cpu(audio, kwargs, error)

    def _ask(
        self, pipe: Any, audio: np.ndarray, kwargs: dict[str, Any], passes: "PassCounter | None" = None
    ) -> Any:
        """One run of the model, with the time of each word when it can: a model or a device that cannot
        must not cost the transcript."""
        more = {} if passes is None else {"streamer": passes}
        if self._refusals >= WORD_TIME_REFUSALS or not kwargs.get("return_timestamps"):
            return pipe.generate(audio, **kwargs, **more)
        try:
            answer = pipe.generate(audio, word_timestamps=True, **kwargs, **more)
        except Exception as exc:
            if passes is not None:
                if passes.failed:
                    raise
                passes.restart()
            answer = pipe.generate(audio, **kwargs, **more)
            self._refusals += 1
            self._warn_once(
                "word times",
                "openvino failed with word times (%s), going on without them",
                type(exc).__name__,
            )
        else:
            self._refusals = 0
        return answer

    def _retry_on_cpu(self, audio: np.ndarray, kwargs: dict[str, Any], error: Exception) -> Any:
        failed = self.device
        # A pipeline that failed during a run (driver reset, out of memory) is not used again.
        self._pipe = None
        if failed is None or failed.upper() == FALLBACK_DEVICE:
            raise error
        log.warning(
            "openvino run on %s failed (%s), window again on %s",
            failed,
            type(error).__name__,
            FALLBACK_DEVICE,
        )
        assert self._model_path is not None
        self._refusals = 0
        self._pipe = self._load(self._model_path, FALLBACK_DEVICE)
        self.device, self._fell_back = FALLBACK_DEVICE, True
        try:
            return self._ask(self._pipe, audio, kwargs)
        except Exception:
            self._pipe = None
            raise

    def _warn_once(self, key: str, message: str, *args: Any) -> None:
        if key not in self._warned:
            self._warned.add(key)
            log.warning(message, *args)

    def _pipeline(self) -> Any:
        with self._lock:
            if self._pipe is None:
                self._refusals = 0
                self._pipe, self.device = self._compile(self._fetch_model())
            return self._pipe

    def _fetch_model_early(self, audio: np.ndarray) -> None:
        """Voice detection takes a while on a long recording. When the model still has to be downloaded
        and the start already has speech in it, the download comes first, so it is seen to move."""
        if self._model_path is None and not self.model_presence().present:
            if self._speech_regions(audio[: round(EARLY_SPEECH_S * SAMPLE_RATE)]):
                self._fetch_model()

    def _fetch_model(self) -> str:
        with self._lock:
            if self._model_path is None:
                self._model_path = self._resolve_model(
                    self._settings.openvino_model,
                    self._settings.openvino_model_revision,
                    self._download_progress,
                )
                self._download_progress = None
            return self._model_path

    def _load(self, path: str, device: str) -> Any:
        properties = {}
        folder = None
        if self._cache_dir is not None:
            # Compiled-model cache: later GPU loads take about 1 s instead of 4 s.
            folder = self._cache_dir / compiled_folder_name()
            folder.mkdir(parents=True, exist_ok=True)
            properties["CACHE_DIR"] = str(folder)
            # Without the weights, which are in the model already: a few MB instead of all of it again.
            properties["CACHE_MODE"] = "OPTIMIZE_SIZE"
        if device.upper() == FALLBACK_DEVICE and os.environ.get(ENV_PLAIN_CPU):
            # Slower on some processors, so only after a crash: without the newest instructions (BF16, FP16).
            properties["INFERENCE_PRECISION_HINT"] = "f32"
        pipe = self._pipeline_factory(path, device, properties)
        if folder is not None and not self._cleared:
            self._cleared = True
            remove_old_compiled(folder)
        return pipe

    def _compile(self, path: str) -> tuple[Any, str]:
        device = FALLBACK_DEVICE if self._processor_only else self._settings.openvino_device.strip()
        device = device or FALLBACK_DEVICE
        log.info("loading openvino speech model on %s", device)
        try:
            return self._load(path, device), device
        except TranscriberUnavailableError:
            raise
        except Exception as exc:
            if device.upper() == FALLBACK_DEVICE:
                raise
            log.warning(
                "openvino model could not be loaded on %s (%s), using %s",
                device,
                type(exc).__name__,
                FALLBACK_DEVICE,
            )
        return self._load(path, FALLBACK_DEVICE), FALLBACK_DEVICE


def compiled_folder_name() -> str:
    """A folder for each version of OpenVINO, which never uses what another one compiled and leaves it there.
    A model compiled with its weights has the same file name as one without, so those can't share a folder."""
    try:
        version = metadata.version("openvino")
    except metadata.PackageNotFoundError:
        version = "unknown"
    return f"openvino-{version}"


def remove_old_compiled(current: Path) -> None:
    """Deletes what earlier versions of the app compiled, beside the current folder. Best effort: a file
    that is in use stays until the next start."""
    try:
        beside = [p for p in current.parent.iterdir() if p != current and not p.is_symlink()]
        folders = [p for p in beside if p.name.startswith("openvino-") and p.is_dir()]
        old = [p for p in beside if p.is_file()] + [p for f in folders for p in f.iterdir() if p.is_file()]
    except OSError as exc:
        log.warning("old compiled speech models not looked for (%s)", type(exc).__name__)
        return
    freed = failed = 0
    for path in old:
        if path.suffix not in COMPILED_FILES:
            continue
        try:
            size = path.stat().st_size
            path.unlink()
            freed += size
        except OSError:
            failed += 1
    for folder in folders:
        with contextlib.suppress(OSError):
            folder.rmdir()
    if freed or failed:
        log.info("old compiled speech models removed: %d MB, %d files still in use", freed // 10**6, failed)


class PassCounter:
    """The pipeline's streamer for one long window: each call means one more pass decoded, so the
    track position moves on. Errors from reporting are kept for after the call, since raising inside
    the pipeline would look like a device failure; the answer True ends the call at once."""

    def __init__(self, window: Region, at_position: Callable[[float], None]) -> None:
        self._window = window
        self._at_position = at_position
        self._passes = 0
        self._error: Exception | None = None

    @property
    def failed(self) -> bool:
        return self._error is not None

    def restart(self) -> None:
        self._passes = 0

    def __call__(self, _text: str) -> bool:
        if self._error is not None:
            return True
        self._passes += 1
        start, end = self._window
        try:
            self._at_position(min(start + self._passes * PASS_ADVANCE_S, end))
        except Exception as exc:
            self._error = exc
        return self._error is not None

    def raise_error(self) -> None:
        if self._error is not None:
            error, self._error = self._error, None
            raise error


def rising(on_progress: Progress) -> Progress:
    """Passes on only values above the last one, so two sources of progress never step back."""
    done = 0.0

    def report(fraction: float) -> None:
        nonlocal done
        if fraction > done:
            done = fraction
            on_progress(fraction)

    return report


def file_key(path: Path) -> FileKey:
    stat = Path(path).stat()
    return str(path), stat.st_mtime_ns, stat.st_size


def detection_samples(audio: np.ndarray, windows: list[Region]) -> list[tuple[np.ndarray, float]]:
    """The audio of some windows and how long each window is, to detect the language from: the longest one
    of each part of the track, as what is said at its start may be only a greeting."""
    # Longer audio with one new token never finishes: the pipeline cannot move past its first 30 s.
    most = round(MAX_WINDOW_S * SAMPLE_RATE)
    parts = min(DETECT_WINDOWS, len(windows))
    ends = [round(i * len(windows) / parts) for i in range(parts + 1)] if parts else []
    chosen = [max(windows[a:b], key=lambda w: w[1] - w[0]) for a, b in pairwise(ends)]
    return [(window_audio(audio, w)[:most], min(w[1] - w[0], MAX_WINDOW_S)) for w in chosen]


def language_stretches(windows: list[Region]) -> list[Region]:
    """The speech in stretches that are long enough to tell a language from. A window can be as long as the
    meeting when nobody pauses, and one window alone is cut in two, so that there are two to agree."""
    least = 2 if len(windows) == 1 else 1
    found = []
    for start, end in windows:
        count = max(least, ceil((end - start) / MAX_WINDOW_S))
        size = (end - start) / count
        if size >= SHORTEST_HALF_S:
            found += [(start + i * size, start + (i + 1) * size) for i in range(count)]
    return found


def longest_of_parts(stretches: list[Region], parts: int) -> list[int]:
    """The number of the longest stretch in each part of the track."""
    parts = min(parts, len(stretches))
    ends = [round(i * len(stretches) / parts) for i in range(parts + 1)] if parts else []
    return [max(range(a, b), key=lambda n: stretches[n][1] - stretches[n][0]) for a, b in pairwise(ends)]


def stretch_audio(audio: np.ndarray, stretch: Region) -> np.ndarray:
    # Longer audio never finishes, see detection_samples.
    return window_audio(audio, stretch)[: round(MAX_WINDOW_S * SAMPLE_RATE)]


def in_turn(heard: list[list[tuple[np.ndarray, float]]]) -> list[tuple[np.ndarray, float]]:
    """The tracks' samples in turn, so that both are heard before detection can end early."""
    return [sample for turn in zip_longest(*heard) for sample in turn if sample]


def window_audio(audio: np.ndarray, window: Region) -> np.ndarray:
    return audio[round(window[0] * SAMPLE_RATE) : round(window[1] * SAMPLE_RATE)]


def whole_steps(audio: np.ndarray) -> np.ndarray:
    return audio[: len(audio) // MODEL_STEP * MODEL_STEP]


def without_afterword(lines: list[RawSegment], window: Region, duration_s: float) -> list[RawSegment]:
    """The lines, without one that the model made up for the last moment of a longer window: its last pass
    can have next to nothing left to hear."""
    # Rounded, as a window cut at 30 s can come out a hair longer.
    if round(window[1] - window[0], 3) <= MAX_WINDOW_S:
        return lines
    # Voice detection adds silence behind the last word. Speech that runs to the end of the recording can have
    # none, so little is left out there: better a made-up line than a last word lost.
    silence_s = SPEECH_PAD_MS / 1000 if window[1] < duration_s else SHORTEST_WORD_S
    # The times of the words tell: the line's own start can be a second late.
    kept = [line for line in lines if not line.words or window[1] - line.words[0][1] > silence_s]
    if len(kept) < len(lines):
        log.info("openvino wrote a line after the last word, left out")
    return kept


def language_code(raw: str | None) -> str:
    """OpenVINO reports "no"; a language token such as "<|no|>" is accepted too."""
    code = (raw or "").strip().removeprefix("<|").removesuffix("|>")
    return normalize_language(code) if code else ""


def token_count(tokenizer: Any, text: str) -> int:
    return int(tokenizer.encode(text, add_special_tokens=False).input_ids.data.shape[-1])


def is_short_and_can_be_said(line: RawSegment) -> bool:
    return len(line.text) <= MOST_SAID and can_be_said(line.text, line.end - line.start)


def until(line: RawSegment, text: str) -> RawSegment:
    """The line with only this start of its text."""
    return RawSegment(line.start, time_after(line, text), text, words_until(line, text))


def words_until(line: RawSegment, text: str) -> list[SpokenWord]:
    words, length = [], 0
    for word in line.words:
        length += len(word[0])
        if length > len(text):
            break
        words.append(word)
    return words


def time_after(line: RawSegment, text: str) -> float:
    """When the words after this start of the line begin. A line that the model got stuck in can have no word
    times, or times that all stand still. Then it is a guess."""
    said = words_until(line, text)
    if len(said) < len(line.words):
        begin = line.words[len(said)][1]
        if len(text) <= (begin - line.start) * FASTEST_TALK:
            return begin
    return min(line.start + len(text) / LETTERS_PER_S, line.end)


def when_said(word: SpokenWord) -> Region:
    """The model counts a pause before a word as part of it."""
    return max(word[1], word[2] - LONGEST_WORD_S), word[2]


def with_words_together(line: RawSegment) -> RawSegment:
    """The model can count talk that it left out as part of the line after it or before it. The first or last
    words of that line then stand on the other side of the talk. Here they are next to the others."""
    times = [when_said(word) for word in line.words]
    for at, ((_, end), (start, _)) in enumerate(pairwise(times), 1):
        if start - end < LOST_TALK_S:
            continue
        first, last = line.words[:at], line.words[at:]
        if len(first) <= min(FEW_WORDS, len(last)):
            words = [*((text, start, start) for text, _, _ in first), *last]
            return with_words_together(line._replace(start=start, words=words))
        if len(last) <= FEW_WORDS:
            return line._replace(end=end, words=[*first, *((text, end, end) for text, _, _ in last)])
    return line


def wordless(lines: list[RawSegment], window: Region) -> list[Region]:
    """Where no word is written for LOST_TALK_S or more. A line without word times counts as full."""
    parts = []
    until = window[0]
    for line in lines:
        times = [when_said(word) for word in line.words if words_in(word[0])] if line.words else [line[:2]]
        for start, end in times:
            if start - until >= LOST_TALK_S:
                parts.append((until, start))
            until = max(until, end)
    return [*parts, (until, window[1])] if window[1] - until >= LOST_TALK_S else parts


def said_in(lines: list[RawSegment], part: Region) -> list[RawSegment]:
    """The lines with only the words of this part."""

    def is_inside(word: SpokenWord) -> bool:
        return part[0] < sum(when_said(word)) / 2 < part[1]

    cut = (with_words(line, [word for word in line.words if is_inside(word)]) for line in lines)
    return [line for line in cut if words_in(line.text)]


def without_first(lines: list[RawSegment], word: list[str]) -> list[RawSegment]:
    """The lines without this word at their start: the end of a word before them can be heard as one more."""
    if not lines or not word or words_in(lines[0].words[0][0]) != word:
        return lines
    first = with_words(lines[0], lines[0].words[1:])
    return [first, *lines[1:]] if words_in(first.text) else lines[1:]


def with_words(line: RawSegment, words: list[SpokenWord]) -> RawSegment:
    if words == line.words:
        return line
    text = "".join(word[0] for word in words)
    return RawSegment(when_said(words[0])[0], words[-1][2], text, words) if words else line._replace(text="")


def put_in(lines: list[RawSegment], found: list[RawSegment], part: Region) -> list[RawSegment]:
    """The lines with what was found in this part, where they had no word. A line around it is cut in two."""
    before, after = [], []
    for line in lines:
        if line.end <= part[0]:
            before.append(line)
            continue
        if line.start < part[1]:
            line = with_words_together(line)
        first = [word for word in line.words if word[2] <= part[0]]
        rest = line.words[len(first) :]
        if first:
            before.append(with_words(line, first)._replace(start=line.start, end=part[0]))
        if rest or not line.words:
            after.append(with_words(line, rest)._replace(end=line.end) if first else line)
    return [line for line in [*before, *found, *after] if words_in(line.text)]


def is_alike(lines: list[RawSegment], others: list[RawSegment]) -> bool:
    """Whether half of the words are the same."""
    said, other = set(all_words(lines)), set(all_words(others))
    return 2 * len(said & other) >= max(len(said), len(other))


def says_more(lines: list[RawSegment], known: str) -> bool:
    """Whether the lines have NEW_WORDS words or more that the known text lacks, and nothing over and over."""
    return len(set(real_words(lines)) - set(words_in(known))) >= NEW_WORDS and not is_over_and_over(lines)


def is_other_talk(lines: list[RawSegment], known: str) -> bool:
    """Whether the lines have NEW_WORDS words or more, of which half are new, and nothing over and over."""
    said = real_words(lines)
    new = set(said) - set(words_in(known))
    return len(said) >= NEW_WORDS and 2 * len(new) >= len(set(said)) and not is_over_and_over(lines)


def real_words(lines: list[RawSegment]) -> list[str]:
    """Their words without credits that the model makes up, which are left out of the transcript later."""
    return all_words([line for line in lines if not is_invented_credit(line.text)])


def is_over_and_over(lines: list[RawSegment]) -> bool:
    """Whether a line, or a few words within a line, come again and again."""
    texts = [words_in(line.text) for line in lines if not is_invented_credit(line.text)]
    over_and_over = any(said and len(list(run)) >= STUCK_LINES for said, run in groupby(texts))
    return over_and_over or any(is_repetitive(line.text) for line in lines)


def without_words(kwargs: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in kwargs.items() if key != "hotwords"}


def all_words(lines: list[RawSegment]) -> list[str]:
    return words_in(" ".join(line.text for line in lines))


def only_listed_words(line: str, hotwords: str) -> bool:
    said = words_in(line)
    return bool(said) and set(said) <= set(words_in(hotwords))


def is_said_again(
    said: list[str], again: list[RawSegment], hotwords: str, before: str, after: str
) -> bool:
    """Whether the other answer has these words too: as lines of only listed words, or in one line with the
    end of the line before them or the start of the line after them."""
    last, first = words_in(before)[-1:], words_in(after)[:1]
    joined = ([[*last, *said]] if last else []) + ([[*said, *first]] if first else [])
    for listed, run in groupby(again, lambda line: only_listed_words(line.text, hotwords)):
        words = all_words(list(run))
        if words == said:
            return True
        made_up = listed or EXTRA_WORD in words
        if not made_up and any(words[at : at + len(j)] == j for j in joined for at in range(len(words))):
            return True
    return False


def silero_regions(audio: np.ndarray) -> list[Region]:
    """Where there is speech, in the sound as it is and with the bass that a phone leaves out."""
    options = SpeechOptions(min_silence_ms=MIN_SILENCE_MS, speech_pad_ms=SPEECH_PAD_MS)
    return clean_regions(
        [
            (start / SAMPLE_RATE, end / SAMPLE_RATE)
            for sound in (audio, with_bass(audio))
            for start, end in speech_timestamps(speech_probabilities(sound), len(sound), options, SAMPLE_RATE)
        ],
        len(audio) / SAMPLE_RATE,
    )


def is_repo_id(value: str) -> bool:
    """owner/name, and not something that looks like or is a local path."""
    return (
        bool(_REPO_ID.fullmatch(value))
        and all(part.strip(".") for part in value.split("/"))
        and not Path(value).exists()
    )


def missing_model_files(folder: Path) -> list[str]:
    return [name for name in MODEL_FILES if not (folder / name).is_file()]


def model_presence(settings: Settings) -> ModelPresence:
    global _check_failed
    name = settings.openvino_model.strip()
    if not is_repo_id(name):
        # A model folder is checked when it is used.
        return ModelPresence(present=True)
    revision = settings.openvino_model_revision.strip() or None
    if (name, revision) in _present:
        return ModelPresence(present=True)
    try:
        if _cached_model(name, revision) is not None:
            _present.add((name, revision))
            return ModelPresence(present=True)
    except ImportError:
        # The transcribe step says what to install.
        return ModelPresence(present=True)
    except Exception as exc:
        if not _check_failed:
            _check_failed = True
            log.warning("speech model cache could not be checked (%s)", type(exc).__name__)
        return ModelPresence(present=True)
    default = Settings()
    known = (name, revision) == (default.openvino_model, default.openvino_model_revision)
    return ModelPresence(present=False, download_bytes=DEFAULT_MODEL_BYTES if known else None)


def resolve_model_path(name: str, revision: str = "", on_progress: Progress | None = None) -> str:
    name = name.strip()
    if is_repo_id(name):
        return _hub_model(name, revision.strip() or None, on_progress)
    folder = Path(name).expanduser()
    if not name or not folder.is_dir():
        raise TranscriberUnavailableError(
            "The openvino_model setting is neither a model folder on this PC nor a Hugging Face "
            "repo id (owner/name)."
        )
    missing = missing_model_files(folder)
    if missing:
        raise TranscriberUnavailableError(f"The openvino_model folder lacks {', '.join(missing[:3])}.")
    return str(folder)


def _cached_model(repo_id: str, revision: str | None) -> str | None:
    from huggingface_hub import snapshot_download
    from huggingface_hub.errors import LocalEntryNotFoundError

    try:
        path = snapshot_download(repo_id, revision=revision, local_files_only=True)
    except LocalEntryNotFoundError:
        return None
    # The hub only checks a cached snapshot when it also cached the file list.
    return None if missing_model_files(Path(path)) else path


def _hub_model(repo_id: str, revision: str | None, on_progress: Progress | None = None) -> str:
    try:
        from huggingface_hub import snapshot_download
    except ImportError as exc:
        raise TranscriberUnavailableError(openvino_missing()) from exc
    label = f"{repo_id} at {revision}" if revision else repo_id
    path = _cached_model(repo_id, revision)
    if path is not None:
        return path
    if _offline():
        raise TranscriberUnavailableError(OFFLINE)
    log.info("downloading speech model %s", label)
    bar_base = _bar_base(snapshot_download) if on_progress else None
    progress = DownloadProgress(on_progress) if on_progress and bar_base else None
    try:
        if progress is not None and bar_base is not None:
            bar = progress.bar_class(bar_base)
            try:
                files = snapshot_download(repo_id, revision=revision, dry_run=True, tqdm_class=bar)
            except TypeError:
                log.info("speech model download without byte progress: the dry run was refused")
                progress = None
            else:
                progress.plan(files)
                path = snapshot_download(repo_id, revision=revision, tqdm_class=bar)
        if progress is None:
            path = snapshot_download(repo_id, revision=revision)
    except Exception as exc:
        if progress is not None:
            progress.raise_error()
        log.warning("the speech model could not be downloaded: %s", _error_names(exc))
        raise TranscriberUnavailableError(download_failed(label, exc)) from exc
    if progress is not None:
        progress.raise_error()
    missing = missing_model_files(Path(path))
    if missing:
        raise TranscriberUnavailableError(
            f"The speech model {label} lacks {', '.join(missing[:3])}: not an OpenVINO Whisper model?"
        )
    if progress is not None:
        # Transcription progress starts again from 0 after the download's.
        progress.report_reset()
    return path


def _bar_base(snapshot_download: Callable[..., Any]) -> type | None:
    """The hub's tqdm class, when this version of snapshot_download can report bytes through it."""
    try:
        from huggingface_hub.utils import tqdm

        parameters = inspect.signature(snapshot_download).parameters
    except (ImportError, TypeError, ValueError):
        tqdm, parameters = None, {}
    if tqdm is None or not {"dry_run", "tqdm_class"} <= parameters.keys():
        log.info("speech model download without byte progress: this huggingface_hub cannot report it")
        return None
    return tqdm


def _offline() -> bool:
    try:
        from huggingface_hub import constants

        return bool(constants.is_offline_mode())
    except (ImportError, AttributeError):
        return False


def download_failed(label: str, error: Exception) -> str:
    if _caused_by(error, "OfflineModeIsEnabled"):
        return OFFLINE
    if _lost_connection(error):
        # The hub keeps each finished file in its cache; a file cut off is fetched again whole.
        return (
            "The speech model could not be downloaded: the connection to Hugging Face failed. Check the "
            "internet connection, then retry. Files that finished downloading are kept; an unfinished file "
            "starts again from the beginning."
        )
    return (
        f"Could not download the speech model {label}. Check the internet connection and retry; if it "
        "fails again, check the openvino_model and openvino_model_revision settings."
    )


def _causes(error: BaseException) -> Iterator[BaseException]:
    cause: BaseException | None = error
    while cause is not None:
        yield cause
        cause = cause.__cause__ or cause.__context__


def _error_names(error: BaseException) -> str:
    """For the log: the kinds of the error and of what caused it, without their texts."""
    return " from ".join(type(cause).__name__ for cause in _causes(error))


def _caused_by(error: BaseException, name: str) -> bool:
    return any(type(cause).__name__ == name for cause in _causes(error))


def _lost_connection(error: BaseException) -> bool:
    kinds: list[type[BaseException]] = [ConnectionError, TimeoutError]
    try:
        # Outside local_files_only, LocalEntryNotFoundError means the hub could not be reached.
        from huggingface_hub.errors import LocalEntryNotFoundError

        kinds.append(LocalEntryNotFoundError)
        from httpx2 import TransportError

        kinds.append(TransportError)
    except ImportError:
        pass
    return any(isinstance(cause, tuple(kinds)) for cause in _causes(error))


class DownloadProgress:
    """Bytes of the model on this PC over its whole size, from snapshot_download's own bars of bytes
    written and received, whichever is ahead. The library updates it from its download threads, so a
    reporting error is kept for after the call, as PassCounter does."""

    def __init__(self, report: Progress) -> None:
        self._report = report
        self._lock = threading.Lock()
        self._total = 0
        self._done = 0
        self._received = 0
        self._error: Exception | None = None

    def plan(self, files: Any) -> None:
        """From a dry run: the files already in the cache count as done."""
        sizes = [(f.file_size or 0, f.will_download) for f in files]
        with self._lock:
            self._total = sum(size for size, _ in sizes)
            self._done = sum(size for size, download in sizes if not download)
            self._received = self._done
            self._send()

    def add(self, count: float) -> None:
        with self._lock:
            # Negative when the library rolls back a part it fetches again.
            self._done += int(count)
            self._send()

    def receive(self, count: float) -> None:
        with self._lock:
            self._received += int(count)
            self._send()

    def _send(self) -> None:
        if self._error is not None or self._total <= 0:
            return
        try:
            written = min(max(self._done / self._total, 0.0), 1.0)
            self._report(max(written, min(self._received / self._total, RECEIVED_MAX)))
        except Exception as exc:
            self._error = exc

    def report_reset(self) -> None:
        if self._error is None:
            self._report(0.0)

    def raise_error(self) -> None:
        if self._error is not None:
            error, self._error = self._error, None
            raise error

    def bar_class(self, base: type) -> type:
        """A subclass of the hub's own tqdm, as snapshot_download's tqdm_class asks; it shows nothing."""
        counters = {WRITTEN_BAR: self.add, RECEIVED_BAR: self.receive}

        class Bar(base):  # type: ignore[misc, valid-type]
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                self._count = counters.get(kwargs.get("name"))
                kwargs["disable"] = True
                super().__init__(*args, **kwargs)

            def update(self, n: float | None = 1) -> bool | None:
                if self._count is not None and n:
                    self._count(n)
                return super().update(n)

        return Bar


def _default_pipeline_factory(path: str, device: str, properties: dict[str, str]) -> Any:
    # openvino_genai imports openvino, whose conversion tools send a usage event unless opted out.
    os.environ.setdefault("OPENVINO_TELEMETRY_OPTOUT", "1")
    try:
        import openvino_genai
    except ImportError as exc:
        raise TranscriberUnavailableError(openvino_missing()) from exc
    try:
        return openvino_genai.WhisperPipeline(path, device, word_timestamps=True, **properties)
    except Exception as exc:
        # Without word times on this device is better than with them on a slower one.
        pipeline = openvino_genai.WhisperPipeline(path, device, **properties)
        log.warning("openvino model loaded without word times (%s)", type(exc).__name__)
        return pipeline

"""The processing steps of a meeting. Each step is idempotent: after a crash it runs again from its start."""
import contextlib
import json
import logging
import re
import sqlite3
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import soundfile as sf

from meetingnotes import decisions, meeting_types, runtime, standups, store, usage
from meetingnotes.config import Settings
from meetingnotes.core import ask as ask_notes
from meetingnotes.core import compare as compare_notes
from meetingnotes.core import titles
from meetingnotes.core.action_items import meeting_date
from meetingnotes.core.language import names_another_language, normalize_language
from meetingnotes.core.merge import merge_tracks
from meetingnotes.core.prices import CallUsage
from meetingnotes.core.prompts import for_this_pc
from meetingnotes.core.speaker_names import SpeakerNames
from meetingnotes.core.speakers import (
    assign_speakers,
    cut_at_voices,
    drop_made_up_speakers,
    drop_minor_speakers,
    echoed_voices,
    fill_gaps,
    final_labels,
    labelled,
    own_voice,
    rows_of_one_line,
    without_echo,
)
from meetingnotes.core.summarize import describe_meeting
from meetingnotes.core.summarize import summarize as summarize_segments
from meetingnotes.core.summary_lines import plain_hyphens
from meetingnotes.core.word_times import without_words_heard_twice
from meetingnotes.engines import EngineWaits
from meetingnotes.models import (
    ASK_STEP,
    COMPARE_STEP,
    ME_LABEL,
    OTHERS_LABEL,
    Job,
    Meeting,
    Segment,
    Track,
)
from meetingnotes.ports import (
    Diarizer,
    FetchedDiarizer,
    HeavyEngine,
    LiveTranscriber,
    Progress,
    SpeakerTurn,
    SummaryEngine,
    TrackTranscript,
    Transcriber,
    TwoLanguageTranscriber,
    WholeMeetingTranscriber,
)

log = logging.getLogger(__name__)

TRACK_FILES: dict[Track, str] = {"mic": "mic.wav", "system": "system.wav"}
# A track that could not be repaired after a crash, set aside so the other one is still processed.
DAMAGED_SUFFIX = ".damaged"
# A track on its way back from a backup.
PART_SUFFIX = ".part"
# One line over and over that is so many times quieter than the other lines (16 dB) is made up. Somebody far
# from the microphone was at most 13 dB quieter in the test recordings.
MADE_UP_QUIETER = 6
# Half as loud is enough to give such lines no voice of their own: the words stay.
NOBODY_QUIETER = 2


def utc_now() -> datetime:
    return datetime.now(UTC)


def iso(moment: datetime) -> str:
    # Same format as store.now_iso, so string comparisons in SQL hold.
    return moment.astimezone(UTC).isoformat(timespec="seconds")


@dataclass
class PipelineContext:
    conn: sqlite3.Connection
    settings: Settings
    transcriber: Transcriber
    engine_for: Callable[[str], SummaryEngine]
    # None when speaker labelling is not set up; a meeting that asks for it then gets the reason.
    diarizer: Diarizer | None = None
    now: Callable[[], datetime] = field(default=utc_now)
    # Its files are never indexed or sent, like the export and Logseq folders.
    data_dir: Path | None = None
    # Whether something is being recorded now; an engine that needs much of the PC makes room for it.
    is_recording: Callable[[], bool] | None = None
    engine_in_use: HeavyEngine | None = None
    # The service that turns speech into text, when the person has chosen one instead of this PC.
    online: Callable[[], WholeMeetingTranscriber | None] = lambda: None

    def close_engine(self) -> None:
        engine, self.engine_in_use = self.engine_in_use, None
        if engine is not None:
            engine.close()


class PipelineError(RuntimeError):
    """A processing failure whose message is safe to store: ids and step names only."""


DESTINATION_CHANGED = "the service address changed after this was queued; start it again"
# A meeting made after "Set up later" in an installed build keeps the shipped default engine, which
# that build may leave out; it waits for the person's choice instead of switching on its own.
NO_ENGINE = (
    "No summary engine is set up yet. Choose one in Settings or in this meeting's engine menu, then "
    "press Retry. The transcript is kept."
)

KEY_NOT_CHOSEN = (
    "The Claude key in ANTHROPIC_API_KEY is not used until you choose Claude in the app. In Settings > "
    "Engines, choose Use as default, then press Retry here. The transcript is kept."
)


def destination_now(settings: Settings, engine: str) -> str:
    from meetingnotes.engines.status import destination_key

    return destination_key(settings, engine)


def writer(settings: Settings, engine: str) -> dict[str, str | None]:
    """The engine's name and where it sends the text, as they are now, to store with what it wrote."""
    from meetingnotes.engines.status import destination, display_name
    from meetingnotes.models import ENGINE_NAMES

    if engine not in ENGINE_NAMES:
        return {"engine_display_name": None, "destination": None}
    return {
        "engine_display_name": display_name(settings, engine),
        "destination": destination(settings, engine)[0],
    }


def job_engine(job: Job | None, meeting: Meeting) -> str:
    return (job.engine if job else None) or meeting.engine


def engine_for_job(
    ctx: PipelineContext, job: Job | None, meeting: Meeting, purpose: usage.Purpose
) -> SummaryEngine:
    """The job's engine, refused (nothing sent) when it now points somewhere else than when queued. What
    its answers use is kept as used for purpose."""
    name = job_engine(job, meeting)
    if runtime.installed_build():
        from meetingnotes.engines.status import included

        if not included(name):
            raise PipelineError(NO_ENGINE)
    # A job that names its engine is one the person started: a redo, a question, a comparison.
    if job is None or job.engine is None:
        from meetingnotes.engines.status import needs_choice

        if needs_choice(ctx.settings, name):
            raise PipelineError(KEY_NOT_CHOSEN)
    fixed = job.destination if job is not None else None
    if fixed is not None and destination_now(ctx.settings, name) != fixed:
        log.warning("job %d not sent: the engine's address changed after it was queued", job.id)
        raise PipelineError(DESTINATION_CHANGED)
    engine = ctx.engine_for(name)
    run = uuid.uuid4().hex
    # As the engine was built: the settings can change while it writes.
    who = writer(ctx.settings, engine.name)

    def keep(used: CallUsage) -> None:
        usage.record(
            ctx.conn,
            used,
            purpose=purpose,
            engine=engine.name,
            engine_display_name=who["engine_display_name"],
            destination=who["destination"],
            meeting_id=meeting.id,
            job_id=job.id if job is not None else None,
            run=run,
        )

    engine.on_usage = keep
    if isinstance(engine, HeavyEngine):
        engine.hold = ctx.is_recording
        ctx.engine_in_use = engine
    return engine


class NoAudioError(PipelineError):
    pass


class LabelsSkipped(PipelineError):
    """Labelling was not run for a reason that is not a fault, such as a very long meeting."""


# How long a meeting's first summary waits for the speaker model's one-time download.
MODEL_WAIT_S = 180
MODEL_ON_THE_WAY = (
    "The speaker model was still being downloaded, so the summary did not wait for it. The download goes on "
    "while AfterWords is open. You can add the labels here as long as the audio is kept."
)


def track_paths(audio_dir: str | None) -> dict[Track, Path]:
    if not audio_dir:
        return {}
    folder = Path(audio_dir)
    return {track: folder / name for track, name in TRACK_FILES.items()}


def has_sound(meeting: Meeting) -> bool:
    return not meeting.audio_deleted_at and any(p.is_file() for p in track_paths(meeting.audio_dir).values())


def sound_kept_until(ctx: PipelineContext) -> str:
    """When sound that has become text now, or came back from a backup now, is deleted."""
    return iso(ctx.now() + timedelta(hours=ctx.settings.audio_retention_hours))


def transcribe(ctx: PipelineContext, meeting_id: int, on_progress: Progress) -> None:
    meeting = store.get_meeting(ctx.conn, meeting_id)
    job = store.latest_job(ctx.conn, meeting_id, with_side_jobs=False)
    if job is not None and job.sound_from and not (job.sound_copied and has_sound(meeting)):
        # Imported here: sound_back imports this module.
        from meetingnotes.sound_back import bring_back

        bring_back(ctx, meeting, job, Path(job.sound_from), on_progress)
    existing = {t: p for t, p in track_paths(meeting.audio_dir).items() if p.is_file()}
    if not existing:
        raise NoAudioError(f"meeting {meeting_id} has no audio tracks")
    online = None if job is not None and job.on_this_pc else ctx.online()
    if online is not None:
        _transcribe_online(ctx, online, meeting, existing, job, on_progress)
        return
    ctx.transcriber.prepare(on_progress)
    if job is not None and job.language:
        _transcribe_again(ctx, meeting, existing, job, job.language, on_progress)
        return

    # Only a transcriber that can follow a recording can also start inside a track.
    follows = isinstance(ctx.transcriber, LiveTranscriber)
    known = store.known_languages(ctx.conn, meeting_id)
    language = meeting.language
    if not language:
        language = normalize_language(
            ctx.transcriber.detect_meeting_language(list(existing.values()), known)
        )
        store.update_meeting(ctx.conn, meeting_id, language=language)
    elif follows and all(sf.info(str(path)).subtype == "PCM_16" for path in existing.values()):
        # Found from the first words, while recording or before the transcription was stopped. A file that
        # was brought in with another kind of samples was heard as a whole.
        # Imported here: live imports this module.
        from meetingnotes.live import heard_language

        # The first words have no say in it: the same rule as without live text.
        heard = heard_language(ctx.transcriber, existing, known) or language
        # It may have been stopped meanwhile.
        on_progress(0.0)
        if heard != language:
            log.info("meeting %d is in another language than its first words, written again", meeting_id)
            # The lines from while recording stay until all of a track is written in its place.
            store.forget_live_transcript(ctx.conn, meeting_id)
            store.update_meeting(ctx.conn, meeting_id, language=heard)
            language = heard

    if meeting.label_speakers and isinstance(ctx.diarizer, FetchedDiarizer):
        # Now, so that the label step need not wait for it. By now the speech model is mostly here.
        ctx.diarizer.fetch_ahead()

    second = _second_language(ctx, meeting, existing, language, job, on_progress)
    store.update_meeting(ctx.conn, meeting_id, second_language=second)
    hotwords = store.get_words(ctx.conn)
    live = store.live_transcript(ctx.conn, meeting_id) if follows else None
    done_ms = {"mic": live.mic_ms, "system": live.system_ms} if live else {}
    count = len(existing)
    for i, (track, path) in enumerate(existing.items()):

        def track_progress(p: float, i: int = i) -> None:
            on_progress((i + min(max(p, 0.0), 1.0)) / count)

        # What was written while recording is kept. Lines from after it are of a run that was cut off.
        until = done_ms.get(track, 0)
        kept = (
            [
                s
                for s in store.get_segments(ctx.conn, meeting_id, track=track, raw_labels=True)
                if s.start_ms < until
            ]
            if until
            else []
        )
        start = {"start_s": until / 1000} if until else {}
        result = ctx.transcriber.transcribe(
            path, track, language=language, hotwords=hotwords, on_progress=track_progress, **start
        )
        rest = without_words_heard_twice(result.segments, kept[-1] if kept else None)
        lines = without_made_up_rows(path, kept + rest)
        store.replace_segments(ctx.conn, meeting_id, lines, track=track)
        log.info(
            "meeting %d track %s: %d segments, %d of them from while recording",
            meeting_id,
            track,
            len(lines),
            len(kept),
        )

    store.update_meeting(ctx.conn, meeting_id, audio_delete_after=sound_kept_until(ctx))
    store.forget_live_transcript(ctx.conn, meeting_id)
    on_progress(1.0)


def _transcribe_online(
    ctx: PipelineContext,
    online: WholeMeetingTranscriber,
    meeting: Meeting,
    tracks: dict[Track, Path],
    job: Job | None,
    on_progress: Progress,
) -> None:
    """By the service the person chose. A failure is theirs to answer: nothing goes to another service, or is
    done here instead, by itself. Nothing of the meeting changes until all of it is written."""
    if meeting.label_speakers and isinstance(ctx.diarizer, FetchedDiarizer):
        ctx.diarizer.fetch_ahead()
    run = uuid.uuid4().hex

    rows: list[int | None] = []

    def sending(model: str, audio_ms: int) -> None:
        # Now, and not with the text: the sound leaves this PC, whatever comes back.
        row = usage.record(
            ctx.conn,
            CallUsage(model, None, None, None, "unknown"),
            purpose="transcription",
            engine=online.name,
            engine_display_name=online.display_name,
            meeting_id=meeting.id,
            job_id=job.id if job else None,
            run=run,
            destination=online.destination,
            audio_ms=audio_ms,
        )
        rows.append(row)

    def written_down(used: CallUsage) -> None:
        if rows[-1] is not None:
            usage.set_cost(ctx.conn, rows[-1], used)

    asked = job.language if job is not None else None
    language, written = online.transcribe_meeting(
        tracks,
        language=asked,
        known=store.known_languages(ctx.conn, meeting.id),
        default_language=ctx.settings.default_language,
        hotwords=store.get_words(ctx.conn),
        on_progress=on_progress,
        on_sending=sending,
        on_written=written_down,
    )
    written = [replace(t, segments=without_made_up_rows(tracks[t.track], t.segments)) for t in written]
    if job is not None and asked:
        _store_again(ctx, meeting, job, language, None, written, on_progress)
        return
    with store.transaction(ctx.conn):
        # It may have been stopped since the last word.
        on_progress(1.0)
        for track in written:
            store.replace_segments(ctx.conn, meeting.id, track.segments, track=track.track)
        store.forget_live_transcript(ctx.conn, meeting.id)
        store.update_meeting(
            ctx.conn,
            meeting.id,
            language=language,
            second_language=None,
            audio_delete_after=sound_kept_until(ctx),
        )
    count = sum(len(track.segments) for track in written)
    log.info("meeting %d transcribed by %s: %d segments", meeting.id, online.name, count)


def _second_language(
    ctx: PipelineContext,
    meeting: Meeting,
    tracks: dict[Track, Path],
    language: str,
    job: Job | None,
    on_progress: Progress,
) -> str | None:
    """Looked for before the words, which take far longer: when the process ends here, none of them are lost.
    It is only a note: nothing else fails with it, and what may have ended the process is not tried again."""
    if not isinstance(ctx.transcriber, TwoLanguageTranscriber):
        return None
    if job is not None and job.attempts > 1:
        return meeting.second_language if language == meeting.language else None
    found = None
    try:
        known = store.known_languages(ctx.conn, meeting.id)
        found = ctx.transcriber.second_language(
            list(tracks.values()), language, lambda: on_progress(0.0), known
        )
    except Exception as exc:
        log.warning("could not look for a second language: %s", type(exc).__name__)
    # Raises, once more or for the first time, when the person stopped the job.
    on_progress(0.0)
    return found


def _transcribe_again(
    ctx: PipelineContext,
    meeting: Meeting,
    tracks: dict[Track, Path],
    job: Job,
    language: str,
    on_progress: Progress,
) -> None:
    """The whole recording in the language the person chose. Nothing of the meeting changes until all of it
    is written, so a stop or a failure leaves it as it was."""
    if meeting.label_speakers and isinstance(ctx.diarizer, FetchedDiarizer):
        ctx.diarizer.fetch_ahead()
    second = _second_language(ctx, meeting, tracks, language, job, on_progress)
    hotwords = store.get_words(ctx.conn)
    written: list[TrackTranscript] = []
    for i, (track, path) in enumerate(tracks.items()):

        def track_progress(p: float, i: int = i) -> None:
            on_progress((i + min(max(p, 0.0), 1.0)) / len(tracks))

        result = ctx.transcriber.transcribe(
            path, track, language=language, hotwords=hotwords, on_progress=track_progress
        )
        written.append(replace(result, segments=without_made_up_rows(path, result.segments)))
    _store_again(ctx, meeting, job, language, second, written, on_progress)


def _store_again(
    ctx: PipelineContext,
    meeting: Meeting,
    job: Job,
    language: str,
    second: str | None,
    written: list[TrackTranscript],
    on_progress: Progress,
) -> None:
    with store.transaction(ctx.conn):
        # It may have been stopped since the last word.
        on_progress(1.0)
        for track in written:
            # A track whose sound is gone keeps its lines.
            lines = _labelled_as_before(ctx.conn, meeting.id, track)
            store.replace_segments(ctx.conn, meeting.id, lines, track=track.track)
        store.forget_live_transcript(ctx.conn, meeting.id)
        # The sound goes when it was to go before: the person was told until when it is kept.
        # Until there is a new summary, the one that stands is not in the new language.
        other = {} if language == meeting.language else {"other_language": 1}
        store.update_meeting(ctx.conn, meeting.id, language=language, second_language=second, **other)
        # Together with the lines: from here on a stop would leave an old summary with a new transcript.
        store.update_job(ctx.conn, job.id, step="label", progress=0.0)
    count = sum(len(track.segments) for track in written)
    log.info("meeting %d transcribed again in %s: %d segments", meeting.id, language, count)


def _labelled_as_before(
    conn: sqlite3.Connection, meeting_id: int, track: TrackTranscript
) -> list[Segment]:
    """The lines with the speakers of those that stood at the same time before. Labelling keeps a name with
    the voice whose lines have it, so a line where nobody is known to have talked has none until the merge:
    "me" there would make someone else's voice the person's."""
    before = store.get_segments(conn, meeting_id, track=track.track, raw_labels=True)
    if track.track == "mic":
        before = without_echo(before, store.get_segments(conn, meeting_id, track="system"))
    # A line that stood without a speaker keeps its place, so that the new one gets no neighbour's.
    turns = [SpeakerTurn(s.start_ms, s.end_ms, s.speaker or "") for s in before]
    speakers = assign_speakers(track.segments, turns)
    return [replace(s, speaker=speaker or None) for s, speaker in zip(track.segments, speakers, strict=True)]


def label(ctx: PipelineContext, meeting_id: int, on_progress: Progress) -> None:
    """Speakers for the lines of the call and the room. In a meeting's first processing a failure only
    notes the reason on the meeting, so the transcript and summary still come; a label job fails with it."""
    meeting = store.get_meeting(ctx.conn, meeting_id)
    job = store.latest_job(ctx.conn, meeting_id)
    asked = job is not None and job.kind == "label"
    if not (meeting.label_speakers or asked):
        on_progress(1.0)
        return
    try:
        count = label_speakers(ctx, meeting, on_progress, None if asked else MODEL_WAIT_S)
    except Exception as exc:
        if asked:
            raise
        # Imported here: jobqueue imports this module.
        from meetingnotes.jobqueue import error_text

        state = "skipped" if isinstance(exc, LabelsSkipped) else "failed"
        reason = str(exc) if isinstance(exc, LabelsSkipped) else error_text(exc)
        store.update_meeting(ctx.conn, meeting_id, labels_state=state, labels_reason=reason)
        log.warning("meeting %d speaker labels %s: %s", meeting_id, state, type(exc).__name__)
    else:
        store.update_meeting(
            ctx.conn, meeting_id, labels_state="done", labels_reason=None, label_speakers=True
        )
        log.info("meeting %d speaker labels: %d speakers", meeting_id, count)
    on_progress(1.0)


def label_speakers(
    ctx: PipelineContext, meeting: Meeting, on_progress: Progress, model_wait_s: float | None = None
) -> int:
    """Label the voices of the call, and those sharing the person's microphone, in place. Returns the
    number of speakers found besides the person. With model_wait_s, a download of the model that takes
    longer goes on without this meeting."""
    if meeting.audio_deleted_at:
        raise NoAudioError("the audio was deleted, so speaker labels can no longer be added")
    paths = {t: p for t, p in track_paths(meeting.audio_dir).items() if p.is_file()}
    if not paths:
        raise LabelsSkipped("the meeting has no audio")
    limit = ctx.settings.speaker_labels_max_minutes
    minutes = max(audio_minutes(path) for path in paths.values())
    if minutes > limit:
        raise LabelsSkipped(
            f"the audio is {minutes:.0f} minutes long, more than the {limit}-minute limit "
            "(speaker_labels_max_minutes)"
        )
    call, mic = (
        store.get_segments(ctx.conn, meeting.id, track=track, raw_labels=True) if track in paths else []
        for track in ("system", "mic")
    )
    # One line, or nobody else in the room, leaves nothing to tell apart on the microphone.
    room = len(mic) > 1 and meeting.room_voices != 0
    # So that saying nobody else was there also takes back those found before.
    lines = [] if room else [[replace(s, speaker=ME_LABEL)] for s in mic]
    if not call and not room:
        _store_labels(ctx.conn, meeting.id, lines)
        return 0
    if ctx.diarizer is None:
        raise PipelineError("speaker labelling is not set up in this service")
    if model_wait_s is not None and isinstance(ctx.diarizer, FetchedDiarizer):
        if not ctx.diarizer.wait_for_model(on_progress, model_wait_s):
            raise LabelsSkipped(MODEL_ON_THE_WAY)
    parts = int(bool(call)) + int(room)

    def part(i: int) -> Progress:
        return lambda p: on_progress((i + min(max(p, 0.0), 1.0)) / parts * 0.95)

    # Both are found before anything is stored, so a failure leaves the transcript as it was.
    reserved = store.used_labels(ctx.conn, meeting.id)
    if call:
        pieces, found = _found_voices(ctx.diarizer, paths["system"], call, meeting.other_voices, part(0))
        taken = reserved | {s.speaker for s in mic if s.speaker}
        lines += labelled(call, pieces, _named(pieces, fill_gaps(found), taken, OTHERS_LABEL))
    if room:
        voices = part(parts - 1)
        pieces, found = _room_voices(ctx.diarizer, paths["mic"], mic, call, meeting.room_voices, voices)
        taken = reserved | {s.speaker for s in call if s.speaker} | _speakers(lines)
        lines += labelled(mic, pieces, _named(pieces, found, taken, ME_LABEL))
    _store_labels(ctx.conn, meeting.id, lines)
    return len(_speakers(lines) - {ME_LABEL, OTHERS_LABEL})


def _store_labels(conn: sqlite3.Connection, meeting_id: int, lines: list[list[Segment]]) -> None:
    labels = {line[0].id: line[0].speaker for line in lines}
    store.set_segment_speakers(conn, meeting_id, labels, [line for line in lines if len(line) > 1])


def _speakers(lines: list[list[Segment]]) -> set[str]:
    return {s.speaker for line in lines for s in line if s.speaker}


def _found_voices(
    diarizer: Diarizer, path: Path, segments: list[Segment], count: int | None, on_progress: Progress
) -> tuple[list[Segment], list[str | None]]:
    """The segments, cut where the voice changes, and the voice of each."""
    turns = diarizer.diarize(path, on_progress=on_progress, speakers=count)
    pieces = cut_at_voices(segments, turns)
    found = assign_speakers(pieces, turns)
    if count is None:
        made_up = quiet_rows(path, pieces, NOBODY_QUIETER)
        found = drop_minor_speakers(drop_made_up_speakers(found, made_up), _weights(pieces))
    # A number the person gave is kept: a quiet participant is not a fragment.
    return pieces, found


def _room_voices(
    diarizer: Diarizer,
    path: Path,
    mic: list[Segment],
    call: list[Segment],
    others: int | None,
    on_progress: Progress,
) -> tuple[list[Segment], list[str | None]]:
    """The microphone's lines, cut where the voice changes, and the voice of each, with None for the
    person's own."""
    count = None if others is None else others + 1
    pieces, found = _found_voices(diarizer, path, mic, count, on_progress)
    echoes = echoed_voices(pieces, found, call)
    if echoes and count is not None:
        # The call took the place of someone in the room; look for that many more.
        more = count + len(echoes)
        try:
            pieces, found = _found_voices(diarizer, path, mic, more, lambda p: on_progress(1.0))
        except PipelineError as exc:
            # That can need another model, and its download can fail: the first answer is still right.
            log.warning("no second look at the microphone: %s", type(exc).__name__)
        else:
            echoes = echoed_voices(pieces, found, call)
    # A line of the call stays the person's own, as it is without labels.
    heard = [None if voice in echoes else voice for voice in found]
    in_room = fill_gaps(heard)
    loudness = voice_loudness(path, pieces, heard)
    # Not from the filled lines: a line of the call is "me" too, and says nothing about the voice beside it.
    me = own_voice([s.speaker for s in pieces], heard, _weights(pieces), loudness)
    return pieces, [
        None if voice in echoes or room_voice == me else room_voice
        for voice, room_voice in zip(found, in_room, strict=True)
    ]


def _weights(segments: list[Segment]) -> list[int]:
    return [s.end_ms - s.start_ms for s in segments]


def _named(
    segments: list[Segment], found: list[str | None], reserved: set[str], fallback: str
) -> list[str]:
    labels = final_labels([s.speaker for s in segments], found, _weights(segments), reserved=reserved)
    return [label or fallback for label in labels]


def voice_loudness(path: Path, segments: list[Segment], found: list[str | None]) -> dict[str, float]:
    """How loud each voice typically is: the middle of its lines, so one shout does not decide."""
    import numpy as np
    import soundfile as sf

    lines: dict[str, list[float]] = {}
    with sf.SoundFile(str(path)) as audio:
        for segment, voice in zip(segments, found, strict=True):
            start = segment.start_ms * audio.samplerate // 1000
            frames = (segment.end_ms - segment.start_ms) * audio.samplerate // 1000
            if voice is None or frames <= 0 or start >= audio.frames:
                continue
            audio.seek(start)
            sound = audio.read(frames, dtype="float32")
            lines.setdefault(voice, []).append(float(np.sqrt(np.mean(np.square(sound)))))
    return {voice: float(np.median(levels)) for voice, levels in lines.items()}


def quiet_rows(path: Path, lines: list[Segment], quieter: float) -> set[int]:
    """The places of the lines that come over and over, right after each other, and are so many times quieter
    than the other lines. The speech model makes up such rows where nobody talks."""
    rows = rows_of_one_line(lines)
    if not rows:
        return set()
    names = ["talk"] * len(lines)
    for number, row in enumerate(rows):
        for i in row:
            names[i] = f"row {number}"
    loudness = voice_loudness(path, lines, names)
    talk = loudness.get("talk", 0.0)
    return {i for i, name in enumerate(names) if loudness.get(name, talk) * quieter < talk}


def without_made_up_rows(path: Path, lines: list[Segment]) -> list[Segment]:
    made_up = quiet_rows(path, lines, MADE_UP_QUIETER)
    if made_up:
        log.info("left out %d lines that say the same over and over in a quiet stretch", len(made_up))
    return [line for i, line in enumerate(lines) if i not in made_up]


def audio_minutes(path: Path) -> float:
    import soundfile as sf

    try:
        return sf.info(str(path)).duration / 60
    except RuntimeError:
        raise PipelineError(f"{path.name} is not a readable audio file") from None


def merge(ctx: PipelineContext, meeting_id: int, on_progress: Progress) -> None:
    meeting = store.get_meeting(ctx.conn, meeting_id)
    tracks = [
        TrackTranscript(
            track=track,
            language=meeting.language or "",
            segments=store.get_segments(ctx.conn, meeting_id, track=track, raw_labels=True),
        )
        for track in TRACK_FILES
    ]
    merged = merge_tracks(tracks)
    store.replace_segments(ctx.conn, meeting_id, merged)
    log.info("meeting %d merged: %d segments", meeting_id, len(merged))
    on_progress(1.0)


def summarize(ctx: PipelineContext, meeting_id: int, on_progress: Progress) -> None:
    if not store.has_transcript(ctx.conn, meeting_id):
        log.info("meeting %d has no speech, no summary", meeting_id)
        on_progress(1.0)
        return
    # The meeting's latest job is the one running; a summary it already stored was made before a crash.
    job = store.latest_job(ctx.conn, meeting_id)
    meeting = store.get_meeting(ctx.conn, meeting_id)
    if job is not None and store.job_has_summary(ctx.conn, job.id):
        log.info("meeting %d already summarized by job %d", meeting_id, job.id)
        written = store.latest_summary(ctx.conn, meeting_id)
        if written.engine == "local":
            # It made room for a recording, and what comes after the summary is still to be done, also when
            # another engine was chosen meanwhile.
            _after_summary(ctx, meeting, engine_for_job(ctx, job, meeting, "summary"), written.body_markdown)
        on_progress(1.0)
        return

    meeting_type = meeting_types.for_meeting(ctx.conn, meeting_id)
    notes = store.get_note(ctx.conn, meeting_id)
    engine = engine_for_job(ctx, job, meeting, "summary")
    has_own_title = _has_own_title(meeting)
    about = describe_meeting(
        meeting.title if has_own_title else None,
        meeting_date(meeting.started_at),
        meeting.duration_ms,
    )
    segments, own_name = store.segments_by_name(ctx.conn, meeting_id)
    other = meeting.language is not None and names_another_language(meeting_type.prompt, meeting.language)
    prompt = meeting_type.prompt
    if engine.name == "local":
        prompt = for_this_pc(
            prompt, None if other else meeting.language, speaks=any(s.speaker == ME_LABEL for s in segments)
        )
    body = summarize_segments(engine, prompt, segments, notes, about, meeting.language)
    if own_name is not None:
        store.remember_own_name(ctx.conn, meeting_id, own_name)
    store.add_summary(
        ctx.conn,
        meeting_id,
        engine=engine.name,
        model=engine.model,
        template_id=meeting_type.id,
        body_markdown=body,
        job_id=job.id if job else None,
        other_language=other,
        **writer(ctx.settings, engine.name),
    )
    log.info("meeting %d summarized with %s (%d chars)", meeting_id, engine.name, len(body))
    _after_summary(ctx, meeting, engine, body)
    on_progress(1.0)


def _has_own_title(meeting: Meeting) -> bool:
    return not (titles.is_default(meeting.title) or meeting.title_from_app)


def _after_summary(ctx: PipelineContext, meeting: Meeting, engine: SummaryEngine, body: str) -> None:
    """The title, the decisions and the standup updates. Each may fail without the others, but for an engine
    that makes room for a recording: then all of it is done again afterwards."""
    meeting_id = meeting.id
    if not _has_own_title(meeting):
        try:
            # No cap on the answer: a thinking model spends it before it writes, and gives no title.
            answer = engine.complete(
                system=titles.TITLE_SYSTEM,
                user=titles.title_message(body, engine.input_limit(), meeting.language),
            )
            title, source = titles.parse(answer), "its summary"
            if title is None and titles.finds_none(answer) and not meeting.title_from_app:
                names, more = store.others_who_spoke(ctx.conn, meeting_id)
                title, source = titles.conversation_with(names, meeting.language, more=more), "who took part"
            if title is None:
                # Not the answer itself: it can tell what the meeting was about.
                why = "nothing to name it after" if titles.finds_none(answer) else "the answer is no title"
                log.info("meeting %d not named: %s", meeting_id, why)
            else:
                named = store.give_title(ctx.conn, meeting, title)
                log.info("meeting %d named from %s: %s", meeting_id, source, named)
        except EngineWaits:
            raise
        except Exception as exc:
            # The summary stands; the meeting keeps the title it had.
            log.warning("meeting %d: no title: %s", meeting_id, type(exc).__name__)
    try:
        judged = decisions.judge(ctx.conn, meeting_id, engine)
        logged = decisions.log_found_if_new(ctx.conn, meeting_id)
        log.info("meeting %d: %d decision lines judged, %d settled in the log", meeting_id, judged, logged)
    except EngineWaits:
        raise
    except Exception as exc:
        # The summary stands; the lines wait in the meeting for the person to settle.
        if ctx.conn.in_transaction:
            ctx.conn.execute("ROLLBACK")
        log.warning("meeting %d: decisions not judged: %s", meeting_id, type(exc).__name__)
    if standups.wants_updates(ctx.conn, meeting):
        try:
            found = standups.find(ctx.conn, meeting_id, engine)
            logged = standups.log_found_if_new(ctx.conn, meeting_id)
            log.info("meeting %d: %d standup updates found, logged: %s", meeting_id, found, logged)
        except EngineWaits:
            raise
        except Exception as exc:
            # The summary stands; the updates are found again when it is redone.
            if ctx.conn.in_transaction:
                ctx.conn.execute("ROLLBACK")
            log.warning("meeting %d: standup updates not found: %s", meeting_id, type(exc).__name__)


def check_draft_not_edited(conn: sqlite3.Connection, job: Job) -> None:
    """CompareError when the latest draft was edited and this job was not queued over that edit. A
    job that applies choices rewrites the very draft it was queued with, so any change stops it."""
    latest = store.latest_comparison(conn, job.meeting_id)
    if job.applies_choices:
        if latest is None or store.compare_base(conn, job.id) != (latest.id, store.draft_hash(latest)):
            raise compare_notes.CompareError(compare_notes.EDITED_SINCE_UPDATE_QUEUED)
        return
    if latest is None or not latest.edited:
        return
    if store.compare_base(conn, job.id) != (latest.id, store.draft_hash(latest)):
        raise compare_notes.CompareError(compare_notes.EDITED_SINCE_QUEUED)


def compare(ctx: PipelineContext, meeting_id: int, on_progress: Progress) -> None:
    """Compare the meeting's notes and write a combined draft, as a new comparison version; or, for a
    job queued with choices, write the latest draft again with them."""
    job = store.latest_job(ctx.conn, meeting_id)
    if job is not None and store.job_has_comparison(ctx.conn, job.id):
        log.info("meeting %d already compared by job %d", meeting_id, job.id)
        on_progress(1.0)
        return
    if job is not None:
        check_draft_not_edited(ctx.conn, job)
    if job is not None and job.applies_choices:
        apply_choices(ctx, job, on_progress)
        return
    meeting = store.get_meeting(ctx.conn, meeting_id)
    template_id, template = store.get_template(ctx.conn, "combine")
    own = store.get_note(ctx.conn, meeting_id)
    others = [(n.id, n.author, n.body_markdown) for n in store.list_other_notes(ctx.conn, meeting_id)]
    notes = compare_notes.label_notes(own, others)
    engine = engine_for_job(ctx, job, meeting, "compare")
    request = compare_notes.build_request(
        template, notes, store.get_segments(ctx.conn, meeting_id), engine.input_limit
    )
    on_progress(0.1)
    reply = engine.complete(system=request.system, user=request.user, room=request.room)
    result = compare_notes.parse_reply(reply, [n.label for n in notes], request.segment_ids)
    # The draft may have been edited while the model was answering.
    if job is not None:
        check_draft_not_edited(ctx.conn, job)
    store.add_comparison(
        ctx.conn,
        meeting_id,
        engine=engine.name,
        model=engine.model,
        template_id=template_id,
        result_json=compare_notes.to_json(result, notes, request.transcript_used),
        draft_markdown=result.draft,
        job_id=job.id if job else None,
        notes_hash=compare_notes.notes_fingerprint(own, others),
        **writer(ctx.settings, engine.name),
    )
    log.info(
        "meeting %d compared with %s: %d notes, transcript %s, %d shared, %d in one, %d disagreements,"
        " %d repaired, %d references dropped, %d note labels in the draft",
        meeting_id,
        engine.name,
        len(notes),
        "used" if request.transcript_used else "not used",
        len(result.shared),
        len(result.only_in_one),
        len(result.disagreements),
        result.repaired,
        result.dropped_refs,
        compare_notes.labels_in_draft(result.draft, [n.label for n in notes]),
    )
    on_progress(1.0)


def apply_choices(ctx: PipelineContext, job: Job, on_progress: Progress) -> None:
    """Write the latest combined draft again with the choices the job was queued with, as a new version.
    Only the settled wording may change; the rest of the draft, edits included, stays as it is."""
    meeting = store.get_meeting(ctx.conn, job.meeting_id)
    base = store.latest_comparison(ctx.conn, job.meeting_id)
    chosen = compare_notes.choices_from_json(job.compare_choices)
    before = compare_notes.choices_from_json(base.choices_applied)
    disagreements = json.loads(base.result_json)["disagreements"]
    suggestions = store.comparison_suggestions(ctx.conn, base)
    resolutions = [
        compare_notes.Resolution(
            topic=d["topic"],
            claims=tuple(c["text"] for c in d["claims"]),
            chosen=c if isinstance(c := chosen.get(i), int) else None,
            per_recording=isinstance(c, int) and c == suggestions[i],
            among=c if isinstance(c, tuple) else (),
        )
        for i, d in enumerate(disagreements)
    ]
    changed = [r for i, r in enumerate(resolutions) if chosen.get(i) != before.get(i)]
    template_id, template = store.get_template(ctx.conn, "resolve")
    engine = engine_for_job(ctx, job, meeting, "compare")
    system, user, room = compare_notes.build_choices_request(
        template, base.body_markdown, resolutions, engine.input_limit
    )
    on_progress(0.1)
    reply = engine.complete(system=system, user=user, room=room)
    draft = compare_notes.parse_updated_draft(reply, base.body_markdown, changed)
    store.add_updated_comparison(
        ctx.conn,
        base,
        # In the same transaction: the draft may have been edited while the model was answering.
        check=lambda: check_draft_not_edited(ctx.conn, job),
        draft_markdown=draft,
        choices_applied=compare_notes.choices_to_json(chosen),
        engine=engine.name,
        model=engine.model,
        template_id=template_id,
        job_id=job.id,
        **writer(ctx.settings, engine.name),
    )
    log.info(
        "meeting %d combined notes updated with %s: %d disagreements, %d chosen, %d changed,"
        " %d blocks changed",
        job.meeting_id,
        engine.name,
        len(disagreements),
        len(chosen),
        len(changed),
        compare_notes.changed_blocks(base.body_markdown, draft),
    )
    on_progress(1.0)


def _who_asks(conn: sqlite3.Connection, meeting_id: int, names: SpeakerNames, summary: str) -> str:
    """The transcript may say "me" where the summary has the name. Only names that are in the summary: another
    one may be one that the person has taken away."""
    summary = plain_hyphens(summary)
    called = " or ".join(
        f'"{name}"'
        for name in sorted(store.own_names(conn, meeting_id))
        if names.is_earlier(name)
        and re.search(rf"(?<!\w){re.escape(plain_hyphens(name))}(?!\w)", summary, re.IGNORECASE)
    )
    return f"In this summary, {called} is the person who asks.\n\n" if called else ""


def ask(ctx: PipelineContext, meeting_id: int, on_progress: Progress) -> None:
    """Answer the question the running job was queued for, from this meeting only."""
    job = store.latest_job(ctx.conn, meeting_id)
    question = store.question_for_job(ctx.conn, job.id) if job is not None else None
    if question is None or question.state != "pending":
        # Deleted while queued, or answered before a crash.
        log.info("meeting %d: no question waiting for job %s", meeting_id, job.id if job else None)
        on_progress(1.0)
        return
    meeting = store.get_meeting(ctx.conn, meeting_id)
    _, template = store.get_template(ctx.conn, "ask")
    summary = store.latest_summary(ctx.conn, meeting_id)
    names = store.speaker_names(ctx.conn, meeting_id)
    earlier = [
        ask_notes.Exchange(q.question, names.in_text(q.answer_markdown or ""))
        for q in store.list_questions(ctx.conn, meeting_id)
        if q.id < question.id and q.state == "answered"
    ]
    match = ask_notes.match_expression(ask_notes.search_terms(question.question))
    ranked = store.rank_segments(ctx.conn, meeting_id, match, ask_notes.MAX_SEARCH_HITS) if match else []
    engine = engine_for_job(ctx, job, meeting, "ask")
    written = summary.body_markdown if summary else ""
    request = ask_notes.build_request(
        template,
        question.question,
        store.get_segments(ctx.conn, meeting_id),
        notes=store.get_note(ctx.conn, meeting_id),
        summary=_who_asks(ctx.conn, meeting_id, names, written) + names.in_text(written),
        history=earlier,
        max_input_chars=engine.input_limit(ask_notes.ANSWER_ROOM),
        ranked=ranked,
    )
    on_progress(0.1)
    reply = engine.complete(system=request.system, user=request.user, room=ask_notes.ANSWER_ROOM)
    answer = ask_notes.parse_reply(reply, request.segment_ids)
    store.answer_question(
        ctx.conn,
        question.id,
        answer_markdown=answer.text,
        citations=list(answer.citations),
        partial=request.partial,
        engine=engine.name,
        model=engine.model,
        **writer(ctx.settings, engine.name),
    )
    log.info(
        "meeting %d question %d answered with %s: %d of %d lines sent, %d earlier questions, %d chars"
        " out, %d citations, %d references dropped",
        meeting_id,
        question.id,
        engine.name,
        request.lines_sent,
        request.lines_total,
        request.history_sent,
        len(answer.text),
        len(answer.citations),
        answer.dropped,
    )
    on_progress(1.0)


def delete_audio(audio_dir: str | None) -> int:
    """Delete only the two track files, also those set aside as damaged or half copied, then the
    folder if it is empty. Returns files deleted."""
    deleted = 0
    for track in track_paths(audio_dir).values():
        # The half copied one first: it can get the name of the whole one meanwhile, not the other way.
        for suffix in (PART_SUFFIX, DAMAGED_SUFFIX, ""):
            path = track.with_name(track.name + suffix)
            if path.is_file():
                path.unlink(missing_ok=True)
                deleted += 1
    if audio_dir:
        try:
            Path(audio_dir).rmdir()
        except OSError:
            pass  # gone already, or holds files that are not ours
    return deleted


def delete_parts(data_dir: Path | None) -> int:
    """Delete sound that was left half copied from a backup, by a process that ended or because the file
    was held. Call it only in the worker, between its jobs. Returns files deleted."""
    if data_dir is None:
        return 0
    deleted = 0
    for part in (data_dir / "audio").glob(f"*/*{PART_SUFFIX}"):
        try:
            part.unlink(missing_ok=True)
        except OSError as exc:
            log.warning("half copied sound not deleted yet: %s", type(exc).__name__)
            continue
        deleted += 1
        with contextlib.suppress(OSError):
            part.parent.rmdir()  # stays when it holds other files
    return deleted


def cleanup(ctx: PipelineContext, meeting_id: int, on_progress: Progress) -> None:
    now = iso(ctx.now())
    due = store.meetings_with_audio_due(ctx.conn, now)
    for i, meeting in enumerate(due, start=1):
        try:
            deleted = delete_audio(meeting.audio_dir)
        except OSError as exc:
            # Often another meeting's file held open by a player; it must not fail this job. Retried later.
            log.warning("meeting %d audio not deleted yet: %s", meeting.id, type(exc).__name__)
            continue
        store.update_meeting(ctx.conn, meeting.id, audio_deleted_at=now)
        log.info("meeting %d audio deleted (%d files)", meeting.id, deleted)
        on_progress(i / len(due))
    on_progress(1.0)


StepFunction = Callable[[PipelineContext, int, Progress], None]

# The steps that ask the summary engine.
ENGINE_STEPS = ("summarize", COMPARE_STEP, ASK_STEP)

STEP_FUNCTIONS: dict[str, StepFunction] = {
    "transcribe": transcribe,
    "label": label,
    "merge": merge,
    "summarize": summarize,
    "cleanup": cleanup,
    COMPARE_STEP: compare,
    ASK_STEP: ask,
}

"""An audio file from this PC as a meeting: converted to the recorder's own format, then queued."""

import contextlib
import logging
import sqlite3
import time
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import soundfile as sf

from meetingnotes import jobqueue, media_decode, store
from meetingnotes.app import Deps
from meetingnotes.db.connection import rollback
from meetingnotes.models import Meeting
from meetingnotes.pipeline import TRACK_FILES, iso
from meetingnotes.recorder import TrackWriter

log = logging.getLogger(__name__)

# The first four are read by the bundled libsndfile, the others by what the system has.
SUFFIXES = (".wav", ".mp3", ".flac", ".ogg", *media_decode.SUFFIXES)
MAX_HOURS = 8
# Twice the highest rate that sound is recorded with. A block is some seconds of sound, so its size follows
# the rate that the file claims to have.
MAX_RATE = 1_536_000
TEMP_DIR = "import"
# A copy still being made is written to all the time, so one this old was left by a service that was stopped.
_LEFTOVER_S = 3600
_BLOCK_S = 10


class AudioImportError(Exception):
    """The file cannot be imported; the message is a plain sentence without the path."""


def _check(path: Path) -> None:
    """Refuses at once what can be seen without reading the sound."""
    if not path.is_absolute() or not path.is_file():
        raise AudioImportError("The file was not found.")
    if path.suffix.lower() not in SUFFIXES:
        kinds = ", ".join(s[1:].upper() for s in SUFFIXES)
        raise AudioImportError(f"Only {kinds} files can be imported. Convert the file to MP3 or WAV first.")
    if path.suffix.lower() in media_decode.SUFFIXES:
        try:
            seconds = media_decode.length_s(path)
        except media_decode.MediaDecodeError as exc:
            raise AudioImportError(str(exc)) from None
    else:
        try:
            info = sf.info(str(path))
        except (RuntimeError, OSError):
            raise AudioImportError("The file could not be read as audio.") from None
        if info.frames <= 0 or info.samplerate <= 0:
            raise AudioImportError("The file holds no audio.")
        if info.samplerate > MAX_RATE:
            raise AudioImportError("The file could not be read as audio.")
        seconds = info.frames / info.samplerate
    if seconds > MAX_HOURS * 3600:
        raise AudioImportError(f"The file is longer than {MAX_HOURS} hours.")


def _blocks(source: Path) -> Iterator[tuple[np.ndarray, int]]:
    """The sound in blocks of (frames, channels), with their sample rate."""
    if source.suffix.lower() in media_decode.SUFFIXES:
        yield from media_decode.blocks(source)
        return
    with sf.SoundFile(str(source)) as audio:
        rate = audio.samplerate
        while len(block := audio.read(rate * _BLOCK_S, dtype="float32", always_2d=True)):
            yield block, rate


def _convert(source: Path, target: Path) -> int:
    """Writes the source as one 16 kHz mono track; returns its length in milliseconds."""
    writer = TrackWriter(target)
    # The header's length can be an estimate (MP3) or missing (M4A), so the cap holds while reading too.
    limit = MAX_HOURS * 3600 * writer.rate
    try:
        # Closed here and now: a decoder must end on the thread that started it.
        with contextlib.closing(_blocks(source)) as blocks:
            for block, rate in blocks:
                if rate > MAX_RATE:
                    raise AudioImportError("The file could not be read as audio.")
                writer.write(block, rate)
                if writer.frames > limit:
                    raise AudioImportError(f"The file is longer than {MAX_HOURS} hours.")
    except media_decode.MediaDecodeError as exc:
        raise AudioImportError(str(exc)) from None
    except (RuntimeError, OSError):
        raise AudioImportError("The file could not be read to the end.") from None
    finally:
        writer.close()
    if not writer.frames:
        raise AudioImportError("The file holds no audio.")
    return round(writer.frames * 1000 / writer.rate)


def delete_leftovers(data_dir: Path) -> None:
    """Removes the copies of imports that were cut short, which nothing else would delete."""
    for path in (data_dir / TEMP_DIR).glob("*.wav"):
        try:
            if time.time() - path.stat().st_mtime > _LEFTOVER_S:
                path.unlink()
        except OSError as exc:
            log.warning("a leftover import was not removed yet: %s", type(exc).__name__)


def import_file(
    deps: Deps,
    conn: sqlite3.Connection,
    path: Path,
    *,
    title: str | None,
    space: str | None,
    engine: str | None,
    label_speakers: bool | None,
    started_at: datetime | None,
    type_id: int | None = None,
) -> Meeting:
    """The file as one track, where speakers can be told apart, and a queued job for it."""
    _check(path)
    temp_dir = deps.data_dir / TEMP_DIR
    temp = temp_dir / f"{uuid.uuid4().hex}.wav"
    try:
        temp_dir.mkdir(parents=True, exist_ok=True)
        duration_ms = _convert(path, temp)
        if started_at is None:
            ended_at = datetime.fromtimestamp(path.stat().st_mtime, UTC)
            started_at = ended_at - timedelta(milliseconds=duration_ms)
        settings = deps.settings
        # One transaction: nobody sees the row while it says "recording", and a failure leaves none.
        conn.execute("BEGIN IMMEDIATE")
        try:
            meeting = store.create_meeting(
                conn,
                title=title or f"Import {path.stem}"[:300],
                space=space or store.space_or_first(conn, settings.default_space),
                engine=engine or settings.default_engine,
                label_speakers=settings.label_speakers_default if label_speakers is None else label_speakers,
                started_at=iso(started_at),
                type_id=type_id,
            )
            audio_dir = deps.audio_dir_for(meeting.id)
            audio_dir.mkdir(parents=True, exist_ok=True)
            track = audio_dir / TRACK_FILES["system"]
            temp.replace(track)
            try:
                store.update_meeting(
                    conn,
                    meeting.id,
                    audio_dir=str(audio_dir),
                    ended_at=iso(started_at + timedelta(milliseconds=duration_ms)),
                    duration_ms=duration_ms,
                    status="queued",
                )
                destination = jobqueue.fixed_destination(conn, meeting.id, None, settings)
                store.enqueue_job(conn, meeting.id, destination=destination)
                conn.execute("COMMIT")
            except BaseException:
                # The id goes back to the pool, so its folder must not keep this track.
                track.unlink(missing_ok=True)
                raise
        except BaseException:
            rollback(conn)
            raise
    except (OSError, RuntimeError) as exc:
        log.warning("audio import failed: %s", type(exc).__name__)
        raise AudioImportError("The audio could not be copied into the app.") from None
    finally:
        temp.unlink(missing_ok=True)
    log.info("meeting %d imported from an audio file (%d s)", meeting.id, duration_ms // 1000)
    return store.get_meeting(conn, meeting.id)

"""An audio file from this PC as a meeting: converted to the recorder's own format, then queued."""

import logging
import sqlite3
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import soundfile as sf

from meetingnotes import jobqueue, store
from meetingnotes.app import Deps
from meetingnotes.models import Meeting
from meetingnotes.pipeline import TRACK_FILES, iso
from meetingnotes.recorder import TrackWriter

log = logging.getLogger(__name__)

# What the bundled libsndfile reads. M4A and MP4 would need a codec the app does not ship.
SUFFIXES = (".wav", ".mp3", ".flac", ".ogg")
MAX_HOURS = 8
TEMP_DIR = "import"
_BLOCK_S = 10


class AudioImportError(Exception):
    """The file cannot be imported; the message is a plain sentence without the path."""


def _duration_s(path: Path) -> float:
    if not path.is_absolute() or not path.is_file():
        raise AudioImportError("The file was not found.")
    if path.suffix.lower() not in SUFFIXES:
        kinds = ", ".join(s[1:].upper() for s in SUFFIXES)
        raise AudioImportError(f"Only {kinds} files can be imported. Convert the file to MP3 or WAV first.")
    try:
        info = sf.info(str(path))
    except (RuntimeError, OSError):
        raise AudioImportError("The file could not be read as audio.") from None
    if info.frames <= 0 or info.samplerate <= 0:
        raise AudioImportError("The file holds no audio.")
    seconds = info.frames / info.samplerate
    if seconds > MAX_HOURS * 3600:
        raise AudioImportError(f"The file is longer than {MAX_HOURS} hours.")
    return seconds


def _convert(source: Path, target: Path) -> int:
    """Writes the source as one 16 kHz mono track; returns its length in milliseconds."""
    writer = TrackWriter(target)
    # The header's length can be an estimate (MP3), so the cap holds while reading too.
    limit = MAX_HOURS * 3600 * writer.rate
    try:
        with sf.SoundFile(str(source)) as audio:
            rate = audio.samplerate
            while True:
                block = audio.read(rate * _BLOCK_S, dtype="float32", always_2d=True)
                if not len(block):
                    break
                writer.write(block, rate)
                if writer.frames > limit:
                    raise AudioImportError(f"The file is longer than {MAX_HOURS} hours.")
    except (RuntimeError, OSError):
        raise AudioImportError("The file could not be read to the end.") from None
    finally:
        writer.close()
    if not writer.frames:
        raise AudioImportError("The file holds no audio.")
    return round(writer.frames * 1000 / writer.rate)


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
    seconds = _duration_s(path)
    temp_dir = deps.data_dir / TEMP_DIR
    temp = temp_dir / f"{uuid.uuid4().hex}.wav"
    try:
        temp_dir.mkdir(parents=True, exist_ok=True)
        duration_ms = _convert(path, temp)
        if started_at is None:
            started_at = datetime.fromtimestamp(path.stat().st_mtime, UTC) - timedelta(seconds=seconds)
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
            conn.execute("ROLLBACK")
            raise
    except (OSError, RuntimeError) as exc:
        log.warning("audio import failed: %s", type(exc).__name__)
        raise AudioImportError("The audio could not be copied into the app.") from None
    finally:
        temp.unlink(missing_ok=True)
    log.info("meeting %d imported from an audio file (%d s)", meeting.id, duration_ms // 1000)
    return store.get_meeting(conn, meeting.id)

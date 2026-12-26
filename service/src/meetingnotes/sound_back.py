"""The sound of one meeting, copied back from a backup so that the meeting can be transcribed again.
Nothing else in the backup is used, so whatever is newer than the backup stays as it is."""

import hashlib
import logging
import os
import shutil
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from meetingnotes import backup, restore, store
from meetingnotes.app import DB_NAME
from meetingnotes.db import safety
from meetingnotes.models import Meeting
from meetingnotes.paths import extended, is_link, regular_file
from meetingnotes.pipeline import (
    PART_SUFFIX,
    PipelineContext,
    PipelineError,
    Progress,
    sound_kept_until,
    track_paths,
)

log = logging.getLogger(__name__)


class SoundBackError(PipelineError):
    """The message is a plain sentence without the name of a folder: it is shown and stored."""


class NotWhole(Exception):
    """This backup cannot give the sound as it was when the backup was made."""


@dataclass(frozen=True)
class SoundFile:
    name: str
    size: int
    sha256: str


@dataclass(frozen=True)
class SoundCopy:
    """The sound of the meeting as one backup has it."""

    folder: Path
    made_at: datetime
    files: tuple[SoundFile, ...]

    @property
    def size(self) -> int:
        return sum(file.size for file in self.files)


def find_sound(folder: Path, meeting: Meeting) -> list[SoundCopy]:
    """The backups in folder that have the sound of this meeting, newest first."""
    if not meeting.audio_dir:
        return []
    found = []
    for item in sorted(restore.full_backups(folder), key=lambda item: item.created_at, reverse=True):
        if item.problem:
            continue
        audio = item.path / backup.AUDIO_FOLDER / str(meeting.id)
        files = _files(item.path, audio, meeting.id)
        # A meeting that was deleted leaves its number to a later one, and another PC has its own numbers.
        if files and _is_same_meeting(item.path / DB_NAME, meeting):
            found.append(SoundCopy(audio, item.created_at, files))
    return found


def _files(root: Path, audio: Path, meeting_id: int) -> tuple[SoundFile, ...]:
    """The meeting's sound files that backup.json lists and that are there in the size it says."""
    manifest = restore.read_manifest(root)
    entries = manifest.get("files") if manifest else None
    if not isinstance(entries, list) or is_link(audio.parent) or is_link(audio):
        return ()
    listed = {str(entry.get("path")): entry for entry in entries if isinstance(entry, dict)}
    files = []
    for name in sorted(path.name for path in track_paths(str(audio)).values()):
        entry = listed.get(f"{backup.AUDIO_FOLDER}/{meeting_id}/{name}")
        if entry is None:
            continue
        size, sha256 = entry.get("bytes"), entry.get("sha256")
        path = audio / name
        if not isinstance(size, int) or not isinstance(sha256, str):
            return ()
        try:
            whole = regular_file(path) and path.stat().st_size == size
        except OSError:
            whole = False  # the drive went away
        if not whole:
            return ()
        files.append(SoundFile(name, size, sha256))
    return tuple(files)


def _is_same_meeting(database: Path, meeting: Meeting) -> bool:
    if not regular_file(database):
        return False
    try:
        conn = sqlite3.connect(extended(database))
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA query_only = ON")
            row = conn.execute("SELECT * FROM meetings WHERE id = ?", (meeting.id,)).fetchone()
        finally:
            conn.close()
    except sqlite3.Error as exc:
        log.warning("a backup's database could not be read: %s", type(exc).__name__)
        return False
    if row is None:
        return False
    # When it was made: the person can change when it started. An old backup does not have it, and it was
    # filled in from the start then.
    made = row["created_at"] if "created_at" in row.keys() else None  # noqa: SIM118
    return (made or row["started_at"]) == (meeting.created_at or meeting.started_at)


def bring_back(ctx: PipelineContext, meeting: Meeting, folder: Path, on_progress: Progress) -> None:
    """Copies the sound from the newest backup in folder that has it whole. A stop or a failure leaves
    the meeting as it was."""
    if not folder.is_dir():
        raise SoundBackError(
            "The backup folder cannot be found, so the recording was not copied back. Connect its drive and"
            " try again."
        )
    copies = find_sound(folder, meeting)
    if not copies:
        raise SoundBackError("No backup in the folder has the recording of this meeting any more.")
    for copy in copies:
        try:
            _copy_back(ctx, meeting, copy, on_progress)
        except NotWhole:
            log.warning("meeting %d: the sound in a backup is not whole", meeting.id)
            continue
        except OSError as exc:
            log.error("meeting %d: sound not copied back: %s", meeting.id, type(exc).__name__)
            raise SoundBackError(
                f"The recording could not be copied back from the backup: {safety.reason(exc)}."
            ) from None
        log.info("meeting %d: sound copied back from a backup, %d bytes", meeting.id, copy.size)
        return
    raise SoundBackError(
        "The recording in the backup has changed since the backup was made, so it was not used."
    )


def _copy_back(ctx: PipelineContext, meeting: Meeting, copy: SoundCopy, on_progress: Progress) -> None:
    target = Path(meeting.audio_dir)
    target.mkdir(parents=True, exist_ok=True)
    try:
        _check_space(target, copy.size)
        for file in copy.files:
            _copy_file(copy.folder / file.name, _part(target / file.name), file, on_progress)
        _put_in_place(ctx, meeting, target, copy, on_progress)
    except BaseException:
        for file in copy.files:
            _part(target / file.name).unlink(missing_ok=True)
        _remove_if_empty(target)
        raise


def _part(track: Path) -> Path:
    return track.with_name(track.name + PART_SUFFIX)


def _check_space(target: Path, needed: int) -> None:
    free = shutil.disk_usage(extended(target)).free
    needed += backup.SPACE_MARGIN_BYTES
    if free < needed:
        raise SoundBackError(
            "There is not enough free space on the drive with the app's data: the recording needs about"
            f" {backup.human_size(needed)} and {backup.human_size(free)} is free."
        )


def _copy_file(source: Path, target: Path, file: SoundFile, on_progress: Progress) -> None:
    digest = hashlib.sha256()
    try:
        src = open(extended(source), "rb")  # noqa: SIM115
    except FileNotFoundError:
        raise NotWhole from None
    size = 0
    with src, open(extended(target), "wb") as dst:
        while chunk := src.read(backup.CHUNK_BYTES):
            # Raises when the person stopped it.
            on_progress(0.0)
            dst.write(chunk)
            digest.update(chunk)
            size += len(chunk)
        dst.flush()
        os.fsync(dst.fileno())
    if size != file.size or digest.hexdigest() != file.sha256:
        raise NotWhole


def _put_in_place(
    ctx: PipelineContext, meeting: Meeting, target: Path, copy: SoundCopy, on_progress: Progress
) -> None:
    # The date first: sound that the meeting does not know of would never be deleted.
    with store.transaction(ctx.conn):
        on_progress(0.0)
        until = sound_kept_until(ctx)
        store.update_meeting(ctx.conn, meeting.id, audio_deleted_at=None, audio_delete_after=until)
    try:
        for file in copy.files:
            os.replace(extended(_part(target / file.name)), extended(target / file.name))
    except BaseException:
        for file in copy.files:
            (target / file.name).unlink(missing_ok=True)
        store.update_meeting(
            ctx.conn,
            meeting.id,
            audio_deleted_at=meeting.audio_deleted_at,
            audio_delete_after=meeting.audio_delete_after,
        )
        raise


def _remove_if_empty(folder: Path) -> None:
    try:
        folder.rmdir()
    except OSError:
        pass  # holds other files


def delete_parts(audio_root: Path) -> int:
    """Copies left by a process that ended half-way. Call it only while no job runs. Returns the files
    deleted."""
    deleted = 0
    for part in audio_root.glob(f"*/*{PART_SUFFIX}"):
        try:
            part.unlink(missing_ok=True)
        except OSError as exc:
            log.warning("half-copied sound not deleted yet: %s", type(exc).__name__)
            continue
        deleted += 1
        _remove_if_empty(part.parent)
    return deleted

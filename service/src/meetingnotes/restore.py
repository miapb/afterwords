"""Put a backup, or one of the app's own database copies, back in place of the current data.

It happens in two steps, because the service and its worker hold the database open:

1. RestoreRun, while the app works: copies the backup into the data folder (restore-incoming), checks
   every file against backup.json, checks the database and upgrades it when an older version wrote it.
   Nothing in use is touched. At the end restore-pending.json says that it is ready.
2. settle(), at the next start, before anything opens the database: moves the current data into
   before-restore/<time> and the prepared data into its place. These are renames inside one folder, so
   they are quick and need no room. The record lists each move before the first one, so a swap that was
   cut off is taken back at the next start, whatever the moment it stopped.

What was set aside can be put back the same way (an undo) for SET_ASIDE_DAYS. Logs hold sizes, counts
and our own file names only."""
import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import threading
import time
from collections.abc import Callable, Iterable
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Any, Literal

from meetingnotes import backup, trial_copy
from meetingnotes.app import DB_NAME, DELETED_MARK, RECORDER_LOCK_NAME, RETENTION_LOCK_NAME, WORKER_LOCK_NAME
from meetingnotes.config import Settings, replace_file
from meetingnotes.db import safety
from meetingnotes.db.connection import connect, known_version, migrate
from meetingnotes.engines.status import destination, destination_key, is_local
from meetingnotes.locks import FileLock
from meetingnotes.paths import extended, is_link, real_dir, regular_file, remove_tree, scan
from meetingnotes.pipeline import TRACK_FILES, iso

log = logging.getLogger(__name__)

Kind = Literal["full", "daily", "upgrade", "retention", "before_test", "set_aside"]
# Why the database cannot be opened. newer: a newer version of the app changed how it is built.
Reason = Literal["damaged", "missing", "newer"]
# everything: database, settings and audio. database: the audio that belongs to it stays where it is.
Contents = Literal["everything", "database"]

INCOMING_NAME = "restore-incoming"
PENDING_NAME = "restore-pending.json"
RECORD_NAME = "last-restore.json"
ASIDE_FOLDER = "before-restore"
ASIDE_INFO_NAME = "set-aside.json"
# How long the data from before a restore is kept.
SET_ASIDE_DAYS = 30
# How long audio that came back with a restore is kept at least, also when the setting is shorter.
MIN_AUDIO_HOURS = 24
# Tries of a swap that was cut off, before the current data is left in place for good.
SWAP_TRIES = 2
# How long the start waits for a worker of the service before it to let go of the data.
LOCK_WAIT_S = 15.0
MOVE_TRIES = 30
MOVE_WAIT_S = 0.1

DATABASE_FILES = (DB_NAME, f"{DB_NAME}-wal", f"{DB_NAME}-shm", f"{DB_NAME}-journal")
_COPY_KINDS: tuple[tuple[Kind, str], ...] = (
    ("daily", safety.DAILY_PREFIX),
    ("upgrade", safety.AUTO_PREFIX),
    ("retention", safety.RETENTION_PREFIX),
    ("before_test", safety.TRIAL_PREFIX),
)
_TRACKS = "|".join(re.escape(name) for name in TRACK_FILES.values())
# The only files a restore takes from a backup.
_KNOWN_FILE = re.compile(
    rf"^(?:{re.escape(DB_NAME)}|{re.escape(backup.SETTINGS_NAME)}|{backup.AUDIO_FOLDER}/[0-9]+/(?:{_TRACKS}))$"
)
_UNCHANGED = "Your meetings are as they were."
NEWER_VERSION = "It was made by a newer version of the app. Update the app to restore it."


class RestoreError(Exception):
    """The message is a plain sentence that is safe to show: no meeting text."""


class RestoreRefused(RestoreError):
    """Nothing was started."""


class RestoreFailed(RestoreError):
    """The run stopped; the current data was not touched and what it copied was removed."""


class RestoreStuck(RestoreError):
    """A swap was cut off and cannot be taken back now, so the database must not be opened."""


@dataclass(frozen=True)
class Item:
    """Something that can be restored. id is only looked up in a fresh list, never used as a path."""

    id: str
    kind: Kind
    created_at: datetime
    size: int
    contents: Contents
    path: Path
    version: int | None = None
    # Why it cannot be restored, as a sentence; None when it can.
    problem: str | None = None
    # When it is deleted by itself; None when it is not by its age.
    expires_at: datetime | None = None


@dataclass
class Progress:
    phase: Literal["copying", "checking"] = "copying"
    bytes_done: int = 0
    bytes_total: int = 0


# What can be restored


def list_items(data_dir: Path, folder: Path | None) -> list[Item]:
    """Everything that can be restored, newest first: the full backups in folder, the app's own database
    copies, and the data set aside by earlier restores."""
    found = [*_own_copies(data_dir), *_set_aside(data_dir)]
    if folder is not None:
        found += full_backups(folder)
    return sorted(found, key=lambda item: item.created_at, reverse=True)


def full_backups(folder: Path) -> list[Item]:
    """The backups inside folder, or the folder itself when it is one."""
    itself = _full_backup(Path(extended(folder)), "full:.")
    if itself is not None:
        return [itself]
    items = []
    for entry in scan(Path(extended(folder))):
        if real_dir(entry) and not entry.name.startswith(backup.TEMP_PREFIX):
            item = _full_backup(Path(entry.path), f"full:{entry.name}")
            if item is not None:
                items.append(item)
    return items


def _full_backup(path: Path, item_id: str) -> Item | None:
    manifest = read_manifest(path)
    if manifest is None:
        return None
    created = backup.parse_time(manifest.get("created_at"))
    size, version = manifest.get("total_bytes"), manifest.get("schema_version")
    if created is None or not isinstance(size, int) or not isinstance(version, int):
        return None
    newer = manifest.get("format") != backup.MANIFEST_FORMAT or version > known_version()
    return Item(
        id=item_id, kind="full", created_at=created, size=size, contents="everything", path=path,
        version=version, problem=NEWER_VERSION if newer else None,
    )


def read_manifest(path: Path) -> dict[str, Any] | None:
    manifest = path / backup.MANIFEST_NAME
    data = None if is_link(manifest) else _read_json(manifest)
    return data if data is not None and data.get("app") == "meetingnotes" else None


def _own_copies(data_dir: Path) -> list[Item]:
    known = known_version()
    before_test_until = trial_copy.expires_at(data_dir)
    return [
        Item(
            id=f"copy:{copy.path.name}", kind=kind, created_at=copy.created_at, size=copy.size,
            contents="database", path=copy.path, version=copy.version,
            problem=NEWER_VERSION if copy.version > known else None,
            expires_at=before_test_until if kind == "before_test" else None,
        )
        for kind, prefix in _COPY_KINDS
        for copy in safety.list_auto_backups(data_dir, prefix)
    ]


def _set_aside(data_dir: Path) -> list[Item]:
    items = []
    for entry in scan(data_dir / ASIDE_FOLDER):
        if not real_dir(entry):
            continue
        path = Path(entry.path)
        info = _read_json(path / ASIDE_INFO_NAME) or {}
        created = backup.parse_time(info.get("created_at"))
        if created is None:
            continue
        version = info.get("schema_version")
        problem = None
        if info.get("contents") == "audio":
            problem = "Recordings that belong to no meeting. To use one, import it with Import audio."
        elif not info.get("sound") or not regular_file(path / DB_NAME):
            problem = "The damaged data from before a restore. It is kept for now but cannot be put back."
        elif isinstance(version, int) and version > known_version():
            problem = NEWER_VERSION
        items.append(
            Item(
                id=f"aside:{entry.name}", kind="set_aside", created_at=created, size=_folder_size(path),
                contents="everything" if info.get("contents") == "everything" else "database",
                path=path, version=version if isinstance(version, int) else None, problem=problem,
                expires_at=created + timedelta(days=SET_ASIDE_DAYS),
            )
        )
    return items


def _folder_size(folder: Path) -> int:
    total = 0
    for here, _, names in os.walk(extended(folder)):
        for name in names:
            try:
                total += os.lstat(os.path.join(here, name)).st_size
            except OSError:
                continue
    return total


def set_aside_unknown_audio(data_dir: Path, known_ids: Callable[[], set[int]]) -> int:
    """Move the audio of meetings the database does not know out of the way, before a new meeting gets
    the same id and records over it. That happens after a restore by hand, or when a lost database was
    replaced by a new one. Returns the folders moved; they are kept as long as other set-aside data."""
    # The folders first: a recording is in the database before its folder is made. An import is not, so
    # known_ids waits for one that is being saved.
    # Audio marked as deleted is not kept: it goes as soon as it can be removed.
    found = [
        i for i in _audio_ids(data_dir)
        if not _exists(data_dir / backup.AUDIO_FOLDER / f"{i}{DELETED_MARK}")
    ]
    known = known_ids() if found else set()
    unknown = [f"{backup.AUDIO_FOLDER}/{i}" for i in found if i not in known]
    unknown = [rel for rel in unknown if scan(data_dir / rel)]
    if not unknown:
        return 0
    aside = _free_aside(data_dir, now := datetime.now(UTC))
    moved = 0
    try:
        os.makedirs(extended(aside), exist_ok=True)
        info = {"created_at": utc_text(now), "contents": "audio", "sound": False}
        _write_json(aside / ASIDE_INFO_NAME, info)
        for rel in unknown:
            _move(data_dir, aside, rel)
            moved += 1
    except OSError as exc:
        # Also when another process moved them first.
        log.warning("audio without a meeting not set aside: %s", type(exc).__name__)
        _remove_emptied(aside)
    if moved:
        log.warning("%d audio folders without a meeting set aside", moved)
    return moved


def prune_set_aside(data_dir: Path, now: datetime | None = None) -> int:
    """Delete the data set aside by restores more than SET_ASIDE_DAYS ago. Returns the folders deleted."""
    now = now or datetime.now(UTC)
    due = [i for i in _set_aside(data_dir) if i.expires_at is not None and i.expires_at <= now]
    if not due:
        return 0
    lock = FileLock(data_dir / backup.LOCK_NAME)
    if not lock.acquire():
        return 0  # a restore may be using one of them; the next look tries again
    try:
        if (data_dir / PENDING_NAME).exists():
            return 0
        deleted = sum(1 for item in due if _remove_tree_quietly(item.path))
    finally:
        lock.release()
    if deleted:
        log.info("%d folders set aside by earlier restores deleted", deleted)
    return deleted


# Preparing a restore


class RestoreRun:
    """One restore, prepared: the lock is held and there is room. RestoreRefused when it cannot start.
    Call run() once."""

    def __init__(self, item: Item, data_dir: Path) -> None:
        if item.problem:
            raise RestoreRefused(f"This one cannot be restored. {item.problem}")
        self.item = item
        self.data_dir = data_dir
        self.progress = Progress(bytes_total=0 if item.kind == "set_aside" else item.size)
        self._incoming = item.path if item.kind == "set_aside" else data_dir / INCOMING_NAME
        self._own = item.kind != "set_aside"
        # The backup lock: a backup and a restore never run together.
        self._lock = FileLock(data_dir / backup.LOCK_NAME)
        if not self._lock.acquire():
            raise RestoreRefused("A backup or another restore is running. Try again when it is done.")
        try:
            if (data_dir / PENDING_NAME).exists():
                raise RestoreRefused("A restore is already waiting for the app to start again.")
            if self._own:
                self._make_room()
        except BaseException:
            self._lock.release()
            raise

    def _make_room(self) -> None:
        try:
            if os.path.lexists(extended(self._incoming)):
                remove_tree(self._incoming)  # left by a run that was cut off
            free = shutil.disk_usage(extended(self.data_dir)).free
            needed = self.item.size + backup.SPACE_MARGIN_BYTES
            if free < needed:
                raise RestoreRefused(
                    "There is not enough free space on the drive with the app's data: the restore needs"
                    f" about {backup.human_size(needed)} and {backup.human_size(free)} is free."
                )
            os.mkdir(extended(self._incoming))
        except OSError as exc:
            raise RestoreRefused(f"The restore could not start: {safety.reason(exc)}.") from None

    def run(self, stop: threading.Event | None = None) -> None:
        """Leaves everything ready for settle() at the next start. RestoreFailed when it stopped."""
        stop = stop or threading.Event()
        try:
            try:
                version = self._copy(stop)
                self.progress.phase = "checking"
                _check_stop(stop)
                self._prepare_database(version)
                rule_off = self._prepare_settings()
                self._keep_audio_longer()
                _check_stop(stop)
                _write_json(self.data_dir / PENDING_NAME, {
                    "state": "ready",
                    "incoming": self._incoming.relative_to(self.data_dir).as_posix(),
                    "own": self._own,
                    "contents": self.item.contents,
                    "kind": self.item.kind,
                    "created_at": utc_text(self.item.created_at),
                    "delete_rule_off": rule_off,
                    "tries": 0,
                })
            except BaseException as exc:
                if self._own:
                    _remove_tree_quietly(self._incoming)
                if isinstance(exc, RestoreFailed):
                    message = str(exc)
                elif isinstance(exc, (OSError, sqlite3.Error)):
                    log.error("restore failed: %s", type(exc).__name__)
                    message = f"The restore stopped: {safety.reason(exc)}. {_UNCHANGED}"
                elif isinstance(exc, Exception):
                    log.error("restore failed: %s", type(exc).__name__)
                    message = (
                        f"The restore stopped because of an unexpected error ({type(exc).__name__})."
                        f" {_UNCHANGED}"
                    )
                else:
                    raise
                if not stop.is_set():
                    remember(self.data_dir, failure=message)
                raise RestoreFailed(message) from None
            log.info("restore prepared: %s, %d bytes", self.item.kind, self.progress.bytes_done)
        finally:
            self._lock.release()

    def _copy(self, stop: threading.Event) -> int | None:
        """Copies what the restore needs into the incoming folder; the version the database must have."""
        item = self.item
        if item.kind == "set_aside":
            return item.version
        if item.kind != "full":
            self._copy_file(item.path, DB_NAME, stop)
            return item.version
        manifest = read_manifest(item.path)
        files = manifest.get("files") if manifest else None
        if manifest is None or not isinstance(files, list):
            raise _bad_backup("its backup.json cannot be read")
        seen: set[str] = set()
        for entry in files:
            rel = entry.get("path") if isinstance(entry, dict) else None
            if not isinstance(rel, str) or not _KNOWN_FILE.match(rel) or rel in seen:
                raise _bad_backup("its backup.json lists a file that is not the app's")
            seen.add(rel)
            source = item.path / PurePosixPath(rel)
            if _link_on_the_way(item.path, rel):
                raise _bad_backup(f"{rel} is a link, not a copied file")
            try:
                digest, size = self._copy_file(source, rel, stop)
            except FileNotFoundError:
                raise _bad_backup(f"{rel} is missing") from None
            if size != entry.get("bytes") or digest != entry.get("sha256"):
                raise _bad_backup(f"{rel} has changed since the backup was made")
        if DB_NAME not in seen:
            raise _bad_backup("it holds no database")
        return manifest.get("schema_version")

    def _copy_file(self, source: Path, rel: str, stop: threading.Event) -> tuple[str, int]:
        target = self._incoming / PurePosixPath(rel)
        _make_folders(self._incoming, PurePosixPath(rel).parent)
        digest = hashlib.sha256()
        size = 0
        with open(extended(source), "rb") as src, open(extended(target), "xb") as dst:
            while chunk := src.read(backup.CHUNK_BYTES):
                _check_stop(stop)
                dst.write(chunk)
                digest.update(chunk)
                size += len(chunk)
                self.progress.bytes_done += len(chunk)
                # Lets the service's other threads run between chunks.
                time.sleep(0)
            dst.flush()
            os.fsync(dst.fileno())
        return digest.hexdigest(), size

    def _prepare_database(self, version: int | None) -> None:
        """Checks the database and brings it up to date now, so that a backup this app cannot use is
        found while the current data is still in place."""
        path = Path(extended(self._incoming / DB_NAME))
        try:
            safety.check_copy(path, version)
        except (sqlite3.Error, safety.CopyCheckError):
            raise _bad_backup("its database does not pass the check") from None
        conn = sqlite3.connect(path, isolation_level=None)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA secure_delete = ON")
            upgraded = migrate(conn, copy_first=False)
            # Full paths, which another PC or user name would leave pointing elsewhere.
            root = str(self.data_dir / backup.AUDIO_FOLDER) + os.sep
            conn.execute(
                "UPDATE meetings SET audio_dir = ? || id"
                " WHERE audio_dir IS NOT NULL AND audio_dir != ? || id",
                (root, root),
            )
        except (sqlite3.Error, safety.DatabaseTooNewError) as exc:
            log.error("restored database not usable: %s", type(exc).__name__)
            raise _bad_backup("its database could not be brought up to date") from None
        finally:
            conn.close()
        if self.item.kind == "set_aside" and upgraded != version:
            # It was upgraded where it is kept, and the next try checks the version again.
            info = _read_json(self._incoming / ASIDE_INFO_NAME) or {}
            _write_json(self._incoming / ASIDE_INFO_NAME, {**info, "schema_version": upgraded})

    def _keep_audio_longer(self) -> None:
        """Audio that comes back gets its time from now on. Its old time is often past, and it would then
        be deleted at the very start that restores it."""
        folders = [self._incoming]
        if self.item.contents == "database":
            folders.append(self.data_dir)
        ids = {i for folder in folders for i in _audio_ids(folder)}
        settings = _load_settings(self._incoming) or _load_settings(self.data_dir)
        hours = max(MIN_AUDIO_HOURS, settings.audio_retention_hours if settings else 0)
        until = iso(datetime.now(UTC) + timedelta(hours=hours))
        conn = sqlite3.connect(Path(extended(self._incoming / DB_NAME)))
        try:
            with conn:
                conn.executemany(
                    "UPDATE meetings SET audio_delete_after = ?"
                    " WHERE id = ? AND audio_deleted_at IS NULL AND audio_delete_after < ?",
                    [(until, meeting_id, until) for meeting_id in sorted(ids)],
                )
        finally:
            conn.close()

    def _prepare_settings(self) -> bool:
        """The settings that go with the restore. The rule that deletes old meetings is turned off, since
        it would delete restored meetings again within minutes; True when it was on. The chosen backup
        folder stays the one in use now. An undo puts the settings back as they were."""
        current = _load_settings(self.data_dir)
        if self.item.kind == "set_aside":
            _keep_transcription_in(self._incoming, current)
            return False
        restored = None
        if regular_file(self._incoming / backup.SETTINGS_NAME):
            restored = _load_settings(self._incoming)
            if restored is None:
                raise _bad_backup("its settings cannot be read")
            if current is not None and current.backup_dir:
                restored.backup_dir = current.backup_dir
                restored.backup_every_days = current.backup_every_days
            _keep_transcription(restored, current)
            if current is not None and _from_before_labels(self._incoming):
                restored.label_speakers_default = current.label_speakers_default
        settings = restored or current
        if settings is None:
            return False
        rule_on = settings.delete_after_days is not None
        settings.delete_after_days = None
        if restored is not None or rule_on:
            settings.save(self._incoming)
        return rule_on


def _keep_transcription(restored: Settings, current: Settings | None) -> bool:
    """Only the person's own yes sends sound to a service, so a restore never turns that on or off. Whether it
    would have."""
    now = current.transcription if current is not None else Settings().transcription
    changed = restored.transcription != now
    restored.transcription = now
    return changed


def _keep_transcription_in(folder: Path, current: Settings | None) -> None:
    # Without the file the settings stay, and loading them would give the standard ones.
    if regular_file(folder / backup.SETTINGS_NAME):
        put_back = _load_settings(folder)
        if put_back is not None and _keep_transcription(put_back, current):
            put_back.save(folder)


def _bad_backup(why: str) -> RestoreFailed:
    return RestoreFailed(f"This backup cannot be used: {why}. Choose another one. {_UNCHANGED}")


def _check_stop(stop: threading.Event) -> None:
    if stop.is_set():
        raise RestoreFailed(f"The restore was stopped. {_UNCHANGED}")


def _load_settings(folder: Path) -> Settings | None:
    try:
        return Settings.load(folder)
    except (OSError, ValueError, TypeError):
        return None


def _from_before_labels(folder: Path) -> bool:
    """Whether the settings are from before speaker labels were on from the start, so that they don't say
    what the person chose."""
    return "labels_from_start" not in json.loads((folder / backup.SETTINGS_NAME).read_text(encoding="utf-8"))


def _link_on_the_way(folder: Path, rel: str) -> bool:
    path = folder
    for part in PurePosixPath(rel).parts:
        path = path / part
        if is_link(path):
            return True
    return False


def prepare_empty(data_dir: Path) -> None:
    """Start with no meetings at the next start; what is there now is set aside, the settings stay. For a
    database that cannot be opened when there is nothing to restore."""
    lock = FileLock(data_dir / backup.LOCK_NAME)
    if not lock.acquire():
        raise RestoreRefused("A backup or a restore is running. Try again when it is done.")
    try:
        if (data_dir / PENDING_NAME).exists():
            raise RestoreRefused("A restore is already waiting for the app to start again.")
        try:
            _write_json(data_dir / PENDING_NAME, {
                "state": "ready", "incoming": None, "own": False, "contents": "everything",
                "kind": None, "created_at": None, "delete_rule_off": False, "tries": 0,
            })
        except OSError as exc:
            raise RestoreRefused(f"That did not work: {safety.reason(exc)}.") from None
    finally:
        lock.release()


def is_ready(data_dir: Path) -> bool:
    record = _read_json(data_dir / PENDING_NAME)
    return record is not None and record.get("state") == "ready"


def cancel(data_dir: Path) -> None:
    """Forget a restore that is ready but was not swapped in."""
    record = _read_json(data_dir / PENDING_NAME)
    if record is None or record.get("state") != "ready":
        return
    _drop_pending(data_dir)
    _drop_incoming(data_dir, record)


# The swap at the start


def settle(data_dir: Path, *, apply: bool) -> bool:
    """Call before the database is opened. Takes back a swap that was cut off, and with apply (the start
    of the service) carries out a restore that is ready. RestoreStuck when the data is half moved and
    cannot be put right now; the message says so and the database must stay closed.
    True when a restore was put in place."""
    pending = data_dir / PENDING_NAME
    if not pending.exists():
        if apply:
            _clean_leftovers(data_dir)
        return False
    record = _read_json(pending)
    if record is None and regular_file(data_dir / DB_NAME):
        # Written in one step, so this is not our doing; the data is in place.
        log.warning("an unreadable restore record was removed")
        _drop_pending(data_dir)
        return False
    if record is None:
        raise RestoreStuck(
            "A restore was cut off and its record cannot be read. Your data is in the before-restore"
            " folder inside the app's data folder."
        )
    if record.get("state") == "ready" and not apply:
        return False
    with _all_locks(data_dir) as held:
        # Read again: another process may have finished it while this one waited.
        record = _read_json(pending)
        if record is None:
            return False
        swapping = record.get("state") == "swapping"
        if not held:
            if swapping:
                raise RestoreStuck("Another program is restoring a backup. Try again in a moment.")
            cancel(data_dir)
            remember(
                data_dir,
                failure=f"The restore stopped: another program was using the app's data. {_UNCHANGED}",
            )
            return False
        if swapping:
            log.warning("a restore was cut off; putting the data back")
            _take_back(data_dir, record)
        if not apply:
            return False
        if record["tries"] >= SWAP_TRIES:
            cancel(data_dir)
            remember(data_dir, failure=f"The restore was cut off while it finished. {_UNCHANGED}")
            return False
        try:
            _swap(data_dir, record)
        except OSError as exc:
            log.error("restore not finished: %s", type(exc).__name__)
            _take_back(data_dir, record)
            cancel(data_dir)
            remember(data_dir, failure=f"The restore did not finish: {_move_reason(exc)}. {_UNCHANGED}")
            return False
        if record.get("incoming") is None:
            # Now, so that the next start does not take the missing database for a loss.
            connect(data_dir / DB_NAME).close()
        return True


def _now_sent_to(data_dir: Path, incoming: Path | None) -> str | None:
    """The service outside this PC that new summaries go to when the settings that come back name another
    one than those in use, for example because the backup is from before a change."""
    if incoming is None or not regular_file(incoming / backup.SETTINGS_NAME):
        return None  # the settings stay
    after = _load_settings(incoming)
    if after is None:
        return None
    before = _load_settings(data_dir) or Settings()
    engine = after.default_engine
    if destination_key(after, engine) == destination_key(before, before.default_engine):
        return None
    where, host = destination(after, engine)
    return None if host is None or is_local(after, engine) else where


def _swap(data_dir: Path, record: dict[str, Any]) -> None:
    incoming = _incoming(data_dir, record)
    if incoming is not None and not regular_file(incoming / DB_NAME):
        raise FileNotFoundError("the prepared database is gone")
    # Both databases are read before the files are listed: SQLite removes the write-ahead log beside a
    # database when it closes it, so a list made before that would name files that are gone.
    if incoming is not None and regular_file(data_dir / backup.SETTINGS_NAME):
        # It can have been changed since the restore was prepared.
        _keep_transcription_in(incoming, _load_settings(data_dir))
    aside, info = _new_aside(data_dir, record)
    now_sent_to = _now_sent_to(data_dir, incoming)
    stays = _audio_that_stays(data_dir, record, incoming)
    moves_in = _data_in(incoming) if incoming is not None else []
    moves_out = _moves_out(data_dir, stays, moves_in)
    record.update(
        state="swapping", tries=record["tries"] + 1, aside=aside.relative_to(data_dir).as_posix(),
        out=moves_out, into=moves_in,
    )
    _write_json(data_dir / PENDING_NAME, record)
    if moves_out:
        os.makedirs(extended(aside), exist_ok=True)
        _write_json(aside / ASIDE_INFO_NAME, info)
    for rel in moves_out:
        _move(data_dir, aside, rel)
    for rel in moves_in:
        _move(incoming, data_dir, rel)
    # The point of no return: without the record the data in place counts. Nothing after it may fail.
    _drop_pending(data_dir)
    log.info("restore done: %d items set aside, %d put in place", len(moves_out), len(moves_in))
    _drop_incoming(data_dir, record, used=True)
    remember(data_dir, last={
        "restored_at": backup.utc_now_text(),
        "kind": record.get("kind"),
        "created_at": record.get("created_at"),
        "delete_rule_off": bool(record.get("delete_rule_off")),
        "now_sent_to": now_sent_to,
        "undo_id": f"aside:{aside.name}" if moves_out and info["sound"] else None,
    })


def _take_back(data_dir: Path, record: dict[str, Any]) -> None:
    """Undo the moves of a swap that did not finish. A file is only moved back when it is at its new
    place and its old place is free, so it does not matter how far the swap came."""
    incoming, aside = _incoming(data_dir, record), data_dir / PurePosixPath(record.get("aside") or ".")
    try:
        for rel in reversed(record.get("into") or []):
            if _exists(data_dir / rel) and not _exists(incoming / rel):
                _move(data_dir, incoming, rel)
        for rel in reversed(record.get("out") or []):
            if _exists(aside / rel) and not _exists(data_dir / rel):
                _move(aside, data_dir, rel)
        if record.get("aside"):
            _remove_emptied(aside)
        record.update(state="ready", aside=None, out=[], into=[])
        _write_json(data_dir / PENDING_NAME, record)
    except OSError as exc:
        log.error("data not put back: %s", type(exc).__name__)
        raise RestoreStuck(
            "A restore was cut off and your data could not be put back yet, because"
            f" {_move_reason(exc)}. Nothing was deleted. Close other programs that use the app's data"
            " folder and try again."
        ) from None


def _incoming(data_dir: Path, record: dict[str, Any]) -> Path | None:
    rel = record.get("incoming")
    return data_dir / PurePosixPath(rel) if rel else None


def _data_in(folder: Path) -> list[str]:
    """The database files, settings and meetings' audio folders in a folder, by relative name."""
    names = [n for n in (*DATABASE_FILES, backup.SETTINGS_NAME) if _exists(folder / n)]
    return names + [f"{backup.AUDIO_FOLDER}/{n}" for n in _audio_ids(folder)]


def _audio_ids(folder: Path) -> list[int]:
    entries = scan(folder / backup.AUDIO_FOLDER)
    return sorted(int(e.name) for e in entries if re.fullmatch(r"[1-9][0-9]*", e.name) and real_dir(e))


def _audio_that_stays(data_dir: Path, record: dict[str, Any], incoming: Path | None) -> set[int]:
    """The meetings whose audio stays in place when only the database is restored: those that both
    databases know as the same meeting, since the id of a deleted meeting can be given to another one."""
    if record.get("contents") != "database" or incoming is None:
        return set()
    restored = _meeting_starts(incoming / DB_NAME) or {}
    current = _meeting_starts(data_dir / DB_NAME)
    return {i for i, start in restored.items() if current is None or current.get(i) == start}


def _moves_out(data_dir: Path, stays: set[int], moves_in: Iterable[str]) -> list[str]:
    coming = set(moves_in)
    out = [n for n in DATABASE_FILES if _exists(data_dir / n)]
    if backup.SETTINGS_NAME in coming and _exists(data_dir / backup.SETTINGS_NAME):
        out.append(backup.SETTINGS_NAME)
    for meeting_id in _audio_ids(data_dir):
        rel = f"{backup.AUDIO_FOLDER}/{meeting_id}"
        if meeting_id not in stays or rel in coming:
            out.append(rel)
    return out


def _meeting_starts(database: Path) -> dict[int, str] | None:
    """Each meeting's start time, or None when the database cannot be read."""
    if not regular_file(database):
        return None
    try:
        conn = sqlite3.connect(f"{database.absolute().as_uri()}?mode=rw", uri=True)
        try:
            return dict(conn.execute("SELECT id, started_at FROM meetings").fetchall())
        finally:
            conn.close()
    except sqlite3.Error:
        return None


def _new_aside(data_dir: Path, record: dict[str, Any]) -> tuple[Path, dict[str, Any]]:
    now = datetime.now(UTC)
    aside = _free_aside(data_dir, now)
    database = data_dir / DB_NAME
    sound = regular_file(database) and not safety.database_damaged(database)
    return aside, {
        "created_at": utc_text(now),
        "contents": record.get("contents"),
        "sound": sound,
        "schema_version": _version(database) if sound else None,
    }


def _free_aside(data_dir: Path, now: datetime) -> Path:
    stem = f"{now:%Y%m%dT%H%M%SZ}"
    aside, n = data_dir / ASIDE_FOLDER / stem, 1
    while _exists(aside):
        n += 1
        aside = data_dir / ASIDE_FOLDER / f"{stem}-{n}"
    return aside


def _version(database: Path) -> int | None:
    try:
        conn = sqlite3.connect(f"{database.absolute().as_uri()}?mode=rw", uri=True)
        try:
            return conn.execute("PRAGMA user_version").fetchone()[0]
        finally:
            conn.close()
    except sqlite3.Error:
        return None


def _exists(path: Path) -> bool:
    return os.path.lexists(extended(path))


def _move(source: Path, target: Path, rel: str) -> None:
    _make_folders(target, PurePosixPath(rel).parent)
    old, new = source / PurePosixPath(rel), target / PurePosixPath(rel)
    if _exists(new):
        # os.rename would replace a file outside Windows.
        raise FileExistsError(rel)
    for attempt in range(MOVE_TRIES):
        try:
            os.rename(extended(old), extended(new))
            return
        except PermissionError:
            # On Windows a virus scanner or an indexer can hold a file for a moment.
            if attempt == MOVE_TRIES - 1:
                raise
            time.sleep(MOVE_WAIT_S)


def _move_reason(exc: OSError) -> str:
    if isinstance(exc, PermissionError):
        return "another program is using a file"
    if isinstance(exc, FileNotFoundError):
        return "a file is gone"
    return safety.reason(exc)


def _make_folders(root: Path, rel: PurePosixPath) -> None:
    folder = root
    for part in rel.parts:
        folder = folder / part
        if not os.path.isdir(extended(folder)):
            os.mkdir(extended(folder))


def _remove_emptied(folder: Path) -> None:
    """Remove a set-aside folder that holds nothing any more. One that still holds something stays."""
    try:
        if _exists(folder / backup.AUDIO_FOLDER):
            os.rmdir(extended(folder / backup.AUDIO_FOLDER))
        if [e.name for e in scan(folder)] == [ASIDE_INFO_NAME]:
            os.unlink(extended(folder / ASIDE_INFO_NAME))
        os.rmdir(extended(folder))
    except OSError:
        pass


def _drop_pending(data_dir: Path) -> None:
    path = data_dir / PENDING_NAME
    for attempt in range(MOVE_TRIES):
        try:
            path.unlink(missing_ok=True)
            return
        except PermissionError:
            if attempt == MOVE_TRIES - 1:
                raise
            time.sleep(MOVE_WAIT_S)


def _drop_incoming(data_dir: Path, record: dict[str, Any], *, used: bool = False) -> None:
    incoming = _incoming(data_dir, record)
    if incoming is None:
        return
    if record.get("own"):
        _remove_tree_quietly(incoming)
    elif used:
        _remove_emptied(incoming)


def _clean_leftovers(data_dir: Path) -> None:
    """The copy left by a restore that was cut off before it was ready."""
    leftover = data_dir / INCOMING_NAME
    if not _exists(leftover):
        return
    lock = FileLock(data_dir / backup.LOCK_NAME)
    if lock.acquire():
        try:
            _remove_tree_quietly(leftover)
        finally:
            lock.release()


@contextmanager
def _all_locks(data_dir: Path):
    """Every lock that means someone uses the data; yields whether all of them were free in time."""
    deadline = time.monotonic() + LOCK_WAIT_S
    names = (WORKER_LOCK_NAME, RECORDER_LOCK_NAME, RETENTION_LOCK_NAME, backup.LOCK_NAME)
    held: list[FileLock] = []
    try:
        for name in names:
            lock = FileLock(data_dir / name)
            if not lock.acquire(max(0.0, deadline - time.monotonic())):
                break
            held.append(lock)
        yield len(held) == len(names)
    finally:
        for lock in held:
            lock.release()


# The database at the start


def why_not_open(data_dir: Path, exc: BaseException | None = None) -> Reason | None:
    """Whether the app should offer a restore instead of starting: the database is damaged or from a newer
    version (exc is what opening it gave), or it is gone while there are copies of it or it was backed up
    before. None when it can be opened, or when a restore would not help."""
    database = data_dir / DB_NAME
    if isinstance(exc, safety.DatabaseTooNewError):
        return "newer"
    if exc is not None:
        # An upgrade that cannot make its copy says nothing about why, so the database is looked at.
        return "damaged" if safety.is_damage(exc) or safety.database_damaged(database) else None
    try:
        gone = database.stat().st_size == 0
    except FileNotFoundError:
        gone = True
    except OSError:
        return None
    if not gone:
        return None
    copies = any(item.problem is None for item in list_items(data_dir, None))
    return "missing" if copies or backup.read_records(data_dir)[0] is not None else None


# Remembering the last restore


def read_records(data_dir: Path) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """The last restore that finished, and the last failure after it."""
    data = _read_json(data_dir / RECORD_NAME) or {}
    last, failure = data.get("last"), data.get("failure")
    return (last if isinstance(last, dict) else None), (failure if isinstance(failure, dict) else None)


def remember(data_dir: Path, *, last: dict[str, Any] | None = None, failure: str | None = None) -> None:
    record = {
        "last": last or read_records(data_dir)[0],
        "failure": {"at": backup.utc_now_text(), "error": failure} if failure else None,
    }
    try:
        _write_json(data_dir / RECORD_NAME, record)
    except OSError as exc:
        log.warning("last restore result not saved: %s", type(exc).__name__)


def utc_text(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        with open(extended(path), "rb") as f:
            data = json.loads(f.read())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _write_json(path: Path, data: dict[str, Any]) -> None:
    """In one step, and on the disk before the next move depends on it."""
    scratch = path.with_name(path.name + ".tmp")
    try:
        with open(extended(scratch), "wb") as f:
            f.write(json.dumps(data, indent=2).encode("utf-8"))
            f.flush()
            os.fsync(f.fileno())
        replace_file(Path(extended(scratch)), Path(extended(path)))
    finally:
        try:
            os.unlink(extended(scratch))
        except OSError:
            pass


def _remove_tree_quietly(folder: Path) -> bool:
    try:
        remove_tree(folder)
    except OSError as exc:
        log.warning("restore folder not removed: %s", type(exc).__name__)
        return False
    return True

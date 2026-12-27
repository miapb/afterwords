"""Back up everything to a folder the person chooses: the database, settings.json and the audio.

Each run writes a new folder inside the chosen one. It is built under a hidden name with a marker file
and renamed when complete, so an interrupted run is never taken for a whole backup; such a leftover is
removed at the start of the next run. backup.json lists every file with its size and SHA-256.

The schedule (backup_scheduler) makes the same backups with trigger "scheduled". After each one, the older
scheduled backups this install made are removed, so that the latest SCHEDULED_KEEP stay; a backup made by
hand, by another PC or holding files the app did not write is never removed.

Left out on purpose: the automatic database copies (backups/), compiled and downloaded models
(openvino-cache, speaker-models, models), lock files and scratch files, the audio of a meeting still being
recorded, and the keys, which stay in the credential store. Logs hold sizes, counts and our
own file names only."""
import hashlib
import json
import logging
import os
import shutil
import socket
import sqlite3
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from importlib import metadata
from pathlib import Path, PurePosixPath
from typing import Any

from meetingnotes import exporter, store
from meetingnotes.app import DB_NAME
from meetingnotes.config import Settings, replace_file
from meetingnotes.db.safety import CopyCheckError, check_copy, copy_database, reason
from meetingnotes.locks import FileLock
from meetingnotes.paths import extended as _long
from meetingnotes.paths import is_link, plain, within
from meetingnotes.paths import real_dir as _real_dir
from meetingnotes.paths import regular_file as _regular_file
from meetingnotes.paths import remove_tree as _remove_tree
from meetingnotes.paths import scan as _scan
from meetingnotes.pipeline import TRACK_FILES

log = logging.getLogger(__name__)

SETTINGS_NAME = "settings.json"
AUDIO_FOLDER = "audio"
MANIFEST_NAME = "backup.json"
RECORD_NAME = "last-backup.json"
# The desktop app gives the service its version in this, such as 0.5.0 or, for a test version, 0.5.0-beta.1.
VERSION_ENV = "MEETINGNOTES_APP_VERSION"
MARKER_NAME = "unfinished.json"
FOLDER_PREFIX = "AfterWords backup "
TEMP_PREFIX = ".MeetingNotes unfinished "
LOCK_NAME = "backup.lock"
MANIFEST_FORMAT = 1
TRIGGERS = ("manual", "scheduled")
# Scheduled backups kept in the chosen folder; older ones are removed after a new one finished.
SCHEDULED_KEEP = 4
# The app reminds the person when no full backup has finished for this long.
REMIND_AFTER = timedelta(days=7)
# A backup due this close to its time is made now: a check that comes a little early still counts.
DUE_SLACK = timedelta(hours=1)
CHUNK_BYTES = 1024 * 1024
# Room left over on the target besides the backup itself.
SPACE_MARGIN_BYTES = 64 * 1024 * 1024

# Environment variables naming Windows system folders, which a backup must not go into.
_SYSTEM_FOLDER_VARIABLES = (
    "SystemRoot", "windir", "ProgramFiles", "ProgramFiles(x86)", "ProgramW6432", "ProgramData",
)


class BackupError(Exception):
    """The message is a plain sentence that is safe to show: no meeting text."""


class BackupRefused(BackupError):
    """Nothing was written."""


class BackupBusy(BackupRefused):
    """Another backup holds the lock: started here, from the command line or by the schedule."""


class BackupFailed(BackupError):
    """The run stopped; what it wrote was removed."""


@dataclass(frozen=True)
class Source:
    rel: str
    path: Path
    size: int


@dataclass(frozen=True)
class Plan:
    database: Path
    database_size: int
    files: tuple[Source, ...]
    skipped_recording: tuple[int, ...]

    @property
    def total_bytes(self) -> int:
        return self.database_size + sum(f.size for f in self.files)

    @property
    def file_count(self) -> int:
        return 1 + len(self.files)


@dataclass
class Progress:
    phase: str = "database"
    bytes_done: int = 0
    bytes_total: int = 0
    files_done: int = 0
    files_total: int = 0


@dataclass(frozen=True)
class Result:
    folder: Path
    files: int
    bytes: int
    skipped_recording: int
    gone: int
    created_at: str
    schema_version: int


@dataclass(frozen=True)
class VerifyReport:
    files_checked: int
    problems: list[str] = field(default_factory=list)
    schema_version: int | None = None
    created_at: str | None = None

    @property
    def ok(self) -> bool:
        return not self.problems


def app_version() -> str:
    # The desktop app's own number, which for a test version differs from the package's.
    if version := os.environ.get(VERSION_ENV):
        return version
    try:
        return metadata.version("meetingnotes")
    except metadata.PackageNotFoundError:
        return "unknown"


# The chosen folder


def _key(path: Path | str) -> str:
    # realpath keeps a \\?\ prefix, which would let C:\Windows through written as \\?\C:\Windows.
    return os.path.normcase(os.path.realpath(plain(path)))


def _is_or_within(path_key: str, folder_key: str) -> bool:
    return path_key == folder_key or within(path_key, folder_key)


def rule_problem(
    text: str, data_dir: Path, settings: Settings, space_folders: Iterable[Path]
) -> str | None:
    """Why the folder may not hold backups, without looking at whether it exists; None when it may.
    space_folders are the folders the spaces' exports go to."""
    text = text.strip()
    if not text:
        return "Choose a folder for backups first."
    if not Path(text).is_absolute():
        return "The backup folder must be a full path, such as D:\\Backups."
    key = _key(text)
    if _is_or_within(key, _key(data_dir)):
        return (
            "The backup folder is inside the app's own data folder. Choose a folder outside it, ideally"
            " on another drive."
        )
    for name in _SYSTEM_FOLDER_VARIABLES:
        value = os.environ.get(name)
        if value and Path(value).is_absolute() and _is_or_within(key, _key(value)):
            return "The backup folder is a Windows system folder. Choose another folder."
    app_areas = list(space_folders)
    for notes_folder in (settings.logseq_graph_dir, settings.obsidian_vault_dir):
        if notes_folder:
            app_areas.append(Path(notes_folder))
    if any(_is_or_within(key, _key(area)) for area in app_areas):
        return (
            "The backup folder is inside the export folders, the Logseq graph or the Obsidian vault."
            " Choose another folder."
        )
    return None


def stored_space_folders(data_dir: Path, settings: Settings) -> list[Path]:
    """The folders exports go to, read without upgrading or creating the database."""
    root = exporter.export_dir(settings)
    database = data_dir / DB_NAME
    if _regular_file(database):
        try:
            conn = sqlite3.connect(f"{database.absolute().as_uri()}?mode=ro", uri=True)
            conn.row_factory = sqlite3.Row
            try:
                return exporter.space_folders(conn, settings)
            finally:
                conn.close()
        except sqlite3.Error:
            pass
    return [root]


def folder_problem(
    text: str, data_dir: Path, settings: Settings, space_folders: Iterable[Path]
) -> str | None:
    problem = rule_problem(text, data_dir, settings, space_folders)
    if problem is None and not Path(text.strip()).is_dir():
        problem = "The backup folder does not exist. Connect its drive or choose another folder."
    return problem


def check_folder(text: str, data_dir: Path, settings: Settings, space_folders: Iterable[Path]) -> Path:
    problem = folder_problem(text, data_dir, settings, space_folders)
    if problem:
        raise BackupRefused(problem)
    return Path(text.strip())


# What goes in


def make_plan(data_dir: Path) -> Plan:
    """The files to copy. The audio of a meeting still being recorded is left out: it is being written.
    BackupRefused when there is no database or it cannot be read; a missing one is never created."""
    database = data_dir / DB_NAME
    if not _regular_file(database):
        raise BackupRefused("There is nothing to back up yet: this data folder has no database.")
    try:
        # mode=rw: opening never creates the file, unlike a plain connect.
        conn = sqlite3.connect(f"{database.absolute().as_uri()}?mode=rw", uri=True)
        try:
            conn.row_factory = sqlite3.Row
            recording = {m.id for m in store.meetings_recording(conn)}
            known = store.meeting_ids(conn)
            page_count = conn.execute("PRAGMA page_count").fetchone()[0]
            page_size = conn.execute("PRAGMA page_size").fetchone()[0]
        finally:
            conn.close()
    except sqlite3.Error as exc:
        log.error("backup not started: %s", type(exc).__name__)
        raise BackupRefused("The database could not be read, so the backup did not start.") from None
    files: list[Source] = []
    settings_file = data_dir / SETTINGS_NAME
    if _regular_file(settings_file):
        files.append(Source(SETTINGS_NAME, settings_file, settings_file.stat().st_size))
    skipped: list[int] = []
    found = [e for e in _scan(data_dir / AUDIO_FOLDER) if e.name.isdigit() and _real_dir(e)]
    folders = sorted(found, key=lambda e: int(e.name))
    for entry in folders:
        meeting_id = int(entry.name)
        if meeting_id not in known:
            continue  # left by a delete, removed at the next start
        if meeting_id in recording:
            skipped.append(meeting_id)
            continue
        for name in TRACK_FILES.values():
            path = Path(entry.path) / name
            if _regular_file(path):
                files.append(Source(f"{AUDIO_FOLDER}/{entry.name}/{name}", path, path.stat().st_size))
    return Plan(
        database=database,
        database_size=page_count * page_size,
        files=tuple(files),
        skipped_recording=tuple(skipped),
    )


# Running


class BackupRun:
    """One backup, prepared: the lock is held, leftovers of earlier runs are gone, the space is there and
    the unfinished folder exists. BackupRefused when any of that fails; nothing is kept then. Call run()
    once, or abandon()."""

    def __init__(
        self,
        plan: Plan,
        data_dir: Path,
        target: Path,
        now: Callable[[], datetime] = lambda: datetime.now().astimezone(),
        *,
        trigger: str = "manual",
    ) -> None:
        if trigger not in TRIGGERS:
            raise ValueError(f"unknown trigger {trigger!r}")
        self.plan = plan
        self.trigger = trigger
        self.target = target
        self.data_dir = data_dir
        self.progress = Progress(bytes_total=plan.total_bytes, files_total=plan.file_count)
        self._lock = FileLock(data_dir / LOCK_NAME)
        if not self._lock.acquire():
            raise BackupBusy("A backup is already running.")
        try:
            removed = remove_unfinished(target, data_dir)
            if removed:
                log.info("%d unfinished backup folders from earlier runs removed", removed)
            try:
                _check_space(target, plan.total_bytes)
            except BackupRefused:
                # A full disk must not stop the schedule for good: make room from its own oldest
                # backups, keeping one fewer, and look again. A backup made by hand never does this.
                if trigger != "scheduled" or not prune_scheduled(target, data_dir, SCHEDULED_KEEP - 1):
                    raise
                log.info("older scheduled backups removed to make room")
                _check_space(target, plan.total_bytes)
            self.started = now()
            self.temp = target / f"{TEMP_PREFIX}{self.started:%Y%m%d%H%M%S}-{os.urandom(3).hex()}"
            try:
                os.mkdir(_long(self.temp))
            except OSError as exc:
                raise BackupRefused(f"The backup could not start: {_folder_reason(exc)}.") from None
            try:
                _write_file(self.temp / MARKER_NAME, json.dumps({"owner": owner_key(data_dir)}).encode())
            except OSError as exc:
                _remove_tree_quietly(self.temp)
                raise BackupRefused(f"The backup could not start: {_folder_reason(exc)}.") from None
        except BaseException:
            self._lock.release()
            raise

    def abandon(self) -> None:
        _remove_tree_quietly(self.temp)
        self._lock.release()

    def run(
        self,
        on_progress: Callable[[Progress], None] | None = None,
        stop: threading.Event | None = None,
    ) -> Result:
        """Writes the backup and renames it to its final name. BackupFailed when the run stopped; its
        unfinished folder is removed then. The outcome is remembered in last-backup.json either way."""
        try:
            try:
                result = self._write(on_progress, stop or threading.Event())
            except BackupFailed as exc:
                _remember(self.data_dir, failure=failure_record(str(exc)))
                raise
            except Exception as exc:
                log.error("backup failed: %s", type(exc).__name__)
                message = f"The backup stopped because of an unexpected error ({type(exc).__name__})."
                _remember(self.data_dir, failure=failure_record(message))
                raise BackupFailed(message) from None
            _remember(self.data_dir, last=success_record(result))
            if self.trigger == "scheduled":
                try:
                    removed = prune_scheduled(self.target, self.data_dir, SCHEDULED_KEEP, keep=result.folder)
                except OSError as exc:
                    removed = 0
                    log.warning("older scheduled backups not removed: %s", type(exc).__name__)
                if removed:
                    log.info("%d older scheduled backups removed", removed)
            return result
        finally:
            self._lock.release()

    def _write(self, on_progress: Callable[[Progress], None] | None, stop: threading.Event) -> Result:
        report = on_progress or (lambda p: None)
        plan, temp, progress = self.plan, self.temp, self.progress
        try:
            report(progress)
            entries, schema_version = _copy_all(plan, temp, progress, report, stop)
            progress.phase = "finishing"
            report(progress)
            created_at = self.started.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
            manifest = {
                "format": MANIFEST_FORMAT,
                "app": "meetingnotes",
                "app_version": app_version(),
                "trigger": self.trigger,
                "owner": owner_key(self.data_dir),
                "schema_version": schema_version,
                "created_at": created_at,
                "file_count": len(entries),
                "total_bytes": sum(e["bytes"] for e in entries),
                "files": entries,
            }
            _write_file(temp / MANIFEST_NAME, json.dumps(manifest, indent=2).encode("utf-8"))
            final = _free_name(self.target, self.started)
            os.rename(_long(temp), _long(final))
        except BaseException as exc:
            _remove_tree_quietly(temp)
            if isinstance(exc, BackupFailed):
                raise
            if isinstance(exc, (OSError, sqlite3.Error, CopyCheckError)):
                log.error("backup failed: %s", type(exc).__name__)
                raise BackupFailed(
                    f"The backup stopped: {reason(exc)}. Nothing was kept from this run."
                ) from None
            raise
        _unlink_quietly(final / MARKER_NAME)
        gone = plan.file_count - len(entries)
        result = Result(
            folder=final,
            files=len(entries),
            bytes=manifest["total_bytes"],
            skipped_recording=len(plan.skipped_recording),
            gone=gone,
            created_at=created_at,
            schema_version=schema_version,
        )
        log.info(
            "backup written: %d files, %d bytes, %d recordings left out, %d files gone meanwhile",
            result.files, result.bytes, result.skipped_recording, gone,
        )
        return result


def run_backup(
    plan: Plan,
    data_dir: Path,
    target: Path,
    *,
    on_progress: Callable[[Progress], None] | None = None,
    stop: threading.Event | None = None,
    trigger: str = "manual",
) -> Result:
    return BackupRun(plan, data_dir, target, trigger=trigger).run(on_progress, stop)


def _copy_all(
    plan: Plan,
    temp: Path,
    progress: Progress,
    report: Callable[[Progress], None],
    stop: threading.Event,
) -> tuple[list[dict[str, Any]], int]:
    db_copy = temp / DB_NAME
    copy_database(plan.database, Path(_long(db_copy)))
    schema_version = _version(db_copy)
    check_copy(Path(_long(db_copy)), schema_version)
    entries = [_entry(DB_NAME, db_copy)]
    # The copy's own size, which can differ a little from the estimate.
    progress.bytes_total += entries[0]["bytes"] - plan.database_size
    progress.bytes_done += entries[0]["bytes"]
    progress.files_done = 1
    progress.phase = "files"
    report(progress)
    for source in plan.files:
        _check_stop(stop)
        destination = temp / PurePosixPath(source.rel)
        _make_folders(temp, PurePosixPath(source.rel).parent)
        try:
            digest, size = _copy_file(source.path, destination, progress, report, stop)
        except FileNotFoundError:
            # Audio whose retention time ran out during the backup: it is no longer part of the data.
            progress.bytes_total -= source.size
            progress.files_total -= 1
            report(progress)
            continue
        progress.bytes_total += size - source.size
        progress.files_done += 1
        report(progress)
        entries.append({"path": source.rel, "bytes": size, "sha256": digest})
    return entries, schema_version


def _copy_file(
    source: Path,
    destination: Path,
    progress: Progress,
    report: Callable[[Progress], None],
    stop: threading.Event,
) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with open(_long(source), "rb") as src, open(_long(destination), "xb") as dst:
        while chunk := src.read(CHUNK_BYTES):
            _check_stop(stop)
            dst.write(chunk)
            digest.update(chunk)
            size += len(chunk)
            progress.bytes_done += len(chunk)
            report(progress)
            # Lets the service's other threads run between chunks.
            time.sleep(0)
        dst.flush()
        os.fsync(dst.fileno())
    return digest.hexdigest(), size


def _make_folders(root: Path, rel: PurePosixPath) -> None:
    # One level at a time: os.makedirs cannot walk up an extended-length path.
    folder = root
    for part in rel.parts:
        folder = folder / part
        if not os.path.isdir(_long(folder)):
            os.mkdir(_long(folder))


def _check_stop(stop: threading.Event) -> None:
    if stop.is_set():
        raise BackupFailed("The backup was stopped before it finished. Nothing was kept from this run.")


def _entry(rel: str, path: Path) -> dict[str, Any]:
    digest, size = _hash(path)
    return {"path": rel, "bytes": size, "sha256": digest}


def _hash(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with open(_long(path), "rb") as f:
        while chunk := f.read(CHUNK_BYTES):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def _version(path: Path) -> int:
    conn = sqlite3.connect(_long(path))
    try:
        return conn.execute("PRAGMA user_version").fetchone()[0]
    finally:
        conn.close()


def _write_file(path: Path, data: bytes) -> None:
    with open(_long(path), "xb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def _free_name(target: Path, started: datetime) -> Path:
    stem = f"{FOLDER_PREFIX}{started:%Y-%m-%d %H.%M.%S}"
    path = target / stem
    n = 1
    while os.path.lexists(_long(path)):
        n += 1
        path = target / f"{stem} ({n})"
    return path


def _check_space(target: Path, needed: int) -> None:
    try:
        free = shutil.disk_usage(_long(target)).free
    except OSError as exc:
        raise BackupRefused(f"The backup could not start: {_folder_reason(exc)}.") from None
    if free < needed + SPACE_MARGIN_BYTES:
        raise BackupRefused(
            f"There is not enough free space in the backup folder: the backup needs about"
            f" {human_size(needed + SPACE_MARGIN_BYTES)} and {human_size(free)} is free."
        )


def _folder_reason(exc: OSError) -> str:
    if isinstance(exc, FileNotFoundError):
        return "the backup folder does not exist"
    if isinstance(exc, PermissionError):
        return "the backup folder cannot be written to"
    return reason(exc)


def human_size(size: int) -> str:
    value = float(size)
    for unit in ("bytes", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit in ("bytes", "KB") else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TB"


# Unfinished runs


def owner_key(data_dir: Path) -> str:
    """Tells this install's unfinished folders from another PC's in a shared backup folder."""
    text = f"{socket.gethostname()}|{_key(data_dir)}"
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


def remove_unfinished(target: Path, data_dir: Path) -> int:
    """Remove unfinished backup folders this install left in target: only folders with our hidden name
    that hold our marker. Call it while holding the backup lock."""
    owner = owner_key(data_dir)
    removed = 0
    for entry in _scan(Path(_long(target))):
        if not entry.name.startswith(TEMP_PREFIX) or not _real_dir(entry):
            continue
        marker = Path(entry.path) / MARKER_NAME
        try:
            if is_link(marker) or json.loads(marker.read_bytes()).get("owner") != owner:
                continue
        except (OSError, ValueError, AttributeError):
            continue
        if _remove_tree_quietly(Path(entry.path)):
            removed += 1
    return removed


def _remove_tree_quietly(folder: Path) -> bool:
    try:
        _remove_tree(folder)
    except OSError as exc:
        log.warning("unfinished backup folder not removed: %s", type(exc).__name__)
        return False
    return True


def _unlink_quietly(path: Path) -> None:
    try:
        os.unlink(_long(path))
    except OSError:
        pass


# Checking a backup


def verify_backup(folder: Path) -> VerifyReport:
    """Compares a backup folder with its backup.json: every file there, with its size and hash, and
    nothing else; the database must also pass SQLite's quick check."""
    folder = Path(_long(folder))
    try:
        if is_link(folder / MANIFEST_NAME):
            raise ValueError
        manifest = json.loads((folder / MANIFEST_NAME).read_bytes())
        files = manifest["files"]
        if not isinstance(files, list):
            raise ValueError
    except (OSError, ValueError, KeyError, TypeError):
        return VerifyReport(0, [f"{MANIFEST_NAME} is missing or cannot be read: this is not a whole backup."])
    problems: list[str] = []
    listed: set[str] = set()
    checked = 0
    for item in files:
        rel = item.get("path") if isinstance(item, dict) else None
        if not isinstance(rel, str) or not _safe_rel(rel):
            problems.append(f"{MANIFEST_NAME} lists a file outside the backup folder.")
            continue
        listed.add(rel)
        path = folder / PurePosixPath(rel)
        if _link_on_the_way(folder, rel):
            problems.append(f"{rel} is a link, not a copied file; it was not followed.")
            continue
        if not _regular_file(path):
            problems.append(f"{rel} is missing.")
            continue
        checked += 1
        try:
            digest, size = _hash(path)
        except OSError as exc:
            problems.append(f"{rel} cannot be read ({type(exc).__name__}).")
            continue
        if size != item.get("bytes") or digest != item.get("sha256"):
            problems.append(f"{rel} has changed since the backup was made.")
        elif rel == DB_NAME:
            try:
                check_copy(path, manifest.get("schema_version"))
            except (sqlite3.Error, CopyCheckError):
                problems.append(f"{DB_NAME} does not pass the database check.")
    if DB_NAME not in listed:
        problems.append(f"{MANIFEST_NAME} lists no database.")
    files_found, links = _files_under(folder)
    for rel in files_found:
        if rel not in listed and rel not in (MANIFEST_NAME, MARKER_NAME):
            problems.append(f"{rel} is not part of the backup.")
    for rel in links:
        if rel not in listed:
            problems.append(f"{rel} is a link, not part of the backup; it was not followed.")
    return VerifyReport(
        files_checked=checked,
        problems=problems,
        schema_version=manifest.get("schema_version"),
        created_at=manifest.get("created_at"),
    )


def _safe_rel(rel: str) -> bool:
    parts = PurePosixPath(rel).parts
    if not parts or rel.startswith("/") or ":" in rel or "\\" in rel:
        return False
    return ".." not in parts


def _link_on_the_way(folder: Path, rel: str) -> bool:
    path = folder
    for part in PurePosixPath(rel).parts:
        path = path / part
        if is_link(path):
            return True
    return False


def _files_under(folder: Path) -> tuple[list[str], list[str]]:
    """The files in a backup folder, and the links in it, which are listed but never entered."""
    found: list[str] = []
    links: list[str] = []
    for here, dirs, names in os.walk(folder):
        for name in [*dirs, *names]:
            if is_link(Path(here) / name):
                links.append((Path(here) / name).relative_to(folder).as_posix())
        dirs[:] = [d for d in dirs if not is_link(Path(here) / d)]
        for name in names:
            if not is_link(Path(here) / name):
                found.append((Path(here) / name).relative_to(folder).as_posix())
    return sorted(found), sorted(links)


# Remembering the last run


def success_record(result: Result) -> dict[str, Any]:
    return {
        "created_at": result.created_at,
        "folder": str(result.folder),
        "bytes": result.bytes,
        "files": result.files,
        "skipped_recording": result.skipped_recording,
    }


def utc_now_text() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def failure_record(message: str) -> dict[str, Any]:
    return {"at": utc_now_text(), "error": message}


def read_records(data_dir: Path) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """The last backup that finished and the last failure after it, as last-backup.json holds them.
    Read fresh each time: a backup from the command line writes it while the service runs."""
    try:
        data = json.loads((data_dir / RECORD_NAME).read_bytes())
    except (OSError, ValueError):
        return None, None
    if not isinstance(data, dict):
        return None, None
    last, failure = data.get("last"), data.get("failure")
    return (last if isinstance(last, dict) else None), (failure if isinstance(failure, dict) else None)


def _remember(
    data_dir: Path, *, last: dict[str, Any] | None = None, failure: dict[str, Any] | None = None
) -> None:
    # Only a run writes this, and only while it holds the backup lock, so two never write at once.
    # A finished run clears the failure; a failed one keeps the last good backup.
    record = {"last": last or read_records(data_dir)[0], "failure": failure}
    path = data_dir / RECORD_NAME
    scratch = path.with_name(path.name + ".tmp")
    try:
        scratch.write_bytes(json.dumps(record, indent=2).encode("utf-8"))
        replace_file(scratch, path)
    except OSError as exc:
        log.warning("last backup result not saved: %s", type(exc).__name__)
    finally:
        _unlink_quietly(scratch)


# The schedule and the reminder


def parse_time(text: object) -> datetime | None:
    """A time as last-backup.json holds it (ISO 8601, UTC with Z); None when it is missing or out of shape."""
    if not isinstance(text, str):
        return None
    try:
        value = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def last_backup_at(data_dir: Path) -> datetime | None:
    """When the last full backup that finished was taken, made by hand or by the schedule."""
    last, _ = read_records(data_dir)
    return parse_time(last.get("created_at")) if last else None


def is_due(last: datetime | None, every_days: int, now: datetime) -> bool:
    """Whether the schedule should make a backup now. A last backup that lies more than a day ahead of
    the clock is taken as a sign of a wrong clock, so the backup is made rather than put off for good."""
    if every_days <= 0:
        return False
    if last is None or last - now > timedelta(days=1):
        return True
    return now - last >= timedelta(days=every_days) - DUE_SLACK


def next_due(last: datetime | None, every_days: int, now: datetime) -> datetime | None:
    """When the schedule makes the next backup; now when one is due already, None when it is off."""
    if every_days <= 0:
        return None
    if is_due(last, every_days, now):
        return now
    assert last is not None
    return last + timedelta(days=every_days)


def needs_reminder(last: datetime | None, has_meetings: bool, now: datetime) -> bool:
    """Remind the person when there are meetings and no full backup finished in the last REMIND_AFTER."""
    if not has_meetings:
        return False
    return last is None or now - last >= REMIND_AFTER or last - now > timedelta(days=1)


def has_meetings(data_dir: Path) -> bool:
    """Whether the database holds any meeting, read without upgrading or creating it."""
    database = data_dir / DB_NAME
    if not _regular_file(database):
        return False
    try:
        conn = sqlite3.connect(f"{database.absolute().as_uri()}?mode=ro", uri=True)
        try:
            return conn.execute("SELECT 1 FROM meetings LIMIT 1").fetchone() is not None
        finally:
            conn.close()
    except sqlite3.Error:
        # Unreadable: a reminder to back up does no harm then.
        return True


def prune_scheduled(
    target: Path,
    data_dir: Path,
    keep_count: int,
    *,
    keep: Path | None = None,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> int:
    """Remove the scheduled backups this install made in target, except the newest keep_count and keep.
    One dated more than a day ahead of the clock (made while the clock was wrong) counts as the oldest,
    so that it cannot push out the real ones.
    A folder is removed only when its backup.json says scheduled and names this install, and it holds
    nothing but the files listed there: a backup made by hand, by another PC, or with files someone
    added stays. Call it while holding the backup lock."""
    owner = owner_key(data_dir)
    found: list[tuple[datetime, Path]] = []
    for entry in _scan(Path(_long(target))):
        if not entry.name.startswith(FOLDER_PREFIX) or not _real_dir(entry):
            continue
        folder = Path(entry.path)
        created = _scheduled_backup_time(folder, owner)
        if created is not None:
            found.append((created, folder))
    latest = now() + timedelta(days=1)
    oldest = datetime.min.replace(tzinfo=UTC)
    found.sort(key=lambda item: item[0] if item[0] <= latest else oldest, reverse=True)
    keep_key = _key(keep) if keep is not None else None
    removed = 0
    for _, folder in found[keep_count:]:
        if _key(folder) == keep_key:
            continue
        if _remove_tree_quietly(folder):
            removed += 1
    return removed


def _scheduled_backup_time(folder: Path, owner: str) -> datetime | None:
    """When a scheduled backup of this install was taken; None for any folder that must stay."""
    manifest_path = folder / MANIFEST_NAME
    try:
        if is_link(manifest_path):
            return None
        manifest = json.loads(manifest_path.read_bytes())
    except (OSError, ValueError):
        return None
    if not isinstance(manifest, dict):
        return None
    if manifest.get("trigger") != "scheduled" or manifest.get("owner") != owner:
        return None
    created = parse_time(manifest.get("created_at"))
    files = manifest.get("files")
    if created is None or not isinstance(files, list):
        return None
    listed = {item.get("path") for item in files if isinstance(item, dict)}
    try:
        found, links = _files_under(folder)
    except OSError:
        return None
    if links or any(rel not in listed and rel != MANIFEST_NAME for rel in found):
        return None
    return created

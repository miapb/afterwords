"""The copy of the database written once a day, before an upgrade and before a retention run that
deletes, and the refusal to open a newer database.

Copies go through SQLite's online backup API, so they are consistent while other processes write."""
import errno
import logging
import os
import re
import sqlite3
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

log = logging.getLogger(__name__)

AUTO_FOLDER = "backups"
AUTO_KEEP = 5
AUTO_PREFIX = "meetingnotes"
# Copies made before a retention run deletes: their own name and limit, so they never push out the
# copies made before an upgrade.
RETENTION_PREFIX = "meetingnotes.retention"
RETENTION_KEEP = 3
# Copies made once a day when something changed (see daily_copy).
DAILY_PREFIX = "meetingnotes.daily"
DAILY_KEEP = 5
# The one from before the first test version of the app (see trial_copy).
TRIAL_PREFIX = "meetingnotes.before-test"


def _copy_name(prefix: str) -> re.Pattern[str]:
    return re.compile(rf"^{re.escape(prefix)}\.v(\d+)\.(\d{{8}}T\d{{6}}Z)(?:-(\d+))?\.db$")


AUTO_NAME = _copy_name(AUTO_PREFIX)
RETENTION_NAME = _copy_name(RETENTION_PREFIX)
# A scratch copy left by a process that died while writing; younger ones may still be written.
_SCRATCH_NAME = re.compile(
    r"^meetingnotes(?:\.retention|\.daily|\.before-test)?\.v\d+\.\d{8}T\d{6}Z(?:-\d+)?\.db\.[0-9a-f]{8}\.tmp$"
)
STALE_SCRATCH_S = 3600.0
# Windows: ERROR_HANDLE_DISK_FULL and ERROR_DISK_FULL.
_DISK_FULL_WINERRORS = (39, 112)


class DatabaseTooNewError(RuntimeError):
    """The message is the plain sentence to show."""


class UpgradeBackupError(RuntimeError):
    """The message is the plain sentence to show."""


class CopyCheckError(RuntimeError):
    pass


@dataclass(frozen=True)
class AutoBackup:
    path: Path
    version: int
    created_at: datetime
    size: int


def too_new_message(found: int, known: int) -> str:
    return (
        "This database was written by a newer version of the app (database version"
        f" {found}; this version knows up to {known}). Install the newer version again, or restore a"
        " backup made with this one. The database was not changed."
    )


def reason(exc: BaseException) -> str:
    """A short, safe reason for a failed copy: never a path or a message from the system."""
    if is_disk_full(exc):
        return "the disk is full"
    if isinstance(exc, PermissionError):
        return "the folder cannot be written to"
    if isinstance(exc, CopyCheckError):
        return "the copy did not pass its check"
    if isinstance(exc, FileNotFoundError):
        return "the folder is gone"
    return f"an error occurred ({type(exc).__name__})"


def is_damage(exc: BaseException | None) -> bool:
    """Whether SQLite found the database file itself broken, not just busy, missing or full."""
    code = getattr(exc, "sqlite_errorcode", None)
    # The low byte is the primary code; the rest says where it was found.
    return code is not None and code & 0xFF in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB)


def database_damaged(path: Path) -> bool:
    """Whether the database file fails SQLite's quick check. False when it is sound, and when that
    cannot be told (it is missing or locked)."""
    if not path.is_file():
        return False
    try:
        # mode=rw: opening never creates the file, and a write-ahead log beside it is read too.
        conn = sqlite3.connect(f"{path.absolute().as_uri()}?mode=rw", uri=True)
        try:
            return conn.execute("PRAGMA quick_check(1)").fetchone()[0] != "ok"
        finally:
            conn.close()
    except sqlite3.Error as exc:
        return is_damage(exc)


def is_busy(exc: BaseException) -> bool:
    """Whether something else held the database for longer than a write waits."""
    code = getattr(exc, "sqlite_errorcode", None)
    return code is not None and code & 0xFF in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)


def is_disk_full(exc: BaseException) -> bool:
    if isinstance(exc, OSError):
        return exc.errno == errno.ENOSPC or getattr(exc, "winerror", None) in _DISK_FULL_WINERRORS
    return isinstance(exc, sqlite3.Error) and "full" in str(exc).lower()


def database_file(conn) -> Path | None:
    """The main database's file, or None for a database in memory or a temporary one."""
    for row in conn.execute("PRAGMA database_list").fetchall():
        if row[1] == "main":
            return Path(row[2]) if row[2] else None
    return None


def stored_version(path: Path) -> int:
    """The database's user_version."""
    conn = sqlite3.connect(path)
    try:
        return conn.execute("PRAGMA user_version").fetchone()[0]
    finally:
        conn.close()


def copy_database(source: Path, target: Path) -> None:
    """A consistent copy into a new file, in rollback-journal mode so it is one file on its own."""
    src = sqlite3.connect(source)
    try:
        dst = sqlite3.connect(target)
        try:
            # One step: a stepped copy starts over whenever another process writes, which can be forever.
            src.backup(dst)
            dst.execute("PRAGMA journal_mode = DELETE")
        finally:
            dst.close()
        # The SQLite of an iPhone leaves these behind. They hold nothing for a file in this mode.
        for left in ("-shm", "-wal"):
            target.with_name(target.name + left).unlink(missing_ok=True)
    finally:
        src.close()


def check_copy(path: Path, version: int | None) -> None:
    """CopyCheckError unless the copy passes SQLite's quick check and has the given user_version."""
    if not path.is_file():
        raise CopyCheckError("no copy")
    conn = sqlite3.connect(path)
    try:
        if conn.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise CopyCheckError("quick_check failed")
        if conn.execute("PRAGMA user_version").fetchone()[0] != version:
            raise CopyCheckError("version differs")
    finally:
        conn.close()


def auto_folder(data_dir: Path) -> Path:
    return data_dir / AUTO_FOLDER


def back_up_before_upgrade(db_path: Path, version: int) -> Path:
    """Writes and checks backups/meetingnotes.v<version>.<UTC time>.db next to the database, then keeps
    the newest AUTO_KEEP. UpgradeBackupError when the copy cannot be written or does not check out."""
    try:
        made = safety_copy(db_path, version, purpose="the upgrade")
        assert made is not None  # only unless_same_as gives None
        return made
    except SafetyCopyError as exc:
        raise UpgradeBackupError(
            f"The app was not started: before upgrading the database it makes a safety copy, and that"
            f" copy could not be made because {exc}. The database was not changed."
        ) from None


class SafetyCopyError(RuntimeError):
    """The message is the short reason from reason()."""


def safety_copy(
    db_path: Path,
    version: int,
    *,
    purpose: str,
    prefix: str = AUTO_PREFIX,
    keep: int = AUTO_KEEP,
    unless_same_as: Path | None = None,
) -> Path | None:
    """The checked copy in the backups folder; the newest `keep` copies with this prefix are kept, and
    the new copy is never pruned. None when it holds the same as unless_same_as: it is not kept then.
    SafetyCopyError when it cannot be written or does not check out."""
    folder = auto_folder(db_path.parent)
    scratch: Path | None = None
    try:
        folder.mkdir(exist_ok=True)
        _drop_stale_scratch(folder)
        target = _free_name(folder, prefix, version, datetime.now(UTC))
        scratch = target.with_name(f"{target.name}.{os.urandom(4).hex()}.tmp")
        copy_database(db_path, scratch)
        check_copy(scratch, version)
        if unless_same_as is not None and same_content(scratch, unless_same_as):
            return None
        os.replace(scratch, target)
        scratch = None
    except (OSError, sqlite3.Error, CopyCheckError) as exc:
        log.error("database copy for %s failed: %s", purpose, type(exc).__name__)
        raise SafetyCopyError(reason(exc)) from None
    finally:
        if scratch is not None:
            _unlink_quietly(scratch)
    log.info("database version %d copied to %s for %s", version, target.name, purpose)
    prune(folder, keep, spare=target, prefix=prefix)
    return target


# What SQLite changes in the header without a change of the content: the journal mode, the change
# counter, and the version that wrote it last.
_HEADER_NOISE = ((18, 20), (24, 28), (92, 100))


def same_content(a: Path, b: Path) -> bool:
    """Whether two copies of the database hold the same pages. False when one cannot be read."""
    try:
        if a.stat().st_size != b.stat().st_size:
            return False
        with open(a, "rb") as fa, open(b, "rb") as fb:
            first_a, first_b = bytearray(fa.read(100)), bytearray(fb.read(100))
            for start, end in _HEADER_NOISE:
                first_a[start:end] = first_b[start:end] = b""
            if first_a != first_b:
                return False
            while chunk := fa.read(1024 * 1024):
                if chunk != fb.read(1024 * 1024):
                    return False
        return True
    except OSError:
        return False


def _free_name(folder: Path, prefix: str, version: int, moment: datetime) -> Path:
    """Numbered after every copy of the same second, never into a gap that pruning left: the copy would
    count as older than it is."""
    stamp = moment.strftime("%Y%m%dT%H%M%SZ")
    pattern = _copy_name(prefix)
    matches = (pattern.match(entry.name) for entry in os.scandir(folder))
    n = max((int(m[3] or 1) for m in matches if m and m[2] == stamp), default=0) + 1
    suffix = f"-{n}" if n > 1 else ""
    return folder / f"{prefix}.v{version}.{stamp}{suffix}.db"


def list_auto_backups(data_dir: Path, prefix: str = AUTO_PREFIX) -> list[AutoBackup]:
    """Our own copies with this prefix in the backups folder, newest first: by default those made
    before an upgrade."""
    pattern = _copy_name(prefix)
    folder = auto_folder(data_dir)
    found: list[tuple[tuple[str, int], AutoBackup]] = []
    try:
        entries = list(os.scandir(folder))
    except OSError:
        return []
    for entry in entries:
        match = pattern.match(entry.name)
        if not match or not entry.is_file(follow_symlinks=False):
            continue
        try:
            created = datetime.strptime(match[2], "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
        except ValueError:
            continue  # digits that are no date: not one of ours
        backup = AutoBackup(
            path=Path(entry.path),
            version=int(match[1]),
            created_at=created,
            size=entry.stat(follow_symlinks=False).st_size,
        )
        found.append(((match[2], int(match[3] or 1)), backup))
    found.sort(key=lambda item: item[0], reverse=True)
    return [backup for _, backup in found]


def prune(folder: Path, keep: int = AUTO_KEEP, spare: Path | None = None, prefix: str = AUTO_PREFIX) -> int:
    """Delete our own copies with this prefix beyond the newest `keep`, never `spare`. Returns the
    number deleted."""
    deleted = 0
    for backup in list_auto_backups(folder.parent, prefix)[keep:]:
        # A clock that was once ahead leaves copies "newer" than the one just made.
        if backup.path != spare and _unlink_quietly(backup.path):
            deleted += 1
    if deleted:
        log.info("%d older database copies deleted", deleted)
    return deleted


def _drop_stale_scratch(folder: Path) -> None:
    now = time.time()
    for entry in os.scandir(folder):
        if not _SCRATCH_NAME.match(entry.name) or not entry.is_file(follow_symlinks=False):
            continue
        try:
            old = now - entry.stat(follow_symlinks=False).st_mtime > STALE_SCRATCH_S
        except OSError:
            continue
        if old:
            _unlink_quietly(Path(entry.path))


def _unlink_quietly(path: Path) -> bool:
    try:
        path.unlink()
    except FileNotFoundError:
        return False
    except OSError as exc:
        log.warning("database copy not deleted: %s", type(exc).__name__)
        return False
    return True

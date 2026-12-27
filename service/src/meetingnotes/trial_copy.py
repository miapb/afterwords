"""The copy of the database from before a test version of the app.

A test version (its number has a part such as -beta.1) comes before a release and can have faults. So the
first time one starts, it copies the database before it opens it, also when it changes nothing in how the
database is built. The next test versions keep that copy. It is deleted KEEP_DAYS after a normal version has
opened the database again.

The desktop app gives its version (backup.VERSION_ENV). Without it nothing is copied: somebody started the
service by hand."""
import json
import logging
import os
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from meetingnotes import backup
from meetingnotes.config import replace_file
from meetingnotes.db import safety

log = logging.getLogger(__name__)

KEEP_DAYS = 30
# In the data folder. "in_use": a test version was the last one that opened the database; "left_at": when a
# normal version opened it after that.
STATE_NAME = "test-version.json"


def before_opening(db_path: Path, version: str | None) -> None:
    """Call at the start of the service, before anything opens the database.
    UpgradeBackupError when a copy is needed and cannot be made: the database must not be opened then."""
    if not version or "-" not in version or _in_use(db_path.parent):
        return
    data_dir = db_path.parent
    made = None
    try:
        if db_path.is_file() and db_path.stat().st_size > 0:
            made = safety.safety_copy(
                db_path,
                safety.stored_version(db_path),
                purpose="the first start of a test version",
                prefix=safety.TRIAL_PREFIX,
                keep=1,
            )
        # Last: a start that is cut off before this copies again, and the database was not opened yet.
        _write(data_dir, {"in_use": True})
    except (safety.SafetyCopyError, OSError, sqlite3.Error) as exc:
        if made is not None:
            made.unlink(missing_ok=True)
        why = exc if isinstance(exc, safety.SafetyCopyError) else safety.reason(exc)
        raise safety.UpgradeBackupError(
            "The app was not started: a test version first makes a copy of your meetings, and that copy could"
            f" not be made because {why}. Your meetings were not changed."
        ) from None


def opened(data_dir: Path, version: str | None, now: datetime | None = None) -> None:
    """Call when this version has opened the database. For a normal version after test versions, the days of
    the copy begin. Not before: a version that cannot read the database needs the copy to go back."""
    if not version or "-" in version:
        return
    noted = _read(data_dir).get("in_use")
    # Without a note a copy counts too: who goes back by hand, as in GUIDE.md, moves the note away.
    if noted is False or (noted is not True and not _copies(data_dir)):
        return
    left_at = (now or datetime.now(UTC)).isoformat(timespec="seconds")
    try:
        _write(data_dir, {"in_use": False, "left_at": left_at})
    except OSError as exc:
        # The next start tries again; until then the copy is only kept longer.
        log.warning("leaving the test version not noted: %s", type(exc).__name__)


def _in_use(data_dir: Path) -> bool:
    """Whether a test version was the last one that opened the database."""
    noted = _read(data_dir).get("in_use")
    if isinstance(noted, bool):
        return noted
    # A note that cannot be read any more: the copy that is there is still the one from before.
    return (data_dir / STATE_NAME).exists() and bool(_copies(data_dir))


def _copies(data_dir: Path) -> list[safety.AutoBackup]:
    return safety.list_auto_backups(data_dir, safety.TRIAL_PREFIX)


def expires_at(data_dir: Path) -> datetime | None:
    """When the copy is deleted; None while a test version is in use."""
    left_at = backup.parse_time(_read(data_dir).get("left_at"))
    return left_at + timedelta(days=KEEP_DAYS) if left_at is not None else None


def prune(data_dir: Path, now: datetime | None = None) -> int:
    """Delete the copy when its time has come. Returns the number deleted."""
    due = expires_at(data_dir)
    if due is None or due > (now or datetime.now(UTC)):
        return 0
    deleted = safety.prune(safety.auto_folder(data_dir), keep=0, prefix=safety.TRIAL_PREFIX)
    if not _copies(data_dir):
        (data_dir / STATE_NAME).unlink(missing_ok=True)
    return deleted


def _read(data_dir: Path) -> dict[str, Any]:
    try:
        state = json.loads((data_dir / STATE_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


def _write(data_dir: Path, state: dict[str, Any]) -> None:
    target = data_dir / STATE_NAME
    scratch = target.with_name(f"{STATE_NAME}.{os.getpid()}.tmp")
    try:
        with open(scratch, "w", encoding="utf-8") as file:
            file.write(json.dumps(state))
            file.flush()
            os.fsync(file.fileno())
        replace_file(scratch, target)
    finally:
        scratch.unlink(missing_ok=True)

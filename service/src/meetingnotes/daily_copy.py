"""The daily safety copy: a checked copy of the database in the app's own backups folder, at most once a
day and only when something changed. It holds no audio, and does not replace a backup on another drive.

The copies have their own name and limit (safety.DAILY_KEEP), so they never push out those made before an
upgrade or before old meetings are deleted. A copy that fails its check is never kept, so a damaged
database cannot push out the good copies; the look then says that the database is damaged."""
import logging
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

from meetingnotes.db import safety

log = logging.getLogger(__name__)

# The first look comes soon after the start, for days when the app is open only for a short meeting.
FIRST_LOOK_AFTER_S = 60.0

Outcome = Literal["not_due", "unchanged", "done", "failed", "damaged"]


class DailyCopy:
    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        # The files as they were when a look found nothing changed: no new copy is made just to
        # compare it again until they change.
        self._unchanged: tuple | None = None

    def look(self, now: datetime | None = None) -> Outcome:
        now = now or datetime.now(UTC)
        if not self._db_path.is_file():
            return "not_due"
        # A copy dated after tomorrow was made while the clock was wrong; it says nothing about today.
        copies = [
            c for c in safety.list_auto_backups(self._db_path.parent, safety.DAILY_PREFIX)
            if c.created_at <= now + timedelta(days=1)
        ]
        latest = copies[0] if copies else None
        if latest is not None and latest.created_at.astimezone().date() >= now.astimezone().date():
            return "not_due"
        files = self._signature()
        if files == self._unchanged:
            return "unchanged"
        try:
            made = safety.safety_copy(
                self._db_path,
                safety.stored_version(self._db_path),
                purpose="the daily copy",
                prefix=safety.DAILY_PREFIX,
                keep=safety.DAILY_KEEP,
                unless_same_as=latest.path if latest else None,
            )
        except (safety.SafetyCopyError, sqlite3.Error):
            if safety.database_damaged(self._db_path):
                log.error("the daily copy found the database damaged")
                return "damaged"
            return "failed"
        if made is None:
            self._unchanged = files
            return "unchanged"
        return "done"

    def _signature(self) -> tuple:
        found = []
        for path in (self._db_path, self._db_path.with_name(self._db_path.name + "-wal")):
            try:
                info = path.stat()
                found.append((info.st_size, info.st_mtime_ns))
            except OSError:
                found.append(None)
        return tuple(found)

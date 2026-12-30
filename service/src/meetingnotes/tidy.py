"""Removes what a deleted meeting leaves in the database's files. connect() has SQLite overwrite deleted
rows, but the search tables keep their words until they are merged, and the write-ahead log keeps older
pages. A database from before migration 045 is written anew once.

What is left to do is stored (the tidy table), so a stop at any point only means that it is done later.

Names from an invitation that nobody chose go here too, once they are old enough."""

import contextlib
import logging
import shutil
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

from meetingnotes import store
from meetingnotes.app import Deps
from meetingnotes.db import safety
from meetingnotes.pipeline import iso

log = logging.getLogger(__name__)

LOOK_EVERY_S = 10.0
AFTER_ERROR_S = 600.0
BETWEEN_STEPS_S = 0.05
# At the end, when a meeting may have been deleted just before. What is left then waits for the next start.
AT_STOP_S = 3.0
# The search tables with text of meetings, and the column of each.
_SEARCH = {
    "segments_fts": "text",
    "summaries_fts": "body_markdown",
    "notes_fts": "body_markdown",
    "other_notes_fts": "body_markdown",
    "comparisons_fts": "body_markdown",
}
# Up to this many pages (about 40 hours of meetings) a search table is made anew in a moment.
_SMALL_PAGES = 1000
# Pages written in one go in a larger one, so that others wait only a moment for their turn to write.
_MERGE_PAGES = 500
# A word that no meeting has. SQLite can leave out its beginning, so the end is what is looked for.
_PROBE, _PROBE_END = "zzqxjtidyqxjzz", "tidyqxjzz"
# Writing the file anew needs a copy of it on the way, and one in the write-ahead log.
_REWRITE_COPIES = 2
_REWRITE_SPARE_BYTES = 100 * 1024 * 1024
# It is done at the start, which must not be slow or cut off every time when it doesn't work out.
_REWRITE_AGAIN_AFTER = timedelta(days=7)


def loop(
    connect: Callable[[], sqlite3.Connection], stop: threading.Event, damaged: Callable[[], None]
) -> None:
    """Looks for deleted meetings until stop is set, on its own connection. Calls damaged when it finds the
    database broken, which should set stop: nothing more is written to it then."""
    conn = connect()
    wait = LOOK_EVERY_S
    try:
        while not stop.wait(wait):
            # A pause between the steps, so that others who write don't wait for all of them.
            wait = _try(conn, lambda: stop.wait(BETWEEN_STEPS_S), damaged)
    finally:
        conn.close()


def clean_at_stop(conn: sqlite3.Connection) -> None:
    until = time.monotonic() + AT_STOP_S
    _try(conn, lambda: time.monotonic() > until, lambda: None)


def _try(conn: sqlite3.Connection, stopped: Callable[[], bool], damaged: Callable[[], None]) -> float:
    """Cleans; how long to wait until the next look."""
    try:
        store.forget_old_invited(conn, datetime.now(UTC))
        clean(conn, stopped)
    except sqlite3.Error as exc:
        log.warning("deleted text not removed from the database yet: %s", type(exc).__name__)
        if safety.is_damage(exc):
            damaged()
        # Someone else writing is over soon; a full disk is not.
        if (getattr(exc, "sqlite_errorcode", None) or 0) & 0xFF != sqlite3.SQLITE_BUSY:
            return AFTER_ERROR_S
    return LOOK_EVERY_S


def clean(conn: sqlite3.Connection, stopped: Callable[[], bool] = lambda: False) -> bool:
    """Removes what is left of the meetings deleted so far. False when that is not done yet."""
    deletes = conn.execute("SELECT deletes FROM tidy").fetchone()[0]
    if not deletes:
        return True
    for table, column in _SEARCH.items():
        if not _clean_search(conn, table, column, stopped):
            return False
    if not _empty_log(conn):
        return False
    # Not to 0: another meeting may have been deleted since.
    conn.execute("UPDATE tidy SET deletes = deletes - ?", (deletes,))
    log.info("deleted text removed from the database")
    return True


def _clean_search(
    conn: sqlite3.Connection, table: str, column: str, stopped: Callable[[], bool]
) -> bool:
    """Drops the words of deleted rows, which stay in a search table beside a note that they are deleted.
    False when stopped."""
    if stopped():
        return False
    if conn.execute(f"SELECT COUNT(*) FROM {table}_data").fetchone()[0] > _SMALL_PAGES:
        # A row put in and taken out again. SQLite drops such words when a merge takes in the oldest part
        # of the table too, which it does when there is something new; and this one shows whether it did.
        with store.transaction(conn):
            conn.execute(f"INSERT INTO {table} (rowid, {column}) VALUES (-1, ?)", (_PROBE,))
            conn.execute(
                f"INSERT INTO {table} ({table}, rowid, {column}) VALUES ('delete', -1, ?)", (_PROBE,)
            )
        if not _merge(conn, table, stopped):
            return False
        left = f"SELECT EXISTS (SELECT 1 FROM {table}_data WHERE instr(block, CAST(? AS BLOB)))"
        if not conn.execute(left, (_PROBE_END,)).fetchone()[0]:
            return True
        log.info("%s is made anew: merging it left deleted words", table)
    _rebuild(conn, table)
    return True


def _rebuild(conn: sqlite3.Connection, table: str) -> None:
    conn.execute(f"INSERT INTO {table} ({table}) VALUES ('rebuild')")


def _merge(conn: sqlite3.Connection, table: str, stopped: Callable[[], bool]) -> bool:
    """Merges the whole search table in small steps. False when stopped."""
    pages = -_MERGE_PAGES  # negative starts it, positive goes on
    while True:
        before = conn.total_changes
        conn.execute(f"INSERT INTO {table} ({table}, rank) VALUES ('merge', ?)", (pages,))
        if conn.total_changes - before < 2:  # what SQLite says to look for: nothing was left to merge
            return True
        if stopped():
            return False
        pages = _MERGE_PAGES


def _empty_log(conn: sqlite3.Connection) -> bool:
    """Empties the write-ahead log. False when someone else reads or writes just now: others would have to
    wait for this one if it waited for them."""
    patience = conn.execute("PRAGMA busy_timeout").fetchone()[0]
    conn.execute("PRAGMA busy_timeout = 0")
    try:
        return conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] == 0
    finally:
        conn.execute(f"PRAGMA busy_timeout = {patience}")


def rewrite_once(deps: Deps, now: datetime | None = None) -> bool:
    """Writes the whole database anew, once, without its unused parts. For the start of the service. SQLite
    puts the new one in place in one step, so after a full disk or a stop halfway the database is as it was.
    True when it was done now."""
    now = now or datetime.now(UTC)
    try:
        with contextlib.closing(deps.connect()) as conn, _alone(deps) as alone:
            if alone:
                _remove_left_copies(deps.data_dir)
            wanted, tried_at = conn.execute("SELECT rewrite, rewrite_tried_at FROM tidy").fetchone()
            if not wanted or (tried_at and iso(now - _REWRITE_AGAIN_AFTER) < tried_at <= iso(now)):
                return False
            needed = deps.db_path.stat().st_size * _REWRITE_COPIES + _REWRITE_SPARE_BYTES
            if not alone or shutil.disk_usage(deps.data_dir).free < needed:
                why = "too little space on the disk" if alone else "something else is using it"
                log.warning("the database is not written anew yet: %s", why)
                return False
            log.info("writing the database anew, once; a large one takes a few minutes")
            conn.execute("UPDATE tidy SET rewrite_tried_at = ?", (iso(now),))
            for table in _SEARCH:
                _rebuild(conn, table)
            _vacuum(conn, deps.data_dir)
            conn.execute("UPDATE tidy SET rewrite = 0")
            _empty_log(conn)
    except (sqlite3.Error, OSError) as exc:
        log.warning("the database is not written anew yet: %s", type(exc).__name__)
        return False
    log.info("the database was written anew")
    return True


@contextlib.contextmanager
def _alone(deps: Deps) -> Iterator[bool]:
    """Whether nothing records or processes meetings, and keeps it so: they could not write meanwhile."""
    locks = [deps.worker_lock(), deps.recorder_lock()]
    try:
        yield all([lock.acquire() for lock in locks])
    finally:
        for lock in locks:
            lock.release()


def _vacuum(conn: sqlite3.Connection, folder: Path) -> None:
    """The copy that SQLite makes on the way goes beside the database, not to the system's temporary folder:
    it holds every meeting, and that folder can be on another disk. SQLite deletes it by itself, except after
    a power cut on Windows (see _remove_left_copies)."""
    quoted = str(folder).replace("'", "''")
    conn.execute(f"PRAGMA temp_store_directory = '{quoted}'")
    try:
        conn.execute("VACUUM")
    finally:
        conn.execute("PRAGMA temp_store_directory = ''")


def _remove_left_copies(folder: Path) -> None:
    # SQLite's own name for its temporary files. Nothing else that writes one here runs now.
    for left in folder.glob("etilqs_*"):
        left.unlink(missing_ok=True)

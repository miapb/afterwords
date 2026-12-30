import sqlite3
from importlib import resources
from pathlib import Path

from meetingnotes.db.safety import (
    DatabaseTooNewError,
    back_up_before_upgrade,
    database_file,
    too_new_message,
)


def connect(path: Path | str) -> sqlite3.Connection:
    conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        # Overwrites what is deleted, so that a deleted meeting is gone from the file too (see tidy.py).
        conn.execute("PRAGMA secure_delete = ON")
        migrate(conn)
    except BaseException:
        # Not left to Python, which can keep it open for a while: Windows does not move an open file, and a
        # restore moves this one away.
        conn.close()
        raise
    return conn


def rollback(conn: sqlite3.Connection) -> None:
    """Undo the open transaction, for use while an error is handled. On a full disk SQLite may already have
    undone it, and a second time would raise an error of its own that hides the reason."""
    if conn.in_transaction:
        conn.execute("ROLLBACK")


def _migration_files():
    return sorted(
        (f for f in resources.files("meetingnotes.db.migrations").iterdir() if f.name.endswith(".sql")),
        key=lambda f: f.name,
    )


def known_version() -> int:
    """The newest database version this app can open."""
    return max((int(f.name.split("_")[0]) for f in _migration_files()), default=0)


def migrate(conn: sqlite3.Connection, *, copy_first: bool = True) -> int:
    """Apply numbered .sql files newer than PRAGMA user_version. Returns the new version.

    An existing database is copied to the backups folder first, and is not touched when that fails;
    copy_first=False is for a database that is a copy itself.
    A database newer than these files is refused: DatabaseTooNewError."""
    current = conn.execute("PRAGMA user_version").fetchone()[0]
    files = _migration_files()
    known = known_version()
    if current > known:
        raise DatabaseTooNewError(too_new_message(current, known))
    pending = [f for f in files if int(f.name.split("_")[0]) > current]
    if not pending:
        return current
    if copy_first and current > 0 and (path := database_file(conn)) is not None:
        back_up_before_upgrade(path, current)
    # Off while migrating, so a table rebuild does not cascade; checked before each commit instead.
    # The pragma has no effect inside a transaction, hence outside the loop's BEGIN.
    foreign_keys = conn.execute("PRAGMA foreign_keys").fetchone()[0]
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        for f in pending:
            version = int(f.name.split("_")[0])
            conn.execute("BEGIN IMMEDIATE")
            try:
                # Re-read under the write lock: another process opening the same old database may
                # have applied this file since the read above.
                current = conn.execute("PRAGMA user_version").fetchone()[0]
                if version <= current:
                    conn.execute("COMMIT")
                    continue
                # Only new breaks count: an old database may hold some already.
                broken = _foreign_key_breaks(conn)
                for statement in _split(f.read_text(encoding="utf-8")):
                    conn.execute(statement)
                if _foreign_key_breaks(conn) > broken:
                    raise sqlite3.IntegrityError(f"migration {version} breaks a foreign key")
                conn.execute(f"PRAGMA user_version = {version}")
                conn.execute("COMMIT")
            except Exception:
                rollback(conn)
                raise
            current = version
    finally:
        conn.execute(f"PRAGMA foreign_keys = {'ON' if foreign_keys else 'OFF'}")
    return current


def _foreign_key_breaks(conn: sqlite3.Connection) -> int:
    return len(conn.execute("PRAGMA foreign_key_check").fetchall())


def _split(sql: str) -> list[str]:
    # complete_statement keeps a trigger's BEGIN ... ; ... END in one piece.
    statements: list[str] = []
    current = ""
    for part in sql.split(";"):
        current += part + ";"
        if sqlite3.complete_statement(current):
            if current.strip(" \t\r\n;"):
                statements.append(current.strip())
            current = ""
    return statements

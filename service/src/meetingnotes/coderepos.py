"""Linked repo folders: indexing them locally and finding the code a meeting's summary talks about.
Nothing here leaves the PC, and logs hold ids, counts and reasons only, never file names or text."""
import hashlib
import logging
import os
import shutil
import sqlite3
import stat
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath

from meetingnotes import exporter, store
from meetingnotes.config import Settings, is_local_folder
from meetingnotes.core import code_index, code_match
from meetingnotes.db.connection import rollback
from meetingnotes.models import Repo, StoredCodeMatch
from meetingnotes.paths import is_link, within

log = logging.getLogger(__name__)

GIT_TIMEOUT_S = 60
# A run whose heartbeat is older than this has died, and another may take the repo over.
STALE_AFTER = timedelta(minutes=5)
# Parsed files are written in batches of this many, or of this many bytes, each in a short transaction.
BATCH_FILES = 100
BATCH_BYTES = 4 * 1024 * 1024
# A run with nothing to write still beats this often, so it is not taken over while hashing.
HEARTBEAT_S = 60.0
# A folder such as a home folder stops being listed here instead of being walked for hours.
MAX_LISTED = 10 * code_index.MAX_FILES_PER_REPO
# The job's share of indexing; a first index that takes longer goes on at the next job.
JOB_INDEX_LIMIT_S = 120.0
# An unlinked repo's files go in transactions of this many, so none holds the write lock for long.
DELETE_BATCH_FILES = 300

Progress = Callable[[float], None]


class RepoError(ValueError):
    """A repo folder that cannot be linked; the message is safe to show."""


class IndexBusy(RuntimeError):
    pass


class IndexStopped(Exception):
    pass


class GitListFailed(Exception):
    pass


def check_folder(path_text: str) -> Path:
    """The folder as an absolute path on this PC. Refuses relative and network paths, a drive root
    and anything that is not an existing folder."""
    text = path_text.strip()
    if not text or not is_local_folder(text):
        raise RepoError("the repo folder must be a full path to a folder on this PC, not a network path")
    folder = Path(os.path.realpath(text))
    if not is_local_folder(str(folder)):
        raise RepoError("the repo folder must be on this PC, not on a network share")
    if folder.parent == folder:
        raise RepoError("a drive or file system root cannot be linked; choose the repo folder")
    if not folder.is_dir():
        raise RepoError("the repo folder does not exist or is not a folder")
    return folder


def app_folders(conn: sqlite3.Connection, data_dir: Path | None, settings: Settings) -> list[Path]:
    """Folders holding meetings of every space, which a repo must neither be nor hold, and whose files
    are never indexed or sent, also when a setting moves one into a linked repo later."""
    folders = [exporter.export_dir(settings), *exporter.space_folders(conn, settings)]
    if data_dir is not None:
        folders.insert(0, data_dir)
    if settings.logseq_graph_dir:
        folders.append(Path(settings.logseq_graph_dir))
    if settings.obsidian_vault_dir:
        folders.append(Path(settings.obsidian_vault_dir))
    return folders


def _folder_keys(folders: Iterable[Path]) -> list[str]:
    return [os.path.normcase(os.path.realpath(f)) for f in folders]


def _overlap(a: str, b: str) -> bool:
    return a == b or within(a, b) or within(b, a)


def in_app_folder(path_key: str, app_keys: Iterable[str]) -> bool:
    """The normcased real path is, or sits in, one of the app's folders."""
    return any(path_key == k or within(path_key, k) for k in app_keys)


def linked_repo_clash(conn: sqlite3.Connection, folder: Path) -> bool:
    """The folder is, holds or sits in a linked repo folder."""
    key = os.path.normcase(os.path.realpath(folder))
    return any(_overlap(key, os.path.normcase(os.path.realpath(r.path))) for r in store.list_repos(conn))


def add_repo(
    conn: sqlite3.Connection,
    path_text: str,
    space: str,
    name: str | None = None,
    *,
    keep_out: Iterable[Path] = (),
) -> Repo:
    try:
        store.get_space(conn, space)
    except KeyError:
        raise RepoError("that space does not exist") from None
    folder = check_folder(path_text)
    key = os.path.normcase(str(folder))
    if any(_overlap(key, other) for other in _folder_keys(keep_out)):
        raise RepoError("this folder is, holds or sits in the app's data, export or Logseq folder")
    if any(os.path.normcase(r.path) == key for r in store.list_repos(conn)):
        raise RepoError("this folder is linked already")
    # An unlinked row still holds the path until its index is gone.
    finish_removals(conn)
    try:
        repo = store.add_repo(conn, path=str(folder), name=(name or "").strip() or folder.name, space=space)
    except sqlite3.IntegrityError:
        raise RepoError("this folder is linked already") from None
    log.info("repo %d linked", repo.id)
    return repo


def remove_repo(conn: sqlite3.Connection, repo_id: int) -> bool:
    """Unlink the repo: it and its matches are hidden at once, then its index is deleted in short
    batches. The folder is not touched. False when there is no such repo."""
    if not store.mark_repo_deleting(conn, repo_id):
        return False
    log.info("repo %d unlinked", repo_id)
    finish_removals(conn)
    return True


def finish_removals(conn: sqlite3.Connection) -> None:
    """Delete the index of every unlinked repo, including one whose delete a crash cut short."""
    for repo_id in store.repos_being_deleted(conn):
        files = 0
        while deleted := store.delete_repo_files(conn, repo_id, DELETE_BATCH_FILES):
            files += deleted
        store.drop_repo(conn, repo_id)
        log.info("repo %d index deleted (%d files)", repo_id, files)


# Listing files


def list_files(root: Path, stop: threading.Event | None = None) -> tuple[list[str], str]:
    """Relative paths with forward slashes, at most MAX_LISTED, and how they were found: git when the
    folder is in a git work tree and git is on PATH (so .gitignore holds), otherwise a walk that skips
    known folders. GitListFailed when the folder has its own .git but git cannot list it: a walk
    would ignore its .gitignore."""
    listed = _git_files(root)
    if listed is not None:
        return listed[:MAX_LISTED], "git"
    return _walk_files(root, stop or threading.Event()), "walk"


def _run_git(
    git: str, root: Path, *args: str, given: bytes | None = None
) -> subprocess.CompletedProcess[bytes]:
    options: dict = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
    # The folder's own git config must not run anything: ls-files would start its fsmonitor hook.
    # English messages, so a folder outside any work tree can be told from a failure.
    return subprocess.run(
        [git, "-c", "core.fsmonitor=false", "-C", str(root), *args],
        capture_output=True,
        timeout=GIT_TIMEOUT_S,
        **({"input": given} if given is not None else {"stdin": subprocess.DEVNULL}),
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C", "LANGUAGE": "C"},
        **options,
    )


def _git_files(root: Path) -> list[str] | None:
    git = shutil.which("git")
    if git is None:
        return None
    own_repo = (root / ".git").exists()
    try:
        done = _run_git(git, root, "ls-files", "-co", "--exclude-standard", "-z")
    except (OSError, subprocess.SubprocessError):
        if own_repo:
            raise GitListFailed from None
        return None
    if done.returncode != 0:
        if own_repo:
            raise GitListFailed
        return None
    paths = sorted({p for p in done.stdout.decode("utf-8", errors="replace").split("\0") if p})
    # Nothing listed: likely a folder that an outer repo ignores as a whole, so walk it instead.
    return paths if paths or own_repo else None


def _walk_files(root: Path, stop: threading.Event) -> list[str]:
    """A repo inside the folder is listed by its own git, so its .gitignore holds there too."""
    git = shutil.which("git")
    found: list[str] = []
    for folder, dirs, files in os.walk(root, followlinks=False):
        if stop.is_set():
            raise IndexStopped
        if len(found) >= MAX_LISTED:
            return found[:MAX_LISTED]
        here = Path(folder)
        inner = _inner_repo_files(git, here) if git and here != root and (here / ".git").exists() else None
        if inner is not None:
            prefix = here.relative_to(root).as_posix()
            # As the walk, so an untracked node_modules without a .gitignore cannot fill the list.
            found.extend(
                f"{prefix}/{rel}"
                for rel in inner
                if not any(d.lower() in code_index.SKIP_DIRS for d in rel.split("/")[:-1])
            )
            dirs[:] = []
            continue
        dirs[:] = sorted(
            d for d in dirs if d.lower() not in code_index.SKIP_DIRS and not is_link(here / d)
        )
        for name in sorted(files):
            found.append((here / name).relative_to(root).as_posix())
    return found[:MAX_LISTED]


def _inner_repo_files(git: str, repo: Path) -> list[str] | None:
    """None when git cannot list it; the walk then goes through it without its .gitignore."""
    try:
        done = _run_git(git, repo, "ls-files", "-co", "--exclude-standard", "-z")
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    return sorted({p for p in done.stdout.decode("utf-8", errors="replace").split("\0") if p})


def _check_ignore(git: str, folder: Path, rels: list[str]) -> subprocess.CompletedProcess[bytes] | None:
    try:
        return _run_git(git, folder, "check-ignore", "-z", "--stdin", given="\0".join(rels).encode("utf-8"))
    except (OSError, subprocess.SubprocessError):
        return None


def _listed(done: subprocess.CompletedProcess[bytes]) -> set[str]:
    return {p for p in done.stdout.decode("utf-8", errors="replace").split("\0") if p}


def ignored_paths(root: Path, rels: list[str]) -> set[str] | None:
    """Which of these files git ignores now, in one call; for a folder outside any git work tree, by
    the repos inside it, as the index lists them. None when that cannot be checked: git is missing for
    a folder with its own .git, or git fails."""
    if not rels:
        return set()
    own_repo = (root / ".git").exists()
    git = shutil.which("git")
    if git is None:
        return None if own_repo else set()
    done = _check_ignore(git, root, rels)
    if done is None:
        return None
    # 0: some are ignored, 1: none is.
    if done.returncode in (0, 1):
        return _listed(done)
    outside = b"not a git repository" in done.stderr.lower()
    if not outside or own_repo:
        return None
    groups: dict[str, list[str]] = {}
    for rel in rels:
        inner = _inner_repo(root, rel)
        if inner is not None:
            groups.setdefault(inner, []).append(rel[len(inner) + 1 :])
    ignored: set[str] = set()
    for inner, inner_rels in groups.items():
        done = _check_ignore(git, root / inner, inner_rels)
        if done is None or done.returncode not in (0, 1):
            return None
        ignored |= {f"{inner}/{rel}" for rel in _listed(done)}
    return ignored


def _inner_repo(root: Path, rel: str) -> str | None:
    """The nearest repo inside root that holds this file, as a folder relative to root."""
    parts = rel.split("/")[:-1]
    for i in range(len(parts), 0, -1):
        if (root.joinpath(*parts[:i]) / ".git").exists():
            return "/".join(parts[:i])
    return None


def _final_path(fd: int) -> str | None:
    """Where an open file really is, from its handle; None where the platform cannot say."""
    if sys.platform != "win32":
        try:
            return os.readlink(f"/proc/self/fd/{fd}")
        except OSError:
            return None
    import ctypes
    import msvcrt
    from ctypes import wintypes

    size = 32_768
    buffer = ctypes.create_unicode_buffer(size)
    got = ctypes.windll.kernel32.GetFinalPathNameByHandleW(
        wintypes.HANDLE(msvcrt.get_osfhandle(fd)), buffer, size, 0
    )
    if got == 0 or got >= size:
        return None
    path = buffer.value
    if path.startswith("\\\\?\\UNC\\"):
        return "\\\\" + path[8:]
    return path.removeprefix("\\\\?\\")


def read_indexed_file(
    conn: sqlite3.Connection, repo: Repo, rel: str, *, keep_out: Iterable[Path] = ()
) -> list[str] | None:
    """The lines of one indexed file, read now, for a snippet that leaves the PC. None when any rule of
    the index would leave it out today, when it is no longer in the index, when its path or a folder
    on the way is a link or ends up outside the repo folder or in one of the app's folders (keep_out),
    or when the file opened is not the regular file that was checked. Ignored files are checked by the
    caller with ignored_paths."""
    parts = PurePosixPath(rel).parts
    if not parts or PurePosixPath(rel).is_absolute() or ".." in parts or ":" in rel or "\\" in rel:
        return None
    if code_index.skip_reason(rel) is not None or not store.code_file_indexed(conn, repo.id, rel):
        return None
    root = Path(repo.path)
    try:
        if is_link(root) or not root.is_dir():
            return None
        here = root
        for part in parts:
            here = here / part
            if is_link(here):
                return None
        real = os.path.realpath(here)
        real_key = os.path.normcase(real)
        if not within(real_key, os.path.normcase(os.path.realpath(root))):
            return None
        if in_app_folder(real_key, _folder_keys(keep_out)):
            return None
        # Opened once and checked through the handle, so a swap after the checks above is not read.
        fd = os.open(real, os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(fd, "rb") as f:
            opened = os.fstat(f.fileno())
            now = os.stat(real, follow_symlinks=False)
            final = _final_path(f.fileno())
            if not stat.S_ISREG(opened.st_mode) or (opened.st_dev, opened.st_ino) != (now.st_dev, now.st_ino):
                return None
            if final is not None and os.path.normcase(final) != real_key:
                return None
            if opened.st_size == 0 or opened.st_size > code_index.MAX_FILE_BYTES:
                return None
            data = f.read(code_index.MAX_FILE_BYTES + 1)
    except OSError:
        return None
    if len(data) > code_index.MAX_FILE_BYTES or code_index.content_skip_reason(data):
        return None
    return code_index.decode(data).splitlines()


# Indexing


@dataclass(frozen=True)
class IndexResult:
    repo_id: int
    state: str
    files: int = 0
    changed: int = 0
    removed: int = 0
    skipped: int = 0
    truncated: bool = False
    seconds: float = 0.0


@dataclass
class _Parsed:
    path: str
    size: int
    mtime_ns: int
    sha256: str
    language: str | None
    symbols: list[tuple[str, str, int]]
    chunks: list[tuple[int, int, str, str]]


def claim(conn: sqlite3.Connection, repo_id: int) -> bool:
    stale = (datetime.now(UTC) - STALE_AFTER).isoformat(timespec="seconds")
    return store.claim_repo_index(conn, repo_id, stale_before=stale)


def index_repo(
    conn: sqlite3.Connection,
    repo_id: int,
    *,
    claimed: bool = False,
    stop: threading.Event | None = None,
    on_progress: Progress | None = None,
    keep_out: Iterable[Path] = (),
) -> IndexResult:
    """Bring the repo's index up to date: new and changed files (size and time first, then a content
    hash) are parsed again, rows of files gone or now skipped are removed. Files in the app's own
    folders (keep_out) are skipped. A missing or unreadable folder is recorded on the repo, not raised;
    IndexBusy when another run holds the repo."""
    if not claimed and not claim(conn, repo_id):
        raise IndexBusy(f"repo {repo_id} is being indexed")
    t0 = time.perf_counter()
    try:
        repo = store.get_repo(conn, repo_id)
        result = _index(
            conn, repo, stop or threading.Event(), on_progress or (lambda p: None), _folder_keys(keep_out)
        )
    except BaseException as exc:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        stopped = isinstance(exc, IndexStopped) or not isinstance(exc, Exception)
        reason = "indexing was stopped; index again" if stopped else f"indexing failed ({type(exc).__name__})"
        try:
            store.finish_repo_index(conn, repo_id, state="failed", error=reason)
        except sqlite3.Error:
            pass
        log.warning("repo %d index failed: %s", repo_id, type(exc).__name__)
        raise
    seconds = time.perf_counter() - t0
    log.info(
        "repo %d indexed (%s): %d files, %d changed, %d removed, %d skipped in %.1f s",
        repo_id, result.state, result.files, result.changed, result.removed, result.skipped, seconds,
    )
    return replace(result, seconds=seconds)


def _index(
    conn: sqlite3.Connection, repo: Repo, stop: threading.Event, on_progress: Progress, app_keys: list[str]
) -> IndexResult:
    root = Path(repo.path)
    if not root.is_dir():
        store.finish_repo_index(conn, repo.id, state="missing", error="the folder is not there")
        return IndexResult(repo.id, "missing")
    try:
        listed, _ = list_files(root, stop)
    except GitListFailed:
        # The last index stays: an ownership or repo problem is often fixed outside the app.
        store.finish_repo_index(conn, repo.id, state="failed", error="git could not list this folder")
        return IndexResult(repo.id, "failed")
    except OSError as exc:
        store.finish_repo_index(
            conn, repo.id, state="failed", error=f"the folder could not be read ({type(exc).__name__})"
        )
        return IndexResult(repo.id, "failed")

    root_key = os.path.normcase(os.path.realpath(root))
    known = store.code_file_states(conn, repo.id)
    kept: set[str] = set()
    skipped = 0
    changed = 0
    candidates = [p for p in listed if code_index.skip_reason(p) is None]
    skipped += len(listed) - len(candidates)
    truncated = len(candidates) > code_index.MAX_FILES_PER_REPO or len(listed) >= MAX_LISTED
    candidates = candidates[: code_index.MAX_FILES_PER_REPO]

    batch: list[_Parsed] = []
    touched: list[tuple[int, int, int]] = []
    batch_bytes = 0
    written_at = time.monotonic()
    for number, rel in enumerate(candidates, start=1):
        if stop.is_set():
            raise IndexStopped
        on_progress((number - 1) / len(candidates))
        if time.monotonic() - written_at > HEARTBEAT_S:
            _write(conn, repo.id, batch, touched)
            batch, touched, batch_bytes = [], [], 0
            written_at = time.monotonic()
        full = root / rel
        try:
            real_key = os.path.normcase(os.path.realpath(full))
            if is_link(full) or not within(real_key, root_key) or in_app_folder(real_key, app_keys):
                skipped += 1
                continue
            info = full.stat()
            if not full.is_file() or info.st_size == 0 or info.st_size > code_index.MAX_FILE_BYTES:
                skipped += 1
                continue
            before = known.get(rel)
            if before and before[1] == info.st_size and before[2] == info.st_mtime_ns:
                kept.add(rel)
                continue
            data = full.read_bytes()
        except OSError:
            skipped += 1
            continue
        if len(data) > code_index.MAX_FILE_BYTES or code_index.content_skip_reason(data):
            skipped += 1
            continue
        kept.add(rel)
        digest = hashlib.sha256(data).hexdigest()
        if before and before[3] == digest:
            touched.append((before[0], info.st_size, info.st_mtime_ns))
            continue
        batch.append(_parse(rel, data, info.st_size, info.st_mtime_ns, digest))
        batch_bytes += len(data)
        changed += 1
        if len(batch) >= BATCH_FILES or batch_bytes >= BATCH_BYTES:
            _write(conn, repo.id, batch, touched)
            batch, touched, batch_bytes = [], [], 0
            written_at = time.monotonic()
    gone = [file_id for path, (file_id, *_rest) in known.items() if path not in kept]
    _write(conn, repo.id, batch, touched, gone)
    store.finish_repo_index(
        conn, repo.id, state="ready", skipped=skipped, truncated=truncated, changed=bool(changed or gone)
    )
    on_progress(1.0)
    return IndexResult(repo.id, "ready", len(kept), changed, len(gone), skipped, truncated)


def _parse(rel: str, data: bytes, size: int, mtime_ns: int, digest: str) -> _Parsed:
    language = code_index.language_of(rel)
    text = code_index.decode(data)
    found = code_index.symbols(text, language)
    pieces = code_index.chunks(rel, text, found)
    return _Parsed(
        rel,
        size,
        mtime_ns,
        digest,
        language,
        [(s.name, s.kind, s.line) for s in found],
        [(c.start_line, c.end_line, c.terms, c.text) for c in pieces],
    )


def _write(
    conn: sqlite3.Connection,
    repo_id: int,
    parsed: list[_Parsed],
    touched: list[tuple[int, int, int]],
    gone: list[int] | None = None,
) -> None:
    conn.execute("BEGIN IMMEDIATE")
    try:
        for p in parsed:
            store.replace_code_file(
                conn, repo_id, p.path, size=p.size, mtime_ns=p.mtime_ns, sha256=p.sha256,
                language=p.language, symbols=p.symbols, chunks=p.chunks,
            )
        for file_id, size, mtime_ns in touched:
            store.touch_code_file(conn, file_id, size, mtime_ns)
        if gone:
            store.delete_code_files(conn, gone)
        store.repo_heartbeat(conn, repo_id)
        conn.execute("COMMIT")
    except BaseException:
        rollback(conn)
        raise


def index_space(
    conn: sqlite3.Connection,
    space: str | None,
    on_progress: Progress | None = None,
    stop: threading.Event | None = None,
    keep_out: Iterable[Path] = (),
) -> list[IndexResult]:
    """Index every repo of a space, or every repo for None; a repo another run holds is left to it."""
    repos = store.list_repos(conn, space=space)
    results: list[IndexResult] = []
    progress = on_progress or (lambda p: None)
    for i, repo in enumerate(repos):
        if stop is not None and stop.is_set():
            break
        try:
            results.append(
                index_repo(
                    conn, repo.id, stop=stop, on_progress=lambda p, i=i: progress((i + p) / len(repos)),
                    keep_out=keep_out,
                )
            )
        except IndexBusy:
            log.info("repo %d is being indexed by another run", repo.id)
        except Exception:
            pass  # recorded on the repo and logged by index_repo; the other repos still run
    return results


# Matches


@dataclass(frozen=True)
class MatchResult:
    meeting_id: int
    summary_id: int | None
    space: str
    topics: list[code_match.Topic]
    matches: list[StoredCodeMatch]


def find_matches(conn: sqlite3.Connection, meeting_id: int) -> MatchResult:
    """Topics from the meeting's latest summary and their best matches in every linked repo. Spaces
    are hidden, so they no longer narrow it. Topics without a strong enough match get no rows."""
    meeting = store.get_meeting(conn, meeting_id)
    summary = store.latest_summary(conn, meeting_id)
    repo_ids = [r.id for r in store.list_repos(conn)]
    topics = code_match.extract_topics(summary.body_markdown) if summary else []
    found: list[StoredCodeMatch] = []
    total = store.code_chunk_count(conn, repo_ids) if repo_ids else 0
    counts: dict[str, int] = {}
    if total:
        for index, topic in enumerate(topics):
            new = {
                t: code_match.match_expression(code_match.Topic(t, topic.kind, (t,)))
                for t in topic.terms
                if t not in counts
            }
            counts.update(store.code_term_counts(conn, repo_ids, new))
            rows = store.code_candidates(
                conn, repo_ids, code_match.match_expression(topic), code_match.CANDIDATES_PER_TOPIC
            )
            candidates = [
                code_match.Candidate(
                    r["repo_id"], r["repo_name"], r["path"], r["start_line"], r["end_line"], r["text"],
                    symbols,
                )
                for r, symbols in rows
            ]
            for m in code_match.best_matches(topic, candidates, counts, total):
                found.append(
                    StoredCodeMatch(
                        index, topic.text, topic.kind, m.repo_id, m.repo_name, m.path, m.symbol, m.kind,
                        m.line, m.score,
                    )
                )
    return MatchResult(meeting_id, summary.id if summary else None, meeting.space, topics, found)


def refresh_matches(conn: sqlite3.Connection, meeting_id: int) -> MatchResult:
    result = find_matches(conn, meeting_id)
    store.save_code_matches(
        conn,
        meeting_id,
        summary_id=result.summary_id,
        space=result.space,
        topic_count=len(result.topics),
        matches=result.matches,
    )
    log.info(
        "meeting %d code matches: %d topics, %d with a match, %d matches",
        meeting_id, len(result.topics), len({m.topic_index for m in result.matches}), len(result.matches),
    )
    return result


def update_for_meeting(
    conn: sqlite3.Connection, meeting_id: int, on_progress: Progress, keep_out: Iterable[Path] = ()
) -> None:
    """The job's code step: index every linked repo for at most JOB_INDEX_LIMIT_S, then store the
    meeting's matches. With no repo linked nothing is stored."""
    if not store.count_repos(conn):
        on_progress(1.0)
        return
    stop = threading.Event()
    timer = threading.Timer(JOB_INDEX_LIMIT_S, stop.set)
    timer.daemon = True
    timer.start()
    try:
        index_space(conn, None, lambda p: on_progress(p * 0.9), stop, keep_out)
    finally:
        timer.cancel()
    refresh_matches(conn, meeting_id)
    on_progress(1.0)

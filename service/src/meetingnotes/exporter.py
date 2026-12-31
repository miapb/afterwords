"""Writes exports: Markdown files into the export folder, pages and journal links into a Logseq graph.

Every write stays inside its folder and is atomic. A file is replaced only when this app wrote it for
the same meeting and nobody changed it since (checked by hash); any other file keeps its place and the
export takes a numbered name. A journal only ever gets one line appended."""
import errno
import hashlib
import json
import logging
import os
import secrets
import sqlite3
import stat
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from platformdirs import user_documents_dir

from meetingnotes import decisions, store
from meetingnotes.config import Settings, is_local_folder, replace_file
from meetingnotes.core import decision_export, docx, export
from meetingnotes.core.action_items import line_without_not_stated
from meetingnotes.core.speaker_names import SpeakerNames
from meetingnotes.models import ExportTarget, Meeting, Space, Summary

log = logging.getLogger(__name__)

EXPORT_FOLDER_NAME = "AfterWords"
# The name before the app was called AfterWords; a folder made then stays in use.
EARLIER_FOLDER_NAME = "Meeting notes"
GRAPH_MARKERS = ("pages", "journals", "logseq")
# Meetings get their own folder in the vault, beside the person's other notes.
OBSIDIAN_FOLDER = "Meetings"
# Not finished yet: an export now would miss the transcript or the summary.
BUSY_STATUSES = ("recording", "queued", "processing")


class ExportError(Exception):
    """The message is safe to show: it holds no meeting text and no file path."""


class ExportConfigError(ExportError):
    pass


class ExportBusyError(ExportConfigError):
    pass


class ExportWriteError(ExportError):
    pass


def documents_dir() -> Path:
    return Path(user_documents_dir())


def export_dir(settings: Settings) -> Path:
    if settings.export_dir:
        return Path(settings.export_dir)
    folder, earlier = documents_dir() / EXPORT_FOLDER_NAME, documents_dir() / EARLIER_FOLDER_NAME
    return earlier if earlier.is_dir() and not folder.exists() else folder


def space_folder(root: Path, space: Space) -> Path:
    """Where the files go: the export folder itself, as there is only one hidden space; a folder set
    on the space before spaces were hidden is still used."""
    if space.export_dir:
        return Path(space.export_dir)
    return root


def space_folders(conn: sqlite3.Connection, settings: Settings) -> list[Path]:
    root = export_dir(settings)
    return list(dict.fromkeys(space_folder(root, s) for s in store.list_spaces(conn)))


def logseq_graph(folder: str) -> Path:
    """The configured graph folder, or ExportConfigError saying what is wrong with it."""
    if not folder.strip():
        raise ExportConfigError("Set the Logseq folder in Settings.")
    path = Path(folder.strip())
    if not is_local_folder(str(path)):
        raise ExportConfigError("The Logseq folder must be a full path to a folder on this PC.")
    if not path.is_dir():
        raise ExportConfigError("The Logseq folder does not exist.")
    if not any((path / name).is_dir() for name in GRAPH_MARKERS):
        if (path / "db.sqlite").is_file():
            raise ExportConfigError(
                "The Logseq folder is a database graph. Leave it empty and set up the Logseq database "
                "graph in Settings instead."
            )
        raise ExportConfigError(
            "The Logseq folder does not look like a graph: it has no pages, journals or logseq folder."
        )
    return path.resolve()


def logseq_problem(folder: str) -> str | None:
    try:
        logseq_graph(folder)
    except ExportConfigError as exc:
        return str(exc)
    return None


def obsidian_vault(folder: str) -> Path:
    """The configured vault folder, or ExportConfigError saying what is wrong with it."""
    if not folder.strip():
        raise ExportConfigError("Set the Obsidian vault folder in Settings.")
    path = Path(folder.strip())
    if not is_local_folder(str(path)):
        raise ExportConfigError("The Obsidian vault must be a full path to a folder on this PC.")
    if not path.is_dir():
        raise ExportConfigError("The Obsidian vault folder does not exist.")
    return path.resolve()


def obsidian_problem(folder: str) -> str | None:
    try:
        obsidian_vault(folder)
    except ExportConfigError as exc:
        return str(exc)
    return None


def load(conn: sqlite3.Connection, meeting_id: int) -> export.MeetingExport:
    """The meeting with its latest summary and combined draft, notes, tags and transcript. KeyError when
    it is missing."""
    meeting = store.get_meeting(conn, meeting_id)
    return _load(conn, meeting)


def load_finished(conn: sqlite3.Connection, meeting_id: int) -> export.MeetingExport:
    """As load, but ExportBusyError while the meeting is still recording or being processed."""
    meeting = store.get_meeting(conn, meeting_id)
    if meeting.status in BUSY_STATUSES:
        raise ExportBusyError("The meeting is still being recorded or processed.")
    return _load(conn, meeting)


def _load(conn: sqlite3.Connection, meeting: Meeting) -> export.MeetingExport:
    meeting_id = meeting.id
    summary = store.latest_summary(conn, meeting_id)
    combined = store.latest_comparison(conn, meeting_id)
    names = store.speaker_names(conn, meeting_id)
    return export.MeetingExport(
        title=meeting.title,
        started_at=datetime.fromisoformat(meeting.started_at).astimezone(),
        duration_ms=meeting.duration_ms,
        tags=tuple(t.name for t in store.tags_by_meeting(conn, [meeting_id])[meeting_id]),
        summary=_summary_text(conn, summary, names) if summary else None,
        notes=store.get_note(conn, meeting_id),
        transcript=tuple(store.get_segments(conn, meeting_id)),
        combined=names.in_text(combined.body_markdown) if combined else None,
        other_notes=tuple((n.author, n.body_markdown) for n in store.list_other_notes(conn, meeting_id)),
    )


def _summary_text(conn: sqlite3.Connection, summary: Summary, names: SpeakerNames) -> str:
    """The summary as the meeting's page has it: once the list of action items says something else than the
    summary's own lines, the list is what others get. Its own lines go without "not stated"."""
    text = names.in_text(store.without_not_stated(conn, summary))
    items = store.changed_action_items(conn, summary)
    if items is None:
        return text
    as_read = store.tasks_as_read(conn, summary.meeting_id)
    listed = [
        export.ListedItem(
            task=line_without_not_stated(item.task) if item.id in as_read else item.task,
            owner=item.owner,
            due=item.due_date if item.due_date and not item.due_approximate else item.due_text,
            done=item.done,
        )
        for item in items
    ]
    return export.with_action_items(text, store.listed_lines(conn, summary), listed)


@dataclass(frozen=True)
class FileResult:
    path: Path
    folder: Path
    replaced: bool


@dataclass(frozen=True)
class LogseqResult:
    page: str
    path: Path
    journal: Path
    folder: Path
    replaced: bool
    journal_added: bool


def export_file(
    conn: sqlite3.Connection,
    meeting_id: int,
    folder: Path,
    parts: Iterable[str] | None = None,
    *,
    chosen: Path | None = None,
) -> FileResult:
    """Writes <folder>/<date title>.md, or into the space's own folder when it kept one. With a chosen
    folder the file goes straight into that one. The executive and the combined summary
    each get a file of their own."""
    meeting, parts, kind = export.for_file(load_finished(conn, meeting_id), parts)
    text = export.render_markdown(meeting, parts)
    return _export_to_space(conn, meeting_id, meeting, folder, "file", ".md", text, kind, chosen)


def export_word(
    conn: sqlite3.Connection,
    meeting_id: int,
    folder: Path,
    parts: Iterable[str] | None = None,
    *,
    chosen: Path | None = None,
) -> FileResult:
    """The same text as export_file, as a Word file in the same folder."""
    meeting, parts, kind = export.for_file(load_finished(conn, meeting_id), parts)
    data = docx.render_docx(export.render_markdown(meeting, parts))
    return _export_to_space(conn, meeting_id, meeting, folder, "word", ".docx", data, kind, chosen)


def _export_to_space(
    conn: sqlite3.Connection,
    meeting_id: int,
    meeting: export.MeetingExport,
    folder: Path,
    target: ExportTarget,
    suffix: str,
    content: str | bytes,
    kind: export.FileKind,
    chosen: Path | None = None,
) -> FileResult:
    space = store.get_space(conn, store.get_meeting(conn, meeting_id).space)
    with _writing():
        if chosen is not None:
            root = into = _prepare(chosen)
        elif space.export_dir:
            root = into = _prepare(Path(space.export_dir))
        else:
            root = _prepare(folder)
            into = _inside(root, space_folder(root, space))
            into.mkdir(exist_ok=True)
        path, replaced = _write_owned(
            conn,
            meeting_id,
            target,
            root,
            into,
            export.file_stem(meeting, kind),
            lambda _: content,
            suffix,
            kind,
        )
    log.info("meeting %d exported to a %s file (%s)", meeting_id, suffix, "replaced" if replaced else "new")
    return FileResult(path=path, folder=root, replaced=replaced)


def export_obsidian(
    conn: sqlite3.Connection, meeting_id: int, vault: Path, parts: Iterable[str] | None = None
) -> FileResult:
    """Writes <vault>/Meetings/<date title>.md with the date and tags as properties. The executive
    and the combined summary each get a note of their own."""
    meeting, parts, kind = export.for_file(load_finished(conn, meeting_id), parts)
    text = export.render_obsidian(meeting, parts)
    with _writing():
        root = _prepare(vault)
        into = _inside(root, root / OBSIDIAN_FOLDER)
        into.mkdir(exist_ok=True)
        path, replaced = _write_owned(
            conn,
            meeting_id,
            "obsidian",
            root,
            into,
            export.file_stem(meeting, kind),
            lambda _: text,
            kind=kind,
        )
    log.info("meeting %d exported to Obsidian (%s)", meeting_id, "replaced" if replaced else "new")
    return FileResult(path=path, folder=root, replaced=replaced)


def export_logseq(
    conn: sqlite3.Connection,
    meeting_id: int,
    graph: Path,
    parts: Iterable[str] | None = None,
    content: str = "all",
) -> LogseqResult:
    meeting, parts = export.for_logseq(load_finished(conn, meeting_id), parts, content)
    with _writing():
        root = graph.resolve()
        pages = _inside(root, root / "pages")
        pages.mkdir(exist_ok=True)
        # The page is named after its file, so a numbered file is a numbered page too.
        path, replaced = _write_owned(
            conn,
            meeting_id,
            "logseq",
            root,
            pages,
            export.page_name(meeting),
            lambda stem: export.render_logseq_page(meeting, stem, parts),
        )
        page = path.stem
        journal, added = _append_journal(root, meeting.started_at, page)
    log.info(
        "meeting %d exported to Logseq (%s, journal line %s)",
        meeting_id,
        "replaced" if replaced else "new",
        "added" if added else "there already",
    )
    return LogseqResult(
        page=page, path=path, journal=journal, folder=root, replaced=replaced, journal_added=added
    )


@dataclass(frozen=True)
class BatchResult:
    folder: Path
    matched: int
    created: int
    replaced: int
    skipped: int
    failed: int
    # Meetings written, by space key.
    spaces: dict[str, int]


class Batch:
    """Exports meetings one at a time, so the caller can let other work run in between. Meetings
    still recording or processing are skipped; one that cannot be written is counted and the rest go
    on."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        target: ExportTarget,
        folder: Path,
        parts: Iterable[str] | None = None,
        logseq_content: str = "all",
    ) -> None:
        self.conn = conn
        self.target = target
        # Unnamed parts stay unnamed: a file then holds the summary, and Logseq goes by its setting.
        self.parts = None if parts is None else export.choose_parts(parts)
        self.logseq_content = logseq_content
        self.root = _writing_folder(folder) if target == "file" else folder
        self.matched = self.created = self.replaced = self.skipped = self.failed = 0
        self.spaces: dict[str, int] = {}

    def add(self, meeting_id: int) -> None:
        try:
            space = store.get_meeting(self.conn, meeting_id).space
            if self.target == "file":
                parts = self.parts
                if parts is None:
                    parts = export.shared_parts(load_finished(self.conn, meeting_id))
                replaced = export_file(self.conn, meeting_id, self.root, parts).replaced
            else:
                replaced = export_logseq(
                    self.conn, meeting_id, self.root, self.parts, self.logseq_content
                ).replaced
        except KeyError:
            return  # Deleted while the batch ran.
        except ExportBusyError:
            self.matched += 1
            self.skipped += 1
            return
        except ExportError as exc:
            log.warning("meeting %d not exported: %s", meeting_id, exc)
            self.matched += 1
            self.failed += 1
            return
        self.matched += 1
        self.spaces[space] = self.spaces.get(space, 0) + 1
        if replaced:
            self.replaced += 1
        else:
            self.created += 1

    def result(self) -> BatchResult:
        log.info(
            "batch export to %s: %d meetings, %d new, %d replaced, %d skipped, %d failed",
            self.target, self.matched, self.created, self.replaced, self.skipped, self.failed,
        )
        return BatchResult(
            folder=self.root.resolve(),
            matched=self.matched,
            created=self.created,
            replaced=self.replaced,
            skipped=self.skipped,
            failed=self.failed,
            spaces=dict(self.spaces),
        )


def export_many(
    conn: sqlite3.Connection,
    meetings: list[Meeting],
    target: ExportTarget,
    folder: Path,
    parts: Iterable[str] | None = None,
) -> BatchResult:
    batch = Batch(conn, target, folder, parts)
    for meeting in meetings:
        batch.add(meeting.id)
    return batch.result()


# Decision log

DECISION_LOG_FOLDER = "Decision log"
_MANIFEST = ".decision-log.json"


def _manifest(folder: Path) -> dict[str, dict]:
    """The files earlier exports wrote here: {name: {"series": id, "made": when the series was
    made, "hash": sha256}}. "made" is there because the id of a deleted series is used again."""
    try:
        data = json.loads((folder / _MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    files = data.get("files") if isinstance(data, dict) else None
    if not isinstance(files, dict):
        return {}
    return {
        os.path.normcase(k): v
        for k, v in files.items()
        if isinstance(k, str) and isinstance(v, dict) and isinstance(v.get("hash"), str)
    }


def _of_series(entry: dict, path: Path, series_id: int, made: str) -> bool:
    """Whether an earlier export of this very series wrote the file."""
    if entry.get("series") != series_id:
        return False
    if "made" in entry:
        return entry["made"] == made
    # Written by an older version: a series made after the file cannot be the one in it.
    return path.stat().st_mtime >= datetime.fromisoformat(made).timestamp()


def decision_log_text(conn: sqlite3.Connection, series_id: int, *, show_people: bool) -> str:
    series = decisions.get_series(conn, series_id)
    return decision_export.render(series.name, decisions.series_decisions(conn, series_id), show_people)


def export_decision_log(
    conn: sqlite3.Connection,
    settings: Settings,
    series_id: int,
    *,
    word: bool,
    show_people: bool,
    chosen: Path | None = None,
) -> Path:
    """Writes the log as "<series> decisions.md" or .docx in "Decision log" in the export folder, or
    straight into a chosen folder. The file is replaced only when an earlier export wrote it and
    nobody changed it since; any other file with the name stops the export."""
    series = decisions.get_series(conn, series_id)
    text = decision_log_text(conn, series_id, show_people=show_people)
    data = docx.render_docx(text) if word else _bytes(text)
    name = decision_export.file_stem(series.name) + (".docx" if word else ".md")
    with _writing():
        if chosen is not None:
            folder = _prepare(chosen)
        else:
            root = _prepare(export_dir(settings))
            folder = _inside(root, root / DECISION_LOG_FOLDER)
            folder.mkdir(exist_ok=True)
        path = _inside(folder, folder / name)
        ours = _manifest(folder)
        known = ours.get(os.path.normcase(name))
        made = decisions.series_made(conn, series_id)
        if known and path.exists() and not _of_series(known, path, series_id, made):
            raise ExportConfigError(
                "The file with this name holds the log of another meeting series, maybe a deleted one."
                " Rename this series, or move the file away and export again."
            )
        if path.exists() and not (known and _is_ours(path, known["hash"])) and path.read_bytes() != data:
            raise ExportConfigError(
                "A file with that name is in the folder, and the app did not write it or it was changed"
                " since. Move it away and export again."
            )
        _atomic_write(path, data)
        ours[os.path.normcase(name)] = {"series": series_id, "made": made, "hash": _hash(data)}
        _atomic_write(folder / _MANIFEST, _bytes(json.dumps({"files": ours}, indent=1)))
    log.info("decision log of series %d exported as a %s file", series_id, "Word" if word else "Markdown")
    return path


# Writing


@contextmanager
def _writing() -> Iterator[None]:
    """Turns an OSError into an ExportWriteError that names only the kind of failure."""
    try:
        yield
    except OSError as exc:
        raise ExportWriteError(f"The export could not be written ({type(exc).__name__}).") from None


def _writing_folder(folder: Path) -> Path:
    with _writing():
        return _prepare(folder)


def _prepare(folder: Path) -> Path:
    if not is_local_folder(str(folder)):
        raise ExportConfigError("The export folder must be a full path to a folder on this PC.")
    folder.mkdir(parents=True, exist_ok=True)
    return folder.resolve()


def _inside(root: Path, path: Path) -> Path:
    resolved = path.resolve()
    if not resolved.is_relative_to(root):
        raise ExportConfigError("The export would be written outside its folder.")
    return resolved


def _folder_key(root: Path) -> str:
    return os.path.normcase(str(root))


def _hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _is_ours(path: Path, sha256: str) -> bool:
    try:
        return path.is_file() and _hash(path.read_bytes()) == sha256
    except OSError:
        return False


def _write_owned(
    conn: sqlite3.Connection,
    meeting_id: int,
    target: ExportTarget,
    root: Path,
    folder: Path,
    stem: str,
    content: Callable[[str], str | bytes],
    suffix: str = ".md",
    kind: export.FileKind = "full",
) -> tuple[Path, bool]:
    """Writes the meeting's file of this kind in folder: over its earlier export when that is unchanged, else
    under the first free name of stem, stem (2), stem (3) and so on. Returns the path and whether it
    replaced the earlier export."""
    key = _folder_key(root)
    record = store.get_export(conn, meeting_id, target, key, kind)
    first: list[Path] = []
    if record is not None:
        previous = _inside(root, root / record.rel_path)
        if previous.parent == folder and _is_ours(previous, record.sha256):
            data = _bytes(content(previous.stem))
            _atomic_write(previous, data)
            store.save_export(conn, meeting_id, target, key, _relative(root, previous), _hash(data), kind)
            return previous, True
        if previous.parent == folder and not previous.exists():
            # Deleted since: the export goes back to the name it had.
            first.append(previous)
    for path in first + [folder / f"{s}{suffix}" for s in export.candidate_stems(stem)]:
        path = _inside(root, path)
        if not _reserve(path):
            continue
        data = _bytes(content(path.stem))
        try:
            _atomic_write(path, data)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        store.save_export(conn, meeting_id, target, key, _relative(root, path), _hash(data), kind)
        return path, False
    raise ExportWriteError("No free file name was left for the export.")


def _bytes(content: str | bytes) -> bytes:
    return content if isinstance(content, bytes) else content.encode("utf-8")


def _relative(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


def _reserve(path: Path) -> bool:
    """Creates the file empty, only if no file has the name: an existing one is never touched."""
    try:
        with open(path, "xb"):
            pass
    except FileExistsError:
        return False
    return True


def _atomic_write(target: Path, data: bytes) -> None:
    # A dot name with .tmp: Logseq and editors that watch the folder skip it.
    scratch = target.with_name(f".{target.name}.{secrets.token_hex(4)}.tmp")
    try:
        with open(scratch, "xb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        # Windows refuses to replace a read-only file by itself; elsewhere only the folder counts.
        if target.exists() and not target.stat().st_mode & stat.S_IWUSR:
            raise PermissionError(errno.EACCES, "the file is read-only")
        replace_file(scratch, target)
    finally:
        scratch.unlink(missing_ok=True)


def _append_journal(root: Path, started_at: datetime, page: str) -> tuple[Path, bool]:
    """Adds the page's link line to that day's journal, unless the journal links the page already.
    Appends in place instead of replacing the file, so an edit Logseq saves at the same moment is
    not lost."""
    journals = _inside(root, root / "journals")
    journals.mkdir(exist_ok=True)
    path = _inside(root, journals / export.journal_file_name(started_at.date()))
    existing = path.read_bytes() if path.exists() else b""
    if export.journal_has_link(existing.decode("utf-8", errors="replace"), page):
        return path, False
    # The journal's own line ending, so the file does not end up with two kinds.
    newline = b"\r\n" if b"\r\n" in existing else b"\n"
    line = export.journal_line(page).encode("utf-8") + newline
    if existing and not existing.endswith(b"\n"):
        line = newline + line
    with open(path, "ab") as f:
        f.write(line)
    return path, True

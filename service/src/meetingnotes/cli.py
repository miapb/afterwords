"""Command-line tool: record, import, list, show, and run the worker or the local API."""
import _thread
import argparse
import dataclasses
import getpass
import json
import logging
import os
import queue
import shutil
import sqlite3
import sys
import threading
import time
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import IO

from meetingnotes import (
    app,
    audio_import,
    backup,
    coderepos,
    exporter,
    jobqueue,
    logseq_api,
    restore,
    retention,
    secrets,
    speakers,
    speech_download,
    store,
    trial_copy,
)
from meetingnotes.app import AudioUnavailableError, Deps, RecordingBusyError, RecordingSession, build_deps
from meetingnotes.config import Settings, data_dir
from meetingnotes.core import compare, export
from meetingnotes.core.merge import format_timestamp, format_transcript
from meetingnotes.db import safety
from meetingnotes.engines.keys import KEY_ENGINES
from meetingnotes.models import ENGINE_NAMES
from meetingnotes.pipeline import TRACK_FILES, delete_audio, iso
from meetingnotes.recorder import RecorderStatus
from meetingnotes.transcribe import TranscriberUnavailableError

log = logging.getLogger(__name__)

STATUS_INTERVAL_S = 1.0
PROGRESS_INTERVAL_S = 0.5
# How often the speech model's download says how far it is.
SAY_PROGRESS_S = 0.25
EXIT_INTERRUPTED = 130
WAV_RATE = 16_000
MAX_TITLE_CHARS = 300
# Commands that open the database run the audio sweep first; these also finish interrupted recordings.
RECOVER_COMMANDS = ("record", "import", "worker", "serve")
DB_COMMANDS = (
    *RECOVER_COMMANDS, "list", "show", "retry", "words", "export", "new", "notes", "compare", "code",
    "retention",
)


@dataclass
class Io:
    deps: Deps
    out: IO[str]
    err: IO[str]
    stdin: IO[str]

    def say(self, text: str = "") -> None:
        self.out.write(text + "\n")
        self.out.flush()

    def fail(self, text: str) -> None:
        self.err.write(f"Error: {text}\n")
        self.err.flush()


class WavFormatError(ValueError):
    pass


def main(
    argv: list[str] | None = None,
    *,
    deps: Deps | None = None,
    stdin: IO[str] | None = None,
    out: IO[str] | None = None,
) -> int:
    if out is None:
        _utf8_console()
        out = sys.stdout
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code or 0)
    _configure_logging(args)
    if args.command == "openapi":
        # Needs no data folder or settings, so it runs on a build machine too.
        return cmd_openapi(args, out)
    try:
        if args.command in DB_COMMANDS:
            # Before anything opens the database or reads the settings: both may be about to change.
            restored = restore.settle(
                deps.data_dir if deps else data_dir(), apply=args.command == "serve"
            )
            if restored and deps is not None:
                deps.reload_settings()
        io = Io(deps or build_deps(), out, sys.stderr, stdin or sys.stdin)
        if args.command == "serve":
            args.recovery = _open_or_recover(io.deps)
        elif args.command in DB_COMMANDS:
            if restore.why_not_open(io.deps.data_dir) is not None:
                # Opening it would make an empty one and hide the loss.
                io.fail("the database is gone. Open the app to restore a copy of it.")
                return 1
            _maintain(io.deps, recover=args.command in RECOVER_COMMANDS)
        return args.func(args, io)
    except KeyboardInterrupt:
        sys.stderr.write("Interrupted.\n")
        return EXIT_INTERRUPTED
    except (
        safety.DatabaseTooNewError, safety.UpgradeBackupError, store.UnknownSpaceError, restore.RestoreStuck
    ) as exc:
        # One line: the desktop app shows the service's last line when it cannot start.
        sys.stderr.write(f"Error: {exc}\n")
        sys.stderr.flush()
        return 1


def _open_or_recover(deps: Deps) -> restore.Reason | None:
    """Gets the database ready for the service. When it is damaged, gone or too new, why: the service then
    only offers a restore."""
    reason = restore.why_not_open(deps.data_dir)
    version = os.environ.get(backup.VERSION_ENV)
    if reason is None:
        try:
            trial_copy.before_opening(deps.db_path, version)
            _maintain(deps, recover=True)
            if safety.database_damaged(deps.db_path):
                # Damage in a part that was not read yet; the service would stop on it later.
                reason = "damaged"
        except (sqlite3.DatabaseError, safety.UpgradeBackupError, safety.DatabaseTooNewError) as exc:
            reason = restore.why_not_open(deps.data_dir, exc)
            if reason is None:
                raise
    if reason is None:
        trial_copy.opened(deps.data_dir, version)
    else:
        log.error("the database cannot be opened: %s", reason)
    return reason


def _maintain(deps: Deps, *, recover: bool) -> None:
    conn = deps.connect()
    try:
        if recover:
            app.recover(deps, conn)
        app.delete_due_audio(deps, conn)
        app.delete_orphan_audio(deps, conn)
        audio_import.delete_leftovers(deps.data_dir)
        restore.set_aside_unknown_audio(deps.data_dir, lambda: store.meeting_ids(conn))
        coderepos.finish_removals(conn)
    finally:
        conn.close()


def _utf8_console() -> None:
    # A redirected stdout on Windows defaults to the ANSI code page, which cannot encode every name.
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure:
            reconfigure(encoding="utf-8", errors="replace")


def _configure_logging(args: argparse.Namespace) -> None:
    chatty = args.command in ("worker", "serve")
    level = logging.INFO if args.verbose or chatty else logging.WARNING
    logging.basicConfig(
        level=level, format="%(asctime)s %(levelname)s %(name)s: %(message)s", stream=sys.stderr
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="meetingnotes", description="Record meetings, transcribe and summarize them locally."
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="log progress to stderr")
    sub = parser.add_subparsers(dest="command", required=True)

    def meeting_options(p: argparse.ArgumentParser) -> None:
        p.add_argument("--title", help="meeting title (default: date and time)")
        p.add_argument("--space", help="a space's key; default from settings")
        p.add_argument("--engine", choices=ENGINE_NAMES, help="summary engine; default from settings")
        p.add_argument(
            "--label-speakers",
            action=argparse.BooleanOptionalAction,
            default=None,
            help="label who speaks; default from settings (label_speakers_default)",
        )
        p.add_argument("--no-process", action="store_true", help="only queue the job; `worker` runs it")

    p = sub.add_parser("record", help="record microphone and computer audio until Enter")
    meeting_options(p)
    p.set_defaults(func=cmd_record)

    p = sub.add_parser("import", help="add existing 16 kHz mono WAV files as a meeting")
    p.add_argument("mic_wav", type=Path, metavar="MIC_WAV")
    p.add_argument("system_wav", type=Path, nargs="?", metavar="SYSTEM_WAV")
    p.add_argument("--system-only", action="store_true", help="treat the single file as the computer audio")
    meeting_options(p)
    p.set_defaults(func=cmd_import)

    p = sub.add_parser("new", help="create a meeting without a recording, for notes only")
    p.add_argument("--title", required=True, help="meeting title")
    p.add_argument("--space", help="a space's key; default from settings")
    p.add_argument(
        "--start", help="start time, such as 2026-03-02T09:00 (local time) or with a UTC offset; default now"
    )
    p.add_argument("--engine", choices=ENGINE_NAMES, help="engine for comparing notes; default from settings")
    p.set_defaults(func=cmd_new)

    p = sub.add_parser("notes", help="notes from other people: add them to a meeting, or list them")
    notes_sub = p.add_subparsers(dest="notes_command", required=True)
    q = notes_sub.add_parser("add", help="add someone else's notes, from a file or stdin")
    q.add_argument("id", type=int)
    q.add_argument("--author", required=True, help="who wrote the notes")
    q.add_argument("--file", type=Path, help="a Markdown or text file (UTF-8); default: read stdin")
    q.set_defaults(func=cmd_notes_add)
    q = notes_sub.add_parser("list", help="the notes added to a meeting (authors and sizes, not the text)")
    q.add_argument("id", type=int)
    q.set_defaults(func=cmd_notes_list)

    p = sub.add_parser("compare", help="compare a meeting's notes and write a combined draft")
    p.add_argument("id", type=int)
    p.add_argument("--engine", choices=ENGINE_NAMES, help="engine for this run only; default: the meeting's")
    p.add_argument(
        "--new-version",
        action="store_true",
        help="needed when the latest combined draft was edited; that one is kept as an earlier version",
    )
    p.add_argument("--no-process", action="store_true", help="only queue the job; `worker` runs it")
    p.set_defaults(func=cmd_compare)

    p = sub.add_parser("list", help="list meetings, newest first")
    p.add_argument("--space", help="a space's key")
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("show", help="show a meeting's summary")
    p.add_argument("id", type=int)
    p.add_argument("--transcript", action="store_true", help="print the transcript too")
    p.add_argument("--timings", action="store_true", help="print the time per processing step")
    p.set_defaults(func=cmd_show)

    p = sub.add_parser("export", help="print a meeting as Markdown, or write it as a file or to Logseq")
    p.add_argument("id", type=int)
    p.add_argument(
        "--parts", nargs="+", choices=export.PARTS,
        help="default: all; for Logseq, the logseq_content setting",
    )
    p.add_argument(
        "--to", choices=("stdout", "file", "logseq", "logseq-db"), default="stdout",
        help="file: the export folder; logseq: the Logseq graph folder (both from the settings);"
        " logseq-db: the chosen Logseq database graph, through Logseq's API server",
    )
    p.add_argument(
        "--format", choices=("markdown", "llm"), default="markdown",
        help="for stdout: llm adds a short header saying what the text is",
    )
    p.add_argument(
        "--dry-run", action="store_true", help="logseq-db: only say what the export would do; writes nothing"
    )
    p.add_argument("--show-title", action="store_true", help="logseq-db: also print the page title")
    p.add_argument(
        "--debug-shape", action="store_true",
        help="with --dry-run: print the key names (not the values) of Logseq's answer about the open graph",
    )
    p.set_defaults(func=cmd_export)

    p = sub.add_parser("logseq", help="Logseq database graphs: API token, chosen graph, status")
    logseq_sub = p.add_subparsers(dest="logseq_command", required=True)
    q = logseq_sub.add_parser(
        "set-token", help="store the token of Logseq's API server (asked for hidden, or read from stdin)"
    )
    q.set_defaults(func=cmd_logseq_set_token)
    q = logseq_sub.add_parser("clear-token", help="remove the stored token")
    q.set_defaults(func=cmd_logseq_clear_token)
    q = logseq_sub.add_parser("set-graph", help="choose the database graph that exports may write to")
    q.add_argument("name", help="the graph's name as Logseq shows it")
    q.set_defaults(func=cmd_logseq_set_graph)
    q = logseq_sub.add_parser(
        "status", help="token stored, server answers, open versus chosen graph (read-only)"
    )
    q.add_argument(
        "--debug-shape", action="store_true",
        help="print the key names (not the values) of Logseq's answer about the open graph",
    )
    q.set_defaults(func=cmd_logseq_status)

    p = sub.add_parser("worker", help="process queued meetings until Ctrl+C")
    p.add_argument("--once", action="store_true", help="exit when the queue is empty")
    # Used by `serve`: wait for the worker lock, and stop when stdin closes.
    p.add_argument("--supervised", action="store_true", help=argparse.SUPPRESS)
    p.set_defaults(func=cmd_worker)

    # Used by `serve`: downloads the speech model, says how far it is on stdout, stops when stdin closes.
    p = sub.add_parser("speech-model")
    p.set_defaults(func=cmd_speech_model)

    p = sub.add_parser("retry", help="process a meeting again from the step that failed")
    p.add_argument("id", type=int)
    p.add_argument("--no-process", action="store_true", help="only re-queue; `worker` runs it")
    p.set_defaults(func=cmd_retry)

    p = sub.add_parser("devices", help="list audio device names for the settings file")
    p.set_defaults(func=cmd_devices)

    p = sub.add_parser("words", help="show or set the custom word list used for transcription")
    p.add_argument("--set", dest="words", metavar="W1,W2,...", help="replace the list; empty clears it")
    p.set_defaults(func=cmd_words)

    p = sub.add_parser("reindex", help="check the search index and rebuild it from the meetings")
    p.add_argument("--check", action="store_true", help="only check; exit 1 when the index is out of step")
    p.set_defaults(func=cmd_reindex)

    p = sub.add_parser("settings", help="show the settings file path and values")
    p.set_defaults(func=cmd_settings)

    p = sub.add_parser("speakers", help="speaker labels: models, and labelling a processed meeting")
    speaker_sub = p.add_subparsers(dest="speakers_command", required=True)
    q = speaker_sub.add_parser("status", help="whether labelling can run; no network")
    q.set_defaults(func=cmd_speakers_status)
    q = speaker_sub.add_parser("download", help="download the speaker model now")
    q.set_defaults(func=cmd_speakers_download)
    q = speaker_sub.add_parser("label", help="label a processed meeting while its audio is kept")
    q.add_argument("id", type=int)
    q.add_argument("--summary", action="store_true", help="also write the summary again, with the names")
    q.add_argument("--no-process", action="store_true", help="only queue the job; `worker` runs it")
    q.set_defaults(func=cmd_speakers_label)

    p = sub.add_parser("engines", help="summary engines: status, API keys, a connection test, the default")
    engine_sub = p.add_subparsers(dest="engines_command", required=True)
    q = engine_sub.add_parser("list", help="each engine, where it sends the text, and whether it is ready")
    q.set_defaults(func=cmd_engines_list)
    q = engine_sub.add_parser("set", help="change an engine's model, address, name or context size")
    q.add_argument("name", choices=ENGINE_NAMES)
    q.add_argument("--model")
    q.add_argument("--base-url", help="openai: e.g. https://api.example.com/v1 or http://127.0.0.1:1234/v1")
    q.add_argument("--name", dest="display_name", help="openai: shown instead of the host name")
    q.add_argument("--context-tokens", type=int, help="ollama and openai: the model's context window")
    q.set_defaults(func=cmd_engines_set)
    q = engine_sub.add_parser("set-key", help="store an engine's API key (asked for hidden, or from stdin)")
    q.add_argument("name", choices=KEY_ENGINES)
    q.set_defaults(func=cmd_engines_set_key)
    q = engine_sub.add_parser("delete-key", help="remove an engine's stored API key")
    q.add_argument("name", choices=KEY_ENGINES)
    q.set_defaults(func=cmd_engines_delete_key)
    q = engine_sub.add_parser("test", help="send one tiny fixed prompt (no meeting text) and report")
    q.add_argument("name", choices=ENGINE_NAMES)
    q.set_defaults(func=cmd_engines_test)
    q = engine_sub.add_parser("use", help="make an engine the default for new meetings (finishes the setup)")
    q.add_argument("name", choices=ENGINE_NAMES)
    q.add_argument("--force", action="store_true", help="also when the engine is not ready yet")
    q.set_defaults(func=cmd_engines_use)

    p = sub.add_parser("code", help="where in the code: linked repo folders, their index, meeting matches")
    code_sub = p.add_subparsers(dest="code_command", required=True)
    q = code_sub.add_parser("add", help="link a repo folder to a space and index it")
    q.add_argument("path", help="full path of the repo folder on this PC")
    q.add_argument("--space", required=True, help="a space's key; only its meetings use the repo")
    q.add_argument("--name", help="shown name (default: the folder name)")
    q.add_argument("--no-index", action="store_true", help="link only; run `code index` later")
    q.set_defaults(func=cmd_code_add)
    q = code_sub.add_parser("list", help="linked repo folders and their index state")
    q.set_defaults(func=cmd_code_list)
    q = code_sub.add_parser("remove", help="unlink a repo folder and delete its index (not the folder)")
    q.add_argument("id", type=int)
    q.set_defaults(func=cmd_code_remove)
    q = code_sub.add_parser("index", help="re-index changed files of one repo, or of all")
    q.add_argument("id", type=int, nargs="?", help="default: every linked repo")
    q.set_defaults(func=cmd_code_index)
    q = code_sub.add_parser("matches", help="files and symbols for the topics of a meeting's summary")
    q.add_argument("id", type=int, help="meeting id")
    q.add_argument("--refresh", action="store_true", help="find them again now from the current index")
    q.add_argument("--topics", action="store_true", help="show each topic's text from the summary")
    q.set_defaults(func=cmd_code_matches)

    p = sub.add_parser("serve", help="run the local API for the desktop app (127.0.0.1 only)")
    p.add_argument("--port", type=int, default=0, help="default: a free port, printed on the first line")
    p.add_argument(
        "--dev-origin",
        action="append",
        default=[],
        metavar="URL",
        help="also allow this dev server page origin, such as http://localhost:5173 (repeatable)",
    )
    p.add_argument(
        "--exit-on-stdin-eof",
        action="store_true",
        help="shut down cleanly when stdin closes (for the desktop app that starts the service)",
    )
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("backup", help="back up the database, settings and audio; list or check backups")
    p.add_argument(
        "folder", nargs="?", type=Path, help="where to write the backup (default: the one chosen in Settings)"
    )
    choice = p.add_mutually_exclusive_group()
    choice.add_argument(
        "--list", action="store_true", help="list the database copies made automatically before upgrades"
    )
    choice.add_argument(
        "--verify", type=Path, metavar="BACKUP", help="check a backup folder against its backup.json"
    )
    p.set_defaults(func=cmd_backup)

    p = sub.add_parser("retention", help="archive or delete old meetings by the rules saved in Settings")
    choice = p.add_mutually_exclusive_group(required=True)
    choice.add_argument("--preview", action="store_true", help="only count what the rules would do now")
    choice.add_argument(
        "--run", action="store_true", help="apply the rules once (a database copy is made before deleting)"
    )
    p.add_argument(
        "--allow-many", action="store_true",
        help="with --run: delete even when the rule takes more than half of all meetings",
    )
    p.set_defaults(func=cmd_retention)

    p = sub.add_parser("openapi", help="write the API's OpenAPI schema as JSON (no server is started)")
    p.add_argument("--out", type=Path, metavar="FILE", help="default: stdout")
    p.set_defaults(func=cmd_openapi)
    return parser


# record


def cmd_record(args: argparse.Namespace, io: Io) -> int:
    conn = io.deps.connect()
    try:
        try:
            session = RecordingSession(
                io.deps,
                conn,
                title=args.title,
                space=args.space,
                engine=args.engine,
                label_speakers=args.label_speakers,
            )
        except (AudioUnavailableError, RecordingBusyError) as exc:
            io.fail(str(exc))
            return 1
        io.say(f"Meeting {session.meeting_id}: {session.meeting.title}")
        if session.low_space_min is not None:
            fits = f"Room for about {session.low_space_min} min of recording."
            io.say(f"Warning: the disk is almost full. {fits}")
        io.say("Press Enter to stop. Type p and Enter to pause or resume.")
        interrupted = False
        try:
            _record_until_stopped(session, io)
        except KeyboardInterrupt:
            interrupted = True
        finally:
            meeting, job = session.stop()
        io.say(f"Stopped. Audio saved in {meeting.audio_dir}")
        if interrupted:
            io.say(f"Meeting {meeting.id} is queued. Run `meetingnotes worker` to process it.")
            return EXIT_INTERRUPTED
        return _after_queued(args, io, conn, meeting.id, job.id)
    finally:
        conn.close()


def _record_until_stopped(session: RecordingSession, io: Io) -> None:
    lines: queue.Queue = queue.Queue()

    def read_lines() -> None:
        while True:
            try:
                line = io.stdin.readline()
            except BaseException as exc:
                lines.put(exc)
                return
            lines.put(line)
            if not line:
                return

    threading.Thread(target=read_lines, name="stdin", daemon=True).start()
    tty = io.out.isatty()
    shown = None
    while True:
        status = session.status()
        line = status_line(status)
        if tty:
            io.out.write("\r" + line.ljust(70))
            io.out.flush()
        elif _status_key(status) != shown:
            io.say(line)
        shown = _status_key(status)
        try:
            item = lines.get(timeout=STATUS_INTERVAL_S)
        except queue.Empty:
            continue
        if isinstance(item, BaseException):
            raise item
        command = item.strip().lower()
        if not item or not command:
            break
        if command == "p":
            if status.state == "paused":
                session.resume()
            else:
                session.pause()
        else:
            io.say("Unknown input. Enter stops, p pauses or resumes.")
    if tty:
        io.say()


def _status_key(status: RecorderStatus) -> tuple:
    return status.state, status.mic_active, status.system_active, status.save_problem


def status_line(status: RecorderStatus) -> str:
    label = "PAUSED" if status.state == "paused" else "RECORDING"
    mic = "on" if status.mic_active else "OFF"
    system = "on" if status.system_active else "OFF"
    problem = {"disk_full": "  NOT SAVED: disk full", "other": "  NOT SAVED"}.get(status.save_problem, "")
    return f"[{label}] {format_timestamp(status.elapsed_ms)}  mic {mic}  computer audio {system}{problem}"


# import


def check_wav(path: Path) -> float:
    """Seconds of audio, or WavFormatError when the file is not a 16 kHz mono WAV."""
    import soundfile as sf

    if not path.is_file():
        raise WavFormatError(f"{path}: file not found")
    try:
        info = sf.info(str(path))
    except RuntimeError:
        raise WavFormatError(f"{path.name}: not a readable audio file") from None
    if info.format != "WAV" or info.samplerate != WAV_RATE or info.channels != 1:
        raise WavFormatError(
            f"{path.name}: expected a 16 kHz mono WAV, got {info.format} at {info.samplerate} Hz with "
            f"{info.channels} channel(s). Convert it with: ffmpeg -i IN -ar 16000 -ac 1 OUT.wav"
        )
    return info.frames / info.samplerate


def cmd_import(args: argparse.Namespace, io: Io) -> int:
    files: list[Path] = [args.mic_wav] + ([args.system_wav] if args.system_wav else [])
    if args.system_only and len(files) > 1:
        io.fail("--system-only takes one file")
        return 2
    tracks = ["system"] if args.system_only else ["mic", "system"][: len(files)]
    try:
        seconds = [check_wav(f) for f in files]
    except WavFormatError as exc:
        io.fail(str(exc))
        return 2
    if len(seconds) == 2 and abs(seconds[0] - seconds[1]) > 1.0:
        io.say("Warning: the two files differ in length; both are assumed to start at the same moment.")

    ended = datetime.fromtimestamp(files[0].stat().st_mtime, UTC)
    started = ended - timedelta(seconds=max(seconds))
    duration_ms = round(max(seconds) * 1000)
    settings = io.deps.settings
    conn = io.deps.connect()
    try:
        meeting = store.create_meeting(
            conn,
            title=args.title or f"Import {files[0].stem}",
            space=args.space or store.space_or_first(conn, settings.default_space),
            engine=args.engine or settings.default_engine,
            label_speakers=(
                settings.label_speakers_default if args.label_speakers is None else args.label_speakers
            ),
            started_at=iso(started),
        )
        audio_dir = io.deps.audio_dir_for(meeting.id)
        try:
            audio_dir.mkdir(parents=True, exist_ok=True)
            for track, source in zip(tracks, files, strict=True):
                shutil.copyfile(source, audio_dir / TRACK_FILES[track])
        except OSError as exc:
            _undo_import(conn, meeting.id, audio_dir, iso(ended))
            io.fail(f"could not copy the audio: {exc}")
            return 1
        store.update_meeting(
            conn,
            meeting.id,
            audio_dir=str(audio_dir),
            ended_at=iso(ended),
            duration_ms=duration_ms,
            status="queued",
        )
        destination = jobqueue.fixed_destination(conn, meeting.id, None, io.deps.settings)
        job = store.enqueue_job(conn, meeting.id, destination=destination)
        what = " + ".join(tracks)
        io.say(f"Imported as meeting {meeting.id} ({what}, {format_timestamp(duration_ms)})")
        return _after_queued(args, io, conn, meeting.id, job.id)
    finally:
        conn.close()


def _undo_import(conn, meeting_id: int, audio_dir: Path, ended_at: str) -> None:
    try:
        delete_audio(str(audio_dir))
    except OSError as exc:
        # A later meeting could reuse the id and pick up the leftover file, so keep the row as failed.
        store.update_meeting(conn, meeting_id, status="failed", ended_at=ended_at)
        log.warning("meeting %d: partial import not removed: %s", meeting_id, type(exc).__name__)
        return
    store.delete_meeting(conn, meeting_id)


# processing


def _after_queued(args: argparse.Namespace, io: Io, conn, meeting_id: int, job_id: int) -> int:
    if args.no_process:
        io.say(f"Queued. Run `meetingnotes worker` to process meeting {meeting_id}.")
        return 0
    return process_now(io, conn, meeting_id, job_id)


def process_now(io: Io, conn, meeting_id: int, job_id: int, done_hint: str | None = None) -> int:
    lock = io.deps.worker_lock()
    if not lock.acquire():
        io.say(f"A worker is already running; it will process meeting {meeting_id}.")
        return 0
    try:
        errors: list[BaseException] = []
        done = threading.Event()

        def work() -> None:
            worker_conn = io.deps.connect()
            try:
                runner = io.deps.job_runner(worker_conn)
                # Older queued jobs run first: the queue is first in, first out.
                while store.get_job(worker_conn, job_id).state not in ("done", "failed"):
                    if not runner.run_next():
                        break
            except BaseException as exc:
                errors.append(exc)
            finally:
                worker_conn.close()
                done.set()

        threading.Thread(target=work, name="job", daemon=True).start()
        io.say(f"Processing meeting {meeting_id}...")
        try:
            _watch(io, conn, job_id, done)
        except KeyboardInterrupt:
            io.say(f"Interrupted. Run `meetingnotes worker` to finish meeting {meeting_id}.")
            return EXIT_INTERRUPTED
    finally:
        lock.release()

    if errors:
        io.fail(f"processing stopped: {type(errors[0]).__name__}")
        return 1
    job = store.get_job(conn, job_id)
    if job.state != "done":
        io.fail(f"processing failed at step {job.step}: {job.error}")
        io.say(f"Fix the cause, then run `meetingnotes retry {meeting_id}`.")
        return 1
    print_timings(io, conn, meeting_id)
    io.say(done_hint or f"Done. See the summary with `meetingnotes show {meeting_id}`.")
    return 0


def _watch(io: Io, conn, job_id: int, done: threading.Event) -> None:
    shown = None
    while True:
        finished = done.wait(PROGRESS_INTERVAL_S)
        job = store.get_job(conn, job_id)
        if job.state in ("queued", "running"):
            key = (job.step, int(job.progress * 10))
            if key != shown:
                io.say(f"  {job.step:<10} {job.progress:4.0%}")
                shown = key
        if finished:
            return


def print_timings(io: Io, conn, meeting_id: int) -> None:
    timings = store.step_timings(conn, meeting_id)
    if not timings:
        io.say("No step timings yet.")
        return
    io.say("Time per step:")
    for step, seconds in timings:
        io.say(f"  {step:<10} {seconds:8.1f} s")
    io.say(f"  {'total':<10} {sum(s for _, s in timings):8.1f} s")


# list, show


def cmd_list(args: argparse.Namespace, io: Io) -> int:
    conn = io.deps.connect()
    try:
        meetings = store.list_meetings(conn, space=args.space)
    finally:
        conn.close()
    if not meetings:
        io.say("No meetings.")
        return 0
    io.say(f"{'ID':>5}  {'Date':<16}  {'Space':<8}  {'Status':<10}  {'Length':>8}  Title")
    for m in meetings:
        length_text = format_timestamp(m.duration_ms) if m.duration_ms is not None else "-"
        date = local_time(m.started_at)
        io.say(f"{m.id:>5}  {date:<16}  {m.space:<8}  {m.status:<10}  {length_text:>8}  {m.title}")
    return 0


def cmd_show(args: argparse.Namespace, io: Io) -> int:
    conn = io.deps.connect()
    try:
        try:
            m = store.get_meeting(conn, args.id)
        except KeyError:
            io.fail(f"no meeting {args.id}")
            return 1
        length = format_timestamp(m.duration_ms) if m.duration_ms is not None else "-"
        io.say(f"Meeting {m.id}: {m.title}")
        io.say(
            f"{local_time(m.started_at)}  length {length}"
            f"  space {m.space}  status {m.status}  engine {m.engine}  language {m.language or '-'}"
        )
        if not m.recorded:
            io.say("No recording: this meeting holds notes only.")
        job = store.latest_job(conn, m.id, with_side_jobs=False)
        if job and job.state != "done":
            error = f": {job.error}" if job.error else ""
            io.say(f"Job {job.state} at step {job.step} ({job.progress:.0%}){error}")
        summary = store.latest_summary(conn, m.id)
        io.say()
        if summary:
            io.say(store.speaker_names(conn, m.id).in_text(summary.body_markdown))
        else:
            io.say("No summary yet.")
        if args.transcript:
            io.say()
            io.say("Transcript:")
            io.say(format_transcript(store.get_segments(conn, m.id)) or "(empty)")
        if args.timings:
            io.say()
            print_timings(io, conn, m.id)
        return 0
    finally:
        conn.close()


def cmd_export(args: argparse.Namespace, io: Io) -> int:
    conn = io.deps.connect()
    try:
        try:
            meeting = exporter.load(conn, args.id)
        except KeyError:
            io.fail(f"no meeting {args.id}")
            return 1
        if args.debug_shape and not (args.dry_run and args.to == "logseq-db"):
            io.fail("--debug-shape works only with --to logseq-db --dry-run")
            return 2
        if args.to == "logseq-db":
            return _export_logseq_db(args, io, conn)
        if args.dry_run or args.show_title:
            io.fail("--dry-run and --show-title work only with --to logseq-db")
            return 2
        if args.to == "stdout":
            render = export.render_llm if args.format == "llm" else export.render_markdown
            io.out.write(render(meeting, args.parts))
            io.out.flush()
            return 0
        try:
            if args.to == "file":
                folder = exporter.export_dir(io.deps.settings)
                result = exporter.export_file(conn, args.id, folder, args.parts)
                io.say(f"{'Updated' if result.replaced else 'Saved'} {result.path}")
            else:
                graph = exporter.logseq_graph(io.deps.settings.logseq_graph_dir)
                page = exporter.export_logseq(
                    conn, args.id, graph, args.parts, io.deps.settings.logseq_content
                )
                io.say(f"{'Updated' if page.replaced else 'Saved'} the page {page.path}")
                io.say(
                    f"{'Added a link to' if page.journal_added else 'Already linked from'} the journal"
                    f" {page.journal}"
                )
        except exporter.ExportError as exc:
            io.fail(str(exc))
            return 1
        return 0
    finally:
        conn.close()


def _export_logseq_db(args: argparse.Namespace, io: Io, conn) -> int:
    settings = io.deps.settings
    try:
        graph = logseq_api.chosen_graph(settings)
        with logseq_api.open_client(settings) as client:
            if args.dry_run:
                dry = logseq_api.plan_export(
                    conn, args.id, client, graph, args.parts, settings.logseq_content
                )
                io.say(f'The graph "{graph}" is open in Logseq.')
                io.say(f"Database graph: {_yes_no(dry.graph.is_db)}")
                if args.debug_shape:
                    _say_shape(io, dry.graph)
                io.say(f"The export would {dry.plan.describe(args.show_title)}.")
                io.say("Nothing was written (dry run).")
                return 0
            result = logseq_api.export_to_graph(
                conn, args.id, client, graph, args.parts, settings.logseq_content
            )
    except (exporter.ExportError, logseq_api.LogseqError) as exc:
        io.fail(str(exc))
        return 1
    io.say(f'Exported to the graph "{graph}": {result.plan.describe(args.show_title)}.')
    if warning := result.warning():
        io.fail(warning)
        # A missing journal link leaves a correct page; only a changed graph is a failure.
        return 1 if result.graph_changed else 0
    return 0


def _yes_no(value: bool | None) -> str:
    return {True: "yes", False: "no", None: "cannot tell"}[value]


def _say_shape(io: Io, graph: logseq_api.GraphInfo) -> None:
    io.say(f"Answer keys:   {', '.join(graph.keys) if graph.keys else '(none)'}")


# new, notes, compare


def parse_start(text: str) -> str:
    """An ISO date and time; without a UTC offset it is local time."""
    try:
        moment = datetime.fromisoformat(text.strip())
    except ValueError:
        raise ValueError(f"not a date and time: {text[:40]!r}; use for example 2026-03-02T09:00") from None
    return iso(moment.astimezone() if moment.tzinfo is None else moment)


def cmd_new(args: argparse.Namespace, io: Io) -> int:
    title = " ".join(args.title.split())
    if not title or len(title) > MAX_TITLE_CHARS:
        io.fail(f"the title must have 1 to {MAX_TITLE_CHARS} characters")
        return 2
    try:
        started_at = parse_start(args.start) if args.start else None
    except ValueError as exc:
        io.fail(str(exc))
        return 2
    settings = io.deps.settings
    conn = io.deps.connect()
    try:
        meeting = store.create_notes_meeting(
            conn,
            title=title,
            space=args.space or store.space_or_first(conn, settings.default_space),
            engine=args.engine or settings.default_engine,
            started_at=started_at,
        )
    finally:
        conn.close()
    when = local_time(meeting.started_at)
    io.say(f"Created meeting {meeting.id} without a recording ({meeting.space}, {when}).")
    return 0


def read_note_text(args: argparse.Namespace, io: Io) -> str:
    if args.file is None:
        return io.stdin.read()
    try:
        return args.file.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError(f"{args.file.name} is not UTF-8 text") from None
    except OSError as exc:
        raise ValueError(f"{args.file.name} could not be read ({type(exc).__name__})") from None


def cmd_notes_add(args: argparse.Namespace, io: Io) -> int:
    try:
        author = compare.clean_author(args.author)
        text = read_note_text(args, io).replace("\r\n", "\n")
    except ValueError as exc:
        io.fail(str(exc))
        return 2
    if not text.strip():
        io.fail("the notes are empty")
        return 2
    if len(text) > compare.MAX_OTHER_NOTE_CHARS:
        io.fail(f"the notes are longer than {compare.MAX_OTHER_NOTE_CHARS} characters")
        return 2
    conn = io.deps.connect()
    try:
        try:
            store.get_meeting(conn, args.id)
        except KeyError:
            io.fail(f"no meeting {args.id}")
            return 1
        if store.count_other_notes(conn, args.id) >= compare.MAX_OTHER_NOTES:
            io.fail(f"a meeting holds at most {compare.MAX_OTHER_NOTES} added notes")
            return 1
        note = store.add_other_note(conn, args.id, author, text)
    finally:
        conn.close()
    io.say(f"Added note {note.id} to meeting {args.id} ({len(text)} characters).")
    return 0


def cmd_notes_list(args: argparse.Namespace, io: Io) -> int:
    conn = io.deps.connect()
    try:
        try:
            store.get_meeting(conn, args.id)
        except KeyError:
            io.fail(f"no meeting {args.id}")
            return 1
        notes = store.list_other_notes(conn, args.id)
        own = len(store.get_note(conn, args.id).strip())
    finally:
        conn.close()
    io.say(f"My notes: {own} characters." if own else "My notes: none.")
    if not notes:
        io.say("No notes from others.")
        return 0
    io.say(f"{'ID':>5}  {'Added':<16}  {'Chars':>7}  Author")
    for n in notes:
        io.say(f"{n.id:>5}  {local_time(n.created_at):<16}  {len(n.body_markdown):>7}  {n.author}")
    return 0


def cmd_compare(args: argparse.Namespace, io: Io) -> int:
    conn = io.deps.connect()
    try:
        try:
            job = jobqueue.compare_notes(
                conn, args.id, args.engine, after_edit=args.new_version, settings=io.deps.settings
            )
        except KeyError:
            io.fail(f"no meeting {args.id}")
            return 1
        except ValueError as exc:
            io.fail(str(exc))
            return 1
        from meetingnotes.engines import status as engine_status

        settings = io.deps.settings
        sent_to = engine_status.destination(settings, job.engine)[0] if job.engine else "the cloud engine"
        local = job.engine is not None and engine_status.is_local(settings, job.engine)
        where = "stay on this PC" if local else f"are sent to {sent_to}"
        io.say(f"Comparison of meeting {args.id} queued with {job.engine}: the notes {where}.")
        if args.no_process:
            return 0
        hint = f"Done. Export the combined draft with `meetingnotes export {args.id} --parts combined`."
        return process_now(io, conn, args.id, job.id, done_hint=hint)
    finally:
        conn.close()


# worker, retry


def cmd_worker(args: argparse.Namespace, io: Io) -> int:
    if args.supervised:
        return _run_supervised(io)
    lock = io.deps.worker_lock()
    if not lock.acquire():
        io.fail("another worker is already running")
        return 1
    conn = io.deps.connect()
    try:
        runner = io.deps.job_runner(conn)
        if args.once:
            count = 0
            while runner.run_next():
                count += 1
            io.say(f"Processed {count} job(s).")
            return 0
        io.say("Worker running. Press Ctrl+C to stop.")
        try:
            runner.run_forever(threading.Event())
        except KeyboardInterrupt:
            io.say("Worker stopped. An unfinished step runs again next time.")
        return 0
    finally:
        conn.close()
        lock.release()


def _run_supervised(io: Io) -> int:
    """Run jobs until stdin closes: the parent closed it, or the parent is gone."""
    stop = threading.Event()
    guard = threading.Lock()
    running = True

    def watch_stdin() -> None:
        try:
            while io.stdin.readline():
                pass
        except (OSError, ValueError):
            pass
        with guard:
            if running:
                stop.set()
                # Interrupts a long step too; the job gives its attempt back and resumes next start.
                _thread.interrupt_main()

    try:
        threading.Thread(target=watch_stdin, name="stdin", daemon=True).start()
        app.run_worker(io.deps, stop)
        with guard:
            running = False
    except KeyboardInterrupt:
        with guard:
            running = False
    return 0


def cmd_speech_model(args: argparse.Namespace, io: Io) -> int:
    def watch_stdin() -> None:
        try:
            while io.stdin.readline():
                pass
        except (OSError, ValueError):
            pass
        # The library's download threads cannot be stopped, and a file cut off is fetched again.
        os._exit(EXIT_INTERRUPTED)

    threading.Thread(target=watch_stdin, name="stdin", daemon=True).start()

    said_at = float("-inf")

    def say(line: str) -> None:
        io.out.write(line + "\n")
        io.out.flush()

    def on_progress(progress: float) -> None:
        nonlocal said_at
        now = time.monotonic()
        if now - said_at >= SAY_PROGRESS_S:
            said_at = now
            say(speech_download.progress_line(progress))

    try:
        io.deps.transcriber.download_model(on_progress)
    except TranscriberUnavailableError as exc:
        say(speech_download.error_line(str(exc)))
        return 1
    return 0


def cmd_retry(args: argparse.Namespace, io: Io) -> int:
    conn = io.deps.connect()
    try:
        try:
            meeting = store.get_meeting(conn, args.id)
        except KeyError:
            io.fail(f"no meeting {args.id}")
            return 1
        job = store.latest_job(conn, args.id, with_side_jobs=False)
        if job is None:
            io.fail(f"meeting {args.id} has no job")
            return 1
        if job.state == "done":
            io.fail(f"meeting {args.id} is already processed")
            return 1
        if job.state == "failed":
            from meetingnotes.engines.status import destination

            job = jobqueue.retry(conn, args.id, io.deps.settings)
            where, _ = destination(io.deps.settings, job.engine or meeting.engine)
            io.say(f"Meeting {args.id} queued again at step {job.step}; the text goes to {where}.")
        else:
            io.say(f"Meeting {args.id} is already queued at step {job.step}.")
        if args.no_process:
            return 0
        return process_now(io, conn, args.id, job.id)
    finally:
        conn.close()


# devices, words, settings, serve


def cmd_devices(args: argparse.Namespace, io: Io) -> int:
    try:
        devices = io.deps.list_devices()
    except AudioUnavailableError as exc:
        io.fail(str(exc))
        return 1
    settings = io.deps.settings
    io.say("Microphones (mic_device):")
    for name in devices.mic:
        io.say(f"  {name}")
    io.say("Outputs to capture (system_device):")
    for name in devices.system:
        io.say(f"  {name}")
    io.say(f"Configured: mic_device={settings.mic_device!r} system_device={settings.system_device!r}")
    io.say("An empty value means the default device of the system.")
    return 0


def cmd_words(args: argparse.Namespace, io: Io) -> int:
    conn = io.deps.connect()
    try:
        if args.words is not None:
            store.set_words(conn, args.words.split(","))
        words = store.get_words(conn)
    finally:
        conn.close()
    if not words:
        io.say("The word list is empty.")
    for word in words:
        io.say(word)
    return 0


def cmd_reindex(args: argparse.Namespace, io: Io) -> int:
    conn = io.deps.connect()
    try:
        broken = store.check_search_index(conn)
        if args.check:
            if broken:
                io.fail(f"the search index is out of step ({', '.join(broken)}); run `meetingnotes reindex`")
                return 1
            io.say("The search index is in step with the meetings.")
            return 0
        counts = store.rebuild_search_index(conn)
        still = store.check_search_index(conn)
    finally:
        conn.close()
    io.say("Was out of step: " + ", ".join(broken) if broken else "The index was in step.")
    io.say(
        f"Rebuilt the search index: {counts['segments']} transcript lines, {counts['summaries']} summaries,"
        f" {counts['notes']} notes, {counts['other_notes']} added notes, {counts['comparisons']} combined"
        " drafts."
    )
    if still:
        io.fail(f"still out of step after the rebuild: {', '.join(still)}")
        return 1
    return 0


def cmd_settings(args: argparse.Namespace, io: Io) -> int:
    path = io.deps.data_dir / "settings.json"
    if not path.exists():
        io.deps.settings.save(io.deps.data_dir)
        io.say("Created the settings file with the defaults.")
    io.say(f"Settings file: {path}")
    io.say(f"Database:      {io.deps.db_path}")
    io.say(json.dumps(asdict(io.deps.settings), indent=2))
    return 0


def cmd_speakers_status(args: argparse.Namespace, io: Io) -> int:
    status = speakers.speakers_status(io.deps.data_dir)
    yes = {True: "yes", False: "no"}
    io.say(f"Usable:         {yes[status.usable]}")
    if status.reason:
        io.say(f"Why not:        {status.reason}")
    io.say(f"Installed:      {yes[status.installed]}")
    io.say(f"Models on PC:   {yes[status.models_present]}")
    io.say(f"Model:          {status.model}")
    if status.note:
        io.say(status.note)
    return 0 if status.usable else 1


def cmd_engines_list(args: argparse.Namespace, io: Io) -> int:
    from meetingnotes.engines import status as engine_status

    settings = io.deps.settings
    for s in engine_status.engine_statuses(settings):
        default = "  (default)" if s.name == settings.default_engine else ""
        io.say(f"{s.name}: {s.display_name}{default}")
        io.say(f"  Ready:     {'yes' if s.usable else 'no'}" + (f": {s.reason}" if s.reason else ""))
        if s.hint:
            io.say(f"  Fix:       {s.hint}")
        io.say(f"  Text goes: {s.destination}")
        if s.model:
            io.say(f"  Model:     {s.model}")
        if s.uses_key:
            key = "yes, from ANTHROPIC_API_KEY" if s.key_from_env else "yes" if s.key_set else "no"
            io.say(f"  Key set:   {key}")
    return 0


def cmd_engines_set(args: argparse.Namespace, io: Io) -> int:
    import pydantic

    from meetingnotes import api_models
    from meetingnotes.engines import status as engine_status

    given = {
        field: getattr(args, field)
        for field in ("model", "base_url", "display_name", "context_tokens")
        if getattr(args, field) is not None
    }
    if not given:
        io.fail("give at least one of --model, --base-url, --name, --context-tokens")
        return 1
    allowed = engine_status.SETTING_FIELDS[args.name]
    options = {"model": "--model", "base_url": "--base-url", "display_name": "--name"}
    wrong = [options.get(field, "--context-tokens") for field in given if field not in allowed]
    if wrong:
        io.fail(f"the {args.name} engine has no {', '.join(wrong)} setting")
        return 1
    try:
        checked = api_models.EnginePatch.model_validate(given).model_dump()
    except pydantic.ValidationError as exc:
        # The messages only: the input could be a URL with a key in it.
        io.fail("; ".join(f"{e['loc'][-1]}: {e['msg']}" for e in exc.errors()))
        return 1
    from meetingnotes.engines import keys as engine_keys

    before = Settings.load(io.deps.data_dir)
    updates = engine_status.with_context_size(before, engine_status.setting_updates(args.name, checked))
    settings = dataclasses.replace(before, **updates)
    if args.name == "openai":
        try:
            engine_keys.forget_moved_key(before, settings)
        except engine_keys.KeyStoreError as exc:
            io.fail(str(exc))
            return 1
    settings.save(io.deps.data_dir)
    for f in dataclasses.fields(Settings):
        setattr(io.deps.settings, f.name, getattr(settings, f.name))
    status = engine_status.engine_status(io.deps.settings, args.name)
    ready = "ready" if status.usable else f"not ready: {status.reason}" + (
        f" Fix: {status.hint}" if status.hint else ""
    )
    io.say(f"{args.name} saved; the text goes to {status.destination}. It is {ready}")
    return 0


def cmd_engines_set_key(args: argparse.Namespace, io: Io) -> int:
    from meetingnotes.engines import keys as engine_keys

    # Never an argument: it would end up in the shell history and the process list.
    if io.stdin.isatty():
        key = getpass.getpass(f"API key for {args.name} (input hidden): ")
    else:
        key = io.stdin.readline()
    try:
        engine_keys.save_key(args.name, io.deps.settings, key)
    except (ValueError, engine_keys.KeyStoreError) as exc:
        io.fail(str(exc))
        return 1
    io.say(f"Key saved in {secrets.STORE}.")
    return 0


def cmd_engines_delete_key(args: argparse.Namespace, io: Io) -> int:
    from meetingnotes.engines import keys as engine_keys

    try:
        engine_keys.delete_key(args.name, io.deps.settings)
    except engine_keys.KeyStoreError as exc:
        io.fail(str(exc))
        return 1
    io.say("Key removed.")
    return 0


def cmd_engines_test(args: argparse.Namespace, io: Io) -> int:
    from meetingnotes.engines import status as engine_status

    sent_to = engine_status.destination(io.deps.settings, args.name)[0]
    io.say(f"Sending a short test prompt (no meeting text) to {sent_to}...")
    result = engine_status.run_test(io.deps.settings, args.name)
    if not result.ok:
        io.fail(result.reason or "the test failed")
        return 1
    io.say(f"OK, answered in {result.elapsed_ms / 1000:.1f} s.")
    return 0


def cmd_engines_use(args: argparse.Namespace, io: Io) -> int:
    from meetingnotes.engines import status as engine_status

    settings = io.deps.settings
    status = engine_status.engine_status(settings, args.name)
    if not status.usable and not args.force:
        fix = f" Fix: {status.hint}." if status.hint else ""
        io.fail(f"the {args.name} engine is not ready: {status.reason}{fix} (--force chooses it anyway)")
        return 1
    old = settings.default_engine
    saved = dataclasses.replace(Settings.load(io.deps.data_dir), default_engine=args.name, setup_done=True)
    saved.save(io.deps.data_dir)
    settings.default_engine, settings.setup_done = args.name, True
    io.say(f"New meetings now use {status.display_name}; the text goes to {status.destination}.")
    stays_local = engine_status.is_local(settings, old) and not engine_status.is_local(settings, args.name)
    if old != args.name and not stays_local:
        conn = io.deps.connect()
        try:
            moved = store.move_meetings_to_engine(conn, old, args.name)
        finally:
            conn.close()
        io.say(f"{moved} earlier meetings that used the old default now use it too.")
    return 0


def cmd_logseq_set_token(args: argparse.Namespace, io: Io) -> int:
    # Never an argument: it would end up in the shell history and the process list.
    if io.stdin.isatty():
        token = getpass.getpass("Logseq API token (input hidden): ")
    else:
        token = io.stdin.readline()
    try:
        logseq_api.save_token(token)
    except (ValueError, logseq_api.LogseqError) as exc:
        io.fail(str(exc))
        return 1
    io.say(f"Token saved in {secrets.STORE}.")
    return 0


def cmd_logseq_clear_token(args: argparse.Namespace, io: Io) -> int:
    try:
        logseq_api.clear_token()
    except logseq_api.LogseqError as exc:
        io.fail(str(exc))
        return 1
    io.say("Token removed.")
    return 0


def cmd_logseq_set_graph(args: argparse.Namespace, io: Io) -> int:
    try:
        name = logseq_api.check_graph_name(args.name)
    except ValueError as exc:
        io.fail(str(exc))
        return 2
    saved = dataclasses.replace(Settings.load(io.deps.data_dir), logseq_db_graph=name)
    saved.save(io.deps.data_dir)
    io.deps.settings.logseq_db_graph = name
    io.say(f'Exports to Logseq now write only while the graph "{name}" is open.')
    return 0


def cmd_logseq_status(args: argparse.Namespace, io: Io) -> int:
    status = logseq_api.status(io.deps.settings)
    stored = _yes_no(status.token_stored).replace("cannot tell", "unknown")
    io.say(f"Token stored:  {stored}" + (f" ({status.token_problem})" if status.token_problem else ""))
    io.say(f"Address:       {status.address}")
    if status.address_problem:
        io.say(f"Server:        not asked: {status.address_problem}")
    else:
        answer = "answers" if status.answers else "does not answer"
        io.say(f"Server:        {answer}" + (f": {status.answer_problem}" if status.answer_problem else ""))
    if status.graph is not None:
        name = status.graph.name
        io.say(f"Open graph:    {logseq_api.shown(name) if name is not None else 'Logseq did not say'}")
        io.say(f"Database graph: {_yes_no(status.graph.is_db)}")
        if args.debug_shape:
            _say_shape(io, status.graph)
    if status.chosen_problem:
        io.say(f"Chosen graph:  {status.chosen_problem}")
    else:
        io.say(f"Chosen graph:  {status.chosen_graph or 'none; ' + logseq_api.SET_GRAPH_HINT}")
    if status.ready:
        io.say("Ready: exports go to the open graph.")
    return 0 if status.ready else 1


def cmd_speakers_download(args: argparse.Namespace, io: Io) -> int:
    from meetingnotes import diarize_nemotron, modelfiles

    folder = diarize_nemotron.models_folder(io.deps.data_dir)
    size = diarize_nemotron.download_size(io.deps.data_dir)
    if not size:
        io.say("The speaker model is already on this PC.")
        return 0
    io.say(f"Downloading the speaker model from Hugging Face ({size / 1_000_000:.0f} MB)...")
    try:
        modelfiles.fetch(diarize_nemotron.MODEL_FILES, folder)
    except modelfiles.DownloadError as exc:
        io.fail(diarize_nemotron.download_failed(str(exc)))
        return 1
    io.say("Speaker model downloaded; labelling now runs without the internet.")
    return 0


def cmd_speakers_label(args: argparse.Namespace, io: Io) -> int:
    _maintain(io.deps, recover=False)
    conn = io.deps.connect()
    try:
        try:
            job = jobqueue.add_speaker_labels(
                conn,
                args.id,
                with_summary=args.summary,
                max_minutes=io.deps.settings.speaker_labels_max_minutes,
                settings=io.deps.settings,
            )
        except KeyError:
            io.fail(f"no meeting {args.id}")
            return 1
        except ValueError as exc:
            io.fail(str(exc))
            return 1
        io.say(f"Speaker labels for meeting {args.id} queued.")
        if args.no_process:
            return 0
        return process_now(io, conn, args.id, job.id)
    finally:
        conn.close()


# code


def cmd_code_add(args: argparse.Namespace, io: Io) -> int:
    conn = io.deps.connect()
    try:
        try:
            repo = coderepos.add_repo(
                conn, args.path, args.space, args.name,
                keep_out=coderepos.app_folders(conn, io.deps.data_dir, io.deps.settings),
            )
        except coderepos.RepoError as exc:
            io.fail(str(exc))
            return 1
        io.say(f"Linked repo {repo.id} ({repo.name}) to the {repo.space} space.")
        if args.no_index:
            return 0
        return _index_and_report(io, conn, [repo.id])
    finally:
        conn.close()


def cmd_code_list(args: argparse.Namespace, io: Io) -> int:
    conn = io.deps.connect()
    try:
        repos = store.list_repos(conn)
    finally:
        conn.close()
    if not repos:
        io.say("No repo folders linked. Link one with `meetingnotes code add PATH --space work`.")
        return 0
    io.say(
        f"{'ID':>4}  {'Space':<8}  {'State':<8}  {'Files':>6}  {'Symbols':>7}  {'Indexed':<16}"
        "  Name and folder"
    )
    for r in repos:
        indexed = local_time(r.last_indexed_at) if r.last_indexed_at else "never"
        io.say(
            f"{r.id:>4}  {r.space:<8}  {r.index_state:<8}  {r.file_count:>6}  {r.symbol_count:>7}"
            f"  {indexed:<16}  {r.name}  {r.path}"
        )
        if r.index_error:
            io.say(f"      {r.index_error}")
    return 0


def cmd_code_remove(args: argparse.Namespace, io: Io) -> int:
    conn = io.deps.connect()
    try:
        removed = coderepos.remove_repo(conn, args.id)
    finally:
        conn.close()
    if not removed:
        io.fail(f"no repo {args.id}")
        return 1
    io.say(f"Unlinked repo {args.id} and deleted its index. The folder was not touched.")
    return 0


def cmd_code_index(args: argparse.Namespace, io: Io) -> int:
    conn = io.deps.connect()
    try:
        if args.id is None:
            ids = [r.id for r in store.list_repos(conn)]
            if not ids:
                io.say("No repo folders linked.")
                return 0
        else:
            try:
                store.get_repo(conn, args.id)
            except KeyError:
                io.fail(f"no repo {args.id}")
                return 1
            ids = [args.id]
        return _index_and_report(io, conn, ids)
    finally:
        conn.close()


def _index_and_report(io: Io, conn, repo_ids: list[int]) -> int:
    failed = 0
    for repo_id in repo_ids:
        try:
            result = coderepos.index_repo(
                conn, repo_id, keep_out=coderepos.app_folders(conn, io.deps.data_dir, io.deps.settings)
            )
        except coderepos.IndexBusy:
            io.fail(f"repo {repo_id} is being indexed by another run; try again when it is done")
            failed += 1
            continue
        except Exception:
            result = None  # the reason is on the repo
        repo = store.get_repo(conn, repo_id)
        if result is None or result.state != "ready":
            io.fail(f"repo {repo_id} not indexed: {repo.index_error or repo.index_state}")
            failed += 1
            continue
        cut = " Not every file fits: the index is cut." if result.truncated else ""
        io.say(
            f"Indexed repo {repo_id}: {repo.file_count} files, {repo.symbol_count} symbols,"
            f" {result.changed} new or changed, {result.removed} removed, {result.skipped} skipped"
            f" ({result.seconds:.1f} s).{cut}"
        )
    return 1 if failed else 0


def cmd_code_matches(args: argparse.Namespace, io: Io) -> int:
    conn = io.deps.connect()
    try:
        try:
            store.get_meeting(conn, args.id)
        except KeyError:
            io.fail(f"no meeting {args.id}")
            return 1
        if args.refresh:
            coderepos.refresh_matches(conn, args.id)
        run = store.get_code_match_run(conn, args.id)
        matches = store.get_code_matches(conn, args.id) if run else []
        stale = run is not None and store.code_matches_stale(conn, args.id, run)
        repo_count = store.count_repos(conn)
    finally:
        conn.close()
    if not repo_count:
        io.say("No repo folder is linked.")
        return 0
    if run is None:
        io.say(f"No matches made yet. Run `meetingnotes code matches {args.id} --refresh`.")
        return 0
    topics = len({m.topic_index for m in matches})
    io.say(f"{topics} of {run.topic_count} topics have a match ({local_time(run.computed_at)}).")
    if stale:
        io.say(f"The summary or the index changed since; `meetingnotes code matches {args.id} --refresh`.")
    shown = None
    for m in matches:
        if m.topic_index != shown:
            shown = m.topic_index
            io.say(f"\nTopic {m.topic_index + 1} ({m.topic_kind})" + (f": {m.topic}" if args.topics else ""))
        symbol = f"  {m.symbol_kind} {m.symbol}" if m.symbol else ""
        io.say(f"  {m.score:.2f}  {m.repo_name}: {m.path}:{m.line}{symbol}")
    return 0


def cmd_serve(args: argparse.Namespace, io: Io) -> int:
    from meetingnotes.api import TAURI_ORIGINS, check_dev_origin, serve

    try:
        origins = [*TAURI_ORIGINS, *(check_dev_origin(o) for o in args.dev_origin)]
        serve(
            io.deps,
            port=args.port,
            out=io.out,
            allowed_origins=origins,
            stdin=io.stdin,
            exit_on_stdin_eof=args.exit_on_stdin_eof,
            recovery=args.recovery,
        )
    except (ValueError, OSError) as exc:
        io.fail(str(exc))
        return 1
    return 0


def cmd_backup(args: argparse.Namespace, io: Io) -> int:
    if args.list:
        return _list_auto_backups(io)
    if args.verify is not None:
        return _verify_backup(io, args.verify)
    deps = io.deps
    text = str(args.folder) if args.folder is not None else deps.settings.backup_dir
    try:
        target = backup.check_folder(
            text, deps.data_dir, deps.settings, backup.stored_space_folders(deps.data_dir, deps.settings)
        )
        plan = backup.make_plan(deps.data_dir)
        run = backup.BackupRun(plan, deps.data_dir, target)
    except backup.BackupRefused as exc:
        io.fail(str(exc))
        return 1
    io.say(f"Backing up {plan.file_count} files ({backup.human_size(plan.total_bytes)}) to {target}")
    shown = -1

    def show(progress: backup.Progress) -> None:
        nonlocal shown
        tenth = progress.bytes_done * 10 // max(progress.bytes_total, 1)
        if tenth != shown:
            shown = tenth
            io.say(f"  {min(tenth, 10) * 10}%")

    try:
        result = run.run(on_progress=show)
    except backup.BackupError as exc:
        io.fail(str(exc))
        return 1
    io.say(f"Backup written: {result.folder}")
    io.say(f"{result.files} files, {backup.human_size(result.bytes)}.")
    if result.skipped_recording:
        io.say(f"The audio of {result.skipped_recording} meeting(s) still being recorded was left out.")
    if result.gone:
        io.say(f"{result.gone} audio file(s) were deleted by the retention setting while the backup ran.")
    return 0


def _list_auto_backups(io: Io) -> int:
    folder = safety.auto_folder(io.deps.data_dir)
    found = safety.list_auto_backups(io.deps.data_dir)
    before_deletes = safety.list_auto_backups(io.deps.data_dir, safety.RETENTION_PREFIX)
    daily = safety.list_auto_backups(io.deps.data_dir, safety.DAILY_PREFIX)
    before_test = safety.list_auto_backups(io.deps.data_dir, safety.TRIAL_PREFIX)
    if not found and not before_deletes and not daily and not before_test:
        io.say(
            f"No automatic database copies yet. They are made in {folder} once a day and before an upgrade."
        )
        return 0
    io.say(f"Folder: {folder}")
    if found:
        io.say(f"Database copies made before upgrades, newest first; the newest {safety.AUTO_KEEP} are kept.")
        _say_copies(io, found)
    else:
        io.say("No database copies made before an upgrade yet.")
    if before_deletes:
        io.say(
            "Database copies made before the rules for old meetings deleted meetings, newest first;"
            f" the newest {safety.RETENTION_KEEP} are kept."
        )
        _say_copies(io, before_deletes)
    if daily:
        io.say(f"Database copies made once a day, newest first; the newest {safety.DAILY_KEEP} are kept.")
        _say_copies(io, daily)
    if before_test:
        io.say(
            "The database copy from before the first test version; it is kept until"
            f" {trial_copy.KEEP_DAYS} days after you go back to a normal version."
        )
        _say_copies(io, before_test)
    return 0


def _say_copies(io: Io, copies: list[safety.AutoBackup]) -> None:
    for item in copies:
        when = item.created_at.astimezone().strftime("%Y-%m-%d %H:%M")
        io.say(f"  {when}  version {item.version:<3}  {backup.human_size(item.size):>9}  {item.path.name}")


def _verify_backup(io: Io, folder: Path) -> int:
    if not folder.is_dir():
        io.fail("that backup folder does not exist")
        return 1
    report = backup.verify_backup(folder)
    if report.ok:
        io.say(
            f"The backup is whole: {report.files_checked} files match backup.json"
            f" (made {report.created_at}, database version {report.schema_version})."
        )
        return 0
    for problem in report.problems:
        io.say(f"  {problem}")
    io.fail(f"the backup does not match backup.json ({len(report.problems)} problems)")
    return 1


def cmd_retention(args: argparse.Namespace, io: Io) -> int:
    settings = io.deps.settings
    archive_days, delete_days = settings.archive_after_days, settings.delete_after_days
    if archive_days is None and delete_days is None:
        io.say("Both rules are off: no meetings are archived or deleted. Turn them on in Settings.")
        return 0
    if args.allow_many and not args.run:
        io.fail("--allow-many goes with --run")
        return 2
    conn = io.deps.connect()
    try:
        if args.preview:
            todo = retention.plan(conn, archive_days, delete_days, datetime.now(UTC))
            if archive_days is None:
                io.say("Archive: off.")
            else:
                count = len(todo.archive_ids)
                io.say(f"Archive after {archive_days} days: {count} meeting(s) would be archived.")
            if delete_days is None:
                io.say("Delete: off.")
            else:
                count = len(todo.delete_ids)
                io.say(f"Delete after {delete_days} days: {count} meeting(s) would be deleted.")
            io.say("Kept meetings, and meetings recording or being processed, are left alone.")
            return 0
        try:
            allow = sys.maxsize if args.allow_many else None
            result = retention.run(io.deps, conn, settings, allow_deletes=allow)
        except retention.AlreadyRunning:
            io.say("The rules for old meetings are running already. Nothing was done.")
            return 0
    finally:
        conn.close()
    assert result is not None
    if result.outcome == "skipped_recording":
        io.fail(
            f"a recording is running, so nothing more was done ({result.archived} archived,"
            f" {result.deleted} deleted). Run it again when the recording has stopped."
        )
        return 1
    if result.outcome == "copy_failed":
        io.fail(
            f"nothing was changed: before deleting, a copy of the database is made, and it could not be"
            f" made because {result.reason}."
        )
        return 1
    if result.outcome == "skipped_clock":
        io.fail(
            "nothing was changed: the PC's clock looks wrong (earlier than the last run, or more than"
            f" {retention.CLOCK_JUMP_LIMIT.days} days after the newest meeting). Check the date and time."
        )
        return 1
    if result.outcome == "skipped_too_many":
        io.fail(
            f"nothing was deleted ({result.archived} archived): the delete rule would delete"
            f" {result.would_delete} of {result.meeting_count} meetings. If that is right, run"
            " `meetingnotes retention --run --allow-many`."
        )
        return 1
    io.say(f"{result.archived} meeting(s) archived, {result.deleted} deleted.")
    return 0


def cmd_openapi(args: argparse.Namespace, out: IO[str]) -> int:
    from meetingnotes.api import openapi_json

    text = openapi_json()
    if args.out is None:
        out.write(text)
        out.flush()
        return 0
    try:
        # Bytes, so the file has LF line ends on Windows too.
        args.out.write_bytes(text.encode("utf-8"))
    except OSError as exc:
        sys.stderr.write(f"Error: could not write the schema: {type(exc).__name__}\n")
        return 1
    return 0


# formatting


def local_time(iso_text: str) -> str:
    return datetime.fromisoformat(iso_text).astimezone().strftime("%Y-%m-%d %H:%M")


if __name__ == "__main__":
    sys.exit(main())

"""The phone's own recorder in the shape of the service's: Swift, Kotlin and Rust record, also when nothing
here can run. What they wrote becomes the microphone track of a meeting."""

import json
import logging
import os
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from meetingnotes import jobqueue, store
from meetingnotes.app import Deps
from meetingnotes.core import titles
from meetingnotes.pipeline import TRACK_FILES, iso
from meetingnotes.recorder.core import (
    RecorderLevels,
    RecorderStateError,
    RecorderStatus,
    RecordingResult,
    SourceLevel,
)

log = logging.getLogger(__name__)

# Beside the audio of a meeting: which of the phone's recordings is on its way there.
MARK = "phone.json"
SILENT = SourceLevel(0.0, False)


class PhoneRecorder:
    def __init__(self, native: Any, audio_dir: Path) -> None:
        self._native, self._dir = native, audio_dir
        self._result: RecordingResult | None = None
        self._id = ""

    def start(self) -> None:
        self._dir.mkdir(parents=True, exist_ok=True)
        self._id = self._native.recorder_start()
        try:
            (self._dir / MARK).write_text(json.dumps({"id": self._id}), encoding="utf-8")
        except OSError:
            self._native.recorder_stop()
            raise

    def pause(self) -> None:
        raise RecorderStateError("a recording on a phone can't be paused")

    def resume(self) -> None:
        """After a call or an alarm that took the microphone."""
        self._native.recorder_resume()

    def stop(self) -> RecordingResult:
        if self._result is None:
            meta = json.loads(self._native.recorder_stop())
            self._result = take_over(self._native, self._dir, meta)
            self._native.recorder_forget(self._id)
        return self._result

    def ended_by_itself(self) -> bool:
        """The disk was full, the time was up or Stop was pressed in the notification."""
        return self._result is None and self._now()["id"] != self._id

    def status(self) -> RecorderStatus:
        if self._result is not None:
            return RecorderStatus("stopped", self._result.duration_ms, False, False)
        now = self._now()
        state = now["state"] if now["state"] in ("recording", "paused") else "stopped"
        hears = state == "recording" and not now["mic_silent"]
        return RecorderStatus(state, now["duration_ms"], hears, False)

    def levels(self) -> RecorderLevels | None:
        now = self._now()
        return RecorderLevels(SourceLevel(now["level"], not now["mic_silent"]), SILENT)

    def sleeps(self) -> tuple[()]:
        return ()

    def call_quiet_s(self) -> float | None:
        return None

    def _now(self) -> dict[str, Any]:
        return json.loads(self._native.recorder_status())


def take_over(native: Any, audio_dir: Path, meta: dict[str, Any]) -> RecordingResult:
    """Moves the sound to its meeting. It is on the same disk, so nothing is copied or half done."""
    source = Path(native.recordings_dir()) / f"{meta['id']}.wav"
    audio_dir.mkdir(parents=True, exist_ok=True)
    target = audio_dir / TRACK_FILES["mic"]
    os.replace(source, target)
    (audio_dir / MARK).unlink(missing_ok=True)
    return RecordingResult(target, audio_dir / TRACK_FILES["system"], round(meta["samples"] / 16))


def move_home(deps: Deps, conn: sqlite3.Connection) -> None:
    """An update can give the app another folder, and the meetings have the whole path."""
    with store.transaction(conn):
        found = conn.execute("SELECT id, audio_dir FROM meetings WHERE audio_dir <> ''").fetchall()
        for meeting_id, folder in found:
            home = str(deps.audio_dir_for(meeting_id))
            if folder != home:
                conn.execute("UPDATE meetings SET audio_dir = ? WHERE id = ?", (home, meeting_id))


def take_over_cut_off(native: Any, deps: Deps, conn: sqlite3.Connection) -> int:
    """At the start, before the service looks for recordings that were cut off. Gives how many recordings
    became meetings: those of the first test versions, and any whose meeting was never written down."""
    left = {meta["id"]: meta for meta in json.loads(native.recorder_list())}
    for meeting in store.meetings_recording(conn):
        folder = deps.audio_dir_for(meeting.id)
        if not (folder / MARK).is_file():
            continue
        try:
            meta = left.pop(json.loads((folder / MARK).read_text(encoding="utf-8"))["id"], None)
            if meta is not None:
                take_over(native, folder, meta)
                native.recorder_forget(meta["id"])
        except (OSError, ValueError, KeyError) as exc:
            log.warning("meeting %d: its recording was not found: %s", meeting.id, type(exc).__name__)
    added = 0
    for meta in sorted(left.values(), key=lambda meta: meta["started_at"]):
        try:
            _as_meeting(native, deps, conn, meta)
            added += 1
        except (OSError, sqlite3.Error) as exc:
            log.warning("a recording did not become a meeting: %s", type(exc).__name__)
    return added


def _as_meeting(native: Any, deps: Deps, conn: sqlite3.Connection, meta: dict[str, Any]) -> None:
    settings = deps.settings
    started = datetime.fromtimestamp(meta["started_at"] / 1000, UTC)
    length_ms = round(meta["samples"] / 16)
    taken: RecordingResult | None = None
    try:
        with store.transaction(conn):
            meeting = store.create_meeting(
                conn,
                title=titles.default_title(started.astimezone()),
                space=store.space_or_first(conn, settings.default_space),
                engine=settings.default_engine,
                label_speakers=settings.label_speakers_default,
                started_at=iso(started),
            )
            folder = deps.audio_dir_for(meeting.id)
            store.update_meeting(
                conn,
                meeting.id,
                audio_dir=str(folder),
                ended_at=iso(started + timedelta(milliseconds=length_ms)),
                duration_ms=length_ms,
                status="queued",
            )
            destination = jobqueue.fixed_destination(conn, meeting.id, None, settings)
            store.enqueue_job(conn, meeting.id, destination=destination)
            taken = take_over(native, folder, meta)
    except BaseException:
        if taken is not None:
            # There is no meeting after all, and another one can get its number.
            os.replace(taken.mic_path, Path(native.recordings_dir()) / f"{meta['id']}.wav")
        raise
    native.recorder_forget(meta["id"])

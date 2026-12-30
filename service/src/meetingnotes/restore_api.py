"""The restore routes, shared by the service and by the recovery service that runs in its place when the
database cannot be opened."""
import logging
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any

from fastapi import FastAPI, HTTPException, Query
from pydantic import ValidationError

from meetingnotes import api_models as m
from meetingnotes import restore
from meetingnotes.app import Deps
from meetingnotes.engines.status import destination, went_to
from meetingnotes.paths import plain

log = logging.getLogger(__name__)

Reason = restore.Reason
BUSY = "A restore is running. Wait until it is done."
FOLDER_MISSING = "The backup folder does not exist. Connect its drive or choose another folder."
# A restore stops between two chunks of a file; what it copied is then removed.
STOP_TIMEOUT_S = 10.0
_PROBLEM = {"model": m.Problem}


class Restores:
    """At most one restore: it runs in a thread, and then waits for the service to start again."""

    def __init__(
        self, deps: Deps, *, reason: Reason | None = None, recording: Callable[[], bool] = lambda: False
    ) -> None:
        self._deps = deps
        self.reason = reason
        self._recording = recording
        self._lock = threading.Lock()
        self._run: restore.RestoreRun | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    @property
    def active(self) -> bool:
        return self._run is not None or restore.is_ready(self._deps.data_dir)

    def status(self, folder: str = "") -> m.RestoreStatus:
        data_dir = self._deps.data_dir
        looked_in = folder.strip() or self._deps.settings.backup_dir
        running = self._running()
        problem, items = None, []
        # Polled while a restore runs; the folder is not looked at then.
        if running is None:
            path = Path(looked_in) if looked_in else None
            if path is not None and not path.is_dir():
                problem = FOLDER_MISSING
                path = None
            items = restore.list_items(data_dir, path)
        last, failure = restore.read_records(data_dir)
        return m.RestoreStatus(
            reason=self.reason,
            folder=looked_in,
            folder_problem=problem,
            items=[_item(i) for i in items],
            running=running,
            last=self._last(last, items),
            last_failure=_record(m.RestoreFailure, failure),
        )

    def _running(self) -> m.RestoreRunning | None:
        run = self._run
        if run is not None:
            p = run.progress
            done = min(1.0, p.bytes_done / p.bytes_total) if p.bytes_total else 1.0
            return m.RestoreRunning(
                phase=p.phase, bytes_done=p.bytes_done, bytes_total=p.bytes_total, progress=done
            )
        if restore.is_ready(self._deps.data_dir):
            return m.RestoreRunning(phase="ready", bytes_done=0, bytes_total=0, progress=1.0)
        return None

    def _last(self, record: dict[str, Any] | None, items: list[restore.Item]) -> m.LastRestore | None:
        last = _record(m.LastRestore, record)
        if last is not None and last.undo_id not in {i.id for i in items if i.problem is None}:
            last.undo_id = None  # used already, or deleted after its time
        if last is not None and last.now_sent_to is not None:
            settings = self._deps.settings
            where, host = destination(settings, settings.default_engine)
            # Another service was chosen since then.
            last.now_sent_to = where if host and went_to(last.now_sent_to, host) else None
        return last

    def start(self, item_id: str, folder: str) -> None:
        with self._lock:
            self._check_can_start()
            path = Path(folder or self._deps.settings.backup_dir or ".")
            looked_in = path if path.is_absolute() and path.is_dir() else None
            items = restore.list_items(self._deps.data_dir, looked_in)
            item = next((i for i in items if i.id == item_id), None)
            if item is None:
                raise HTTPException(404, "That backup is not there any more.")
            try:
                run = restore.RestoreRun(item, self._deps.data_dir)
            except restore.RestoreRefused as exc:
                raise HTTPException(409, str(exc)) from None
            self._stop.clear()
            self._run = run
            self._thread = threading.Thread(target=self._work, args=(run,), name="restore", daemon=True)
            self._thread.start()
        log.info("restore started: %s, %d bytes", item.kind, item.size)

    def start_empty(self) -> None:
        with self._lock:
            if self.reason is None:
                raise HTTPException(409, "The database can be opened, so there is no need to start again.")
            self._check_can_start()
            try:
                restore.prepare_empty(self._deps.data_dir)
            except restore.RestoreRefused as exc:
                raise HTTPException(409, str(exc)) from None

    def _check_can_start(self) -> None:
        if self.active:
            raise HTTPException(409, BUSY)
        if self._recording():
            raise HTTPException(409, "A meeting is being recorded. Stop the recording first.")

    def _work(self, run: restore.RestoreRun) -> None:
        try:
            run.run(self._stop)
        except restore.RestoreError:
            pass  # remembered in last-restore.json
        finally:
            self._run = None

    def cancel(self) -> None:
        with self._lock:
            self._stop.set()
            if self._thread is not None:
                self._thread.join(STOP_TIMEOUT_S)
            restore.cancel(self._deps.data_dir)

    def close(self) -> None:
        """At shutdown: a restore that still copies stops; one that is ready stays, for the next start."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(STOP_TIMEOUT_S)


def _item(item: restore.Item) -> m.RestoreItem:
    return m.RestoreItem(
        id=item.id,
        kind=item.kind,
        created_at=restore.utc_text(item.created_at),
        bytes=item.size,
        contents=item.contents,
        problem=item.problem,
        expires_at=restore.utc_text(item.expires_at) if item.expires_at else None,
        path=plain(item.path),
    )


def _record(model: Any, value: dict[str, Any] | None) -> Any:
    try:
        return model.model_validate(value) if value else None
    except ValidationError:
        return None


def add_routes(app: FastAPI, restores: Restores) -> None:
    @app.get("/restore", operation_id="getRestore", tags=["backup"])
    def get_restore(folder: Annotated[m.BackupFolder, Query()] = "") -> m.RestoreStatus:
        """What can be restored: the full backups in folder (the chosen backup folder when it is left out;
        a backup's own folder works too), the app's own copies of the database, and the data from before
        earlier restores. Also a running restore: poll about twice a second while one runs."""
        return restores.status(folder)

    @app.post("/restore", operation_id="startRestore", tags=["backup"], status_code=202, responses={
        404: _PROBLEM, 409: _PROBLEM,
    })
    def start_restore(body: m.StartRestore) -> m.RestoreStatus:
        """Check a backup and copy it next to the current data, which is not touched yet. When running
        says ready, start the service again: it then sets the current data aside and puts the restored
        data in place. 409 with a sentence when it cannot start: a recording, a backup or another restore
        runs, or there is not enough free space."""
        restores.start(body.id, body.folder)
        return restores.status(body.folder)

    @app.delete("/restore", operation_id="cancelRestore", tags=["backup"])
    def cancel_restore() -> m.RestoreStatus:
        """Stop a restore, also one that is ready. The current data stays as it is."""
        restores.cancel()
        return restores.status()

    @app.post("/restore/empty", operation_id="startEmpty", tags=["backup"], status_code=202, responses={
        409: _PROBLEM,
    })
    def start_empty() -> m.RestoreStatus:
        """Only when the database could not be opened: start without meetings after the next start of the
        service. The damaged data is set aside and the settings stay."""
        restores.start_empty()
        return restores.status()

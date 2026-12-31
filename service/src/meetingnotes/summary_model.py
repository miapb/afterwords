"""Downloads the summary model that AfterWords runs itself, when the person asks for it, and removes it.

One file of 10 GB: the download can be stopped and goes on where it was, also after a lost connection or a
restart of the app.
"""
import contextlib
import hashlib
import logging
import os
import shutil
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import httpx

from meetingnotes import modelfiles
from meetingnotes.engines import local
from meetingnotes.locks import FileLock
from meetingnotes.modelfiles import DownloadError, Interrupted, ModelFile

log = logging.getLogger(__name__)

GB = 10**9
MIN_MEMORY_GB = 24
# A PC says less than it has: a part is kept for the graphics chip and the firmware.
MEMORY_KEPT_BACK_GIB = 2
# Left free beside the model, for recordings and for Windows itself.
SPARE_BYTES = 2 * GB
# Another program can fill the disk meanwhile: below this the download stops.
LOWEST_FREE_BYTES = GB
LOOK_AT_DISK_EVERY = 1024  # chunks, 64 MB
# After a lost connection. It gives up after the last one, unless something came in between.
RETRY_S = (2, 5, 15, 30, 60, 120, 300, 300, 300, 300, 300, 300)
SPEECH_POLL_S = 1.0
STOP_TIMEOUT_S = 10.0
PART_SUFFIX = ".part"

Phase = Literal["waiting_for_speech_model", "downloading", "waiting_for_connection", "checking"]

NOT_SAVED = "The model could not be saved on this PC."
DAMAGED = "The file was damaged on the way. Try again."


class CannotDownload(Exception):
    """Why it cannot start here, in words for the person."""


class InUse(Exception):
    """The model is writing."""


@dataclass(frozen=True)
class SummaryModelState:
    present: bool
    size_bytes: int
    # What is here of a download that has not ended.
    done_bytes: int
    phase: Phase | None
    # On the disk it is or will be on; None when the disk does not say.
    free_bytes: int | None
    # Why it can't be downloaded on this PC now, in words for the person.
    problem: str | None
    # Why the last download failed.
    error: str | None


@dataclass
class _Run:
    """One download, from a start to its end or a stop."""

    stop: threading.Event = field(default_factory=threading.Event)
    thread: threading.Thread | None = None
    phase: Phase | None = "downloading"
    error: str | None = None


def memory_bytes() -> int | None:
    """The memory this PC has, None when it does not say."""
    try:
        if sys.platform != "win32":
            return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
        import ctypes

        class Status(ctypes.Structure):
            _fields_ = [
                ("length", ctypes.c_uint32),
                ("load", ctypes.c_uint32),
                *((name, ctypes.c_uint64) for name in ("total", "free", "a", "b", "c", "d", "e")),
            ]

        status = Status(length=ctypes.sizeof(Status))
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return None
        return status.total
    except (OSError, ValueError):
        return None


def too_little_memory(memory: int | None) -> str | None:
    """Why the model can't run on a PC with this much memory, in words for the person."""
    if memory is None or memory >= (MIN_MEMORY_GB - MEMORY_KEPT_BACK_GIB) * 2**30:
        return None
    return f"The model needs a PC with {MIN_MEMORY_GB} GB of memory. This one has {round(memory / 2**30)} GB."


class SummaryModel:
    def __init__(
        self,
        data_dir: Path,
        *,
        fetch_speech_model: Callable[[bool], bool] = lambda first: False,
        item: ModelFile = local.MODEL_FILE,
        memory: Callable[[], int | None] = memory_bytes,
        free: Callable[[Path], int] = lambda folder: shutil.disk_usage(folder).free,
        transport: httpx.BaseTransport | None = None,
        retry_s: tuple[float, ...] = RETRY_S,
    ) -> None:
        """fetch_speech_model says True while that download goes on. Its first call, with True, starts it when
        it is needed."""
        self._data_dir = data_dir
        self._folder = local.models_folder(data_dir)
        self._item = item
        self._file = self._folder / item.names[0]
        self._part = self._folder / f"{item.names[0]}{PART_SUFFIX}"
        self._wanted = self._folder / local.WANTED
        self._fetch_speech_model = fetch_speech_model
        self._memory = memory
        self._free = free
        self._transport = transport
        self._retry_s = retry_s
        self._guard = threading.Lock()
        self._latest: _Run | None = None
        # Why it did not go on at the start of the app.
        self._not_gone_on: str | None = None
        self._closed = False

    def state(self) -> SummaryModelState:
        present = self._is_present()
        run = self._latest
        if run and run.stop.is_set():
            phase = error = None
        else:
            phase, error = (run.phase, run.error) if run else (None, self._not_gone_on)
        return SummaryModelState(
            present=present,
            size_bytes=self._item.size,
            done_bytes=0 if present else self._done(),
            phase=phase,
            free_bytes=self._free_bytes(),
            problem=None if present or phase else self._problem(),
            error=None if present else error,
        )

    def start(self) -> None:
        """Does nothing when the model is here or on its way. Raises CannotDownload."""
        with self._guard:
            latest = self._latest
            going_on = latest is not None and latest.phase is not None and not latest.stop.is_set()
            if self._closed or going_on or self._is_present():
                return
            if problem := self._problem():
                raise CannotDownload(problem)
            try:
                self._folder.mkdir(parents=True, exist_ok=True)
                self._wanted.write_bytes(b"")
            except OSError as exc:
                log.warning("the summary model download did not start: %s", type(exc).__name__)
                raise CannotDownload(NOT_SAVED) from None
            run = _Run()
            run.thread = threading.Thread(
                target=self._run,
                args=(run, latest.thread if latest else None),
                name="summary-model-download",
                daemon=True,
            )
            self._latest = run
            run.thread.start()

    def go_on(self) -> None:
        """At the start of the app: a download that the person asked for and that had not ended."""
        if self._is_present():
            self._no_longer_wanted()
        elif self._wanted.exists():
            try:
                self.start()
            except CannotDownload as exc:
                self._not_gone_on = str(exc)
                self._held_up()

    def stop(self) -> None:
        """What is here stays, and the next start goes on from there."""
        with self._guard:
            self._tell_to_stop()
            self._no_longer_wanted()

    def close(self) -> None:
        """The app is being closed; the download goes on at its next start. Waits for nothing: a thread that
        is held up by the connection can end with the process at any point."""
        self._closed = True
        self._tell_to_stop()

    def remove(self) -> None:
        """Deletes the model and what is here of a download. Raises InUse, or OSError."""
        with self._guard:
            self._tell_to_stop()
            if self._latest is not None:
                self._latest.thread.join(STOP_TIMEOUT_S)
            self._no_longer_wanted()
            lock = FileLock(self._data_dir / local.LOCK_NAME)
            if not lock.acquire():
                raise InUse(local.BUSY)
            try:
                self._part.unlink(missing_ok=True)
                self._file.unlink(missing_ok=True)
            finally:
                lock.release()
            self._not_gone_on = None
        log.info("summary model removed")

    def _tell_to_stop(self) -> None:
        latest = self._latest
        if latest is not None:
            latest.stop.set()

    def _no_longer_wanted(self) -> None:
        with contextlib.suppress(OSError):
            self._wanted.unlink(missing_ok=True)

    def _held_up(self) -> None:
        if not self._wanted.exists():
            return
        try:
            self._wanted.write_bytes(local.HELD_UP)
        except OSError:
            # An empty mark, as a full disk can leave it, would let the meetings wait for ever.
            self._no_longer_wanted()

    def _is_present(self) -> bool:
        return not modelfiles.missing(self._folder, [self._item])

    def _done(self) -> int:
        try:
            return self._part.stat().st_size
        except OSError:
            return 0

    def _free_bytes(self) -> int | None:
        try:
            existing = next(p for p in (self._folder, *self._folder.parents) if p.exists())
            return self._free(existing)
        except OSError:
            return None

    def _problem(self) -> str | None:
        if local.program_path() is None:
            return local.NO_PROGRAM
        if problem := too_little_memory(self._memory()):
            return problem
        needed = self._item.size - self._done() + SPARE_BYTES
        free = self._free_bytes()
        if free is None:
            return NOT_SAVED
        if free < needed:
            # Up for what is needed and down for what is free, so that the two never look the same.
            return (
                f"Not enough free disk space: the download needs {-(-needed // GB)} GB, and {free // GB} GB"
                " is free."
            )
        return None

    def _run(self, run: _Run, earlier: threading.Thread | None) -> None:
        try:
            if earlier is not None:
                # It was told to stop, but can be held up by the connection. Two must not write to one file.
                earlier.join()
            # That one can just have finished.
            if not self._is_present():
                self._download(run)
        except DownloadError as exc:
            log.warning("summary model download failed: %s", exc)
            run.error = f"The download failed: {exc}."
        except OSError as exc:
            log.warning("summary model download failed: %s", type(exc).__name__)
            run.error = NOT_SAVED
        except Exception as exc:
            log.error("summary model download failed: %s", type(exc).__name__)
            run.error = "The download failed."
        finally:
            if run.error and not run.stop.is_set():
                self._held_up()
            run.phase = None

    def _download(self, run: _Run) -> None:
        first = True
        while not run.stop.is_set() and self._fetch_speech_model(first):
            first = False
            run.phase = "waiting_for_speech_model"
            run.stop.wait(SPEECH_POLL_S)
        if run.stop.is_set():
            return
        tries = 0
        while True:
            run.phase = "downloading"
            before = self._done()
            try:
                modelfiles.fetch_on(self._item, self._part, self._must_stop(run), transport=self._transport)
                break
            except Interrupted as exc:
                tries = 0 if self._done() > before else tries + 1
                if tries >= len(self._retry_s):
                    raise
                log.info("summary model download interrupted: %s", exc)
                run.phase = "waiting_for_connection"
                if run.stop.wait(self._retry_s[tries]):
                    return
        if run.stop.is_set():
            return
        run.phase = "checking"
        matches = self._matches(run)
        if matches is None:
            return
        if not matches:
            self._part.unlink(missing_ok=True)
            log.warning("the downloaded summary model did not match its checksum")
            run.error = DAMAGED
            self._no_longer_wanted()
            return
        os.replace(self._part, self._file)
        self._no_longer_wanted()
        log.info("summary model downloaded")

    def _must_stop(self, run: _Run) -> Callable[[], bool]:
        chunks = 0

        def look() -> bool:
            nonlocal chunks
            chunks += 1
            if chunks % LOOK_AT_DISK_EVERY == 0 and self._free(self._folder) < LOWEST_FREE_BYTES:
                raise DownloadError("the disk is nearly full")
            return run.stop.is_set()

        return look

    def _matches(self, run: _Run) -> bool | None:
        """Whether it is the exact file; None when stopped."""
        digest = hashlib.sha256()
        size = 0
        with self._part.open("rb") as file:
            while chunk := file.read(1 << 22):
                if run.stop.is_set():
                    return None
                digest.update(chunk)
                size += len(chunk)
        return size == self._item.size and digest.hexdigest() == self._item.sha256

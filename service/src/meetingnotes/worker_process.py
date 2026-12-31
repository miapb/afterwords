"""Runs the job worker as a child process of the API, so lowering its priority leaves the recorder alone."""
import logging
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterable
from pathlib import Path

from meetingnotes.config import ENV_DATA_DIR, ENV_PLAIN_CPU

log = logging.getLogger(__name__)

RESTART_FIRST_S = 1.0
RESTART_MAX_S = 60.0
# A child that ran this long before dying is restarted quickly again.
STABLE_S = 300.0
STOP_TIMEOUT_S = 10.0
# The worker asks for a new process, so that all the memory of the speech model is free. No other exit has it.
EXIT_GOES_ON = 75
# How a process ends on an instruction that the processor refuses: on Windows, and elsewhere.
ILLEGAL_INSTRUCTION = (0xC000001D, -signal.SIGILL)


def child_command(*args: str) -> list[str]:
    # The installed app starts the service with -I -B; a child must not see PYTHONPATH or user site
    # either, nor write bytecode into the install folder.
    flags = (["-I"] if sys.flags.isolated else []) + (["-B"] if sys.flags.dont_write_bytecode else [])
    return [sys.executable, *flags, "-m", "meetingnotes.cli", *args]


def worker_command() -> list[str]:
    return child_command("worker", "--supervised")


def child_environment(data_dir: Path, drop: Iterable[str] = ()) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in set(drop)}
    env[ENV_DATA_DIR] = str(data_dir)
    return env


def spawn_options() -> dict:
    # Its own process group: Ctrl+C in the console reaches only the API, which then stops the child.
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


class WorkerProcess:
    """Starts `meetingnotes worker --supervised`, restarts it when it dies, and stops it on request.

    The child stops when its stdin closes, which also happens when this process dies.
    """

    def __init__(
        self,
        data_dir: Path,
        *,
        drop_env: Iterable[str] = (),
        popen: Callable[..., subprocess.Popen] = subprocess.Popen,
        restart_first_s: float = RESTART_FIRST_S,
        stop_timeout_s: float = STOP_TIMEOUT_S,
    ) -> None:
        self.data_dir = data_dir
        self._drop_env = tuple(drop_env)
        self._popen = popen
        self._restart_first_s = restart_first_s
        self._stop_timeout_s = stop_timeout_s
        self._stopping = threading.Event()
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._started = 0.0
        self._plain_cpu = False
        self._monitor: threading.Thread | None = None

    def start(self) -> None:
        self._spawn()
        self._monitor = threading.Thread(target=self._watch, name="worker-monitor", daemon=True)
        self._monitor.start()

    def is_alive(self) -> bool:
        proc = self._proc
        return proc is not None and proc.poll() is None

    def stop(self) -> None:
        self._stopping.set()
        with self._lock:
            proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                proc.stdin.close()
                proc.wait(timeout=self._stop_timeout_s)
            except (OSError, subprocess.TimeoutExpired):
                log.warning("worker %d did not stop in time; killing it", proc.pid)
                proc.kill()
                proc.wait()
        if self._monitor is not None:
            self._monitor.join(timeout=self._stop_timeout_s)

    def _spawn(self) -> None:
        with self._lock:
            if self._stopping.is_set():
                return
            env = child_environment(self.data_dir, self._drop_env)
            if self._plain_cpu:
                env[ENV_PLAIN_CPU] = "1"
            self._proc = self._popen(
                worker_command(),
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                **spawn_options(),
            )
            self._started = time.monotonic()
            log.info("worker process %d started", self._proc.pid)

    def _watch(self) -> None:
        # It never gives up: without a worker, every later recording would wait until the app is started
        # again. A job that ends the worker each time is given up by the job queue.
        backoff = self._restart_first_s
        while not self._stopping.is_set():
            proc = self._proc
            code = proc.wait()
            if self._stopping.is_set():
                return
            # Some cloud PCs report newer instructions than they allow. The next worker does without them.
            self._plain_cpu = self._plain_cpu or code in ILLEGAL_INSTRUCTION
            if time.monotonic() - self._started >= STABLE_S:
                backoff = self._restart_first_s
            started = False
            if code == EXIT_GOES_ON:
                log.info("worker process gave its memory back; a new one goes on")
                started = self._spawned()
            else:
                log.warning("worker process exited with %s; restart in %.0f s", code, backoff)
            while not started:
                if self._stopping.wait(backoff):
                    return
                backoff = min(backoff * 2, RESTART_MAX_S)
                started = self._spawned()

    def _spawned(self) -> bool:
        try:
            self._spawn()
        except OSError as exc:
            log.error("worker process could not start: %s", type(exc).__name__)
            return False
        return True

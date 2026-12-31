"""llama.cpp's server as a child process: the program that runs the summary model on this PC.

It listens on this PC only, on a free port and with a new random key each time, and it cannot outlive the
process that started it, however that one ends.
"""
import http.client
import logging
import os
import re
import secrets
import socket
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

from meetingnotes.priority import BELOW_NORMAL_PRIORITY_CLASS

log = logging.getLogger(__name__)

HOST = "127.0.0.1"
# The model is one large file: from a slow disk it takes minutes.
START_TIMEOUT_S = 900.0
LOOK_S = 0.25
STOP_TIMEOUT_S = 10.0
DEVICES_TIMEOUT_S = 60.0
# Read from the environment, where other people on this PC cannot see it as they can the arguments.
ENV_KEY = "LLAMA_API_KEY"
# The program takes any of its options from the environment too, also ones that open it up. Keys of the
# services are none of its business.
_NOT_PASSED_ON = re.compile(r"^(LLAMA_|GGML_|HF_|.*(API_KEY|TOKEN|SECRET|PASSWORD)$)", re.IGNORECASE)
_GRAPHICS = re.compile(rb"^\s*Vulkan\d+:(?!.*llvmpipe)", re.MULTILINE)

# Linux: the kernel ends the program when the thread that started it is gone. Set in a small program that
# then becomes the server, as Python must not run code between fork and exec in a process with threads.
_ENDS_WITH_PARENT = """
import ctypes, os, signal, sys
ctypes.CDLL(None).prctl(1, signal.SIGKILL, 0, 0, 0)
if os.getppid() != int(sys.argv[1]):
    sys.exit(1)
os.nice(10)
os.execv(sys.argv[2], sys.argv[2:])
"""


class ServerFailed(Exception):
    """The program could not start, or ended by itself."""


class LocalServer:
    def __init__(self, program: Path, model: Path, *, context_tokens: int, graphics: bool) -> None:
        """Starts the program and returns at once; wait_until_ready says when the model is loaded."""
        port = _free_port()
        self.base_url = f"http://{HOST}:{port}/v1"
        self.key = secrets.token_urlsafe(32)
        self.graphics = graphics
        self._port = port
        self._started = time.monotonic()
        program, model = program.absolute(), model.absolute()
        command = [str(program), *_arguments(model, port, context_tokens, graphics)]
        self._proc, self._job = start_with_us(command, {**_environment(), ENV_KEY: self.key})
        log.info("summary model starting on the %s", "graphics chip" if graphics else "processor")

    @property
    def alive(self) -> bool:
        return self._proc.poll() is None

    def wait_until_ready(self, look: Callable[[], None], timeout_s: float = START_TIMEOUT_S) -> None:
        """look is called in between, and may raise to give up."""
        while time.monotonic() - self._started < timeout_s:
            look()
            ready = _answers(self._port)
            # Looked at after the answer: when another program took the port before ours could, that one
            # answers and ours ends.
            if not self.alive:
                raise ServerFailed(f"the program ended with {self._proc.returncode}")
            if ready:
                log.info("summary model ready after %.1f s", time.monotonic() - self._started)
                return
            time.sleep(LOOK_S)
        raise ServerFailed(f"the model was not ready within {timeout_s:.0f} s")

    def ends_within(self, seconds: float) -> bool:
        try:
            self._proc.wait(seconds)
        except subprocess.TimeoutExpired:
            return False
        return True

    def stop(self) -> None:
        """It has nothing to save, so it is ended at once, and the memory is free again."""
        if self.alive:
            self._proc.kill()
        try:
            self._proc.wait(STOP_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            log.warning("the summary model's program has not ended yet")
        if self._job is not None:
            self._job.close()
            self._job = None


def _environment() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if not _NOT_PASSED_ON.match(k)}


def _own_folder(program: str | Path) -> Path:
    """The program runs in its own folder."""
    return Path(program).absolute().parent


def sees_graphics(program: Path) -> bool:
    """Whether the program finds a graphics chip that it can use. Without one it would use the processor
    and not say so."""
    options: dict = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}
    try:
        found = subprocess.run(
            [str(program.absolute()), "--list-devices"],
            cwd=_own_folder(program),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=DEVICES_TIMEOUT_S,
            env=_environment(),
            check=False,
            **options,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        log.warning("graphics chips not listed: %s", type(exc).__name__)
        return False
    return found.returncode == 0 and _GRAPHICS.search(found.stdout) is not None


def start_with_us(command: list[str], environment: dict[str, str]) -> tuple[subprocess.Popen, "_Job | None"]:
    """Starts a program that ends when this process does, also when this one is killed. On Linux it ends
    with the thread that calls this. What it writes is not kept: it could hold text of the meeting."""
    quiet = {
        "cwd": _own_folder(command[0]),
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "env": environment,
    }
    if sys.platform == "win32":
        flags = (
            subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP | BELOW_NORMAL_PRIORITY_CLASS
        )
        job = _Job()
        try:
            proc = subprocess.Popen(command, creationflags=flags, **quiet)
        except BaseException:
            job.close()
            raise
        try:
            job.add(proc)
        except BaseException:
            proc.kill()
            job.close()
            raise
        return proc, job
    wrapped = [sys.executable, "-I", "-S", "-c", _ENDS_WITH_PARENT, str(os.getpid()), *command]
    return subprocess.Popen(wrapped, start_new_session=True, **quiet), None


def _arguments(model: Path, port: int, context_tokens: int, graphics: bool) -> list[str]:
    where = ["-ngl", "99"] if graphics else ["--device", "none", "-ngl", "0"]
    return [
        "-m", str(model),
        "--host", HOST,
        "--port", str(port),
        "-c", str(context_tokens),
        # One text at a time, and nothing of it kept for the next one but what is in the context.
        "-np", "1",
        "--cache-ram", "0",
        "--swa-full",
        # The file stays on the disk and is read as needed, so it need not all fit in memory.
        "--no-repack",
        "--jinja",
        "--reasoning-budget", "0",
        # Only the calls we make: no download, no page in a browser, no look at what is being written.
        "--offline",
        "--no-webui",
        "--no-slots",
        *where,
    ]  # fmt: skip


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((HOST, 0))
        return s.getsockname()[1]


def _answers(port: int) -> bool:
    # Not httpx, which would log each of these.
    connection = http.client.HTTPConnection(HOST, port, timeout=5.0)
    try:
        connection.request("GET", "/health")
        return connection.getresponse().status == 200
    except (OSError, http.client.HTTPException):
        return False
    finally:
        connection.close()


class _Job:
    """A Windows job object: what is in it ends when its last handle closes, which Windows does for a
    process that ends in any way."""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes

        class Basic(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class Extended(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", Basic),
                ("IoInfo", ctypes.c_uint64 * 6),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateJobObjectW.argtypes = (wintypes.LPVOID, wintypes.LPCWSTR)
        kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        kernel32.SetInformationJobObject.argtypes = (
            wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD,
        )  # fmt: skip
        kernel32.SetInformationJobObject.restype = wintypes.BOOL
        kernel32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
        kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
        kernel32.CloseHandle.restype = wintypes.BOOL
        self._kernel32 = kernel32
        self._error = lambda: ctypes.WinError(ctypes.get_last_error())
        # Not inherited by a child, which would keep it open.
        self._handle = kernel32.CreateJobObjectW(None, None)
        if not self._handle:
            raise self._error()
        limits = Extended()
        limits.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        # 9: JobObjectExtendedLimitInformation
        if not kernel32.SetInformationJobObject(
            self._handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)
        ):
            error = self._error()
            self.close()
            raise error

    def add(self, proc: subprocess.Popen) -> None:
        if not self._kernel32.AssignProcessToJobObject(self._handle, int(proc._handle)):
            raise self._error()

    def close(self) -> None:
        handle, self._handle = self._handle, None
        if handle:
            self._kernel32.CloseHandle(handle)

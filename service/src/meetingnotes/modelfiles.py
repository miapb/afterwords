"""Model files fetched once from a fixed address and checked against a size and SHA-256 pinned here.

A file gets its final name only after the check, so a cut or altered download is never used. Only
https on the hosts of SOURCES is contacted, redirects included. Errors name the file and the cause,
never a URL: the redirect target carries a signed query.
"""
import hashlib
import logging
import os
import ssl
import tarfile
import tempfile
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from meetingnotes.ports import Progress

log = logging.getLogger(__name__)

# Both answer with a redirect to where they keep files. Hugging Face has one such host per region, so
# its two domains are listed; a leading dot stands for any host under them.
SOURCES = {
    "GitHub": ("github.com", "release-assets.githubusercontent.com"),
    "Hugging Face": ("huggingface.co", ".huggingface.co", ".hf.co"),
}
MAX_REDIRECTS = 5
TIMEOUT = httpx.Timeout(30.0)
CHUNK_BYTES = 1 << 16
# For a whole file, on top of TIMEOUT per read: a connection that trickles never ends otherwise.
DEADLINE_S = 600
# A large file gets the time it needs at this speed.
SLOWEST_BYTES_S = 50_000
PART_SUFFIX = ".part"
# How often a wait for a download tells how far it is.
WAIT_STEP_S = 0.25
# A part file this old is left over from a stopped download, not one running in another process.
STALE_PART_S = 3600


def source_of(host: str) -> str | None:
    """Which of SOURCES a host belongs to."""
    for source, hosts in SOURCES.items():
        if any(host == h or (h.startswith(".") and host.endswith(h)) for h in hosts):
            return source
    return None


class _HideDownloadRequests(logging.Filter):
    """httpx logs each request's full URL, and the asset host's carries a signature."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args if isinstance(record.args, tuple) else ()
        return not any(source_of(a.host) for a in args if isinstance(a, httpx.URL))


logging.getLogger("httpx").addFilter(_HideDownloadRequests())


@dataclass(frozen=True)
class ModelFile:
    """One download. `keep` maps names in the folder to members of the archive at `url`, or, for a plain
    file, holds the one name to save it as."""

    url: str
    size: int
    sha256: str
    keep: tuple[tuple[str, str], ...]
    # Name, size and SHA-256 of kept files checked before each use; a plain file checks itself.
    checked: tuple[tuple[str, int, str], ...] = ()

    @property
    def names(self) -> list[str]:
        return [name for name, _ in self.keep]

    @property
    def checks(self) -> tuple[tuple[str, int, str], ...]:
        if self.checked or self.is_archive:
            return self.checked
        return ((self.names[0], self.size, self.sha256),)

    @property
    def is_archive(self) -> bool:
        return urlsplit(self.url).path.endswith(".tar.bz2")


class DownloadError(RuntimeError):
    """Says why in a few words; holds no URL."""


class Interrupted(DownloadError):
    """The connection was lost or the service was busy: going on later can work."""


def missing(folder: Path, files: Sequence[ModelFile]) -> list[ModelFile]:
    """Files not here, or of the wrong size. Cheap: no file is read."""
    return [f for f in files if not _present(folder, f)]


def _present(folder: Path, item: ModelFile) -> bool:
    sizes = {name: size for name, size, _ in item.checks}
    for name in item.names:
        try:
            info = (folder / name).stat()
        except OSError:
            return False
        if not (folder / name).is_file() or info.st_size != sizes.get(name, info.st_size):
            return False
    return True


def remove_damaged(folder: Path, files: Sequence[ModelFile]) -> list[str]:
    """Deletes kept files whose size or SHA-256 is not the pinned one, so they are fetched again.
    Reads every checked file: for before a model is loaded, not for a status."""
    removed = []
    for item in files:
        for name, size, sha256 in item.checks:
            path = folder / name
            if path.is_file() and not _matches(path, size, sha256):
                path.unlink(missing_ok=True)
                removed.append(name)
    if removed:
        log.warning("model files did not match their checksums and were removed: %s", ", ".join(removed))
    return removed


def _matches(path: Path, size: int, sha256: str | None) -> bool:
    try:
        return _check_file(path, size, sha256)
    except OSError:
        return False


def _check_file(path: Path, size: int, sha256: str | None) -> bool:
    if path.stat().st_size != size:
        return False
    if sha256 is None:
        return True
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest() == sha256


def download_bytes(folder: Path, files: Sequence[ModelFile]) -> int:
    return sum(f.size for f in missing(folder, files))


def fetch(
    files: Sequence[ModelFile],
    folder: Path,
    *,
    on_progress: Progress | None = None,
    transport: httpx.BaseTransport | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> None:
    """Download what is missing into folder. Progress is bytes received over bytes needed."""
    todo = missing(folder, files)
    if not todo:
        return
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise DownloadError(f"the model folder could not be made ({type(exc).__name__})") from None
    _remove_stale_parts(folder)
    total = sum(f.size for f in todo)
    done = 0

    def received(count: int) -> None:
        nonlocal done
        done += count
        if on_progress:
            on_progress(min(done / total, 1.0))

    with _client(transport) as client:
        for item in todo:
            _fetch_one(client, item, folder, received, clock)
    log.info("model files downloaded: %d files, %d bytes", len(todo), total)


class Download:
    """One download of these files at a time, on a thread of its own, so that who waits for it can stop
    waiting while it goes on."""

    def __init__(self, files: Sequence[ModelFile], folder: Path, fetch: Callable[..., None] = fetch) -> None:
        self._files = files
        self._folder = folder
        self._fetch = fetch
        self._guard = threading.Lock()
        self._thread: threading.Thread | None = None
        self._share = 0.0
        self._error: Exception | None = None

    def start(self) -> None:
        """Does nothing when the files are here or already on the way."""
        with self._guard:
            if self._thread and self._thread.is_alive():
                return
            self._share, self._error = 0.0, None
            if not missing(self._folder, self._files):
                return
            self._thread = threading.Thread(target=self._run, name="model-download", daemon=True)
            self._thread.start()

    def _run(self) -> None:
        def report(share: float) -> None:
            self._share = share

        try:
            self._fetch(self._files, self._folder, on_progress=report)
        except Exception as exc:
            self._error = exc
            log.warning("model download failed: %s", type(exc).__name__)

    def goes_on(self) -> bool:
        thread = self._thread
        return thread is not None and thread.is_alive()

    def wait(self, on_progress: Progress, seconds: float | None = None) -> bool:
        """False when it is still going on after so many seconds. Raises what stopped the download."""
        deadline = None if seconds is None else time.monotonic() + seconds
        thread = self._thread
        while thread and thread.is_alive():
            if deadline is not None and time.monotonic() >= deadline:
                # Another program can have put them there meanwhile.
                return not missing(self._folder, self._files)
            on_progress(self._share)
            thread.join(WAIT_STEP_S)
        if self._error:
            raise self._error
        if thread:
            on_progress(self._share)
        return True


def _client(transport: httpx.BaseTransport | None) -> httpx.Client:
    # Unlike the engine clients, this one is meant to work on company networks: it takes the system
    # proxy and certificate settings (HTTPS_PROXY, SSL_CERT_FILE). TLS verification stays on.
    return httpx.Client(
        transport=transport,
        timeout=TIMEOUT,
        follow_redirects=False,
        trust_env=True,
        headers={"Accept-Encoding": "identity"},
    )


NO_SECURE_CONNECTION = "no secure connection to {}; a company network or proxy may be blocking it"


def _connection_problem(exc: httpx.HTTPError, item: ModelFile) -> str:
    no_secure_connection = NO_SECURE_CONNECTION.format(source_of(httpx.URL(item.url).host))
    cause: BaseException | None = exc
    while cause is not None:
        if isinstance(cause, ssl.SSLError):
            return no_secure_connection
        cause = cause.__cause__ or cause.__context__
    if isinstance(exc, httpx.ProxyError):
        return no_secure_connection
    return f"no connection ({type(exc).__name__})"


def _deadline_s(item: ModelFile) -> float:
    return max(DEADLINE_S, item.size / SLOWEST_BYTES_S)


def _fetch_one(
    client: httpx.Client,
    item: ModelFile,
    folder: Path,
    received: Callable[[int], None],
    clock: Callable[[], float],
) -> None:
    label = item.names[0]
    try:
        part = _new_part(folder)
    except OSError as exc:
        raise DownloadError(f"{label}: could not be saved ({type(exc).__name__})") from None
    try:
        try:
            digest = _download(client, item, part, received, clock() + _deadline_s(item), clock)
        except httpx.TimeoutException:
            raise DownloadError(f"{label}: the connection timed out") from None
        except httpx.InvalidURL:
            raise DownloadError(f"{label}: the server sent an address that is not valid") from None
        except httpx.HTTPError as exc:
            raise DownloadError(_connection_problem(exc, item)) from None
        if digest != item.sha256:
            raise DownloadError(f"{label}: the file did not match its expected checksum")
        if item.is_archive:
            _extract(part, item, folder)
        else:
            _place(part, folder / label, item.size, item.sha256)
    except OSError as exc:
        raise DownloadError(f"{label}: could not be saved ({type(exc).__name__})") from None
    finally:
        part.unlink(missing_ok=True)


def _download(
    client: httpx.Client,
    item: ModelFile,
    part: Path,
    received: Callable[[int], None],
    deadline: float,
    clock: Callable[[], float],
) -> str:
    url = httpx.URL(item.url)
    for _ in range(MAX_REDIRECTS + 1):
        _check_url(url)
        with client.stream("GET", url) as response:
            if response.is_redirect:
                location = response.headers.get("location")
                if not location:
                    raise DownloadError(f"{item.names[0]}: the server sent a redirect without an address")
                url = url.join(location)
                continue
            if response.status_code != 200:
                raise DownloadError(f"{item.names[0]}: the server answered {response.status_code}")
            if response.headers.get("content-encoding", "identity") != "identity":
                raise DownloadError(f"{item.names[0]}: the server sent the file encoded")
            length = response.headers.get("content-length")
            if length is not None and length.isdigit() and int(length) != item.size:
                raise DownloadError(f"{item.names[0]}: the server offered a file of another size")
            sha = hashlib.sha256()
            size = 0
            with part.open("wb") as out:
                for chunk in response.iter_bytes(CHUNK_BYTES):
                    size += len(chunk)
                    if size > item.size:
                        raise DownloadError(f"{item.names[0]}: the file is larger than expected")
                    sha.update(chunk)
                    out.write(chunk)
                    received(len(chunk))
                    if clock() > deadline:
                        minutes = round(_deadline_s(item) / 60)
                        raise DownloadError(
                            f"{item.names[0]}: the download took longer than {minutes} minutes"
                        )
            if size != item.size:
                raise DownloadError(f"{item.names[0]}: the download stopped before the end")
            return sha.hexdigest()
    raise DownloadError(f"{item.names[0]}: too many redirects")


def fetch_on(
    item: ModelFile,
    part: Path,
    stop: Callable[[], bool],
    *,
    transport: httpx.BaseTransport | None = None,
) -> None:
    """Downloads one large file into part, from where part ends. Returns when stop() or when part has the
    file's size; its content is not checked yet. No time limit: the person sees how far it is and can
    stop it. Raises Interrupted when it can go on later, OSError when part cannot be written."""
    label = item.names[0]
    try:
        with _client(transport) as client:
            _fetch_rest(client, item, part, stop)
    except httpx.InvalidURL:
        raise DownloadError(f"{label}: the server sent an address that is not valid") from None
    except httpx.TimeoutException:
        raise Interrupted("the connection timed out") from None
    except httpx.HTTPError as exc:
        raise Interrupted(_connection_problem(exc, item)) from None


def _fetch_rest(client: httpx.Client, item: ModelFile, part: Path, stop: Callable[[], bool]) -> None:
    label = item.names[0]
    here = part.stat().st_size if part.exists() else 0
    if here > item.size:
        part.unlink()
        here = 0
    if here == item.size:
        return
    url = httpx.URL(item.url)
    for _ in range(MAX_REDIRECTS + 1):
        _check_url(url)
        with client.stream("GET", url, headers={"Range": f"bytes={here}-"} if here else {}) as response:
            if response.is_redirect:
                location = response.headers.get("location")
                if not location:
                    raise DownloadError(f"{label}: the server sent a redirect without an address")
                url = url.join(location)
                continue
            status = response.status_code
            if status == 429 or status >= 500:
                raise Interrupted(f"the server answered {status}")
            if status not in (200, 206):
                raise DownloadError(f"{label}: the server answered {status}")
            if response.headers.get("content-encoding", "identity") != "identity":
                raise DownloadError(f"{label}: the server sent the file encoded")
            if status == 206:
                expected = f"bytes {here}-{item.size - 1}/{item.size}"
                if response.headers.get("content-range") != expected:
                    raise DownloadError(f"{label}: the server sent another part than was asked for")
            else:
                # The whole file, also when a part was asked for.
                here = 0
                length = response.headers.get("content-length")
                known = length is not None and length.isdigit()
                # A page of a company's proxy must not take the place of what is here already.
                if int(length) != item.size if known else part.exists():
                    raise DownloadError(f"{label}: the server offered a file of another size")
            if stop():
                return
            with part.open("ab" if here else "wb") as out:
                for chunk in response.iter_bytes(CHUNK_BYTES):
                    if stop():
                        return
                    here += len(chunk)
                    if here > item.size:
                        raise DownloadError(f"{label}: the file is larger than expected")
                    out.write(chunk)
            if here != item.size:
                raise Interrupted("the download stopped before the end")
            return
    raise DownloadError(f"{label}: too many redirects")


def _check_url(url: httpx.URL) -> None:
    # Parsed by httpx, so the host checked is the one it connects to.
    if url.scheme != "https" or not source_of(url.host) or url.port not in (None, 443) or url.userinfo:
        raise DownloadError(f"a redirect led to {url.host or 'an unknown host'}, which is not allowed")


def _extract(archive: Path, item: ModelFile, folder: Path) -> None:
    """Copies only the named members, as regular files to names chosen here, so no member's own path
    or link can write anywhere else."""
    staged: list[tuple[Path, Path]] = []
    try:
        with tarfile.open(archive, "r:bz2") as tar:
            for name, member_name in item.keep:
                try:
                    member = tar.getmember(member_name)
                except KeyError:
                    raise DownloadError(f"{name}: not found in the downloaded archive") from None
                source = tar.extractfile(member) if member.isreg() else None
                if source is None:
                    raise DownloadError(f"{name}: is not a plain file in the downloaded archive")
                target = _new_part(folder)
                staged.append((target, folder / name))
                with source, target.open("wb") as out:
                    copied = _copy(source, out, member.size)
                if copied != member.size:
                    raise DownloadError(f"{name}: the archive is damaged")
        sizes = {name: (size, sha) for name, size, sha in item.checks}
        for target, final in staged:
            size, sha = sizes.get(final.name, (target.stat().st_size, None))
            _place(target, final, size, sha)
    except (tarfile.TarError, EOFError):
        raise DownloadError(f"{item.names[0]}: the archive is damaged") from None
    finally:
        for target, _ in staged:
            target.unlink(missing_ok=True)


def _place(part: Path, final: Path, size: int, sha256: str | None) -> None:
    try:
        os.replace(part, final)
    except OSError:
        # Another download of the same file got there first and holds it open (Windows refuses the
        # replace then); its file is as good as ours when it matches.
        # The same handle can briefly prevent opening the file for verification too.
        for delay in (0, 0.01, 0.05):
            if delay:
                time.sleep(delay)
            try:
                if _check_file(final, size, sha256):
                    return
                break
            except PermissionError:
                continue
            except OSError:
                break
        raise


def _copy(source, out, limit: int) -> int:
    copied = 0
    while chunk := source.read(CHUNK_BYTES):
        copied += len(chunk)
        if copied > limit:
            break
        out.write(chunk)
    return copied


def _new_part(folder: Path) -> Path:
    handle, name = tempfile.mkstemp(dir=folder, prefix=".", suffix=PART_SUFFIX)
    os.close(handle)
    return Path(name)


def _remove_stale_parts(folder: Path) -> None:
    cutoff = time.time() - STALE_PART_S
    for path in folder.glob(f".*{PART_SUFFIX}"):
        try:
            if path.stat().st_mtime < cutoff:
                path.unlink()
        except OSError:
            pass

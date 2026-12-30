"""The download of the summary model, with a small file and a transport in place of the network."""
import hashlib
import threading
import time

import httpx
import pytest

from meetingnotes import summary_model
from meetingnotes.engines import local
from meetingnotes.locks import FileLock
from meetingnotes.modelfiles import CHUNK_BYTES, ModelFile
from meetingnotes.speech_download import DownloadState
from meetingnotes.summary_model import GB, CannotDownload, InUse, SummaryModel
from test_api import client_for

DATA = bytes(range(256)) * 1024
MODEL = ModelFile(
    url="https://huggingface.co/someone/model/resolve/main/model.gguf",
    size=len(DATA),
    sha256=hashlib.sha256(DATA).hexdigest(),
    keep=(("model.gguf", "model.gguf"),),
)


class Broken(httpx.SyncByteStream):
    """A body that loses the connection after some bytes, or waits for `go_on` there."""

    def __init__(self, data, go_on, held):
        self.data, self.go_on, self.held = data, go_on, held

    def __iter__(self):
        yield self.data
        if self.go_on is None:
            raise httpx.ReadError("gone")
        self.held.set()
        self.go_on.wait(10)
        yield b"x"


class Service:
    """Hugging Face: a redirect, then the file or the part that was asked for."""

    def __init__(self, data=DATA):
        self.data = data
        self.ranges: list[str | None] = []
        # For the next answers, in order: how to answer instead.
        self.next: list = []
        # Set when an answer waits for go_on.
        self.held = threading.Event()

    def __call__(self, request):
        if request.url.host == "huggingface.co":
            return httpx.Response(302, headers={"location": "https://cas-bridge.xethub.hf.co/file?signed=1"})
        asked = request.headers.get("range")
        self.ranges.append(asked)
        start = int(asked.removeprefix("bytes=").removesuffix("-")) if asked else 0
        if self.next:
            special = self.next.pop(0)
            if isinstance(special, httpx.Response):
                return special
            count, go_on = special
            return self._answer(start, Broken(self.data[start : start + count], go_on, self.held))
        return self._answer(start, httpx.ByteStream(self.data[start:]))

    def _answer(self, start, stream):
        whole = len(self.data)
        if not start:
            return httpx.Response(200, headers={"content-length": str(whole)}, stream=stream)
        headers = {"content-range": f"bytes {start}-{whole - 1}/{whole}"}
        return httpx.Response(206, headers=headers, stream=stream)


@pytest.fixture(autouse=True)
def program(tmp_path, monkeypatch):
    (tmp_path / "llama-server").write_bytes(b"x")
    monkeypatch.setenv(local.ENV_PROGRAM, str(tmp_path / "llama-server"))


def model(tmp_path, service, **options):
    options = {"memory": lambda: 32 * 2**30, "free": lambda folder: 100 * GB, "retry_s": (0, 0), **options}
    return SummaryModel(tmp_path, item=MODEL, transport=httpx.MockTransport(service), **options)


def until(true):
    deadline = time.monotonic() + 10
    while not true():
        assert time.monotonic() < deadline
        time.sleep(0.01)


def finished(download):
    until(lambda: download.state().phase is None)
    return download.state()


def files(tmp_path):
    return sorted(p.name for p in local.models_folder(tmp_path).iterdir())


def test_downloads_only_when_asked(tmp_path):
    service = Service()
    download = model(tmp_path, service)
    download.go_on()
    assert (service.ranges, download.state().present) == ([], False)
    download.start()
    state = finished(download)
    assert (state.present, state.error, state.done_bytes, state.size_bytes) == (True, None, 0, len(DATA))
    assert files(tmp_path) == ["model.gguf"]
    download.start()
    assert service.ranges == [None]


def test_goes_on_after_a_lost_connection(tmp_path):
    service = Service()
    service.next = [(CHUNK_BYTES, None), httpx.Response(503), (CHUNK_BYTES, None)]
    download = model(tmp_path, service)
    download.start()
    assert finished(download).present
    assert service.ranges == [None, "bytes=65536-", "bytes=65536-", "bytes=131072-"]


def test_gives_up_when_the_connection_stays_away(tmp_path):
    service = Service()
    service.next = [(CHUNK_BYTES, None), *(httpx.Response(503) for _ in range(9))]
    download = model(tmp_path, service)
    download.start()
    state = finished(download)
    assert state.error == "The download failed: the server answered 503."
    assert (state.present, state.done_bytes, len(service.ranges)) == (False, CHUNK_BYTES, 3)
    # Meetings stop waiting, but the next start of the app tries once more.
    assert not local.is_on_its_way(tmp_path)
    service.next = []
    again = model(tmp_path, service, free=lambda folder: 0)
    again.go_on()
    assert "Not enough free disk space" in again.state().error
    assert not local.is_on_its_way(tmp_path)
    again = model(tmp_path, service)
    again.go_on()
    assert finished(again).present
    again.remove()
    download.start()
    assert finished(download).present


@pytest.mark.parametrize("how", ["stop", "close"])
def test_stopped_and_gone_on(tmp_path, how):
    service, go_on = Service(), threading.Event()
    service.next = [(CHUNK_BYTES, go_on)]
    download = model(tmp_path, service)
    download.start()
    assert service.held.wait(10)
    getattr(download, how)()
    assert (download.state().phase, download.state().present) == (None, False)
    # As when the app is started again, when nothing of the earlier one runs.
    go_on.set()
    download._latest.thread.join(10)

    later = model(tmp_path, service)
    later.go_on()
    if how == "stop":
        # The person stopped it, so the next start of the app leaves it alone.
        assert (later.state().phase, len(service.ranges)) == (None, 1)
        later.start()
    assert finished(later).present
    assert len(service.ranges) == 2


def test_a_start_after_a_stop_that_the_connection_holds_up(tmp_path):
    service, go_on = Service(), threading.Event()
    service.next = [(CHUNK_BYTES, go_on)]
    download = model(tmp_path, service)
    download.start()
    assert service.held.wait(10)
    download.stop()
    assert download.state().phase is None
    download.start()
    assert download.state().phase == "downloading"
    go_on.set()
    assert finished(download).present
    assert (len(service.ranges), files(tmp_path)) == (2, ["model.gguf"])


def test_a_start_after_a_removal_that_the_connection_holds_up(tmp_path, monkeypatch):
    monkeypatch.setattr(summary_model, "STOP_TIMEOUT_S", 0.05)
    service, asked, go_on = Service(), [], threading.Event()

    def slow(request):
        asked.append(request)
        go_on.wait(10)
        return service(request)

    download = model(tmp_path, slow)
    download.start()
    until(lambda: asked)
    download.remove()
    download.start()
    time.sleep(0.1)
    assert len(asked) == 1
    go_on.set()
    assert finished(download).present


def test_closing_waits_for_nothing(tmp_path):
    service, go_on = Service(), threading.Event()
    service.next = [(CHUNK_BYTES, go_on)]
    download = model(tmp_path, service)
    download.start()
    assert service.held.wait(10)
    removing = threading.Thread(target=download.remove)
    removing.start()
    until(lambda: download.state().phase is None)
    started = time.monotonic()
    download.close()
    assert time.monotonic() - started < 1
    assert removing.is_alive()
    go_on.set()
    removing.join()


def test_the_mark_of_a_download_goes_when_the_model_is_here(tmp_path):
    folder = local.models_folder(tmp_path)
    folder.mkdir(parents=True)
    (folder / "model.gguf").write_bytes(DATA)
    (folder / local.WANTED).touch()
    model(tmp_path, Service()).go_on()
    assert files(tmp_path) == ["model.gguf"]


def test_says_how_much_is_free_on_the_disk(tmp_path):
    assert model(tmp_path, Service(), free=lambda folder: 322 * GB).state().free_bytes == 322 * GB


def test_a_page_of_a_proxy_does_not_take_the_place_of_the_part(tmp_path):
    service = Service()
    service.next = [(CHUNK_BYTES, None), httpx.Response(200, stream=httpx.ByteStream(b"<html>"))]
    download = model(tmp_path, service)
    download.start()
    state = finished(download)
    assert "another size" in state.error and state.done_bytes == CHUNK_BYTES


def test_only_the_exact_file_is_accepted(tmp_path):
    service = Service(b"y" + DATA[1:])
    download = model(tmp_path, service)
    download.start()
    state = finished(download)
    assert (state.present, state.done_bytes, state.error) == (False, 0, summary_model.DAMAGED)
    assert files(tmp_path) == []


def test_a_file_of_another_size_is_refused(tmp_path):
    download = model(tmp_path, Service(DATA + b"more"))
    download.start()
    assert "another size" in finished(download).error


def test_a_part_that_was_not_asked_for_is_refused(tmp_path):
    service = Service()
    wrong = httpx.Response(206, headers={"content-range": "bytes 5-9/10"}, content=b"12345")
    service.next = [(CHUNK_BYTES, None), wrong]
    download = model(tmp_path, service)
    download.start()
    state = finished(download)
    assert "another part" in state.error and state.done_bytes == CHUNK_BYTES


def test_a_service_that_sends_the_whole_file_again(tmp_path):
    service = Service()
    whole = httpx.Response(200, headers={"content-length": str(len(DATA))}, content=DATA)
    service.next = [(CHUNK_BYTES, None), whole]
    download = model(tmp_path, service)
    download.start()
    assert finished(download).present


def test_says_how_much_disk_space_is_needed(tmp_path):
    big = ModelFile(url=MODEL.url, size=10_014_755_296, sha256=MODEL.sha256, keep=MODEL.keep)
    download = SummaryModel(tmp_path, item=big, memory=lambda: None, free=lambda folder: 12 * GB)
    problem = "Not enough free disk space: the download needs 13 GB, and 12 GB is free."
    assert download.state().problem == problem
    with pytest.raises(CannotDownload, match="needs 13 GB"):
        download.start()
    assert not local.models_folder(tmp_path).exists()


def test_stops_before_the_disk_is_full(tmp_path, monkeypatch):
    monkeypatch.setattr(summary_model, "LOOK_AT_DISK_EVERY", 2)
    left = iter([100 * GB])
    download = model(tmp_path, Service(), free=lambda folder: next(left, 0))
    download.start()
    until(lambda: download.state().error)
    assert "nearly full" in download.state().error


@pytest.mark.parametrize("gib, possible", [(15.7, False), (21, False), (22.9, True), (31.5, True)])
def test_a_pc_with_too_little_memory_is_told(tmp_path, gib, possible):
    problem = model(tmp_path, Service(), memory=lambda: int(gib * 2**30)).state().problem
    has = f"The model needs a PC with 24 GB of memory. This one has {round(gib)} GB."
    assert problem == (None if possible else has)


def test_this_pc_says_how_much_memory_it_has():
    assert summary_model.memory_bytes() > 2**30


def test_not_possible_without_the_program(tmp_path, monkeypatch):
    monkeypatch.delenv(local.ENV_PROGRAM)
    assert model(tmp_path, Service()).state().problem == local.NO_PROGRAM


def test_removed_with_what_is_here_of_a_download(tmp_path):
    service = Service()
    download = model(tmp_path, service)
    download.start()
    finished(download)
    lock = FileLock(tmp_path / local.LOCK_NAME)
    assert lock.acquire()
    with pytest.raises(InUse):
        download.remove()
    assert download.state().present
    lock.release()
    download.remove()
    assert files(tmp_path) == []
    service.next = [(CHUNK_BYTES, None), *(httpx.Response(503) for _ in range(3))]
    download.start()
    assert finished(download).done_bytes == CHUNK_BYTES
    download.remove()
    assert (files(tmp_path), download.state().error) == ([], None)


class SpeechDownload:
    def __init__(self):
        self.now, self.started = DownloadState(), 0

    def state(self):
        return self.now

    def start(self):
        self.started += 1
        self.now = DownloadState(running=True)

    def stop(self):
        pass


@pytest.mark.parametrize("ends", ["present", "failed"])
def test_the_speech_model_comes_first(deps, monkeypatch, ends):
    monkeypatch.setattr(summary_model, "SPEECH_POLL_S", 0.01)
    service, speech = Service(), SpeechDownload()
    # An earlier try failed, which says nothing about this one.
    speech.now = DownloadState(error="No network.")

    def small(data_dir, *, fetch_speech_model):
        return model(data_dir, service, fetch_speech_model=fetch_speech_model)

    monkeypatch.setattr("meetingnotes.api.SummaryModel", small)
    deps.transcriber.model_present = False
    with client_for(deps, speech_download=speech) as client:
        assert client.get("/summary-model").json()["phase"] is None
        assert client.post("/summary-model/download").status_code == 202
        until(lambda: speech.started)
        time.sleep(0.05)
        assert client.get("/summary-model").json()["phase"] == "waiting_for_speech_model"
        assert service.ranges == []
        deps.transcriber.model_present = ends == "present"
        speech.now = DownloadState(error=None if ends == "present" else "No network.")
        until(lambda: client.get("/summary-model").json()["present"])
        assert speech.started == 1
        assert client.request("DELETE", "/summary-model").json()["present"] is False


def test_the_endpoints_say_why_not(deps, tmp_path):
    download = model(tmp_path, Service(), memory=lambda: 8 * 2**30)
    with client_for(deps, summary_model=download) as client:
        refused = client.post("/summary-model/download")
        problem = client.get("/summary-model").json()["problem"]
        assert (refused.status_code, refused.json()["detail"]) == (409, problem)
        assert client.post("/summary-model/stop").json()["phase"] is None

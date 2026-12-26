"""Speaker labels: model downloads, the sherpa-onnx diarizer (which can be told a number) and the status.
No network and no model: a fake transport serves the files and a fake stands in for the library."""

import hashlib
import io
import tarfile
import types
from pathlib import Path

import httpx
import pytest

from fakes import FakeDiarizer, make_ctx, write_wav
from meetingnotes import app, diarize_nemotron, diarize_sherpa, jobqueue, modelfiles, speakers, store
from meetingnotes.config import Settings
from meetingnotes.modelfiles import DownloadError, ModelFile
from meetingnotes.ports import SpeakerTurn
from meetingnotes.speakers import SpeakersUnavailableError
from test_api import client_for
from test_speaker_labels import process, processed_without_labels, runner

GITHUB = "https://github.com/owner/repo/releases/download/models"
ASSETS = "https://release-assets.githubusercontent.com/asset/1?sig=secret"


def model_file(data: bytes, name="voice.onnx", **overrides) -> ModelFile:
    fields = {
        "url": f"{GITHUB}/{name}",
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "keep": ((name, name),),
    }
    return ModelFile(**(fields | overrides))


def archive(members: dict[str, bytes], links: dict[str, str] | None = None) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:bz2") as tar:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        for name, target in (links or {}).items():
            info = tarfile.TarInfo(name)
            info.type = tarfile.SYMTYPE
            info.linkname = target
            tar.addfile(info)
    return buffer.getvalue()


class Server:
    """github.com redirects each asset to the asset host, as the real release URLs do."""

    def __init__(self, files: dict[str, bytes], redirect_to: str = ASSETS):
        self.files = files
        self.redirect_to = redirect_to
        self.requests: list[str] = []
        self.status = 200
        self.fail: Exception | None = None

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request.url.host)
        if self.fail:
            raise self.fail
        name = request.url.path.rsplit("/", 1)[-1]
        if request.url.host == "github.com":
            return httpx.Response(302, headers={"location": f"{self.redirect_to}&name={name}"})
        if self.status != 200:
            return httpx.Response(self.status)
        return httpx.Response(200, content=self.files[request.url.params["name"]])

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)


def leftovers(folder):
    return sorted(p.name for p in folder.iterdir()) if folder.exists() else []


# Downloads


def test_download_follows_the_release_redirect_checks_and_keeps_the_file(tmp_path):
    data = b"model" * 1000
    server = Server({"voice.onnx": data})
    progress = []
    modelfiles.fetch([model_file(data)], tmp_path, on_progress=progress.append, transport=server.transport)
    assert (tmp_path / "voice.onnx").read_bytes() == data
    assert leftovers(tmp_path) == ["voice.onnx"]
    assert server.requests == ["github.com", "release-assets.githubusercontent.com"]
    assert progress[-1] == 1.0 and progress == sorted(progress)


def test_nothing_is_fetched_when_the_files_are_there(tmp_path):
    data = b"model"
    (tmp_path / "voice.onnx").write_bytes(data)
    server = Server({})
    modelfiles.fetch([model_file(data)], tmp_path, transport=server.transport)
    assert server.requests == []


def test_progress_counts_all_missing_files_together(tmp_path):
    first, second = b"a" * 300, b"b" * 100
    server = Server({"a.onnx": first, "b.onnx": second})
    progress = []
    files = [model_file(first, "a.onnx"), model_file(second, "b.onnx")]
    assert modelfiles.download_bytes(tmp_path, files) == 400
    modelfiles.fetch(files, tmp_path, on_progress=progress.append, transport=server.transport)
    assert progress[0] == 0.75 and progress[-1] == 1.0
    assert modelfiles.download_bytes(tmp_path, files) == 0


@pytest.mark.parametrize(
    "served, words",
    [
        (b"x" * 10, "did not match its expected checksum"),
        (b"x" * 11, "offered a file of another size"),
        (b"x" * 9, "offered a file of another size"),
    ],
)
def test_a_wrong_file_is_refused_and_removed(tmp_path, served, words):
    server = Server({"voice.onnx": served})
    expected = model_file(b"y" * 10)
    with pytest.raises(DownloadError, match=words):
        modelfiles.fetch([expected], tmp_path, transport=server.transport)
    assert leftovers(tmp_path) == []


def test_a_longer_stream_than_pinned_is_cut_off(tmp_path):
    def handler(request):
        if request.url.host == "github.com":
            return httpx.Response(302, headers={"location": ASSETS})
        # No content-length: only the byte count can catch it.
        return httpx.Response(200, content=iter([b"x" * 8, b"x" * 8]))

    with pytest.raises(DownloadError, match="larger than expected"):
        modelfiles.fetch([model_file(b"x" * 10)], tmp_path, transport=httpx.MockTransport(handler))
    assert leftovers(tmp_path) == []


@pytest.mark.parametrize(
    "target",
    [
        "https://example.com/asset?sig=secret",
        "http://release-assets.githubusercontent.com/asset?sig=secret",
        "https://release-assets.githubusercontent.com:8443/asset?sig=secret",
        "https://objects.githubusercontent.com.example.net/asset?sig=secret",
        "https://us.aws.cdn.hf.co.example.net/asset?sig=secret",
        "https://user:pw@release-assets.githubusercontent.com/asset?sig=secret",
        "https://release-assets.githubusercontent.com\\@example.com/asset?sig=secret",
    ],
)
def test_a_redirect_off_the_allowed_hosts_is_never_followed(tmp_path, target):
    server = Server({"voice.onnx": b"x"}, redirect_to=target)
    with pytest.raises(DownloadError, match="not allowed") as raised:
        modelfiles.fetch([model_file(b"x")], tmp_path, transport=server.transport)
    assert server.requests == ["github.com"]
    assert "secret" not in str(raised.value) and leftovers(tmp_path) == []


def test_an_encoded_body_is_refused_before_it_is_unpacked(tmp_path):
    def handler(request):
        if request.url.host == "github.com":
            return httpx.Response(302, headers={"location": ASSETS})
        return httpx.Response(200, headers={"content-encoding": "gzip"}, content=b"x")

    with pytest.raises(DownloadError, match="encoded"):
        modelfiles.fetch([model_file(b"x")], tmp_path, transport=httpx.MockTransport(handler))
    assert leftovers(tmp_path) == []


def test_only_https_github_urls_are_requested_at_all(tmp_path):
    server = Server({"voice.onnx": b"x"})
    with pytest.raises(DownloadError, match="not allowed"):
        modelfiles.fetch([model_file(b"x", url="http://github.com/x")], tmp_path, transport=server.transport)
    assert server.requests == []


@pytest.mark.parametrize(
    "fail, status, words",
    [
        (httpx.ConnectError("no route to C:\\Users\\x"), 200, r"no connection \(ConnectError\)"),
        (httpx.ReadTimeout("slow"), 200, "timed out"),
        (None, 404, "answered 404"),
    ],
)
def test_failures_say_why_without_the_address(tmp_path, fail, status, words):
    server = Server({"voice.onnx": b"x"})
    server.fail, server.status = fail, status
    with pytest.raises(DownloadError, match=words) as raised:
        modelfiles.fetch([model_file(b"x")], tmp_path, transport=server.transport)
    assert "http" not in str(raised.value) and "Users" not in str(raised.value)
    assert leftovers(tmp_path) == []


def test_an_archive_gives_only_the_named_members_under_our_names(tmp_path):
    data = archive(
        {
            "pkg/model.onnx": b"weights",
            "pkg/LICENSE": b"MIT",
            "pkg/run.sh": b"echo",
            "../outside.onnx": b"evil",
        }
    )
    item = model_file(
        data,
        "pkg.tar.bz2",
        keep=(("seg.onnx", "pkg/model.onnx"), ("seg-LICENSE.txt", "pkg/LICENSE")),
    )
    folder = tmp_path / "models"
    modelfiles.fetch([item], folder, transport=Server({"pkg.tar.bz2": data}).transport)
    assert leftovers(folder) == ["seg-LICENSE.txt", "seg.onnx"]
    assert (folder / "seg.onnx").read_bytes() == b"weights"
    assert leftovers(tmp_path) == ["models"]


@pytest.mark.parametrize(
    "members, links, words",
    [
        ({"pkg/LICENSE": b"MIT"}, {"pkg/model.onnx": "../../secret"}, "not a plain file"),
        ({"pkg/LICENSE": b"MIT"}, {}, "not found"),
    ],
)
def test_an_archive_without_the_plain_member_is_refused(tmp_path, members, links, words):
    data = archive(members, links)
    item = model_file(data, "pkg.tar.bz2", keep=(("seg.onnx", "pkg/model.onnx"),))
    with pytest.raises(DownloadError, match=words):
        modelfiles.fetch([item], tmp_path, transport=Server({"pkg.tar.bz2": data}).transport)
    assert leftovers(tmp_path) == []


def test_a_damaged_archive_is_refused(tmp_path):
    data = b"not bzip2 at all"
    item = model_file(data, "pkg.tar.bz2", keep=(("seg.onnx", "pkg/model.onnx"),))
    with pytest.raises(DownloadError, match="damaged"):
        modelfiles.fetch([item], tmp_path, transport=Server({"pkg.tar.bz2": data}).transport)
    assert leftovers(tmp_path) == []


def test_a_file_from_hugging_face_comes_from_its_download_host_in_any_region(tmp_path):
    requests = []

    def handler(request):
        requests.append(request.url.host)
        if request.url.host == "huggingface.co":
            return httpx.Response(302, headers={"location": "https://eu.aws.cdn.hf.co/x?sig=secret"})
        return httpx.Response(200, content=b"x")

    item = model_file(b"x", url="https://huggingface.co/owner/model/resolve/1/voice.onnx")
    modelfiles.fetch([item], tmp_path, transport=httpx.MockTransport(handler))
    assert requests == ["huggingface.co", "eu.aws.cdn.hf.co"]
    assert leftovers(tmp_path) == ["voice.onnx"]


@pytest.mark.parametrize(
    "host, source",
    [
        ("github.com", "GitHub"),
        ("huggingface.co", "Hugging Face"),
        ("cdn-lfs.huggingface.co", "Hugging Face"),
        ("us.aws.cdn.hf.co", "Hugging Face"),
        ("raw.github.com", None),
        ("evilhf.co", None),
        ("hf.co.example.net", None),
        ("nothuggingface.co", None),
    ],
)
def test_which_hosts_are_contacted(host, source):
    assert modelfiles.source_of(host) == source


def test_the_pinned_models_come_from_github_releases_only():
    for item in diarize_sherpa.MODEL_FILES:
        assert item.url.startswith("https://github.com/k2-fsa/sherpa-onnx/releases/download/")
        assert len(item.sha256) == 64 and item.size > 1_000_000
    assert diarize_sherpa.download_failed("x").startswith(
        "Speaker labels need a one-time download of about 33 MB, and it could not be fetched: x"
    )


# The diarizer


class FakeEngine:
    def __init__(self, segments, chunks=4):
        self.segments = segments
        self.chunks = chunks
        self.samples = None
        self.clusters: list[int] = []

    def set_config(self, config):
        self.clusters.append(config.clustering.num_clusters)

    def process(self, samples, callback=None):
        self.samples = samples
        for done in range(1, self.chunks + 1):
            if callback and callback(done, self.chunks) != 0:
                break
        result = [types.SimpleNamespace(start=s, end=e, speaker=k) for s, e, k in self.segments]
        return types.SimpleNamespace(sort_by_start_time=lambda: sorted(result, key=lambda r: r.start))


class FakeLibrary:
    def __init__(self, segments=((0.5, 1.25, 1), (0.0, 0.5, 0))):
        self.loads: list[tuple[str, int]] = []
        self.engine = FakeEngine(segments)

    def __call__(self, folder, threads):
        self.loads.append((folder.name, threads))
        return self.engine


# Small stand-ins whose hashes are real, so the check before each load passes.
CONTENTS = {"seg.onnx": b"segmentation weights", "voice.onnx": b"voice weights"}
FILES = tuple(model_file(data, name) for name, data in CONTENTS.items())


def fake_fetch(calls, fail=None, contents=CONTENTS):
    """Writes the stand-ins; the real model files get zeros of their pinned size, enough for a status."""

    def fetch(files, folder, *, on_progress=None):
        calls.append(len(files))
        if fail:
            raise fail
        folder.mkdir(parents=True, exist_ok=True)
        for item in files:
            sizes = {name: size for name, size, _ in item.checks}
            for name in item.names:
                with (folder / name).open("wb") as out:
                    if name in contents:
                        out.write(contents[name])
                    else:
                        out.truncate(sizes.get(name, 1))
        if on_progress:
            on_progress(0.5)
            on_progress(1.0)

    return fetch


def sherpa(tmp_path, **kwargs):
    kwargs.setdefault("make_engine", FakeLibrary())
    kwargs.setdefault("fetch", fake_fetch([]))
    return diarize_sherpa.SherpaDiarizer(tmp_path, files=FILES, **kwargs)


def test_first_labelling_downloads_then_labels_with_progress_restarting(tmp_path):
    calls, library, progress = [], FakeLibrary(), []
    fetch = fake_fetch(calls)
    diarizer = sherpa(tmp_path, make_engine=library, fetch=fetch, threads=3)
    wav = write_wav(tmp_path / "system.wav", 2.0)
    turns = diarizer.diarize(wav, on_progress=progress.append)
    assert turns == [SpeakerTurn(0, 500, "SPEAKER_00"), SpeakerTurn(500, 1250, "SPEAKER_01")]
    assert progress == [0.5, 1.0, 0.0, 0.25, 0.5, 0.75, 1.0, 1.0]
    assert calls == [2] and library.loads == [("speakers", 3)]
    assert library.engine.samples.dtype.name == "float32" and len(library.engine.samples) == 32000

    progress.clear()
    diarizer.diarize(wav, on_progress=progress.append)
    assert calls == [2] and len(library.loads) == 1 and 0.0 not in progress
    assert library.engine.clusters == []


def test_a_given_number_of_voices_is_set_on_the_loaded_engine_and_taken_off_again(tmp_path):
    library = FakeLibrary()
    diarizer = sherpa(tmp_path, make_engine=library, fetch=fake_fetch([]))
    wav = write_wav(tmp_path / "system.wav", 2.0)
    for count in (3, 3, None, 5):
        diarizer.diarize(wav, speakers=count)
    assert library.engine.clusters == [3, -1, 5] and len(library.loads) == 1


def test_models_already_on_this_pc_are_not_fetched(tmp_path):
    folder = diarize_sherpa.models_folder(tmp_path)
    fake_fetch([])(FILES, folder)
    calls = []
    diarizer = sherpa(tmp_path, fetch=fake_fetch(calls))
    diarizer.diarize(write_wav(tmp_path / "system.wav"))
    assert calls == []


def test_a_failed_download_says_so_plainly_and_can_be_retried(tmp_path):
    calls = []
    failure = DownloadError("voice.onnx: no connection (ConnectError)")
    failing = sherpa(tmp_path, fetch=fake_fetch(calls, fail=failure))
    wav = write_wav(tmp_path / "system.wav")
    with pytest.raises(SpeakersUnavailableError) as raised:
        failing.diarize(wav)
    assert str(raised.value) == (
        "Speaker labels need a one-time download of about 33 MB, and it could not be fetched: "
        "voice.onnx: no connection (ConnectError)."
    )
    working = sherpa(tmp_path, fetch=fake_fetch(calls))
    assert working.diarize(wav)
    assert calls == [2, 2]


def test_silent_audio_downloads_and_loads_nothing(tmp_path):
    calls, library = [], FakeLibrary()
    diarizer = sherpa(tmp_path, make_engine=library, fetch=fake_fetch(calls))
    path = tmp_path / "system.wav"
    import soundfile as sf

    sf.write(str(path), [0.0] * 16000, 16000)
    assert diarizer.diarize(path) == []
    assert calls == [] and library.loads == []


def test_an_error_in_the_progress_report_stops_the_library_and_is_raised(tmp_path):
    library = FakeLibrary()
    fake_fetch([])(FILES, diarize_sherpa.models_folder(tmp_path))
    diarizer = sherpa(tmp_path, make_engine=library)
    seen = []

    def report(p):
        seen.append(p)
        if p >= 0.5:
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        diarizer.diarize(write_wav(tmp_path / "system.wav"), on_progress=report)
    assert seen == [0.25, 0.5]


def test_without_the_library_the_message_says_what_to_install(tmp_path, monkeypatch):
    monkeypatch.setitem(__import__("sys").modules, "sherpa_onnx", None)
    with pytest.raises(SpeakersUnavailableError, match="uv sync"):
        diarize_sherpa.load_engine(tmp_path, 1)


@pytest.mark.parametrize("cores, threads", [(None, 1), (1, 1), (2, 1), (8, 4), (32, 8)])
def test_threads_are_half_the_cores_within_bounds(monkeypatch, cores, threads):
    monkeypatch.setattr(diarize_sherpa.os, "cpu_count", lambda: cores)
    assert diarize_sherpa.default_threads() == threads


# Choosing the backend


def test_the_app_labels_with_nemotron(tmp_path):
    assert isinstance(app.make_diarizer(Settings(), tmp_path), diarize_nemotron.NemotronDiarizer)


# Status


def test_status_before_the_download_says_what_comes_and_needs_no_token(tmp_path):
    status = speakers.speakers_status(tmp_path)
    assert status.usable and not status.models_present
    assert status.download_bytes == sum(f.size for f in diarize_nemotron.MODEL_FILES)
    assert "about 120 MB, from Hugging Face" in status.note and "stays on this PC" in status.note
    assert speakers.download_pending(tmp_path)


def test_status_with_the_models_here_needs_no_internet(tmp_path):
    fake_fetch([])(diarize_nemotron.MODEL_FILES, diarize_nemotron.models_folder(tmp_path))
    status = speakers.speakers_status(tmp_path)
    assert status.usable and status.models_present and status.download_bytes == 0
    assert "without the internet" in status.note
    assert not speakers.download_pending(tmp_path)


def test_status_without_the_library_says_what_to_install(tmp_path, monkeypatch):
    real = speakers.importlib.util.find_spec
    monkeypatch.setattr(
        speakers.importlib.util, "find_spec", lambda name: None if name == "openvino" else real(name)
    )
    status = speakers.speakers_status(tmp_path)
    assert not status.usable and "uv sync" in status.reason


# API


def test_api_status(deps):
    with client_for(deps) as client:
        status = client.get("/speakers").json()
    assert status["usable"] is True and status["models_present"] is False
    assert status["download_bytes"] > 100_000_000


def test_live_jobs_say_when_the_label_step_downloads_the_models(deps):
    conn = deps.connect()
    try:
        meeting = store.create_meeting(conn, title="Sync", space="work", engine="ollama")
        job = store.enqueue_job(conn, meeting.id)
        store.update_job(conn, job.id, state="running", step="label", progress=0.4)
    finally:
        conn.close()
    with client_for(deps) as client:
        (live,) = client.get("/events/state").json()["jobs"]
        assert live["activity"] == "downloading_speaker_model" and live["progress"] == 0.4
        fake_fetch([])(diarize_nemotron.MODEL_FILES, diarize_nemotron.models_folder(deps.data_dir))
        (live,) = client.get("/events/state").json()["jobs"]
        assert live["activity"] is None
        conn = deps.connect()
        store.update_job(conn, job.id, step="transcribe")
        conn.close()
        assert client.get("/events/state").json()["jobs"][0]["activity"] is None


# The label step


class RestartingDiarizer(FakeDiarizer):
    """Reports a finished download, then labelling from 0, and notes what the job row said meanwhile."""

    def __init__(self, conn, steps=(0.5, 1.0, 0.0, 0.3)):
        super().__init__()
        self.conn = conn
        self.steps = steps
        self.rows: list[float] = []

    def diarize(self, audio_path, *, on_progress=None, speakers=None):
        job = self.job
        for p in self.steps:
            on_progress(p)
            self.rows.append(round(store.get_job(self.conn, job.id).progress, 3))
        return super().diarize(audio_path)


def test_the_job_row_follows_progress_back_to_zero_after_a_download(conn, tmp_path):
    meeting = processed_without_labels(conn, tmp_path)
    diarizer = RestartingDiarizer(conn)
    diarizer.job = jobqueue.add_speaker_labels(conn, meeting.id)
    assert runner(make_ctx(conn, diarizer=diarizer)).run_next()
    assert diarizer.rows == [0.475, 0.95, 0.0, 0.285]
    assert store.get_meeting(conn, meeting.id).labels_state == "done"


def test_the_job_row_never_goes_back_except_to_zero(conn, tmp_path):
    meeting = processed_without_labels(conn, tmp_path)
    diarizer = RestartingDiarizer(conn, steps=(0.5, 0.2, 0.6))
    diarizer.job = jobqueue.add_speaker_labels(conn, meeting.id)
    assert runner(make_ctx(conn, diarizer=diarizer)).run_next()
    assert diarizer.rows == [0.475, 0.475, 0.57]


def test_a_failed_download_in_a_first_processing_keeps_the_meeting(conn, tmp_path):
    reason = diarize_sherpa.download_failed("voice.onnx: no connection (ConnectError)")
    ctx, meeting = process(conn, tmp_path, diarizer=FakeDiarizer(error=SpeakersUnavailableError(reason)))
    assert meeting.status == "done" and meeting.labels_state == "failed"
    assert meeting.labels_reason.endswith(reason)


def test_the_signed_download_address_is_not_logged(tmp_path, caplog):
    import logging

    data = b"model"
    with caplog.at_level(logging.DEBUG):
        modelfiles.fetch([model_file(data)], tmp_path, transport=Server({"voice.onnx": data}).transport)
    assert "sig=secret" not in caplog.text and "github" not in caplog.text
    assert "1 files, 5 bytes" in caplog.text


# CLI


def test_cli_status_and_download(deps, monkeypatch, capsys):
    from test_speakers import run

    code, out = run(deps, "speakers", "status")
    assert code == 0 and "Models on PC:   no" in out
    assert "about 120 MB, from Hugging Face" in out
    calls = []
    monkeypatch.setattr(modelfiles, "fetch", fake_fetch(calls))
    code, out = run(deps, "speakers", "download")
    assert code == 0 and "120 MB" in out and calls == [1]
    code, out = run(deps, "speakers", "download")
    assert code == 0 and "already on this PC" in out and calls == [1]


def test_cli_download_failure_says_why(deps, monkeypatch, capsys):
    from test_speakers import run

    monkeypatch.setattr(modelfiles, "fetch", fake_fetch([], fail=DownloadError("voice.onnx: answered 404")))
    code, _ = run(deps, "speakers", "download")
    assert code == 1 and "could not be fetched: voice.onnx: answered 404" in capsys.readouterr().err


# Model files on disk


def test_a_damaged_model_file_is_fetched_again_before_loading(tmp_path):
    folder = diarize_sherpa.models_folder(tmp_path)
    fake_fetch([])(FILES, folder)
    (folder / "voice.onnx").write_bytes(b"voice weightX")
    calls, library = [], FakeLibrary()
    diarizer = sherpa(tmp_path, make_engine=library, fetch=fake_fetch(calls))
    assert diarizer.diarize(write_wav(tmp_path / "system.wav"))
    assert calls == [2] and (folder / "voice.onnx").read_bytes() == CONTENTS["voice.onnx"]
    assert len(library.loads) == 1


def test_a_file_that_stays_damaged_is_never_loaded(tmp_path):
    library = FakeLibrary()
    bad = fake_fetch([], contents={"seg.onnx": CONTENTS["seg.onnx"], "voice.onnx": b"voice weightX"})
    with pytest.raises(SpeakersUnavailableError, match="did not match their checksums, even after"):
        sherpa(tmp_path, make_engine=library, fetch=bad).diarize(write_wav(tmp_path / "system.wav"))
    assert library.loads == []
    assert not (diarize_sherpa.models_folder(tmp_path) / "voice.onnx").exists()


def test_a_damaged_file_whose_download_fails_says_so(tmp_path):
    folder = diarize_sherpa.models_folder(tmp_path)
    fake_fetch([])(FILES, folder)
    (folder / "seg.onnx").write_bytes(b"x" * len(CONTENTS["seg.onnx"]))
    failing = sherpa(tmp_path, fetch=fake_fetch([], fail=DownloadError("no connection (ConnectError)")))
    with pytest.raises(SpeakersUnavailableError, match="one-time download .* no connection"):
        failing.diarize(write_wav(tmp_path / "system.wav"))


def test_a_wrong_size_counts_as_missing_without_reading_the_file(tmp_path):
    fake_fetch([])(FILES, tmp_path)
    assert modelfiles.missing(tmp_path, FILES) == []
    (tmp_path / "seg.onnx").write_bytes(b"short")
    assert modelfiles.missing(tmp_path, FILES) == [FILES[0]]


def test_errors_from_the_library_become_our_sentence(tmp_path):
    def broken(folder, threads):
        raise RuntimeError("cannot open C:\\Users\\x\\voice.onnx")

    with pytest.raises(SpeakersUnavailableError) as raised:
        sherpa(tmp_path, make_engine=broken).diarize(write_wav(tmp_path / "system.wav"))
    assert str(raised.value) == diarize_sherpa.LOAD_FAILED.format("RuntimeError")

    library = FakeLibrary()

    def fails(samples, callback=None):
        raise ValueError("bad input at C:\\Users\\x")

    library.engine.process = fails
    with pytest.raises(SpeakersUnavailableError) as raised:
        sherpa(tmp_path / "b", make_engine=library).diarize(write_wav(tmp_path / "system.wav"))
    assert str(raised.value) == diarize_sherpa.RUN_FAILED.format("ValueError")


# Download edge cases


def test_a_download_past_its_deadline_is_stopped(tmp_path):
    data = b"x" * (3 * modelfiles.CHUNK_BYTES)
    times = iter([0.0, 100.0, modelfiles.DEADLINE_S + 1.0, modelfiles.DEADLINE_S + 2.0])

    def handler(request):
        if request.url.host == "github.com":
            return httpx.Response(302, headers={"location": ASSETS})
        return httpx.Response(200, content=iter([data[i : i + 1000] for i in range(0, len(data), 1000)]))

    with pytest.raises(DownloadError, match="longer than 10 minutes"):
        modelfiles.fetch(
            [model_file(data)], tmp_path, transport=httpx.MockTransport(handler), clock=lambda: next(times)
        )
    assert leftovers(tmp_path) == []


@pytest.mark.parametrize(
    "error",
    [
        httpx.ConnectError("handshake"),
        httpx.ProxyError("407 from the proxy"),
    ],
)
def test_tls_and_proxy_failures_say_so_plainly(tmp_path, error):
    import ssl

    if isinstance(error, httpx.ConnectError):
        error.__cause__ = ssl.SSLCertVerificationError("certificate verify failed")
    server = Server({"voice.onnx": b"x"})
    server.fail = error
    with pytest.raises(DownloadError) as raised:
        modelfiles.fetch([model_file(b"x")], tmp_path, transport=server.transport)
    assert str(raised.value) == modelfiles.NO_SECURE_CONNECTION.format("GitHub")
    assert "company network or proxy" in str(raised.value)


def test_a_body_cut_off_mid_stream_leaves_nothing(tmp_path):
    data = b"x" * 5000

    def cut(request):
        if request.url.host == "github.com":
            return httpx.Response(302, headers={"location": ASSETS})

        def body():
            yield data[:2000]
            raise httpx.ReadError("connection reset")

        return httpx.Response(200, content=body())

    with pytest.raises(DownloadError, match=r"no connection \(ReadError\)"):
        modelfiles.fetch([model_file(data)], tmp_path, transport=httpx.MockTransport(cut))
    assert leftovers(tmp_path) == []

    def short(request):
        if request.url.host == "github.com":
            return httpx.Response(302, headers={"location": ASSETS})
        return httpx.Response(200, content=iter([data[:2000]]))

    with pytest.raises(DownloadError, match="stopped before the end"):
        modelfiles.fetch([model_file(data)], tmp_path, transport=httpx.MockTransport(short))
    assert leftovers(tmp_path) == []


def test_two_downloads_at_once_both_end_with_the_good_file(tmp_path, monkeypatch):
    import threading

    data = b"model" * 1000
    both_downloaded = threading.Barrier(2)
    real_replace = modelfiles.os.replace

    def windows_replace(source, target):
        # Windows refuses to replace a file that another process holds open.
        if Path(target).exists():
            raise PermissionError(13, "in use")
        real_replace(source, target)

    def handler(request):
        if request.url.host == "github.com":
            return httpx.Response(302, headers={"location": ASSETS})
        both_downloaded.wait(timeout=5)
        return httpx.Response(200, content=data)

    monkeypatch.setattr(modelfiles.os, "replace", windows_replace)
    errors = []

    def run():
        try:
            modelfiles.fetch([model_file(data)], tmp_path, transport=httpx.MockTransport(handler))
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=run) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert errors == []
    assert (tmp_path / "voice.onnx").read_bytes() == data and leftovers(tmp_path) == ["voice.onnx"]


def test_a_busy_model_can_be_verified_after_a_refused_replace(tmp_path, monkeypatch):
    data = b"model"
    final = tmp_path / "voice.onnx"
    final.write_bytes(data)
    part = tmp_path / "download.part"
    part.write_bytes(data)
    real_open = Path.open
    busy = True

    def refuse(source, target):
        raise PermissionError(13, "in use")

    def open_after_release(path, *args, **kwargs):
        nonlocal busy
        if path == final and busy:
            busy = False
            raise PermissionError(13, "in use")
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(modelfiles.os, "replace", refuse)
    monkeypatch.setattr(Path, "open", open_after_release)
    modelfiles._place(part, final, len(data), model_file(data).sha256)
    assert not busy
    assert final.read_bytes() == data


def test_a_refused_replace_with_a_bad_file_in_place_still_fails(tmp_path, monkeypatch):
    data = b"model"
    (tmp_path / "voice.onnx").write_bytes(b"other")

    def refuse(source, target):
        raise PermissionError(13, "in use")

    monkeypatch.setattr(modelfiles.os, "replace", refuse)
    item = model_file(data)
    monkeypatch.setattr(modelfiles, "missing", lambda folder, files: list(files))
    with pytest.raises(DownloadError, match="could not be saved"):
        modelfiles.fetch([item], tmp_path, transport=Server({"voice.onnx": data}).transport)

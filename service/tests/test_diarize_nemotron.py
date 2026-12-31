"""The speaker model that finds out the number of people. No network, and a stand-in for the model."""

import hashlib
import threading

import numpy as np
import pytest
import soundfile as sf

from fakes import FakeDiarizer, write_wav
from meetingnotes import diarize_nemotron, diarize_sherpa, modelfiles
from meetingnotes.core.voices import EMBEDDING, HOP, MAX_VOICES, MEMORY_STEPS, RECENT_STEPS
from meetingnotes.diarize_nemotron import AHEAD_STEPS, CHUNK_STEPS, FRAMES, voice_probabilities
from meetingnotes.modelfiles import DownloadError
from meetingnotes.ports import SpeakerTurn
from meetingnotes.speakers import SpeakersUnavailableError
from test_diarize_sherpa import fake_fetch, model_file

RATE = 16_000
FILES = (model_file(b"voice weights", "voice.onnx"),)


class FakeModel:
    """Hears the voices in `plan` one after the other, each for a second, over and over."""

    def __init__(self, plan=(0, 1)):
        self.plan = plan
        self.loads: list[tuple[str, int]] = []
        self.calls: list[tuple[int, int]] = []

    def load(self, folder, threads):
        self.loads.append((folder.name, threads))
        self.at = 0
        return self

    def __call__(self, frames, memory):
        self.calls.append((len(frames), len(memory)))
        new = len(frames) // FRAMES
        logits = np.full((len(memory) * FRAMES + len(frames), MAX_VOICES), -9.0, dtype=np.float32)
        for i in range(len(frames)):
            second = (self.at * FRAMES + i) // 100
            logits[len(memory) * FRAMES + i, self.plan[second % len(self.plan)]] = 9.0
        self.at += min(new, CHUNK_STEPS)
        return logits, np.ones((new, EMBEDDING), np.float32), np.zeros(EMBEDDING, np.float32)


def nemotron(tmp_path, model=None, told_count=None, **kwargs):
    kwargs.setdefault("fetch", fake_fetch([], contents={"voice.onnx": b"voice weights"}))
    return diarize_nemotron.NemotronDiarizer(
        tmp_path,
        told_count=told_count or FakeDiarizer(error=AssertionError("not asked to count")),
        load=(model or FakeModel()).load,
        files=FILES,
        **kwargs,
    )


def labels(turns):
    return {t.label for t in turns}


def test_first_labelling_downloads_then_labels_with_progress_restarting(tmp_path):
    progress, model = [], FakeModel()
    wav = write_wav(tmp_path / "system.wav", 4.0)
    turns = nemotron(tmp_path, model, threads=3).diarize(wav, on_progress=progress.append)
    assert turns == [
        SpeakerTurn(0, 1000, "SPEAKER_00"),
        SpeakerTurn(1000, 2000, "SPEAKER_01"),
        SpeakerTurn(2000, 3000, "SPEAKER_00"),
        SpeakerTurn(3000, 4000, "SPEAKER_01"),
    ]
    assert model.loads == [("speakers", 3)]
    # The download runs on a thread of its own, so how often it is told varies.
    downloaded = progress.index(1.0)
    assert progress[:downloaded] == sorted(progress[:downloaded])
    assert progress[downloaded + 1] == 0.0 and progress[-1] == 1.0
    assert progress[downloaded + 1 :] == sorted(progress[downloaded + 1 :])


def test_silence_needs_no_model(tmp_path):
    model = FakeModel()
    wav = tmp_path / "system.wav"
    sf.write(str(wav), np.zeros(2 * RATE, dtype=np.float32), RATE)
    assert nemotron(tmp_path, model).diarize(wav) == []
    assert model.loads == []


def test_the_model_hears_no_silent_gap_in_speech_and_the_file_keeps_it(tmp_path):
    """With complete silence inside speech it takes two people for one."""
    heard = []

    class Listening(FakeModel):
        def __call__(self, frames, memory):
            heard.append(frames[: 3 * RATE // HOP])
            return super().__call__(frames, memory)

    audio = np.random.default_rng(1).normal(0, 0.1, 3 * RATE).astype(np.float32)
    audio[RATE : RATE + 800] = 0
    path = tmp_path / "call.wav"
    sf.write(path, audio, RATE)
    before = path.read_bytes()
    assert nemotron(tmp_path, Listening()).diarize(path)
    # The last frame reaches past the end of the recording.
    frames = np.concatenate(heard)[:-3]
    assert frames.mean(axis=1).min() > frames.mean() - 3
    assert path.read_bytes() == before


@pytest.mark.parametrize("seconds", [0, 0.25, 0.5, 1, 3])
@pytest.mark.parametrize("after", [0, 1500, RATE])
def test_the_model_hears_the_call_without_the_silence_around_it_and_the_turns_keep_their_place(
    tmp_path, seconds, after
):
    """After complete silence it gives an early line of a second person the first one's name, and before it a
    late one."""
    heard = []

    class Listening(FakeModel):
        def __call__(self, frames, memory):
            heard.append(frames)
            return super().__call__(frames, memory)

    call = np.random.default_rng(1).normal(0, 0.1, 3 * RATE).astype(np.float32)
    path = tmp_path / "call.wav"
    # A click right before the call makes a short gap in the silence, which must not be filled first.
    quiet = np.zeros(int(seconds * RATE), dtype=np.float32)
    quiet[-6000:-5999] = 0.01 if seconds >= 0.5 else 0
    sf.write(path, np.concatenate([quiet, call, np.zeros(after)]), RATE)
    turns = nemotron(tmp_path, Listening()).diarize(path)
    assert min(t.start_ms for t in turns) == seconds * 1000
    assert max(t.end_ms for t in turns) <= (seconds + 3) * 1000
    assert sum(len(frames) for frames in heard) == pytest.approx(3 * RATE / HOP, abs=8)


def test_a_number_below_what_was_found_is_followed(tmp_path):
    wav = write_wav(tmp_path / "system.wav", 9.0)
    three = FakeModel(plan=(0, 1, 2, 0, 1, 0, 1, 0, 1))
    assert labels(nemotron(tmp_path, three).diarize(wav)) == {"SPEAKER_00", "SPEAKER_01", "SPEAKER_02"}
    assert labels(nemotron(tmp_path, three).diarize(wav, speakers=2)) == {"SPEAKER_00", "SPEAKER_01"}
    assert labels(nemotron(tmp_path, three).diarize(wav, speakers=3)) == {
        "SPEAKER_00",
        "SPEAKER_01",
        "SPEAKER_02",
    }


@pytest.mark.parametrize("speakers, tried_first", [(3, 1), (8, 1), (9, 0), (30, 0)])
def test_a_number_the_model_cannot_meet_goes_to_the_one_that_can_be_told(tmp_path, speakers, tried_first):
    model, told = FakeModel(), FakeDiarizer()
    wav = write_wav(tmp_path / "system.wav", 4.0)
    turns = nemotron(tmp_path, model, told).diarize(wav, speakers=speakers)
    assert turns == told.turns and told.speakers == speakers
    assert len(model.loads) == tried_first


def test_more_than_eight_people_do_not_need_the_new_model(tmp_path):
    calls = []
    diarizer = nemotron(tmp_path, told_count=FakeDiarizer(), fetch=fake_fetch(calls))
    assert diarizer.diarize(write_wav(tmp_path / "system.wav", 1.0), speakers=9)
    assert calls == []


class SlowDiarizer(FakeDiarizer):
    def __init__(self, steps):
        super().__init__()
        self.steps = steps

    def diarize(self, audio_path, *, on_progress=None, speakers=None):
        for p in self.steps:
            on_progress(p)
        return self.turns


@pytest.mark.parametrize("downloads", [True, False])
def test_the_progress_goes_on_when_the_other_model_takes_over(tmp_path, downloads):
    fake_fetch([], contents={"voice.onnx": b"voice weights"})(FILES, diarize_sherpa.models_folder(tmp_path))
    if not downloads:
        fake_fetch([])(diarize_sherpa.MODEL_FILES, diarize_sherpa.models_folder(tmp_path))
    steps = (0.5, 1.0, 0.0, 0.5, 1.0) if downloads else (0.5, 1.0)
    progress = []
    wav = write_wav(tmp_path / "system.wav", 40.0)
    nemotron(tmp_path, told_count=SlowDiarizer(steps)).diarize(wav, speakers=3, on_progress=progress.append)
    assert progress == sorted(progress)
    assert progress[:2] == pytest.approx([0.068, 0.1])
    assert progress[-2:] == pytest.approx([0.55, 1.0])


def test_a_number_does_not_help_where_no_voice_was_found(tmp_path):
    def nobody(frames, memory):
        logits, *rest = FakeModel.__call__(model, frames, memory)
        return np.full_like(logits, -9.0), *rest

    model = FakeModel()
    diarizer = nemotron(tmp_path)
    diarizer._load = lambda folder, threads: model.load(folder, threads) and nobody
    assert diarizer.diarize(write_wav(tmp_path / "system.wav", 1.0), speakers=2) == []


def test_the_graph_is_put_beside_the_weights_once_and_again_when_it_differs(tmp_path):
    target = diarize_nemotron.put_graph(tmp_path)
    assert target.read_bytes() == diarize_nemotron.GRAPH_PATH.read_bytes()
    before = target.stat().st_mtime_ns
    assert diarize_nemotron.put_graph(tmp_path).stat().st_mtime_ns == before
    target.write_bytes(b"cut")
    diarize_nemotron.put_graph(tmp_path)
    assert target.read_bytes() == diarize_nemotron.GRAPH_PATH.read_bytes()
    assert [p.name for p in tmp_path.iterdir()] == [target.name]


def test_long_audio_goes_in_overlapping_chunks_and_comes_out_whole():
    model = FakeModel()
    model.load(type("Folder", (), {"name": "x"}), 1)
    seconds = 70
    audio = np.random.default_rng(0).normal(0, 0.1, seconds * RATE + 50).astype(np.float32)
    progress = []
    found = voice_probabilities(model, audio, progress.append)
    assert found.shape == (len(audio) // HOP, MAX_VOICES)
    for second in range(seconds):
        middle = found[second * 100 + 50]
        assert middle.argmax() == second % 2 and middle.max() > 0.99
    assert [frames for frames, _ in model.calls] == [
        (CHUNK_STEPS + AHEAD_STEPS) * FRAMES,
        (CHUNK_STEPS + AHEAD_STEPS) * FRAMES,
        (875 - 2 * CHUNK_STEPS) * FRAMES,
    ]
    assert model.calls[0][1] == 0 and model.calls[1][1] == MEMORY_STEPS + RECENT_STEPS
    assert progress[-1] == 1.0 and len(progress) == 3


def test_a_failed_download_says_how_much_and_why(tmp_path):
    fetch = fake_fetch([], fail=DownloadError("no connection (ConnectError)"))
    wav = write_wav(tmp_path / "system.wav", 1.0)
    with pytest.raises(SpeakersUnavailableError, match="about 120 MB, .* no connection"):
        nemotron(tmp_path, fetch=fetch).diarize(wav)


def test_a_file_that_stays_damaged_is_never_loaded(tmp_path):
    model = FakeModel()
    bad = fake_fetch([], contents={"voice.onnx": b"voice weightX"})
    with pytest.raises(SpeakersUnavailableError, match="did not match their checksums"):
        nemotron(tmp_path, model, fetch=bad).diarize(write_wav(tmp_path / "system.wav", 1.0))
    assert model.loads == []


def test_errors_from_the_library_become_our_sentence(tmp_path):
    wav = write_wav(tmp_path / "system.wav", 1.0)

    def broken(*args):
        raise RuntimeError("cannot open C:\\Users\\x\\voice.onnx")

    diarizer = nemotron(tmp_path)
    diarizer._load = broken
    with pytest.raises(SpeakersUnavailableError) as raised:
        diarizer.diarize(wav)
    assert str(raised.value) == diarize_nemotron.LOAD_FAILED.format("RuntimeError")
    diarizer._load = lambda folder, threads: broken
    with pytest.raises(SpeakersUnavailableError) as raised:
        diarizer.diarize(wav)
    assert str(raised.value) == diarize_nemotron.RUN_FAILED.format("RuntimeError")


def test_the_pinned_weights_are_one_fixed_version_on_hugging_face():
    (item,) = diarize_nemotron.MODEL_FILES
    assert item.url.startswith("https://huggingface.co/onnx-community/Nemotron-3-Diarization-ONNX/resolve/")
    assert "/main/" not in item.url and len(item.sha256) == 64
    assert modelfiles.source_of("huggingface.co") == "Hugging Face"


def test_the_shipped_graph_is_the_changed_one_and_names_the_weights():
    """OpenVINO gives wrong answers with the published graph, so the change must not get lost."""
    data = diarize_nemotron.GRAPH_PATH.read_bytes()
    assert hashlib.sha256(data).hexdigest() == (
        "40b38c4a16ccfb45214368c5250b1e5e8de1616e58320ff45a8c8d55d413dd1c"
    )
    assert b"positions/all" in data and diarize_nemotron.WEIGHTS.encode() in data


def slow_fetch(calls, go_on):
    """Half of the download, and the rest once go_on is set."""

    def fetch(files, folder, *, on_progress=None):
        on_progress(0.5)
        assert go_on.wait(10)
        fake_fetch(calls, contents={"voice.onnx": b"voice weights"})(files, folder, on_progress=on_progress)

    return fetch


def test_a_slow_download_goes_on_after_the_wait_and_is_not_started_twice(tmp_path):
    calls, go_on, progress = [], threading.Event(), []
    diarizer = nemotron(tmp_path, fetch=slow_fetch(calls, go_on))
    diarizer.fetch_ahead()
    assert diarizer.wait_for_model(progress.append, 0.3) is False
    assert progress[-1] == 0.5
    diarizer.fetch_ahead()
    # Someone who asks for labels meanwhile waits for the same download.
    threading.Timer(0.3, go_on.set).start()
    assert diarizer.diarize(write_wav(tmp_path / "system.wav", 1.0))
    assert calls == [1]


def test_progress_starts_again_after_a_download_that_came_in_time(tmp_path):
    progress = []
    diarizer = nemotron(tmp_path)
    assert diarizer.wait_for_model(progress.append, 10) is True
    diarizer.diarize(write_wav(tmp_path / "system.wav", 4.0), on_progress=progress.append)
    downloaded = progress.index(1.0)
    assert progress[downloaded + 1] == 0.0 and progress[-1] == 1.0
    assert progress[downloaded + 1 :] == sorted(progress[downloaded + 1 :])


def test_a_damaged_file_is_fetched_within_the_wait(tmp_path):
    calls, go_on = [], threading.Event()
    folder = diarize_sherpa.models_folder(tmp_path)
    fake_fetch([], contents={"voice.onnx": b"voice weightX"})(FILES, folder)
    diarizer = nemotron(tmp_path, fetch=slow_fetch(calls, go_on))
    assert diarizer.wait_for_model(lambda p: None, 0.1) is False
    # Another program finishes first.
    fake_fetch([], contents={"voice.onnx": b"voice weights"})(FILES, folder)
    assert diarizer.wait_for_model(lambda p: None, 0.1) is True
    go_on.set()


def test_it_says_whether_the_download_goes_on(tmp_path):
    go_on = threading.Event()
    diarizer = nemotron(tmp_path, fetch=slow_fetch([], go_on))
    assert diarizer.is_fetching() is False
    diarizer.fetch_ahead()
    assert diarizer.is_fetching() is True
    go_on.set()
    diarizer.wait_for_model(lambda p: None, 5)
    assert diarizer.is_fetching() is False


def test_after_a_failed_download_the_next_wait_tries_again(tmp_path):
    fails = [DownloadError("no connection (ConnectError)")]

    def fetch(files, folder, *, on_progress=None):
        if fails:
            raise fails.pop()
        fake_fetch([], contents={"voice.onnx": b"voice weights"})(files, folder, on_progress=on_progress)

    diarizer = nemotron(tmp_path, fetch=fetch)
    with pytest.raises(SpeakersUnavailableError, match="no connection"):
        diarizer.wait_for_model(lambda p: None, 10)
    assert diarizer.wait_for_model(lambda p: None, 10) is True

import logging
import re
import sqlite3
import sys
import threading
import time
from itertools import pairwise
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf

from fakes import make_ctx
from meetingnotes import app, pipeline, silero, store, transcribe_openvino
from meetingnotes.config import ENV_PLAIN_CPU, Settings
from meetingnotes.core.word_times import Word, words_of
from meetingnotes.jobqueue import PROGRESS_WRITE_DELTA
from meetingnotes.models import Segment
from meetingnotes.ports import ModelPresence
from meetingnotes.transcribe import AudioFormatError, TranscriberUnavailableError
from meetingnotes.transcribe_openvino import (
    DEFAULT_MODEL_BYTES,
    MODEL_FILES,
    OpenVinoTranscriber,
    _default_pipeline_factory,
    compiled_folder_name,
    detection_samples,
    is_repo_id,
    language_code,
    missing_model_files,
    only_listed_words,
    resolve_model_path,
    silero_regions,
)

RATE = 16_000


LIST = "API, KPI, Kari Nordmann"
TURNED = "Kari Nordmann, KPI, API, umbrella"


def chunk(start, end, text):
    return SimpleNamespace(start_ts=start, end_ts=end, text=text)


class FakeTokenizer:
    """One token per word."""

    def encode(self, text, add_special_tokens=True):
        assert add_special_tokens is False
        n = len(text.replace(",", " ").split())
        return SimpleNamespace(input_ids=SimpleNamespace(data=np.zeros((1, n))))


class FakePipeline:
    """Answers each transcription call with the next list of chunks, and detection with `languages`."""

    def get_tokenizer(self):
        return FakeTokenizer()

    def __init__(self, chunks=(), languages=("en",)):
        self.chunks = list(chunks)
        self.languages = list(languages)
        self.calls = []
        self.detect_calls = []

    def generate(self, audio, **kwargs):
        if "max_new_tokens" in kwargs:
            self.detect_calls.append((len(audio), kwargs))
            language = self.languages[min(len(self.detect_calls), len(self.languages)) - 1]
            return SimpleNamespace(language=language, chunks=None)
        self.calls.append((len(audio), kwargs))
        answer = self.chunks[len(self.calls) - 1] if len(self.calls) <= len(self.chunks) else []
        return SimpleNamespace(language="", chunks=answer)


class Factory:
    def __init__(self, pipeline=None, fail_on=()):
        self.pipeline = pipeline or FakePipeline()
        self.fail_on = set(fail_on)
        self.calls = []

    def __call__(self, path, device, properties):
        self.calls.append((path, device, dict(properties)))
        if device in self.fail_on:
            raise RuntimeError(f"cannot compile on {device}")
        return self.pipeline


def make(factory, regions=((0.0, 2.0),), cache_dir=None, **settings):
    return OpenVinoTranscriber(
        Settings(**settings),
        cache_dir=cache_dir,
        pipeline_factory=factory,
        speech_regions=lambda audio: list(regions),
        resolve_model=lambda name, revision, on_progress=None: f"resolved/{name}",
    )


@pytest.fixture
def wav(tmp_path):
    def write(seconds=2.0, *, rate=RATE, channels=1, silent=False, name="track.wav"):
        n = int(seconds * rate)
        t = np.arange(n, dtype=np.float32) / rate
        mono = np.zeros(n, dtype=np.float32) if silent else 0.3 * np.sin(2 * np.pi * 220 * t)
        data = mono if channels == 1 else np.stack([mono] * channels, axis=1)
        path = tmp_path / name
        sf.write(path, data, rate, subtype="PCM_16")
        return path

    return write


def test_timestamps_of_several_speech_windows_land_on_the_track_timeline(wav):
    pipeline = FakePipeline(
        chunks=[[chunk(0.0, 1.5, " one ")], [chunk(0.5, 2.0, "two"), chunk(2.0, 3.0, "three")]]
    )
    regions = [(10.0, 12.0), (100.0, 103.0)]
    result = make(Factory(pipeline), regions).transcribe(wav(120), "system", language="en")

    assert result.segments == [
        Segment(10_000, 11_500, "one", "system", None),
        Segment(100_500, 102_000, "two", "system", None),
        Segment(102_000, 103_000, "three", "system", None),
    ]
    assert [n for n, _ in pipeline.calls] == [2 * RATE, 3 * RATE]


def test_only_speech_audio_is_sent_to_the_model(wav, tmp_path):
    n = 10 * RATE
    data = np.zeros(n, dtype=np.float32)
    data[3 * RATE : 5 * RATE] = 0.5
    path = tmp_path / "speech.wav"
    sf.write(path, data, RATE, subtype="FLOAT")
    sent = []

    class Recording(FakePipeline):
        def generate(self, audio, **kwargs):
            sent.append(np.asarray(audio))
            return super().generate(audio, **kwargs)

    make(Factory(Recording()), [(3.0, 5.0)]).transcribe(path, "mic", language="en")

    (audio,) = sent
    assert len(audio) == 2 * RATE
    assert np.all(audio == 0.5)


def test_a_region_longer_than_a_window_is_sent_whole(wav):
    pipeline = FakePipeline(chunks=[[chunk(0.0, 20.0, "a"), chunk(20.0, 41.0, "b"), chunk(60.0, 75.0, "c")]])
    result = make(Factory(pipeline), [(5.0, 80.0)]).transcribe(wav(90), "mic", language="en")

    assert [n for n, _ in pipeline.calls] == [75 * RATE]
    assert [(s.start_ms, s.end_ms) for s in result.segments] == [
        (5_000, 25_000),
        (25_000, 46_000),
        (65_000, 80_000),
    ]


def test_speech_at_the_very_start_and_end_of_the_track(wav):
    pipeline = FakePipeline(chunks=[[chunk(0.0, 2.0, "first")], [chunk(0.0, 5.0, "last")]])
    result = make(Factory(pipeline), [(0.0, 2.0), (58.0, 60.0)]).transcribe(wav(60), "mic", language="en")

    assert [(s.start_ms, s.end_ms, s.text) for s in result.segments] == [
        (0, 2_000, "first"),
        (58_000, 60_000, "last"),
    ]


def test_chunk_times_past_the_window_are_clamped_and_kept_in_order(wav):
    pipeline = FakePipeline(chunks=[[chunk(1.0, 2.0, "a"), chunk(0.5, 9.0, "b")]])
    result = make(Factory(pipeline), [(20.0, 23.0)]).transcribe(wav(30), "mic", language="en")

    assert [(s.start_ms, s.end_ms) for s in result.segments] == [(21_000, 22_000), (21_000, 23_000)]


def test_empty_chunks_are_dropped_and_none_chunks_are_handled(wav):
    pipeline = FakePipeline(chunks=[[chunk(0, 1, "  "), chunk(1, 2, "ok")], None])
    result = make(Factory(pipeline), [(0.0, 2.0), (20.0, 22.0)]).transcribe(wav(30), "mic", language="en")

    assert [s.text for s in result.segments] == ["ok"]


def test_no_speech_found_returns_no_segments_without_loading_the_model(wav):
    factory = Factory()
    progress = []
    result = make(factory, []).transcribe(wav(), "mic", on_progress=progress.append)

    assert result.segments == []
    assert result.language == "en"
    assert factory.calls == []
    assert progress == [1.0]


def test_silent_track_returns_no_segments_without_running_detection_or_the_model(wav):
    factory = Factory()

    def no_vad(audio):
        raise AssertionError("voice detection must not run on a silent track")

    transcriber = OpenVinoTranscriber(
        Settings(default_language="no"),
        pipeline_factory=factory,
        speech_regions=no_vad,
        resolve_model=lambda name, revision, on_progress=None: name,
    )
    progress = []
    result = transcriber.transcribe(wav(silent=True), "system", on_progress=progress.append)

    assert result.segments == []
    assert result.language == "no"
    assert progress == [1.0]
    assert factory.calls == []
    assert transcriber.detect_meeting_language([wav(silent=True, name="s.wav")]) == "no"


def test_empty_track_returns_no_segments(wav):
    factory = Factory()
    result = make(factory).transcribe(wav(seconds=0), "mic", language="en")

    assert result.segments == []
    assert factory.calls == []


def test_wrong_sample_rate_and_stereo_are_rejected(wav):
    with pytest.raises(AudioFormatError, match="44100 Hz"):
        make(Factory()).transcribe(wav(rate=44_100), "mic", language="en")
    with pytest.raises(AudioFormatError, match="2 channels"):
        make(Factory()).transcribe(wav(channels=2), "mic", language="en")


def test_given_language_is_passed_as_a_token_without_detection(wav):
    pipeline = FakePipeline()
    result = make(Factory(pipeline)).transcribe(wav(), "mic", language="nb")

    assert pipeline.detect_calls == []
    assert result.language == "no"
    _, kwargs = pipeline.calls[0]
    assert kwargs == {
        "language": "<|no|>",
        "task": "transcribe",
        "return_timestamps": True,
        "word_timestamps": True,
    }


def test_missing_language_is_detected_then_used(wav):
    pipeline = FakePipeline(languages=["de"])
    result = make(Factory(pipeline)).transcribe(wav(), "mic")

    assert len(pipeline.detect_calls) == 1
    assert result.language == "de"
    assert pipeline.calls[0][1]["language"] == "<|de|>"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("en", "en"),
        ("<|en|>", "en"),
        ("no", "no"),
        ("<|nb|>", "no"),
        ("NN", "no"),
        (" <|de|> ", "de"),
        ("", ""),
    ],
)
def test_language_formats_are_normalised(raw, expected):
    assert language_code(raw) == expected


def test_meeting_language_is_the_one_with_most_speech_across_tracks(wav):
    pipeline = FakePipeline(languages=["en", "no", "no"])
    regions = [(0.0, 10.0), (40.0, 50.0)]
    transcriber = make(Factory(pipeline), regions)

    assert transcriber.detect_meeting_language([wav(60, name="one.wav"), wav(60, name="two.wav")]) == "no"
    assert len(pipeline.detect_calls) == 4


def test_detection_reads_at_most_three_windows_per_track_with_one_token(wav):
    pipeline = FakePipeline(languages=["en"])
    regions = [(i * 10.0, i * 10.0 + 2.0) for i in range(6)]
    make(Factory(pipeline), regions).detect_meeting_language([wav(70)])

    assert len(pipeline.detect_calls) == 3
    assert all(kwargs["max_new_tokens"] == 1 for _, kwargs in pipeline.detect_calls)
    # One token with word times can end the process inside the engine.
    assert not any(kwargs["word_timestamps"] for _, kwargs in pipeline.detect_calls)


def test_detection_ends_once_two_long_windows_agree(wav):
    regions = [(0.0, 10.0), (20.0, 30.0), (40.0, 50.0)]
    agreeing, split = FakePipeline(languages=["no"]), FakePipeline(languages=["no", "en", "no"])

    # Two tracks, so each is heard once.
    paths = [wav(60, name="one.wav"), wav(60, name="two.wav")]
    assert make(Factory(agreeing), regions).detect_meeting_language(paths) == "no"
    assert len(agreeing.detect_calls) == 2
    assert make(Factory(split), regions).detect_meeting_language(paths) == "no"
    assert len(split.detect_calls) == 6


def test_the_halves_of_a_stretch_tell_whether_a_new_language_was_a_guess(wav):
    path, regions = wav(20), [(0.0, 20.0)]
    usual, sure, guess = (FakePipeline(languages=heard) for heard in (["no"], ["sv"], ["sv", "no", "en"]))

    assert make(Factory(usual), regions).detect_meeting_language([path], ["no"]) == "no"
    assert len(usual.detect_calls) == 1
    assert make(Factory(sure), regions).detect_meeting_language([path], ["no"]) == "sv"
    assert make(Factory(guess), regions).detect_meeting_language([path], ["no"]) == "no"
    assert [n for n, _ in guess.detect_calls] == [20 * RATE, 10 * RATE, 10 * RATE]


def test_the_language_takes_few_passes_of_the_model():
    def passes(heard, seconds, *args, **kwargs):
        pipeline = FakePipeline(languages=heard)
        apart = [(i * 40.0, i * 40.0 + 20) for i in range(round(seconds / 40))]
        transcriber = make(Factory(pipeline), apart)
        transcriber.live_language([(sound(seconds), 1.0)] * 2, 0, *args, **kwargs)
        return len(pipeline.detect_calls)

    # An expected language, another one that is sure, and one that is different each time.
    assert passes(["no"], 120, ["no"]) == 2
    assert passes(["en"], 120, ["no"]) == 3
    assert passes(["no", "sv", "da", "en", "is", "ko"], 120, ["de"]) == 6
    # A slow PC that is recording has no time for more than it takes for two to agree.
    assert passes(["en"], 120, ["no"], slow_pass_s=0.0) == 2
    assert passes(["en"], 120, ["no"], slow_pass_s=60.0) == 3
    # Nor for the halves of the only stretch.
    assert passes(["sv", "no", "en"], 40, ["no"], slow_pass_s=0.0) == 2


def test_a_first_guess_in_a_new_language_is_not_taken_for_granted():
    apart = [(0.0, 20.0), (30.0, 50.0), (60.0, 80.0)]
    for known, passes in (["no"], 3), (["sv"], 2), ([], 2):
        pipeline = FakePipeline(languages=["sv"])
        transcriber = make(Factory(pipeline), apart)
        assert transcriber.live_language([(sound(90), 1.0)], 0, known, "sv") == "sv"
        assert len(pipeline.detect_calls) == passes


def test_the_language_is_heard_in_all_parts_of_a_track():
    audio = np.concatenate([np.full(RATE, i / 100, dtype=np.float32) for i in range(100)])
    windows = [(0.0, 3.0), (10.0, 14.0), (20.0, 22.0), (40.0, 49.0), (60.0, 62.0), (70.0, 95.0)]
    heard = detection_samples(audio, windows)
    assert [(round(float(a[0]) * 100), seconds) for a, seconds in heard] == [(10, 4.0), (40, 9.0), (70, 25.0)]
    assert detection_samples(audio, []) == []


def test_speech_found_while_detecting_is_used_again_for_the_same_file_only(wav):
    looked = []
    transcriber = make(Factory())
    transcriber.model_presence = lambda: ModelPresence(present=True)
    transcriber._speech_regions = lambda audio: looked.append(len(audio)) or [(0.0, 2.0)]
    mic, other = wav(4, name="mic.wav"), wav(5, name="other.wav")
    transcriber.detect_meeting_language([mic])
    transcriber.transcribe(mic, "mic", language="en")
    assert len(looked) == 1
    transcriber.transcribe(other, "system", language="en")
    transcriber.transcribe(mic, "mic", language="en")
    assert len(looked) == 3


def test_detection_hears_at_most_30_s_of_a_long_stretch_of_speech(wav):
    pipeline = FakePipeline(chunks=[[chunk(0, 75, "one")]], languages=["en"])
    transcriber = make(Factory(pipeline), [(0.0, 75.0)])

    result = transcriber.transcribe(wav(80), "mic")

    # The whole of it, and each half.
    assert [n for n, _ in pipeline.detect_calls] == [30 * RATE, 15 * RATE, 15 * RATE]
    assert [n for n, _ in pipeline.calls] == [75 * RATE]
    assert result.language == "en"


def test_detection_without_speech_falls_back_to_the_default_language(wav):
    factory = Factory()
    transcriber = make(factory, [], default_language="no")

    assert transcriber.detect_meeting_language([wav()]) == "no"
    assert factory.calls == []


def test_hotwords_are_passed_as_one_capped_string(wav):
    pipeline = FakePipeline()
    make(Factory(pipeline)).transcribe(wav(), "mic", language="en", hotwords=["RINF", " SHACL ", "", "rinf"])

    assert pipeline.calls[0][1]["hotwords"] == "RINF, SHACL"


def test_no_hotwords_leaves_the_argument_out(wav):
    pipeline = FakePipeline()
    make(Factory(pipeline)).transcribe(wav(), "mic", language="en", hotwords=[" "])

    assert "hotwords" not in pipeline.calls[0][1]


def test_progress_is_monotonic_and_ends_at_one(wav):
    pipeline = FakePipeline(
        chunks=[[chunk(0, 1, "a"), chunk(1, 2, "b")], [chunk(0, 1, "c")], [chunk(0, 0.5, "d")]]
    )
    regions = [(0.0, 2.0), (50.0, 52.0), (80.0, 81.0)]
    progress = []
    make(Factory(pipeline), regions).transcribe(wav(100), "mic", language="en", on_progress=progress.append)

    assert progress == sorted(progress)
    assert progress == [0.01, 0.02, 0.51, 0.805, 1.0]


def test_pipeline_is_loaded_once_and_reused(wav):
    factory = Factory()
    transcriber = make(factory)
    path = wav()
    transcriber.transcribe(path, "mic", language="en")
    transcriber.transcribe(path, "system")
    transcriber.detect_meeting_language([path])

    assert len(factory.calls) == 1
    assert factory.calls[0][:2] == ("resolved/OpenVINO/whisper-large-v3-turbo-int8-ov", "GPU")


def test_model_and_device_come_from_settings_and_the_cache_dir_is_used(wav, tmp_path):
    factory = Factory()
    cache = tmp_path / "cache"
    transcriber = make(factory, cache_dir=cache, openvino_model="local/model", openvino_device="GPU.1")
    transcriber.transcribe(wav(), "mic", language="en")

    folder = cache / compiled_folder_name()
    given = {"CACHE_DIR": str(folder), "CACHE_MODE": "OPTIMIZE_SIZE"}
    assert factory.calls == [("resolved/local/model", "GPU.1", given)]
    assert folder.is_dir()
    assert transcriber.device == "GPU.1"


def old_and_new_compiled(tmp_path):
    """The folder as an earlier version left it, with something in it that OpenVINO did not write."""
    cache = tmp_path / "openvino-cache"
    earlier = cache / "openvino-2020.1"
    earlier.mkdir(parents=True)
    old = [cache / "1.blob", cache / "2.cl_cache", cache / "3.onednn.cl_cache", earlier / "4.blob"]
    kept = [cache / "mine.txt", tmp_path / "meetingnotes.db", tmp_path / "5.blob"]
    for path in [*old, *kept]:
        path.write_bytes(b"x")
    return cache, old, kept


def test_what_an_earlier_version_compiled_goes_once_the_model_is_loaded(wav, tmp_path):
    cache, old, kept = old_and_new_compiled(tmp_path)
    seen = []

    class Compiling(Factory):
        def __call__(self, path, device, properties):
            seen.append(all(p.exists() for p in old))
            (Path(properties["CACHE_DIR"]) / "1.blob").write_bytes(b"new")
            return super().__call__(path, device, properties)

    make(Compiling(), cache_dir=cache).transcribe(wav(), "mic", language="en")

    assert seen == [True]
    assert not any(p.exists() for p in old) and not (cache / "openvino-2020.1").exists()
    assert all(p.exists() for p in kept)
    assert (cache / compiled_folder_name() / "1.blob").read_bytes() == b"new"


def test_what_an_earlier_version_compiled_stays_when_no_model_loads(wav, tmp_path):
    cache, old, _ = old_and_new_compiled(tmp_path)
    with pytest.raises(RuntimeError):
        make(Factory(fail_on={"GPU", "CPU"}), cache_dir=cache).transcribe(wav(), "mic", language="en")
    assert all(p.exists() for p in old)


def test_an_old_compiled_model_in_use_does_not_stop_the_transcript(wav, tmp_path, monkeypatch):
    cache, old, _ = old_and_new_compiled(tmp_path)
    unlink = Path.unlink

    def refuse(self, *args, **kwargs):
        if self == old[0]:
            raise PermissionError("in use")
        unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", refuse)
    make(Factory(), cache_dir=cache).transcribe(wav(), "mic", language="en")
    assert [p.exists() for p in old] == [True, False, False, False]

    monkeypatch.undo()
    make(Factory(), cache_dir=cache).transcribe(wav(), "mic", language="en")
    assert not old[0].exists()


@pytest.mark.parametrize("device", ["GPU", "CPU"])
def test_after_a_refused_instruction_the_processor_works_in_plain_numbers(wav, monkeypatch, device):
    def properties():
        factory = Factory(fail_on={"GPU"})
        make(factory, openvino_device=device).transcribe(wav(), "mic", language="en")
        return {name: given for _, name, given in factory.calls}

    monkeypatch.delenv(ENV_PLAIN_CPU, raising=False)
    assert properties()["CPU"] == {}
    monkeypatch.setenv(ENV_PLAIN_CPU, "1")
    now = properties()
    assert now.pop("CPU") == {"INFERENCE_PRECISION_HINT": "f32"}
    assert now == ({"GPU": {}} if device == "GPU" else {})


def test_device_that_fails_falls_back_to_cpu_and_logs_once(wav, caplog):
    factory = Factory(fail_on={"GPU"})
    transcriber = make(factory)
    with caplog.at_level(logging.WARNING):
        transcriber.transcribe(wav(), "mic", language="en")
        transcriber.transcribe(wav(), "system", language="en")

    assert [device for _, device, _ in factory.calls] == ["GPU", "CPU"]
    assert transcriber.device == "CPU"
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert "RuntimeError" in warnings[0].getMessage()
    assert "cannot compile" not in warnings[0].getMessage()


def test_cpu_failure_is_not_hidden(wav):
    factory = Factory(fail_on={"GPU", "CPU"})
    with pytest.raises(RuntimeError, match="CPU"):
        make(factory).transcribe(wav(), "mic", language="en")


def test_cpu_device_that_fails_is_not_retried(wav):
    factory = Factory(fail_on={"CPU"})
    with pytest.raises(RuntimeError):
        make(factory, openvino_device="CPU").transcribe(wav(), "mic", language="en")
    assert len(factory.calls) == 1


def test_missing_openvino_extra_is_a_clear_error_and_no_fallback(wav, monkeypatch):
    monkeypatch.setitem(sys.modules, "openvino_genai", None)
    transcriber = OpenVinoTranscriber(
        Settings(),
        speech_regions=lambda audio: [(0.0, 1.0)],
        resolve_model=lambda name, revision, on_progress=None: name,
    )
    with pytest.raises(TranscriberUnavailableError) as error:
        transcriber.transcribe(wav(), "mic", language="en")

    message = str(error.value)
    assert "uv sync --extra openvino" in message


def test_silero_frames_become_seconds_with_the_transcriber_options(monkeypatch):
    # Speech in frames 50-79 and 200-209 of 512 samples, a pause of 3.8 s between.
    probs = np.zeros(400, dtype=np.float32)
    probs[50:80] = probs[200:210] = 0.9
    monkeypatch.setattr(transcribe_openvino, "speech_probabilities", lambda audio: probs)

    regions = silero_regions(np.zeros(400 * 512, dtype=np.float32))

    # 400 ms of padding on each side.
    assert regions == [(1.2, 2.96), (6.0, 7.12)]


def test_missing_voice_detection_is_a_clear_error(monkeypatch):
    monkeypatch.setitem(sys.modules, "openvino", None)
    silero._compiled_model.cache_clear()
    try:
        with pytest.raises(TranscriberUnavailableError, match="uv sync --extra openvino"):
            silero_regions(np.zeros(RATE, dtype=np.float32))
    finally:
        silero._compiled_model.cache_clear()


class NotCached(Exception):
    pass


def model_folder(path, missing=()):
    path.mkdir(parents=True, exist_ok=True)
    for name in MODEL_FILES:
        if name not in missing:
            (path / name).write_bytes(b"x")
    return path


def fake_hub(monkeypatch, tmp_path, *, cached, cached_missing=(), download_error=None, download_missing=()):
    calls = []
    folder = tmp_path / "hub"

    def snapshot_download(name, revision=None, local_files_only=False):
        calls.append((name, revision, local_files_only))
        if local_files_only:
            if not cached:
                raise NotCached
            return str(model_folder(folder, cached_missing))
        if download_error:
            raise download_error
        return str(model_folder(folder, download_missing))

    errors = SimpleNamespace(LocalEntryNotFoundError=NotCached)
    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(snapshot_download=snapshot_download))
    monkeypatch.setitem(sys.modules, "huggingface_hub.errors", errors)
    return calls


def test_a_local_model_folder_is_used_as_is(tmp_path, monkeypatch):
    calls = fake_hub(monkeypatch, tmp_path, cached=False)
    folder = model_folder(tmp_path / "my-model")
    assert resolve_model_path(str(folder)) == str(folder)
    assert calls == []


def test_a_local_folder_missing_files_is_a_clear_error(tmp_path, monkeypatch):
    calls = fake_hub(monkeypatch, tmp_path, cached=False)
    folder = model_folder(tmp_path / "half", missing={"openvino_decoder_model.bin"})
    with pytest.raises(TranscriberUnavailableError, match="openvino_decoder_model.bin"):
        resolve_model_path(str(folder))
    assert calls == []


@pytest.mark.parametrize("value", ["absolute", "C:/models/whisper", "./whisper", "..x", "", "a/b/c"])
def test_a_local_folder_that_does_not_exist_is_an_error_without_a_download(tmp_path, monkeypatch, value):
    calls = fake_hub(monkeypatch, tmp_path, cached=True)
    monkeypatch.chdir(tmp_path)
    if value == "absolute":
        value = str(tmp_path / "models" / "whisper")
    with pytest.raises(TranscriberUnavailableError, match="openvino_model"):
        resolve_model_path(value)
    assert calls == []


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("OpenVINO/whisper-large-v3-turbo-int8-ov", True),
        ("org/model.v2", True),
        ("org_1/model", True),
        ("/abs/path", False),
        ("C:/models/x", False),
        ("models\\x", False),
        ("./x", False),
        (".hidden/x", False),
        ("org/..", False),
        ("a/b/c", False),
        ("model", False),
        ("org/", False),
    ],
)
def test_repo_id_shape(value, expected):
    assert is_repo_id(value) is expected


def test_an_existing_relative_folder_is_not_a_repo_id(tmp_path, monkeypatch):
    model_folder(tmp_path / "org" / "model")
    monkeypatch.chdir(tmp_path)
    assert is_repo_id("org/model") is False


def test_a_cached_model_is_not_downloaded_again(tmp_path, monkeypatch):
    calls = fake_hub(monkeypatch, tmp_path, cached=True)
    assert resolve_model_path("org/model", "abc123") == str(tmp_path / "hub")
    assert calls == [("org/model", "abc123", True)]


def test_a_model_not_in_the_cache_is_downloaded(tmp_path, monkeypatch):
    calls = fake_hub(monkeypatch, tmp_path, cached=False)
    assert resolve_model_path("org/model", " ") == str(tmp_path / "hub")
    assert calls == [("org/model", None, True), ("org/model", None, False)]


def test_an_incomplete_cached_snapshot_is_downloaded_again(tmp_path, monkeypatch):
    calls = fake_hub(monkeypatch, tmp_path, cached=True, cached_missing={"openvino_encoder_model.bin"})
    assert resolve_model_path("org/model", "abc") == str(tmp_path / "hub")
    assert [local for _, _, local in calls] == [True, False]


def test_a_failed_download_names_the_repo_and_hides_the_hub_error(tmp_path, monkeypatch, caplog):
    fake_hub(monkeypatch, tmp_path, cached=False, download_error=OSError("C:/Users/someone/.cache"))
    with pytest.raises(TranscriberUnavailableError) as error:
        resolve_model_path("org/model", "abc")
    message = str(error.value)
    assert "org/model at abc" in message
    # The kind of error is for the log only.
    assert "OSError" not in message and "OSError" in caplog.text
    assert "someone" not in message and "someone" not in caplog.text


def test_a_download_that_is_not_an_openvino_model_is_an_error(tmp_path, monkeypatch):
    fake_hub(monkeypatch, tmp_path, cached=False, download_missing={"openvino_tokenizer.xml"})
    with pytest.raises(TranscriberUnavailableError, match="org/model.*openvino_tokenizer.xml"):
        resolve_model_path("org/model")


def test_the_model_revision_comes_from_settings(wav):
    seen = []
    transcriber = OpenVinoTranscriber(
        Settings(openvino_model="org/model", openvino_model_revision="abc"),
        pipeline_factory=Factory(),
        speech_regions=lambda audio: [(0.0, 1.0)],
        resolve_model=lambda name, revision, on_progress=None: seen.append((name, revision)) or "path",
    )
    transcriber.transcribe(wav(), "mic", language="en")
    assert seen == [("org/model", "abc")]


def test_the_default_model_is_pinned_to_a_commit():
    assert re.fullmatch(r"[0-9a-f]{40}", Settings().openvino_model_revision)


def test_openvino_is_not_imported():
    assert "openvino_genai" not in sys.modules


def test_the_app_transcribes_with_openvino(tmp_path):
    transcriber = app.make_transcriber(Settings(), tmp_path)

    assert isinstance(transcriber, OpenVinoTranscriber)
    assert transcriber._cache_dir == tmp_path / app.OPENVINO_CACHE_NAME


class BrokenPipeline(FakePipeline):
    """Fails `failures` calls (or only calls with hotwords), then answers. A window that fails is tried
    again without word times, so it takes two."""

    def __init__(self, failures=2, *, only_with_hotwords=False, **kwargs):
        super().__init__(**kwargs)
        self.failures = failures
        self.only_with_hotwords = only_with_hotwords
        self.attempts = []

    def generate(self, audio, **kwargs):
        self.attempts.append(dict(kwargs))
        if self.failures and (not self.only_with_hotwords or "hotwords" in kwargs):
            self.failures -= 1
            raise RuntimeError("device lost, see C:/driver/dump")
        return super().generate(audio, **kwargs)


class DeviceFactory:
    def __init__(self, **pipelines):
        self.pipelines = pipelines
        self.calls = []

    def __call__(self, path, device, properties):
        self.calls.append(device)
        return self.pipelines[device]


def test_a_failed_run_on_the_gpu_redoes_the_window_on_cpu_and_logs_once(wav, caplog):
    gpu = BrokenPipeline(failures=5)
    cpu = FakePipeline(chunks=[[chunk(0.0, 1.0, "a")], [chunk(0.0, 1.0, "b")]])
    factory = DeviceFactory(GPU=gpu, CPU=cpu)
    transcriber = make(factory, [(0.0, 2.0), (20.0, 22.0)])
    with caplog.at_level(logging.WARNING):
        result = transcriber.transcribe(wav(30), "mic", language="en")

    assert [s.text for s in result.segments] == ["a", "b"]
    assert factory.calls == ["GPU", "CPU"]
    assert len(gpu.attempts) == 2
    assert transcriber.device == "CPU"
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert "RuntimeError" in warnings[0] and "driver" not in warnings[0]


def said(text, start, end):
    return SimpleNamespace(word=text, start_ts=start, end_ts=end)


class TimingPipeline(FakePipeline):
    """Gives words with their times, or refuses to."""

    def __init__(self, words=(), *, refuses=False, **kwargs):
        super().__init__(**kwargs)
        self.words = list(words)
        self.refuses = refuses
        self.asked = []

    def generate(self, audio, **kwargs):
        self.asked.append("word_timestamps" in kwargs)
        if self.refuses and "word_timestamps" in kwargs:
            raise RuntimeError("no alignment heads")
        answer = super().generate(audio, **kwargs)
        if "word_timestamps" in kwargs:
            answer.words = self.words
        return answer


@pytest.mark.parametrize("samples", [480_160, 480_256, 480_319, 960_160, 1_440_256])
def test_a_stretch_never_leaves_the_model_half_a_step(wav, samples):
    # With 160 to 319 samples left after 30 s, or after a later pass, the real pipeline ends the process.
    pipeline = TimingPipeline(chunks=[[chunk(0.0, 1.0, " Yes")]])
    make(Factory(pipeline), [(1.0, 1.0 + samples / 16_000)]).transcribe(wav(95), "mic", language="en")

    [(heard, _)] = pipeline.calls
    assert heard % 320 == 0
    assert 0 <= samples - heard < 320


def long_stretch(wav, last_word, *, end=62.0, last_line=61.98, seconds=70):
    pipeline = TimingPipeline(
        words=[said(" Yes", 0.1, 0.4), last_word],
        chunks=[[chunk(0.0, 1.0, " Yes"), chunk(last_line, 90.0, last_word.word)]],
    )
    found = make(Factory(pipeline), [(0.0, end)]).transcribe(wav(seconds), "mic", language="en")
    return [line.text for line in found.segments]


@pytest.mark.parametrize("start", [61.98, 61.7])
def test_a_line_made_up_for_the_silence_behind_the_last_word_is_left_out(wav, caplog, start):
    caplog.set_level(logging.INFO)
    assert long_stretch(wav, said(" Thanks.", start, 61.98)) == ["Yes"]
    assert caplog.text.count("after the last word") == 1
    assert "Thanks" not in caplog.text


def test_a_last_word_stays_when_the_recording_ends_with_it(wav):
    # Then there is no silence behind it.
    assert long_stretch(wav, said(" Bye.", 61.7, 61.98), seconds=62) == ["Yes", "Bye."]
    assert long_stretch(wav, said(" Thanks.", 61.98, 61.98), seconds=62) == ["Yes"]


def test_a_last_word_stays_when_only_its_line_is_said_to_start_late(wav):
    assert long_stretch(wav, said(" Exactly.", 61.23, 61.47)) == ["Yes", "Exactly."]


def test_a_last_word_stays_in_a_stretch_that_the_model_hears_in_one_go(wav):
    # As while recording, where a stretch can end in the middle of a sentence.
    assert long_stretch(wav, said(" And", 29.8, 30.0), end=30.0, last_line=29.8) == ["Yes", "And"]


def test_lines_know_when_each_of_their_words_was_said(wav):
    pipeline = TimingPipeline(
        words=[said(" Yes", 0.1, 0.4), said(" please.", 0.5, 0.9), said(" Good", 1.2, 9.0)],
        chunks=[[chunk(0.0, 1.0, " Yes please."), chunk(1.0, 2.0, " Good")]],
    )
    lines = make(Factory(pipeline), [(10.0, 12.0)]).transcribe(wav(15), "mic", language="en").segments

    assert [words_of(line) for line in lines] == [
        [Word(3, 10_100, 10_400), Word(11, 10_500, 10_900)],
        # Never past the end of the speech.
        [Word(4, 11_500, 12_000)],
    ]


@pytest.mark.parametrize(
    ("first", "start_ms"),
    [
        # Seconds of noise before the talk: the model counts them as part of the first word.
        ((0.0, 5.4), 14_900),
        # Here only the line is said to start early.
        ((5.2, 5.4), 15_200),
        # A short lead stays as the model has it, and so does a time that cannot be right.
        ((0.0, 1.5), 10_000),
        ((8.2, 8.4), 10_000),
    ],
)
def test_a_line_starts_where_its_first_word_is_said(wav, first, start_ms):
    pipeline = TimingPipeline(
        words=[said(" Then", *first), said(" Sunday.", first[1], first[1] + 0.6), said(" Yes.", 8.0, 8.4)],
        chunks=[[chunk(0.0, 7.0, " Then Sunday."), chunk(8.0, 9.0, " Yes.")]],
    )
    lines = make(Factory(pipeline), [(10.0, 19.0)]).transcribe(wav(25), "mic", language="en").segments

    assert [(line.start_ms, line.end_ms) for line in lines] == [(start_ms, 17_000), (18_000, 19_000)]
    end_ms = 10_000 + round(first[1] * 1000)
    assert words_of(lines[0])[0] == Word(4, max(10_000 + round(first[0] * 1000), end_ms - 500), end_ms)


def test_a_rest_of_a_track_has_its_word_times_on_the_whole_track(wav):
    pipeline = TimingPipeline(words=[said("Yes", 0.1, 0.4)], chunks=[[chunk(0.0, 1.0, "Yes")]])
    transcriber = make(Factory(pipeline), [(1.0, 3.0)])
    [line] = transcriber.transcribe(wav(15), "mic", language="en", start_s=10.0).segments

    assert words_of(line) == [Word(3, 11_100, 11_400)]


def test_a_model_without_word_times_still_transcribes_and_is_asked_three_times_a_track(wav, caplog):
    pipeline = TimingPipeline(refuses=True, chunks=[[chunk(0, 1, text)] for text in "abcd"])
    transcriber = make(Factory(pipeline), [(0.0, 2.0), (20.0, 22.0), (40.0, 42.0), (60.0, 62.0)])
    with caplog.at_level(logging.WARNING):
        result = transcriber.transcribe(wav(70), "mic", language="en")
        transcriber.transcribe(wav(70), "system", language="en")

    assert [(s.text, words_of(s)) for s in result.segments] == [(text, []) for text in "abcd"]
    assert pipeline.asked == 2 * [*3 * [True, False], False]
    assert transcriber.device == "GPU"
    assert len(caplog.records) == 2 and "alignment" not in caplog.text


@pytest.mark.parametrize("device", ["GPU", "CPU"])
def test_one_window_that_fails_with_word_times_goes_without_them(wav, device):
    class Picky(TimingPipeline):
        def generate(self, audio, **kwargs):
            self.refuses = len(self.calls) == 1
            return super().generate(audio, **kwargs)

    pipeline = Picky(words=[said("a", 0.1, 0.4)], chunks=[[chunk(0, 1, "a")]] * 3)
    regions = [(0.0, 2.0), (10.0, 12.0), (20.0, 22.0)]
    transcriber = make(DeviceFactory(**{device: pipeline}), regions, openvino_device=device)
    result = transcriber.transcribe(wav(30), "mic", language="en")

    assert [bool(words_of(s)) for s in result.segments] == [True, False, True]
    assert pipeline.asked == [True, True, False, True]
    assert transcriber.device == device


def test_a_failure_after_word_times_worked_is_the_devices(wav):
    class Lost(TimingPipeline):
        def generate(self, audio, **kwargs):
            if self.calls:
                self.asked.append("lost")
                raise RuntimeError("device lost")
            return super().generate(audio, **kwargs)

    gpu = Lost(chunks=[[chunk(0, 1, "a")]])
    cpu = TimingPipeline(chunks=[[chunk(0, 1, "b")]])
    factory = DeviceFactory(GPU=gpu, CPU=cpu)
    result = make(factory, [(0.0, 2.0), (20.0, 22.0)]).transcribe(wav(30), "mic", language="en")

    assert [s.text for s in result.segments] == ["a", "b"]
    assert gpu.asked == [True, "lost", "lost"]
    assert cpu.asked == [True]


def test_after_a_failed_run_the_next_call_tries_the_configured_device_again(wav):
    gpu = BrokenPipeline()
    factory = DeviceFactory(GPU=gpu, CPU=FakePipeline())
    transcriber = make(factory)
    transcriber.transcribe(wav(), "mic", language="en")
    transcriber.transcribe(wav(), "system", language="en")

    assert factory.calls == ["GPU", "CPU", "GPU"]
    assert transcriber.device == "GPU"


def test_a_failed_run_on_cpu_raises_and_the_pipeline_is_not_reused(wav):
    cpu = BrokenPipeline()
    factory = DeviceFactory(CPU=cpu)
    transcriber = make(factory, openvino_device="CPU")
    with pytest.raises(RuntimeError):
        transcriber.transcribe(wav(), "mic", language="en")
    transcriber.transcribe(wav(), "mic", language="en")

    assert factory.calls == ["CPU", "CPU"]


def test_when_the_cpu_retry_fails_too_the_error_is_raised(wav):
    factory = DeviceFactory(GPU=BrokenPipeline(), CPU=BrokenPipeline())
    transcriber = make(factory)
    with pytest.raises(RuntimeError):
        transcriber.transcribe(wav(), "mic", language="en")
    assert transcriber._pipe is None


def test_detection_failure_falls_back_to_cpu_too(wav):
    factory = DeviceFactory(GPU=BrokenPipeline(failures=1), CPU=FakePipeline(languages=["no"]))
    assert make(factory).detect_meeting_language([wav()]) == "no"
    assert factory.calls == ["GPU", "CPU"]


def test_a_word_list_the_model_refuses_is_dropped_for_the_rest_of_the_track(wav, caplog):
    pipeline = BrokenPipeline(
        only_with_hotwords=True, chunks=[[chunk(0, 1, "a")], [chunk(0, 1, "b")]]
    )
    factory = Factory(pipeline)
    with caplog.at_level(logging.WARNING):
        result = make(factory, [(0.0, 2.0), (20.0, 22.0)]).transcribe(
            wav(30), "mic", language="en", hotwords=["RINF"]
        )

    assert [s.text for s in result.segments] == ["a", "b"]
    assert ["hotwords" in a for a in pipeline.attempts] == [True, True, False, False]
    assert len(factory.calls) == 1
    assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == 1


def test_hotwords_are_capped_by_tokens_keeping_the_first_whole_words(wav):
    pipeline = FakePipeline()
    words = [f"two words{i}" for i in range(100)]
    make(Factory(pipeline)).transcribe(wav(), "mic", language="en", hotwords=words)

    sent = pipeline.calls[0][1]["hotwords"].split(", ")
    assert sent == words[: len(sent)]
    assert len(sent) == 75


def test_a_window_stuck_in_a_loop_with_hotwords_is_redone_without_them(wav):
    loop = ", ".join(["Term1"] * 60)
    pipeline = FakePipeline(chunks=[[chunk(0, 1, "fine"), chunk(1, -1.0, loop)], [chunk(0, 1, "clean")]])
    result = make(Factory(pipeline)).transcribe(wav(), "mic", language="en", hotwords=["Term1"])

    assert [s.text for s in result.segments] == ["clean"]
    assert "hotwords" in pipeline.calls[0][1]
    assert "hotwords" not in pipeline.calls[1][1]


@pytest.mark.parametrize(
    ("answers", "written", "lists"),
    [
        # Talk under loud music: with the list turned around the answer is another one.
        (["API, KPI", "The", "Okay, are you ready?"], ["Okay, are you ready?"], [LIST, TURNED, None]),
        (["API, KPI", "Kari Nordmann, KPI, API, umbrella", "So."], ["So."], [LIST, TURNED, None]),
        (["API", "Kari Nordmann, KPI, API", "So."], ["So."], [LIST, TURNED, None]),
        (["KPI", "umbrella", ""], [], [LIST, TURNED, None]),
        (["KPI", "The KPI is late.", "The KPI is late."], ["The KPI is late."], [LIST, TURNED, None]),
        # One of the two was said.
        (["Kari Nordmann, KPI", "Kari Nordmann?", "Kari Nordman?"], ["Kari Nordman?"], [LIST, TURNED, None]),
        # Really said alone.
        (["KPI.", " kpi"], ["KPI."], [LIST, TURNED]),
        (["Kari Nordmann?", "Kari. Nordmann!"], ["Kari Nordmann?"], [LIST, TURNED]),
        # Not only listed words, so there is nothing to check. Only dots are left out later (#255).
        (["The API is slow."], ["The API is slow."], [LIST]),
        (["..."], [], [LIST]),
    ],
)
def test_a_line_of_only_listed_words_stays_when_it_was_said(wav, answers, written, lists):
    pipeline = FakePipeline(chunks=[[chunk(0, 1, answer)] for answer in answers])
    words = LIST.split(", ")
    result = make(Factory(pipeline)).transcribe(wav(), "mic", language="en", hotwords=words)

    assert [s.text for s in result.segments] == written
    assert [kwargs.get("hotwords") for _, kwargs in pipeline.calls] == lists


def test_only_the_stretch_of_a_doubtful_line_is_written_again(wav):
    """The rest of a long window keeps its text, a listed word that was said between other lines too."""
    window = [
        chunk(0, 9, "Which one?"),
        chunk(10, 10.4, "KPI."),
        chunk(11, 20, "Not the API."),
        chunk(22, 23, "API"),
        chunk(23, 24, "API, KPI"),
        chunk(40, 50, "Bye."),
    ]
    first_again = [chunk(0, 5, "Which one?"), chunk(5, 6, "KPI"), chunk(6, 12, "Not the API.")]
    second_again = [chunk(0, 5, "The API."), chunk(5, 20, "KPI, API, umbrella"), chunk(25, 30, "Bye.")]
    talk = [chunk(1, 4, "What about"), chunk(5, 9, "the budget?")]
    pipeline = FakePipeline(chunks=[window, first_again, second_again, talk])
    words = LIST.split(", ")
    result = make(Factory(pipeline), [(5.0, 55.0)]).transcribe(wav(60), "mic", language="en", hotwords=words)

    assert [(s.start_ms, s.end_ms, s.text) for s in result.segments] == [
        (5_000, 14_000, "Which one?"),
        (15_000, 15_400, "KPI."),
        (16_000, 25_000, "Not the API."),
        (26_000, 29_000, "What about"),
        (30_000, 34_000, "the budget?"),
        (45_000, 55_000, "Bye."),
    ]
    # The check listens wider than from the line before to the line after, and only that is written again.
    assert [samples / RATE for samples, _ in pipeline.calls] == [50, 12, 30, 20]


@pytest.mark.parametrize(
    ("again", "written"),
    [
        # Said, and in one line with the end of the line before or the start of the line after.
        (["The KPI is late. KPI.", "Okay."], ["The KPI is late.", "KPI.", "Okay."]),
        (["The KPI is late.", "KPI, okay."], ["The KPI is late.", "KPI.", "Okay."]),
        # The line before has the word, but nobody said it a second time.
        (["The KPI is late.", "Okay."], ["The KPI is late.", "Yes.", "Okay."]),
        (["The KPI is late. The KPI is here.", "Okay."], ["The KPI is late.", "Yes.", "Okay."]),
        (["The KPI is late. KPI, umbrella, and the"], ["The KPI is late.", "Yes.", "Okay."]),
    ],
)
def test_a_listed_word_next_to_other_talk(wav, again, written):
    window = [chunk(0, 4, "The KPI is late."), chunk(4, 8, "KPI."), chunk(8, 10, "Okay.")]
    answers = [window, [chunk(at, at + 1, text) for at, text in enumerate(again)], [chunk(0, 1, "Yes.")]]
    transcriber = make(Factory(FakePipeline(chunks=answers)), [(0.0, 10.0)])
    result = transcriber.transcribe(wav(12), "mic", language="en", hotwords=["API", "KPI"])
    assert [s.text for s in result.segments] == written


def test_the_lines_after_a_doubtful_line_without_an_end_are_not_written_twice(wav):
    window = [chunk(0, 9, "Which one?"), chunk(10, -1.0, "API, KPI"), chunk(40, 50, "Bye.")]
    pipeline = FakePipeline(chunks=[window, [chunk(0, 1, "The")], [chunk(0, 5, "The budget.")]])
    transcriber = make(Factory(pipeline), [(0.0, 50.0)])
    result = transcriber.transcribe(wav(60), "mic", language="en", hotwords=["API", "KPI"])

    assert [s.text for s in result.segments] == ["Which one?", "The budget.", "Bye."]
    assert [samples / RATE for samples, _ in pipeline.calls] == [50, 41, 31]


def test_lines_written_again_and_the_ones_around_them_have_their_word_times(wav):
    class OneWordLines(FakePipeline):
        def generate(self, audio, **kwargs):
            answer = super().generate(audio, **kwargs)
            answer.words = [said(line.text, line.end_ts - 0.5, line.end_ts) for line in answer.chunks]
            return answer

    window = [chunk(0, 4, "Hi"), chunk(4, 8, "KPI"), chunk(8, 10, "Okay")]
    pipeline = OneWordLines(chunks=[window, [chunk(0, 1, "The")], [chunk(1, 2, "Yes")]])
    transcriber = make(Factory(pipeline), [(10.0, 20.0)])
    lines = transcriber.transcribe(wav(30), "mic", language="en", hotwords=["API", "KPI"]).segments

    assert [words_of(line) for line in lines] == [
        [Word(2, 13_500, 14_000)],
        [Word(3, 15_500, 16_000)],
        [Word(4, 19_500, 20_000)],
    ]


def test_next_to_no_sound_is_not_looked_at(wav):
    pipeline = FakePipeline(chunks=[[chunk(0, 2, "Our"), chunk(2, 2, "KPI"), chunk(2.4, 5, "plan")]])
    transcriber = make(Factory(pipeline), [(0.0, 5.0)])
    result = transcriber.transcribe(wav(10), "mic", language="en", hotwords=["API", "KPI"])
    assert [s.text for s in result.segments] == ["Our", "KPI", "plan"]
    assert len(pipeline.calls) == 1


def test_only_so_many_lines_of_a_window_are_checked(wav):
    window = [chunk(at, at + 5, "a" if at % 10 else "KPI") for at in range(0, 80, 5)]
    pipeline = FakePipeline(chunks=[window, *[[chunk(0, 1, "b")]] * 20])
    transcriber = make(Factory(pipeline), [(0.0, 80.0)])
    result = transcriber.transcribe(wav(90), "mic", language="en", hotwords=["API", "KPI"])
    assert [s.text for s in result.segments] == ["b", "a"] * 5 + ["KPI", "a"] * 3
    assert len(pipeline.calls) == 1 + 2 * 5


def test_live_text_with_a_line_over_and_over_is_heard_again():
    pipeline = FakePipeline(chunks=[lines(*["Umbrella"] * 6), lines("The numbers are in now.")])
    transcriber = make(Factory(pipeline), [(2.0, 8.0), (15.0, 16.0)])
    piece = transcriber.transcribe_next(sound(20), "mic", language="en")
    assert [s.text for s in piece.segments] == ["Umbrella", "The numbers are in now."]


def test_live_text_of_only_listed_words_is_checked_too():
    answers = ("API, KPI", "The", "Okay, ready?")
    pipeline = FakePipeline(chunks=[[chunk(0, 1, answer)] for answer in answers])
    transcriber = make(Factory(pipeline), [(0.0, 2.0)])
    audio = np.full(10 * RATE, 0.1, dtype=np.float32)
    piece = transcriber.transcribe_next(audio, "mic", language="en", hotwords=["API", "KPI"])

    assert [s.text for s in piece.segments] == ["Okay, ready?"]


def test_accents_written_in_two_ways_are_the_same_word():
    assert only_listed_words("Årsm\u00f8te", "A\u030arsm\u00f8te, KPI")


def lines(*texts, start=0.0):
    """One second for each line."""
    return [chunk(start + i, start + i + 1, text) for i, text in enumerate(texts)]


@pytest.mark.parametrize("words", [[], ["KPI"]])
def test_a_line_over_and_over_is_heard_again_from_its_first_repeat(wav, words):
    stuck = lines("So.", "Umbrella!", *[" umbrella"] * 5, "The KPI is late.", "Bye.")
    pipeline = FakePipeline(chunks=[stuck, lines("The numbers are in.", "Good for us.")])
    transcriber = make(Factory(pipeline), [(20.0, 30.0)])
    result = transcriber.transcribe(wav(40), "mic", language="en", hotwords=words)
    assert [(s.start_ms, s.text) for s in result.segments] == [
        (20_000, "So."),
        (21_000, "Umbrella!"),
        (22_000, "The numbers are in."),
        (23_000, "Good for us."),
        # What came after the repeats was right.
        (27_000, "The KPI is late."),
        (28_000, "Bye."),
    ]
    assert [n for n, _ in pipeline.calls] == [10 * RATE, 5 * RATE]
    assert "hotwords" not in pipeline.calls[1][1]


def test_a_model_that_is_stuck_to_the_end_is_heard_to_the_end(wav):
    stuck = [*lines(*["Umbrella"] * 6), chunk(5.8, 6.0, "Thank you.")]
    pipeline = FakePipeline(chunks=[stuck, lines("The numbers are in now.")])
    result = make(Factory(pipeline), [(0.0, 6.0)]).transcribe(wav(6), "mic", language="en")
    assert [s.text for s in result.segments] == ["Umbrella", "The numbers are in now."]
    assert [n for n, _ in pipeline.calls] == [6 * RATE, 5 * RATE]


@pytest.mark.parametrize(
    "again",
    [
        [],
        ["No."],
        ["No."] * 5,
        ["Now it is."],
        ["He said no to all of us."] * 4,
        ["It is a part of" + " the one that is a part of" * 12],
        # The next line, a little before its time.
        ["No.", "Okay, then we go on."],
        ["Undertekster av Amara.org-samfunnet"],
    ],
    ids=str,
)
def test_a_line_that_somebody_says_many_times_stays(wav, again):
    pipeline = FakePipeline(chunks=[lines("Why?", *["No."] * 6, "Okay, then we go on."), lines(*again)])
    result = make(Factory(pipeline), [(0.0, 10.0)]).transcribe(wav(10), "mic", language="en")
    assert [s.text for s in result.segments] == ["Why?", *["No."] * 6, "Okay, then we go on."]
    assert len(pipeline.calls) == 2


def test_only_a_line_that_comes_too_often_is_heard_again(wav):
    three = lines("No.", "No.", "No.", "Why?")
    at_the_end = [chunk(0, 5.8, "Thank you."), *[chunk(5.8, 6.0, "Thank you.")] * 5]
    pipeline = FakePipeline(chunks=[three, at_the_end])
    result = make(Factory(pipeline), [(0.0, 6.0), (20.0, 26.0)]).transcribe(wav(40), "mic", language="en")
    assert len(result.segments) == 10 and len(pipeline.calls) == 2


def test_repeats_that_begin_with_the_line_before_them_are_of_the_same_sound(wav):
    pipeline = FakePipeline(chunks=[[chunk(1, 1, "Umbrella")] * 5, lines("The numbers are in now.")])
    result = make(Factory(pipeline), [(0.0, 6.0)]).transcribe(wav(6), "mic", language="en")
    assert [(s.start_ms, s.text) for s in result.segments] == [(1000, "The numbers are in now.")]


def test_a_long_talk_is_not_heard_again_for_ever(wav):
    said = [text for part in "abcdefgh" for text in [part] * 4]
    pipeline = FakePipeline(chunks=[lines(*said), *[lines("Well, so it is then.")] * 8])
    make(Factory(pipeline), [(0.0, 32.0)]).transcribe(wav(32), "mic", language="en")
    assert len(pipeline.calls) == 1 + transcribe_openvino.MAX_CHECKS


def test_a_line_without_an_end_runs_to_the_window_end(wav):
    pipeline = FakePipeline(chunks=[[chunk(0.5, -1.0, "We start on")]])
    result = make(Factory(pipeline), [(3.0, 5.0)]).transcribe(wav(10), "mic", language="en")
    assert [(s.start_ms, s.end_ms) for s in result.segments] == [(3_500, 5_000)]


# As the model writes it when it gets stuck: until it may write no more, and without an end.
IN_A_WORD = " Det var en for" + "på" * 300
IN_WORDS = " Vi ser på fugler som fortsetter" + " med fugler som fortsetter" * 70 + " med fu"


@pytest.mark.parametrize("words", [[], ["KPI"]])
@pytest.mark.parametrize(
    ("stuck", "kept"), [(IN_A_WORD, "Det var en"), (IN_WORDS, "Vi ser på fugler som fortsetter med")]
)
def test_what_was_said_while_the_model_was_stuck_in_a_line_is_heard_again(wav, words, stuck, kept):
    window = [*lines("Hei.", "Ja?"), chunk(2, -1.0, stuck)]
    # With a word list, the window is first written again without it.
    pipeline = FakePipeline(chunks=[window] * (2 if words else 1) + [lines("De er her nå.", "Fint.")])
    transcriber = make(Factory(pipeline), [(10.0, 36.0)])
    result = transcriber.transcribe(wav(40), "mic", language="no", hotwords=words)

    # Nobody knows when the words were said, so it is a guess where they came again.
    from_s = 12 + len(f" {kept}") / transcribe_openvino.LETTERS_PER_S
    assert [(s.start_ms, s.text) for s in result.segments[-3:]] == [
        (12_000, kept),
        (round(from_s * 1000), "De er her nå."),
        (round(from_s * 1000) + 1000, "Fint."),
    ]
    assert len(result.segments) == 5
    samples, kwargs = pipeline.calls[-1]
    assert samples / RATE == pytest.approx(36 - from_s, abs=0.03) and "hotwords" not in kwargs


@pytest.mark.parametrize("stand_still", [False, True])
def test_the_times_of_the_words_tell_where_they_come_again(wav, stand_still):
    class Timed(FakePipeline):
        def generate(self, audio, **kwargs):
            answer = super().generate(audio, **kwargs)
            answer.words = [
                said(f" {word}", *((0, 0) if stand_still else (i, i + 1)))
                for line in answer.chunks
                for i, word in enumerate(line.text.split())
            ]
            return answer

    stuck = [chunk(0, 12, " So we go" + " to the bank" * 80), chunk(12, 13, " Good.")]
    pipeline = Timed(chunks=[stuck, [chunk(0, 5, " to the shop, then home and to bed.")]])
    segments = of_words(pipeline, [(0.0, 20.0)], []).transcribe(wav(20), "mic", language="en").segments

    texts = ["So we go to the bank", "to the shop, then home and to bed.", "Good."]
    assert [s.text for s in segments] == texts
    begin = len(" So we go to the bank") / transcribe_openvino.LETTERS_PER_S if stand_still else 6
    assert [n for n, _ in pipeline.calls] == [20 * RATE, pytest.approx((12 - begin) * RATE, abs=320)]
    assert all(words_of(s) for s in segments)


def test_a_model_that_gets_stuck_again_and_again_leaves_no_long_line(wav):
    pipeline = FakePipeline(chunks=[[chunk(0, -1.0, IN_WORDS)], *[[chunk(1, -1.0, IN_A_WORD)]] * 9])
    result = make(Factory(pipeline), [(0.0, 29.0)]).transcribe(wav(29), "mic", language="no")

    assert [s.text for s in result.segments] == ["Vi ser på fugler som fortsetter med", "Det var en"]
    heard = [n for n, _ in pipeline.calls]
    assert len(heard) == 1 + transcribe_openvino.MAX_TRIES
    # Each try begins later than the one before it.
    assert heard == sorted(set(heard), reverse=True)


def test_what_comes_after_the_second_place_is_heard_too(wav):
    again = [chunk(0, 2, "De er her nå."), chunk(2, -1.0, IN_A_WORD)]
    pipeline = FakePipeline(chunks=[[chunk(0, -1.0, IN_WORDS)], again, lines("Fint.")])
    result = make(Factory(pipeline), [(0.0, 29.0)]).transcribe(wav(29), "mic", language="no")
    assert [s.text for s in result.segments][1:] == ["De er her nå.", "Det var en", "Fint."]


@pytest.mark.parametrize(
    "line", ["Ja, " * 30, "Nei, vent, " + "vent, " * 25, "Ha " * 40 + "og så gikk vi.", "Ha" * 12 + "."]
)
def test_words_that_somebody_says_many_times_in_a_line_stay(wav, line):
    line = line.strip()
    pipeline = FakePipeline(chunks=[[chunk(0, 9, line), chunk(9, 10, "Bra.")], [chunk(0, 9, line)]])
    result = make(Factory(pipeline), [(0.0, 10.0)]).transcribe(wav(10), "mic", language="no")
    assert [s.text for s in result.segments] == [line, "Bra."]


def test_a_stuck_line_somebody_could_have_said_gives_way_to_other_words(wav):
    pipeline = FakePipeline(chunks=[[chunk(0, 25, "Ja, " * 30)], lines("Vi begynner på nytt etter helgen.")])
    result = make(Factory(pipeline), [(0.0, 25.0)]).transcribe(wav(25), "mic", language="no")
    assert [s.text for s in result.segments] == ["Ja, Ja,", "Vi begynner på nytt etter helgen."]


def test_real_words_do_not_give_way_to_what_a_stuck_model_writes(wav):
    line = ("Ja, " * 30).strip()
    pipeline = FakePipeline(chunks=[[chunk(0, 25, line)], *[[chunk(0, -1.0, IN_WORDS)]] * 9])
    result = make(Factory(pipeline), [(0.0, 25.0)]).transcribe(wav(25), "mic", language="no")
    assert [s.text for s in result.segments] == [line]


@pytest.mark.parametrize(
    ("again", "written"), [([chunk(1, -1.0, IN_A_WORD)], ["Det var en"]), (lines("Fint."), ["Fint."])]
)
def test_a_long_line_goes_also_in_the_middle_of_a_long_talk(wav, again, written):
    """A line without an end gets the end of the window, but nobody talks that long in one line."""
    first = [chunk(0, -1.0, IN_WORDS), chunk(28, 30, "Takk for det.")]
    pipeline = FakePipeline(chunks=[first, *[again] * 9])
    result = make(Factory(pipeline), [(0.0, 100.0)]).transcribe(wav(100), "mic", language="no")
    texts = [s.text for s in result.segments]
    assert texts == ["Vi ser på fugler som fortsetter med", *written, "Takk for det."]


def test_a_short_line_after_a_stuck_one_stays_when_there_is_no_time_for_another_try(wav):
    again = [chunk(0, 0.5, IN_A_WORD), chunk(0.5, 1.2, "Nei.")]
    pipeline = FakePipeline(chunks=[[chunk(0, -1.0, IN_WORDS)], again])
    result = make(Factory(pipeline), [(0.0, 3.8)]).transcribe(wav(3.8), "mic", language="no")
    assert [s.text for s in result.segments][-2:] == ["Det var en", "Nei."]


def test_what_the_model_writes_after_the_last_stuck_line_stays(wav):
    again = [[chunk(1, 3, IN_A_WORD), chunk(3, 5, "Vi går videre.")]] * 9
    pipeline = FakePipeline(chunks=[[chunk(0, -1.0, IN_WORDS)], *again])
    result = make(Factory(pipeline), [(0.0, 29.0)]).transcribe(wav(29), "mic", language="no")
    assert [s.text for s in result.segments][1:] == ["Det var en", "Vi går videre."]


def test_words_said_many_times_after_a_stuck_line_stay_too(wav):
    said = ("Nei, " * 20).strip()
    again = [chunk(0, 9, said), chunk(9, 11, "Vi går videre.")]
    pipeline = FakePipeline(chunks=[[chunk(0, -1.0, IN_WORDS)], again])
    result = make(Factory(pipeline), [(0.0, 29.0)]).transcribe(wav(29), "mic", language="no")
    assert [s.text for s in result.segments][1:] == [said, "Vi går videre."]
    assert len(pipeline.calls) == 2


def test_live_text_goes_on_after_a_stuck_line():
    pipeline = FakePipeline(chunks=[[chunk(0, -1.0, IN_WORDS)], lines("De er her nå.", "Fint.")])
    transcriber = make(Factory(pipeline), [(2.0, 8.0), (15.0, 16.0)])
    piece = transcriber.transcribe_next(sound(20), "mic", language="no")
    assert [s.text for s in piece.segments][1:] == ["De er her nå.", "Fint."]


class LinesOfWords(FakePipeline):
    """Answers with lines given as (start, text), where each word takes half a second. A word can have a time
    of its own: "later@9.5". Lines given as chunks have no word times."""

    def generate(self, audio, **kwargs):
        answer = super().generate(audio, **kwargs)
        lines = answer.chunks or []
        if "streamer" in kwargs:
            for _ in range(int(len(audio) / RATE / 25) + 1):
                kwargs["streamer"]("text of one pass")
        if any(not isinstance(line, tuple) for line in lines):
            return answer
        answer.chunks, answer.words = [], []
        for start, text in lines:
            at = start
            for word in text.split():
                word, _, own = word.partition("@")
                at = float(own or at)
                answer.words.append(said(f" {word}", at, at + 0.5))
                at += 0.5
            text = "".join(f" {word.partition('@')[0]}" for word in text.split())
            answer.chunks.append(chunk(start, len(audio) / RATE, text))
        for line, following in pairwise(answer.chunks):
            line.end_ts = following.start_ts
        return answer


def of_words(pipeline, regions, later=None):
    """Voice detection finds these regions in the recording. What it is asked about after that is talk from
    its start to its end, or as given."""
    transcriber = make(Factory(pipeline))
    # With a model to download it would listen once more, to the start of the recording.
    transcriber._fetch_model()
    found = iter([list(regions)])
    whole = later is None
    transcriber._speech_regions = lambda audio: next(found, [(0.0, len(audio) / RATE)] if whole else later)
    return transcriber


def heard_in_turn(wav, *answers, regions=((10.0, 40.0),), **more):
    pipeline = LinesOfWords(chunks=answers)
    result = of_words(pipeline, regions).transcribe(
        wav(max(60, regions[-1][1])), "mic", language="en", **more
    )
    return pipeline, [(line.start_ms / 1000, line.text) for line in result.segments]


LEFT_OUT = "we sell the old van and rent one"


def test_talk_that_the_model_left_out_is_heard_again(wav, caplog):
    pipeline, written = heard_in_turn(
        wav,
        # One short line for half a minute.
        [(0.0, "Thank you.")],
        [(1.0, LEFT_OUT), (25.0, "Is that fine for all?")],
        [(0.0, "Thanks."), (2.0, LEFT_OUT), (26.0, "Is that fine for all?")],
    )
    assert written == [(10.0, "Thank you."), (12.0, LEFT_OUT), (36.0, "Is that fine for all?")]
    # From the end of the last word, and once more with the words before it.
    assert [n / RATE for n, _ in pipeline.calls][:3] == [30.0, 29.0, 30.0]
    assert caplog.text.count("left out what was said") == 1
    assert "van" not in caplog.text


@pytest.mark.parametrize("start", [0.0, 1.0, 10.0])
@pytest.mark.parametrize("before", ["Yes.", "...", None])
def test_dots_or_nothing_for_talk_are_heard_again_too(wav, before, start):
    first = [(0.0, before), *[(at, "...") for at in range(1, 30)]] if before else []
    regions = [(start, start + 30)]
    _, written = heard_in_turn(wav, first, [(4.0, LEFT_OUT)], [(4.5, LEFT_OUT)], regions=regions)
    assert [text for _, text in written if text != "Yes."] == [LEFT_OUT]


def test_the_very_start_of_the_sound_is_heard_from_three_places_too(wav):
    texts = ["a b c d e", "f g h i j", "k l m n o"]
    pipeline, written = heard_in_turn(wav, [], *[[(9.0, text)] for text in texts], regions=[(0.0, 20.0)])
    # The same sound twice would give the same answer twice.
    assert [n / RATE for n, _ in pipeline.calls] == pytest.approx([20.0, 20.0, 19.25, 17.0], abs=0.02)
    assert written == []


def test_another_starting_point_is_tried_when_two_give_other_words(wav):
    answers = [[(4.0, LEFT_OUT)], [(7.0, "the rain falls on the hills today")], [(14.0, LEFT_OUT)]]
    pipeline, written = heard_in_turn(wav, [], *answers, regions=[(10.0, 20.0)])
    assert [text for _, text in written] == [LEFT_OUT]
    assert len(pipeline.calls) == 4


def test_what_is_heard_again_is_heard_without_the_word_list(wav):
    pipeline = LinesOfWords(chunks=[[(0.0, "Thank you.")], *[[(1.0, LEFT_OUT)]] * 2])
    of_words(pipeline, [(10.0, 17.0)]).transcribe(wav(60), "mic", language="en", hotwords=["KPI"])
    assert ["hotwords" in kwargs for _, kwargs in pipeline.calls] == [True, False, False]


def test_talk_that_the_model_left_out_twice_in_a_long_stretch_comes_back(wav):
    """The model hears 30 s at a time, and talk without a pause can be longer."""
    others = [LEFT_OUT, "the roof has to wait until spring", "please send me your hours by Friday"]
    answers = [
        [(0.0, "Thank you.")],
        *[[(9.0, others[0])]] * 2,
        *[[(9.0, others[1])]] * 2,
        # Nothing in the next half minute, and then it goes on.
        *[[]] * 2,
        *[[(9.0, others[2])]] * 2,
    ]
    pipeline, written = heard_in_turn(wav, *answers, regions=[(10.0, 110.0)])
    assert [text for _, text in written] == ["Thank you.", *others]
    assert max(n for n, _ in pipeline.calls[1:]) <= 30 * RATE


def test_what_the_model_makes_up_again_and_again_comes_in_once_at_most(wav):
    made_up = "thank you for watching this and please like it"
    _, written = heard_in_turn(wav, [(0.0, "Yes.")], *[[(9.0, made_up)]] * 20, regions=[(10.0, 110.0)])
    assert [text for _, text in written].count(made_up) == 1


@pytest.mark.parametrize(
    "again",
    [
        # Other words each time.
        [LEFT_OUT, "please like and share this video", "the rain falls on the hills today", "..."],
        # A few words that it writes for next to anything.
        ["Thank you very much."] * 4,
        ["I see. " * 12] * 4,
        # For noise.
        ["What? What? What? What? What? What? What?"] * 4,
        ["Textning Stina Hedin www.btistudios.com"] * 4,
        # What stands beside it.
        ["So that is all for now."] * 4,
        ["So that is all for now, I say."] * 4,
    ],
)
def test_what_the_model_makes_up_does_not_come_in(wav, again):
    first = [(0.0, "So that is all for now.")]
    # Inside what is heard again, from each starting point.
    pipeline, written = heard_in_turn(wav, first, *[[(14.0, text)] for text in again])
    assert written == [(10.0, "So that is all for now.")]
    assert len(pipeline.calls) <= 1 + len(transcribe_openvino.OTHER_STARTS_S)


def test_noise_without_words_does_not_hold_up_the_transcript(wav):
    windows = [(40.0 * n, 40.0 * n + 30) for n in range(20)]
    pipeline = Always([(0.0, "Yes."), (15.0, "No.")])
    pipeline.others = [[(3.0, f"{word} " + "a b c d")] for word in ("one", "two", "three", "four")]
    of_words(pipeline, windows).transcribe(wav(800), "mic", language="en")
    assert len(pipeline.calls) <= 2 * len(windows) + 8


class Always(LinesOfWords):
    """The same answer for each window, and others for what is heard again."""

    def __init__(self, answer):
        super().__init__()
        self.answer = answer

    def generate(self, audio, **kwargs):
        whole = len(audio) == 30 * RATE
        self.chunks = [self.answer if whole else self.others[len(self.calls) % 4]] * (len(self.calls) + 1)
        return super().generate(audio, **kwargs)


def test_an_answer_without_word_times_leaves_the_lines_as_they_are(wav):
    first = [(0.0, "Thank you.")]
    pipeline, written = heard_in_turn(wav, first, *[[chunk(1, 9, LEFT_OUT)]] * 4)
    assert written == [(10.0, "Thank you.")]
    assert len(pipeline.calls) == 3


@pytest.mark.parametrize("pieces", [1, 2, 3])
@pytest.mark.parametrize("seconds", [30, 90])
def test_stop_waits_for_one_piece_at_most(wav, seconds, pieces):
    class Stopped(Exception):
        pass

    def stop(_done):
        if len(pipeline.calls) == pieces:
            raise Stopped

    texts = [LEFT_OUT, "please like and share this video", "the rain falls on the hills today"]
    pipeline = LinesOfWords(chunks=[[(0.0, "...")], *[[(14.0, text)] for text in texts]])
    transcriber = of_words(pipeline, [(13.0, 13.0 + seconds)])
    with pytest.raises(Stopped):
        transcriber.transcribe(wav(120), "mic", language="en", on_progress=stop)
    assert len(pipeline.calls) == pieces


SHORT = {"regions": [(10.0, 25.0)]}


def test_the_first_words_of_a_line_after_the_lost_talk_stay_with_it(wav):
    # The model gave the first word the time of the talk that it left out.
    first = [(0.0, "Yes."), (1.0, "It@4.0 is@12.0 enough for me.")]
    _, written = heard_in_turn(wav, first, [(1.0, LEFT_OUT)], [(1.5, LEFT_OUT)], **SHORT)
    assert written == [(10.0, "Yes."), (11.5, LEFT_OUT), (22.0, "It is enough for me.")]


def test_the_last_words_of_a_line_before_the_lost_talk_stay_with_it(wav):
    first = [(0.0, "Thank you very much Mister President.@14.0")]
    _, written = heard_in_turn(wav, first, [(1.0, LEFT_OUT)], [(4.0, LEFT_OUT)], **SHORT)
    assert written == [(10.0, "Thank you very much Mister President."), (14.0, LEFT_OUT)]


def test_a_line_around_the_lost_talk_is_cut_there(wav):
    first = [(0.0, "That was the first thing today and@12.0 now the last one.")]
    _, written = heard_in_turn(wav, first, [(1.0, LEFT_OUT)], [(4.0, LEFT_OUT)], **SHORT)
    parts = [(10.0, "That was the first thing today"), (14.0, LEFT_OUT), (22.0, "and now the last one.")]
    assert written == parts


def test_a_short_sentence_before_the_lost_talk_stays_there(wav):
    first = [(0.0, "Thank you. I@12.0 give the floor to you.")]
    _, written = heard_in_turn(wav, first, [(1.0, LEFT_OUT)], [(4.0, LEFT_OUT)], **SHORT)
    parts = [(10.0, "Thank you."), (14.0, LEFT_OUT), (22.0, "I give the floor to you.")]
    assert written == parts


@pytest.mark.parametrize(
    ("first", "again", "later", "written"),
    [
        # The words at the end of what is heard again are the first of the line after it.
        (
            "It@4.0 is@12.0 enough for me.",
            f"{LEFT_OUT}. It@11.2",
            3.0,
            [f"{LEFT_OUT}.", "It is enough for me."],
        ),
        (
            "And so@4.0 we@12.0 go home with it.",
            f"{LEFT_OUT}. And@10.6 so",
            3.0,
            [f"{LEFT_OUT}.", "And so we go home with it."],
        ),
        # Those at its start are the last of the line before it.
        (
            "Thank you dear Mister@13.0 President.",
            f"Mister President, {LEFT_OUT}",
            1.5,
            ["Thank you dear Mister President.", LEFT_OUT],
        ),
        ("This is what I say", f"say {LEFT_OUT}", 2.0, ["This is what I say", LEFT_OUT]),
        # The first words of the line stood right.
        (
            "Thank@0.4 you, I@12.0 give the floor to you.",
            f"Thank@0.5 you, {LEFT_OUT}",
            3.0,
            [f"Thank you, {LEFT_OUT}", "I give the floor to you."],
        ),
    ],
)
def test_no_word_stands_twice_beside_what_is_heard_again(wav, first, again, later, written):
    """The second time the sound begins so much earlier, so all of it comes later."""
    words = []
    at = 0.0
    for word in again.split():
        text, _, own = word.partition("@")
        at = float(own or at)
        words.append((text, at))
        at += 0.5
    twice = [[(0.0, " ".join(f"{text}@{at + more}" for text, at in words))] for more in (0.0, later)]
    _, lines = heard_in_turn(wav, [(0.0, first)], *twice, **SHORT)
    assert [text for _, text in lines] == written


@pytest.mark.parametrize("pause", [0.0, 4.0])
def test_what_somebody_says_again_stays(wav, pause):
    again = "Thank you for giving me the floor today"
    first = [(0.0, "Thank you.")]
    _, written = heard_in_turn(wav, first, [(pause, again)], [(pause + 1, again)], **SHORT)
    assert written == [(10.0, "Thank you."), (11.0 + pause, again)]


@pytest.mark.parametrize("seconds", [2.6, 3.4, 8.0])
def test_a_piece_near_the_start_of_the_sound_is_never_too_short(wav, seconds):
    """The model refuses next to no sound, and then the transcription would end."""
    first = [(0.0, "One two three."), (1.5 + seconds, "Four five six.")]
    texts = ["a b c d e", "f g h i j", "k l m n o", "p q r s t"]
    answers = [[(1.6, text)] for text in texts]
    pipeline, _ = heard_in_turn(wav, first, *answers, regions=[(0.0, 3.0 + seconds)])
    assert len(pipeline.calls) > 2
    assert min(n for n, _ in pipeline.calls) >= 2.5 * RATE


def test_with_only_a_short_line_before_it_the_sound_starts_later_too(wav):
    texts = ["a b c d e", "f g h i j", "k l m n o"]
    answers = [[(0.0, "Thank you.")], *[[(9.0, text)] for text in texts]]
    pipeline, _ = heard_in_turn(wav, *answers, regions=[(10.0, 30.0)])
    assert [n / RATE for n, _ in pipeline.calls] == [20.0, 19.0, 20.0, 16.0]


def test_talk_is_heard_with_the_line_before_it_at_the_start_of_the_sound_too(wav):
    line = "We now go on with the next point of today."
    answers = [[(0.0, line)], [(0.0, "...")], [(4.0, LEFT_OUT)], [(0.0, line), (6.0, LEFT_OUT)]]
    pipeline, written = heard_in_turn(wav, *answers, regions=[(0.0, 10.0)])
    # From its end, from 3 s before that, and from its start.
    assert [n / RATE for n, _ in pipeline.calls] == [10.0, 5.0, 8.0, 10.0]
    assert written == [(0.0, line), (6.0, LEFT_OUT)]


def test_a_line_with_a_pause_of_its_own_beside_the_lost_talk_stays_as_it_is(wav):
    line = "So that@5.0 is all I have on it."
    first = [(0.0, line)]
    plain = heard_in_turn(wav, first, **SHORT)[1]
    _, written = heard_in_turn(wav, first, *[[]] * 2, [(1.0, LEFT_OUT)], [(6.0, LEFT_OUT)], **SHORT)
    assert written[: len(plain)] == plain
    assert written[-1][1] == LEFT_OUT


def test_a_pause_is_not_heard_again(wav):
    pipeline = LinesOfWords(chunks=[[(0.0, "Yes."), (9.0, "No.")]])
    of_words(pipeline, [(10.0, 20.0)], [(0.0, 2.0)]).transcribe(wav(30), "mic", language="en")
    assert len(pipeline.calls) == 1


def test_talk_on_a_quiet_track_is_heard_again_too(tmp_path):
    """Voice detection finds the talk of a quiet track only in a raised copy."""

    def loud_enough(audio):
        return [(0.0, min(12.0, len(audio) / RATE))] if np.abs(audio).max() > 0.03 else []

    quiet = np.concatenate([sound(12) / 20, np.zeros(8 * RATE, dtype=np.float32)])
    path = tmp_path / "quiet.wav"
    sf.write(path, quiet, RATE, subtype="PCM_16")
    answers = [[(0.0, "Thank you.")], [(1.0, LEFT_OUT)], [(2.0, LEFT_OUT)]]
    for ways in ("file", "live"):
        transcriber = make(Factory(LinesOfWords(chunks=answers)))
        transcriber._speech_regions = loud_enough
        if ways == "file":
            written = transcriber.transcribe(path, "mic", language="en").segments
        else:
            written = transcriber.transcribe_next(quiet, "mic", language="en", gain=20.0).segments
        assert [line.text for line in written] == ["Thank you.", LEFT_OUT]


def test_text_while_recording_has_the_lost_talk_too_once_it_is_finished():
    answers = [[(0.0, "Thank you.")], [(1.0, LEFT_OUT)], [(2.0, LEFT_OUT)]]
    pipeline = LinesOfWords(chunks=answers)
    piece = of_words(pipeline, [(0.0, 12.0)]).transcribe_next(sound(20), "mic", language="en")
    assert [line.text for line in piece.segments] == ["Thank you.", LEFT_OUT]

    pipeline = LinesOfWords(chunks=answers)
    piece = of_words(pipeline, [(0.0, 12.0)]).transcribe_next(sound(12), "mic", language="en", heard=0.0)
    assert [line.text for line in piece.newest] == ["Thank you."]
    assert len(pipeline.calls) == 1


def test_generate_calls_do_not_overlap_between_threads(wav):
    active = []
    overlaps = []

    class Slow(FakePipeline):
        def generate(self, audio, **kwargs):
            active.append(1)
            if len(active) > 1:
                overlaps.append(True)
            time.sleep(0.01)
            active.pop()
            return super().generate(audio, **kwargs)

    factory = Factory(Slow())
    transcriber = make(factory, [(0.0, 1.0), (10.0, 11.0), (20.0, 21.0)])
    path = wav(30)
    threads = [
        threading.Thread(target=transcriber.transcribe, args=(path, "mic"), kwargs={"language": "en"})
        for _ in range(4)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert overlaps == []
    assert len(factory.calls) == 1


def test_openvino_telemetry_is_opted_out_before_the_pipeline_is_made(monkeypatch):
    environ = {}
    monkeypatch.setattr("meetingnotes.transcribe_openvino.os.environ", environ)
    seen = {}

    def pipeline(path, device, **properties):
        seen["optout"] = environ.get("OPENVINO_TELEMETRY_OPTOUT")
        seen["properties"] = properties
        return "pipe"

    monkeypatch.setitem(sys.modules, "openvino_genai", SimpleNamespace(WhisperPipeline=pipeline))
    assert _default_pipeline_factory("model", "GPU", {}) == "pipe"
    assert seen["optout"] == "1"
    assert seen["properties"] == {"word_timestamps": True}


def test_a_device_that_cannot_give_word_times_still_loads_the_model(monkeypatch, caplog):
    def pipeline(path, device, **properties):
        if "word_timestamps" in properties:
            raise RuntimeError("cannot compile, see C:/driver/dump")
        return device, properties

    monkeypatch.setitem(sys.modules, "openvino_genai", SimpleNamespace(WhisperPipeline=pipeline))
    with caplog.at_level(logging.WARNING):
        assert _default_pipeline_factory("model", "GPU", {"CACHE_DIR": "c"}) == ("GPU", {"CACHE_DIR": "c"})
    assert "without word times" in caplog.text and "driver" not in caplog.text


class StreamingPipeline(FakePipeline):
    """Calls the streamer once per 30-second pass of the audio, as the real pipeline does, and notes
    the progress seen before each pass."""

    def __init__(self, progress, **kwargs):
        super().__init__(**kwargs)
        self.progress = progress
        self.seen_during = []
        self.streamed = []

    def generate(self, audio, *, streamer=None, **kwargs):
        self.streamed.append(streamer is not None)
        if streamer is not None:
            for _ in range(-(-len(audio) // (30 * RATE))):
                streamer("text of one pass")
                self.seen_during.append(self.progress[-1] if self.progress else 0.0)
        return super().generate(audio, **kwargs)


def test_progress_moves_inside_a_long_window_and_across_tracks(wav):
    progress = []
    long_chunks = [chunk(0, 25, "a"), chunk(25, 50, "b"), chunk(50, 75, "c"), chunk(75, 100, "d")]
    pipeline = StreamingPipeline(progress, chunks=[[chunk(0, 1, "x")], long_chunks] * 2)
    regions = [(1.0, 3.0), (10.0, 110.0)]
    transcriber = make(Factory(pipeline), regions)
    path = wav(120)
    for i, track in enumerate(("mic", "system")):
        transcriber.transcribe(
            path, track, language="en", on_progress=lambda p, i=i: progress.append((i + p) / 2)
        )

    assert progress == sorted(progress)
    assert all(0.0 <= p <= 1.0 for p in progress)
    assert progress[-1] == 1.0
    # The short window goes without a streamer; the long one reports each pass before its chunks come.
    assert pipeline.streamed == [False, True, False, True]
    first_track = pipeline.seen_during[:4]
    assert first_track == sorted(set(first_track))
    assert 0.0 < first_track[0] < first_track[-1] < 0.5
    second_track = pipeline.seen_during[4:]
    assert 0.5 < second_track[0] < second_track[-1] < 1.0


def test_progress_does_not_change_the_transcript(wav):
    regions = [(10.0, 110.0)]
    answer = [[chunk(0, 40, "a"), chunk(40, 100, "b")]]
    plain = make(Factory(FakePipeline(chunks=answer)), regions).transcribe(wav(120), "mic", language="en")
    progress = []
    streamed = make(Factory(StreamingPipeline(progress, chunks=answer)), regions).transcribe(
        wav(120), "mic", language="en", on_progress=progress.append
    )
    assert streamed == plain


def test_a_pipeline_that_refuses_the_streamer_goes_on_without_it_on_the_same_device(wav, caplog):
    class Refusing(FakePipeline):
        def generate(self, audio, **kwargs):
            if "streamer" in kwargs:
                raise RuntimeError("streamer is supported for short-form audio only")
            return super().generate(audio, **kwargs)

    factory = DeviceFactory(GPU=Refusing(chunks=[[chunk(0, 50, "a")], [chunk(0, 50, "b")]]))
    transcriber = make(factory, [(0.0, 60.0), (70.0, 130.0)])
    progress = []
    with caplog.at_level(logging.WARNING):
        result = transcriber.transcribe(wav(140), "mic", language="en", on_progress=progress.append)

    assert [s.text for s in result.segments] == ["a", "b"]
    assert factory.calls == ["GPU"]
    assert progress[-1] == 1.0
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1 and "progress" in warnings[0]


def test_a_failure_to_store_progress_is_raised_and_is_not_taken_for_a_device_failure(wav):
    factory = DeviceFactory(GPU=StreamingPipeline([], chunks=[[chunk(0, 50, "a")]]), CPU=FakePipeline())

    def failing(_p):
        raise sqlite3.OperationalError("database is locked")

    with pytest.raises(sqlite3.OperationalError):
        make(factory, [(0.0, 60.0)]).transcribe(wav(70), "mic", language="en", on_progress=failing)
    assert factory.calls == ["GPU"]


def test_a_failure_to_store_progress_is_raised_when_the_pipeline_then_fails_too(wav):
    class FailsAfterAPass(StreamingPipeline):
        def generate(self, audio, *, streamer=None, **kwargs):
            if streamer is not None:
                self.starts += 1
                streamer("text of one pass")
                raise RuntimeError("device lost")
            return super().generate(audio, **kwargs)

        starts = 0

    gpu = FailsAfterAPass([], chunks=[[chunk(0, 50, "a")]])
    factory = DeviceFactory(GPU=gpu, CPU=FakePipeline())

    def failing(_p):
        raise sqlite3.OperationalError("database is locked")

    with pytest.raises(sqlite3.OperationalError):
        make(factory, [(0.0, 60.0)]).transcribe(wav(70), "mic", language="en", on_progress=failing)
    # The window is not decoded again once progress could not be stored.
    assert (gpu.starts, gpu.streamed) == (1, [])


def test_a_long_window_redone_without_word_times_counts_its_passes_again(wav):
    class Picky(StreamingPipeline):
        def generate(self, audio, *, streamer=None, **kwargs):
            if "word_timestamps" in kwargs:
                streamer("text of one pass")
                raise RuntimeError("no alignment heads")
            return super().generate(audio, streamer=streamer, **kwargs)

    seen = []
    pipeline = Picky(["a"], chunks=[[chunk(0, 50, "a")]])
    make(Factory(pipeline), [(0.0, 80.0)]).transcribe(wav(100), "mic", language="en", on_progress=seen.append)
    assert sorted(set(seen))[:2] == [0.25, 0.5]


# The first download of the speech model

REVISION = "0123456789abcdef0123456789abcdef01234567"
REPO = "org/model"
CHUNK = 4096


@pytest.fixture
def hub_cache(tmp_path_factory, monkeypatch):
    monkeypatch.setattr(transcribe_openvino, "_present", set())
    monkeypatch.setattr(transcribe_openvino, "_check_failed", False)
    # Short: the cache's own folder names would take a path in tmp_path past 260 characters.
    return tmp_path_factory.mktemp("h")


class Hub:
    """The real snapshot_download of the pinned library over a cache in tmp_path, with only its network
    parts faked: the file listing, and each file's download, which reports its bytes as http_get does
    (through snapshot_download's tqdm_class, from its download threads)."""

    def __init__(self, monkeypatch, cache, *, cut=None):
        snapshot = pytest.importorskip("huggingface_hub._snapshot_download")
        import httpx2
        from huggingface_hub import constants
        from huggingface_hub.utils.tqdm import _get_progress_bar_context

        self.cache = cache
        monkeypatch.setattr(constants, "HF_HUB_CACHE", str(cache))
        monkeypatch.setattr(snapshot, "HfApi", lambda **kwargs: self)
        monkeypatch.setattr(snapshot, "hf_hub_download", self.download)

        def no_network(*args, **kwargs):
            raise AssertionError("a test tried to reach the network")

        monkeypatch.setattr(httpx2.Client, "send", no_network)
        self.sizes = {name: 1000 for name in MODEL_FILES} | {
            "openvino_encoder_model.bin": 60_000,
            "openvino_decoder_model.bin": 25_000,
            "README.md": 500,
        }
        self.cut = cut
        self.bar_context = _get_progress_bar_context
        self.listed = 0
        self.fetched: list[str] = []

    @property
    def total(self):
        return sum(self.sizes.values())

    @property
    def folder(self):
        return self.cache / "models--org--model" / "snapshots" / REVISION

    def list_repo_tree(self, repo_id, *, recursive, revision, repo_type):
        from huggingface_hub.hf_api import RepoFile

        self.listed += 1
        return [RepoFile(path=p, size=s, oid=f"{i:040x}") for i, (p, s) in enumerate(self.sizes.items())]

    def download(self, repo_id, *, filename, revision, cache_dir, tqdm_class=None, dry_run=False, **_):
        import httpx2
        from huggingface_hub.file_download import DryRunFileInfo
        target = Path(cache_dir) / "models--org--model" / "snapshots" / REVISION / filename
        size = self.sizes[filename]
        if dry_run:
            cached = target.exists()
            return DryRunFileInfo(revision, size, filename, str(target), cached, not cached)
        if target.exists():
            return str(target)
        self.fetched.append(filename)
        with self.bar_context(
            desc=filename, log_level=logging.INFO, total=size, initial=0, name="huggingface_hub.http_get",
            tqdm_class=tqdm_class,
        ) as bar:
            for start in range(0, size, CHUNK):
                if filename == self.cut and start >= size // 2:
                    raise httpx2.ConnectError("connection reset")
                count = min(CHUNK, size - start)
                bar.update(count)
                bar.update_transfer(count)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"x" * size)
        return str(target)


def test_the_first_download_reports_its_bytes_then_starts_again_from_zero(monkeypatch, hub_cache):
    hub = Hub(monkeypatch, hub_cache)
    reports = []
    path = resolve_model_path(REPO, REVISION, reports.append)
    assert Path(path) == hub.folder and not missing_model_files(Path(path))
    assert sorted(hub.fetched) == sorted(hub.sizes)
    download, reset = reports[:-1], reports[-1]
    assert reset == 0.0
    assert download == sorted(download) and download[-1] == 1.0
    assert len(set(download)) > 10
    # Bytes, not files: the encoder alone moves it over half way.
    assert any(0.1 < p < 0.6 for p in download)


def test_a_cached_model_is_used_without_the_network_or_any_progress(monkeypatch, hub_cache):
    hub = Hub(monkeypatch, hub_cache)
    resolve_model_path(REPO, REVISION)
    hub.fetched.clear()
    reports = []
    assert resolve_model_path(REPO, REVISION, reports.append)
    assert reports == [] and hub.fetched == [] and hub.listed == 1


def test_a_dropped_connection_says_what_to_do_and_a_retry_keeps_the_finished_files(monkeypatch, hub_cache):
    hub = Hub(monkeypatch, hub_cache, cut="openvino_encoder_model.bin")
    with pytest.raises(TranscriberUnavailableError) as error:
        resolve_model_path(REPO, REVISION, lambda p: None)
    message = str(error.value)
    assert "Check the internet connection, then retry." in message
    assert "an unfinished file starts again from the beginning" in message
    assert "Error" not in message and str(hub.cache) not in message
    folder = hub.folder
    finished = {p.name for p in folder.iterdir()} if folder.exists() else set()
    assert finished and "openvino_encoder_model.bin" not in finished

    hub.cut, hub.fetched = None, []
    reports = []
    path = resolve_model_path(REPO, REVISION, reports.append)
    assert not missing_model_files(Path(path))
    assert "openvino_encoder_model.bin" in hub.fetched and not finished & set(hub.fetched)
    assert reports[0] == pytest.approx(sum(hub.sizes[n] for n in finished) / hub.total)
    assert reports[-2:] == [1.0, 0.0]


def test_a_hub_that_cannot_be_reached_says_what_to_do(monkeypatch, hub_cache, caplog):
    import httpx2

    def unreachable(*args, **kwargs):
        raise httpx2.ConnectError("no route")

    hub = Hub(monkeypatch, hub_cache)
    monkeypatch.setattr(hub, "list_repo_tree", unreachable)
    with pytest.raises(TranscriberUnavailableError) as error:
        resolve_model_path(REPO, REVISION, lambda p: None)
    message = str(error.value)
    assert message.startswith(
        "The speech model could not be downloaded: the connection to Hugging Face failed. "
        "Check the internet connection, then retry."
    )
    # The kind of error is for the log only.
    assert "Error" not in message
    assert "ConnectError" in caplog.text and "no route" not in caplog.text


def test_a_failure_to_store_download_progress_is_raised_after_the_download(monkeypatch, hub_cache):
    Hub(monkeypatch, hub_cache)

    def failing(_p):
        raise sqlite3.OperationalError("database is locked")

    with pytest.raises(sqlite3.OperationalError):
        resolve_model_path(REPO, REVISION, failing)
    # The download itself finished, so the next try finds the model.
    assert resolve_model_path(REPO, REVISION)


def older_hub(real, *, refuse_at_call):
    if refuse_at_call:

        def download(repo_id, **kwargs):
            if "dry_run" in kwargs or "tqdm_class" in kwargs:
                raise TypeError("unexpected keyword argument 'dry_run'")
            return real(repo_id, **kwargs)

    else:

        def download(repo_id, *, revision=None, local_files_only=False):
            return real(repo_id, revision=revision, local_files_only=local_files_only)

    return download


@pytest.mark.parametrize("refuse_at_call", [False, True])
def test_a_library_without_byte_progress_still_downloads_with_unknown_progress(
    monkeypatch, hub_cache, refuse_at_call
):
    import huggingface_hub

    hub = Hub(monkeypatch, hub_cache)
    real = huggingface_hub.snapshot_download
    monkeypatch.setattr(huggingface_hub, "snapshot_download", older_hub(real, refuse_at_call=refuse_at_call))
    reports = []
    path = resolve_model_path(REPO, REVISION, reports.append)
    assert not missing_model_files(Path(path)) and sorted(hub.fetched) == sorted(hub.sizes)
    assert reports == []


def test_a_bar_helper_that_cannot_be_imported_still_downloads(monkeypatch, hub_cache):
    hub = Hub(monkeypatch, hub_cache)
    import huggingface_hub.utils

    lazy = huggingface_hub.utils.__getattr__

    def without_tqdm(name):
        if name == "tqdm":
            raise AttributeError(name)
        return lazy(name)

    monkeypatch.delattr(huggingface_hub.utils, "tqdm")
    monkeypatch.setattr(huggingface_hub.utils, "__getattr__", without_tqdm)
    monkeypatch.setitem(sys.modules, "huggingface_hub.utils.tqdm", None)
    with pytest.raises(ImportError):
        from huggingface_hub.utils import tqdm  # noqa: F401
    reports = []
    assert resolve_model_path(REPO, REVISION, reports.append)
    assert reports == [] and sorted(hub.fetched) == sorted(hub.sizes)


def test_offline_mode_says_downloads_are_turned_off_on_this_pc(monkeypatch, hub_cache):
    from huggingface_hub import constants

    hub = Hub(monkeypatch, hub_cache)
    monkeypatch.setattr(constants, "HF_HUB_OFFLINE", True)
    with pytest.raises(TranscriberUnavailableError) as error:
        resolve_model_path(REPO, REVISION, lambda p: None)
    assert str(error.value) == transcribe_openvino.OFFLINE
    assert hub.fetched == [] and hub.listed == 0


def test_an_offline_error_from_the_library_gets_the_offline_sentence():
    from huggingface_hub.errors import OfflineModeIsEnabled

    try:
        try:
            raise OfflineModeIsEnabled("offline")
        except OfflineModeIsEnabled as cause:
            raise RuntimeError("wrapped") from cause
    except RuntimeError as exc:
        assert transcribe_openvino.download_failed(REPO, exc) == transcribe_openvino.OFFLINE


@pytest.mark.parametrize("offline", [False, True])
def test_a_meeting_without_speech_finishes_without_the_speech_model(
    conn, tmp_path, monkeypatch, hub_cache, offline
):
    from huggingface_hub import constants

    from test_speaker_labels import meeting_with_audio, runner

    hub = Hub(monkeypatch, hub_cache)
    monkeypatch.setattr(constants, "HF_HUB_OFFLINE", offline)

    def no_listing(*args, **kwargs):
        raise AssertionError("a silent meeting asked the hub for the model")

    monkeypatch.setattr(hub, "list_repo_tree", no_listing)
    meeting = meeting_with_audio(conn, tmp_path / "a", label_speakers=False)
    folder = Path(meeting.audio_dir)
    # The mic is all zeros; the computer audio has sound but no speech.
    sf.write(str(folder / "mic.wav"), np.zeros(RATE, dtype=np.float32), RATE)

    def resolve(name, revision, on_progress):
        raise AssertionError("a silent meeting resolved the speech model")

    settings = Settings(openvino_model=REPO, openvino_model_revision=REVISION)
    assert not transcribe_openvino.model_presence(settings).present
    transcriber = OpenVinoTranscriber(
        settings, pipeline_factory=Factory(), speech_regions=lambda audio: [], resolve_model=resolve
    )
    assert runner(make_ctx(conn, transcriber=transcriber)).run_next()
    assert store.get_segments(conn, meeting.id) == []
    assert store.latest_job(conn, meeting.id).state == "done"
    assert hub.fetched == []


def test_presence_is_remembered_once_seen(monkeypatch, hub_cache):
    Hub(monkeypatch, hub_cache)
    resolve_model_path(REPO, REVISION)
    custom = Settings(openvino_model=REPO, openvino_model_revision=REVISION)
    assert transcribe_openvino.model_presence(custom).present

    def unexpected(*args):
        raise AssertionError("checked the cache again")

    monkeypatch.setattr(transcribe_openvino, "_cached_model", unexpected)
    assert transcribe_openvino.model_presence(custom).present


def test_a_presence_check_that_fails_is_logged_once(monkeypatch, hub_cache, caplog):
    def broken(*args):
        raise OSError("cache unreadable")

    monkeypatch.setattr(transcribe_openvino, "_cached_model", broken)
    custom = Settings(openvino_model=REPO, openvino_model_revision=REVISION)
    with caplog.at_level(logging.WARNING, logger=transcribe_openvino.log.name):
        for _ in range(3):
            assert transcribe_openvino.model_presence(custom).present
    assert [r.getMessage() for r in caplog.records] == ["speech model cache could not be checked (OSError)"]


def test_presence_reads_the_cache_and_names_the_size_of_the_default_model(tmp_path, monkeypatch, hub_cache):
    Hub(monkeypatch, hub_cache)
    assert transcribe_openvino.model_presence(Settings()) == ModelPresence(False, DEFAULT_MODEL_BYTES)
    custom = Settings(openvino_model=REPO, openvino_model_revision=REVISION)
    assert transcribe_openvino.model_presence(custom) == ModelPresence(False, None)
    resolve_model_path(REPO, REVISION)
    assert transcribe_openvino.model_presence(custom) == ModelPresence(True, 0)
    folder = model_folder(tmp_path / "my-model")
    assert transcribe_openvino.model_presence(Settings(openvino_model=str(folder))).present


def test_presence_counts_a_half_downloaded_model_as_missing(monkeypatch, hub_cache):
    Hub(monkeypatch, hub_cache, cut="openvino_encoder_model.bin")
    with pytest.raises(TranscriberUnavailableError):
        resolve_model_path(REPO, REVISION, lambda p: None)
    custom = Settings(openvino_model=REPO, openvino_model_revision=REVISION)
    assert not transcribe_openvino.model_presence(custom).present


def test_presence_without_the_openvino_extra_counts_as_present(monkeypatch):
    monkeypatch.setitem(sys.modules, "huggingface_hub", None)
    assert transcribe_openvino.model_presence(Settings()).present


def test_the_default_size_belongs_to_the_pinned_revision():
    # Measured for this commit; a new revision needs its size measured again.
    assert Settings().openvino_model_revision == "b568445dd5dc8c695bde596f8acbb4694fd6ba64"
    assert Settings().openvino_model == "OpenVINO/whisper-large-v3-turbo-int8-ov"


def test_the_transcribe_step_downloads_first_and_the_job_row_starts_again_from_zero(
    conn, tmp_path, monkeypatch, hub_cache
):
    from test_speaker_labels import meeting_with_audio, runner

    Hub(monkeypatch, hub_cache)
    meeting = meeting_with_audio(conn, tmp_path / "a", label_speakers=False, language="en")
    job = store.latest_job(conn, meeting.id)
    rows = []

    def resolve(name, revision, on_progress):
        def spy(p):
            on_progress(p)
            rows.append(store.get_job(conn, job.id).progress)

        return resolve_model_path(name, revision, spy)

    transcriber = OpenVinoTranscriber(
        Settings(openvino_model=REPO, openvino_model_revision=REVISION),
        pipeline_factory=Factory(),
        speech_regions=lambda audio: [(0.0, 1.0)],
        resolve_model=resolve,
    )
    assert runner(make_ctx(conn, transcriber=transcriber)).run_next()
    *download, reset = rows
    # The row is written in steps, so the last one before the reset may be just under 1.
    assert reset == 0.0 and download[-1] > 1 - PROGRESS_WRITE_DELTA
    assert download == sorted(download) and len(set(download)) > 5
    assert store.get_meeting(conn, meeting.id).status == "done"


def test_live_jobs_say_when_the_transcribe_step_downloads_the_speech_model(deps):
    from test_api import client_for

    conn = deps.connect()
    try:
        meeting = store.create_meeting(conn, title="Sync", space="work", engine="ollama")
        job = store.enqueue_job(conn, meeting.id)
        store.update_job(conn, job.id, state="running", step="transcribe", progress=0.4)
    finally:
        conn.close()
    deps.transcriber.model_present = False
    with client_for(deps) as client:
        (live,) = client.get("/events/state").json()["jobs"]
        assert live["activity"] == "downloading_speech_model"
        assert live["progress"] == 0.4 and live["progress_known"] is True
        conn = deps.connect()
        try:
            store.update_job(conn, job.id, progress=0.0)
        finally:
            conn.close()
        # No bytes counted yet, or a library that cannot count them.
        (live,) = client.get("/events/state").json()["jobs"]
        assert live["activity"] == "downloading_speech_model" and live["progress_known"] is False
        deps.transcriber.model_present = True
        # Loading the model and finding the language: nothing to count yet.
        (live,) = client.get("/events/state").json()["jobs"]
        assert live["activity"] == "preparing_transcription" and live["progress_known"] is False
        conn = deps.connect()
        try:
            store.update_job(conn, job.id, progress=0.01)
        finally:
            conn.close()
        (live,) = client.get("/events/state").json()["jobs"]
        assert live["activity"] is None and live["progress_known"] is True


def test_setup_says_whether_the_first_transcription_downloads_the_speech_model(deps):
    from test_api import client_for

    with client_for(deps) as client:
        assert client.get("/setup").json()["speech_model"]["present"] is True
        deps.transcriber.model_present = False
        assert client.get("/setup").json()["speech_model"]["download_bytes"] == 1000


def sound(seconds):
    return np.full(round(seconds * RATE), 0.3, dtype=np.float32)


def test_live_a_finished_stretch_is_transcribed_on_its_own():
    pipeline = FakePipeline(chunks=[[chunk(0.0, 1.5, " one "), chunk(1.5, 3.0, "two")]])
    transcriber = make(Factory(pipeline), [(4.0, 7.0), (20.0, 22.0)])
    piece = transcriber.transcribe_next(sound(23), "mic", language="en")
    assert piece.segments == [Segment(4000, 5500, "one", "mic"), Segment(5500, 7000, "two", "mic")]
    assert (piece.seconds, piece.transcribed) == (7.0, True)
    assert [n for n, _ in pipeline.calls] == [3 * RATE]


def test_live_waits_while_somebody_may_still_be_talking():
    pipeline = FakePipeline()
    transcriber = make(Factory(pipeline), [(10.0, 14.0)])
    piece = transcriber.transcribe_next(sound(16), "mic", language="en")
    assert (piece.segments, piece.seconds, piece.transcribed) == ([], 8.0, False)
    assert pipeline.calls == []
    assert transcriber.transcribe_next(sound(19), "mic", language="en").transcribed is True


def test_live_talk_without_a_pause_comes_in_parts_cut_between_lines():
    lines = [chunk(0.0, 12.0, "one"), chunk(12.0, 24.0, "two"), chunk(24.0, 30.0, "th")]
    pipeline = FakePipeline(chunks=[lines])
    piece = make(Factory(pipeline), [(1.0, 90.0)]).transcribe_next(sound(90), "system", language="en")
    assert [s.text for s in piece.segments] == ["one", "two"]
    assert piece.seconds == 25.0
    assert [n for n, _ in pipeline.calls] == [30 * RATE]


def test_live_talk_in_a_single_line_still_moves_on():
    pipeline = FakePipeline(chunks=[[chunk(0.0, 26.0, "all")]])
    piece = make(Factory(pipeline), [(0.0, 26.0)]).transcribe_next(sound(26), "mic", language="en")
    assert ([s.text for s in piece.segments], piece.seconds) == (["all"], 26.0)


def test_live_the_newest_words_of_a_stretch_that_goes_on():
    pipeline = FakePipeline(chunks=[[chunk(0.0, 3.0, "so far")], [chunk(0.0, 3.4, "so far so")]])
    transcriber = make(Factory(pipeline), [(10.0, 14.0)])
    piece = transcriber.transcribe_next(sound(16), "mic", language="en", heard=0.0)
    assert (piece.segments, piece.seconds, piece.transcribed) == ([], 8.0, False)
    assert piece.newest == [Segment(10_000, 13_000, "so far", "mic")]
    assert (piece.newest_from, piece.heard) == (10.0, 14.0)
    # Nothing was said since.
    again = transcriber.transcribe_next(sound(16), "mic", language="en", heard=13.8)
    assert again.newest is None and len(pipeline.calls) == 1
    assert transcriber.transcribe_next(sound(16), "mic", language="en", heard=13.0).newest is not None


def test_live_the_line_left_over_is_the_newest():
    lines = [chunk(0.0, 12.0, "one"), chunk(12.0, 24.0, "two"), chunk(24.0, 26.0, "th")]
    piece = make(Factory(FakePipeline(chunks=[lines])), [(1.0, 27.0)]).transcribe_next(
        sound(27), "mic", language="en", heard=20.0
    )
    assert ([s.text for s in piece.segments], piece.seconds) == (["one", "two"], 25.0)
    assert piece.newest == [Segment(25_000, 27_000, "th", "mic")]
    assert (piece.newest_from, piece.heard) == (25.0, 27.0)


def test_live_after_a_pause_the_newest_words_are_the_next_stretch():
    pipeline = FakePipeline(chunks=[[chunk(0.0, 3.0, "one")]])
    piece = make(Factory(pipeline), [(4.0, 7.0), (20.0, 22.0)]).transcribe_next(
        sound(23), "mic", language="en", heard=0.0
    )
    assert [s.text for s in piece.segments] == ["one"] and piece.newest is None


def test_live_it_tells_before_the_model_runs_and_only_then():
    pipeline = FakePipeline()
    transcriber = make(Factory(pipeline), [(0.0, 3.0)])
    told = []

    def look(heard):
        transcriber.transcribe_next(
            sound(3), "mic", language="en", heard=heard, on_model=lambda: told.append(len(pipeline.calls))
        )

    look(3.0)
    assert told == []
    look(0.0)
    assert told == [0] and len(pipeline.calls) == 1


def test_live_the_model_guesses_a_language_it_is_not_told():
    pipeline = FakePipeline()
    make(Factory(pipeline), [(0.0, 3.0)]).transcribe_next(sound(3), "mic", language=None, heard=0.0)
    ((_, kwargs),) = pipeline.calls
    assert "language" not in kwargs


def test_live_silence_is_passed_over_but_for_its_end():
    transcriber = make(Factory(), [])
    silent = np.zeros(20 * RATE, dtype=np.float32)
    for audio in (silent, sound(20)):
        piece = transcriber.transcribe_next(audio, "mic", language="en")
        assert (piece.segments, piece.seconds, piece.transcribed) == ([], 18.0, False)


def test_live_language_stays_unless_the_meeting_sounds_like_another():
    for heard, language in (["sv", "no", "en"], "no"), (["sv"], "sv"), (["no"], "no"):
        transcriber = make(Factory(FakePipeline(languages=heard)), [(0.0, 20.0)])
        assert transcriber.live_language([(sound(20), 1.0)], 0, ["no"], "no") == language


@pytest.mark.parametrize("first_guess", ["no", None])
def test_the_finished_transcript_has_the_same_language_with_and_without_live_text(
    conn, tmp_path, wav, monkeypatch, first_guess
):
    """A Swedish meeting with poor sound, of somebody with Norwegian meetings, began as a Norwegian one."""
    monkeypatch.setattr(store, "known_languages", lambda conn, meeting_id: ["no"])
    wav(100, name="mic.wav")
    meeting = store.create_meeting(
        conn, title="Sync", space="work", engine="ollama", audio_dir=str(tmp_path), label_speakers=False
    )
    store.update_meeting(conn, meeting.id, language=first_guess)
    # Three stretches of 20 seconds, then the halves of two: three fifths of the sound is in Swedish.
    heard = FakePipeline(languages=["sv", "is", "sv", "no", "sv", "no", "sv"])
    transcriber = make(Factory(heard), [(0.0, 20.0), (30.0, 50.0), (60.0, 80.0)])
    pipeline.transcribe(make_ctx(conn, transcriber=transcriber), meeting.id, lambda progress: None)
    assert store.get_meeting(conn, meeting.id).language == "sv"
    # And each stretch once more, for a second language.
    assert len(heard.detect_calls) == 7 + 3


def test_live_language_needs_the_speech_asked_for():
    transcriber = make(Factory(FakePipeline(languages=("<|no|>",))), [(0.0, 8.0)])
    assert transcriber.live_language([(sound(8), 1.0)], 15) is None
    assert transcriber.live_language([(sound(8), 1.0), (sound(8), 1.0)], 15) == "no"
    assert transcriber.live_language([(np.zeros(RATE, dtype=np.float32), 1.0)], 0) is None


def test_a_transcription_can_start_inside_the_track(wav):
    pipeline = FakePipeline(chunks=[[chunk(0.0, 1.0, "rest")]])
    progress = []
    result = make(Factory(pipeline), [(2.0, 4.0)]).transcribe(
        wav(20), "mic", language="en", start_s=12.0, on_progress=progress.append
    )
    assert result.segments == [Segment(14_000, 15_000, "rest", "mic")]
    assert progress[-1] == 1.0


def test_a_quiet_track_is_searched_for_speech_again_at_a_higher_level(wav):
    path = wav(20.0)
    audio, rate = sf.read(path, dtype="float32")
    sf.write(path, audio * 0.01, rate, subtype="PCM_16")
    heard = []

    def regions(track):
        heard.append(float(np.abs(track).max()))
        return [(1.0, 2.0)] if heard[-1] < 0.01 else [(1.0, 3.0), (12.0, 13.0)]

    pipeline = FakePipeline(chunks=[[chunk(0.0, 1.0, "one")], [chunk(0.0, 1.0, "two")]])
    transcriber = OpenVinoTranscriber(
        Settings(),
        pipeline_factory=Factory(pipeline),
        speech_regions=regions,
        resolve_model=lambda name, revision, on_progress=None: name,
    )

    result = transcriber.transcribe(path, "mic", language="en")

    assert heard[-1] > 10 * heard[-2]
    assert [length / RATE for length, _ in pipeline.calls] == [2.0, 1.0]
    assert [(s.start_ms, s.text) for s in result.segments] == [(1000, "one"), (12000, "two")]


def test_a_subtitle_credit_the_model_invents_is_left_out(wav):
    pipeline = FakePipeline(
        chunks=[[chunk(0.0, 1.0, "Takk for i dag."), chunk(1.0, 2.0, " Teksting av Nicolai Winther")]]
    )

    result = make(Factory(pipeline)).transcribe(wav(), "mic", language="no")

    assert [s.text for s in result.segments] == ["Takk for i dag."]


def test_live_a_quiet_track_is_raised_by_what_it_is_told():
    peaks = []

    def regions(track):
        peaks.append(float(np.abs(track).max()))
        return [(0.0, 8.0)] if peaks[-1] > 0.1 else []

    transcriber = OpenVinoTranscriber(
        Settings(),
        pipeline_factory=Factory(FakePipeline(languages=("<|no|>",))),
        speech_regions=regions,
        resolve_model=lambda name, revision, on_progress=None: name,
    )
    quiet = sound(20) * np.float32(0.02)
    assert transcriber.transcribe_next(quiet, "mic", language="no").transcribed is False
    assert len(peaks) == 1
    assert transcriber.transcribe_next(quiet, "mic", language="no", gain=30.0).transcribed is True
    assert transcriber.live_language([(quiet, 1.0)], 5) is None
    assert transcriber.live_language([(quiet, 30.0)], 5) == "no"


def test_the_rest_of_a_loud_track_is_not_raised(tmp_path):
    path = tmp_path / "mic.wav"
    sf.write(path, np.concatenate([sound(10), sound(10) * np.float32(0.01)]), RATE, subtype="PCM_16")
    looks = []
    transcriber = OpenVinoTranscriber(
        Settings(),
        pipeline_factory=Factory(),
        speech_regions=lambda track: looks.append(len(track) / RATE) or [],
        resolve_model=lambda name, revision, on_progress=None: name,
    )
    transcriber.transcribe(path, "mic", language="en", start_s=12.0)
    assert looks == [8.0]


def test_after_the_word_to_use_the_processor_no_other_device_is_tried(wav):
    factory = Factory()
    transcriber = make(factory, openvino_device="GPU")
    transcriber.transcribe(wav(), "mic", language="en")
    transcriber.use_processor()
    for _ in range(2):
        transcriber.transcribe(wav(), "mic", language="en")
    assert [device for _, device, _ in factory.calls] == ["GPU", "CPU"]


def second(wav, regions=((0.0, 480.0),), written="en", tracks=1, other=(), known=()):
    """What is found when the other languages are spoken from and until these seconds."""
    pipeline = FakePipeline()
    starts = []

    def vote(audio, seconds):
        assert len(audio) <= 30 * RATE
        at = round(float(audio[0]) * 1000, 2)
        starts.append(round(at))
        return [(next((code for code, start, end in other if start <= at < end), written), seconds)]

    found_in = make(Factory(pipeline), regions)
    found_in._vote = vote
    paths = [wav(480, name=f"{i}.wav") for i in range(tracks)]
    for path in paths:
        # Each sample tells when it is.
        sf.write(path, np.arange(480 * RATE, dtype=np.float32) / RATE / 1000, RATE, subtype="FLOAT")
    asked = []
    result = found_in.second_language(paths, written, lambda: asked.append(1), known)
    # A stop is noticed before each slow pass.
    assert len(asked) == len(starts)
    return result, starts


def test_a_second_language_is_found_also_when_nobody_pauses(wav):
    # One stretch of each quarter, then the one after the first in another language.
    assert second(wav, other=[("no", 240, 480)]) == ("no", [0, 120, 240, 360, 270])


def test_an_ordinary_meeting_takes_four_stretches(wav):
    assert second(wav) == (None, [0, 120, 240, 360])


def test_a_minute_in_another_language_is_enough_where_it_is_heard(wav):
    assert second(wav, other=[("no", 330, 390)]) == ("no", [0, 120, 240, 360, 390, 330])


def test_one_stretch_in_another_language_can_be_a_guess(wav):
    assert second(wav, other=[("no", 120, 150)]) == (None, [0, 120, 240, 360, 150, 90])
    assert second(wav, other=[("no", 0, 30), ("fr", 120, 150), ("de", 360, 390)])[0] is None
    # Twice the same, but with the first language on both sides. Never more than six.
    assert second(wav, other=[("no", 0, 30), ("no", 240, 270)]) == (None, [0, 120, 240, 360, 30, 270])


def test_three_stretches_far_apart_are_no_guess(wav):
    three = [("no", 0, 30), ("no", 120, 150), ("no", 360, 390)]
    assert second(wav, other=three) == ("no", [0, 120, 240, 360])


def test_neighbours_of_the_language_are_not_a_second_one(wav):
    assert second(wav, written="no", other=[("is", 0, 200), ("sv", 200, 480)])[0] is None
    assert second(wav, written="hr", other=[("sr", 0, 480)])[0] is None
    # Together they say that it is one of them.
    assert second(wav, other=[("no", 240, 270), ("sv", 270, 300)])[0] == "no"


def test_a_neighbour_of_the_persons_own_language_is_taken_for_it(wav):
    swedish = [("sv", 240, 270), ("sv", 270, 300)]
    assert second(wav, other=swedish)[0] == "sv"
    assert second(wav, other=swedish, known=["en", "no"])[0] == "no"
    assert second(wav, other=swedish, known=["no", "sv"])[0] == "sv"


def test_both_tracks_have_a_say_in_the_second_language(wav):
    assert second(wav, tracks=2, other=[("no", 240, 480)]) == ("no", [0, 240, 0, 240, 270])


def test_short_words_do_not_make_a_second_language(wav):
    regions = [(i * 10.0, i * 10.0 + 4) for i in range(8)]
    assert second(wav, regions, other=[("no", 50, 480)])[0] is None
    assert second(wav, [(0.0, 4.0)], other=[("no", 0, 480)]) == (None, [])
    assert second(wav, []) == (None, [])
    # One long window is heard in two halves.
    assert second(wav, [(0.0, 20.0)], other=[("no", 0, 480)]) == ("no", [0, 10])


def test_a_silent_track_leaves_the_look_to_the_other_one(wav):
    pipeline = FakePipeline(languages=["en"])
    transcriber = make(Factory(pipeline), [(0.0, 480.0)])
    paths = [wav(silent=True, name="mic.wav"), wav(480, name="system.wav")]
    assert transcriber.second_language(paths, "en", lambda: None) is None
    assert len(pipeline.detect_calls) == 4

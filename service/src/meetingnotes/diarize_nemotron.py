"""Speaker diarization with NVIDIA Nemotron 3 Diarization, run by OpenVINO on the CPU of this PC.

It finds the number of people itself, up to eight. The weights are downloaded once from Hugging Face
(see MODEL_FILES) and checked against the size and hash pinned there. The graph ships with the app: OpenVINO
reads the published one without an error and then gives wrong answers, see scripts/speaker_model_graph.py.
"""

import logging
import os
import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path

import numpy as np

from meetingnotes import diarize_sherpa, modelfiles
from meetingnotes.core.gaps import drop_long_silences, fill_silent_gaps
from meetingnotes.core.voices import FRAMES_PER_STEP as FRAMES
from meetingnotes.core.voices import (
    HOP,
    MAX_VOICES,
    VoiceMemory,
    input_frames,
    join_voices,
    step_count,
    voice_turns,
)
from meetingnotes.diarize_sherpa import (
    DAMAGED_AGAIN,
    LOAD_FAILED,
    RUN_FAILED,
    Fetcher,
    default_threads,
    models_folder,
)
from meetingnotes.modelfiles import ModelFile
from meetingnotes.ports import Diarizer, Progress, SpeakerTurn
from meetingnotes.speakers import SpeakersUnavailableError, not_installed
from meetingnotes.transcribe import SAMPLE_RATE, is_silent, load_track

log = logging.getLogger(__name__)

MODEL_NAME = "NVIDIA Nemotron 3 Diarization"
_REVISION = "353b6f8ad2cac3580e982d7fbdf0a010786b0406"
WEIGHTS = "nemotron_3_diarization_int8.onnx_data"
MODEL_FILES = (
    ModelFile(
        url="https://huggingface.co/onnx-community/Nemotron-3-Diarization-ONNX/resolve/"
        f"{_REVISION}/onnx/model_quantized.onnx_data",
        size=120_479_872,
        sha256="002d7483e1c865c35c82220fdb378f185ff213c6d35922b38ae421c8ec72c338",
        keep=((WEIGHTS, WEIGHTS),),
    ),
)
# Names WEIGHTS as the file beside it, so it is copied to where the weights are.
GRAPH_PATH = Path(__file__).parent / "assets" / "nemotron_3_diarization_int8.onnx"

# Steps of 80 ms the model hears at a time, and those after them it may look ahead at.
CHUNK_STEPS = 340
AHEAD_STEPS = 40
# How much of the progress is this model's when the slower one may have to take over.
SHARE_BEFORE_TOLD_COUNT = 0.1

# (input frames, memory) -> (logits per frame, one embedding per step, the embedding of silence)
Model = Callable[[np.ndarray, np.ndarray], tuple[np.ndarray, np.ndarray, np.ndarray]]
ModelFactory = Callable[[Path, int], Model]


def download_size(data_dir: Path) -> int:
    """Bytes still to download before labelling can run; 0 when the model is on this PC."""
    return modelfiles.download_bytes(models_folder(data_dir), MODEL_FILES)


def download_failed(reason: str) -> str:
    mb = round(sum(f.size for f in MODEL_FILES) / 1_000_000)
    return f"Speaker labels need a one-time download of about {mb} MB, and it could not be fetched: {reason}."


class NemotronDiarizer:
    def __init__(
        self,
        data_dir: Path,
        *,
        told_count: Diarizer,
        load: ModelFactory | None = None,
        fetch: Fetcher = modelfiles.fetch,
        threads: int | None = None,
        files: Sequence[ModelFile] = MODEL_FILES,
    ) -> None:
        """told_count can be told how many voices there are, which this model cannot. It takes over when
        the person says there are more than this model found or knows."""
        self._data_dir = data_dir
        self._folder = models_folder(data_dir)
        self._told_count = told_count
        self._load = load or load_model
        self._download = modelfiles.Download(files, self._folder, fetch)
        self._threads = threads or default_threads()
        self._files = files

    def diarize(
        self, audio_path: Path, *, on_progress: Progress | None = None, speakers: int | None = None
    ) -> list[SpeakerTurn]:
        report = on_progress or (lambda p: None)
        first_share = 0.0
        if speakers is None or speakers <= MAX_VOICES:
            first_share = 1.0 if speakers is None else SHARE_BEFORE_TOLD_COUNT
            turns = self._find(audio_path, speakers, report, first_share)
            found = len({t.label for t in turns})
            # Where no voice was found, a number does not help.
            if speakers is None or not found or found >= speakers:
                report(1.0)
                return turns
        log.info("%d speakers asked for: the model that can be told a number takes over", speakers)
        # Its own download is counted from 0 to 1 before the labelling is.
        labelling = not diarize_sherpa.download_size(self._data_dir)

        def rest(p: float) -> None:
            nonlocal labelling
            labelling = labelling or p == 0
            report(first_share + (1 - first_share) * p if labelling else first_share)

        return self._told_count.diarize(audio_path, on_progress=rest, speakers=speakers)

    def fetch_ahead(self) -> None:
        self._download.start()

    def is_fetching(self) -> bool:
        return self._download.goes_on()

    def wait_for_model(self, on_progress: Progress, seconds: float) -> bool:
        # A damaged file counts as here until it is removed.
        modelfiles.remove_damaged(self._folder, self._files)
        self._download.start()
        try:
            here = self._download.wait(on_progress, seconds)
        except modelfiles.DownloadError as exc:
            raise SpeakersUnavailableError(download_failed(str(exc))) from None
        if here:
            # Labelling progress starts again from 0 after the download's.
            on_progress(0.0)
        return here

    def _find(
        self, audio_path: Path, speakers: int | None, report: Progress, share: float
    ) -> list[SpeakerTurn]:
        audio = load_track(audio_path)
        if is_silent(audio):
            return []
        self._get_files(report)
        voices = self._voices(audio, lambda p: report(p * share))
        turns = voice_turns(voices if speakers is None else join_voices(voices, speakers))
        seconds, found = len(audio) / SAMPLE_RATE, len({t.label for t in turns})
        log.info("diarized %.0f s of audio: %d turns, %d speakers", seconds, len(turns), found)
        return turns

    def _get_files(self, report: Progress) -> None:
        modelfiles.remove_damaged(self._folder, self._files)
        if not modelfiles.missing(self._folder, self._files):
            return
        log.info("downloading the speaker model")
        try:
            self._download.start()
            self._download.wait(report)
        except modelfiles.DownloadError as exc:
            raise SpeakersUnavailableError(download_failed(str(exc))) from None
        modelfiles.remove_damaged(self._folder, self._files)
        if modelfiles.missing(self._folder, self._files):
            raise SpeakersUnavailableError(DAMAGED_AGAIN)
        # Labelling progress starts again from 0 after the download's.
        report(0.0)

    def _voices(self, audio: np.ndarray, report: Progress) -> np.ndarray:
        # Loaded for each run: it takes about a second, and holds several hundred MB while it is loaded.
        try:
            model = self._load(self._folder, self._threads)
        except SpeakersUnavailableError:
            raise
        except Exception as exc:
            # The library's own text can hold paths; the class name says enough.
            raise SpeakersUnavailableError(LOAD_FAILED.format(type(exc).__name__)) from None
        # The long ones first, or a gap found inside one is filled and breaks it up.
        start, end, filled = drop_long_silences(audio)
        call = audio[start:end]
        if len(call) < len(audio) or filled:
            seconds = [start / SAMPLE_RATE, (len(audio) - end) / SAMPLE_RATE]
            log.info("left out silence at the start and the end (%.2f and %.2f s)", *seconds)
            log.info("filled %d other long silences", filled)
        filled = fill_silent_gaps(call)
        if filled:
            log.info("filled %d short silent gaps for the speaker model", filled)
        voices = voice_probabilities(model, call, report)
        before = start // HOP
        after = max(0, len(audio) // HOP - before - len(voices))
        return np.pad(voices, ((before, after), (0, 0)))


def put_graph(folder: Path) -> Path:
    """The graph beside the weights. Written whole or not at all, as another process may be reading it."""
    target = folder / GRAPH_PATH.name
    data = GRAPH_PATH.read_bytes()
    if target.is_file() and target.read_bytes() == data:
        return target
    handle, name = tempfile.mkstemp(dir=folder, prefix=".", suffix=modelfiles.PART_SUFFIX)
    with os.fdopen(handle, "wb") as out:
        out.write(data)
    os.replace(name, target)
    return target


def load_model(folder: Path, threads: int) -> Model:
    # `import openvino` loads its conversion tools, which send a usage event unless opted out.
    os.environ.setdefault("OPENVINO_TELEMETRY_OPTOUT", "1")
    try:
        import openvino as ov
    except ImportError as exc:
        raise SpeakersUnavailableError(not_installed()) from exc
    graph = put_graph(folder)
    core = ov.Core()
    # Read into memory, so Windows can still replace or delete the file.
    core.set_property({"ENABLE_MMAP": False})
    compiled = core.compile_model(
        core.read_model(str(graph)),
        "CPU",
        # f32 also on processors where OpenVINO would pick bf16, so the voices found match other PCs.
        {"INFERENCE_NUM_THREADS": threads, "INFERENCE_PRECISION_HINT": "f32"},
    )
    log.info("speaker model loaded on the CPU, %d threads", threads)

    def run(frames: np.ndarray, memory: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        steps = len(memory) + len(frames) // FRAMES
        result = compiled(
            {
                "input_features": frames[None],
                "cached_embeds": memory[None],
                "attention_mask": np.ones((1, steps), dtype=np.int64),
            }
        )
        return (
            np.array(result["logits"])[0],
            np.array(result["chunk_embeds"])[0],
            np.array(result["silence_embeds"]).reshape(-1),
        )

    return run


def voice_probabilities(model: Model, audio: np.ndarray, report: Progress) -> np.ndarray:
    """How likely each of MAX_VOICES voices is speaking, per 10 ms frame."""
    memory = VoiceMemory()
    total = step_count(len(audio))
    out = [np.zeros((0, MAX_VOICES), dtype=np.float32)]
    for start in range(0, total, CHUNK_STEPS):
        end = min(start + CHUNK_STEPS, total)
        heard = min(end + AHEAD_STEPS, total)
        frames = input_frames(audio, start, heard)
        before = memory.steps
        try:
            logits, steps, silence = model(frames, before)
        except Exception as exc:
            raise SpeakersUnavailableError(RUN_FAILED.format(type(exc).__name__)) from None
        voices = 1 / (1 + np.exp(-np.clip(logits, -50, 50)))
        first = len(before) * FRAMES
        out.append(voices[first : first + (end - start) * FRAMES])
        # Only the steps this chunk answered for; those it looked ahead at come again with the next.
        new = steps[-(heard - start) :][: end - start]
        memory.add(new, voices.reshape(-1, FRAMES, MAX_VOICES).mean(axis=1), silence)
        report(end / total)
    # Without the empty frames that filled up the last step.
    return np.concatenate(out)[: len(audio) // HOP]

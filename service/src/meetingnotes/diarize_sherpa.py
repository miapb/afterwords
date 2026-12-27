"""Speaker diarization with sherpa-onnx, on the CPU of this PC, for when the person gives a number of people
that diarize_nemotron.py cannot meet. Finding the number by itself is what it does worst.

The two model files are downloaded once from the sherpa-onnx releases on GitHub (see MODEL_FILES)
and checked against the sizes and hashes pinned there. The audio goes to the model in memory.
"""

import logging
import os
import threading
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import numpy as np

from meetingnotes import modelfiles, runtime
from meetingnotes.modelfiles import ModelFile
from meetingnotes.ports import Progress, SpeakerTurn
from meetingnotes.speakers import SpeakersUnavailableError
from meetingnotes.transcribe import SAMPLE_RATE, is_silent, load_track

log = logging.getLogger(__name__)

_RELEASES = "https://github.com/k2-fsa/sherpa-onnx/releases/download"
SEGMENTATION = "pyannote-segmentation-3-0.onnx"
EMBEDDING = "3dspeaker_speech_eres2net_sv_en_voxceleb_16k.onnx"
MODEL_FILES = (
    ModelFile(
        url=f"{_RELEASES}/speaker-segmentation-models/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2",
        size=6_958_444,
        sha256="24615ee884c897d9d2ba09bb4d30da6bb1b15e685065962db5b02e76e4996488",
        keep=(
            (SEGMENTATION, "sherpa-onnx-pyannote-segmentation-3-0/model.onnx"),
            ("pyannote-segmentation-3-0-LICENSE.txt", "sherpa-onnx-pyannote-segmentation-3-0/LICENSE"),
        ),
        checked=(
            (SEGMENTATION, 5_992_913, "220ad67ca923bef2fa91f2390c786097bf305bceb5e261d4af67b38e938e1079"),
        ),
    ),
    ModelFile(
        url=f"{_RELEASES}/speaker-recongition-models/{EMBEDDING}",
        size=26_485_264,
        sha256="c4947caf150b8502fdd75bbe4089b971ab1ec42e90ee3ba547faca2cde44d9ee",
        keep=((EMBEDDING, EMBEDDING),),
    ),
)
# Higher merges more. Measured on real meetings with 3 and 8 people over a call: 0.7 and 0.8 split
# each voice into several, 0.9 gave the right count, 0.95 began to merge two people.
CLUSTER_THRESHOLD = 0.9
MIN_DURATION_ON_S = 0.3
MIN_DURATION_OFF_S = 0.5
MAX_THREADS = 8
LOAD_FAILED = "The speaker model could not be loaded ({}); labelling can be tried again."
RUN_FAILED = "The speaker model failed on this audio ({})."
DAMAGED_AGAIN = (
    "The speaker model files on this PC did not match their checksums, even after downloading them "
    "again; delete the models/speakers folder in the data folder and try again."
)

EngineFactory = Callable[[Path, int], Any]
Fetcher = Callable[..., None]


def models_folder(data_dir: Path) -> Path:
    return data_dir / "models" / "speakers"


def download_size(data_dir: Path) -> int:
    """Bytes still to download before labelling can run; 0 when the models are on this PC."""
    return modelfiles.download_bytes(models_folder(data_dir), MODEL_FILES)


def default_threads() -> int:
    return min(MAX_THREADS, max(1, (os.cpu_count() or 2) // 2))


def download_failed(reason: str) -> str:
    mb = round(sum(f.size for f in MODEL_FILES) / 1_000_000)
    return f"Speaker labels need a one-time download of about {mb} MB, and it could not be fetched: {reason}."


class SherpaDiarizer:
    def __init__(
        self,
        data_dir: Path,
        *,
        make_engine: EngineFactory | None = None,
        fetch: Fetcher = modelfiles.fetch,
        threads: int | None = None,
        files: Sequence[ModelFile] = MODEL_FILES,
    ) -> None:
        self._folder = models_folder(data_dir)
        self._files = files
        self._make_engine = make_engine or load_engine
        self._fetch = fetch
        self._threads = threads or default_threads()
        self._lock = threading.Lock()
        self._engine: Any = None
        self._speakers: int | None = None

    def diarize(
        self, audio_path: Path, *, on_progress: Progress | None = None, speakers: int | None = None
    ) -> list[SpeakerTurn]:
        report = on_progress or (lambda p: None)
        audio = load_track(audio_path)
        if is_silent(audio):
            report(1.0)
            return []
        # Held for the whole run: the number of voices is set on the one loaded engine.
        with self._lock:
            engine = self._load(report)
            if speakers != self._speakers:
                engine.set_config(engine_config(self._folder, self._threads, speakers))
                self._speakers = speakers
            turns = run_engine(engine, audio, report)
        report(1.0)
        log.info(
            "diarized %.0f s of audio: %d turns, %d speakers",
            len(audio) / SAMPLE_RATE,
            len(turns),
            len({t.label for t in turns}),
        )
        return turns

    def _load(self, report: Progress) -> Any:
        if self._engine is not None:
            return self._engine
        # Checked on every load, not only after a download: sherpa-onnx's native code can end the
        # whole process on a broken model file instead of raising.
        modelfiles.remove_damaged(self._folder, self._files)
        if modelfiles.missing(self._folder, self._files):
            log.info("downloading the speaker models")
            try:
                self._fetch(self._files, self._folder, on_progress=report)
            except modelfiles.DownloadError as exc:
                raise SpeakersUnavailableError(download_failed(str(exc))) from None
            if modelfiles.remove_damaged(self._folder, self._files) or modelfiles.missing(
                self._folder, self._files
            ):
                raise SpeakersUnavailableError(DAMAGED_AGAIN)
            # Labelling progress starts again from 0 after the download's.
            report(0.0)
        try:
            self._engine = self._make_engine(self._folder, self._threads)
        except SpeakersUnavailableError:
            raise
        except Exception as exc:
            # The library's own text can hold paths; the class name says enough.
            raise SpeakersUnavailableError(LOAD_FAILED.format(type(exc).__name__)) from None
        return self._engine


def install_hint() -> str:
    return runtime.hint("run `uv sync` in the service folder", runtime.REINSTALL)


def import_sherpa() -> Any:
    try:
        import sherpa_onnx
    except ImportError as exc:
        raise SpeakersUnavailableError(f"Speaker labels are not installed: {install_hint()}.") from exc
    return sherpa_onnx


def engine_config(folder: Path, threads: int, speakers: int | None = None) -> Any:
    """speakers fixes the number of voices; without it the threshold decides how many there are."""
    so = import_sherpa()
    return so.OfflineSpeakerDiarizationConfig(
        segmentation=so.OfflineSpeakerSegmentationModelConfig(
            pyannote=so.OfflineSpeakerSegmentationPyannoteModelConfig(model=str(folder / SEGMENTATION)),
            num_threads=threads,
        ),
        embedding=so.SpeakerEmbeddingExtractorConfig(model=str(folder / EMBEDDING), num_threads=threads),
        clustering=so.FastClusteringConfig(num_clusters=speakers or -1, threshold=CLUSTER_THRESHOLD),
        min_duration_on=MIN_DURATION_ON_S,
        min_duration_off=MIN_DURATION_OFF_S,
    )


def load_engine(folder: Path, threads: int) -> Any:
    so = import_sherpa()
    config = engine_config(folder, threads)
    if not config.validate():
        raise SpeakersUnavailableError("The speaker model files could not be used: delete models/speakers.")
    engine = so.OfflineSpeakerDiarization(config)
    if engine.sample_rate != SAMPLE_RATE:
        raise SpeakersUnavailableError(f"The speaker model expects {engine.sample_rate} Hz audio.")
    log.info("speaker models loaded on the CPU, %d threads", threads)
    return engine


def run_engine(engine: Any, audio: np.ndarray, report: Progress) -> list[SpeakerTurn]:
    failure: list[BaseException] = []

    def callback(done: int, total: int) -> int:
        try:
            report(min(done / total, 1.0) if total else 0.0)
        except BaseException as exc:
            # An exception cannot cross into the library; a non-zero answer stops it instead.
            failure.append(exc)
            return 1
        return 0

    try:
        result = engine.process(np.ascontiguousarray(audio, dtype=np.float32), callback=callback)
    except Exception as exc:
        if failure:
            raise failure[0] from None
        raise SpeakersUnavailableError(RUN_FAILED.format(type(exc).__name__)) from None
    if failure:
        raise failure[0]
    turns = [
        SpeakerTurn(round(s.start * 1000), round(s.end * 1000), f"SPEAKER_{s.speaker:02d}")
        for s in result.sort_by_start_time()
    ]
    return sorted(turns, key=lambda t: (t.start_ms, t.end_ms, t.label))

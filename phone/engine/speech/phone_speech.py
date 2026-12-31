"""The speech model on a phone: whisper.cpp in the shape of OpenVINO's pipeline, so that the service's own
OpenVinoTranscriber does everything around it as on the PC."""

import ctypes
import functools
import os
from collections.abc import Callable
from ctypes import POINTER, c_bool, c_char_p, c_float, c_int, c_int64, c_void_p
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
from meetingnotes.transcribe import SAMPLE_RATE
from meetingnotes.transcribe_openvino import OpenVinoTranscriber

ON_PASS = ctypes.CFUNCTYPE(c_bool)
FLOATS = POINTER(c_float)
# More are slower on a phone: the rest of its cores are small ones that the others then wait for.
THREADS = min(4, os.cpu_count() or 4)
# The model hears the first 30 seconds of what it gets.
PASS_SAMPLES = 30 * SAMPLE_RATE
VOICES_FILE = "silero-v6.2.0-ggml.bin"


class SpeechError(RuntimeError):
    pass


@functools.cache
def library() -> Any:
    lib = ctypes.CDLL(os.environ["PHONE_SPEECH_LIBRARY"])
    calls: dict[str, tuple[Any, list[Any]]] = {
        "phone_quiet": (None, []),
        "phone_open": (c_void_p, [c_char_p, c_bool, c_int]),
        "phone_heads": (c_int, [c_bool]),
        "phone_run": (c_int, [c_void_p, FLOATS, c_int, c_int, c_char_p, c_char_p, ON_PASS]),
        "phone_language": (c_int, [c_void_p, FLOATS, c_int, c_int]),
        "phone_token_at": (c_int64, [c_void_p, c_int, c_int]),
        "phone_open_voices": (c_void_p, [c_char_p, c_int]),
        "whisper_free": (None, [c_void_p]),
        "whisper_lang_str": (c_char_p, [c_int]),
        "whisper_token_eot": (c_int, [c_void_p]),
        "whisper_token_count": (c_int, [c_void_p, c_char_p]),
        "whisper_full_lang_id": (c_int, [c_void_p]),
        "whisper_full_n_segments": (c_int, [c_void_p]),
        "whisper_full_get_segment_t0": (c_int64, [c_void_p, c_int]),
        "whisper_full_get_segment_t1": (c_int64, [c_void_p, c_int]),
        "whisper_full_n_tokens": (c_int, [c_void_p, c_int]),
        "whisper_full_get_token_id": (c_int, [c_void_p, c_int, c_int]),
        "whisper_full_get_token_text": (c_char_p, [c_void_p, c_int, c_int]),
        "whisper_vad_detect_speech": (c_bool, [c_void_p, FLOATS, c_int]),
        "whisper_vad_n_probs": (c_int, [c_void_p]),
        "whisper_vad_probs": (FLOATS, [c_void_p]),
    }
    for name, (answer, takes) in calls.items():
        call = getattr(lib, name)
        call.restype, call.argtypes = answer, takes
    lib.phone_quiet()
    return lib


@dataclass(frozen=True)
class Chunk:
    start_ts: float
    end_ts: float
    text: str


@dataclass(frozen=True)
class SaidWord:
    start_ts: float
    end_ts: float
    word: str


@dataclass(frozen=True)
class Answer:
    language: str
    chunks: list[Chunk] | None = None
    words: list[SaidWord] | None = None


class Tokenizer:
    def __init__(self, pipeline: "WhisperPipeline") -> None:
        self._pipeline = pipeline

    def encode(self, text: str, **_same_as_always: Any) -> Any:
        """Only as much of OpenVINO's answer as the service looks at: how many tokens there are."""
        count = library().whisper_token_count(self._pipeline.model, text.encode())
        return SimpleNamespace(input_ids=SimpleNamespace(data=np.empty((1, count), dtype=np.int64)))


def _sound(audio: np.ndarray) -> tuple[np.ndarray, Any]:
    sound = np.ascontiguousarray(audio, dtype=np.float32)
    return sound, sound.ctypes.data_as(FLOATS)


class WhisperPipeline:
    def __init__(self, path: str, *, gpu: bool = True) -> None:
        lib = library()
        heads = lib.phone_heads("turbo" in Path(path).name)
        self.model = lib.phone_open(os.fsencode(path), gpu, heads)
        if not self.model:
            raise SpeechError("the speech model could not be opened")

    def __del__(self) -> None:
        if getattr(self, "model", None):
            library().whisper_free(self.model)
            self.model = None

    def get_tokenizer(self) -> Tokenizer:
        return Tokenizer(self)

    def generate(
        self,
        audio: np.ndarray,
        *,
        language: str | None = None,
        hotwords: str | None = None,
        streamer: Callable[[str], bool] | None = None,
        max_new_tokens: int | None = None,
        word_timestamps: bool = False,
        **_same_as_always: Any,
    ) -> Answer:
        lib = library()
        sound, pointer = _sound(audio)
        if max_new_tokens == 1:
            found = lib.phone_language(self.model, pointer, min(len(sound), PASS_SAMPLES), THREADS)
            if found < 0:
                raise SpeechError("the language could not be heard")
            return Answer(lib.whisper_lang_str(found).decode())
        # Kept in a name, or Python lets go of it while the model still calls it.
        on_pass = ON_PASS((lambda: not streamer("")) if streamer else 0)
        code = (language or "auto").strip("<|>")
        words = hotwords.encode() if hotwords else None
        if lib.phone_run(self.model, pointer, len(sound), THREADS, code.encode(), words, on_pass) != 0:
            raise SpeechError("the speech model stopped")
        chunks, said = self._read(len(sound) / SAMPLE_RATE)
        spoken = lib.whisper_lang_str(lib.whisper_full_lang_id(self.model)).decode()
        return Answer(spoken, chunks, said if word_timestamps else None)

    def _read(self, length: float) -> tuple[list[Chunk], list[SaidWord]]:
        lib, model = library(), self.model
        end_of_text = lib.whisper_token_eot(model)
        chunks: list[Chunk] = []
        words: list[SaidWord] = []
        for i in range(lib.whisper_full_n_segments(model)):
            start = lib.whisper_full_get_segment_t0(model, i) / 100
            end = min(lib.whisper_full_get_segment_t1(model, i) / 100, length)
            # A letter such as å can be cut between two tokens, so only whole words are made into text.
            parts: list[tuple[float, bytes]] = []
            for j in range(lib.whisper_full_n_tokens(model, i)):
                if lib.whisper_full_get_token_id(model, i, j) >= end_of_text:
                    continue
                piece = lib.whisper_full_get_token_text(model, i, j)
                at = lib.phone_token_at(model, i, j) / 100
                if parts and not piece.startswith(b" "):
                    parts[-1] = (parts[-1][0], parts[-1][1] + piece)
                else:
                    parts.append((at, piece))
            text = b"".join(piece for _, piece in parts).decode(errors="ignore")
            if not text.strip():
                continue
            chunks.append(Chunk(start, end, text))
            begins = [min(max(at, start), end) for at, _ in parts] + [end]
            for (_, piece), begin, until in zip(parts, begins, begins[1:], strict=False):
                words.append(SaidWord(begin, max(begin, until), piece.decode(errors="ignore")))
        return chunks, words


@functools.cache
def _voices(folder: str) -> Any:
    found = library().phone_open_voices(os.fsencode(Path(folder) / VOICES_FILE), THREADS)
    if not found:
        raise SpeechError("the voice model could not be opened")
    return found


def speech_probabilities(audio: np.ndarray, folder: Path) -> np.ndarray:
    """One for each 512 samples, as meetingnotes.silero gives them."""
    lib, voices = library(), _voices(str(folder))
    sound, pointer = _sound(audio)
    if not lib.whisper_vad_detect_speech(voices, pointer, len(sound)):
        raise SpeechError("the voices could not be heard")
    return np.ctypeslib.as_array(lib.whisper_vad_probs(voices), (lib.whisper_vad_n_probs(voices),)).copy()


def make_transcriber(settings: Any, folder: Path, model: str) -> OpenVinoTranscriber:
    """The PC's transcriber with the models in this folder."""
    from meetingnotes import transcribe_openvino

    transcribe_openvino.speech_probabilities = lambda audio: speech_probabilities(audio, folder)
    return OpenVinoTranscriber(
        settings,
        pipeline_factory=lambda path, device, _properties: WhisperPipeline(path, gpu=device.upper() != "CPU"),
        resolve_model=lambda *_: str(folder / model),
    )


__all__ = ["WhisperPipeline", "make_transcriber", "speech_probabilities"]

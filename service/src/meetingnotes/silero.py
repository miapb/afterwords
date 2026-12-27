"""Silero voice detection (the model file ships with the package) run by OpenVINO on the CPU."""
import functools
import os
from pathlib import Path
from typing import Any

import numpy as np

from meetingnotes.core.speech_timestamps import model_frames
from meetingnotes.transcribe import TranscriberUnavailableError, openvino_missing

MODEL_PATH = Path(__file__).parent / "assets" / "silero_vad_v6.onnx"
STATE_SHAPE = (1, 1, 128)
# Frames per model call, the recurrent state carried across: the same split as faster-whisper.
BATCH_FRAMES = 10_000


@functools.cache
def _compiled_model() -> Any:
    # `import openvino` loads its conversion tools, which send a usage event unless opted out.
    os.environ.setdefault("OPENVINO_TELEMETRY_OPTOUT", "1")
    try:
        import openvino as ov
    except ImportError as exc:
        raise TranscriberUnavailableError(openvino_missing()) from exc
    core = ov.Core()
    # f32 also on processors where OpenVINO would pick bf16, so probabilities match other PCs.
    return core.compile_model(
        core.read_model(str(MODEL_PATH)), "CPU", {"INFERENCE_PRECISION_HINT": "f32"}
    )


def speech_probabilities(audio: np.ndarray) -> np.ndarray:
    """One probability of speech per 512 samples (32 ms at 16 kHz)."""
    frames = model_frames(audio)
    request = _compiled_model().create_infer_request()
    h = np.zeros(STATE_SHAPE, dtype=np.float32)
    c = np.zeros(STATE_SHAPE, dtype=np.float32)
    out = []
    for i in range(0, len(frames), BATCH_FRAMES):
        result = request.infer({"input": frames[i : i + BATCH_FRAMES], "h": h, "c": c})
        out.append(np.array(result["speech_probs"]).ravel())
        h, c = np.array(result["hn"]), np.array(result["cn"])
    return np.concatenate(out)

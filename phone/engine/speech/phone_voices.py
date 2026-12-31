"""The PC's voice detection with numpy alone: the same model file and the same answers, on a phone that has no
OpenVINO. (whisper.cpp has a version of this model too, but that one leaves out more of quiet speech.)"""

import functools
from pathlib import Path
from typing import Any

import numpy as np

from meetingnotes.core.speech_timestamps import model_frames

SIZE = 128
# Frames worked out together, so that three hours don't need gigabytes: about a minute of sound.
TOGETHER = 2_000
Weights = dict[str, np.ndarray]


def _fields(data: memoryview) -> Any:
    """The numbered parts of a protobuf message, which is what a model file is."""
    at = 0

    def number() -> int:
        nonlocal at
        value = shift = 0
        while True:
            byte = data[at]
            at += 1
            value |= (byte & 127) << shift
            shift += 7
            if byte < 128:
                return value

    while at < len(data):
        key = number()
        if key & 7 == 0:
            yield key >> 3, number()
            continue
        size = number() if key & 7 == 2 else {1: 8, 5: 4}[key & 7]
        yield key >> 3, data[at : at + size]
        at += size


@functools.cache
def weights(path: Path) -> Weights:
    """The tables of 32-bit numbers in an ONNX file, by name."""
    model = memoryview(path.read_bytes())
    graph = next(part for field, part in _fields(model) if field == 7)
    found: Weights = {}
    for field, tensor in _fields(graph):
        if field != 5:
            continue
        shape: list[int] = []
        name, kind, raw = "", 0, None
        for part, value in _fields(tensor):
            if part == 1 and isinstance(value, int):
                shape.append(value)
            elif part == 1:
                shape += _numbers(value)
            elif part == 2:
                kind = value
            elif part == 8:
                name = bytes(value).decode()
            elif part == 9:
                raw = value
        if kind == 1 and raw is not None:
            found[name] = np.frombuffer(raw, dtype="<f4").reshape(shape)
    return found


def _numbers(data: memoryview) -> list[int]:
    values, value, shift = [], 0, 0
    for byte in data:
        value |= (byte & 127) << shift
        shift += 7
        if byte < 128:
            values.append(value)
            value = shift = 0
    return values


def _layer(steps: np.ndarray, w: Weights, layer: int, stride: int) -> np.ndarray:
    """Each step together with the one before and the one after it. (frames, steps, values)"""
    kernel = w[f"encoder.conv_layers.{layer}.weight"]
    padded = np.pad(steps, ((0, 0), (1, 1), (0, 0)))
    at = np.arange(0, steps.shape[1], stride)
    near = np.concatenate([padded[:, at], padded[:, at + 1], padded[:, at + 2]], axis=2)
    flat = np.concatenate([kernel[:, :, 0], kernel[:, :, 1], kernel[:, :, 2]], axis=1)
    return np.maximum(near @ flat.T + w[f"encoder.conv_layers.{layer}.bias"], 0)


def _heard(frames: np.ndarray, w: Weights) -> np.ndarray:
    padded = np.pad(frames, ((0, 0), (128, 128)), mode="reflect")
    windows = np.lib.stride_tricks.sliding_window_view(padded, 256, axis=1)[:, 128::128]
    waves = windows @ w["encoder.feature_extractor.forward_basis_buffer"][:, 0].T
    steps = np.sqrt(waves[:, :, :129] ** 2 + waves[:, :, 129:] ** 2)
    for layer, stride in enumerate((1, 2, 2, 1)):
        steps = _layer(steps, w, layer, stride)
    return steps[:, 0]


def speech_probabilities(audio: np.ndarray, path: Path) -> np.ndarray:
    """One probability of speech per 512 samples, as meetingnotes.silero gives them."""
    w = weights(path)
    of_input, of_memory = w["onnx::LSTM_209"][0], w["onnx::LSTM_210"][0].T
    bias = w["onnx::LSTM_211"][0]
    bias = bias[: 4 * SIZE] + bias[4 * SIZE :]
    last, last_bias = w["decoder.conv1d.weight"][0, :, 0], w["decoder.conv1d.bias"][0]
    frames = model_frames(audio)
    h, c = np.zeros(SIZE, dtype=np.float32), np.zeros(SIZE, dtype=np.float32)
    out = np.empty(len(frames), dtype=np.float32)
    for start in range(0, len(frames), TOGETHER):
        inputs = _heard(frames[start : start + TOGETHER], w) @ of_input.T + bias
        for i, x in enumerate(inputs, start):
            x += h @ of_memory
            gates = 1 / (1 + np.exp(-x[: 3 * SIZE]))
            c = gates[2 * SIZE :] * c + gates[:SIZE] * np.tanh(x[3 * SIZE :])
            h = gates[SIZE : 2 * SIZE] * np.tanh(c)
            out[i] = np.maximum(h, 0) @ last
    return 1 / (1 + np.exp(-(out + last_bias)))

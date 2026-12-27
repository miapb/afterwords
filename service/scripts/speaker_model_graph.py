"""Makes src/meetingnotes/assets/nemotron_3_diarization_int8.onnx from the published graph.

    uv run --no-project --with onnx==1.24.0 python scripts/speaker_model_graph.py model_quantized.onnx <asset>

Get model_quantized.onnx from the `onnx` folder of onnx-community/Nemotron-3-Diarization-ONNX on
Hugging Face, at the revision in diarize_nemotron.py. The weights file is used as it is.

Its 62 RotaryEmbedding nodes get one start position, 0, for the whole sequence. ONNX Runtime counts on
from there; OpenVINO (seen with 2026.5.1) takes it as the position of every step, gives no error, and
finds the wrong voices. With every position written out both give the same answers. The weights are also
given the name they have on the person's PC.
"""

import argparse
import hashlib
from pathlib import Path

import numpy as np
import onnx
from onnx import helper, numpy_helper

SOURCE_SHA256 = "fff7d18c7439c9fdc1c6c4dfec924cb42d3344264ca879780dfaf7ee886e6c1e"
WEIGHTS = "nemotron_3_diarization_int8.onnx_data"
ROTARY_NODES = 62


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("source", type=Path)
    parser.add_argument("target", type=Path)
    args = parser.parse_args()
    data = args.source.read_bytes()
    if hashlib.sha256(data).hexdigest() != SOURCE_SHA256:
        parser.error("this is not the published graph the change was made for")
    model = onnx.load_model_from_string(data)
    write_positions(model.graph)
    for tensor in model.graph.initializer:
        for entry in tensor.external_data:
            if entry.key == "location":
                entry.value = WEIGHTS
    onnx.save(model, args.target)
    print(args.target.name, args.target.stat().st_size, hashlib.sha256(args.target.read_bytes()).hexdigest())


def write_positions(graph: onnx.GraphProto) -> None:
    for name, value in (("zero", 0), ("one", 1), ("axis", [0])):
        graph.initializer.append(numpy_helper.from_array(np.array(value, np.int64), f"positions/{name}"))
    zero, one, count = "positions/zero", "positions/one", "positions/count"
    added = [
        helper.make_node("Shape", ["inputs_embeds"], ["positions/shape"]),
        helper.make_node("Gather", ["positions/shape", one], [count], axis=0),
        helper.make_node("Range", [zero, count, one], ["positions/range"]),
        helper.make_node("Unsqueeze", ["positions/range", "positions/axis"], ["positions/all"]),
    ]
    rotary = [node for node in graph.node if node.op_type == "RotaryEmbedding"]
    if len(rotary) != ROTARY_NODES:
        raise SystemExit(f"expected {ROTARY_NODES} RotaryEmbedding nodes, found {len(rotary)}")
    for node in rotary:
        node.input[1] = "positions/all"
    nodes = list(graph.node)
    after = next(i for i, node in enumerate(nodes) if "inputs_embeds" in node.output) + 1
    nodes[after:after] = added
    del graph.node[:]
    graph.node.extend(nodes)


if __name__ == "__main__":
    main()

"""Deletes the parts of OpenVINO and sherpa-onnx that the app does not use, and checks that the rest works.

    runtime/python.exe -I -B leave_out.py <runtime folder>    (runtime/bin/python3 on Linux)

Exits 1 when a part has another name than it had, as after an update of a library: look then whether the list
still fits. Keep OpenVINO's ONNX part, which reads the models for voices and speakers, and its GGUF part, which
openvino_genai does not load without.
"""

import os
import subprocess
import sys
from pathlib import Path

WINDOWS = sys.platform == "win32"
EXTENSION = ".pyd" if WINDOWS else ".so"
UNUSED = [
    # Read models made with other tools.
    *(f"openvino/libs/*openvino_{tool}_frontend.*"
      for tool in ("tensorflow", "tensorflow_lite", "pytorch", "paddle", "jax")),
    # Their way into Python.
    *(f"openvino/frontend/{tool}/py_{tool}_frontend.*{EXTENSION}" for tool in ("tensorflow", "pytorch", "paddle", "jax")),
    # For programs in C and C++. Python has its own.
    "sherpa_onnx/lib/*sherpa-onnx-c-api.*",
    "sherpa_onnx/lib/*sherpa-onnx-cxx-api.*",
    # The NPU: it needs minutes for its first start and is slower than the graphics of the same PC.
    "openvino/libs/*openvino_intel_npu_*",
]
# The build PC may have no graphics chip to try it with. Without this part everyone gets the slower processor.
NEEDED = "openvino/libs/*openvino_intel_gpu_plugin.*"
CHECK = """
import openvino, openvino_genai, sherpa_onnx
from meetingnotes.silero import MODEL_PATH
core = openvino.Core()
assert "CPU" in core.available_devices
core.compile_model(core.read_model(str(MODEL_PATH)), "CPU")
"""


def main(runtime: Path) -> int:
    site = runtime / ("Lib/site-packages" if WINDOWS else "lib/python3.14/site-packages")
    freed = 0
    for pattern in UNUSED:
        files = list(site.glob(pattern))
        if not files:
            print(f"not found: {pattern}", file=sys.stderr)
            return 1
        for file in files:
            freed += file.stat().st_size
            file.unlink()
    if not list(site.glob(NEEDED)):
        print(f"not found: {NEEDED}", file=sys.stderr)
        return 1
    print(f"    {freed / 1e6:.0f} MB left out")
    env = {**os.environ, "OPENVINO_TELEMETRY_OPTOUT": "1"}
    return subprocess.run([sys.executable, "-I", "-B", "-c", CHECK], env=env, check=False).returncode


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1])))

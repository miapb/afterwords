# Third-party notices

Parts made by others that the app uses for voice detection and speaker labels, and what the Windows
installer and the Linux AppImage bundle. Python packages are installed from PyPI by `uv sync`. The voice detection model
ships with the app; the speaker label model files are downloaded at first use and are not distributed
with the app, except for the graph of the first one below.

## Voice detection (OpenVINO transcriber)

| Name | Source | Licence | How it reaches the PC |
| --- | --- | --- | --- |
| Silero VAD v6, ONNX conversion by faster-whisper (`service/src/meetingnotes/assets/silero_vad_v6.onnx`, 1,245,151 bytes, SHA-256 `4cbf549b8326f60f80f2536d9eefeb450a9abe83365a098031c89719f1be17d2`) | Copied from the `faster_whisper/assets` folder of faster-whisper 1.2.1 (https://github.com/SYSTRAN/faster-whisper); the model is Silero VAD (https://github.com/snakers4/silero-vad) | MIT (Silero VAD: Copyright (c) 2020-present Silero Team; faster-whisper: Copyright (c) 2023 SYSTRAN) | Shipped inside the package |
| The speech stretch logic in `service/src/meetingnotes/core/speech_timestamps.py`, ported from faster-whisper 1.2.1 `faster_whisper/vad.py`, which adapts silero-vad's `get_speech_timestamps` | https://github.com/SYSTRAN/faster-whisper, https://github.com/snakers4/silero-vad | MIT (as above) | Part of the app's code |

The MIT licence asks that its copyright and permission notice go with copies and substantial
portions: an installer or other distribution must include the MIT licence text with both copyright
lines above.

## Speech model (OpenVINO transcriber)

| Name | Source | Licence | How it reaches the PC |
| --- | --- | --- | --- |
| Whisper large-v3-turbo, INT8 OpenVINO conversion (`OpenVINO/whisper-large-v3-turbo-int8-ov`, the default; another model can be chosen in Settings) | https://huggingface.co/OpenVINO/whisper-large-v3-turbo-int8-ov, converted from https://huggingface.co/openai/whisper-large-v3-turbo | MIT (the `license` field of both model cards) | Downloaded from Hugging Face at first use, not distributed with the app |

## Speaker labels

| Name | Source | Licence | How it reaches the PC |
| --- | --- | --- | --- |
| NVIDIA Nemotron 3 Diarization, INT8 ONNX conversion by onnx-community, the weights (`onnx/model_quantized.onnx_data`, saved as `nemotron_3_diarization_int8.onnx_data`) | https://huggingface.co/onnx-community/Nemotron-3-Diarization-ONNX, converted from https://huggingface.co/nvidia/Nemotron-3-Diarization | OpenMDW-1.1 (the `license` field of both model cards; https://openmdw.ai/license/1-1/) | Downloaded from Hugging Face at first use, not distributed with the app |
| The same model's graph (`service/src/meetingnotes/assets/nemotron_3_diarization_int8.onnx`, 371,308 bytes, SHA-256 `40b38c4a16ccfb45214368c5250b1e5e8de1616e58320ff45a8c8d55d413dd1c`), made from `onnx/model_quantized.onnx` by `service/scripts/speaker_model_graph.py`, which writes out the positions and renames the weights file | As above | OpenMDW-1.1. It asks that a copy of the agreement and the notices of origin go with the model: `nemotron_3_diarization.LICENSE.txt` beside the file, added to the installer's notices | Shipped inside the package |
| The memory of earlier voices in `service/src/meetingnotes/core/voices.py`, written for numpy after the Sortformer code in Hugging Face transformers | https://github.com/huggingface/transformers | Apache-2.0 (Copyright 2026 The HuggingFace Inc. team) | Part of the app's code |
| sherpa-onnx 2.0.4 and sherpa-onnx-core 2.0.4 (includes an ONNX Runtime build) | https://github.com/k2-fsa/sherpa-onnx | Apache-2.0 (package metadata and the repository's LICENSE); ONNX Runtime is MIT | Installed from PyPI by `uv sync` |
| pyannote segmentation 3.0, ONNX conversion by sherpa-onnx (`sherpa-onnx-pyannote-segmentation-3-0.tar.bz2`, `model.onnx` and `LICENSE` kept) | https://github.com/k2-fsa/sherpa-onnx/releases/tag/speaker-segmentation-models, converted from https://huggingface.co/pyannote/segmentation-3.0 | MIT (the LICENSE file inside the archive, kept next to the model as `pyannote-segmentation-3-0-LICENSE.txt`; the original model card also says MIT) | Downloaded at first use, not distributed with the app |
| 3D-Speaker ERes2Net speaker verification, English VoxCeleb (`3dspeaker_speech_eres2net_sv_en_voxceleb_16k.onnx`) | https://github.com/k2-fsa/sherpa-onnx/releases/tag/speaker-recongition-models, converted from ModelScope `iic/speech_eres2net_sv_en_voxceleb_16k` (project: https://github.com/modelscope/3D-Speaker) | Apache-2.0, as given for the original model by ModelScope (`"License": "Apache License 2.0"` at https://www.modelscope.cn/api/v1/models/iic/speech_eres2net_sv_en_voxceleb_16k) and for the 3D-Speaker project. The sherpa-onnx release says each model keeps the licence of its source and ships no licence file with this one | Downloaded at first use, not distributed with the app |

## Summary model on this PC

| Name | Source | Licence | How it reaches the PC |
| --- | --- | --- | --- |
| llama.cpp b12939: the server, built from the source (`archive/refs/tags/b12939.tar.gz`) without its web page and its logo (CC BY-NC 4.0), and the parts for the processors and Vulkan from the project's release (`llama-b12939-bin-win-vulkan-x64.zip` and `llama-b12939-bin-ubuntu-vulkan-x64.tar.gz`), all checked by SHA-256 | https://github.com/ggml-org/llama.cpp/releases/tag/b12939 | MIT, with parts under MIT, BSD-2-Clause and Apache-2.0 with LLVM exceptions, or in the public domain; the texts are kept in `packaging/licenses/llama.cpp-LICENSE.txt` | In the installer and the AppImage, `runtime/llama` |
| Gemma 4 26B A4B, GGUF by Unsloth (`UD-IQ2_M`) | https://huggingface.co/unsloth/gemma-4-26B-A4B-it-GGUF, converted from the model by Google | Apache-2.0 | Not distributed with the app. Downloaded from Hugging Face when it is asked for |

## Windows installer

The installer (`packaging/`) carries `THIRD_PARTY_NOTICES.txt` in the install folder. It is generated
at build time from the bundled tree: the Python licence, the Silero MIT text, a table of every bundled
Python package with the licence from its metadata, and every licence file the packages install. The
build stops if a package's licence is GPL.

| Name | Source | Licence | How it reaches the PC |
| --- | --- | --- | --- |
| CPython 3.14, python-build-standalone `install_only` build | https://github.com/astral-sh/python-build-standalone | PSF License Version 2 (its `LICENSE.txt`, which also covers bzip2 and the Microsoft Distributable Code terms); built-in OpenSSL (Apache-2.0), libffi (MIT), SQLite (public domain), zlib, XZ (0BSD), mpdecimal (BSD-2-Clause), Expat (MIT), Zstandard (BSD-3-Clause; its text is kept in `packaging/licenses/zstd-LICENSE.txt`) | In the installer, `runtime\` |
| Visual C++ runtime (`msvcp140*.dll`, `vcruntime140.dll`, `vcruntime140_1.dll`) | Visual Studio, `VC\Redist\MSVC\<version>\x64\Microsoft.VC*.CRT` | Microsoft Distributable Code: the files in `VC\redist` may be distributed with a program by licensed Visual Studio users (https://learn.microsoft.com/visualstudio/releases/2026/redistribution); app-local copies are not updated by Windows Update | In the installer, next to `python.exe` |
| ONNX Runtime, inside `sherpa_onnx` (`sherpa_onnx/lib/onnxruntime.dll`) | https://github.com/microsoft/onnxruntime | MIT; the wheel ships no licence file, so the text is kept in `packaging/licenses/onnxruntime-LICENSE.txt` and added to the notices | In the installer |
| sherpa-onnx | https://github.com/k2-fsa/sherpa-onnx | Apache-2.0, its LICENSE from the package's `dist-info` | In the installer |
| libsndfile, inside `soundfile` (`_soundfile_data`) | https://github.com/libsndfile/libsndfile | LGPL-2.1, as a separate DLL that can be replaced | In the installer |
| The Python packages of the extras `audio`, `openvino`, `secrets`, `claude-api` and their dependencies | PyPI, versions from `service/uv.lock` | Per package, listed in `THIRD_PARTY_NOTICES.txt` | In the installer |

The desktop shell's Rust crates and the interface's npm packages (with the Instrument Sans font,
OFL-1.1) are compiled into `afterwords.exe`. The build adds them to `THIRD_PARTY_NOTICES.txt`: the
crates `cargo metadata` lists as normal dependencies for Windows (build-time macros left out), the
npm packages that are not dev dependencies (type-only `@types` left out), each with its licence and
the licence files in its folder. Four crates ship no licence file (`alloc-stdlib`, `selectors`,
`webview2-com`, `webview2-com-sys`); their licence is listed by name.

## Linux AppImage

The same as the Windows installer (without the Visual C++ runtime, and with the crates for Linux), and:

| Name | Source | Licence | How it reaches the PC |
| --- | --- | --- | --- |
| libedit, ncurses and libuuid, built into CPython | https://github.com/astral-sh/python-build-standalone | BSD-3-Clause, X11, BSD-3-Clause. Its Berkeley DB module (Sleepycat licence) is left out | In the AppImage |
| WebKitGTK, GTK, GStreamer and the libraries they need | Ubuntu 24.04 packages, not changed apart from their library search path | Per package, many LGPL, as separate files that can be replaced. `THIRD_PARTY_NOTICES.txt` lists every package with its version, and their copyright files are in `usr/share/doc`. JBIG-KIT (GPL) and the TIFF loader that needs it are left out | In the AppImage |
| The AppImage start file | https://github.com/AppImage/type2-runtime | MIT, with squashfuse (BSD-2-Clause), libfuse (LGPL-2.1), zstd (BSD-3-Clause), zlib and musl (MIT) | The start of the file |
| AppRun, which starts the app inside the image | https://github.com/AppImage/AppImageKit | MIT | In the AppImage |

"""Speaks the lines of talk.json with synthetic voices and writes speech/<line>.ogg.

Only needed after a change of talk.json, and then only for the lines that changed: a line sounds a little
different each time, and the speech model may get a word less. The voices are Piper's; ../README.md says what
they learned from and its licence. Get vctk (109 English voices), libritts (904) and nvcc (ten Norwegian
ones), the .onnx and the .onnx.json, from https://huggingface.co/rhasspy/piper-voices (en/en_GB/vctk/medium,
en/en_US/libritts/high and no/no_NO/nvcc/medium), then:
  uv run --no-project --with piper-tts==1.9.2 --with soundfile --with numpy
    make_speech.py <the folder with them> [<line> ...]
"""

import json
import sys
from functools import cache
from pathlib import Path

import numpy as np
import soundfile as sf
from piper_tts import PiperVoice, SynthesisConfig

HERE = Path(__file__).parent
ENGLISH, JOINED, NORWEGIAN = "en_GB-vctk-medium", "en_US-libritts-high", "no_NO-nvcc-medium"
# Voices that differ clearly and that the speech model writes with full stops: without them it puts the lines
# of two people together. The voices of the lines called joined are there because it does that with them. The
# Norwegian ones do better when they are calm.
VOICES = {
    ENGLISH: {"me": 9, "kari": 44, "ola": 16, "eva": 61, "how": {"length_scale": 1.15}},
    JOINED: {"kari": 56, "ola": 168, "how": {"length_scale": 1.15}},
    NORWEGIAN: {"me": 6, "kari": 9, "how": {"length_scale": 1.3, "noise_scale": 0.35, "noise_w_scale": 0.4}},
}


def main(folder: Path, only: list[str]) -> None:
    load = cache(lambda name: PiperVoice.load(folder / f"{name}.onnx"))
    (HERE / "speech").mkdir(exist_ok=True)
    for line, (person, text) in json.loads((HERE / "talk.json").read_text(encoding="utf-8")).items():
        if only and line not in only:
            continue
        name = {"norsk": NORWEGIAN, "joined": JOINED}.get(line.split("-")[0], ENGLISH)
        how = SynthesisConfig(speaker_id=VOICES[name][person], **VOICES[name]["how"])
        pieces = list(load(name).synthesize(text, how))
        sound = np.concatenate([piece.audio_float_array for piece in pieces])
        loud = np.flatnonzero(np.abs(sound) > 0.01 * np.abs(sound).max())
        sound = sound[loud[0] : loud[-1] + 1]
        sf.write(
            HERE / "speech" / f"{line}.ogg",
            0.5 * sound / np.abs(sound).max(),
            pieces[0].sample_rate,
            "VORBIS",
        )


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2:])

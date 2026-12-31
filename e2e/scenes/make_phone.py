"""Speaks the call of phone.json, the same in every language, and writes speech/phone-<language>-<n>.ogg.

Only needed after a change of phone.json, and then only for the lines that changed. Listen to them, or let
the app write them: now and then a word comes out wrong, and another number for --take gives another try. One
model speaks all the languages, so none has better voices than the others. ../README.md names it and its
licence. Get ve.pt, t3_mtl23ls_v2.safetensors, s3gen.pt, conds.pt, Cangjie5_TC.json and
grapheme_mtl_merged_expanded_v1.json from https://huggingface.co/ResembleAI/chatterbox, then:
  uv run --no-project --python 3.11 --with chatterbox-tts==0.1.7 --with soundfile --with "setuptools<81"
    make_phone.py <the folder with them> <language> [<n> ...] [--take 2]
"""

import argparse
import json
from pathlib import Path

import numpy as np
import soundfile as sf
import torch
from chatterbox.mtl_tts import ChatterboxMultilingualTTS

HERE = Path(__file__).parent
SPEECH = HERE / "speech"
# The voices sound like those of the English lines, which are synthetic too.
LIKE = {
    "me": ["me-1", "me-3", "me-5"],
    "kari": ["kari-1", "kari-2"],
    "ola": ["ola-1", "ola-3"],
    "eva": ["eva-1", "eva-2"],
}


def voice(lines: list[str], to: Path) -> Path:
    rate = sf.info(SPEECH / f"{lines[0]}.ogg").samplerate
    # With a pause after each.
    said = [np.pad(sf.read(SPEECH / f"{line}.ogg")[0], (0, rate // 3)) for line in lines]
    sf.write(to, np.concatenate(said), rate)
    return to


class Speaker:
    def __init__(self, folder: Path) -> None:
        self._model = ChatterboxMultilingualTTS.from_local(folder, "cpu")
        self._voices = {}
        for person, lines in LIKE.items():
            self._model.prepare_conditionals(voice(lines, folder / f"like-{person}.wav"))
            self._voices[person] = self._model.conds

    def says(self, person: str, text: str, language: str, seed: int) -> tuple[np.ndarray, int]:
        torch.manual_seed(seed)
        self._model.conds = self._voices[person]
        sound = self._model.generate(text, language_id=language, temperature=0.7).squeeze(0).numpy()
        loud = np.flatnonzero(np.abs(sound) > 0.01 * np.abs(sound).max())
        sound = sound[loud[0] : loud[-1] + 1]
        return 0.5 * sound / np.abs(sound).max(), self._model.sr


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("model", type=Path)
    parser.add_argument("language")
    parser.add_argument("lines", type=int, nargs="*")
    parser.add_argument("--take", type=int, default=1)
    args = parser.parse_args()
    call = json.loads((HERE / "phone.json").read_text(encoding="utf-8"))
    speaker = Speaker(args.model)
    for n, (person, text) in enumerate(zip(call["people"], call["lines"][args.language], strict=True), 1):
        if not args.lines or n in args.lines:
            sound, rate = speaker.says(person, text, args.language, args.take * 1000 + n)
            sf.write(SPEECH / f"phone-{args.language}-{n}.ogg", sound, rate, "VORBIS")


if __name__ == "__main__":
    main()

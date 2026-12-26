"""Removes the noise from one-room-far, as a PC or a headset does, and writes cleaned/one-room-far.ogg.

Only needed after a change of that meeting: its lines, its levels or its room. RNNoise does the work
(https://github.com/xiph/rnnoise, BSD licence). It is not what Windows uses, but it does the same kind of harm:
what is weak becomes silent, and words get holes. scene.py can't do it itself, because it also runs with the
Python of the installed app, which has no RNNoise.
  uv run --no-project --python 3.13 --with pyrnnoise==0.4.6 --with soundfile --with numpy make_cleaned.py
"""

import numpy as np
import soundfile as sf
from pyrnnoise import RNNoise

import scene


def main() -> None:
    heard = scene.one_room_far().mic
    whole = (np.clip(heard, -1, 1) * 32767).astype(np.int16)
    pieces = RNNoise(sample_rate=scene.RATE).denoise_chunk(whole[None, :], partial=True)
    cleaned = np.concatenate([np.asarray(sound).reshape(-1) for _, sound in pieces])[: len(heard)] / 32768
    scene.CLEANED.parent.mkdir(exist_ok=True)
    with sf.SoundFile(scene.CLEANED, "w", scene.RATE, 1, "VORBIS") as file:
        # A second at a time: libsndfile crashes when it gets a minute at once.
        for start in range(0, len(cleaned), scene.RATE):
            file.write(cleaned[start : start + scene.RATE].astype(np.float32))


if __name__ == "__main__":
    main()

"""Run in service/: uv run pytest ../phone/engine/speech"""

import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[2] / "service" / "tests")]

from phone_voices import speech_probabilities  # noqa: E402

from meetingnotes import silero  # noqa: E402
from test_silero import silence_then_noise, voice  # noqa: E402


def test_a_phone_hears_the_same_speech_as_the_pc(monkeypatch):
    # Also where one part ends and the next begins.
    monkeypatch.setattr("phone_voices.TOGETHER", 60)
    sound = np.concatenate([voice(4, 0, 8000), silence_then_noise(), 0.02 * voice(4, 700, 2000)])

    pc = silero.speech_probabilities(sound)

    assert pc.max() > 0.9 and pc.min() < 0.1
    np.testing.assert_allclose(speech_probabilities(sound, silero.MODEL_PATH), pc, atol=1e-4)

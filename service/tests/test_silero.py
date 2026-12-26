import sys

import numpy as np
import pytest

pytest.importorskip("openvino")

from meetingnotes import silero  # noqa: E402
from meetingnotes.transcribe_openvino import silero_regions  # noqa: E402

RATE = 16_000


def silence_then_noise():
    rng = np.random.default_rng(0)
    audio = np.concatenate([np.zeros(2 * RATE), rng.normal(0, 0.1, 2 * RATE), np.zeros(RATE)])
    return audio.astype(np.float32)


def test_the_shipped_model_gives_one_probability_per_frame():
    audio = silence_then_noise()
    probs = silero.speech_probabilities(audio)

    assert probs.shape == (len(audio) // 512 + 1,)
    assert ((probs >= 0) & (probs <= 1)).all()
    assert probs[:50].max() < 0.5
    assert np.array_equal(probs, silero.speech_probabilities(audio))


def test_silence_has_no_speech():
    assert silero_regions(np.zeros(3 * RATE, dtype=np.float32)) == []


def voice(seconds, lowest_hz, highest_hz):
    """A made-up voice: syllables of a hum near 130 Hz and its overtones, some of them louder in each."""
    rng = np.random.default_rng(0)
    out = np.zeros(int(seconds * RATE))
    phase = 2 * np.pi * np.cumsum(130 + 20 * np.sin(2 * np.pi * 0.4 * np.arange(len(out)) / RATE)) / RATE
    syllable = int(0.22 * RATE)
    for start in range(0, len(out) - syllable, syllable):
        now = slice(start, start + syllable)
        louder = rng.uniform([300, 900, 2300], [800, 2200, 3200])
        for overtone in range(1, 28):
            hz = 130 * overtone
            if lowest_hz <= hz <= highest_hz:
                near = np.exp(-(((hz - louder) / 150) ** 2)) @ [1, 0.6, 0.3]
                out[now] += (near + 0.02 + 0.35 * (hz < 300)) * np.sin(overtone * phase[now])
        out[now] *= np.sqrt(np.hanning(syllable))
    around = np.zeros(RATE)
    return np.concatenate([around, 0.3 * out / np.abs(out).max(), around]).astype(np.float32)


@pytest.mark.parametrize("band", [(0, 8000), (700, 2000)], ids=["whole", "without its bass"])
def test_a_voice_is_found_also_without_its_bass(band):
    # It speaks from 1 to 7 seconds.
    ((start, end),) = silero_regions(voice(6, *band))
    assert start < 1 and end > 7


def test_noise_and_tones_have_no_speech():
    noise = np.random.default_rng(1).normal(0, 0.05, 8 * RATE)
    chord = sum(0.1 * np.sin(2 * np.pi * hz * np.arange(8 * RATE) / RATE) for hz in (262, 330, 392))
    for sound in noise, chord:
        assert silero_regions(sound.astype(np.float32)) == []


def test_the_state_carries_over_between_model_calls(monkeypatch):
    audio = silence_then_noise()
    whole = silero.speech_probabilities(audio)
    monkeypatch.setattr(silero, "BATCH_FRAMES", 7)

    assert np.allclose(silero.speech_probabilities(audio), whole, atol=1e-5)


def test_openvino_telemetry_is_opted_out_before_openvino_is_imported(monkeypatch):
    environ = {}
    monkeypatch.setattr("meetingnotes.silero.os.environ", environ)
    seen = {}

    class Core:
        def __init__(self):
            seen["optout"] = environ.get("OPENVINO_TELEMETRY_OPTOUT")

        def read_model(self, path):
            return path

        def compile_model(self, model, device, config):
            return "compiled"

    monkeypatch.setitem(sys.modules, "openvino", type(sys)("openvino"))
    sys.modules["openvino"].Core = Core
    assert silero._compiled_model.__wrapped__() == "compiled"
    assert seen["optout"] == "1"

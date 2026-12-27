import numpy as np
import pytest

from prepare_fleurs import LEVEL_DB, PAUSE_S, RATE, SAMPLES, SECONDS, levelled, pick, share_out


def row(sentence, file, seconds=10):
    return [sentence, file, f"Text {sentence}.", "", "", str(seconds * RATE), "MALE"]


def test_each_sentence_is_read_once_and_the_order_is_the_same_each_time():
    rows = [row(str(i // 3), f"{i}.wav") for i in range(30)]
    clips = pick(rows)
    assert sorted(text for _, text, _ in clips) == sorted(f"Text {i}." for i in range(10))
    assert pick(list(reversed(rows))) == clips


def test_a_sample_holds_whole_sentences_and_is_never_too_long():
    clips = [(f"{i}.wav", "a", 40.0) for i in range(100)]
    samples = share_out(clips)
    assert len(samples) == SAMPLES
    assert all(len(s) * (40 + PAUSE_S) <= SECONDS for s in samples)
    assert [c for s in samples for c in s] == clips[: sum(map(len, samples))]


def test_too_few_sentences_are_refused():
    with pytest.raises(SystemExit):
        share_out([("a.wav", "a", 10.0)])


@pytest.mark.parametrize("loudness", [0.001, 0.5])
def test_quiet_and_loud_sentences_get_the_same_level(loudness):
    clip = levelled(np.sin(np.arange(RATE, dtype="float32")) * np.float32(loudness))
    assert 20 * np.log10(np.sqrt(np.mean(clip**2))) == pytest.approx(LEVEL_DB, abs=0.1)

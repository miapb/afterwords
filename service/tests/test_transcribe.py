from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf

from meetingnotes.models import Segment
from meetingnotes.transcribe import (
    AudioFormatError,
    collect_segments,
    empty_transcript,
    is_silent,
    load_audio,
    unique_words,
)


def seg(start, end, text):
    return SimpleNamespace(start=start, end=end, text=text)


@pytest.fixture
def wav(tmp_path):
    def write(*, rate=16_000, channels=1):
        mono = 0.3 * np.sin(2 * np.pi * 220 * np.arange(rate, dtype=np.float32) / rate)
        path = tmp_path / "track.wav"
        sf.write(path, np.stack([mono] * channels, axis=1), rate, subtype="PCM_16")
        return path

    return write


def test_segments_are_converted_to_ms_stripped_and_tagged_with_the_track():
    raw = [seg(0.0, 1.2345, "  Hello there. "), seg(1.5, 2.0, "Bye")]
    assert collect_segments(raw, "mic", 2.0, None) == [
        Segment(0, 1234, "Hello there.", "mic", None),
        Segment(1500, 2000, "Bye", "mic", None),
    ]


def test_empty_text_segments_are_dropped():
    raw = [seg(0, 1, " "), seg(1, 1.5, ""), seg(1.5, 2, "ok")]
    assert [s.text for s in collect_segments(raw, "system", 2.0, None)] == ["ok"]


def test_segments_without_letters_or_numbers_are_dropped():
    raw = [seg(0, 1, "..."), seg(1, 2, " - "), seg(2, 3, "11"), seg(3, 4, "C#")]
    assert [s.text for s in collect_segments(raw, "mic", 4.0, None)] == ["11", "C#"]


def test_a_line_with_a_long_pause_in_it_becomes_two():
    raw = seg(0.0, 9.0, " is it free good then")
    raw.words = [(" is it", 0, 0.5), (" free", 0.5, 0.9), (" good", 6, 6.4), (" then", 6.4, 7)]
    assert [(s.start_ms, s.end_ms, s.text) for s in collect_segments([raw], "mic", 9.0, None)] == [
        (0, 900, "is it free"),
        (6000, 9000, "good then"),
    ]


@pytest.mark.parametrize("rest", ["...", "Teksting av Nicolai Winther"])
def test_what_nobody_said_after_a_long_pause_is_no_line(rest):
    raw = seg(0.0, 9.0, f" yes {rest}")
    raw.words = [(" yes", 0, 0.2), (f" {rest}", 6, 6.4)]
    assert [s.text for s in collect_segments([raw], "mic", 9.0, None)] == ["yes"]


def test_an_invented_credit_with_a_pause_in_it_is_no_line():
    raw = seg(0.0, 9.0, " Teksting av Nicolai Winther")
    raw.words = [(" Teksting av", 0, 0.2), (" Nicolai Winther", 6, 6.4)]
    assert collect_segments([raw], "mic", 9.0, None) == []


def test_progress_is_monotonic_and_ends_at_one():
    raw = [seg(0, 0.5, "a"), seg(0.4, 1.0, "b"), seg(0.9, 0.95, "c"), seg(1.0, 1.5, "d")]
    progress = []
    collect_segments(raw, "mic", 2.0, progress.append)
    assert progress == [0.25, 0.5, 0.75, 1.0]


def test_progress_is_capped_at_one_and_not_repeated():
    progress = []
    collect_segments([seg(0, 2.5, "past the end")], "mic", 2.0, progress.append)
    assert progress == [1.0]


def test_words_are_stripped_without_empty_ones_and_repeats():
    assert unique_words(["Data Factory", " RINF ", "", "rinf", "SHACL"]) == ["Data Factory", "RINF", "SHACL"]


def test_wrong_sample_rate_is_rejected(wav):
    with pytest.raises(AudioFormatError, match="44100 Hz"):
        load_audio(wav(rate=44_100))


def test_stereo_is_rejected(wav):
    with pytest.raises(AudioFormatError, match="2 channels"):
        load_audio(wav(channels=2))


def test_a_track_without_sound_is_silent(wav):
    assert is_silent(np.zeros(0, dtype=np.float32)) and is_silent(np.zeros(100, dtype=np.float32))
    assert not is_silent(load_audio(wav()))


def test_an_empty_transcript_ends_the_progress():
    progress = []
    result = empty_transcript("system", "no", progress.append)
    assert (result.track, result.language, result.segments, progress) == ("system", "no", [], [1.0])

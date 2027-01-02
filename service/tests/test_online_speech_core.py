"""What is sent of a track, and how the answer becomes lines. Every word here is invented."""
import numpy as np
import pytest

from meetingnotes.core.online_speech import (
    Piece,
    Token,
    in_track,
    lines_of,
    plan_sound,
    sound_of,
    spoken_language,
)


def texts(tokens):
    return [line.text for line in lines_of((0, token) for token in tokens)]


def test_only_the_stretches_with_speech_are_sent():
    rate = 100
    audio = np.zeros(1000, dtype=np.float32)
    audio[200:300] = 0.5
    audio[300:700] = 0.01
    audio[700:800] = -0.5
    [pieces] = plan_sound([(2.0, 3.0), (7.0, 8.0)], 100)
    sound = sound_of(audio, pieces, rate)
    assert pieces == [Piece(0, 2, 3), Piece(2, 7, 8)]
    assert len(sound) == 300
    assert (sound[:100] == round(0.5 * 32767)).all() and (sound[200:] < -16000).all()
    assert not sound[100:200].any()


def test_a_sound_is_never_longer_than_the_service_takes():
    sounds = plan_sound([(0, 6), (10, 16), (20, 45)], 10)
    assert [[(p.start, p.end) for p in pieces] for pieces in sounds] == [
        [(0, 6)], [(10, 16)], [(20, 30)], [(30, 40)], [(40, 45)]
    ]  # fmt: skip
    assert all(pieces[-1].at + pieces[-1].end - pieces[-1].start <= 10 for pieces in sounds)
    assert plan_sound([], 10) == []


def test_the_words_get_the_times_of_the_track():
    pieces = [Piece(0, 2, 3), Piece(2, 7, 8)]
    tokens = [Token("Hei", 0.2, 0.5), Token(" der", 2.5, 2.9)]
    assert [(n, t.start_s, t.end_s) for n, t in in_track(tokens, pieces)] == [
        (0, 2.2, 2.5), (1, pytest.approx(7.5), pytest.approx(7.9))
    ]  # fmt: skip


def test_a_time_in_the_silence_between_goes_to_the_nearest_stretch():
    pieces = [Piece(0, 2, 3), Piece(2, 7, 8)]
    found = in_track([Token("a", 0.9, 1.3), Token(" b", 1.8, 1.9)], pieces)
    assert [(n, t.start_s, t.end_s) for n, t in found] == [(0, pytest.approx(2.9), 3), (1, 7, 7)]


def test_pieces_of_words_are_joined():
    tokens = [Token("Hel", 0, 0.1), Token("lo", 0.1, 0.2), Token(" wor", 0.3, 0.4), Token("ld", 0.4, 0.5),
              Token(".", 0.5, 0.5)]  # fmt: skip
    [line] = lines_of((0, token) for token in tokens)
    assert line.text == "Hello world."
    assert line.words == [("Hello", 0, 0.2), (" world.", 0.3, 0.5)]
    assert (line.start, line.end) == (0, 0.5)


def test_a_line_ends_with_its_sentence():
    tokens = [Token("Ja.", 0, 1), Token(" Vi", 1, 2), Token(" tar", 2, 3), Token(" f.eks.", 3, 4),
              Token(" en?", 4, 5), Token(" Nei!", 5, 6)]  # fmt: skip
    assert texts(tokens) == ["Ja.", "Vi tar f.eks. en?", "Nei!"]


def test_a_long_sentence_is_cut():
    lines = lines_of((0, Token(f" ord{i}", i, i + 1)) for i in range(50))
    assert len(lines) == 3 and all(line.end - line.start <= 20 for line in lines)


def test_a_line_never_goes_over_a_silence_that_was_left_out():
    lines = lines_of([(0, Token("vi", 1, 2)), (1, Token("ses", 60, 61))])
    assert [(line.text, line.start) for line in lines] == [("vi", 1), ("ses", 60)]


def test_chinese_words_keep_their_own_times():
    [line] = lines_of((0, Token(c, i, i + 1)) for i, c in enumerate("你好。"))
    assert line.text == "你好。" and [word[0] for word in line.words] == ["你", "好。"]


def test_nothing_said_gives_no_lines():
    assert lines_of([]) == [] and lines_of([(0, Token(" ", 0, 1))]) == []
    assert spoken_language([Token("?", 0, 1)]) is None


def test_the_language_is_the_one_most_was_said_in():
    tokens = [Token("OK", 0, 1, "en"), Token(" OK", 1, 2, "en"), Token(" kjempebra", 2, 3, "no")]
    assert spoken_language(tokens) == "no"


def test_a_space_that_comes_by_itself_starts_a_new_word():
    tokens = [Token("Ja", 0, 0.1), Token(" ", 0.1, 0.2), Token("da", 0.2, 0.3)]
    [line] = lines_of((0, token) for token in tokens)
    assert line.text == "Ja da" and len(line.words) == 2

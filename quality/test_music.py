import numpy as np
import pytest

from music import PAUSE_S, RATE, TALK_S, between_talk, loudness, music, only_words, under_music


def test_the_music_is_as_long_as_asked_and_always_the_same():
    first, again = (music(2.5, np.random.default_rng(3)) for _ in range(2))
    assert len(first) == 2.5 * RATE
    assert np.array_equal(first, again)
    assert loudness(first) == pytest.approx(1)


@pytest.mark.parametrize("louder_db", [15, 0, -10])
def test_the_music_is_so_many_decibels_louder_than_the_talk(louder_db):
    talk = np.random.default_rng(1).normal(size=2 * RATE) / 50
    mixed = under_music(talk, louder_db, np.random.default_rng(2))
    only_music = music(2, np.random.default_rng(2))
    # The two are not alike at all, so each one's share of the mix is found on its own.
    in_mix = [np.dot(mixed, part) / np.dot(part, part) * loudness(part) for part in (talk, only_music)]
    assert 20 * np.log10(in_mix[1] / in_mix[0]) == pytest.approx(louder_db, abs=1)
    assert np.abs(mixed).max() == pytest.approx(0.5)


def test_a_word_stands_between_two_stretches_of_talk_as_loud_as_they_are():
    talk = np.concatenate([np.full(60 * RATE, 0.2), np.full(60 * RATE, 0.4)]).astype(np.float32)
    word = np.full(RATE, 0.1, dtype=np.float32)
    sound = between_talk(word, talk, 5)
    first = round((TALK_S + PAUSE_S) * RATE)
    assert len(sound) == 2 * first + len(word)
    assert np.allclose(sound[first : first + len(word)], 0.4)
    assert (sound[0], sound[-1]) == pytest.approx((0.2, 0.4))
    assert not sound[TALK_S * RATE : first].any()


def test_only_lines_of_nothing_but_listed_words_count():
    words = ["Kari Nordmann", "KPI"]
    assert only_words(["Okay.", "Nordmann, KPI"], words)
    assert not only_words(["The KPI is late.", "..."], words)

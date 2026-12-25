from collections import Counter

from languages import LIVE_S, RATE, stretches, table


def test_only_whole_stretches_count():
    step = LIVE_S * RATE
    assert stretches(step * 3 - 1) == [(0, step), (step, 2 * step)]
    assert stretches(step * 4, every=2) == [(0, step), (2 * step, 3 * step)]


def test_the_table_names_what_a_language_was_taken_for():
    found = {"nl": Counter(nl=8, de=2), "de": Counter(de=5)}
    assert table(found) == "nl: 8 of 10 right, others: 2 de\nde: 5 of 5 right"

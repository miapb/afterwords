"""Where the speech model left out talk, and what stands beside it."""

import pytest

from meetingnotes.core.lost_talk import Line, around, said_in, wordless


def line(text, start=0.0, end=None):
    """Each word takes half a second. A word can have a time of its own: "later@9.5"."""
    words, at = [], start
    for word in text.split():
        word, _, own = word.partition("@")
        at = float(own or at)
        words.append((f" {word}", at, at + 0.5))
        at += 0.5
    return Line(start, at if end is None else end, "".join(word[0] for word in words), words)


def shown(lines):
    return [(one.start, one.end, one.text.strip()) for one in lines]


def test_speech_without_a_word_is_found():
    lines = [line("One two.", 5.0), line("Three.", 12.0, end=30.0)]
    assert wordless(lines, (0.0, 30.0)) == [(0.0, 5.0), (6.0, 12.0), (12.5, 30.0)]
    assert wordless([], (0.0, 30.0)) == [(0.0, 30.0)]


def test_a_line_without_word_times_counts_as_full_unless_it_is_dots():
    lines = [line("One.", 0.0), Line(1.0, 20.0, "Two three.", []), Line(20.0, 30.0, "...", [])]
    assert wordless(lines, (0.0, 30.0)) == [(20.0, 30.0)]


def test_a_line_ends_where_the_part_after_it_begins():
    before, after = around([line("Thank you.", 0.0, end=30.0)], (1.0, 30.0))
    assert (shown(before), after) == ([(0.0, 1.0, "Thank you.")], [])


def test_all_words_of_a_line_that_is_cut_in_two_stay():
    whole = line("so one two three four@12 five six seven or@19 eight", 0.0, end=25.0)
    before, after = around([whole], (2.0, 12.0))
    assert shown(before) == [(0.0, 2.0, "so one two three")]
    assert shown(after) == [(12.0, 25.0, "four five six seven or eight")]
    # The time of the last words is their own, as they are not beside the part.
    assert after[0].words[-1] == (" eight", 19.5, 20.0)


@pytest.mark.parametrize("text", ["Well ...", "Well ...@5"])
def test_a_word_before_dots_stays(text):
    before, after = around([line(text, 0.0, end=20.0)], (0.5, 20.0))
    assert (shown(before), after) == ([(0.0, 0.5, "Well ...")], [])


def test_a_line_without_length_stays_before_the_part():
    short = Line(5.0, 5.0, "Good.", [("Good.", 5.0, 5.0)])
    assert around([short], (5.0, 20.0)) == ([short], [])


def test_only_the_words_of_the_part_count_and_no_line_goes_past_it():
    heard = [line("before it", 0.0), line("in it and after", 4.8, end=20.0)]
    assert shown(said_in(heard, (5.0, 6.2))) == [(5.0, 6.2, "in it and")]
    assert said_in([Line(5.0, 6.0, "No word times", [])], (0.0, 20.0)) == []


def test_words_of_a_line_go_away_where_they_were_found_and_to_the_others_when_not():
    whole = line("we do it for the next@14 year", 0.0)
    part = (2.5, 20.0)
    before, _ = around([whole], part)
    assert shown(before) == [(0.0, 2.5, "we do it for the next year")]
    before, _ = around([whole], part, [line("next year we sell the van", 13.5)])
    assert shown(before) == [(0.0, 2.5, "we do it for the")]

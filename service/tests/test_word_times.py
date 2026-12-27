from dataclasses import replace

import pytest

from meetingnotes.core.merge import moved
from meetingnotes.core.word_times import (
    Word,
    cut,
    cut_at_pauses,
    packed,
    without_words_heard_twice,
    words_of,
    words_per_line,
)
from meetingnotes.models import Segment

SAID = [(" Yes,", 1.0, 1.3), (" on", 1.4, 1.5), (" Friday.", 1.5, 2.0), (" We", 3.0, 3.2), (" too", 3.2, 3.6)]
TEXT = "Yes, on Friday. We too"


def line(text=TEXT, said=SAID, **kwargs):
    return Segment(900, 4000, text, "system", id=7, words=packed(said, text, 900), **kwargs)


def test_words_go_to_the_line_they_are_in():
    assert words_per_line([" Yes, on", " Friday."], SAID[:3]) == [SAID[:2], SAID[2:3]]


@pytest.mark.parametrize(
    ("lines", "known"),
    [
        ([" Yes,", " never", " We"], [1, 0, 0]),
        ([" Yes, o", "n Friday."], [0, 0]),
        ([" Yes,", " on Friday. We too. Really"], [1, 0]),
    ],
)
def test_words_that_are_not_those_of_the_line_are_left_out_from_there_on(lines, known):
    assert [len(words) for words in words_per_line(lines, SAID)] == known


def test_two_words_that_the_model_gives_as_one_go_to_their_lines():
    said = [(" We", 0.0, 0.4), (" and......then", 0.4, 3.0), (" you.", 3.0, 3.4), (" Yes.", 3.4, 3.8)]
    assert words_per_line([" We and...", "...then you.", " Yes."], said) == [
        [(" We", 0.0, 0.4), (" and...", 0.4, 0.9)],
        [("...then", 2.5, 3.0), (" you.", 3.0, 3.4)],
        [(" Yes.", 3.4, 3.8)],
    ]
    # Said without a pause, each has half of the time.
    assert words_per_line([" and...", "...then"], [(" and......then", 1.0, 1.5)]) == [
        [(" and...", 1.0, 1.25)],
        [("...then", 1.25, 1.5)],
    ]


def test_word_times_are_kept_as_the_text_is_stored():
    assert words_of(line()) == [
        Word(4, 1000, 1300),
        Word(7, 1400, 1500),
        Word(15, 1500, 2000),
        Word(18, 3000, 3200),
        Word(22, 3200, 3600),
    ]


def test_no_times_for_another_text():
    assert packed(SAID, "Yes", 0) is None
    assert packed([], "", 0) is None
    assert words_of(replace(line(), text="Yes, on Thursday. We too")) == []
    assert words_of(Segment(0, 1, "old", "mic")) == []


def test_a_line_moved_in_time_takes_its_words_along():
    [later] = moved([line()], 5000)
    assert [w.start_ms for w in words_of(later)] == [6000, 6400, 6500, 8000, 8200]


def test_a_line_is_cut_between_words_and_the_pieces_know_theirs():
    first, second = cut(line(speaker="others"), [3])

    assert (first.start_ms, first.end_ms, first.text) == (900, 2000, "Yes, on Friday.")
    assert (second.start_ms, second.end_ms, second.text) == (3000, 4000, "We too")
    assert words_of(first) == words_of(line())[:3]
    assert words_of(second) == [Word(2, 3000, 3200), Word(6, 3200, 3600)]
    assert {(p.id, p.speaker, p.track) for p in (first, second)} == {(7, "others", "system")}


def test_the_pieces_stay_inside_the_time_of_the_line():
    short = replace(line(), start_ms=1200, end_ms=2900)
    assert [(p.start_ms, p.end_ms) for p in cut(short, [1, 3])] == [(1200, 1600), (1700, 2300), (2900, 2900)]


def test_a_piece_can_be_cut_again():
    _, rest = cut(line(), [1])
    assert [p.text for p in cut(rest, [2])] == ["on Friday.", "We too"]


def test_text_without_spaces_between_words_is_cut_too():
    said = [("はい", 0.0, 1.0), ("金曜日", 1.0, 2.0)]
    assert [p.text for p in cut(line("はい金曜日", said), [1])] == ["はい", "金曜日"]


def timed(start_ms, *said):
    """A line from its words and the ms at which each ended."""
    words = [(f" {word}", (end - 100) / 1000, end / 1000) for word, end in said]
    text = " ".join(word for word, _ in said)
    return Segment(start_ms, said[-1][1], text, "system", words=packed(words, text, start_ms))


ASKED_AND_ANSWERED = timed(
    1000, ("is", 1200), ("it", 1500), ("free", 1900), ("good", 7000), ("then", 7300), ("we", 7600)
)


def test_a_line_is_cut_where_somebody_else_could_have_answered():
    first, second = cut_at_pauses(ASKED_AND_ANSWERED)

    assert (first.start_ms, first.end_ms, first.text) == (1000, 1900, "is it free")
    assert (second.start_ms, second.end_ms, second.text) == (6900, 7600, "good then we")


@pytest.mark.parametrize(("begins_ms", "lines"), [(3899, 1), (3900, 2)])
def test_an_ordinary_pause_cuts_nothing(begins_ms, lines):
    # The model counts a pause as part of the word after it, which was said in the last part of that time.
    said = [(" so", 1.0, 1.9), (" we", 1.9, (begins_ms + 500) / 1000)]
    line = Segment(1000, 5000, "so we", "mic", words=packed(said, "so we", 1000))
    assert len(cut_at_pauses(line)) == lines


def test_a_line_stays_whole_when_nobody_knows_where_to_cut_it():
    old = replace(ASKED_AND_ANSWERED, words=None)
    # It ended before the word after the pause was said.
    short = replace(ASKED_AND_ANSWERED, end_ms=6900)
    assert cut_at_pauses(old) == [old]
    assert cut_at_pauses(short) == [short]


def test_a_word_is_never_cut():
    said = [(" in", 1.0, 1.2), (" l", 1.2, 1.4), ("'été", 5.0, 5.4), (" on", 9.0, 9.4)]
    line = Segment(1000, 9400, "in l'été on", "mic", words=packed(said, "in l'été on", 1000))
    assert [p.text for p in cut_at_pauses(line)] == ["in l'été", "on"]


def test_words_outside_the_time_of_the_line_do_not_cut_it():
    said = timed(6500, ("is", 1200), ("it", 1500), ("free", 7000), ("good", 12_000), ("then", 17_000))
    assert [p.text for p in cut_at_pauses(replace(said, end_ms=14_000))] == ["is it free", "good then"]


# The next part of the recording began at 10 s, before the end of this line.
BEFORE = timed(8000, ("We", 9000), ("start", 9900), ("on", 10_300), ("Friday,", 10_800))
NEXT = timed(13_000, ("Then", 13_300), ("rest.", 13_700))


@pytest.mark.parametrize(
    ("again", "rest"),
    [
        ([("On", 10_320), ("Friday", 10_740), ("I", 11_000), ("can.", 11_400)], (10_900, "I can.")),
        # A dash of its own goes with the word before it.
        ([("on", 10_300), ("friday", 10_800), ("-", 10_900), ("yes", 11_400)], (11_300, "yes")),
        # Another sign is not lost.
        ([("on", 10_300), ("friday", 10_800), ("&", 10_900), ("on", 11_400)], (10_800, "& on")),
        # The second time it also heard a word that is not in the line before.
        ([("On", 10_250), ("a", 10_400), ("Friday", 10_800), ("yes", 11_400)], (11_300, "yes")),
        # Said twice, and one of them was heard twice.
        ([("Friday.", 10_800), ("Friday", 11_200), ("it's!", 11_600)], (11_100, "Friday it's!")),
    ],
)
def test_words_that_were_heard_twice_stand_there_once(again, rest):
    line, *others = without_words_heard_twice([timed(10_000, *again), NEXT], BEFORE)

    assert (line.start_ms, line.text) == rest and others == [NEXT]
    assert words_of(line)[-1].end_ms == line.end_ms == again[-1][1]


def test_a_line_of_only_words_that_were_heard_twice_goes():
    twice = timed(10_000, ("On", 10_300), ("Friday.", 10_800))
    assert without_words_heard_twice([twice, NEXT], BEFORE) == [NEXT]
    assert without_words_heard_twice([twice], BEFORE) == []


@pytest.mark.parametrize(
    "line",
    [
        # Somebody says the same words again, or one of them right away.
        timed(11_000, ("On", 11_200), ("Friday,", 11_700), ("yes.", 12_000)),
        timed(10_800, ("Friday,", 11_020), ("yes.", 12_000)),
        # A short word again, with another one between them.
        timed(10_300, ("on", 10_500), ("Monday.", 11_000)),
        # Most of what was said until the word that is the same is not in the line before.
        timed(10_000, ("You", 10_100), ("may", 10_500), ("Friday", 10_800), ("too.", 11_100)),
        # Nobody knows when these words were said.
        Segment(10_000, 11_000, "On Friday I can.", "system"),
        timed(10_000, ("-", 10_300), ("Yes.", 10_800)),
    ],
)
def test_other_words_stay(line):
    assert without_words_heard_twice([line, NEXT], BEFORE) == [line, NEXT]


def test_a_line_that_would_have_no_time_left_stays():
    line = replace(timed(10_000, ("On", 10_300), ("Friday", 10_800), ("yes.", 11_400)), end_ms=11_300)
    assert without_words_heard_twice([line], BEFORE) == [line]


def test_without_a_line_before_or_the_times_of_its_words_all_words_stay():
    line = timed(10_000, ("On", 10_300), ("Friday", 10_800), ("yes.", 11_400))
    assert without_words_heard_twice([line], None) == [line]
    assert without_words_heard_twice([line], replace(BEFORE, words=None)) == [line]
    assert without_words_heard_twice([], BEFORE) == []

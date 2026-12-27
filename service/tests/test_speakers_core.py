import re
from dataclasses import replace

import pytest

from meetingnotes.core.speakers import (
    MAX_GAP_MS,
    MIN_SPEAKER_MS,
    MIN_TURN_MS,
    MINOR_SHARE,
    assign_speakers,
    cut_at_voices,
    drop_made_up_speakers,
    drop_minor_speakers,
    fill_gaps,
    final_labels,
    labelled,
)
from meetingnotes.core.word_times import packed
from meetingnotes.models import Segment
from meetingnotes.ports import SpeakerTurn


def seg(start, end):
    return Segment(start, end, "x", "system")


def turn(start, end, label):
    return SpeakerTurn(start, end, label)


# assign_speakers


def test_segment_inside_one_turn_gets_that_speaker():
    assert assign_speakers([seg(1000, 2000)], [turn(0, 5000, "A")]) == ["A"]


def test_segment_spanning_two_speakers_goes_to_the_one_who_spoke_most_of_it():
    turns = [turn(0, 1400, "A"), turn(1400, 3000, "B")]
    assert assign_speakers([seg(1000, 3000)], turns) == ["B"]


def test_overlap_is_summed_over_all_turns_of_a_speaker():
    turns = [turn(0, 600, "A"), turn(600, 1300, "B"), turn(1300, 1900, "A")]
    assert assign_speakers([seg(0, 1900)], turns) == ["A"]


def test_equal_overlap_goes_to_the_speaker_who_started_first():
    turns = [turn(1000, 2000, "B"), turn(0, 1000, "A")]
    assert assign_speakers([seg(500, 1500)], turns) == ["A"]


def test_short_turn_does_not_win_against_a_longer_one():
    short = MIN_TURN_MS - 1
    turns = [turn(0, 2000, "A"), turn(2000, 2000 + short, "B")]
    # B overlaps more of this segment, but only with a cough-length turn.
    assert assign_speakers([seg(1900, 2000 + short)], turns) == ["A"]


def test_short_turn_decides_when_nothing_longer_overlaps():
    assert assign_speakers([seg(100, 200)], [turn(100, 250, "B"), turn(5000, 9000, "A")]) == ["B"]


def test_no_overlap_takes_the_nearest_turn_within_the_gap():
    turns = [turn(0, 1000, "A"), turn(1700, 3000, "B")]
    assert assign_speakers([seg(1100, 1500)], turns) == ["A"]
    assert assign_speakers([seg(1300, 1600)], turns) == ["B"]


def test_no_turn_near_enough_gives_no_speaker():
    turns = [turn(0, 1000, "A")]
    assert assign_speakers([seg(1000 + MAX_GAP_MS + 1, 9000)], turns) == [None]
    assert assign_speakers([seg(1000 + MAX_GAP_MS, 9000)], turns) == ["A"]


def test_zero_length_segment_takes_the_turn_around_it():
    assert assign_speakers([seg(1500, 1500)], [turn(0, 1000, "A"), turn(1000, 2000, "B")]) == ["B"]


def test_no_turns_gives_no_speakers():
    assert assign_speakers([seg(0, 1000), seg(2000, 3000)], []) == [None, None]


def test_empty_and_backwards_turns_are_ignored():
    turns = [turn(0, 5000, "A"), turn(1000, 1000, "B"), turn(3000, 2000, "C")]
    assert assign_speakers([seg(900, 3100)], turns) == ["A"]


def test_no_segments_gives_an_empty_list():
    assert assign_speakers([], [turn(0, 1000, "A")]) == []


def test_turn_order_does_not_matter():
    turns = [turn(2000, 4000, "B"), turn(0, 2000, "A"), turn(4000, 6000, "A")]
    segments = [seg(0, 1500), seg(2100, 3900), seg(4200, 5000)]
    assert assign_speakers(segments, turns) == assign_speakers(
        segments, sorted(turns, key=lambda t: t.start_ms)
    )
    assert assign_speakers(segments, turns) == ["A", "B", "A"]


# drop_minor_speakers


def test_in_a_short_meeting_a_brief_speaker_is_kept():
    found = ["A", "B", None, "A"]
    assert drop_minor_speakers(found, [20_000, 4000, 1000, 10_000]) == found


def test_a_fragment_beside_a_long_speaker_is_not_told_apart():
    long = MIN_SPEAKER_MS * 8
    found = ["A", "FRAGMENT", "B", "SPLIT", "SPLIT", None]
    weights = [long, MIN_SPEAKER_MS // 2, MIN_SPEAKER_MS, MIN_SPEAKER_MS // 2, MIN_SPEAKER_MS // 2, 1000]
    assert drop_minor_speakers(found, weights) == ["A", None, "B", "SPLIT", "SPLIT", None]
    assert MIN_SPEAKER_MS // 2 < long * MINOR_SHARE


def test_no_speakers_found_stays_empty():
    assert drop_minor_speakers([None, None], [1000, 1000]) == [None, None]
    assert drop_minor_speakers([], []) == []


@pytest.mark.parametrize("longest", [MIN_SPEAKER_MS * 20, 100_000])
def test_a_speaker_right_at_the_floor_is_kept(longest):
    floor = min(MIN_SPEAKER_MS, int(longest * MINOR_SHARE))
    found = ["A", "B", "C"]
    assert drop_minor_speakers(found, [longest, floor, floor - 1]) == ["A", "B", None]


# drop_made_up_speakers


def said(*lines, pause_ms=0):
    """One line a second, with this pause between them."""
    step = 1000 + pause_ms
    return [Segment(i * step, i * step + 1000, text, "mic") for i, text in enumerate(lines)]


def test_a_voice_that_only_says_one_line_over_and_over_is_nobody():
    lines = said("Shall we begin?", *["Well."] * 2, " well", *["Well."] * 3, "Yes, let's.")
    found = ["A", "A", None, "MADE UP", "MADE UP", "MADE UP", None, "A"]
    assert drop_made_up_speakers(lines, found) == ["A", "A", None, None, None, None, None, "A"]


@pytest.mark.parametrize(
    "lines",
    [
        said("Shall we begin?", "Yes.", "Yes.", "Yes."),
        said("Yes.", "Yes.", "Yes.", "Yes.", "Let's go."),
        # Somebody who listens says yes every now and then.
        said("Yes.", "Yes.", "Yes.", "Yes.", "Yes.", pause_ms=5000),
    ],
)
def test_somebody_who_says_the_same_a_few_times_or_something_else_too_is_told_apart(lines):
    found = ["B"] * len(lines)
    assert drop_made_up_speakers(lines, found) == found


def test_without_lines_nobody_is_made_up():
    assert drop_made_up_speakers([], []) == []


# final_labels


def test_first_labelling_numbers_speakers_by_first_appearance():
    found = ["SPEAKER_01", "SPEAKER_00", "SPEAKER_01", None]
    assert final_labels([None] * 4, found, [1000] * 4) == ["Speaker 1", "Speaker 2", "Speaker 1", None]


def test_others_and_me_are_never_reused():
    previous = ["others", "others", "me"]
    assert final_labels(previous, ["X", "Y", "X"], [10, 10, 10]) == ["Speaker 1", "Speaker 2", "Speaker 1"]


def test_relabel_keeps_the_label_of_the_same_voice_even_when_the_diarizer_renumbers():
    previous = ["Speaker 1", "Speaker 2", "Speaker 1", "Speaker 2"]
    found = ["SPEAKER_01", "SPEAKER_00", "SPEAKER_01", "SPEAKER_00"]
    assert final_labels(previous, found, [1000] * 4) == previous


def test_relabel_matches_by_shared_time_not_by_count_of_lines():
    previous = ["Speaker 1", "Speaker 1", "Speaker 2"]
    # B shares one long line with Speaker 2 and A shares two short ones with Speaker 1.
    found = ["A", "A", "B"]
    assert final_labels(previous, found, [100, 100, 5000]) == ["Speaker 1", "Speaker 1", "Speaker 2"]


def test_each_earlier_label_goes_to_one_found_speaker_only():
    previous = ["Speaker 1", "Speaker 1", "Speaker 1"]
    found = ["A", "B", "A"]
    labels = final_labels(previous, found, [1000, 500, 1000])
    assert labels == ["Speaker 1", "Speaker 2", "Speaker 1"]


def test_a_new_speaker_never_takes_an_earlier_label_that_lost_its_voice():
    # Speaker 2 (maybe renamed) is not found again; the new voice must not inherit that name.
    previous = ["Speaker 1", "Speaker 2", None]
    found = ["A", None, "C"]
    assert final_labels(previous, found, [1000, 1000, 1000]) == ["Speaker 1", None, "Speaker 3"]


def test_two_voices_merged_into_one_keep_the_label_they_share_most():
    previous = ["Speaker 1", "Speaker 2", "Speaker 2"]
    assert final_labels(previous, ["A", "A", "A"], [1000] * 3) == ["Speaker 2"] * 3


def test_final_labels_needs_equal_lengths():
    with pytest.raises(ValueError):
        final_labels(["Speaker 1"], ["A", "B"], [1, 1])


# fill_gaps


def test_unplaced_lines_take_the_speaker_before_them_or_the_first_one():
    assert fill_gaps([None, "A", None, None, "B", None]) == ["A", "A", "A", "A", "B", "B"]
    assert fill_gaps([None, None]) == [None, None]
    assert fill_gaps([]) == []


# cut_at_voices and labelled


def spoken(text, start=0, each=500, id=1):
    """A line with one word every `each` ms."""
    said = [
        (word, (start + i * each) / 1000, (start + (i + 1) * each) / 1000)
        for i, word in enumerate(re.findall(r"\s*\S+", text))
    ]
    return Segment(start, start + len(said) * each, text, "system", id=id, words=packed(said, text, start))


TWO = "one two three four five six seven eight"


def texts(segments, turns):
    return [s.text for s in cut_at_voices(segments, turns)]


def test_a_line_is_cut_where_the_voice_changes():
    pieces = cut_at_voices([spoken(TWO)], [turn(0, 2000, "A"), turn(2000, 4000, "B")])
    assert [(p.text, p.start_ms, p.end_ms) for p in pieces] == [
        ("one two three four", 0, 2000),
        ("five six seven eight", 2000, 4000),
    ]


def test_a_line_can_be_cut_twice():
    turns = [turn(0, 1500, "A"), turn(1500, 3000, "B"), turn(3000, 4000, "A")]
    assert texts([spoken(TWO)], turns) == ["one two three", "four five six", "seven eight"]


def test_a_few_words_or_a_moment_of_another_voice_leave_the_line_whole():
    two_words = [turn(0, 3000, "A"), turn(3000, 4000, "B")]
    assert texts([spoken(TWO)], two_words) == [TWO]
    quick = [turn(0, 750, "A"), turn(750, 1200, "B")]
    assert texts([spoken(TWO, each=150)], quick) == [TWO]


def test_somebody_who_talks_at_the_same_time_does_not_cut_the_line():
    turns = [turn(0, 4000, "A"), turn(1900, 4100, "B")]
    assert texts([spoken(TWO)], turns) == [TWO]


def test_words_nobody_was_found_for_stay_with_the_line():
    turns = [turn(0, 500, "A"), turn(7000, 8000, "A"), turn(8000, 8500, "B")]
    line = spoken(TWO, each=1000)
    assert texts([line], turns) == [TWO]


def test_a_line_without_word_times_stays_whole():
    line = replace(spoken(TWO), words=None)
    assert cut_at_voices([line], [turn(0, 2000, "A"), turn(2000, 4000, "B")]) == [line]


def test_only_turns_near_the_line_matter():
    lines = [spoken(TWO), spoken(TWO, start=10_000, id=2)]
    pieces = cut_at_voices(lines, [turn(0, 4000, "A"), turn(10_000, 12_000, "A"), turn(12_000, 14_000, "B")])
    assert [p.id for p in pieces] == [1, 2, 2]


def test_pieces_that_get_the_same_label_are_one_line_again():
    line = spoken(TWO)
    turns = [turn(0, 1500, "A"), turn(1500, 3000, "B"), turn(3000, 4000, "A")]
    pieces = cut_at_voices([line], turns)

    assert labelled([line], pieces, ["Speaker 1"] * 3) == [[replace(line, speaker="Speaker 1")]]
    [parts] = labelled([line], pieces, ["Speaker 1", "Speaker 1", "Speaker 2"])
    assert [(p.speaker, p.text) for p in parts] == [
        ("Speaker 1", "one two three four five six"),
        ("Speaker 2", "seven eight"),
    ]

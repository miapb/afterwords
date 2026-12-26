import numpy as np
import pytest
from meetingnotes.ports import SpeakerTurn

from prepare_voices import RATE, is_fair_pair, only, shorter
from voices import Outcome, best_match, judge, report, spoken_lines


def test_speech_goes_on_over_a_short_pause_and_is_cut_into_lines():
    lines = spoken_lines([(0, 2, "a"), (2.3, 9, "a"), (3, 3.2, "b"), (20, 21, "b")])
    assert [(line.start, line.end, line.who) for line in lines] == [
        (0, 4.5, "a"),
        (4.5, 9, "a"),
        (20, 21, "b"),
    ]


def test_the_labels_can_have_any_name():
    turns = [(0, 5, "anna"), (5, 10, "per")]
    found = [SpeakerTurn(0, 5000, "SPEAKER_07"), SpeakerTurn(5000, 10_000, "SPEAKER_01")]
    assert judge(turns, found, given=False) == Outcome(2, 2, 1.0)


def test_two_people_taken_for_one_are_half_right():
    turns = [(0, 5, "anna"), (5, 10, "per")]
    assert judge(turns, [SpeakerTurn(0, 10_000, "x")], given=False) == Outcome(2, 1, 0.5)
    assert judge(turns, [], given=False) == Outcome(2, 0, 0)


def test_a_brief_voice_is_hidden_unless_the_number_was_given():
    turns = [(0, 40, "anna"), (40, 41, "per")]
    found = [SpeakerTurn(0, 40_000, "x"), SpeakerTurn(40_000, 41_000, "y")]
    assert judge(turns, found, given=False).found == 1
    assert judge(turns, found, given=True).found == 2


def test_the_best_match_with_more_people_than_voices():
    shared = {("a", "x"): 5, ("b", "x"): 7, ("c", "y"): 1}
    assert best_match(["a", "b", "c"], ["x", "y"], shared) == 8


def test_the_report_counts_too_few_and_too_many():
    rows = report({"pair": [Outcome(2, 2, 1.0), Outcome(2, 1, 0.5), Outcome(2, 3, 0.9)]}).splitlines()
    assert rows[-1] == "| pair | 1 of 3 | 1 | 1 | 80.0% | 50% |"


def test_only_the_wanted_people_are_kept():
    audio = np.concatenate([np.full(4 * RATE, level, np.float32) for level in (0.1, 0.2, 0.3)])
    sound, turns = only(audio, [(0, 4, "a"), (4, 8, "b"), (8, 12, "c")], ["a", "c"], 60)
    assert not np.isclose(sound, 0.2).any()
    assert [who for *_, who in turns] == ["a", "c"]
    assert turns[-1][1] == pytest.approx(len(sound) / RATE)


def test_fair_pairs_and_shorter_samples():
    assert is_fair_pair([(0, 50, "a"), (50, 61, "b")])
    assert not is_fair_pair([(0, 50, "a"), (50, 59, "b")])
    audio, turns = shorter(np.zeros(200 * RATE), [(0, 130, "a"), (130, 140, "b")])
    assert len(audio) == 120 * RATE and turns == [(0, 120, "a")]

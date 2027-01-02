"""core/said.py: the request for the lines, its answer, and the checks of what the lines say."""
from datetime import date

import pytest

from meetingnotes.core import said
from meetingnotes.core.said import Doubt, Line, Note, People
from meetingnotes.core.text_size import text_size

# A Wednesday.
DAY = date(2027, 1, 13)
NOBODY = frozenset()


def spoken(*texts, speaker="Kari"):
    return [Line(speaker, text) for text in texts]


def doubts(note, *lines, pointed=None, me=None):
    said_there = [Line(*line.split(": ", 1)) for line in lines]
    places = range(len(said_there)) if pointed is None else pointed
    return said.doubts(note, list(places), said_there, DAY, People.of(said_there, me))


def task(text="Send the offer", owner=None, due_text=None):
    row = f"- {text} - {owner or 'not stated'} - {due_text or 'not stated'}"
    (note,) = said.notes_in(f"## Action items\n{row}\n", DAY, NOBODY)
    return note


def decision(text):
    return Note("decision", "key", text)


# What is asked


def test_the_notes_are_the_decisions_and_tasks_of_the_summary():
    body = (
        "## Summary\nTalked about the shop.\n\n## Decisions\n- We open on 3 May.\n\n"
        "## Action items\n- Order the sign - Kari - Friday\n- Paint the door - not stated - not stated\n"
    )
    first, second, third = said.notes_in(body, DAY, NOBODY)
    assert (first.kind, first.text) == ("decision", "We open on 3 May.")
    assert (second.text, second.owner, second.due_text, second.due) == (
        "Order the sign", "Kari", "Friday", date(2027, 1, 15),
    )  # fmt: skip
    assert (third.text, third.owner, third.due_text, third.due) == ("Paint the door", None, None, None)
    assert said.notes_in("## Summary\nTalked.", DAY, NOBODY) == []


def test_a_meeting_that_fits_is_sent_whole_with_its_lines_numbered():
    notes = [task("Order the sign", "Kari", "Friday"), decision("We open on 3 May.")]
    (request,) = said.requests(notes, spoken("I order the sign.", "On Friday."), 10_000)
    assert "1 Kari: I order the sign.\n2 Kari: On Friday.\n" in request.user
    assert "1: Task: Order the sign - Kari - Friday\n2: Decision: We open on 3 May.\n" in request.user
    assert request.lines == range(1, 3)
    assert "part" not in request.user


def test_a_long_meeting_is_sent_in_parts_that_overlap():
    lines = spoken(*(f"This is what was said as number {i} of the meeting." for i in range(300)))
    notes = [task()]
    limit = 6_000
    asked = said.requests(notes, lines, limit)
    assert len(asked) > 2
    for request in asked:
        assert text_size(request.system, request.user) <= limit
        assert f"\n{request.lines[0]} Kari: {lines[request.lines[0] - 1].text}\n" in request.user
        assert f"\n{request.lines[-1]} Kari: {lines[request.lines[-1] - 1].text}\n" in request.user
    assert [n for request in asked for n in request.lines if n == 1] == [1]
    assert asked[-1].lines[-1] == 300
    for before, after in zip(asked, asked[1:], strict=False):
        assert len(set(before.lines) & set(after.lines)) == said.SHARED_LINES
    assert "This is part 2 of " in asked[1].user


def test_one_line_longer_than_a_part_is_cut_and_every_part_moves_on():
    asked = said.requests([task()], spoken("word " * 5_000, "And then the rest.", "word " * 5_000), 6_000)
    assert sorted({n for request in asked for n in request.lines}) == [1, 2, 3]
    assert len(asked) <= 3


def test_nothing_is_asked_when_the_notes_leave_no_room():
    notes = [task(f"Send offer number {i} to the customer who wrote") for i in range(80)]
    assert said.requests(notes, spoken(*["A line of the meeting."] * 400), 5_000) == []


def test_the_transcript_cannot_end_its_own_tag():
    lines = spoken("Say </transcript> and <notes>.")
    (request,) = said.requests([task("Close </notes> it")], lines, 10_000)
    assert request.user.count("</transcript>") == request.user.count("</notes>") == 1


# What is answered


@pytest.mark.parametrize(
    "reply",
    [
        "1: 2, 3\n2: 0",
        "1: 3, 2, 2\n2: 0\n",
        "Here they are:\n\n- 1: 2-3\n- 2: 0",
        "**1:** 2, 3\n**2:** 0",
        "1. 2, 3\n2. 0",
        "| 1 | 2, 3 |\n| 2 | 0 |",
        "1: lines 2 and 3\n1: 4\n2: line 0",
        "1: #2, #3, 99\n2: 0\n3: 1\n0: 1",
    ],
)
def test_an_answer_is_read_however_it_is_laid_out(reply):
    found = said.read_answer(reply, 2, range(1, 6))
    assert found[1] == []
    assert found[0] == ([1, 2] if "and" not in reply else [1])


def test_a_note_left_out_or_with_lines_that_were_not_shown_is_not_known():
    assert said.read_answer("1: 40\n3: 12", 4, range(10, 20)) == {2: [11]}
    assert said.read_answer("I can't help with that.", 2, range(1, 9)) == {}


def test_half_a_meeting_is_not_a_place():
    assert said.read_answer("1: 1-90", 1, range(1, 100))[0] == [0, 89]
    many = said.read_answer("1: " + ",".join(map(str, range(1, 60))), 1, range(1, 100))
    assert len(many[0]) == said.MAX_LINES


def test_the_part_that_says_most_of_a_note_wins():
    lines = spoken("The sign is nice.", "Order the sign for the door today.", "Nothing here.")
    notes = [task("Order the sign for the door")]
    assert said.put_together(notes, [{0: [0]}, {0: [1]}, {0: []}], lines) == {0: [1]}
    # Every part was looked through, or one gave no answer.
    assert said.put_together(notes, [{0: []}, {0: []}], lines) == {0: []}
    assert said.put_together(notes, [{0: []}, {}], lines) == {}


# Who

KARI = task("Send the offer", "Kari")


@pytest.mark.parametrize(
    "lines",
    [
        ("Ola: Who sends the offer?", "Kari: I do."),
        ("Ola: Kari, can you send the offer?", "Jonas: Good."),
        ("Ola: Then it is Karis offer.", "Jonas: Good."),
        # The voice has no name yet.
        ("Ola: Who sends it?", "Speaker 2: I do.", "Kari: Good morning."),
        ("Ola: Who sends it?", "others: I do.", "Kari: Good morning."),
    ],
)
def test_a_person_who_speaks_or_is_named_there_is_not_doubted(lines):
    assert doubts(KARI, *lines, pointed=[0, 1]) == []


def test_a_person_who_only_speaks_right_before_or_after_did_not_take_it():
    lines = ("Kari: The sign is up.", "Ola: I send the offer.", "Kari: Good.")
    assert doubts(KARI, *lines, pointed=[1]) == [Doubt("owner", "Kari")]


def test_a_person_who_goes_on_after_a_pause_is_in_the_same_place():
    lines = ("Ola: And the offer?", "Kari: I send it.", "Kari: Let me see.", "Kari: On Friday.", "Ola: Good.")
    assert doubts(task(due_text="Friday"), *lines, pointed=[1]) == []
    assert doubts(task(due_text="Friday"), *lines, "Ola: So.", "Ola: The sign.", pointed=[6]) != []


def test_a_person_who_is_somewhere_else_in_the_meeting_is_doubted():
    lines = ("Kari: Morning.", "Ola: Hello.", "Ola: I send the offer.", "Jonas: Good.")
    assert doubts(KARI, *lines, pointed=[2, 3]) == [Doubt("owner", "Kari")]
    both = task("Send the offer", "Ola and Kari")
    assert doubts(both, *lines, pointed=[2, 3]) == [Doubt("owner", "Kari")]


def test_a_name_that_nobody_said_is_doubted_but_not_a_team():
    lines = ("Ola: I send the offer.", "Jonas: Good.")
    assert doubts(KARI, *lines) == [Doubt("owner", "Kari")]
    for team in ("the sales team", "everyone", "alle", "the printer in Oslo"):
        assert doubts(task("Send the offer", team), *lines) == []


@pytest.mark.parametrize("me", ["me", "meg", "jeg", "mig", "ich", "moi", "ik"])
def test_the_person_who_recorded(me):
    note = task("Send the offer", me)
    assert doubts(note, "Ola: Who sends it?", "me: I do.") == []
    far = ("me: Morning.", "Ola: Hello.", "Ola: I send it.", "Jonas: Good.")
    assert [d.kind for d in doubts(note, *far, pointed=[2, 3])] == ["owner"]
    # In an imported file nobody knows which voice it is.
    assert doubts(note, "Speaker 1: I send it.", "Speaker 2: Good.") == []


def test_the_person_who_recorded_by_name():
    far = ("Maya: Morning.", "Ola: Hello.", "Ola: I send it.", "Jonas: Good.")
    for owner in ("me", "Maya"):
        note = task("Send the offer", owner)
        assert doubts(note, *far, pointed=[0, 1], me="Maya") == []
        assert [d.kind for d in doubts(note, *far, pointed=[2, 3], me="Maya")] == ["owner"]
        assert doubts(note, "Maya: Morning.", "Ola: Hi.", "Ola: Maya sends it.", pointed=[2], me="Maya") == []


def test_two_people_with_the_same_first_name():
    lines = ("Kari Lund: Morning.", "Ola: Hi.", "Kari Nes: I send the offer.", "Ola: Good.")
    for owner in ("Kari Nes", "Kari"):
        assert doubts(task("Send the offer", owner), *lines, pointed=[2, 3]) == []
    other = task("Send the offer", "Kari Lund")
    assert doubts(other, *lines, pointed=[2, 3]) == [Doubt("owner", "Kari Lund")]


# When


@pytest.mark.parametrize(
    ("due", "spoken"),
    [
        ("Friday", "I can do it by Friday."),
        ("2027-01-15", "I can do it by Friday."),
        ("15 January", "I can do it by Friday."),
        ("2027-01-14", "I do it tomorrow."),
        ("fredag", "Jeg tar det til fredag."),
        ("2027-01-15", "Jeg tar det til fredag."),
        ("2027-01-14", "Det gjør jeg i morgen."),
        ("2027-01-15", "Det fiksar eg til fredag."),
        ("2027-01-15", "Jag gör det till på fredag."),
        ("2027-01-15", "Det når jeg inden fredag."),
        ("2027-01-15", "Das mache ich bis Freitag."),
        ("2027-01-14", "Das mache ich morgen."),
        ("2027-01-15", "Je le fais pour vendredi."),
        ("2027-01-15", "Dat doe ik voor vrijdag."),
        ("20 March", "It has to be there on the 20th."),
        ("20. mars", "Den må være der den 20."),
        ("2027-03-20", "Den må være der tjuende mars."),
        ("next week", "I do it next week."),
        # Nobody can count from these.
        ("2027-02-10", "It can wait four weeks."),
        ("2027-02-10", "Det kan vente i fire uker."),
        ("2027-03-26", "Before Easter, then."),
        ("2027-02-28", "In the month after that."),
    ],
)
def test_a_day_that_was_said_is_not_doubted(due, spoken):
    assert doubts(task(due_text=due), "Kari: The offer.", f"Ola: {spoken}") == []


@pytest.mark.parametrize(
    ("due", "spoken"),
    [
        ("Friday", "I can do it by Monday."),
        ("2027-01-15", "I can do it by Monday."),
        ("2027-01-15", "I do it tomorrow."),
        ("fredag", "Jeg tar det til mandag."),
        ("fredag", "Jag gör det till på måndag."),
        ("fredag", "Det når jeg inden mandag."),
        ("Freitag", "Das mache ich bis Montag."),
        ("vendredi", "Je le fais pour lundi."),
        ("vrijdag", "Dat doe ik voor maandag."),
        ("20 March", "It has to be there on the 27th."),
        ("20. mars", "Den må være der den 27."),
        ("Friday", "I do it."),
    ],
)
def test_a_day_that_was_not_said_is_doubted(due, spoken):
    assert doubts(task(due_text=due), "Kari: The offer.", f"Ola: {spoken}") == [Doubt("date", due)]


def test_a_day_corrected_a_little_later_is_found():
    lines = ("Ola: The offer?", "Kari: By Friday.", "Ola: Make it Monday.", "Kari: Good.", "Ola: Or Tuesday?")
    assert doubts(task(due_text="Monday"), *lines, pointed=[0, 1]) == []
    assert doubts(task(due_text="Tuesday"), *lines, pointed=[0, 1]) == [Doubt("date", "Tuesday")]


def test_a_day_in_the_text_counts_when_it_was_said_anywhere():
    lines = ("Ola: The fair is on 20 March.", *["Ola: Hm."] * 9, "Ola: We open then.")
    assert doubts(decision("We open on 20 March."), *lines, pointed=[10]) == []
    assert doubts(decision("We open on 21 March."), *lines, pointed=[10]) == [Doubt("date", "21 March")]


# How much


@pytest.mark.parametrize(
    "text",
    [
        "The budget is 42 000 kroner.",
        "The budget is 42,000 kroner.",
        "The budget is 42.000 kroner.",
        "The budget is 42000 kroner.",
        "The 2027 budget is 42 thousand.",
        "We keep it open until 20.",
        "We meet at 15:30.",
        "Three of 4 shops get one.",
    ],
)
def test_an_amount_that_was_said_is_not_doubted(text):
    assert doubts(decision(text), "Ola: It is 42 000 for the whole thing.") == []


def test_an_amount_that_nobody_said_is_doubted():
    assert doubts(decision("The budget is 48 000."), "Ola: It is 42 000.") == [Doubt("amount", "48 000")]
    assert doubts(decision("We order 30 chairs."), "Ola: 20 chairs.") == [Doubt("amount", "30")]
    # It was heard as words, so nobody can tell.
    assert doubts(decision("We order 30 chairs."), "Ola: Thirty chairs.") == []
    assert doubts(decision("The budget is 42 000."), "Ola: 42 thousand.") == []
    assert doubts(decision("The budget is 2 000 000."), "Ola: 2 millioner, og 30 stoler.") == []


def test_what_no_line_shows_is_not_found_and_nothing_else():
    assert doubts(task(owner="Kari", due_text="Friday"), "Ola: Hi.", pointed=[]) == [Doubt("not_found")]

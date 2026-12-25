import logging
import threading
import time
from datetime import date

import pytest

from fakes import FakeEngine, make_deps
from meetingnotes import store
from meetingnotes.core.action_items import (
    Due,
    extract,
    is_none_line,
    match_key,
    parse_due,
    split_line,
    whole_sections,
)
from meetingnotes.core.code_match import extract_topics
from meetingnotes.db.connection import connect
from test_api import add_meeting, client_for
from test_compare import database_at

# A Thursday.
DAY = date(2026, 12, 3)

ENGLISH = """## Summary
We planned the release.

## Decisions
- Ship on Monday - decided by me

## 3. Action items
- Write the TASK-A release notes - me - Friday
- **Book** the TASK-B demo room — Speaker 2 — 2026-12-10
1. Check the TASK-C licences - not stated - not stated
2. Fix the TASK-D build - pipeline - me - Friday

## Open questions
- Who hosts the demo?
"""


def tasks(markdown: str, day: date = DAY) -> list[tuple]:
    return [(i.task, i.owner, i.due_text) for i in extract(markdown, day).items]


# Parsing the section


def test_items_come_from_the_action_items_section_only_split_as_the_template_asks():
    assert tasks(ENGLISH) == [
        ("Write the TASK-A release notes", "me", "Friday"),
        ("Book the TASK-B demo room", "Speaker 2", "2026-12-10"),
        ("Check the TASK-C licences", None, None),
        ("Fix the TASK-D build - pipeline - me - Friday", None, None),
    ]


def test_the_whole_section_is_known_so_the_summary_can_leave_it_out():
    lines = ENGLISH.splitlines()
    ((start, end),) = extract(ENGLISH, DAY).whole_sections
    assert lines[start] == "## 3. Action items"
    assert lines[end] == "## Open questions"


def test_norwegian_headings_missing_words_and_dates():
    summary = """**Oppsummering**
Vi gikk gjennom budsjettet.

**Aksjonspunkter:**
- Sende TASK-E budsjettet - Speaker 1 - fredag
- Oppdatere TASK-F planen - ikke oppgitt - 5. desember
- Ringe TASK-G leverandøren - meg - ikke oppgitt
"""
    found = extract(summary, DAY).items
    assert [(i.task, i.owner, i.due_text) for i in found] == [
        ("Sende TASK-E budsjettet", "Speaker 1", "fredag"),
        ("Oppdatere TASK-F planen", None, "5. desember"),
        ("Ringe TASK-G leverandøren", "meg", None),
    ]
    assert [(i.due.date, i.due.approximate) for i in found] == [
        (date(2026, 12, 4), True), (date(2026, 12, 5), False), (None, False),
    ]


@pytest.mark.parametrize(
    "heading",
    [
        "# Action items",
        "#### Action Items ####",
        "### 3. Action items (task - owner - deadline)",
        "**Action items**",
        "**3. Action items:**",
        "Action items:",
        "Next steps:",
        "## Oppfølging",
        "## Handlingspunkter",
        "3) Tiltak:",
    ],
)
def test_odd_headings_are_found(heading):
    assert tasks(f"Intro text.\n\n{heading}\n* Do TASK-H - me - today\n") == [("Do TASK-H", "me", "today")]


def test_a_section_that_says_none_has_no_items_and_is_still_whole():
    for line in ("None.", "- None", "Ingen.", "No action items were agreed.", "_Ingen aksjonspunkter_",
                 "- Not stated"):
        summary = f"## Action items\n{line}\n\n## Topics\nText."
        found = extract(summary, DAY)
        assert found.items == [] and found.whole_sections == [(0, 3)], line


def test_an_empty_section_or_a_row_without_a_task_keeps_the_section_shown():
    for summary in (
        "## Action items\n### Speaker 1\n- Do TASK-Z - me - Friday\n",
        "## Action items\n| Task | Owner |\n|---|---|\n| | me |\n",
    ):
        assert extract(summary, DAY).whole_sections == [], summary


@pytest.mark.parametrize(
    "summary",
    [
        "## Action items\n### Speaker 1\n- Do TASK-AE - Friday\n- Do TASK-AF\n"
        "### Speaker 2\n- Do TASK-AG\n\n"
        "## Open questions\n- Why?\n",
        "## Action items\n**Speaker 1**\n- Do TASK-AE - Friday\n- Do TASK-AF\n"
        "**Speaker 2:**\n- Do TASK-AG\n\n"
        "## Open questions\n- Why?\n",
        "## Oppgaver\n### Speaker 1\n- Do TASK-AE - fredag\n- Do TASK-AF\n### Speaker 2\n- Do TASK-AG\n\n"
        "## Åpne spørsmål\n- Hvorfor?\n",
        "## Aksjonspunkter\n**Speaker 1**\n- Do TASK-AE - fredag\n- Do TASK-AF\n"
        "**Speaker 2**\n- Do TASK-AG\n\n"
        "## Åpne spørsmål\n- Hvorfor?\n",
    ],
)
def test_items_grouped_under_owner_headings_take_the_heading_as_owner(summary):
    found = extract(summary, DAY)
    # "Do TASK-AE - Friday" has two parts, not three, so it stays whole: nothing is guessed.
    assert [(i.owner, i.task.split(" - ")[0]) for i in found.items] == [
        ("Speaker 1", "Do TASK-AE"),
        ("Speaker 1", "Do TASK-AF"),
        ("Speaker 2", "Do TASK-AG"),
    ]
    # The open questions after it are not items, and the items can stand in for the section.
    assert found.whole_sections == [(0, summary.splitlines().index("") + 1)]


@pytest.mark.parametrize(
    "label",
    ["### Other", "### Annet", "**General**", "### Next week", "### Før lansering", "### 2026-12-10",
     "### The things that we still need to look at", "### Fredag"],
)
def test_a_group_label_that_is_not_a_name_is_no_owner_and_never_a_task(label):
    summary = f"## Action items\n{label}\n- Do TASK-AH\n- Do TASK-AI - me - Friday\n"
    found = extract(summary, DAY)
    assert [(i.task, i.owner) for i in found.items] == [("Do TASK-AH", None), ("Do TASK-AI", "me")]
    assert found.whole_sections == []


def test_a_label_over_items_with_owners_of_their_own_is_a_topic_not_an_owner():
    summary = "## Neste steg\n### Frontend\n- Do TASK-AJ - Speaker 1 - fredag\n- Do TASK-AK\n"
    found = extract(summary, DAY)
    assert [(i.task, i.owner) for i in found.items] == [("Do TASK-AJ", "Speaker 1"), ("Do TASK-AK", None)]
    assert found.whole_sections == []


def test_a_heading_as_high_as_the_section_or_a_known_section_ends_it():
    summary = (
        "## Action items\n### Speaker 1\n- Do TASK-AL\n### Decisions\n- Ship TASK-AM\n"
        "## Topics\n- Talk TASK-AO\n"
    )
    assert [(i.task, i.owner) for i in extract(summary, DAY).items] == [("Do TASK-AL", "Speaker 1")]
    summary = "# Notes\n**Action items**\n- Do TASK-AL\n**Speaker 1**\n- Ship TASK-AM\n"
    assert [i.task for i in extract(summary, DAY).items] == ["Do TASK-AL"]


def test_no_section_no_items():
    found = extract("## Summary\nWe talked.\n\n## Topics\n- Budget - me - Friday\n", DAY)
    assert found.items == [] and found.whole_sections == []


def test_text_that_is_not_an_item_keeps_the_section_shown():
    summary = "## Action items\nThese were agreed:\n- Do TASK-I - me - Friday\n  - with care\n"
    found = extract(summary, DAY)
    assert [i.task for i in found.items] == ["Do TASK-I"]
    assert found.whole_sections == []


def test_plain_lines_in_the_template_shape_are_items():
    assert tasks("Action items:\nDo TASK-J - me - Friday\n") == [("Do TASK-J", "me", "Friday")]


def test_a_code_fence_is_never_read_as_items():
    summary = "## Action items\n```\n- Do TASK-K - me - Friday\n```\n"
    found = extract(summary, DAY)
    assert found.items == [] and found.whole_sections == []


def test_a_table_with_task_owner_and_deadline_columns():
    summary = """## Action items
| Task | Owner | Deadline |
|------|-------|----------|
| Do TASK-L | me | 2026-12-24 |
| Do TASK-M | not stated | |
"""
    assert tasks(summary) == [("Do TASK-L", "me", "2026-12-24"), ("Do TASK-M", None, None)]


def test_two_action_sections_are_both_read():
    summary = "## Action items\n- Do TASK-N - me - Friday\n\n## Next steps\n- Do TASK-O - me - Monday\n"
    assert [t for t, _, _ in tasks(summary)] == ["Do TASK-N", "Do TASK-O"]
    assert extract(summary, DAY).whole_sections == [(0, 3), (3, 5)]


@pytest.mark.parametrize(
    "line, expected",
    [
        ("Do it - me - Friday", ("Do it", "me", "Friday")),
        ("Do it – Owner: me – Deadline: Friday.", ("Do it", "me", "Friday")),
        ("Do it (Owner: me, Deadline: Friday)", ("Do it", "me", "Friday")),
        ("Do it | me | Friday", ("Do it", "me", "Friday")),
        ("Do it - me", ("Do it - me", None, None)),
        ("Do it", ("Do it", None, None)),
        ("Do it - the whole team and everyone else who joined late - Friday",
         ("Do it - the whole team and everyone else who joined late - Friday", None, None)),
        ("Do the pre-release check - me - N/A", ("Do the pre-release check", "me", None)),
        ("[Read](http://x) the `docs` - me - TBD", ("Read the docs", "me", None)),
    ],
)
def test_split_line(line, expected):
    assert split_line(line) == expected


def test_none_lines():
    assert is_none_line("None.") and is_none_line("ingen tiltak") and is_none_line("Ikke oppgitt")
    assert not is_none_line("No tests for the parser - me - Friday")
    assert not is_none_line("Nobody owns the backlog yet")


@pytest.mark.parametrize(
    "text, day, approximate",
    [
        ("2026-12-10", date(2026, 12, 10), False),
        ("by 2026-12-10", date(2026, 12, 10), False),
        ("5 December", date(2026, 12, 5), False),
        ("5th of Dec", date(2026, 12, 5), False),
        ("December 5, 2027", date(2027, 12, 5), False),
        ("Friday, 5 December", date(2026, 12, 5), False),
        ("5. desember", date(2026, 12, 5), False),
        ("innen 5. des.", date(2026, 12, 5), False),
        ("5.12.", date(2026, 12, 5), False),
        ("05.12.27", date(2027, 12, 5), False),
        ("13/12", date(2026, 12, 13), False),
        ("12/13/2026", date(2026, 12, 13), False),
        ("10 January", date(2027, 1, 10), False),
        ("today", date(2026, 12, 3), False),
        ("i morgen", date(2026, 12, 4), False),
        ("Friday", date(2026, 12, 4), True),
        ("by Monday", date(2026, 12, 7), True),
        ("Thursday", date(2026, 12, 10), True),
        ("Friday (tentative)", date(2026, 12, 4), True),
        ("fredag (foreløpig)", date(2026, 12, 4), True),
        ("innen fredag", date(2026, 12, 4), True),
        ("next week", date(2026, 12, 11), True),
        ("neste uke", date(2026, 12, 11), True),
        ("end of the week", date(2026, 12, 4), True),
        ("end of month", date(2026, 12, 31), True),
        ("in two weeks", date(2026, 12, 17), True),
        ("om 3 dager", date(2026, 12, 6), True),
    ],
)
def test_due_dates_that_are_clear(text, day, approximate):
    due = parse_due(text, DAY)
    assert (due.date, due.approximate) == (day, approximate)


@pytest.mark.parametrize(
    "text",
    [
        "soon", "ASAP", "3/4", "5/12", "31 February", "next month", "Q1", "Friday if possible", "1.520",
        "10.122026", "next Friday", "neste torsdag", "Next Monday (tentative)", "", None,
    ],
)
def test_due_text_without_a_clear_day_gets_no_date(text):
    assert parse_due(text, DAY).date is None


def test_weekdays_count_from_the_meetings_own_day():
    monday = date(2026, 11, 30)
    assert parse_due("Friday", monday).date == date(2026, 12, 4)
    assert parse_due("Monday", monday).date == date(2026, 12, 7)


def test_next_weekday_could_be_this_week_or_the_next_so_it_gets_no_date():
    friday = date(2026, 12, 4)
    assert parse_due("Friday", friday) == Due(date(2026, 12, 11), approximate=True)
    for text in ("next Friday", "Next friday", "neste fredag"):
        assert parse_due(text, friday).date is None, text
    item = extract("## Action items\n- Do TASK-AN - me - next Friday\n", friday).items[0]
    assert (item.due_text, item.due.date) == ("next Friday", None)


def test_match_key_ignores_case_marks_and_spacing():
    assert match_key("Write the **release** notes!") == match_key("write  the release notes")
    assert match_key("Write the notes") != match_key("Write the release notes")


def test_code_topics_still_leave_owner_and_deadline_out():
    texts = [t.text for t in extract_topics(ENGLISH) if t.kind == "action"]
    assert "Write the TASK-A release notes" in texts


# Matching when a summary is redone


def meeting(conn, started_at="2026-12-03T12:00:00+00:00", space="work", title="Sync"):
    return store.create_notes_meeting(
        conn, title=title, space=space, engine="claude_api", started_at=started_at
    )


def summary(conn, meeting_id, *lines, heading="## Action items", engine="e"):
    body = "## Summary\nText.\n\n" + heading + "\n" + "\n".join(f"- {line}" for line in lines) + "\n"
    return store.add_summary(
        conn, meeting_id, engine=engine, model="m", template_id=None, body_markdown=body
    )


def items(conn, meeting_id):
    return store.list_action_items(conn, meeting_id=meeting_id)


def content(item):
    return (item.task, item.owner, item.due_text, item.due_date, item.done, item.edited, item.updated_at)


def by_task(conn, meeting_id):
    return {i.task: i for i in items(conn, meeting_id)}


def test_a_new_summary_keeps_ticks_and_drops_open_items_it_no_longer_has(conn):
    m = meeting(conn)
    lines = ("Write TASK-A notes - me - Friday", "Book TASK-B room - me - Monday", "Call TASK-C - me - today")
    summary(conn, m.id, *lines)
    first = by_task(conn, m.id)
    store.update_action_item(conn, m.id, first["Write TASK-A notes"].id, done=True)
    store.update_action_item(conn, m.id, first["Call TASK-C"].id, done=True)

    redo = summary(conn, m.id, "Book TASK-B room - Speaker 2 - Monday", "write task-a notes. - me - Friday",
                   heading="### 3. Action Items")
    now = by_task(conn, m.id)
    assert set(now) == {"write task-a notes.", "Book TASK-B room", "Call TASK-C"}
    kept = now["write task-a notes."]
    assert kept.id == first["Write TASK-A notes"].id and kept.done and kept.done_at
    assert kept.in_summary and kept.summary_id == redo.id and kept.position == 1
    assert now["Book TASK-B room"].owner == "Speaker 2" and not now["Book TASK-B room"].done
    gone = now["Call TASK-C"]
    assert gone.done and not gone.in_summary and gone.position == 2


def test_an_open_item_a_new_summary_no_longer_has_is_removed(conn):
    m = meeting(conn)
    summary(conn, m.id, "Do TASK-D - me - Friday", "Do TASK-E - me - Friday")
    summary(conn, m.id, "Do TASK-E - me - Friday")
    assert [i.task for i in items(conn, m.id)] == ["Do TASK-E"]


def test_hand_made_and_edited_items_are_never_changed_by_a_new_summary(conn):
    m = meeting(conn)
    summary(conn, m.id, "Do TASK-F - me - Friday", "Do TASK-G - me - Friday")
    found = by_task(conn, m.id)
    edited = store.update_action_item(
        conn, m.id, found["Do TASK-F"].id, task="Do TASK-F properly", owner=None
    )
    mine = store.add_action_item(conn, m.id, task="My TASK-H", due_text="next week")
    assert edited.edited and not edited.done
    assert (mine.source, mine.in_summary) == ("manual", False)
    assert (mine.due_date, mine.due_approximate) == ("2026-12-11", True)

    summary(conn, m.id, "Do TASK-F - Speaker 3 - Monday")
    now = by_task(conn, m.id)
    assert set(now) == {"Do TASK-F properly", "My TASK-H"}
    assert now["Do TASK-F properly"].owner is None and now["Do TASK-F properly"].in_summary
    assert content(now["My TASK-H"]) == content(mine)

    summary(conn, m.id, "Something else - me - Friday")
    now = by_task(conn, m.id)
    assert not now["Do TASK-F properly"].in_summary and content(now["My TASK-H"]) == content(mine)


def test_the_same_task_twice_is_two_items_matched_in_order(conn):
    m = meeting(conn)
    summary(conn, m.id, "Do TASK-I - me - Friday", "Do TASK-I - Speaker 2 - Monday")
    first, second = items(conn, m.id)
    store.update_action_item(conn, m.id, second.id, done=True)
    summary(conn, m.id, "Do TASK-I - me - Friday")
    (kept,) = [i for i in items(conn, m.id) if i.in_summary]
    assert kept.id == first.id
    assert store.get_action_item(conn, m.id, second.id).done


def ticks_after(conn, before, after, ticked=0):
    """The lines of the new summary with a tick, when one of the first summary's lines was ticked."""
    m = meeting(conn)
    summary(conn, m.id, *before)
    (item,) = [i for i in items(conn, m.id) if i.position == ticked]
    store.update_action_item(conn, m.id, item.id, done=True)
    summary(conn, m.id, *after)
    now = sorted(items(conn, m.id), key=lambda i: i.position)
    assert [i.position for i in now] == list(range(len(now)))
    assert sum(i.done for i in now) == 1, "the task that was ticked is still in the list, once"
    assert len([i for i in now if i.in_summary]) == len(after)
    return [after[i.position] for i in now if i.done and i.in_summary]


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("Send the report - Kari - Friday", "Send report - Kari - Friday"),
        ("Book a room for the workshop - Kari - Friday", "Book the room for a workshop - Kari - Friday"),
        ("Sende den nye planen - Kari - fredag", "Sende en nye planen - Kari - fredag"),
        ("Skicka den nya planen - Kari - fredag", "Skicka en nya planen - Kari - fredag"),
        ("Bestille et rum - Kari - fredag", "Bestille rum - Kari - fredag"),
        ("Bericht an die Kunden schicken - Kari - Freitag", "Bericht an Kunden schicken - Kari - Freitag"),
        # What is not known on one side is no other owner or day.
        ("Send the report - Kari - not stated", "Send report - Kari - Friday"),
        ("Send the report - not stated - Friday", "Send report - Kari - Friday"),
        # The same words: the engine corrected the day, or found the owner.
        ("Send the report - Kari - Friday", "Send the report - Kari - Monday"),
        ("Send the report - Kari - Friday", "Send the report - not stated - Friday"),
    ],
)
def test_a_tick_stays_when_the_new_summary_says_the_same_with_small_differences(conn, before, after):
    others = ("Call the supplier - Ola - Monday", "Water the plants - me - Friday")
    assert ticks_after(conn, (before, *others), (*others, after)) == [after]


@pytest.mark.parametrize(
    ("before", "after"),
    [
        # Someone else's, or for another day.
        (["Fill in the form - Kari - Friday"], ["Fill in the form - Ola - Friday"]),
        (["Fill in the form - Kari - Friday"], ["Fill in a form - Ola - Friday"]),
        (["Send the report - Kari - Friday"], ["Send a report - Kari - Monday"]),
        # Several with the same words, and the ticked one is not there or could be two.
        (["Fill in the form - Kari - Friday", "Fill in the form - Ola - Friday"],
         ["Fill in the form - Ola - Friday"]),
        (["Send the report - Kari - 2026-12-18", "Send the report - Kari - 2027-01-08"],
         ["Send the report - Kari - 2027-01-08"]),
        (["Send the report - Kari - 2026-12-18", "Send the report - Kari - 2027-01-08"],
         ["Send the report - Kari - 2027-01-15"]),
        (["Fill in the form - Kari - Friday"],
         ["Fill in the form - not stated - Monday", "Fill in the form - not stated - Tuesday"]),
        (["Send the report - Kari - Friday", "Send a report - Kari - Friday"],
         ["Send report - Kari - Friday"]),
        (["Send the report - Kari - Friday"],
         ["Send report - Kari - Friday", "Send a report - Kari - Friday"]),
        (["Fill in the form - Kari - Friday", "Fill in the form - Kari - Friday"],
         ["Fill in the form - Kari - Friday"]),
        # Nearly the same words, and another task.
        (["Book room A - Kari - Friday"], ["Book a room - Kari - Friday"]),
        (["Book room A - Kari - Friday"], ["Book room B - Kari - Friday"]),
        (["Send the offer - Kari - Friday"], ["Do not send the offer - Kari - Friday"]),
        (["Move the desk from Oslo to Bergen - Kari - Friday"],
         ["Move the desk from Bergen to Oslo - Kari - Friday"]),
        (["Test version 1 - Kari - Friday"], ["Test version 2 - Kari - Friday"]),
    ],
)  # fmt: skip
def test_a_tick_never_lands_on_another_task(conn, before, after):
    assert ticks_after(conn, before, after) == []


def test_two_people_with_the_same_task_keep_their_own_tick(conn):
    lines = ("Fill in the form - Kari - Friday", "Fill in the form - Ola - Friday")
    assert ticks_after(conn, lines, lines[::-1]) == [lines[0]]
    assert ticks_after(conn, lines, lines[::-1], ticked=1) == [lines[1]]


def test_two_times_the_same_line_are_kept_as_they_were(conn):
    lines = ("Fill in the form - Kari - Friday", "Fill in the form - Kari - Friday")
    m = meeting(conn)
    summary(conn, m.id, *lines)
    store.update_action_item(conn, m.id, items(conn, m.id)[1].id, done=True)
    before = [(i.id, i.done) for i in items(conn, m.id)]
    summary(conn, m.id, *lines)
    assert [(i.id, i.done) for i in items(conn, m.id)] == before


def test_a_task_that_went_and_came_back_has_its_tick_again(conn):
    m = meeting(conn)
    summary(conn, m.id, "Send the report - Kari - Friday")
    (item,) = items(conn, m.id)
    store.update_action_item(conn, m.id, item.id, done=True)
    summary(conn, m.id, "Something else - me - Friday")
    summary(conn, m.id, "Send a report - Kari - Friday")
    (back,) = items(conn, m.id)
    assert (back.id, back.task, back.done, back.in_summary) == (item.id, "Send a report", True, True)
    # And it goes by its new words from now on.
    summary(conn, m.id, "Send report - Kari - Friday")
    assert [(i.id, i.done) for i in items(conn, m.id)] == [(item.id, True)]


def test_the_task_in_the_list_goes_before_one_that_is_gone(conn):
    m = meeting(conn)
    summary(conn, m.id, "Fill in the form - Kari - Friday", "Fill in the form - Kari - Friday")
    store.update_action_item(conn, m.id, items(conn, m.id)[0].id, done=True)
    line = "Fill in the form - Kari - Friday"
    # One of the two is gone, and it can't be said which, so the new one is open.
    summary(conn, m.id, line)
    new = next(i for i in items(conn, m.id) if i.in_summary)
    assert not new.done
    summary(conn, m.id, line)
    assert [i.id for i in items(conn, m.id) if i.in_summary] == [new.id]


def test_an_edited_item_is_found_again_with_other_articles(conn):
    m = meeting(conn)
    summary(conn, m.id, "Send the report - Kari - Friday", "Call the supplier - Ola - Friday")
    report, call = items(conn, m.id)
    store.update_action_item(conn, m.id, report.id, due_text="2027-01-15")
    store.update_action_item(conn, m.id, call.id, task="Call them")
    for line in ("Send a report - Kari - Friday", "Send report - Kari - Friday"):
        summary(conn, m.id, "Call the supplier - Ola - Friday", line)
        now = items(conn, m.id)
        assert [(i.id, i.task, i.due_date) for i in now] == [
            (call.id, "Call them", "2026-12-04"),
            (report.id, "Send the report", "2027-01-15"),
        ]
    # What the person wrote is not what the summary says, so it is not compared with it.
    summary(conn, m.id, "Call supplier - Ola - Friday", "Call them - Ola - Friday")
    assert [i.id in (call.id, report.id) for i in items(conn, m.id) if i.in_summary] == [False, False]


def test_an_item_with_words_of_its_own_still_makes_it_unsure_which_one_is_meant(conn):
    m = meeting(conn)
    summary(conn, m.id, "Send the report - Kari - Friday", "Send a report - Kari - Monday")
    first, second = items(conn, m.id)
    store.update_action_item(conn, m.id, first.id, done=True)
    store.update_action_item(conn, m.id, second.id, task="Send it to the board")
    summary(conn, m.id, "Send report - Kari - not stated")
    assert [(i.task, i.done) for i in items(conn, m.id) if i.in_summary] == [("Send report", False)]


def test_correcting_the_owner_in_the_summary_keeps_the_tick(conn):
    m = meeting(conn)
    summary(conn, m.id, "Send the report - Kari - Friday")
    (item,) = items(conn, m.id)
    store.update_action_item(conn, m.id, item.id, done=True)
    # It is saved while the person types.
    for owner in ("Kar", "O", "Ola"):
        summary(conn, m.id, f"Send the report - {owner} - Friday", engine=store.EDITED_ENGINE)
        assert [(i.id, i.owner, i.done) for i in items(conn, m.id)] == [(item.id, owner, True)]


def test_a_checkbox_written_by_the_engine_never_ticks_or_unticks(conn):
    m = meeting(conn)
    summary(conn, m.id, "[x] Do TASK-AA - me - Friday", "[ ] Do TASK-AB - me - Friday")
    assert [(i.task, i.done) for i in items(conn, m.id)] == [("Do TASK-AA", False), ("Do TASK-AB", False)]
    store.update_action_item(conn, m.id, items(conn, m.id)[1].id, done=True)
    summary(conn, m.id, "[x] Do TASK-AA - me - Friday", "[ ] Do TASK-AB - me - Friday")
    assert [(i.task, i.done) for i in items(conn, m.id)] == [("Do TASK-AA", False), ("Do TASK-AB", True)]


def test_ticking_is_not_an_edit_and_unticking_clears_the_time(conn):
    m = meeting(conn)
    summary(conn, m.id, "Do TASK-J - me - Friday")
    (item,) = items(conn, m.id)
    done = store.update_action_item(conn, m.id, item.id, done=True)
    assert done.done and done.done_at and not done.edited
    undone = store.update_action_item(conn, m.id, item.id, done=False)
    assert not undone.done and undone.done_at is None
    same = store.update_action_item(conn, m.id, item.id, task="Do TASK-J")
    assert not same.edited


def test_a_summary_without_the_section_removes_open_items(conn):
    m = meeting(conn)
    summary(conn, m.id, "Do TASK-K - me - Friday")
    store.add_summary(conn, m.id, engine="e", model="m", template_id=None, body_markdown="## Summary\nNone.")
    assert items(conn, m.id) == []


def test_moving_the_meeting_moves_dates_counted_from_its_day(conn):
    m = meeting(conn)
    summary(conn, m.id, "Do TASK-L - me - Friday", "Do TASK-M - me - 2026-12-24")
    store.update_meeting(conn, m.id, started_at="2026-12-08T12:00:00+00:00")
    found = by_task(conn, m.id)
    assert found["Do TASK-L"].due_date == "2026-12-11"
    assert found["Do TASK-M"].due_date == "2026-12-24"


def test_deleting_a_meeting_deletes_its_items(conn):
    m = meeting(conn)
    summary(conn, m.id, "Do TASK-N - me - Friday")
    store.add_action_item(conn, m.id, task="Mine")
    store.delete_meeting(conn, m.id)
    assert conn.execute("SELECT COUNT(*) FROM action_items").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM action_item_runs").fetchone()[0] == 0


def test_changes_move_the_revision(conn):
    m = meeting(conn)
    summary(conn, m.id, "Do TASK-O - me - Friday")
    (item,) = items(conn, m.id)
    before = store.revision(conn)
    store.update_action_item(conn, m.id, item.id, done=True)
    assert store.revision(conn) > before


def test_a_failed_extraction_keeps_the_summary_and_the_next_start_takes_it(conn, monkeypatch, caplog):
    m = meeting(conn)

    def broken(*args):
        raise ValueError("boom")

    monkeypatch.setattr(store.action_items, "extract", broken)
    summary(conn, m.id, "Do TASK-P - me - Friday")
    assert store.latest_summary(conn, m.id) and items(conn, m.id) == []
    assert "TASK-P" not in caplog.text
    monkeypatch.undo()
    assert store.backfill_action_items(conn) == 1
    assert [i.task for i in items(conn, m.id)] == ["Do TASK-P"]
    assert store.backfill_action_items(conn) == 0


def test_one_summary_that_fails_does_not_stop_the_others(conn, monkeypatch):
    first, second = meeting(conn), meeting(conn)
    monkeypatch.setattr(store, "sync_action_items", lambda *args: None)
    summary(conn, first.id, "Do TASK-AC - me - Friday")
    summary(conn, second.id, "Do TASK-AD - me - Friday")
    monkeypatch.undo()
    real = store.sync_action_items

    def broken_for_first(c, meeting_id, *rest):
        if meeting_id == first.id:
            raise RuntimeError("boom")
        real(c, meeting_id, *rest)

    monkeypatch.setattr(store, "sync_action_items", broken_for_first)
    assert store.backfill_action_items(conn) == 1
    assert [i.task for i in items(conn, second.id)] == ["Do TASK-AD"]


# Migration 10 on a database in use


def test_migration_10_keeps_a_version_9_database_and_the_first_start_takes_the_items(tmp_path, monkeypatch):
    deps = make_deps(tmp_path, monkeypatch)
    path = deps.db_path
    old = database_at(path, monkeypatch, 9)
    old.executescript(
        """
        INSERT INTO meetings (id, title, started_at, space, status, engine)
          VALUES (1, 'Old', '2026-12-03T12:00:00+00:00', 'work', 'done', 'claude'),
                 (2, 'Older', '2026-11-02T12:00:00+00:00', 'personal', 'done', 'claude'),
                 (3, 'No summary', '2026-11-03T12:00:00+00:00', 'work', 'done', 'claude');
        INSERT INTO summaries (id, meeting_id, engine, model, template_id, body_markdown, created_at)
          VALUES (1, 1, 'claude', 'm', NULL, '## Action items
- Old TASK-Q - me - Friday', 't'),
                 (2, 1, 'claude', 'm', NULL, '## Action items
- New TASK-R - me - Friday
- New TASK-S - not stated - not stated', 't'),
                 (3, 2, 'claude', 'm', NULL, '## Summary
Nothing to do.', 't');
        INSERT INTO action_items (id, meeting_id, text, owner, done) VALUES (5, 2, 'Legacy TASK-T', 'me', 1);
        """
    )
    old.close()

    conn = connect(path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 34
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    legacy = store.get_action_item(conn, 2, 5)
    assert (legacy.task, legacy.owner, legacy.done, legacy.source) == ("Legacy TASK-T", "me", True, "manual")
    assert items(conn, 1) == []
    conn.close()

    with client_for(deps) as client:
        listed = wait_for_items(client, 3)
    assert [(i["meeting_id"], i["task"]) for i in listed] == [
        (1, "New TASK-R"), (1, "New TASK-S"), (2, "Legacy TASK-T"),
    ]
    assert listed[0]["meeting_title"] == "Old" and listed[0]["due_date"] == "2026-12-04"

    conn = connect(path)
    assert store.backfill_action_items(conn) == 0
    conn.close()


def wait_for_items(client, count, seconds=10.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        listed = client.get("/action-items").json()
        if len(listed) >= count:
            return listed
        time.sleep(0.02)
    raise AssertionError(f"fewer than {count} action items")


def test_the_start_does_not_wait_for_older_summaries_and_the_lists_fill_in_after(tmp_path, monkeypatch):
    deps = make_deps(tmp_path, monkeypatch)
    conn = deps.connect()
    m = meeting(conn)
    monkeypatch.setattr(store, "sync_action_items", lambda *args: None)
    summary(conn, m.id, "Do TASK-AP - me - Friday")
    monkeypatch.undo()
    conn.close()
    release = threading.Event()
    real = store.backfill_action_items

    def slow(db, stop=None):
        release.wait(10)
        return real(db, stop)

    monkeypatch.setattr(store, "backfill_action_items", slow)
    with client_for(deps) as client:
        before = client.get("/events/state").json()["revision"]
        assert client.get("/action-items").json() == []
        assert client.get(f"/meetings/{m.id}/summary").json()["action_item_lines"] == []
        release.set()
        assert [i["task"] for i in wait_for_items(client, 1)] == ["Do TASK-AP"]
        assert client.get("/events/state").json()["revision"] != before
        assert client.get(f"/meetings/{m.id}/summary").json()["action_item_lines"] == [{"start": 3, "end": 5}]


def test_the_summary_keeps_its_section_while_its_items_are_from_another_version(tmp_path, monkeypatch):
    deps = make_deps(tmp_path, monkeypatch)
    conn = deps.connect()
    m = meeting(conn)
    summary(conn, m.id, "Do TASK-AS - me - Friday")
    monkeypatch.setattr(store.action_items, "extract", lambda *args: 1 / 0)
    redo = summary(conn, m.id, "Do TASK-AT - me - Friday")
    monkeypatch.undo()
    conn.close()
    monkeypatch.setattr(store, "backfill_action_items", lambda *args: 0)
    with client_for(deps) as client:
        assert client.get(f"/meetings/{m.id}/summary").json()["action_item_lines"] == []
        assert client.get(f"/meetings/{m.id}").json()["summary"]["action_item_lines"] == []
        # The items are still the first version's.
        first = client.get(f"/meetings/{m.id}/summaries").json()[-1]["id"]
        assert first != redo.id
        lines = client.get(f"/meetings/{m.id}/summaries/{first}").json()["action_item_lines"]
        assert lines == [{"start": 3, "end": 5}]


def test_a_backfill_never_takes_an_older_summary_over_a_newer_one(conn, monkeypatch):
    m = meeting(conn)
    monkeypatch.setattr(store, "sync_action_items", lambda *args: None)
    old = summary(conn, m.id, "Do TASK-AQ - me - Friday")
    monkeypatch.undo()
    summary(conn, m.id, "Do TASK-AR - me - Friday")
    assert store.sync_action_items(conn, m.id, old.id, old.body_markdown, True) is False
    assert [i.task for i in items(conn, m.id)] == ["Do TASK-AR"]
    assert store.backfill_action_items(conn) == 0


# Routes


def notes_meeting(client, title="Planning", space="work", started_at="2026-12-03T12:00:00Z"):
    body = {"title": title, "space": space, "started_at": started_at}
    return client.post("/meetings", json=body).json()["id"]


def test_add_edit_tick_and_delete_by_hand(deps, caplog):
    caplog.set_level(logging.DEBUG)
    with client_for(deps) as client:
        meeting_id = notes_meeting(client)
        response = client.post(
            f"/meetings/{meeting_id}/action-items",
            json={"task": "  Order TASK-U  ", "owner": " ", "due_text": "Friday"},
        )
        assert response.status_code == 201
        item = response.json()
        assert (item["task"], item["owner"], item["due_text"]) == ("Order TASK-U", None, "Friday")
        assert (item["due_date"], item["due_approximate"], item["source"]) == ("2026-12-04", True, "manual")
        assert item["meeting_title"] == "Planning" and item["meeting_space"] == "work"
        path = f"/meetings/{meeting_id}/action-items/{item['id']}"

        ticked = client.patch(path, json={"done": True}).json()
        assert ticked["done"] and ticked["done_at"] and not ticked["edited"]
        changed = client.patch(path, json={"owner": "Speaker 2", "due_text": "2026-12-24"}).json()
        assert changed["done"] and changed["owner"] == "Speaker 2" and changed["due_date"] == "2026-12-24"
        assert not changed["due_approximate"] and changed["edited"]
        cleared = client.patch(path, json={"owner": None, "due_text": ""}).json()
        assert cleared["owner"] is None and cleared["due_text"] is None and cleared["due_date"] is None

        assert client.post(f"/meetings/{meeting_id}/action-items", json={"task": " "}).status_code == 422
        assert client.patch(path, json={"task": ""}).status_code == 422
        assert client.patch(path, json={"meeting_id": 2}).status_code == 422
        assert client.post("/meetings/999/action-items", json={"task": "x"}).status_code == 404
        tick = {"done": True}
        assert client.patch(f"/meetings/{meeting_id}/action-items/999", json=tick).status_code == 404
        other = notes_meeting(client, title="Other")
        assert client.patch(f"/meetings/{other}/action-items/{item['id']}", json=tick).status_code == 404

        assert client.delete(path).status_code == 204
        assert client.delete(path).status_code == 404
        assert client.get("/action-items").json() == []
    assert "TASK-U" not in caplog.text and "Planning" not in caplog.text


def test_the_list_filters(deps):
    with client_for(deps) as client:
        work = notes_meeting(client, title="Work", started_at="2026-12-01T12:00:00Z")
        home = notes_meeting(client, title="Home", space="personal", started_at="2026-12-02T12:00:00Z")
        add = lambda m, **body: client.post(f"/meetings/{m}/action-items", json=body).json()  # noqa: E731
        a = add(work, task="A", owner="Me", due_text="2026-12-05")
        b = add(work, task="B", owner="Speaker 2", due_text="2026-12-20")
        c = add(work, task="C")
        d = add(home, task="D", owner="me", due_text="2026-12-01")
        client.patch(f"/meetings/{home}/action-items/{d['id']}", json={"done": True})

        def ids(**query):
            response = client.get("/action-items", params=query)
            assert response.status_code == 200
            return [i["task"] for i in response.json()]

        assert ids() == ["A", "B", "C", "D"]
        assert ids(space="work") == ["A", "B", "C"]
        assert ids(state="open") == ["A", "B", "C"]
        assert ids(state="done") == ["D"]
        assert ids(owner="ME") == ["A", "D"]
        assert ids(due_from="2026-12-05") == ["A", "B"]
        assert ids(due_to="2026-12-05") == ["D"]
        assert ids(due_from="2026-12-02", due_to="2026-12-21", space="work") == ["A", "B"]
        assert ids(meeting_id=home) == ["D"]
        assert client.get("/action-items", params={"state": "nope"}).status_code == 422
        assert client.get("/action-items", params={"due_from": "friday"}).status_code == 422
        assert a["meeting_started_at"].startswith("2026-12-01") and b["position"] == 1 and c["position"] == 2


def test_a_processed_meeting_gets_the_items_of_its_summary_and_the_lines_to_leave_out(tmp_path, monkeypatch):
    reply = "## Summary\nShort.\n\n## Action items\n- Send TASK-V - me - 2026-12-24\n\n## Topics\nText.\n"
    deps = make_deps(tmp_path, monkeypatch, engine=FakeEngine(reply=reply))
    meeting_id = add_meeting(deps)
    with client_for(deps) as client:
        (item,) = client.get("/action-items", params={"meeting_id": meeting_id}).json()
        detail = client.get(f"/meetings/{meeting_id}").json()
        latest = client.get(f"/meetings/{meeting_id}/summary").json()
    assert (item["task"], item["source"], item["in_summary"]) == ("Send TASK-V", "summary", True)
    assert item["summary_id"] == detail["summary"]["id"]
    assert detail["summary"]["action_item_lines"] == [{"start": 3, "end": 6}] == latest["action_item_lines"]


def test_a_summary_with_text_beside_the_items_is_shown_whole(tmp_path, monkeypatch):
    reply = "## Action items\nAgreed in the room:\n- Send TASK-W - me - Friday\n"
    deps = make_deps(tmp_path, monkeypatch, engine=FakeEngine(reply=reply))
    meeting_id = add_meeting(deps)
    with client_for(deps) as client:
        detail = client.get(f"/meetings/{meeting_id}").json()
    assert detail["summary"]["action_item_lines"] == []


def test_lines_are_only_left_out_when_the_interface_counts_them_the_same_way():
    summary = "## Action items\n- Do TASK-X - me - Friday\n"
    assert whole_sections(summary) == [(0, 2)]
    assert whole_sections(summary.replace("\n", "\r\n")) == [(0, 2)]
    assert whole_sections("Intro\u2028text\n" + summary) == []


def test_a_table_without_a_task_column_is_not_items_and_keeps_the_section_shown():
    summary = """## Action items
- Try TASK-Y at 1024 pixels - me - not stated

| Part | Status |
| --- | --- |
| Sidebar | Agreed |
"""
    found = extract(summary, DAY)
    assert [i.task for i in found.items] == ["Try TASK-Y at 1024 pixels"]
    assert found.whole_sections == []


def test_an_unsure_owner_is_no_owner():
    assert split_line("Send the list - Kari (unclear) - Friday") == ("Send the list", None, "Friday")
    assert split_line("Send the list - probably Kari - Friday") == ("Send the list", None, "Friday")
    line = "Send the list - ikke oppgitt (Kari ble nevnt) - Friday"
    assert split_line(line) == ("Send the list", None, "Friday")


def test_an_owner_is_a_name_alone():
    assert split_line("Send the list - Kari took the lead - Friday")[1] is None
    assert split_line("Send the list - Kari, with Ola - Friday")[1] is None
    assert split_line("Send the list - the chair - Friday")[1] is None
    assert split_line("Send the list - Kari Nordmann - Friday")[1] == "Kari Nordmann"
    assert split_line("Send the list - Speaker 2 - Friday")[1] == "Speaker 2"
    assert split_line("Send the list - me - Friday")[1] == "me"
    assert split_line("Send the list - J.R. Hansen - Friday")[1] == "J.R. Hansen"

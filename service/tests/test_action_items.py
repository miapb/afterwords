import logging
import threading
import time
from datetime import date

import pytest

from fakes import FakeEngine, make_deps
from meetingnotes import store
from meetingnotes.core.action_items import (
    Due,
    Extraction,
    OnPage,
    each_person,
    extract,
    is_none_line,
    match_key,
    name_starts,
    parse_due,
    people_in,
)
from meetingnotes.core.code_match import extract_topics
from meetingnotes.db.connection import connect, known_version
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


def left_out(read: Extraction) -> list[tuple[int, int]]:
    """The sections that the summary leaves out while the list has the items as they were read."""
    return read.listed({i.line: [OnPage(i.task, i.owner, i.due_text, i.due)] for i in read.items})


def split_line(line: str, people: frozenset[str] = frozenset()) -> tuple[str, str | None, str | None]:
    (item,) = extract(f"## Action items\n- {line}", DAY, people).items
    return item.task, item.owner, item.due_text


def test_items_come_from_the_action_items_section_only_split_as_the_template_asks():
    assert tasks(ENGLISH) == [
        ("Write the TASK-A release notes", "me", "Friday"),
        ("Book the TASK-B demo room", "Speaker 2", "2026-12-10"),
        ("Check the TASK-C licences", None, None),
        ("Fix the TASK-D build - pipeline", "me", "Friday"),
    ]


def test_the_whole_section_is_known_so_the_summary_can_leave_it_out():
    lines = ENGLISH.splitlines()
    ((start, end),) = left_out(extract(ENGLISH, DAY))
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
        assert found.items == [] and left_out(found) == [(0, 3)], line


def test_an_empty_section_or_a_row_without_a_task_keeps_the_section_shown():
    for summary in (
        "## Action items\n### Speaker 1\n- Do TASK-Z - me - Friday\n",
        "## Action items\n| Task | Owner |\n|---|---|\n| | me |\n",
    ):
        assert left_out(extract(summary, DAY)) == [], summary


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
    assert [(i.owner, i.task, i.due.date) for i in found.items] == [
        ("Speaker 1", "Do TASK-AE", date(2026, 12, 4)),
        ("Speaker 1", "Do TASK-AF", None),
        ("Speaker 2", "Do TASK-AG", None),
    ]
    # The open questions after it are not items, and the items can stand in for the section.
    assert left_out(found) == [(0, summary.splitlines().index("") + 1)]


@pytest.mark.parametrize(
    "label",
    ["### Other", "### Annet", "**General**", "### Next week", "### Før lansering", "### 2026-12-10",
     "### The things that we still need to look at", "### Fredag"],
)
def test_a_group_label_that_is_not_a_name_is_no_owner_and_never_a_task(label):
    summary = f"## Action items\n{label}\n- Do TASK-AH\n- Do TASK-AI - me - Friday\n"
    found = extract(summary, DAY)
    assert [(i.task, i.owner) for i in found.items] == [("Do TASK-AH", None), ("Do TASK-AI", "me")]
    assert left_out(found) == []


def test_a_label_over_items_with_owners_of_their_own_is_a_topic_not_an_owner():
    summary = "## Neste steg\n### Frontend\n- Do TASK-AJ - Speaker 1 - fredag\n- Do TASK-AK\n"
    found = extract(summary, DAY)
    assert [(i.task, i.owner) for i in found.items] == [("Do TASK-AJ", "Speaker 1"), ("Do TASK-AK", None)]
    assert left_out(found) == []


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
    assert found.items == [] and left_out(found) == []


def test_text_that_is_not_an_item_keeps_the_section_shown():
    summary = "## Action items\nThese were agreed:\n- Do TASK-I - me - Friday\n  - with care\n"
    found = extract(summary, DAY)
    assert [i.task for i in found.items] == ["Do TASK-I"]
    assert left_out(found) == []


def test_plain_lines_in_the_template_shape_are_items():
    assert tasks("Action items:\nDo TASK-J - me - Friday\n") == [("Do TASK-J", "me", "Friday")]


def test_a_code_fence_is_never_read_as_items():
    summary = "## Action items\n```\n- Do TASK-K - me - Friday\n```\n"
    found = extract(summary, DAY)
    assert found.items == [] and left_out(found) == []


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
    assert left_out(extract(summary, DAY)) == [(0, 3), (3, 5)]


@pytest.mark.parametrize(
    "line, expected",
    [
        ("Do it - me - Friday", ("Do it", "me", "Friday")),
        ("Do it – Owner: me – Deadline: Friday.", ("Do it", "me", "Friday")),
        ("Do it (Owner: me, Deadline: Friday)", ("Do it", "me", "Friday")),
        ("Do it | me | Friday", ("Do it", "me", "Friday")),
        ("Do it - me", ("Do it", "me", None)),
        ("Do it - Friday", ("Do it", None, "Friday")),
        ("Do it - deadline: week 2", ("Do it", None, "week 2")),
        ("Find the cause of the TASK-D fault - unknown",
         ("Find the cause of the TASK-D fault - unknown", None, None)),
        ("Raise it to version - 1.2", ("Raise it to version - 1.2", None, None)),
        ("Plan the trial - two weeks", ("Plan the trial - two weeks", None, None)),
        ("Do it - Tor", ("Do it - Tor", None, None)),
        ("Do it - Tor (unclear)", ("Do it - Tor (unclear)", None, None)),
        ("Do it - Berlin", ("Do it - Berlin", None, None)),
        ("Do it (me - 2026-12-10)", ("Do it", "me", "2026-12-10")),
        ("Do it (owner: Kari, Friday).", ("Do it", "Kari", "Friday")),
        ("Do it (Kari, Friday)", ("Do it (Kari, Friday)", None, None)),
        ("Do it (Friday, 11 December)", ("Do it (Friday, 11 December)", None, None)),
        ("Do it (Monday - Friday)", ("Do it (Monday - Friday)", None, None)),
        ("Do it (Oslo, 14 January)", ("Do it (Oslo, 14 January)", None, None)),
        ("Do it - Kari - next week (Friday, 11 December)",
         ("Do it", "Kari", "next week (Friday, 11 December)")),
        ("Do it (not stated - Friday)", ("Do it", None, "Friday")),
        ("Do it (Berlin, Oslo)", ("Do it (Berlin, Oslo)", None, None)),
        ("Do it (both - soon)", ("Do it (both - soon)", None, None)),
        ("Do it - staging only - Kari - Friday", ("Do it - staging only", "Kari", "Friday")),
        ("Do it – staging — only - not stated - Friday", ("Do it – staging — only", None, "Friday")),
        ("Do it - then this - and that - soon", ("Do it - then this - and that - soon", None, None)),
        ("Do it - mobile - Safari - only on version 17",
         ("Do it - mobile - Safari - only on version 17", None, None)),
        ("Do it - mobile - owner: Kari - after the trial", ("Do it - mobile", "Kari", "after the trial")),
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
        ("uke 2", date(2027, 1, 15), True),
        ("i uke 2", date(2027, 1, 15), True),
        ("uke 53", date(2027, 1, 1), True),
        ("week 50", date(2026, 12, 11), True),
        ("KW 51", date(2026, 12, 18), True),
        ("v. 2", date(2027, 1, 15), True),
        ("slutten av januar", date(2027, 1, 31), True),
        ("end of January", date(2027, 1, 31), True),
        ("innen utgangen av februar", date(2027, 2, 28), True),
        ("Ende Dezember", date(2026, 12, 31), True),
        ("i slutet av januari", date(2027, 1, 31), True),
        ("i slutningen af januar", date(2027, 1, 31), True),
        ("mandag morgen", date(2026, 12, 7), True),
        ("fredag kl 12", date(2026, 12, 4), True),
        ("Friday at 12", date(2026, 12, 4), True),
        ("Monday, before lunch", date(2026, 12, 7), True),
        # Not all that was said, so the words are shown.
        ("5 December 3 pm", date(2026, 12, 5), True),
        ("Freitag um 14 Uhr", date(2026, 12, 4), True),
        ("i morgen tidlig", date(2026, 12, 4), True),
        ("tonight", date(2026, 12, 3), False),
        ("i kveld", date(2026, 12, 3), False),
        ("i løpet av dagen", date(2026, 12, 3), False),
        ("i løpet av uka", date(2026, 12, 4), True),
        # The week after, as it is said.
        ("til uka", date(2026, 12, 11), True),
        ("till veckan", date(2026, 12, 11), True),
        ("til ugen", date(2026, 12, 11), True),
        ("during the week", date(2026, 12, 4), True),
        ("im Laufe der Woche", date(2026, 12, 4), True),
        ("i løpet av neste uke", date(2026, 12, 11), True),
        ("før jul", date(2026, 12, 23), True),
        ("before Christmas", date(2026, 12, 23), True),
        ("bis Weihnachten", date(2026, 12, 23), True),
    ],
)
def test_due_dates_that_are_clear(text, day, approximate):
    due = parse_due(text, DAY)
    assert (due.date, due.approximate) == (day, approximate)


@pytest.mark.parametrize(
    "text",
    [
        "soon", "ASAP", "3/4", "5/12", "31 February", "next month", "neste måned", "uke 60", "morning",
        "kl 12", "after lunch", "Friday 12", "Q1", "på dagen", "Friday if possible", "1.520",
        "10.122026", "next Friday", "Next Friday (tentative)", "neste fredag", "", None,
    ],
)
def test_due_text_without_a_clear_day_gets_no_date(text):
    assert parse_due(text, DAY) == Due(None)


def test_weekdays_count_from_the_meetings_own_day():
    monday = date(2026, 11, 30)
    assert parse_due("Friday", monday).date == date(2026, 12, 4)
    assert parse_due("Monday", monday).date == date(2026, 12, 7)


def test_next_weekday_that_could_be_this_week_or_the_next_gets_no_date():
    monday = date(2026, 11, 30)
    assert parse_due("Friday", monday) == Due(date(2026, 12, 4), approximate=True)
    for text in ("next Friday", "Next friday", "neste fredag", "neste søndag"):
        assert parse_due(text, monday).date is None, text
    item = extract("## Action items\n- Do TASK-AN - me - next Friday\n", monday).items[0]
    assert (item.due_text, item.due.date) == ("next Friday", None)


@pytest.mark.parametrize("said, text, found", [
    # The coming one is in the week after too.
    (date(2026, 12, 3), "next Wednesday", date(2026, 12, 9)),
    (date(2026, 12, 3), "neste torsdag", date(2026, 12, 10)),
    (date(2026, 12, 3), "Next Monday (tentative)", date(2026, 12, 7)),
    (date(2026, 12, 4), "next Friday", date(2026, 12, 11)),
    (date(2026, 12, 6), "nächsten Montag", date(2026, 12, 7)),
    (date(2026, 12, 31), "nästa måndag", date(2027, 1, 4)),
])
def test_next_weekday_in_the_week_after_is_that_day(said, text, found):
    assert parse_due(text, said) == Due(found, approximate=True)


MORE_WORDS = {
    date(2026, 12, 7): """mandag neste uke | Monday, next week | next week on Monday |
        måndag nästa vecka""",
    date(2026, 12, 8): """next week, Monday or Tuesday | neste uke, mandag eller tirsdag |
        Tuesday or Monday next week | nächste Woche Dienstag |
        mandag eller tirsdag i næste uge""",
    date(2026, 12, 17): """the afternoon of 2026-12-17 | in the morning of 17 December |
        kvelden 17. desember | på eftermiddagen den 17 december |
        am Nachmittag des 17. Dezember | on the evening of December 17th""",
    date(2026, 12, 31): """før månedsskiftet | innan månadsskiftet | before the month is over |
        før måneden er omme | bis zum Monatswechsel |
        bevor der Monat zu Ende ist""",
    date(2027, 1, 31): "last week of January | siste uka i januar | before January is over",
    date(2027, 2, 28): """før februar er ute | before February is over | innan februari är slut |
        før februar er omme | bevor der Februar vorbei ist""",
    date(2027, 3, 31): """last week of March | the last week in March | i siste uke av mars |
        siste veka i mars | sista veckan i mars | den sidste uge i marts |
        in der letzten Woche des März""",
    date(2027, 4, 17): """two weeks before 1 May | to uker før 1. mai |
        två veckor före den 1 maj | 2 uger inden den 1. maj |
        zwei Wochen vor dem 1. Mai | 14 days before 1 May""",
    date(2027, 5, 15): """first half of May | in the first half of May | første halvdel av mai |
        första hälften av maj | i første halvdel af maj |
        in der ersten Hälfte des Mai""",
}


@pytest.mark.parametrize(
    "text, found", [(text.strip(), day) for day, texts in MORE_WORDS.items() for text in texts.split("|")]
)
def test_due_dates_in_more_words(text, found):
    assert parse_due(text, DAY) == Due(found, approximate=True)
    # The person sees the words, not a day that nobody said.
    (item,) = extract(f"## Action items\n- Do TASK-AN - me - {text}", DAY).items
    assert (item.task, item.owner, item.due_text, item.due.date) == ("Do TASK-AN", "me", text, found)


@pytest.mark.parametrize("text", [
    "after February is over", "etter månedsskiftet", "kvelden før 17. desember",
    "the evening before 17 December", "two weeks after 1 May", "two weeks before the race",
    "Monday or Tuesday", "last week", "in March",
    # Before the meeting.
    "a week before 5 December",
])
def test_due_dates_in_more_words_that_say_no_day_get_none(text):
    assert parse_due(text, DAY) == Due(None)


def test_more_words_for_a_day_do_not_change_what_a_line_is_taken_for():
    # As before: the last part may be more about the task.
    for text in ("next Wednesday", "last week of March", "two weeks before 1 May"):
        for version in (3, 4):
            (item,) = extract(f"## Action items\n- Kari sends TASK-AZ - {text}", DAY, version=version).items
            assert item.due_text is None, (text, version)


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


def summary(conn, meeting_id, *lines, heading="## Action items"):
    body = "## Summary\nText.\n\n" + heading + "\n" + "\n".join(f"- {line}" for line in lines) + "\n"
    return store.add_summary(conn, meeting_id, engine="e", model="m", template_id=None, body_markdown=body)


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
    assert conn.execute("PRAGMA user_version").fetchone()[0] == known_version()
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
    assert left_out(extract(summary, DAY)) == [(0, 2)]
    assert left_out(extract(summary.replace("\n", "\r\n"), DAY)) == [(0, 2)]
    assert left_out(extract("Intro\u2028text\n" + summary, DAY)) == []


def test_a_table_without_a_task_column_is_not_items_and_keeps_the_section_shown():
    summary = """## Action items
- Try TASK-Y at 1024 pixels - me - not stated

| Part | Status |
| --- | --- |
| Sidebar | Agreed |
"""
    found = extract(summary, DAY)
    assert [i.task for i in found.items] == ["Try TASK-Y at 1024 pixels"]
    assert left_out(found) == []


def test_an_unsure_owner_is_no_owner():
    assert split_line("Send the list - Kari (unclear) - Friday") == ("Send the list", None, "Friday")
    assert split_line("Send the list - probably Kari - Friday") == ("Send the list", None, "Friday")
    line = "Send the list - ikke oppgitt (Kari ble nevnt) - Friday"
    assert split_line(line) == ("Send the list", None, "Friday")


def test_an_owner_is_a_name_alone():
    assert split_line("Send the list - Kari took the lead - Friday")[1] is None
    assert split_line("Send the list - Kari, with Ola - Friday")[1] is None
    for nobody in ("the chair", "by group", "målgruppen", "Zielgruppe", "Friday", "av Kari", "den Kunden"):
        assert split_line(f"Send the list - {nobody} - Friday")[1] is None, nobody
    assert split_line("Send the list - Kari Nordmann - Friday")[1] == "Kari Nordmann"
    assert split_line("Send the list - Speaker 2 - Friday")[1] == "Speaker 2"
    assert split_line("Send the list - me - Friday")[1] == "me"
    assert split_line("Send the list - J.R. Hansen - Friday")[1] == "J.R. Hansen"
    assert split_line("Send the list - Sean O'Brien - Friday")[1] == "Sean O'Brien"
    assert split_line("Send the list - Tor - Friday")[1] == "Tor"
    assert split_line("Send the list - Dr. van der Berg - Friday")[1] == "Dr. van der Berg"


@pytest.mark.parametrize(
    "owner, each",
    [
        ("Ola og Kari", ["Ola", "Kari"]),
        ("Ola/Kari", ["Ola", "Kari"]),
        ("Ola and Kari", ["Ola", "Kari"]),
        ("me, Speaker 2 & Kari Nordmann", ["me", "Speaker 2", "Kari Nordmann"]),
        ("Jonas und Lena", ["Jonas", "Lena"]),
        ("designteamet", ["designteamet"]),
        ("the design team", ["the design team"]),
        ("Kari og salgsavdelingen", ["Kari", "salgsavdelingen"]),
        ("alle", ["alle"]),
    ],
)
def test_shared_owners_and_teams_are_kept(owner, each):
    summary = f"## Action items\n- Send the budget - {owner} - fredag\n"
    found = extract(summary, DAY)
    (item,) = found.items
    assert (item.task, item.owner, item.due.date) == ("Send the budget", owner, date(2026, 12, 4))
    assert people_in(owner) == each
    assert left_out(found) == [(0, 2)]


@pytest.mark.parametrize(
    "owner",
    ["Ola or Kari", "Ola eller Kari", "Ola/Kari?", "Ola og kanskje Kari", "Kari took the lead", "the chair"],
)
def test_the_summary_is_shown_when_an_owner_could_not_be_kept(owner):
    row = f"| Task | Owner |\n|---|---|\n| Send the budget | {owner} |"
    for line in (f"- Send the budget - {owner} - fredag", row):
        found = extract(f"## Action items\n{line}\n", DAY)
        assert [(i.task, i.owner) for i in found.items] == [("Send the budget", None)]
        assert left_out(found) == []


def test_the_summary_is_shown_when_a_line_is_longer_than_an_item():
    long = "Do TASK-AW " + "very " * 100 + "well"
    for line in (long, f"{long} - Kari - Friday"):
        found = extract(f"## Action items\n- {line}\n", DAY)
        assert len(found.items) == 1 and left_out(found) == []


def test_the_summary_is_shown_when_a_table_says_more_than_the_items():
    row = "| Task | Owner | {} |\n|---|---|---|\n| Send the budget | Kari | {} |\n"
    assert left_out(extract("## Action items\n" + row.format("Status", "Waits for Berg"), DAY)) == []
    assert left_out(extract("## Action items\n" + row.format("Deadline", "not stated"), DAY)) == [(0, 4)]
    # The number of the row is not missed, but other numbers are.
    assert left_out(extract("## Action items\n" + row.format("Status", "4"), DAY)) == []
    row = "| # | Task | Owner |\n|---|---|---|\n| {} | Send the budget | Kari |\n"
    assert left_out(extract("## Action items\n" + row.format("1."), DAY)) == [(0, 4)]
    assert left_out(extract("## Action items\n" + row.format("12.01"), DAY)) == []
    # Under the wrong heads the task is not where it is looked for. "None" alone says that there are none.
    head = "## Action items\n| # | Task | Owner |\n|---|---|---|\n"
    assert left_out(extract(head + "| Send the budget | not stated | Friday |", DAY)) == []
    assert left_out(extract(head + "| - | None | - |", DAY)) == [(0, 4)]
    # Nothing of a table without heads is an item, and of two heads for the same only the last is.
    summary = "## Action items\n- Call Berg - Kari - Friday\n|---|---|\n| Send the budget | Kari |"
    assert left_out(extract(summary, DAY)) == []
    row = "## Action items\n| Action | Task |\n|---|---|\n| {} | Send the budget |"
    for cell, whole in (("Call Berg", []), ("-", [(0, 4)])):
        found = extract(row.format(cell), DAY)
        assert [i.task for i in found.items] == ["Send the budget"] and left_out(found) == whole


@pytest.mark.parametrize("section, is_left_out", [
    ("## Action items\n- Send it - Kari - Friday\n- Pay it - Ola - 15 January", True),
    # The heading says more than its name.
    ("## 3. Action items (task - owner - deadline)\n- Send it - Kari", True),
    ("## Oppgaver (frist fredag)\n- Send it - Kari - not stated", False),
    ("## Action items (all due 18 December)\n- Send it - Kari - not stated", False),
    # A label is on every item under it, or it is shown.
    ("## Action items\n### 1. Kari\n- Send it\n### 2. Not stated\n- Pay it", True),
    ("## Action items\n### Owner: Kari\n1. Send it\n2. Pay it\n### Ola\n3. Call Berg", True),
    ("## Action items\n### Kari\n### Ola\n- Send it", False),
    ("## Action items\n### Kari (3)\n- Send it", False),
    ("## Action items\n### Budget 2027\n- Send it - Kari - Friday", False),
    # That the task has the same word does not say whose it is.
    ("## Action items\n### Everyone\n- Make sure everyone has read it - not stated - Friday", False),
    ("## Action items\n### Kari\n- Go through Kari's numbers - Ola - Friday", False),
    ("## Aufgaben\n### 15. Januar\n- Angebot schicken", False),
    # A number that is the place in a list says nothing, and any other does.
    ("## Action items\n1. Send it - Kari\n2. Pay it - Ola\n1. Call Berg - Kari", True),
    ("## Action items\n2. Send it - Kari - Friday", False),
    ("## Oppgaver\n10. januar - Kari sender tilbudet", False),
    ("## Oppgaver\n1. utkast til planen - Kari - fredag", False),
    ("## Aufgaben\n1. Quartal planen - Kari - Freitag", False),
    ("## Aufgaben\n1. Januar planen - Kari - Freitag", False),
    # Tables: the number of the row, other columns, and heads that the app does not know.
    ("## Aufgaben\n| Nr. | Aufgabe | Wer |\n|---|---|---|\n| 1 | Angebot schicken | Kari |", True),
    ("## Action items\n| # | Task |\n|---|---|\n| #1 | Send it |\n| #2 | Pay it |", True),
    ("## Action items\n| # | Task |\n|---|---|\n| #412 | Send it |", False),
    ("## Aufgaben\n| KW | Aufgabe | Wer |\n|---|---|---|\n| 51 | Angebot schicken | Kari |", False),
    ("## Action items\n|  | Task | Owner |\n|---|---|---|\n| Urgent | Send it | Kari |", False),
    ("## Action items\n| Task | Owner | Week 2 |\n|---|---|---|\n| Send it | Kari | - |", False),
    ("## Action items\n| Task | Owner |\n|---|---|\n| No tasks | - |", True),
    ("## Action items\n| Task | Owner |\n|---|---|\n| Send it | " + "Kari Berg, " * 10 + "Ola Lie |", False),
    # What the page does not show of an owner or a line.
    ("## Action items\n- Send it - Kari (unclear) - Friday", False),
    ("## Action items\n- [ ] Send it - Kari - Friday", True),
    ("## Action items\n- [x] Send it - Kari - Friday", False),
    ("## Action items\n- [Send it](https://example.com/7) - Kari - Friday", False),
    ("## Action items\n- Send it - Kari - Friday\n  - Ask Berg first", False),
    ("## Action items\n- Send " + "very " * 100 + "long texts - Kari - Friday", False),
    # Dates that are shown as the day alone.
    ("## Action items\n- Send it - Kari - by Friday 18 December", True),
    ("## Action items\n- Send it - Kari - Monday 18 December", False),
    ("## Action items\n- Send it - Kari - before 18 December", False),
    ("## Action items\n- Send it - Kari - 18 December (draft by 10 December)", False),
    ("## Action items\n- Send it - Kari - 2027-01-08 (unclear)", False),
    ("## Action items\n- Send it - Kari - ~~18 December~~", False),
    ("## Action items\n- Send it - Kari - tomorrow", True),
    ("## Action items\n- Send it - Kari - tonight", False),
    # These are shown in their own words.
    ("## Action items\n- Send it - Kari - Friday (tentative)", True),
    ("## Action items\n- Send it - Kari - 18 December at 12", True),
])
def test_a_section_is_left_out_only_when_the_page_says_all_that_it_does(section, is_left_out):
    read = extract(section, DAY, frozenset({"Kari", "Ola"}))
    assert read.items or "No tasks" in section
    assert left_out(read) == ([(0, len(section.splitlines()))] if is_left_out else [])


@pytest.mark.parametrize(
    "line, expected",
    [
        ("Lars - Contact the supplier before Christmas - not stated",
         ("Contact the supplier before Christmas", "Lars", None)),
        ("Lars Berg - Testing - Friday", ("Testing", "Lars Berg", "Friday")),
        ("me - Testing - Friday", ("Testing", "me", "Friday")),
        ("Lars - Send the list - only to Berg - Friday", ("Send the list - only to Berg", "Lars", "Friday")),
        ("Lars - Send the list", ("Send the list", "Lars", None)),
        ("Send the list - Lars", ("Send the list", "Lars", None)),
        ("Lars skal sende listen på fredag.", ("Lars skal sende listen på fredag.", "Lars", None)),
        ("Lars og Kari sender listen", ("Lars og Kari sender listen", "Lars og Kari", None)),
        ("**Lars:** send the list", ("send the list", "Lars", None)),
        ("I will send the list", ("I will send the list", "I", None)),
        ("Speaker 2 to send the list", ("Speaker 2 to send the list", "Speaker 2", None)),
        ("Send the list (Kari - Friday)", ("Send the list", "Kari", "Friday")),
        ("Send the list (Kari, Friday)", ("Send the list", "Kari", "Friday")),
        ("Lars - Send the list - when it is ready", ("Send the list - when it is ready", "Lars", None)),
        ("Lars - Send the list - neste måned", ("Send the list", "Lars", "neste måned")),
        ("Lars - Send the list - Kari", ("Send the list - Kari", "Lars", None)),
        ("Lars: send the list - Friday", ("send the list", "Lars", "Friday")),
        ("Lars sends the list - Friday", ("Lars sends the list", "Lars", "Friday")),
        ("Lars: send the list - not stated - Friday", ("send the list", "Lars", "Friday")),
        ("Lars sends the list - Kari - Friday", ("Lars sends the list", "Kari", "Friday")),
        ("I will send the list - Friday", ("I will send the list", "I", "Friday")),
        ("Send the list - mobile - Kari - when it is ready",
         ("Send the list - mobile", "Kari", "when it is ready")),
        ("Lars - Friday", ("Lars - Friday", None, None)),
        ("Mark skal sende listen", ("Mark skal sende listen", "Mark", None)),
        # Not sure, a word that is a name too, and "I" for "you" in Danish.
        ("Kari or Lars sends the list", ("Kari or Lars sends the list", None, None)),
        ("Kari eller Lars sender listen", ("Kari eller Lars sender listen", None, None)),
        ("Kari probably books the room", ("Kari probably books the room", None, None)),
        ("Kari skal ikke sende listen", ("Kari skal ikke sende listen", None, None)),
        ("Mark the old tickets as done", ("Mark the old tickets as done", None, None)),
        ("I skal sende listen", ("I skal sende listen", None, None)),
        # "In" in Norwegian.
        ("I to uker skal Kari sjekke det", ("I to uker skal Kari sjekke det", None, None)),
        ("i test må innloggingen sjekkes", ("i test må innloggingen sjekkes", None, None)),
        ("Kari can't come, so move it", ("Kari can't come, so move it", None, None)),
        ("Others can join later", ("Others can join later", None, None)),
        # Not someone the app knows, not what Lars does, and not the person who recorded.
        ("Budget - Send the list - Friday", ("Budget - Send the list", None, "Friday")),
        ("Jonas - Send the list - soon", ("Jonas - Send the list - soon", None, None)),
        ("Jonas - probably Kari - Friday", ("Jonas", None, "Friday")),
        ("Jonas skal sende listen", ("Jonas skal sende listen", None, None)),
        ("Lars sitt kontor må ryddes", ("Lars sitt kontor må ryddes", None, None)),
        ("Larsen skal sende listen", ("Larsen skal sende listen", None, None)),
        ("I morgen sendes listen", ("I morgen sendes listen", None, None)),
        ("Me and my list", ("Me and my list", None, None)),
    ],
)
def test_a_line_that_starts_with_someone_the_app_knows_is_theirs(line, expected):
    assert split_line(line, name_starts(["Lars Berg", "Kari", "Mark Lie", "me"])) == expected


@pytest.mark.parametrize("line, expected", [
    ("Book the hotel 10 - 12 January", ("Book the hotel 10 - 12 January", None, None)),
    ("Bestill hotell 10. – 12. januar", ("Bestill hotell 10. – 12. januar", None, None)),
    ("Kari - Book it 10 January - 12 January", ("Book it 10 January - 12 January", "Kari", None)),
    ("Kari - Cover the desk Monday - Friday", ("Cover the desk Monday - Friday", "Kari", None)),
    ("Kari - Cover the desk Mon - Wed - Friday", ("Cover the desk Mon - Wed", "Kari", "Friday")),
    ("Book the hotel 10 - 12 January - Kari - Friday", ("Book the hotel 10 - 12 January", "Kari", "Friday")),
    ("Book the hotel - Kari - 10 - 12 January", ("Book the hotel", "Kari", "10 - 12 January")),
    ("Kari - Invite 50 - 100 people - Friday", ("Invite 50 - 100 people", "Kari", "Friday")),
    # These dashes are between two things.
    ("Finish part 2 - Friday", ("Finish part 2", None, "Friday")),
    ("Kari - Finish part 2 - 12.01.2027", ("Finish part 2", "Kari", "12.01.2027")),
    ("Kari - Finish part 2 - 2027-01-12", ("Finish part 2", "Kari", "2027-01-12")),
    ("Kari - Order 500 - 12 January", ("Order 500", "Kari", "12 January")),
    ("Kari - Book the room at 14:00 - 12 January", ("Book the room at 14:00", "Kari", "12 January")),
    ("Kari - Prepare the meeting 8 January - Monday", ("Prepare the meeting 8 January", "Kari", "Monday")),
    ("Send it - Speaker 2 - 12 January", ("Send it", "Speaker 2", "12 January")),
    ("Send it - Speaker 2 - 10 - 12 January", ("Send it", "Speaker 2", "10 - 12 January")),
    ("Send it - Speaker 1 and 2 - 12 January", ("Send it", None, "12 January")),
    ("Send it - Team 2 - 12 January", ("Send it", "Team 2", "12 January")),
    ("Send it - Tor - fre", ("Send it", "Tor", "fre")),
    ("Send it - Jan - mars", ("Send it", "Jan", "mars")),
    ("Send the budget for May - Jan - Friday", ("Send the budget for May", "Jan", "Friday")),
    ("Send the budget for May - June Lie - Friday", ("Send the budget for May", "June Lie", "Friday")),
    ("Send faktura for mai - Jan-Erik - fredag", ("Send faktura for mai", "Jan-Erik", "fredag")),
    ("Send faktura for mai - Jan og Kari - fredag", ("Send faktura for mai", "Jan og Kari", "fredag")),
    ("Bestill flagg til 17. mai - Jan/Kari - fredag", ("Bestill flagg til 17. mai", "Jan/Kari", "fredag")),
    ("Send faktura for mai - Jan de Vries - fre", ("Send faktura for mai", "Jan de Vries", "fre")),
    ("Send it before Sunday - May-Britt - Friday", ("Send it before Sunday", "May-Britt", "Friday")),
    ("Lag vaktliste for lør - Tor Berg - fredag", ("Lag vaktliste for lør", "Tor Berg", "fredag")),
])
def test_a_dash_within_a_time_does_not_end_the_task(line, expected):
    assert split_line(line, name_starts(["Kari"])) == expected


@pytest.mark.parametrize("span", [
    "10.01.2027 - 12.01.2027", "10. - 12.01.2027", "2027-01-10 - 2027-01-12", "10/1 - 12/1",
    "January 10 - 12", "January 10, 2027 - January 12, 2027", "10th of January - 12th of January",
    "Friday, 8 January - Sunday, 10 January", "Friday 8 January 2027 - Sunday 10 January 2027",
    "8 January - Sunday 10 January", "Friday 8 January - Sunday", "Freitag, den 8. - Sonntag, den 10. Januar",
    "Mon - Fri", "man - fre", "week 2 - week 4", "week 2 - 4", "uke 2 – uke 4", "January - March",
    "mai - juni 2027", "2026 - 2027", "10:00 - 11:30", "9 am - 11 am",
])
def test_the_end_of_a_span_is_not_the_deadline(span):
    for task in (f"Cover the desk {span}", f"Cover the desk - {span}"):
        assert split_line(task) == (task, None, None)
    line = f"Kari - Cover the desk {span}"
    assert split_line(line, name_starts(["Kari"])) == (f"Cover the desk {span}", "Kari", None)


@pytest.mark.parametrize("line, expected", [
    ("Send it - Friday - Kari", ("Send it", "Kari", "Friday")),
    ("Send it - 12 January - Kari og Lars", ("Send it", "Kari og Lars", "12 January")),
    ("Send it - Friday - Speaker 2", ("Send it", "Speaker 2", "Friday")),
    ("Send it - not stated - Kari", ("Send it", "Kari", None)),
    ("Send it - deadline: when ready - owner: Kari", ("Send it", "Kari", "when ready")),
    ("Send it - to Berg only - Friday - Kari", ("Send it - to Berg only", "Kari", "Friday")),
    ("Cover the desk - Monday - Friday - Kari", ("Cover the desk", "Kari", "Monday - Friday")),
    ("Book it - 10 - 12 January - Kari", ("Book it", "Kari", "10 - 12 January")),
    ("Budget - Friday - Kari", ("Budget", "Kari", "Friday")),
    # What is no day is more about the task.
    ("Send it - to the customer - Kari", ("Send it - to the customer", "Kari", None)),
    # Nobody the app knows.
    ("Send it - Friday - Ida", ("Send it", None, "Friday")),
    ("Send it - 12 January - Urgent", ("Send it", None, "12 January")),
    ("Send it - Friday - when Berg has seen it", ("Send it", None, "Friday")),
    ("Send it - Friday - not stated", ("Send it", None, "Friday")),
    ("Jonas - Friday - Budget", ("Jonas - Friday - Budget", None, None)),
    ("Jonas - Send it to them - Kari", ("Jonas - Send it to them - Kari", None, None)),
    ("Ida og Jonas - Send it to them - Friday", ("Ida og Jonas - Send it to them", None, "Friday")),
])
def test_the_owner_can_be_the_last_part(line, expected):
    assert split_line(line, name_starts(["Kari", "Lars"])) == expected


@pytest.mark.parametrize("line, expected", [
    ("Budget - Team 2 - 12 January", ("Budget", "Team 2", "12 January")),
    ("Gather team 2 - 12 January", ("Gather team 2 - 12 January", None, None)),
    ("Kari - Gather team 2 - 12 January", ("Gather team 2 - 12 January", "Kari", None)),
    ("Kari - Upgrade to Postgres 16.2 - 20 January", ("Upgrade to Postgres 16.2", "Kari", "20 January")),
    ("Kari - Upgrade to Postgres 9.6 - 20 June", ("Upgrade to Postgres 9.6", "Kari", "20 June")),
    ("Kari - Plan the trip 20 January - 15 January", ("Plan the trip 20 January", "Kari", "15 January")),
    ("Kari - Plan the meeting 20.01. - 15.01.", ("Plan the meeting 20.01.", "Kari", "15.01")),
    ("Kari - Plan week 6 - week 4", ("Plan week 6", "Kari", "week 4")),
    # These run over the new year.
    ("Kari - Book it 28 December - 3 January", ("Book it 28 December - 3 January", "Kari", None)),
    ("Kari - Book it 28.12. - 03.01.", ("Book it 28.12. - 03.01.", "Kari", None)),
    ("Kari - Plan week 52 - week 2", ("Plan week 52 - week 2", "Kari", None)),
    # And these are more than half a year.
    ("Keep the log 1 January - 31 December", ("Keep the log 1 January - 31 December", None, None)),
    ("Plan week 2 - week 40", ("Plan week 2 - week 40", None, None)),
    ("Report 1 July 2026 - 30 June 2027", ("Report 1 July 2026 - 30 June 2027", None, None)),
    ("Report 1.7.26 - 30.6.27", ("Report 1.7.26 - 30.6.27", None, None)),
    ("Kari - Report on 1 July 2027 - 30 June 2027", ("Report on 1 July 2027", "Kari", "30 June 2027")),
    # A day with its dot.
    ("Send it - 10. - 12. januar - Kari", ("Send it", "Kari", "10. - 12. januar")),
])
def test_a_deadline_that_cannot_be_the_end_of_a_span(line, expected):
    assert split_line(line, name_starts(["Kari"])) == expected


def test_a_participant_is_an_owner_whatever_the_name_is_like():
    names = ("Anne Marie Berg Hansen", "Kari (Sales)", "Berg, Kari (Sales)", "de Vries", "李伟", "Na")
    people = name_starts(names)
    for name in names:
        for lines in (f"### {name}\n- Send it", f"- {name} - Send it", f"- Send it - {name} - not stated",
                      f"| Task | Owner |\n|---|---|\n| Send it | {name} |"):
            summary = f"## Action items\n{lines}"
            found = extract(summary, DAY, people)
            assert [(i.task, i.owner) for i in found.items] == [("Send it", name)], lines
            assert left_out(found) == [(0, len(summary.splitlines()))]
    assert split_line("Send it - Kari (Finance) - Friday", people) == ("Send it", None, "Friday")


def test_several_owners_with_a_label():
    line = "Write the invitation – owners: Aisha and Tom – deadline: end of February"
    assert split_line(line) == ("Write the invitation", "Aisha and Tom", "end of February")


def test_a_line_that_repeats_itself_is_still_read():
    line = "Ring Berg - " + "kveld " * 3000
    assert split_line(line)[1:] == (None, None)


def test_a_line_without_a_bullet_is_an_item_when_it_has_a_dash():
    people = name_starts(["Kari"])
    for line, due in (("Kari sends TASK-AZ - next Friday", None), ("Kari: send TASK-AZ - Friday", "Friday")):
        (item,) = extract(f"## Action items\n{line}\n", DAY, people).items
        assert (item.owner, item.due_text) == ("Kari", due)
    assert extract("## Action items\nKari sends TASK-AZ\n", DAY, people).items == []


def test_a_label_over_the_items_is_the_owner_of_each_of_them():
    people = name_starts(["Kari", "Lars"])
    lines = "### {}\n- Kari skal sende TASK-AX\n- Book TASK-AY\n"
    for label in ("Kari", "Lars"):
        # What Kari gets on the list of Lars is still for Lars to do.
        summary = "## Action items\n" + lines.format(label)
        found = extract(summary, DAY, people)
        assert [i.owner for i in found.items] == [label, label]
        assert left_out(extract(summary, DAY, people)) == [(0, 4)]
    # The label has the whole name, or is a topic.
    summary = "## Action items\n### Kari Lie\n- Kari: send TASK-AX\n- Book TASK-AY\n"
    assert [i.owner for i in extract(summary, DAY, people).items] == ["Kari Lie", "Kari Lie"]
    summary = "## Action items\n### Budget\n- Kari sends TASK-AX\n- Book TASK-AY\n"
    assert [i.owner for i in extract(summary, DAY, people).items] == ["Kari", "Budget"]
    assert left_out(extract(summary, DAY, people)) == []
    # "Others" in Swedish, and a first name.
    found = extract("## Uppgifter\n### Andra\n- Skicka TASK-AX\n", DAY, name_starts(["Andra Berg"]))
    assert (found.items[0].owner, left_out(found)) == (None, [])
    # Berg may be a customer.
    found = extract("## Action items\n### Berg\n- Send TASK-AX - Kari Berg - Friday\n", DAY, people)
    assert (found.items[0].owner, left_out(found)) == ("Kari Berg", [])
    # Here the label and the line say two different things, and nobody is lost: the label is the owner where
    # no line says who, and is still shown when a line has not all of it.
    for label, owner in (("Kari", "Kari og Lars"), ("Kari og Lars", "Kari"), ("Kari", "Kari Lie")):
        for line in (f"Send TASK-AX - {owner} - Friday", f"{owner}: send TASK-AX"):
            summary = f"## Action items\n### {label}\n- {line}\n- Book TASK-AY\n"
            found = extract(summary, DAY, name_starts(["Kari Lie", "Lars"]))
            assert [i.owner for i in found.items] == [owner, label], line
            assert left_out(found) == ([] if label == "Kari og Lars" else [(0, 4)])
    summary = "## Action items\n### Lars\n- Send TASK-AX - Kari - Friday\n- Book TASK-AY\n"
    assert [i.owner for i in extract(summary, DAY, people).items] == ["Kari", "Lars"]
    assert left_out(extract(summary, DAY, people)) == []
    summary = "## Action items\n### Lars\n- Kari: send TASK-AX\n- Book TASK-AY\n"
    assert left_out(extract(summary, DAY, people)) == []


def test_shared_owners_are_named_and_found_one_by_one(deps):
    conn = connect(deps.db_path)
    meeting = store.create_notes_meeting(
        conn, title="Sync", space="work", engine="claude_api", started_at="2026-12-03T12:00:00+00:00"
    )
    store.add_speaker(conn, meeting.id, "Ola")
    store.add_speaker(conn, meeting.id, "Siri (Sales)")
    # What an app before 0.1 could store, from a summary that is not the latest.
    conn.execute(
        "INSERT INTO action_items (meeting_id, position, task, owner, done, source, match_key, in_summary,"
        " created_at, updated_at)"
        " VALUES (?, 9, 'Old TASK-AU', 'Kari took the lead', 1, 'summary', 'old task au', 0, ?, ?)",
        (meeting.id, meeting.started_at, meeting.started_at),
    )
    body = (
        "## Action items\n- Send TASK-AQ - Ola and Speaker 2 - Friday\n"
        "- Call TASK-AR - the design team - Monday\n- Ola - Write TASK-AS - not stated\n"
        "- Book TASK-AT - Kari\n"
    )
    done = "- Plan TASK-AV - Siri (Sales) og Ola - Friday\n"
    store.add_summary(conn, meeting.id, engine="e", model="m", template_id=None, body_markdown=body + done)
    (planned,) = [i for i in store.list_action_items(conn) if i.task == "Plan TASK-AV"]
    store.update_action_item(conn, meeting.id, planned.id, done=True)
    # Done, and no longer in the summary.
    store.add_summary(conn, meeting.id, engine="e", model="m", template_id=None, body_markdown=body)
    conn.close()
    with client_for(deps) as client:
        listed = {i["task"]: (i["owner"], i["owners"]) for i in client.get("/action-items").json()}
        assert listed == {
            "Send TASK-AQ": ("Ola and Speaker 2", ["Ola", "Speaker 2"]),
            "Call TASK-AR": ("the design team", ["the design team"]),
            "Write TASK-AS": ("Ola", ["Ola"]),
            # The app does not know a Kari, so the text stays whole.
            "Book TASK-AT - Kari": (None, []),
            "Old TASK-AU": ("Kari took the lead", ["Kari took the lead"]),
            "Plan TASK-AV": ("Siri (Sales) og Ola", ["Siri (Sales)", "Ola"]),
        }
        found = client.get("/action-items", params={"owner": "ola"}).json()
        assert {i["task"] for i in found} == {"Send TASK-AQ", "Write TASK-AS", "Plan TASK-AV"}
        # What a person types is kept as it is, and is still each of them.
        (item,) = client.get("/action-items", params={"owner": "the design team"}).json()
        path = f"/meetings/{meeting.id}/action-items/{item['id']}"
        for typed, owners in (
            ("Kari og Ola", ["Kari", "Ola"]),
            ("nora, Kari", ["nora", "Kari"]),
            ("whoever has time", ["whoever has time"]),
        ):
            changed = client.patch(path, json={"owner": typed}).json()
            assert (changed["owner"], changed["owners"]) == (typed, owners)


def test_each_of_several_owners_gets_their_name():
    names = {"Speaker 1": "kari", "me": "Nora"}.get
    assert each_person("me og Speaker 1", lambda n: names(n, n)) == "Nora og kari"
    assert each_person("me", lambda n: names(n, n)) == "Nora"
    # Someone who had two labels is named once.
    assert each_person("Speaker 1, Ola and Kari", lambda n: names(n, n)) == "kari, Ola"


def test_a_very_long_list_of_names_does_not_hold_up_the_app():
    # "og" is a word for "and" in two of the languages, which gave 2^1000 ways to read this one.
    text = "Ola og " * 1000 + "sender TASK-AV"
    assert split_line(text, name_starts(["Ola"]))[1:] == (None, None)


def test_the_line_of_the_template_is_not_an_action_item():
    for line in ("task - owner - deadline", "**Task** - Owner - Deadline", "<task> - <owner> - <deadline>",
                 "oppgave - ansvarlig - frist"):
        found = extract(f"## Action items\n- {line}\n- Do TASK-AP - me - Friday\n", DAY)
        assert [i.task for i in found.items] == ["Do TASK-AP"], line
        assert left_out(found) == [(0, 3)]

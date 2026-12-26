"""The invented meetings have to be right themselves, or the counts mean nothing."""

from dataclasses import replace
from datetime import date

import pytest
from meetingnotes import store

from meetings import APART, INVENTED, LONG, add_to_app, all_in, pattern

MEETINGS = all_in(INVENTED) + all_in(LONG) + all_in(APART)


@pytest.fixture(params=MEETINGS, ids=lambda m: m.name)
def meeting(request):
    return request.param


def test_owners_are_in_the_meeting(meeting):
    owners = {name for task in meeting.tasks for name in task.owner or ()}
    assert owners <= {who for who, _ in meeting.lines}


def test_no_deadline_is_before_the_meeting(meeting):
    days = [first for task in meeting.tasks for first, _ in task.due or () if first]
    assert all(day >= meeting.day for day in days)


def test_a_day_is_found_however_it_is_written():
    day = pattern("<2027-02-15>")
    for text in (
        "2027-02-15",
        "15. februar",
        "February 15th",
        "the 15th of February",
        "15 feb",
        "15.02.2027",
    ):
        assert day.search(f"Launch on {text}."), text
    for text in ("2027-02-05", "5. februar", "February 1", "115. februar", "15. mars"):
        assert not day.search(f"Launch on {text}."), text


def test_a_day_in_another_year_is_another_day():
    day = pattern("<2027-01-23>")
    for text in (
        "January 23, 2027",
        "23. januar 2027",
        "23.01.2027",
        "23.01.27",
        "January 23 - Tor",
        "January 23rd.",
    ):
        assert day.search(f"Open on {text}"), text
    for text in (
        "January 23, 2026",
        "23. januar 2026",
        "23.01.2026",
        "23.01.26",
        "January 23rd 2026",
        "2026-01-23",
    ):
        assert not day.search(f"Open on {text}"), text


def test_a_spelled_day_ends_where_the_number_ends():
    assert not pattern("<2027-03-02>").search("March 20")
    assert pattern("<2027-03-20>").search("den 20. mars")


def test_a_deadline_can_be_a_span_of_days_or_words():
    task = next(t for m in MEETINGS if m.name == "no-booking" for t in m.tasks if "bugs" in t.what)
    assert task.due == ((date(2027, 1, 18), date(2027, 1, 24)),)
    assert task.due_named_in("Fikse feilene - Amina og Tor - uke 3")
    assert task.due_named_in("Fikse feilene - Amina og Tor - 2027-01-22")
    assert not task.due_named_in("Fikse feilene - Amina og Tor - 2027-02-13")


def test_somebody_without_a_name_keeps_their_number():
    lines = (("Speaker 2", "Hello."), ("me", "Hi."), ("Tor", "Good morning."), ("Speaker 1", "Morning."))
    conn, meeting_id = add_to_app(replace(MEETINGS[0], lines=lines), ":memory:")
    tasks = {"Order cake": "Speaker 1", "Book a room": "Speaker 2", "Pay for it": "Tor"}
    body = "# Action items\n" + "\n".join(f"- {task} - {who} - not stated" for task, who in tasks.items())
    store.add_summary(conn, meeting_id, engine="ollama", model="", template_id=None, body_markdown=body)
    owners = {item.task: item.owner for item in store.list_action_items(conn, meeting_id=meeting_id)}
    conn.close()
    assert owners == tasks

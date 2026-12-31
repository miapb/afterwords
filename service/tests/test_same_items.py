"""Which item of the list is which task of the next summary: its tick may go to no other."""

import pytest

from fakes import make_deps
from meetingnotes import store
from meetingnotes.db.connection import connect
from meetingnotes.models import ME_LABEL, ActionItem, Segment

TABLE = "| Task | Owner | Deadline |\n|---|---|---|"

# The tasks of a summary and of the next one, with [x] after the ones that are ticked, and how many ticked
# items are only in the first one after that.
CASES = {
    "a label that is a topic to one version and a person to the other": (
        "### Kari\n- Fill in the survey - not stated - not stated [x]\n- Send the offer - Lars - Monday",
        "### Kari\n- Fill in the survey - not stated - Friday [x]\n- Send the offer - Lars - Monday\n"
        "### Lars\n- Fill in the survey - not stated - not stated",
        0,
    ),
    "topics that keep their place": (
        "### Budget\n- Check the numbers - not stated - not stated [x]\n- Send the offer - Lars - Monday\n"
        "### Website launch\n- Check the numbers - not stated - not stated",
        "### Budget\n- Check the numbers - not stated - Friday [x]\n- Send the offer - Lars - Monday\n"
        "### Website launch\n- Check the numbers - not stated - Tuesday",
        0,
    ),
    "topics that are written in another way": (
        "### Budget\n- Check the numbers - not stated - not stated [x]\n- Send the offer - Lars - Monday\n"
        "### Website launch\n- Check the numbers - not stated - not stated",
        "### Budget 2027\n- Check the numbers - not stated - not stated [x]\n"
        "- Send the offer - Lars - Monday\n### Launch of the website\n"
        "- Check the numbers - not stated - not stated",
        0,
    ),
    "the day under a label that got a longer name": (
        "### Kari\n- Fill in the survey - not stated - Friday [x]\n- Fill in the survey - Ida - Monday",
        "- Fill in the survey - Ida - Friday\n### Kari Berg\n- Fill in the survey - not stated - Friday [x]",
        0,
    ),
    "the second of two equal lines": (
        "- Fill in the survey - not stated - Monday\n- Fill in the survey - not stated - Monday [x]",
        "- Fill in the survey - not stated - Friday\n- Fill in the survey - not stated - Monday [x]",
        0,
    ),
    "the second of two equal rows": (
        f"{TABLE}\n| Book the room | not stated | Friday |\n| Book the room | not stated | Friday | [x]",
        f"{TABLE}\n| Book the room | Lars | Friday |\n| Book the room | not stated | Friday | [x]",
        0,
    ),
    "one of two equal lines that went away": (
        "- Send the offer\n- Send the offer [x]\n- Check the numbers",
        "- Send the offer\n- Check the numbers",
        1,
    ),
    "someone the app does not know": (
        "- Send the offer - Siri (Sales) - Monday [x]\n- Send the offer - not stated - Friday",
        "- Send the offer - Siri (Sales) - Tuesday [x]\n- Send the offer - not stated - Monday",
        0,
    ),
    "one task that became two": (
        "- Send the offer - Kari - Friday [x]",
        "- Send the offer - Ida - Monday\n- Send the offer - Lars - Tuesday",
        1,
    ),
    "the day of a task that nobody was named for": (
        "- Send the offer - not stated - Friday [x]",
        "- Send the offer - Kari - Friday [x]\n- Send the offer - not stated - Monday",
        0,
    ),
    "the same, where one of two gets a name and the other loses it": (
        "- Send the offer - not stated - Friday [x]\n- Send the offer - Lars - Monday",
        "- Send the offer - Kari - Friday [x]\n- Send the offer - not stated - Monday",
        0,
    ),
    "two without a day": (
        "- Send the offer - Kari - not stated [x]",
        "- Send the offer - Ida - Monday\n- Send the offer - Lars - not stated",
        1,
    ),
    "one that has moved while another changed": (
        "- Send the offer - Kari - Friday [x]\n- Send the offer - Kari - Monday\n"
        "- Send the offer - Lars - Wednesday",
        "- Send the offer - Lars - Wednesday\n- Send the offer - Kari - Tuesday [x]\n"
        "- Send the offer - Ida - Thursday",
        0,
    ),
    "days that change places between two people": (
        "### Kari\n- Send the offer - Friday [x]\n### Lars\n- Send the offer - Monday",
        "### Kari\n- Send the offer - Monday [x]\n### Lars\n- Send the offer - Friday",
        0,
    ),
    "a person who gets the day of another under one topic": (
        "### Budget\n- Send the offer - not stated - Friday [x]",
        "### Budget\n- Send the offer - not stated - Monday\n- Send the offer - Kari - Friday [x]",
        0,
    ),
    "the day written in another way": (
        "- Send the offer - not stated - Friday [x]",
        "- Send the offer - Kari - friday [x]\n- Send the offer - Lars - Monday",
        0,
    ),
    "a line that lost its label": (
        "### Budget\n- Call Kari [x]\n- Check the numbers",
        "- Call Kari [x]\n- Check the numbers\n- Call Kari - not stated - Friday",
        0,
    ),
    "names that are written longer, with one more task": (
        "- Send the offer - Kari - Friday [x]\n- Send the offer - Lars - Friday",
        "- Send the offer - Kari Berg - Friday [x]\n- Send the offer - Lars Holm - Friday\n"
        "- Send the offer - Ida Moen - Friday",
        0,
    ),
    "labels that are written longer, with other days": (
        "### Kari\n- Fill in it - not stated - Friday [x]\n### Lars\n- Fill in it - not stated - Monday",
        "### Kari Berg\n- Fill in it - not stated - Monday [x]\n"
        "### Lars Holm\n- Fill in it - not stated - Tuesday",
        0,
    ),
    "one of two people": (
        "- Send the offer - Ola - Friday [x]\n- Send the offer - Lars - Friday",
        "- Send the offer - Lars - Friday\n- Send the offer - Kari og Ola - Monday [x]\n"
        "- Send the offer - Ida - Friday",
        0,
    ),
    "an owner that was corrected, with one more task": (
        "- Send the offer - Kari - Friday [x]",
        "- Send the offer - Ida - Friday [x]\n- Send the offer - Lars - Monday",
        0,
    ),
    "an owner that was unsure, with one more task": (
        "- Send the offer - probably Kari - Friday [x]",
        "- Send the offer - Kari - Friday [x]\n- Send the offer - Lars - Monday",
        0,
    ),
    "the only task with its words among others that start like it": (
        f"{TABLE}\n| Website - update the front page | Kari | Friday | [x]",
        f"{TABLE}\n| Website - update the front page | Ida | Monday | [x]\n"
        "| Website - order new pictures | Lars | Friday |",
        0,
    ),
    "someone else with the same day": (
        "- Send the offer - Kari - Friday [x]\n- Send the offer - Lars - Friday",
        "- Send the offer - Lars - Friday\n- Send the offer - Ida - Friday",
        1,
    ),
    "someone else, when nothing is the same": (
        "- Send the offer - Kari - Friday [x]\n- Send the offer - Lars - Monday",
        "- Send the offer - Lars - Wednesday\n- Send the offer - Ida - Monday",
        1,
    ),
    "someone else under the same topic": (
        "### Budget\n- Send the offer - Kari - Friday [x]\n- Send the offer - Lars - Monday",
        "### Budget\n- Send the offer - Lars - Monday\n- Send the offer - Ida - Friday",
        1,
    ),
    "someone else, where another ticked one could be it too": (
        "- Send the offer - Kari - Friday [x]\n- Send the offer - Lars - Friday\n"
        "### Budget\n- Send the offer - not stated - Friday [x]",
        "- Send the offer - Lars - Friday\n- Send the offer - Ida - Friday",
        2,
    ),
    "someone else in its place": (
        "- Send the offer - Kari - Friday [x]\n- Send the offer - Lars - Friday",
        "- Send the offer - Ida - Friday [x]\n- Send the offer - Lars - Friday",
        0,
    ),
    "two people who changed days and places": (
        "- Send the offer - Kari - Friday [x]\n- Send the offer - Ola - Monday",
        "- Send the offer - Ola Nordmann - Friday\n- Send the offer - Kari Berg - Monday [x]",
        0,
    ),
    "two names as headings that changed days and places": (
        "### Kari\n- Send the offer - Friday [x]\n### Ola\n- Send the offer - Monday",
        "### Ola\n- Send the offer - Friday\n### Kari\n- Send the offer - Monday [x]",
        0,
    ),
    "a heading that became a full name": (
        "### Kari\n- Send the offer - Friday [x]\n### Ola\n- Send the offer - Monday",
        "### Ola\n- Send the offer - Friday\n### Kari Berg\n- Send the offer - Monday [x]",
        0,
    ),
    "one person's under two topics that changed days and places": (
        "### Budget\n- Send the offer - Kari - Friday [x]\n### Hiring\n- Send the offer - Kari - Monday",
        "### Hiring\n- Send the offer - Kari - Friday\n### Budget\n- Send the offer - Kari - Monday [x]",
        0,
    ),
    "a first name before the hyphen that some models write": (
        "- Send the offer - Anne - Friday [x]",
        "- Send the offer - Anne\u2011Marie - Friday\n- Send the offer - Anne - Monday [x]",
        0,
    ),
    "a first name that starts another one": (
        "- Send the offer - Anne - Friday [x]",
        "- Send the offer - Anne-Marie - Friday\n- Send the offer - Anne - Monday [x]",
        0,
    ),
    "one owner more": (
        "- Send the offer - Kari - Friday [x]\n- Send the offer - Lars - Friday",
        "- Send the offer - Lars - Friday\n- Send the offer - Ida og Kari - Friday [x]",
        0,
    ),
    "a last name alone": (
        "- Send the offer - Kari Berg - Friday [x]\n- Send the offer - Lars - Monday",
        "- Send the offer - Lars - Monday\n- Send the offer - Berg - Tuesday [x]",
        0,
    ),
    "a name the app does not know, and then another owner": (
        "- Testing - de Vries - Monday [x]", "- Testing - Lars - Monday [x]", 0
    ),
    "a name the app does not know, and then none": (
        "- Testing - de Vries - Monday [x]",
        "- Testing - Lars - Friday\n- Testing - not stated - Monday [x]",
        0,
    ),
    "nobody, and then a name the app does not know": (
        "- Testing - not stated - Monday [x]", "- Testing - de Vries - Monday [x]", 0
    ),
    "a line that says nothing more, and then an owner": (
        "- Testing - not stated [x]", "- Testing - Lars - Monday [x]", 0
    ),
    "an owner, and then a line that says nothing more": (
        "- Testing - Lars - Monday [x]", "- Testing - not stated [x]", 0
    ),
    "an unknown name that became another one beside a known one": (
        "- Testing - de Vries - Monday [x]", "- Testing - van Dijk - Monday\n- Testing - Lars - Friday", 1
    ),
    "an unknown name that became another one on the same day": (
        "- Testing - de Vries - Monday [x]", "- Testing - van Dijk - Monday\n- Testing - Lars - Monday", 1
    ),
    "a topic with a German article": (
        "- Budget - der Einkauf - Freitag [x]", "- Budget - Lars - Montag", 1
    ),
    "one of two topics that start with the same word": (
        "- Budget - marketing - Friday [x]\n- Budget - travel - Friday",
        "- Budget - travel - Friday\n- Budget - Lars - Friday",
        1,
    ),
    "another topic that starts with the same word": (
        "- Budget - marketing - Friday [x]", "- Budget - travel - Friday", 1
    ),
    "tasks that start with a name the app does not know": (
        "- Jonas - Send the offer - Friday [x]\n- Jonas - Book the room - Friday",
        "- Jonas - Book the room - Friday\n- Jonas - Call Berg - Friday",
        1,
    ),
    "a task that starts with the word of another one": (
        "- Website - Lars - Friday [x]", "- Website - update the front page - Monday", 1
    ),
    "a task that is only the first word of another one": (
        "- Website - update the front page - Monday [x]", "- Website - Lars - Friday", 1
    ),
    "a row whose task has a dash": (
        f"{TABLE}\n| Website - update the front page | Kari | Friday | [x]",
        f"{TABLE}\n| Website | Kari | Friday |",
        1,
    ),
    "a line under another heading, in another place": (
        "- Send the offer - Lars - Monday\n### Kari\n- Send the offer - not stated - Friday [x]",
        "### Sales\n- Send the offer - not stated - Friday [x]\n- Send the offer - Lars - Tuesday\n"
        "- Send the offer - Ida - Monday",
        0,
    ),
    "one line that is there twice": (
        "- Call Kari [x]", "### Budget\n- Call Kari [x]\n- Call Kari", 0
    ),
    "one of two that went away while the other changed": (
        "- Send the offer - Kari - Friday [x]\n- Send the offer - Kari - Monday\n- Check the numbers",
        "- Send the offer - Kari - Tuesday\n- Check the numbers",
        1,
    ),
    "one that could be two of them": (
        "- Send the offer - Kari - Friday [x]\n- Send the offer - Kari - Friday\n"
        "### Lars\n- Send the offer - not stated - Monday [x]",
        "- Send the offer - Kari - Friday\n- Send the offer - Ida - Friday",
        2,
    ),
    "days that change places between one person and two": (
        "- Send the offer - Kari - Friday [x]\n- Send the offer - Kari og Ola - Monday",
        "- Send the offer - Kari og Ola - Friday\n- Send the offer - Kari - Monday [x]",
        0,
    ),
    "days that change places between two and one of them": (
        "- Send the offer - Kari og Ola - Friday [x]\n- Send the offer - Kari - Monday",
        "- Send the offer - Kari - Friday\n- Send the offer - Kari og Ola - Monday [x]",
        0,
    ),
    "the same, under labels": (
        "### Kari\n- Send the offer - Friday [x]\n### Kari og Ola\n- Send the offer - Monday",
        "### Kari og Ola\n- Send the offer - Friday\n### Kari\n- Send the offer - Monday [x]",
        0,
    ),
    "two people who change places under two topics": (
        "### Budget\n- Send the offer - Kari - Friday [x]\n### Hiring\n- Send the offer - Ola - Monday [x]",
        "### Budget\n- Send the offer - Ola - Friday [x]\n### Hiring\n- Send the offer - Kari - Monday [x]",
        0,
    ),
    "one that nobody was named for, next to someone who gets another": (
        "- Send the offer - Ola - Monday\n- Send the offer - not stated - Friday [x]",
        "- Send the offer - Ola - Tuesday\n- Send the offer - Ola - Friday [x]\n"
        "- Send the offer - Ida - Wednesday",
        0,
    ),
    "the same, where it is not clear which of them is the other": (
        "- Send the offer - Ola - Monday\n- Send the offer - not stated - Friday [x]",
        "- Send the offer - Ola - Friday\n- Send the offer - Ola - Tuesday\n"
        "- Send the offer - Ida - Wednesday",
        1,
    ),
    "a task that someone gets help with, next to one of the helper": (
        "- Send the offer - Kari - Friday [x]\n- Send the offer - Ola - Monday",
        "- Send the offer - Ola - Monday\n- Send the offer - Kari og Ola - Friday [x]",
        0,
    ),
    "all that is left of several ticked ones": (
        "- Send the offer - Kari - Friday [x]\n- Send the offer - Kari - Monday [x]",
        "- Send the offer - Kari - Tuesday [x]",
        1,
    ),
    "the only one, with another owner and day": (
        "- Send the offer - Kari - Friday [x]", "- Send the offer - Lars - Monday [x]", 0
    ),
}


def lines_and_ticks(text: str) -> tuple[str, list[bool]]:
    lines = [line for line in text.split("\n") if line[0] != "#" and line not in TABLE]
    return text.replace(" [x]", ""), [line.endswith("[x]") for line in lines]


def write(conn, meeting_id: int, lines: str, again: str = "redo") -> None:
    text = f"## Action items\n{lines}"
    if again == "edit":
        store.rewrite_summary(conn, store.latest_summary(conn, meeting_id), text)
    else:
        store.add_summary(conn, meeting_id, engine="e", model="m", template_id=None, body_markdown=text)


def ticks(conn, meeting_id: int, in_summary: int = 1) -> list[bool]:
    rows = conn.execute(
        "SELECT done FROM action_items WHERE meeting_id = ? AND in_summary = ? ORDER BY position",
        (meeting_id, in_summary),
    )
    return [bool(row["done"]) for row in rows]


def items(conn, meeting_id: int) -> list[ActionItem]:
    return sorted(store.list_action_items(conn, meeting_id=meeting_id), key=lambda item: item.position)


def tick(conn, meeting_id: int, wanted: list[bool]) -> None:
    for item, is_done in zip(items(conn, meeting_id), wanted, strict=True):
        store.update_action_item(conn, meeting_id, item.id, done=is_done)


def meeting_on_thursday(conn):
    return store.create_notes_meeting(
        conn, title="Sync", space="work", engine="claude_api", started_at="2026-12-17T12:00:00+00:00"
    )


@pytest.fixture
def conn(tmp_path, monkeypatch):
    conn = connect(make_deps(tmp_path, monkeypatch).db_path)
    yield conn
    conn.close()


@pytest.mark.parametrize("again", ["redo", "edit"])
@pytest.mark.parametrize("before, after, gone", CASES.values(), ids=CASES)
def test_a_tick_goes_to_no_other_task(conn, before, after, gone, again):
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
    text, wanted = lines_and_ticks(before)
    write(conn, meeting.id, text)
    tick(conn, meeting.id, wanted)
    text, wanted = lines_and_ticks(after)
    write(conn, meeting.id, text, again)
    assert ticks(conn, meeting.id) == wanted
    assert ticks(conn, meeting.id, in_summary=0) == [True] * gone


@pytest.mark.parametrize("before, after", [
    ("Send the report - Kari - Friday", "Send report - Kari - Friday"),
    ("The room is booked - Kari - Friday", "A room is booked - Kari - Friday"),
    ("Book a room for the workshop - Kari - Friday", "Book the room for a workshop - Kari - Friday"),
    ("Sende den nye planen - Kari - fredag", "Sende en nye planen - Kari - fredag"),
    ("Skicka den nya planen - Kari - fredag", "Skicka en nya planen - Kari - fredag"),
    ("Bestille et rum - Kari - fredag", "Bestille rum - Kari - fredag"),
    ("Bericht an die Kunden schicken - Kari - Freitag", "Bericht an Kunden schicken - Kari - Freitag"),
    ("Send the report - Kari - Friday", "Send a report - Kari Berg - Friday"),
    ("Send the report", "Send a report"),
    ("Sign an NDA", "Sign the NDA"),
    ("Write an 8-page report", "Write the 8-page report"),
    ("Schedule a 30-minute call with the vendor", "Schedule 30-minute call with the vendor"),
    ("Make a to-do list", "Make the to-do list"),
    ('Send the "Spring" plan', 'Send "Spring" plan'),
    ("Send the report - Kari - week 3", "Send report - Kari - week 3"),
    ("Send the report - Kari - Friday", "Send report - Kari - 2026-12-18"),
])
def test_a_tick_stays_when_only_an_article_differs(conn, before, after):
    meeting = meeting_on_thursday(conn)
    others = "- Call the supplier - Ola - Monday\n- Water the plants - me - Friday"
    write(conn, meeting.id, f"- {before}\n{others}")
    tick(conn, meeting.id, [True, False, False])
    write(conn, meeting.id, f"{others}\n- {after}")
    assert ticks(conn, meeting.id) == [False, False, True]


@pytest.mark.parametrize("wordless", ["🎉", "!!!"])
def test_an_item_without_words_does_not_keep_the_others_out(conn, wordless):
    meeting = meeting_on_thursday(conn)
    write(conn, meeting.id, f"- Send the report - Kari - Friday\n- {wordless}")
    assert [item.task for item in items(conn, meeting.id)] == ["Send the report", wordless]
    tick(conn, meeting.id, [True, False])
    others = "- Call the supplier - Ola - Monday\n- Send the report - Kari - Friday"
    write(conn, meeting.id, f"- {wordless}\n{others}")
    found = [(item.task, item.done) for item in items(conn, meeting.id)]
    assert found == [(wordless, False), ("Call the supplier", False), ("Send the report", True)]


@pytest.mark.parametrize("before, after", [
    # Someone else's, or for another day, or it is not said.
    (["Fill in the form - Kari - Friday"], ["Fill in a form - Ola - Friday"]),
    (["Fill in the form - Kari - Friday"], ["Fill in a form - not stated - Friday"]),
    (["Send the report - Kari - Friday"], ["Send a report - Kari - Monday"]),
    (["Send the report - Kari - week 3"], ["Send a report - Kari - week 4"]),
    (["Send the invoice - Kari - January"], ["Send an invoice - Kari - February"]),
    # It could be two of them.
    (["Send the report - Kari - Friday", "Send a report - Kari - Friday"], ["Send report - Kari - Friday"]),
    (["Send the report - Kari - Friday"], ["Send report - Kari - Friday", "Send a report - Kari - Friday"]),
    # Nearly the same words, and another task.
    (["Book room A - Kari - Friday"], ["Book a room - Kari - Friday"]),
    (["Book room A - Kari - Friday"], ["Book room B - Kari - Friday"]),
    (["Send the offer - Kari - Friday"], ["Do not send the offer - Kari - Friday"]),
    (["Move the desk from Oslo to Bergen - Kari - Friday"],
     ["Move the desk from Bergen to Oslo - Kari - Friday"]),
    (["Review section 2 a"], ["Review section 2"]),
    (["Review section 2 a with the board"], ["Review section 2 with the board"]),
    (["Skicka den"], ["Skicka det"]),
    (["Skicka den till Lars"], ["Skicka det till Lars"]),
    (["Skicka den i dag"], ["Skicka det i dag"]),
    (["Die an den Kunden schicken"], ["Das an den Kunden schicken"]),
    (["Testing - van de Berg - Monday"], ["Testing - van den Berg - Monday"]),
    # Kari's is still there for another day, so this one is not Ola's.
    (["Send the report - Kari - Friday"],
     ["Send the report - Ola - Friday", "Send a report - Kari - Monday"]),
    (["A-kassan ska kontaktas"], ["Kassan ska kontaktas"]),
    (["Rechnung an den Lieferanten schicken - Kari - Freitag"],
     ["Rechnung des Lieferanten schicken - Kari - Freitag"]),
])
def test_other_words_are_another_task(conn, before, after):
    meeting = meeting_on_thursday(conn)
    write(conn, meeting.id, "\n".join(f"- {line}" for line in before))
    tick(conn, meeting.id, [True, False][:len(before)])
    write(conn, meeting.id, "\n".join(f"- {line}" for line in after))
    assert ticks(conn, meeting.id) == [False] * len(after)
    assert ticks(conn, meeting.id, in_summary=0) == [True]


def test_another_article_is_found_for_each_of_two_people(conn):
    meeting = meeting_on_thursday(conn)
    write(conn, meeting.id, "- Send the report - Kari - Friday\n- Send the report - Ola - Friday")
    tick(conn, meeting.id, [True, False])
    write(conn, meeting.id, "- Send the report - Ola - Friday\n- Send a report - Kari - Friday")
    assert ticks(conn, meeting.id) == [False, True]


def test_another_article_goes_before_the_words_of_someone_else(conn):
    meeting = meeting_on_thursday(conn)
    write(conn, meeting.id, "- Send the report - Kari - Friday\n- Send a report - Ola - Monday")
    tick(conn, meeting.id, [True, False])
    write(conn, meeting.id, "- Send a report - Kari - Friday")
    assert ticks(conn, meeting.id) == [True]


@pytest.mark.parametrize("before, after, wanted", [
    # Each person's is still there, and only the days are others.
    ("- Send the offer - Ola - Friday\n- Send the offer - Kari og Ola - Monday",
     "- Send the offer - Ola - Wednesday\n- Send the offer - Kari og Ola - Friday", [True, False]),
    ("### Budget\n- Send the offer - Kari - Friday\n### Hiring\n- Send the offer - Kari - Monday",
     "### Budget\n- Send the offer - Kari - Wednesday\n### Hiring\n- Send the offer - Kari - Friday",
     [True, False]),
    # The same with another article, where only the day could tell.
    ("- Send the offer - Kari - Friday\n- Send the offer - Kari - Monday",
     "- Send an offer - Kari - Wednesday\n- Send an offer - Kari - Friday", [False, False]),
    ("### Ida\n- Send the offer - Lars - Friday", "### Ida\n- Send an offer - Kari - Friday", [False]),
])
def test_the_day_alone_does_not_make_it_the_same(conn, before, after, wanted):
    meeting = meeting_on_thursday(conn)
    store.add_speaker(conn, meeting.id, "Ida")
    write(conn, meeting.id, before)
    tick(conn, meeting.id, [True, False][: before.count("- Send")])
    write(conn, meeting.id, after)
    assert ticks(conn, meeting.id) == wanted


def test_the_same_day_in_other_words_tells_two_tasks_apart(conn):
    meeting = meeting_on_thursday(conn)
    write(conn, meeting.id, "- Send the report - Kari - Friday\n- Send the report - Kari - 2027-01-08")
    tick(conn, meeting.id, [True, False])
    write(conn, meeting.id, "- Send the report - Kari - 8 January\n- Send the report - Kari - 2026-12-18")
    assert ticks(conn, meeting.id) == [False, True]


def test_an_edited_item_is_found_again_with_other_articles(conn):
    meeting = meeting_on_thursday(conn)
    write(conn, meeting.id, "- Send the report - Kari - Friday")
    (report,) = items(conn, meeting.id)
    store.update_action_item(conn, meeting.id, report.id, task="Mail it", owner="Ola", due_text="2027-01-15")
    for line in ("Send a report - Kari - Friday", "Send report - Kari - Friday"):
        write(conn, meeting.id, f"- {line}")
        assert [(i.id, i.task, i.owner) for i in items(conn, meeting.id)] == [(report.id, "Mail it", "Ola")]


def test_an_item_that_was_gone_comes_back_only_as_itself(conn):
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
    write(conn, meeting.id, "- Send the offer - Kari - Friday\n- Send the offer - Lars - Monday")
    tick(conn, meeting.id, [False, True])
    write(conn, meeting.id, "- Send the offer - Kari - Friday")
    # Lars takes over what was Kari's.
    write(conn, meeting.id, "- Send the offer - Lars - Friday")
    assert ticks(conn, meeting.id) == [False]
    write(conn, meeting.id, "- Send the offer - Lars - Friday\n- Send the offer - Lars - Monday")
    assert ticks(conn, meeting.id) == [False, True]


@pytest.mark.parametrize("mine, others, new", [("Kari", "Lars", "Ida"), ("Budget", "Hiring", "Money")])
def test_an_item_that_was_gone_is_not_the_one_of_another_label(conn, mine, others, new):
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
    line = "- Fill in the survey - not stated - Friday"
    write(conn, meeting.id, f"### {mine}\n{line}\n### {others}\n{line}")
    tick(conn, meeting.id, [True, False])
    write(conn, meeting.id, f"### {others}\n{line}")
    write(conn, meeting.id, f"### {others}\n{line}\n### {new}\n{line}")
    assert ticks(conn, meeting.id) == [False, False]
    assert ticks(conn, meeting.id, in_summary=0) == [True]


@pytest.mark.parametrize("other", ["", "\n- Fill in the survey - Ida - Monday"])
def test_an_item_that_was_gone_comes_back_with_its_line(conn, other):
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
    line = "- Fill in the survey - not stated - Friday"
    write(conn, meeting.id, f"- Check the numbers{other}\n### Budget\n{line}")
    tick(conn, meeting.id, [False] * (2 if other else 1) + [True])
    write(conn, meeting.id, f"- Check the numbers{other}")
    write(conn, meeting.id, f"- Check the numbers{other}\n{line}")
    assert ticks(conn, meeting.id) == [False] * (2 if other else 1) + [True]


def test_an_item_that_was_gone_comes_back_with_its_person(conn):
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
    write(conn, meeting.id, "- Send the offer - Kari - Friday\n- Send the offer - Lars - Monday")
    tick(conn, meeting.id, [False, True])
    write(conn, meeting.id, "- Send the offer - Kari - Friday")
    write(conn, meeting.id, "- Send the offer - Kari - Friday\n- Send the offer - Lars - Tuesday")
    assert ticks(conn, meeting.id) == [False, True]
    assert ticks(conn, meeting.id, in_summary=0) == []


@pytest.mark.parametrize("after, wanted", [
    # The first line is the item that the person gave to Kari.
    ("- Send the offer - Kari - Friday\n- Send the offer - not stated - Monday",
     [("Kari", "Friday", True), (None, "Monday", True)]),
    # The summary has the right owner now too.
    ("- Send the offer - Kari - Friday\n- Send the offer - Lars - Monday",
     [("Kari", "Friday", True), ("Lars", "Monday", True)]),
    # It could be either of them.
    ("- Send the offer - Ida - Monday\n- Send the offer - Lars - Tuesday",
     [("Ida", "Monday", True), ("Lars", "Tuesday", True), ("Kari", "Friday", False)]),
])
@pytest.mark.parametrize("owner", ["not stated", "Ola"])
def test_an_item_that_the_person_changed_goes_to_no_other_task(conn, owner, after, wanted):
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
    write(conn, meeting.id, f"- Send the offer - {owner} - Friday")
    store.update_action_item(conn, meeting.id, items(conn, meeting.id)[0].id, owner="Kari")
    write(conn, meeting.id, after)
    assert [(i.owner, i.due_text, i.in_summary) for i in items(conn, meeting.id)] == wanted


def test_an_item_that_was_gone_does_not_make_another_one_of_several(conn):
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
    write(conn, meeting.id, "- Send the offer - Ola - Monday\n- Send the offer - Kari - Friday")
    tick(conn, meeting.id, [True, True])
    write(conn, meeting.id, "- Send the offer - Kari - Friday")
    write(conn, meeting.id, "- Send the offer - Ida - Friday\n- Send the offer - Lars - Monday")
    assert ticks(conn, meeting.id) == [True, False]
    assert ticks(conn, meeting.id, in_summary=0) == [True]


@pytest.mark.parametrize("others", [
    "- Send the offer - Kari - Friday",
    "### Budget\n- Send the offer - not stated - Friday",
    "- Send the offer - Kari - Friday\n### Budget\n- Send the offer - not stated - Friday",
])
@pytest.mark.parametrize("new", ["", "\n- Send the offer - Ida - Monday"])
def test_someone_with_an_item_of_their_own_does_not_get_the_tick_of_another(conn, others, new):
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
    write(conn, meeting.id, f"- Send the offer - Ola - Monday\n{others}")
    ola, *rest = items(conn, meeting.id)
    store.update_action_item(conn, meeting.id, ola.id, due_text="Tuesday")
    for item in rest:
        store.update_action_item(conn, meeting.id, item.id, done=True)
    write(conn, meeting.id, others)
    write(conn, meeting.id, f"- Send the offer - Ola - Friday{new}")
    now = [(i.owner, i.due_text, i.done) for i in items(conn, meeting.id) if i.in_summary]
    assert now == [("Ola", "Tuesday", False), *([("Ida", "Monday", False)] if new else [])]
    assert ticks(conn, meeting.id, in_summary=0) == [True] * len(rest)


@pytest.mark.parametrize("was", ["given to Ola", "deleted"])
def test_nor_when_their_own_was_given_to_them_or_deleted(conn, was):
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
    owner, kari = "Ola" if was == "deleted" else "Lars", "- Send the offer - Kari - Friday"
    write(conn, meeting.id, f"- Send the offer - {owner} - Monday\n{kari}")
    first, second = items(conn, meeting.id)
    store.update_action_item(conn, meeting.id, second.id, done=True)
    if was == "deleted":
        store.delete_action_item(conn, meeting.id, first.id)
    else:
        store.update_action_item(conn, meeting.id, first.id, owner="Ola")
        write(conn, meeting.id, kari)
    write(conn, meeting.id, "- Send the offer - Ola - Friday", "edit")
    assert True not in ticks(conn, meeting.id)
    assert ("Kari", True) in [(i.owner, i.done) for i in items(conn, meeting.id) if not i.in_summary]


def test_a_task_under_someones_name_is_for_the_owner_on_its_line(conn):
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
    store.add_speaker(conn, meeting.id, "Kari")
    write(conn, meeting.id, "### Kari\n- Send the offer - Ola - Friday\n- Send the offer - Lars - Friday")
    tick(conn, meeting.id, [True, False])
    write(conn, meeting.id, "### Kari\n- Send the offer - Lars - Friday\n- Send the offer - Ida - Friday")
    assert ticks(conn, meeting.id) == [False, False]


def test_a_label_tells_whose_a_task_is_when_the_app_knows_the_name(conn):
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
    for name in ("Kari", "Lars", "Ida"):
        store.add_speaker(conn, meeting.id, name)
    write(conn, meeting.id, "### Kari\n- Send the offer - Friday\n### Lars\n- Send the offer - Friday")
    tick(conn, meeting.id, [True, False])
    write(conn, meeting.id, "### Lars\n- Send the offer - Friday\n### Ida\n- Send the offer - Friday")
    assert ticks(conn, meeting.id) == [False, False]


@pytest.mark.parametrize("label, wanted, gone", [
    ("Ida", [False, False], [True]), ("Kari", [False, True], []),
])
def test_a_label_goes_before_a_name_that_the_app_does_not_know(conn, label, wanted, gone):
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
    for name in ("Kari", "Lars", "Ida"):
        store.add_speaker(conn, meeting.id, name)
    lars = "### Lars\n- Testing - de Vries - Monday\n"
    write(conn, meeting.id, f"### Kari\n- Testing - de Vries - Monday\n{lars}")
    tick(conn, meeting.id, [True, False])
    write(conn, meeting.id, f"{lars}### {label}\n- Testing - de Vries - Friday")
    assert ticks(conn, meeting.id) == wanted
    assert ticks(conn, meeting.id, in_summary=0) == gone


def test_a_tick_stays_with_its_line_when_only_the_label_is_new_or_gone(conn):
    lars, mine = "- Testing - Lars - Friday", "- Testing - de Vries - Monday"
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
    store.add_speaker(conn, meeting.id, "Kari")
    write(conn, meeting.id, f"{mine}\n{lars}")
    tick(conn, meeting.id, [True, False])
    write(conn, meeting.id, f"{lars}\n### Kari\n{mine}")
    assert ticks(conn, meeting.id) == [False, True]
    write(conn, meeting.id, f"{mine}\n{lars}")
    assert ticks(conn, meeting.id) == [True, False]


def test_a_label_tells_whose_a_task_is_when_its_line_has_no_name(conn):
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
    store.add_speaker(conn, meeting.id, "Kari")
    lars = "### Lars\n- Send the offer - by mail - Friday\n"
    write(conn, meeting.id, f"### Kari\n- Send the offer - by mail - Friday\n{lars}")
    tick(conn, meeting.id, [True, False])
    write(conn, meeting.id, f"{lars}### Kari\n- Send the offer - to the customer - Friday")
    assert ticks(conn, meeting.id) == [False, True]


def test_another_article_is_not_the_same_task_under_another_name(conn):
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
    for name in ("Kari", "Lars"):
        store.add_speaker(conn, meeting.id, name)
    write(conn, meeting.id, "### Kari\n- Send the report - by mail - Friday")
    tick(conn, meeting.id, [True])
    write(conn, meeting.id, "### Lars\n- Send a report - by mail - Friday")
    assert ticks(conn, meeting.id) == [False]


def test_an_item_that_was_given_to_someone_else_by_hand_is_theirs(conn):
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
    write(conn, meeting.id, "- Send the offer - Kari - Friday\n- Send the offer - Lars - Friday")
    store.update_action_item(conn, meeting.id, items(conn, meeting.id)[0].id, done=True, owner="Ida")
    write(conn, meeting.id, "- Send the offer - Lars - Friday\n- Send the offer - Ida - Friday")
    assert [(i.owner, i.done) for i in items(conn, meeting.id)] == [("Lars", False), ("Ida", True)]


@pytest.mark.parametrize("theirs", ["- Send the offer - Ola - Friday", "### Ola\n- Send the offer - Friday"])
def test_an_item_that_was_given_to_someone_is_theirs_and_not_the_one_with_its_line(conn, theirs):
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
    for name in ("Kari", "Ola"):
        store.add_speaker(conn, meeting.id, name)
    write(conn, meeting.id, "- Send the offer - Friday")
    store.update_action_item(conn, meeting.id, items(conn, meeting.id)[0].id, done=True, owner="Ola")
    write(conn, meeting.id, f"{theirs}\n### Kari\n- Send the offer - Friday")
    assert [(i.owner, i.done) for i in items(conn, meeting.id)] == [("Ola", True), ("Kari", False)]


def test_the_row_of_a_table_is_compared_by_what_the_summary_said(conn):
    # The person has changed the owner in the list, and the next summary has another day.
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
    write(conn, meeting.id, f"{TABLE}\n| Book the room | Kari | Friday |\n| Book the room | Lars | Monday |")
    first, _ = items(conn, meeting.id)
    store.update_action_item(conn, meeting.id, first.id, done=True, owner="Ida")
    write(conn, meeting.id, f"{TABLE}\n| Book the room | Ida | Tuesday |\n| Book the room | Kari | Tuesday |")
    assert [(i.owner, i.done) for i in items(conn, meeting.id)] == [
        ("Ida", False), ("Ida", True)
    ]


def redone(conn, before: str, after: str, own: str | None = None, was: str | None = None) -> list[bool]:
    """The ticks after a redo. Ola was there, and the person has typed their own name after the summary; with
    `was` they had another one before it."""
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
    store.replace_segments(conn, meeting.id, [Segment(0, 900, "Hello.", "mic", ME_LABEL)])
    store.add_speaker(conn, meeting.id, "Ola")
    if was:
        store.rename_speaker(conn, meeting.id, ME_LABEL, was)
        store.remember_own_name(conn, meeting.id, was)  # as when a summary is written with it
    text, wanted = lines_and_ticks(before)
    write(conn, meeting.id, text)
    tick(conn, meeting.id, wanted)
    if own:
        store.rename_speaker(conn, meeting.id, ME_LABEL, own)
    write(conn, meeting.id, after)
    return ticks(conn, meeting.id)


@pytest.mark.parametrize("was, own", [
    (None, "Kari Berg"), ("Kari", "Karin Berg"), ("Kari Berg", "Kari B. Lund"),
])
def test_a_tick_on_a_shared_task_stays_when_the_own_name_is_typed(conn, was, own):
    before = f"- Send the offer - {was or 'me'} and Ola - Friday [x]\n- Send the offer - Ola - Monday"
    after = f"- Send the offer - Ola - Tuesday\n- Send the offer - {own} and Ola - Friday"
    assert redone(conn, before, after, own, was) == [False, True]


ME_WORDS = [("me", "I"), ("meg", "jeg"), ("mig", "jag"), ("mig", "jeg"), ("mich", "ich")]


@pytest.mark.parametrize("before, now", [
    pair for one, other in dict.fromkeys([*ME_WORDS, *(("me", other) for _, other in ME_WORDS)])
    for pair in ((one, other), (other, one))
])
def test_a_tick_stays_when_the_user_is_called_another_word(conn, before, now):
    lars = "- Send the offer - Lars - Friday"
    mine = f"- Send the offer - {before} - Friday [x]\n{lars}"
    assert redone(conn, mine, f"{lars}\n- Send the offer - {now} - Friday") == [False, True]
    mine = f"- Send the report - {before} - Friday [x]"
    assert redone(conn, mine, f"- Send a report - {now} - Friday") == [True]
    ola = "- Send the plan - Ola - Friday"
    mine = f"- Send the plan - {before} and Ola - Friday [x]\n{ola}"
    assert redone(conn, mine, f"{ola}\n- Send the plan - {now} and Ola - Friday") == [False, True]


def test_a_tick_stays_when_one_summary_has_two_words_for_the_user(conn):
    before = "- Send the offer - me - Friday [x]\n- Send the offer - Lars - Friday\n- Call Berg - I - Monday"
    after = "- Send the offer - Lars - Friday\n- Send the offer - I - Friday\n- Call Berg - me - Monday"
    assert redone(conn, before, after) == [False, True, False]


@pytest.mark.parametrize("name", ["Meg", "Jag", "Mig", "Mich"])
def test_a_tick_does_not_go_to_someone_whose_name_is_a_word_for_the_user(conn, name):
    lars = "- Send the offer - Lars - Friday"
    before = f"- Send the offer - me - Friday [x]\n{lars}"
    assert redone(conn, before, f"{lars}\n- Send the offer - {name} - Friday") == [False, False]
    before = "- Send the report - me - Friday [x]"
    assert redone(conn, before, f"- Send a report - {name} - Friday") == [False]
    before = f"- Send the offer - me - Friday [x]\n- Send the offer - {name} - Friday"
    after = f"- Send the offer - {name} - Monday\n- Send the offer - me - Tuesday"
    assert redone(conn, before, after) == [False, True]


@pytest.mark.parametrize("word", ["meg", "jag", "mig", "mich", "jeg", "ich", "eg"])
def test_a_tick_stays_when_only_the_first_letter_of_the_word_differs(conn, word):
    lars = "- Send the offer - Lars - Friday"
    for one, other in ((word, word.capitalize()), (word.capitalize(), word)):
        before = f"- Send the offer - {one} - Friday [x]\n{lars}"
        assert redone(conn, before, f"{lars}\n- Send the offer - {other} - Friday") == [False, True]


@pytest.mark.parametrize("shared", ["Ola and Kari", "Kari, Ola", "Ola & Kari", "Ola og Kari"])
def test_a_tick_on_a_shared_task_stays_when_the_names_change_places(conn, shared):
    before = "- Send the offer - Kari and Ola - Friday [x]\n- Send the offer - Ola - Monday"
    after = f"- Send the offer - Ola - Tuesday\n- Send the offer - {shared} - Friday"
    assert redone(conn, before, after) == [False, True]

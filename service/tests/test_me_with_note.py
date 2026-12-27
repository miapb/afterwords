""" "Send the list - me (the one who recorded) - Friday": such a note says no more than "me" does."""

import time
from datetime import date

import pytest

from fakes import make_deps
from meetingnotes import store
from meetingnotes.core import action_items
from meetingnotes.core.speaker_names import SpeakerNames
from meetingnotes.db.connection import connect
from test_first_me import meeting_as_left_by

THURSDAY = date(2026, 12, 17)
KNOWN = action_items.name_starts({"Kari", "Lena"})
ME = SpeakerNames({}, me="Mona")


@pytest.fixture
def conn(tmp_path, monkeypatch):
    conn = connect(make_deps(tmp_path, monkeypatch).db_path)
    yield conn
    conn.close()


def summarize(conn, meeting: int, body: str):
    return store.add_summary(
        conn, meeting, engine="claude_api", model="m", template_id=None, body_markdown=body
    )


def read(line: str, people: frozenset[str] = KNOWN, version: int = 4) -> tuple:
    item, = action_items.extract(f"## Action items\n- {line}", THURSDAY, people, version).items
    return item.task, item.owner, item.due_text


# "Send the list", "me", "Friday" and what a summary can say about that person.
LANGUAGES = {
    "en": ("Send the list", "me", "Friday", [
        "the recorder", "meeting recorder", "the one who recorded", "the person who recorded the meeting",
        "the user who made the recording",
    ]),
    "nb": ("Send listen", "Jeg", "fredag", [
        "møteopptaker", "opptakeren", "den som tok opp", "den som tok opp møtet",
        "personen som gjorde opptaket",
    ]),
    "nn": ("Send lista", "Eg", "fredag", [
        "møteopptakar", "opptakaren", "den som tok opp", "den som tok opp møtet",
        "personen som gjorde opptaket",
    ]),
    "sv": ("Skicka listan", "Jag", "fredag", [
        "mötesinspelare", "inspelaren", "den som spelade in", "den som spelade in mötet",
        "personen som gjorde inspelningen",
    ]),
    "da": ("Send listen", "Jeg", "fredag", [
        "mødeoptager", "optageren", "den der optog", "den, der optog mødet", "personen som optog mødet",
    ]),
    "de": ("Liste schicken", "Ich", "Freitag", [
        "Aufnehmende", "Aufzeichnender", "der Aufzeichnende", "die aufnehmende Person",
        "die Person, die die Aufnahme gemacht hat", "die Person, die aufgenommen hat",
        "Person, die das Meeting aufgezeichnet hat", "derjenige, der die Besprechung aufgenommen hat",
    ]),
    "fr": ("Envoyer la liste", "moi", "vendredi", [
        "la personne qui a enregistré", "la personne qui a enregistré la réunion", "celui qui a enregistré",
        "celle qui a fait l'enregistrement", "la personne ayant enregistré l’appel",
    ]),
    "nl": ("Lijst sturen", "Ik", "vrijdag", [
        "degene die heeft opgenomen", "de persoon die de vergadering heeft opgenomen",
        "de gebruiker die de opname maakte", "de persoon die het gesprek opnam",
    ]),
}


@pytest.mark.parametrize("language", LANGUAGES)
def test_the_one_who_recorded_is_the_user(language):
    task, me, day, notes = LANGUAGES[language]
    for note in [*notes, "me", "«me»", '"me"', "„me“", "**me**"]:
        who = f"{me} ({note})"
        for line in (
            f"{task} - {who} - {day}", f"{task} – {who} ({day})", f"{task} ({who}, {day})",
            f"{task} ({who} - {day})",
            f"{who}: {task} - {day}", f"{who} - {task} - {day}",
        ):
            found = read(line)
            assert (found[0], ME.person(found[1] or ""), found[2]) == (task, "Mona", day), line
        assert ME.person(read(f"{task} - {who}")[1]) == "Mona", who


@pytest.mark.parametrize("who", [
    "me (or Kari)", "me (unclear)", "me (Kari)", "me (not the recorder)", "me (the recorder or Kari)",
    "me (the one who recorded?)", "Jeg (eller den som tok opp)", "me (sales)", "Kari (unclear)", "Kari (me)",
    "home (me)", "Kari (the recorder)", "me (Meg)", "EG (møteopptaker)", "EG (me)", "Meg (the user)",
    "Jeg (brukeren)", "ich (der es gemacht hat)", "Jeg (den som tok opp det)",
])
def test_another_note_is_still_unsure(who):
    assert read(f"Send the list - {who} - Friday") == ("Send the list", None, "Friday")
    assert read(f"Send the list - {who} - Friday", version=3) == ("Send the list", None, "Friday")


def test_the_version_before_did_not_know_it():
    assert read("Send the list - me (the recorder) - Friday", version=3) == ("Send the list", None, "Friday")


@pytest.mark.parametrize("task", [
    "Book a demo with Meg (the recorder)", "Bestill demo hos EG (møteopptaker)",
    "Interview Kari, Meg (opptakeren)",
    "Ask me (the recorder) for the list", "Call Kari (me (the recorder)) today",
])
def test_what_is_no_owner_keeps_its_words(conn, task):
    assert read(f"{task} - Lena - Friday") == (task, "Lena", "Friday")
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api").id
    summarize(conn, meeting, f"## Tiltak\n- {task} - Lena - Friday")
    assert store.list_action_items(conn, meeting_id=meeting)[0].task == task


def test_it_can_stand_over_the_items_and_in_a_table():
    over = "## Tiltak\n### Jeg (møteopptaker)\n- Send listen\n- Book rommet - Lena - fredag"
    assert [i.owner for i in action_items.extract(over, THURSDAY, KNOWN).items] == ["Jeg", "Lena"]
    table = "## Tiltak\n| Oppgave | Ansvarlig | Frist |\n|---|---|---|\n| Send listen | Jeg («me») | fredag |"
    item, = action_items.extract(table, THURSDAY, KNOWN).items
    assert (item.task, item.owner, item.due_text) == ("Send listen", "Jeg", "fredag")


def test_a_long_row_of_brackets_is_read_at_once():
    started = time.perf_counter()
    read("Send " + "me (the " * 20_000 + "- Lena - Friday")
    assert time.perf_counter() - started < 1


BODIES = {
    "line": "## Tiltak\n- Send listen - {} - fredag\n- Book rommet - Lena - fredag",
    "label": "## Tiltak\n### {}\n- Send listen\n- Book rommet",
    "table": "## Tiltak\n| Oppgave | Ansvarlig | Frist |\n|---|---|---|\n| Send listen | {} | fredag |",
}


@pytest.mark.parametrize("body", BODIES.values(), ids=BODIES)
def test_the_list_says_all_and_a_tick_stays_when_the_summary_is_made_again(conn, body):
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api").id
    one = body.format("Jeg (møteopptaker)")
    summary = summarize(conn, meeting, one)
    assert store.listed_lines(conn, summary) == [(0, len(one.splitlines()))]
    first = min(store.list_action_items(conn, meeting_id=meeting), key=lambda item: item.position)
    assert first.owner == "Jeg"
    store.update_action_item(conn, meeting, first.id, done=True)
    for again in (
        "Jeg", "Jeg («me»)", "**Jeg** (den som tok opp møtet)", "Jeg (den, der optog mødet)",
        "Ich (die Person, die aufgenommen hat)",
    ):
        summarize(conn, meeting, body.format(again))
        now = store.list_action_items(conn, meeting_id=meeting)
        assert [item.id for item in now if item.done] == [first.id], again


def test_a_tick_stays_with_the_user_when_two_have_the_same_task(conn):
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api").id
    body = "## Tiltak\n### {}\n- Send listen\n### {}\n- Send listen"
    summarize(conn, meeting, body.format("Jeg (møteopptaker)", "Lena"))
    mine, = (i for i in store.list_action_items(conn, meeting_id=meeting) if i.owner == "Jeg")
    store.update_action_item(conn, meeting, mine.id, done=True)
    summarize(conn, meeting, body.format("Ola", "Jeg"))
    done = [i.owner for i in store.list_action_items(conn, meeting_id=meeting) if i.done and i.in_summary]
    assert done == ["Jeg"]


@pytest.mark.parametrize("who", [
    "Jeg (møteopptaker)", "**Jeg** (møteopptaker)", "Jeg (den, der optog mødet)", "Jag (mötesinspelaren)",
    "Ich (die Person, die aufgenommen hat)", "Meg (opptakeren)",
])
@pytest.mark.parametrize("line", [
    "Send it - {}", "Send it - {} - Friday", "{}: Send it", "Send it ({}, Friday)", "Send it ({} - Friday)",
    "[ ] {}: Send it - Friday", "[ ] {} - Send it",
])
def test_an_older_meeting_gets_it_right_and_shows_it_once(conn, who, line):
    body = f"## Action items\n- {line.format(who)}"
    meeting = meeting_as_left_by(3, conn, body)
    before, = store.list_action_items(conn, meeting_id=meeting)
    assert before.owner is None
    store.update_action_item(conn, meeting, before.id, done=True)
    store.backfill_action_items(conn)
    now, = store.list_action_items(conn, meeting_id=meeting)
    assert (now.id, now.done, now.task) == (before.id, True, "Send it")
    assert ME.person(now.owner) == "Mona"
    summary, = store.list_summaries(conn, meeting)
    assert store.listed_lines(conn, summary) == [(0, 2)]


def test_an_older_table_with_numbers_shows_once(conn):
    body = "## Action items\n| # | Owner | Task |\n|---|---|---|\n| 1 | Jeg (møteopptaker) | Send it |"
    meeting = meeting_as_left_by(3, conn, body)
    store.backfill_action_items(conn)
    item, = store.list_action_items(conn, meeting_id=meeting)
    assert (ME.person(item.owner), item.task) == ("Mona", "Send it")
    summary, = store.list_summaries(conn, meeting)
    assert store.listed_lines(conn, summary) == [(0, 4)]

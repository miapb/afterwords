""" "Send the offer - Lena (Friday)": the deadline can stand in brackets after who it is for."""

import json
from datetime import date

import pytest

from fakes import assert_keeps_pace, make_deps
from meetingnotes import store
from meetingnotes.core import action_items
from meetingnotes.db.connection import connect

THURSDAY = date(2026, 12, 17)
KNOWN = action_items.name_starts({"Lena Vik", "Ola"})


def read(line: str, people: frozenset[str] = KNOWN, heading: str = "Action items") -> tuple:
    item, = action_items.extract(f"## {heading}\n- {line}", THURSDAY, people).items
    return item.task, item.owner, item.due_text, item.due.date


# The heading, the task, a day in words with its date, the label for a deadline, and "me".
LANGUAGES = {
    "en": ("Action items", "Print the new price labels", "Friday", "deadline", "me"),
    "nb": ("Oppgaver", "Skriv ut de nye prislappene", "fredag", "frist", "meg"),
    "nn": ("Oppgåver", "Skriv ut dei nye prislappane", "fredag", "frist", "eg"),
    "sv": ("Åtgärder", "Skriv ut de nya prislapparna", "fredag", "deadline", "mig"),
    "da": ("Opgaver", "Print de nye prisskilte", "fredag", "frist", "mig"),
    "de": ("Aufgaben", "Die neuen Preisschilder drucken", "Freitag", "Frist", "mich"),
    "fr": ("Tâches", "Imprimer les nouvelles étiquettes", "vendredi", "échéance", "moi"),
    "nl": ("Actiepunten", "De nieuwe prijskaartjes printen", "vrijdag", "deadline", "mij"),
}


@pytest.mark.parametrize("people", [KNOWN, frozenset()], ids=["known", "unknown"])
@pytest.mark.parametrize("dash", ["-", "–", "—"])
@pytest.mark.parametrize("language", LANGUAGES)
def test_the_day_in_brackets_is_the_deadline(language, dash, people):
    heading, task, day, label, me = LANGUAGES[language]
    friday = date(2026, 12, 18)
    for who in ("Lena", "Lena Vik", me, "Speaker 2"):
        for inside in (day, f"{label}: {day}"):
            assert read(f"{task} {dash} {who} ({inside})", people, heading) == (task, who, day, friday)


@pytest.mark.parametrize("line, owner, due", [
    ("Print it - Lena (by Friday)", "Lena", "by Friday"),
    ("Print it - Lena (18 December).", "Lena", "18 December"),
    ("Print it - Lena (Friday, 18 December)", "Lena", "Friday, 18 December"),
    ("Print it - Lena (next week)", "Lena", "next week"),
    ("Print it - Lena (deadline: when Ola has seen it)", "Lena", "when Ola has seen it"),
    ("Print it - Lena (deadline: not stated)", "Lena", None),
    ("Print it - Owner: Lena (Friday)", "Lena", "Friday"),
    ("Print it - Lena (Friday) - not stated", "Lena", "Friday"),
    ("Print it - Lena and Ola (Friday)", "Lena and Ola", "Friday"),
])
def test_other_words_for_who_and_when(line, owner, due):
    assert read(line)[:3] == ("Print it", owner, due)


@pytest.mark.parametrize("line", [
    "Print it - Lena (unclear)",
    "Print it - me (or Lena)",
    "Print it - Lena (Ola)",
    "Print it - Lena (not stated)",
    "Print it - Lena (sales)",
    "Print it - Lena (Friday?)",
    "Print it - Lena or Ola (Friday)",
    "Print it - Lena (3 days)",
    # A month and a name.
    "Print it - Lena (May)",
    # The app knows no Ida, and Testing could be a name too.
    "Ida - Testing (Friday)",
    "Print it - in the shop (Friday)",
])
def test_nobody_is_named_when_it_is_not_sure(line):
    assert read(line) == (line, None, None, None)


def test_the_day_that_stands_in_its_own_place_counts():
    line = "Print it - Lena (Friday) - 21 December"
    assert read(line) == ("Print it", None, "21 December", date(2026, 12, 21))


@pytest.mark.parametrize("line, wanted", [
    ("Send it - Ola - Tomorrow (Friday)", ("Send it", "Ola", "Tomorrow (Friday)")),
    ("Send it - Ola - Fri (18 December)", ("Send it", "Ola", "Fri (18 December)")),
    ("Send it - Ola - EOD (Friday)", ("Send it", "Ola", "EOD (Friday)")),
    ("Send it - Ola - By Friday (18 December)", ("Send it", "Ola", "By Friday (18 December)")),
    ("Send it - Ida - Tomorrow (Friday)", ("Send it", "Ida", "Tomorrow (Friday)")),
    ("Skicka den - Ola - Bis Freitag (18. Dezember)", ("Skicka den", "Ola", "Bis Freitag (18. Dezember)")),
    ("Send it - Tomorrow (Friday)", ("Send it", None, "Tomorrow (Friday)")),
    ("Send it - Next Friday (18 December)", ("Send it - Next Friday (18 December)", None, None)),
    ("Send it - Neste Fredag (18. desember)", ("Send it - Neste Fredag (18. desember)", None, None)),
    ("Send it - Nästa Fredag (18 december)", ("Send it - Nästa Fredag (18 december)", None, None)),
    ("Send it - Næste Fredag (18. december)", ("Send it - Næste Fredag (18. december)", None, None)),
    ("Send it - Nächsten Freitag (18. Dezember)", ("Send it - Nächsten Freitag (18. Dezember)", None, None)),
    ("Send it - EOD (Friday)", ("Send it", None, "EOD (Friday)")),
    ("Send it - Next Fri (18 December)", ("Send it - Next Fri (18 December)", None, None)),
    ("Senden - Mitte Januar (15. Januar)", ("Senden - Mitte Januar (15. Januar)", None, None)),
    ("Send it - Juni (18. juni)", ("Send it - Juni (18. juni)", None, None)),
    ("Envoyer - Vendredi (18 décembre)", ("Envoyer", None, "Vendredi (18 décembre)")),
    ("Envoyer - Demain (vendredi)", ("Envoyer", None, "Demain (vendredi)")),
    ("Sturen - Volgende Vrijdag (18 december)", ("Sturen - Volgende Vrijdag (18 december)", None, None)),
    ("Sturen - Morgen (vrijdag)", ("Sturen", None, "Morgen (vrijdag)")),
    ("Send it - Fri (18 December)", ("Send it - Fri (18 December)", None, None)),
])
def test_a_day_with_its_date_is_nobody(line, wanted):
    assert read(line)[:3] == wanted


@pytest.mark.parametrize("line, wanted", [
    ("Speaker 2: book the room - Oslo (Friday)", ("book the room - Oslo (Friday)", "Speaker 2", None)),
    ("Ola sends the list - Oslo (Friday)", ("Ola sends the list - Oslo (Friday)", "Ola", None)),
    ("Send the offer - Ola - Lena (Friday)", ("Send the offer", "Ola", "Lena (Friday)")),
])
def test_an_owner_that_the_line_names_already_stays(line, wanted):
    assert read(line)[:3] == wanted


@pytest.mark.parametrize("label", ["Speaker 2", "Ola", "Ida"])
def test_the_label_over_a_line_goes_before_a_name_the_app_does_not_know(label):
    lines = "- Book the meeting room - Oslo (Friday)\n- Order the food - Lena (Friday)"
    room, food = action_items.extract(f"## Action items\n### {label}\n{lines}", THURSDAY, KNOWN).items
    assert room.owner == (None if label == "Ida" else label)
    assert (food.task, food.owner, food.due_text) == ("Order the food", "Lena", "Friday")


@pytest.mark.parametrize("label", ["Other", "Next week"])
def test_a_label_that_is_nobody_does_not_stand_in_the_way(label):
    body = f"## Action items\n### {label}\n- Print it - Ida (Friday)"
    item, = action_items.extract(body, THURSDAY, KNOWN).items
    assert (item.task, item.owner, item.due_text) == ("Print it", "Ida", "Friday")


def test_who_comes_first_when_the_app_knows_them():
    assert read("Ola - Testing (Friday)")[:3] == ("Testing", "Ola", "Friday")


@pytest.mark.parametrize("line", [
    "Send the invitation - Lena (deadline: Friday, owner: Ola)",
    "Print it - Lena (deadline: when everybody in the shop has read it twice)",
    "Budget - Print it - Ida (Friday)",
    "Ida og Jonas - Testing (Friday)",
    "Ida/Jonas - Testing (Friday)",
    "Jonas - Testing (Friday)",
])
def test_a_line_that_says_more_stays_as_it_is(line):
    assert read(line) == (line, None, None, None)


@pytest.mark.parametrize("head, row, wanted", [
    ("| Task | Owner | Deadline |\n|---|---|---|", "| Print it | Lena (Friday) | |", ("Lena", "Friday")),
    ("| Task | Owner |\n|---|---|", "| Print it | Lena (deadline: Friday) |", ("Lena", "Friday")),
    ("| Task | Owner | Deadline |\n|---|---|---|", "| Print it | Lena (Friday) | Monday |", (None, "Monday")),
    ("| Task | Owner | Deadline |\n|---|---|---|", "| Print it | Lena (unclear) | |", (None, None)),
    ("| Task | Owner | Deadline |\n|---|---|---|", "| Print it | Ola - Lena (Friday) | |", (None, None)),
    ("| Task | Owner | Deadline |\n|---|---|---|", "| Print it | Lena (Friday) - Ola | |", (None, None)),
])
def test_a_table_is_read_the_same_way(head, row, wanted):
    item, = action_items.extract(f"## Action items\n{head}\n{row}", THURSDAY).items
    assert (item.task, item.owner, item.due_text) == ("Print it", *wanted)


@pytest.mark.parametrize("line, times", [
    (lambda n: "a - " * n, 20_000),
    (lambda n: "a (" * n, 20_000),
    (lambda n: "- Lena " * n + "(Friday)", 20_000),
    (lambda n: "a" * n + " - Lena (Friday", 100_000),
], ids=range(4))
def test_a_long_line_does_not_hold_up_the_app(line, times):
    assert_keeps_pace(lambda n: action_items.extract(f"## Action items\n- {line(n)}", THURSDAY, KNOWN), times)


@pytest.fixture
def conn(tmp_path, monkeypatch):
    conn = connect(make_deps(tmp_path, monkeypatch).db_path)
    yield conn
    conn.close()


BODY = "## Action items\n- Print the labels – Lena (Friday)\n- Call Berg – Lena (deadline: Monday)\n- Wash up"
TABLE = "| Task | Owner | Deadline |\n|---|---|---|\n| Print the labels | Lena (deadline: Friday) | |"


@pytest.mark.parametrize("body", [
    BODY, f"## Action items\n{TABLE}", "## Action items\n- Print it - Lena (deadline: Friday) - not stated",
])
def test_the_list_says_all_that_the_summary_says(conn, body):
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api").id
    summary = store.add_summary(
        conn, meeting, engine="claude_api", model="m", template_id=None, body_markdown=body
    )
    assert store.listed_lines(conn, summary) == [(0, len(body.splitlines()))]


@pytest.mark.parametrize("version", [1, 2, 3])
def test_older_meetings_get_it_right_and_keep_their_ticks(conn, version):
    meeting = store.create_notes_meeting(
        conn, title="Sync", space="work", engine="claude_api", started_at="2026-12-17T12:00:00+00:00"
    ).id
    summary = store.add_summary(
        conn, meeting, engine="claude_api", model="m", template_id=None, body_markdown=BODY
    )
    # As an earlier version of the app left them: each line is all task.
    then = action_items.extract(BODY, THURSDAY, version=version).items
    assert [(item.task, item.owner) for item in then][:2] == [
        ("Print the labels – Lena (Friday)", None), ("Call Berg – Lena (deadline: Monday)", None),
    ]
    conn.execute("DELETE FROM action_items WHERE meeting_id = ?", (meeting,))
    for item in then:
        conn.execute(
            "INSERT INTO action_items (meeting_id, position, task, source, summary_id, match_key, read_from,"
            " in_summary, created_at, updated_at) VALUES (?, ?, ?, 'summary', ?, ?, ?, 1, 'x', 'x')",
            (meeting, item.line, item.task, summary.id, action_items.match_key(item.task),
             item.read_from if version == 3 else None),
        )
    conn.execute(
        "UPDATE action_item_runs SET words = ?, listed_lines = ? WHERE meeting_id = ?",
        (version, json.dumps([]), meeting),
    )
    first = store.list_action_items(conn, meeting_id=meeting)[0]
    store.update_action_item(conn, meeting, first.id, done=True)
    store.backfill_action_items(conn)
    listed = sorted(store.list_action_items(conn, meeting_id=meeting), key=lambda item: item.position)
    assert [(item.task, item.owner, item.due_text, item.done) for item in listed] == [
        ("Print the labels", "Lena", "Friday", listed[0].id == first.id),
        ("Call Berg", "Lena", "Monday", listed[1].id == first.id),
        ("Wash up", None, None, listed[2].id == first.id),
    ]
    assert sum(item.done for item in listed) == 1

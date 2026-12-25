"""Action items and decisions in summaries written in other languages than English and Norwegian."""

from datetime import date

import pytest

from fakes import make_deps
from meetingnotes import store
from meetingnotes.core.action_items import extract, is_none_line, parse_due
from meetingnotes.core.code_match import section_kind
from meetingnotes.core.decisions import extract as decisions
from meetingnotes.core.speaker_names import SpeakerNames
from meetingnotes.core.summary_words import DANISH, GERMAN, LANGUAGES, SWEDISH, numbered
from meetingnotes.db.connection import connect
from test_action_items import items
from test_api import client_for
from test_compare import database_at

# A Thursday.
DAY = date(2026, 12, 3)

SUMMARIES = {
    "de": """## Zusammenfassung
Der Start wurde verschoben.

## Entscheidungen
- Der Start wird auf den 26. Januar verschoben.

## Aufgaben
- Den Anbieter anrufen - Lena - morgen
- **Zahlen** schicken – ich – bis Freitag
- Unterlagen vorbereiten - Verantwortlich: Jonas - Frist: Ende des Monats
- Einladungen verschicken - nicht angegeben - nicht angegeben

## Offene Fragen
- Was kosten die Lizenzen?
""",
    "sv": """## Sammanfattning
Lanseringen flyttas.

## Beslut
- Lanseringen flyttas till den 26 januari.

## Åtgärder
- Ringa leverantören - Lena - i morgon
- **Siffror** skickas – jag – senast fredag
- Förbereda materialet - Ansvarig: Jonas - Deadline: slutet av månaden
- Skicka inbjudningar - ej angivet - ej angivet

## Öppna frågor
- Vad kostar licenserna?
""",
    "da": """## Resumé
Lanceringen flyttes.

## Beslutninger
- Lanceringen flyttes til den 26. januar.

## Opgaver
- Ringe til leverandøren - Lena - i morgen
- **Tallet** sendes – jeg – senest fredag
- Forberede materialet - Ansvarlig: Jonas - Frist: udgangen af måneden
- Sende invitationer - ikke angivet - ikke angivet

## Åbne spørgsmål
- Hvad koster licenserne?
""",
}


@pytest.mark.parametrize("language", SUMMARIES)
def test_action_items_and_decisions_are_found_with_owner_and_deadline(language):
    summary = SUMMARIES[language]
    found = extract(summary, DAY)
    assert [(i.owner, i.due.date) for i in found.items] == [
        ("Lena", date(2026, 12, 4)),
        ({"de": "ich", "sv": "jag", "da": "jeg"}[language], date(2026, 12, 4)),
        ("Jonas", date(2026, 12, 31)),
        (None, None),
    ]
    assert found.items[3].due_text is None
    # Only the action items: the open questions after them are not tasks, and the list can stand in.
    lines = summary.splitlines()
    ((start, end),) = found.whole_sections
    assert end - start == 6 and lines[end].startswith("## ")
    assert [d.text for d in decisions(summary)] == [lines[4].removeprefix("- ")]


def test_the_person_who_recorded_is_named_in_each_language():
    names = SpeakerNames({}, me="Kari")
    assert {names.person(word) for word in ("ich", "Ich", "jag", "mig", "jeg", "Jeg", "me")} == {"Kari"}
    # Someone can be called Jag or Mig.
    assert [names.person(name) for name in ("Lena", "Jag", "Mig")] == ["Lena", "Jag", "Mig"]


@pytest.mark.parametrize("words", LANGUAGES, ids=("en", "no", "sv", "da", "de"))
def test_every_heading_of_a_language_is_known_as_what_it_is(words):
    for kind in ("action", "decision", "question", "topic", "other"):
        for name in words.listed(kind):
            assert section_kind(name) == (None if kind == "other" else kind), name
    assert len(words.listed("months")) == 12 and len(words.listed("weekdays")) == 7


def test_a_word_means_the_same_in_every_language_that_has_it():
    for field in ("months", "weekdays", "numbers"):
        known = numbered(field)
        for words in LANGUAGES:
            for number, names in enumerate(words.listed(field)):
                assert all(known[name] == number for name in names.split()), (field, names)
    days: dict[str, str] = {}
    for words in LANGUAGES:
        for field in ("today", "tomorrow", "day_after_tomorrow"):
            for name in words.listed(field):
                assert days.setdefault(name, field) == field, name


@pytest.mark.parametrize("words", (SWEDISH, DANISH, GERMAN), ids=("sv", "da", "de"))
def test_words_for_nothing_are_no_owner_no_deadline_and_no_task(words):
    for missing in words.listed("missing"):
        summary = f"## Action items\n- Do TASK-A - {missing} - {missing}\n"
        assert [(i.owner, i.due_text) for i in extract(summary, DAY).items] == [(None, None)], missing


@pytest.mark.parametrize(
    "line",
    [
        "Keine.", "Nichts zu tun", "Keine weiteren Schritte", "Inget att göra", "Intet at gøre",
        "Keine Aufgaben", "Keine Aufgaben vereinbart.", "Es wurden keine Aufgaben vereinbart.",
        "Es wurden keine Entscheidungen getroffen.", "Keine Beschlüsse gefasst", "Nicht angegeben",
        "Inga.", "Inga åtgärder", "Inga beslut fattades.", "Inga uppgifter bestämdes", "Ej angivet",
        "Ingen.", "Ingen opgaver", "Ingen handlingspunkter blev aftalt.", "Ingen beslutninger blev truffet",
        "Ikke angivet",
    ],
)
def test_a_line_that_says_there_are_none_gives_none(line):
    assert is_none_line(line)
    assert extract(f"## Aufgaben\n- {line}\n", DAY).items == []
    assert decisions(f"## Beslut\n- {line}\n") == []


def test_a_topic_about_a_sales_campaign_is_not_a_list_of_tasks():
    assert extract("## Themen\n### Aktionen\n- Der Rabatt läuft bis Ostern.\n", DAY).items == []


def test_a_task_that_starts_like_none_is_still_a_task():
    for line in ("Keine neuen Lizenzen kaufen", "Inga nya licenser köps", "Ingen nye licenser købes"):
        assert [i.task for i in extract(f"## Aufgaben\n- {line}\n", DAY).items] == [line]


@pytest.mark.parametrize(
    "text, day, approximate",
    [
        ("5. Dezember", date(2026, 12, 5), False),
        ("bis zum 5. Dezember 2027", date(2027, 12, 5), False),
        ("Freitag, den 8. Januar", date(2027, 1, 8), False),
        ("am 15. März", date(2027, 3, 15), False),
        ("heute", date(2026, 12, 3), False),
        ("bis morgen", date(2026, 12, 4), False),
        ("übermorgen", date(2026, 12, 5), False),
        ("bis spätestens Freitag", date(2026, 12, 4), True),
        ("kommenden Montag", date(2026, 12, 7), True),
        ("diese Woche", date(2026, 12, 4), True),
        ("Ende der Woche", date(2026, 12, 4), True),
        ("in dieser Woche", date(2026, 12, 4), True),
        ("nächste Woche", date(2026, 12, 11), True),
        ("in der nächsten Woche", date(2026, 12, 11), True),
        ("bis Ende nächster Woche", date(2026, 12, 11), True),
        ("in zwei Wochen", date(2026, 12, 17), True),
        ("innerhalb von 3 Tagen", date(2026, 12, 6), True),
        ("innerhalb einer Woche", date(2026, 12, 10), True),
        ("bis Ende des Monats", date(2026, 12, 31), True),
        ("den 26:e januari", date(2027, 1, 26), False),
        ("fredag den 8 januari", date(2027, 1, 8), False),
        ("senast 5 december", date(2026, 12, 5), False),
        ("i övermorgon", date(2026, 12, 5), False),
        ("på måndag", date(2026, 12, 7), True),
        ("den här veckan", date(2026, 12, 4), True),
        ("i slutet av nästa vecka", date(2026, 12, 11), True),
        ("om två veckor", date(2026, 12, 17), True),
        ("i slutet av månaden", date(2026, 12, 31), True),
        ("15. marts", date(2027, 3, 15), False),
        ("fredag den 8. januar", date(2027, 1, 8), False),
        ("inden på mandag", date(2026, 12, 7), True),
        ("i denne uge", date(2026, 12, 4), True),
        ("i næste uge", date(2026, 12, 11), True),
        ("inden for to uger", date(2026, 12, 17), True),
        ("inden udgangen af måneden", date(2026, 12, 31), True),
    ],
)
def test_deadlines_that_are_clear(text, day, approximate):
    due = parse_due(text, DAY)
    assert (due.date, due.approximate) == (day, approximate)


@pytest.mark.parametrize("text", ["bald", "nächsten Freitag", "nästa fredag", "næste fredag"])
def test_deadlines_that_are_not_clear_get_no_date(text):
    assert parse_due(text, DAY).date is None


def test_a_table_and_labels_in_brackets():
    table = "## Maßnahmen\n| Aufgabe | Verantwortlich | Frist |\n|---|---|---|\n| Testen | Lena | Freitag |\n"
    labelled = "## Åtgärder\n- Testa (ansvarig: Lena, deadline: fredag)\n"
    for summary in (table, labelled):
        ((owner, due),) = [(i.owner, i.due.date) for i in extract(summary, DAY).items]
        assert (owner, due) == ("Lena", date(2026, 12, 4))


def test_group_labels():
    summary = (
        "## Aufgaben\n### Lena\n- Testen\n### Sonstiges\n- Aufräumen\n### Nach dem Start\n- Messen\n"
        "### Till\n- Planen\n### Till nästa möte\n- Läsa\n"
    )
    assert [i.owner for i in extract(summary, DAY).items] == ["Lena", None, None, "Till", None]


def test_an_unsure_owner_is_no_owner():
    for owner in ("vermutlich Lena", "Lena oder Jonas", "kanske Lena", "Lena eller Jonas", "måske Lena"):
        assert extract(f"## Aufgaben\n- Testen - {owner} - Freitag\n", DAY).items[0].owner is None, owner


def test_words_that_are_first_names_too_stay_owners():
    # As a label over a group, "Andra" and "Alla" are "Others" and "Everyone"; the section stays shown then.
    for name in ("Inga", "Till", "Andra", "Alla", "Mai", "Ab"):
        assert extract(f"## Aufgaben\n- Testen - {name} - Freitag\n", DAY).items[0].owner == name
    for name in ("Inga", "Till", "Till Berg", "Mai", "Ab"):
        assert extract(f"## Aufgaben\n### {name}\n- Testen\n", DAY).items[0].owner == name


# Summaries from before the app knew these words

KNOWN_BEFORE = """action items | action points | actions | tasks | todo | to do | to-dos | todos |
    next steps | follow up | follow-up | follow ups | tiltak | oppgaver | aksjonspunkter |
    handlingspunkter | aksjoner | oppfølging | oppfølgingspunkter | neste steg | gjøremål |
    oppgaveliste"""


# 30 is version 0.3.1, and 33 the trial of 0.4.
@pytest.mark.parametrize("version", [30, 33])
def test_older_summaries_are_looked_through_once_more_for_what_was_not_known(tmp_path, monkeypatch, version):
    deps = make_deps(tmp_path, monkeypatch)
    old = database_at(deps.db_path, monkeypatch, version)

    def add(meeting_id: int, body: str) -> None:
        old.execute(
            "INSERT INTO meetings (id, title, started_at, space, status, engine)"
            " VALUES (?, 'Old', '2026-12-03T12:00:00+00:00', 'work', 'done', 'claude_api')",
            (meeting_id,),
        )
        old.execute(
            "INSERT INTO summaries (id, meeting_id, engine, model, template_id, body_markdown, created_at)"
            " VALUES (?, ?, 'claude_api', 'm', NULL, ?, '2026-12-03T13:00:00+00:00')",
            (meeting_id, meeting_id, body),
        )
        old.execute(
            "INSERT INTO action_item_runs (meeting_id, summary_id, extracted_at) VALUES (?, ?, 't')",
            (meeting_id, meeting_id),
        )

    def add_item(item_id: int, meeting_id: int, task: str, source: str, done: int) -> None:
        old.execute(
            "INSERT INTO action_items (id, meeting_id, position, task, owner, done, source, summary_id,"
            " match_key, in_summary, created_at, updated_at)"
            " VALUES (?, ?, 0, ?, 'Lena', ?, ?, ?, ?, ?, ?, ?)",
            (item_id, meeting_id, task, done, source, meeting_id if source == "summary" else None,
             task.lower() if source == "summary" else "", int(source == "summary"), DAY.isoformat(),
             DAY.isoformat()),
        )

    # Not known before, one with words in its text that were headings then.
    add(1, "## Aufgaben\n- Testen - Lena - Freitag\n- Follow-up planen - Lena - Freitag\n")
    add(2, "## To-do-Liste\n- Testen - Lena - Freitag\n")
    add(3, "## Action items\n| Aufgabe | Wer | Frist |\n|---|---|---|\n| Testen | Lena | Freitag |\n")
    # The person wrote one of the two themselves, because the tab was empty.
    add(4, "## Opgaver\n- Teste - Lene - fredag\n- Rydde - Lene - fredag\n")
    add_item(1, 4, "Teste", "manual", 0)
    # One section of each kind: what was deleted from the first stays away, and the ticked one is kept.
    add(5, "## Next steps\n- Gone - me - Friday\n- Merket - me - Friday\n## Åtgärder\n- Ny - Lena - fredag\n")
    add_item(2, 5, "Merket", "summary", 1)
    # A ticked one from an earlier summary, that this one has too.
    add(6, "## Uppgifter\n- Testa - Lena - fredag\n")
    add_item(3, 6, "Testa", "summary", 1)
    old.execute("UPDATE action_items SET in_summary = 0 WHERE id = 3")
    # The bullet was read and then deleted, the table was not read.
    # Neither of these was found, because of the line's shape and "due date".
    lines = "Send it (owner: Lena, due date: Friday)\n\nTesten (Verantwortlich: Lena, Frist: Freitag)"
    add(8, f"## Action items\n{lines}\n")
    table = "| Aufgabe | Wer |\n|---|---|\n| Neu | Lena |\n"
    add(7, f"## Action items\n### Aufgaben\n- Weg - Lena - Freitag\n\n{table}")
    # Everything in these was found, and then deleted by the person. Names that were not known before were
    # labels over a part of the section, or lines of it.
    known = [f"## {' '.join(name.split()).capitalize()}" for name in KNOWN_BEFORE.split("|")]
    known += [
        "## Action items\n### Aufgaben", "## Oppgaver\n### Handlinger", "## Action items\n**To-do**",
        "**Action items**\nTo-do:", "# Follow up\n## Zusammenfassung\nText.\n## Aufgaben",
        # The same tasks in both.
        "## Next steps\n- Planen - me - Friday\n- Testen (Verantwortlich: Lena, Frist: Freitag)\n## Aufgaben",
    ]
    deleted = "- Testen (Verantwortlich: Lena, Frist: Freitag)\n- Planen - Lena - Freitag\n"
    for meeting_id, heading in enumerate(known, start=10):
        add(meeting_id, f"{heading}\n{deleted}")
    before = {row[0]: tuple(row) for row in old.execute("SELECT * FROM action_items")}
    old.close()

    conn = connect(deps.db_path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 34
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert store.backfill_action_items(conn) == 8 + len(known)
    assert store.backfill_action_items(conn) == 0
    conn.close()

    with client_for(deps) as client:
        found = {}
        for item in client.get("/action-items").json():
            found.setdefault(item["meeting_id"], set()).add((item["task"], item["source"], item["done"]))
        # The interface leaves a section out of the summary only when its items are in the list.
        sections = {n: client.get(f"/meetings/{n}").json()["summary"] for n in range(1, 9)}
    assert found == {
        1: {("Testen", "summary", False), ("Follow-up planen", "summary", False)},
        2: {("Testen", "summary", False)},
        3: {("Testen", "summary", False)},
        4: {("Teste", "manual", False), ("Rydde", "summary", False)},
        5: {("Merket", "summary", True), ("Ny", "summary", False)},
        6: {("Testa", "summary", True)},
        7: {("Neu", "summary", False)},
        8: {("Send it", "summary", False), ("Testen", "summary", False)},
    }
    assert all(section["action_item_lines"] for section in sections.values())

    conn = connect(deps.db_path)
    rows = {row["id"]: tuple(row) for row in conn.execute("SELECT * FROM action_items")}
    assert conn.execute("SELECT in_summary FROM action_items WHERE id = 3").fetchone()[0] == 1
    assert {key: rows[key] for key in before if key != 3} == {key: before[key] for key in before if key != 3}
    conn.close()


def test_a_section_stays_shown_until_its_items_are_in_the_list(tmp_path, monkeypatch):
    conn = connect(make_deps(tmp_path, monkeypatch).db_path)
    meeting = store.create_notes_meeting(
        conn, title="Sync", space="work", engine="claude_api", started_at="2026-12-03T12:00:00+00:00"
    )
    body = "## Aufgaben\n- Testen - Lena - Freitag\n"
    summary = store.add_summary(
        conn, meeting.id, engine="e", model="m", template_id=None, body_markdown=body
    )
    assert store.action_items_taken_from(conn, meeting.id) == summary.id
    conn.execute("UPDATE action_item_runs SET words = 1")
    assert store.action_items_taken_from(conn, meeting.id) is None
    # Another summary than the one that was read is not this one's work.
    assert not store.add_unread_action_items(conn, meeting.id, summary.id + 1, body)
    assert store.add_unread_action_items(conn, meeting.id, summary.id, body)
    assert not store.add_unread_action_items(conn, meeting.id, summary.id, body)
    assert store.action_items_taken_from(conn, meeting.id) == summary.id
    assert len(items(conn, meeting.id)) == 1
    conn.close()

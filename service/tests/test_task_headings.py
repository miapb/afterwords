"""Action items under other names for them, such as "Tâches à accomplir", and a name with a note after it."""

from datetime import date

import pytest

from fakes import assert_keeps_pace, make_deps
from meetingnotes import store
from meetingnotes.core import action_items
from meetingnotes.core.action_items import extract, is_none_line
from meetingnotes.core.summary_lines import section_kind
from meetingnotes.db.connection import connect
from test_action_items import left_out
from test_first_me import listed, meeting_as_left_by

DAY = date(2026, 12, 17)
KNOWN = action_items.name_starts({"Kari", "Lena Berg"})

HEADINGS = {
    "en": [
        "Tasks to complete", "Assigned tasks", "Agreed actions", "Next actions", "Follow-up actions",
        "Tasks and owners", "To-do list", "Open action items",
    ],
    "nb": [
        "Oppgaver å gjøre", "Oppgaver som skal gjøres", "Avtalte oppgaver", "Oppgaver og ansvar",
        "Fordelte oppgaver", "Oppgavefordeling", "Neste steg og oppgaver", "Kommende oppgaver",
    ],
    "nn": [
        "Oppgåver å gjere", "Oppgåver som skal gjerast", "Avtalte oppgåver", "Oppgåver og ansvar",
        "Fordelte oppgåver", "Oppgåvefordeling", "Neste steg og oppgåver", "Komande oppgåver",
    ],
    "sv": [
        "Uppgifter att göra", "Uppgifter som ska göras", "Överenskomna uppgifter", "Uppgifter och ansvar",
        "Fördelade uppgifter", "Uppgiftsfördelning", "Nästa steg och uppgifter", "Kommande uppgifter",
    ],
    "da": [
        "Opgaver at udføre", "Opgaver der skal løses", "Opgaver, der skal løses", "Aftalte opgaver",
        "Opgaver og ansvar", "Opgavefordeling", "Næste skridt og opgaver", "Kommende opgaver",
    ],
    "de": [
        "Zu erledigende Aufgaben", "Anstehende Aufgaben", "Vereinbarte Aufgaben",
        "Aufgaben und Verantwortliche", "Zugewiesene Aufgaben", "Aufgabenverteilung",
        "Nächste Schritte und Aufgaben",
    ],
    "fr": [
        "Tâches à accomplir", "Tâches à exécuter", "Tâches assignées", "Tâches et responsables",
        "Choses à faire", "Tâches convenues", "Répartition des tâches", "Prochaines étapes et tâches",
    ],
    "nl": [
        "Taken om uit te voeren", "Afgesproken taken", "Taken en verantwoordelijken", "Taakverdeling",
        "Toegewezen taken", "Dingen om te doen", "Vervolgstappen en taken", "Komende taken",
    ],
}
ALL_HEADINGS = [name for names in HEADINGS.values() for name in names]


@pytest.fixture
def conn(tmp_path, monkeypatch):
    conn = connect(make_deps(tmp_path, monkeypatch).db_path)
    yield conn
    conn.close()


def read(line: str, people: frozenset[str] = KNOWN, **kwargs) -> tuple:
    item, = extract(f"## Action items\n- {line}", DAY, people, **kwargs).items
    return item.task, item.owner, item.due_text


# Headings


@pytest.mark.parametrize("name", ALL_HEADINGS)
def test_a_list_under_the_heading_has_who_and_when(name):
    for heading in (f"## {name}", f"### {name} :", f"**{name}**", f"## 3. {name}"):
        found = extract(f"## Decisions\n- Done\n\n{heading}\n- Bake the cake - Lena - 2026-12-18\n", DAY)
        said = [(i.task, i.owner, i.due.date) for i in found.items]
        assert said == [("Bake the cake", "Lena", date(2026, 12, 18))], heading
        assert left_out(found) == [(3, 5)], heading
    # A heading without marks can't have a comma in it, since a sentence can.
    alone = extract(f"{name}:\n- Bake the cake - Lena - Friday\n", DAY).items
    assert len(alone) == (0 if "," in name else 1)


@pytest.mark.parametrize("name", [
    "Tasks at school", "Tasks to complete before the exam", "New tasks in the tax office", "Responsibilities",
    "Tasks and responsibilities", "Action plan", "Handlingsplan", "Aufgaben und Verantwortlichkeiten",
    "Tâches et responsabilités", "Taken en verantwoordelijkheden",
    "Oppgaver på skolen", "Oppgaver og ansvar i styret", "Veien videre", "Skoleoppgåver",
    "Uppgifter i skolan", "Ansvar", "Opgaver i skolen", "Opgaver og ansvar i bestyrelsen",
    "Aufgaben in der Schule", "Die Aufgaben der Abteilung", "Verantwortliche",
    "Tâches scolaires", "Les tâches de l'école", "Taken op school", "De taken van de afdeling",
])
def test_a_topic_with_such_a_word_in_it_is_not_a_list_of_tasks(name):
    assert section_kind(name.lower()) == "topic"
    for heading in (f"## {name}", f"**{name}**", f"{name}:"):
        assert extract(f"{heading}\n- Bake the cake - Lena - Friday\n", DAY).items == []


@pytest.mark.parametrize("heading, line", [
    ("Tasks to complete", "No tasks to complete"), ("Tasks to do", "Nothing to do."),
    ("Oppgaver å gjøre", "Ingen oppgaver å gjøre"), ("Oppgåver å gjere", "Ingen oppgåver å gjere"),
    ("Uppgifter att utföra", "Inga uppgifter att utföra"), ("Opgaver at udføre", "Ingen opgaver at udføre"),
    ("Zu erledigende Aufgaben", "Keine Aufgaben zu erledigen"),
    ("Tâches à accomplir", "Aucune tâche à accomplir"),
    ("Taken om uit te voeren", "Geen taken om uit te voeren"),
])
def test_a_line_that_says_there_are_none_is_no_task(heading, line):
    assert is_none_line(line)
    assert extract(f"## {heading}\n- {line}\n", DAY).items == []


def test_a_french_summary_as_a_free_model_wrote_it():
    found = extract("""## Résumé
La fête est samedi.

## Tâches à accomplir
- Préparer le gâteau – Speaker 1 (avec l'aide de sa mère) – vendredi
- Acheter les boissons – Speaker 2 – 2026-12-18
- Réserver la salle – moi – non précisé

## Questions ouvertes
- Qui apporte la musique ?
""", DAY)
    assert [(i.task, i.owner, i.due_text) for i in found.items] == [
        ("Préparer le gâteau (avec l'aide de sa mère)", "Speaker 1", "vendredi"),
        ("Acheter les boissons", "Speaker 2", "2026-12-18"),
        ("Réserver la salle", "moi", None),
    ]
    assert left_out(found) == [(3, 8)]


# A note after a name

HELP = {
    "en": ("Bake the cake", "Friday", ["with help from the mother", "together with Ola", "supported by Ola"]),
    "nb": ("Bake kaken", "fredag", ["med hjelp fra moren", "sammen med Ola", "i samarbeid med Ola"]),
    "nn": ("Baka kaka", "fredag", ["med hjelp frå mora", "saman med Ola", "i samarbeid med Ola"]),
    "sv": ("Baka kakan", "fredag", ["med hjälp av mamman", "tillsammans med Ola", "i samarbete med Ola"]),
    "da": ("Bage kagen", "fredag", ["med hjælp fra moren", "sammen med Ola", "i samarbejde med Ola"]),
    "de": ("Kuchen backen", "Freitag", [
        "mit Unterstützung der Mutter", "zusammen mit Ola", "unterstützt von Ola",
    ]),
    "fr": ("Préparer le gâteau", "vendredi", [
        "avec l'aide de la mère", "en collaboration avec Ola", "aidé par Ola",
    ]),
    "nl": ("Taart bakken", "vrijdag", ["met hulp van de moeder", "samen met Ola", "geholpen door Ola"]),
}


@pytest.mark.parametrize("language", HELP)
def test_a_name_with_a_note_on_who_helps_is_the_owner(language):
    task, day, notes = HELP[language]
    for note in notes:
        noted = f"{task} ({note})"
        for who in ("Speaker 1", "Kari", "**Kari**", "Lena Berg", "me"):
            name = who.strip("*")
            for line, due in (
                (f"{task} – {who} ({note})", None), (f"{task} - {who} ({note}) - {day}", day),
                (f"{who} ({note}): {task}", None), (f"{who} ({note}) - {task} - {day}", day),
                (f"{task} - Owner: {who} ({note}) - {day}", day),
            ):
                assert read(line) == (noted, name, due), line
        # Someone the app does not know stands where the template has the owner.
        assert read(f"{task} - Ola Nordmann ({note}) - {day}") == (noted, "Ola Nordmann", day)
        table = f"## Action items\n| Task | Owner | Due |\n|---|---|---|\n| {task} | Ola ({note}) | {day} |"
        found = extract(table, DAY)
        assert [(i.task, i.owner, i.due_text) for i in found.items] == [(noted, "Ola", day)]
        assert left_out(found) == [(0, 4)]


@pytest.mark.parametrize("who", [
    "Kari (Ola)", "Kari (or Ola)", "Kari (of Ola)", "Kari (eller mora)", "Kari (oder Ola)", "Kari (ou Ola)",
    "Kari (and Ola)", "Kari (delegated to Ola)", "Kari (Sales)", "Kari (unclear)", "Kari (?)", "Kari (me)",
    "Kari (perhaps)", "Kari (if possible)", "Kari (hvis mulig)", "Kari (viss mogleg)", "Kari (om möjligt)",
    "Kari (hvis muligt)", "Kari (wenn möglich)", "Kari (si possible)", "Kari (indien mogelijk)",
    "Kari (not stated)", "Kari (the recorder)", "Kari (with Ola or Per)", "Kari (kanskje med Ola)",
    "Speaker 1 (or Speaker 2)", "Speaker 1 (via Speaker 2)", "Speaker 1 (unklar)", "Speaker 1 (tbd)",
    "Kari (sales)", "Kari (project lead)", "Kari (3 hours)", "Speaker 1 (Kari)", "Speaker 1 (mother)",
    "Kari (MIT)", "Kari (Met Office)", "Kari (with)",
    "Kari (med mindre Ola kan)", "Kari (med forbehold)", "Kari (med atterhald)", "Kari (med reservation)",
    "Kari (mit Vorbehalt)", "Kari (avec réserve)", "Kari (met voorbehoud)", "Kari (with reservations)",
    "Kari (with Ola as the owner)", "Kari (with Ola responsible)", "Kari (with Ola in charge)",
    "Kari (med Ola som ansvarlig)", "Kari (med Ola som leder)", "Kari (mit Ola als Verantwortlichem)",
    "Kari (avec Ola comme responsable)", "Kari (met Ola als verantwoordelijke)",
    "marketing (with help)", "Tomorrow (with Ola)", "home (with Kari)",
])
def test_a_note_that_can_make_it_somebody_elses_names_nobody(who):
    assert read(f"Bake the cake - {who} - Friday") == ("Bake the cake", None, "Friday")
    assert read(f"Bake the cake - {who}")[1] is None


@pytest.mark.parametrize("line", [
    "Bake the cake (with help from Ola)", "Call Kari (with help from Ola)",
    "Bake the cake - today (with Ola)", "Meet at the office - the new one (with parking)",
])
def test_a_note_that_is_not_after_an_owner_stays_where_it_is(line):
    assert read(line) == read(line, version=4)
    assert read(line)[1] is None


@pytest.mark.parametrize("line", [
    # Lena, Jonas, Ida and Ola may be who it is for, and Salad is not the first thing after the task.
    "Lena - Präsentation (mit Ola) - Freitag", "Jonas - Testing (with Ola) - Friday",
    "Ida og Jonas - Testing (med Ola) - fredag", "Party - food - Salad (with nuts) - Friday",
    "Lena Berg - Präsentation (mit Ola) - Freitag", "Ola Nordmann (with Per): Bake the cake",
    "Ola Nordmann (with Per) - Bake the cake - Friday",
])
def test_a_word_the_app_does_not_know_is_not_the_owner_when_someone_else_can_be(line):
    assert read(line, frozenset()) == read(line, frozenset(), version=4)
    assert read(line, frozenset())[1] is None


@pytest.mark.parametrize("label", ["Speaker 2", "Kari"])
def test_who_the_label_names_keeps_the_task(conn, label):
    body = f"## Action items\n### {label}\n- Hold demo - Teams (med kunden) - fredag\n- Send tilbudet"
    said = [("Hold demo", label, "fredag"), ("Send tilbudet", label, None)]
    assert [(i.task, i.owner, i.due_text) for i in extract(body, DAY).items] == said
    meeting = meeting_as_left_by(3, conn, body)
    store.backfill_action_items(conn)
    assert [(i.task, i.owner, i.due_text) for i in listed(conn, meeting)] == said


def test_a_company_that_helps_is_no_doubt():
    said = read("Bake kaken - Kari (med hjelp fra Berg AS) - fredag")
    assert said == ("Bake kaken (med hjelp fra Berg AS)", "Kari", "fredag")


def test_a_deadline_in_brackets_is_still_one():
    assert read("Bake the cake - Kari (Friday)") == ("Bake the cake", "Kari", "Friday")
    assert read("Bake the cake - Kari (by 18 December)") == ("Bake the cake", "Kari", "by 18 December")


@pytest.mark.parametrize("line", [
    lambda n: "Bake" + " - Kari (with" * n,
    lambda n: "Bake" + " - Kari (with Ola)" * n,
    lambda n: "Bake" + "Kari (" * n,
    lambda n: "Bake" + " - " * n,
    lambda n: "Bake - " + "Ab, " * n + "Ab (with Ola) - Friday",
    lambda n: "Bake - Kari (with " + "Ola and " * n + "Per) - Friday",
], ids=range(6))
def test_a_long_line_of_notes_is_read_at_once(line):
    assert_keeps_pace(lambda n: read(line(n)), 5_000)


# Meetings that an earlier version read


@pytest.mark.parametrize("language", HEADINGS)
@pytest.mark.parametrize("version", [3, 4])
def test_an_older_meeting_gets_the_items_it_missed(conn, version, language):
    earlier = "- Call Berg - Kari - Friday\n- Gone - Kari - Friday\n- Changed - Kari - Friday"
    missed = "- Bake the cake - Lena - Friday\n- Typed in - Lena - Friday"
    before = {}
    for name in HEADINGS[language]:
        body = f"## Action items\n{earlier}\n## {name}\n{missed}"
        meeting = meeting_as_left_by(version, conn, body)
        ticked, gone, changed = listed(conn, meeting)
        store.update_action_item(conn, meeting, ticked.id, done=True)
        store.delete_action_item(conn, meeting, gone.id)
        store.update_action_item(conn, meeting, changed.id, task="My own words", owner="Ola")
        typed = store.add_action_item(conn, meeting, task="Typed in")
        before[meeting] = ticked, changed, typed
    assert store.backfill_action_items(conn) == len(before) and store.backfill_action_items(conn) == 0
    for meeting, (ticked, changed, typed) in before.items():
        now = {item.task: item for item in listed(conn, meeting)}
        assert set(now) == {"Call Berg", "My own words", "Bake the cake", "Typed in"}
        assert (now["Call Berg"].id, now["Call Berg"].done) == (ticked.id, True)
        assert (now["My own words"].id, now["My own words"].owner) == (changed.id, "Ola")
        assert now["Typed in"].id == typed.id
        assert (now["Bake the cake"].owner, now["Bake the cake"].done) == ("Lena", False)


@pytest.mark.parametrize("line", [
    "Bake the cake - {}", "Bake the cake - {} - Friday", "{}: Bake the cake",
    "[ ] {} - Bake the cake - Friday",
])
@pytest.mark.parametrize("version", [3, 4])
def test_an_older_item_gets_its_owner_and_keeps_its_tick(conn, version, line):
    line = line.format("Speaker 1 (with help from Ola)")
    body = f"## Action items\n- {line}\n- Gone - Speaker 2 (with Ola) - Friday"
    meeting = meeting_as_left_by(version, conn, body)
    before, gone = listed(conn, meeting)
    assert before.owner is None
    store.update_action_item(conn, meeting, before.id, done=True)
    store.delete_action_item(conn, meeting, gone.id)
    assert store.backfill_action_items(conn) == 1
    now, = listed(conn, meeting)
    assert (now.id, now.done, now.owner) == (before.id, True, "Speaker 1")
    assert now.task == "Bake the cake (with help from Ola)"
    # Also when the person edits the summary, or has it made again.
    summarize(conn, meeting, body + "\n- New - Kari - Friday", store.EDITED_ENGINE)
    again = listed(conn, meeting)
    if version == 3:  # What the test has for version 4 did not keep the lines.
        assert [item.task for item in again] == [now.task, "New"]
    assert [item.id for item in again if item.done] == [before.id]


def summarize(conn, meeting: int, body: str, engine: str = "claude_api"):
    return store.add_summary(
        conn, meeting, engine=engine, model="m", template_id=None, body_markdown=body
    )


def test_a_tick_stays_when_the_summary_is_made_again(conn):
    meeting = store.create_notes_meeting(conn, title="Party", space="work", engine="claude_api").id
    line = "- Kuchen backen – Speaker 1 (mit Unterstützung der Mutter)"
    summary = summarize(conn, meeting, f"## Zu erledigende Aufgaben\n{line}\n- Saal buchen – Speaker 2")
    assert store.listed_lines(conn, summary) == [(0, 3)]
    cake, _ = listed(conn, meeting)
    assert (cake.task, cake.owner) == ("Kuchen backen (mit Unterstützung der Mutter)", "Speaker 1")
    store.update_action_item(conn, meeting, cake.id, done=True)
    for again in (
        # Word for word, then without the note, with another one and with a deadline, and in a table.
        line,
        "- Kuchen backen – Speaker 1",
        "- Kuchen backen – Speaker 1 (zusammen mit Ola) – Freitag",
        "| Aufgabe | Wer |\n|---|---|\n| Kuchen backen | Speaker 1 (mit Ola) |",
        "- Kuchen backen – Speaker 1",
    ):
        summarize(conn, meeting, f"## Aufgaben\n- Saal buchen – Speaker 2\n\n{again}")
        assert [item.id for item in listed(conn, meeting) if item.done] == [cake.id], again
        assert len(listed(conn, meeting)) == 2, again


OLA, PER = "- Bake a cake - Speaker 1 (with Ola)", "- Bake a cake - Speaker 1 (with Per)"
HELP_FROM_OLA, HELP_FROM_PER = OLA.replace("with", "with help from"), PER.replace("with", "with help from")


def table(day: str, *helpers: str) -> str:
    rows = [f"| Bake a cake | Speaker 1 (with {name}) | {day} |" for name in helpers]
    return "\n".join(["| Task | Owner | Due |", "|---|---|---|", *rows])


@pytest.mark.parametrize("before, after, stays", [
    # In another order, with the day in other words.
    (f"{OLA} - Friday\n{PER} - Friday", f"{PER} - 2026-12-18\n{OLA} - 2026-12-18", True),
    (table("Friday", "Ola", "Per"), table("2026-12-18", "Per", "Ola"), True),
    # The notes in other words, a new task beside the other one, and one with a note and one without.
    (f"{OLA}\n{PER}", f"{HELP_FROM_PER}\n{HELP_FROM_OLA}", False),
    (f"{OLA}\n{PER}", f"{PER}\n{PER.replace('Per', 'Lise')}", False),
    (f"{OLA}\n- Bake a cake - Speaker 1", f"- Bake a cake - Speaker 1 - Friday\n{OLA} - Friday", True),
    (f"{OLA}\n{PER}", "- Bake a cake - Speaker 1\n- Bake the cake - Speaker 1", False),
])
def test_a_tick_does_not_go_to_the_task_that_somebody_else_helps_with(conn, before, after, stays):
    meeting = store.create_notes_meeting(conn, title="Party", space="work", engine="claude_api").id
    summarize(conn, meeting, f"## Action items\n{before}")
    ticked, = (item for item in listed(conn, meeting) if "Ola" in item.task)
    store.update_action_item(conn, meeting, ticked.id, done=True)
    summarize(conn, meeting, f"## Action items\n{after}")
    now = listed(conn, meeting)
    done, = (item for item in now if item.done)
    assert done.id == ticked.id and "Ola" in done.task
    # When it is not sure which task it is now, both are open and the ticked one stays besides them.
    assert len(now) == (2 if stays else 3)

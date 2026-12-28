"""Action items under a heading that is not on the list of names for them: models pick their own."""

import time
from datetime import date

import pytest

from fakes import make_deps
from meetingnotes import store
from meetingnotes.core import action_items
from meetingnotes.core.action_items import extract, is_action_heading
from meetingnotes.core.decisions import extract as decisions
from meetingnotes.db.connection import connect
from test_action_items import left_out
from test_first_me import listed, meeting_as_left_by

DAY = date(2026, 12, 17)
KNOWN = action_items.name_starts({"Kari", "Lena Berg"})


@pytest.fixture
def conn(tmp_path, monkeypatch):
    conn = connect(make_deps(tmp_path, monkeypatch).db_path)
    yield conn
    conn.close()


def tasks(summary: str, people: frozenset[str] = KNOWN, **kwargs) -> list[str]:
    return [item.task for item in extract(summary, DAY, people, **kwargs).items]


# As free models wrote them, with other tasks: the heading, two lines, and what the app finds in them.
WRITTEN = {
    "fr": ("Points à faire", [
        "Commander le gâteau – Speaker 2 – jeudi", "Réserver la salle – moi – non précisé",
    ], [("Commander le gâteau", "Speaker 2", "jeudi"), ("Réserver la salle", "moi", None)]),
    "da": ("Handlingsopgaver", [
        "Bestille kagen - Freja - inden fredag", "Ringe til skolen - mig - ikke angivet",
    ], [("Bestille kagen", "Freja", "inden fredag"), ("Ringe til skolen", "mig", None)]),
    "da-2": ("Handlepunkter", [
        "Bestille kagen - ikke angivet - fredag", "Ringe til skolen - Freja - ikke angivet",
    ], [("Bestille kagen", None, "fredag"), ("Ringe til skolen", "Freja", None)]),
    "nb": ("Gjøre-oppføringer", [
        "Bestille kaken - Farid - fredag", "Ringe skolen - ikke oppgitt - ikke oppgitt",
    ], [("Bestille kaken", "Farid", "fredag"), ("Ringe skolen", None, None)]),
    "sv": ("Åtkomstpunkter", [
        "Beställa tårtan - Oskar - ej angivet", "Ringa skolan - jag - före jul",
    ], [("Beställa tårtan", "Oskar", None), ("Ringa skolan", "jag", "före jul")]),
}


@pytest.mark.parametrize("name, lines, expected", WRITTEN.values(), ids=WRITTEN)
def test_the_headings_that_free_models_wrote(name, lines, expected):
    listed_lines = "\n".join(f"- {line}" for line in lines)
    summary = f"## Topics\n- The party is on Saturday\n\n## {name}\n{listed_lines}\n\n## Weather\n- Rain"
    found = extract(summary, DAY)
    assert [(i.task, i.owner, i.due_text) for i in found.items] == expected


# The lines tell

UNKNOWN = ["Points à traiter", "Points à régler", "À régler", "Zebras", "Aktionen", "Veien videre"]


@pytest.mark.parametrize("name", UNKNOWN)
@pytest.mark.parametrize("line", [
    "Bake the cake - Lena - not stated", "Bake the cake - not stated - Friday",
    "Bake the cake - Kari - Friday", "Bake the cake - me - Friday", "Bake the cake - Speaker 2 - Friday",
    "**Bake the cake** – Kari – Friday", "[ ] Bake the cake - Kari - Friday",
    "Bake the cake - owner: Kari - deadline: Friday",
])
def test_lines_as_the_template_asks_for_them_are_read_under_any_heading(name, line):
    for heading in (f"## {name}", f"**{name}**", f"### 2. {name}:"):
        assert tasks(f"## Topics\n- Rain\n\n{heading}\n- {line}\n") == ["Bake the cake"], heading


# "Not stated" as the template has it, in each language.
NOT_STATED = [
    "not stated", "ikke oppgitt", "ikkje oppgitt", "ej angivet", "ej angett", "ikke angivet",
    "nicht angegeben", "non précisé", "niet vermeld", "not mentioned", "ikke nevnt", "ikkje nemnt",
    "ej nämnt", "ikke nævnt", "nicht erwähnt", "non mentionné", "niet genoemd",
]


@pytest.mark.parametrize("missing", NOT_STATED)
def test_not_stated_tells_in_every_language(missing):
    for line in (f"Bake the cake - Nora - {missing}", f"Bake the cake - {missing} - Friday"):
        assert tasks(f"## Zebras\n- {line}") == ["Bake the cake"], line


def test_a_table_with_who_and_when_is_read_under_any_heading():
    rule = "|---|---|---|"
    head = f"## Zebras\n| Task | Owner | Deadline |\n{rule}"
    assert tasks(f"{head}\n| Bake the cake | Lena | Friday |") == ["Bake the cake"]
    assert tasks(f"{head}\n| Bake the cake | Nora | not stated |") == ["Bake the cake"]
    empty = "| Buy | | |\n| Clean | | |"
    assert tasks(f"{head}\n| Bake the cake | Lena | Friday |\n{empty}") == ["Bake the cake", "Buy", "Clean"]
    for other in (
        head, f"{head}\n{empty}", f"{head}\n| Bake the cake | Nora | Friday |",
        f"```\n{head}\n| Bake the cake | Lena | Friday |\n```",
        f"## Zebras\n| Animal | Zoo | Day |\n{rule}\n| Bake the cake | Lena | Friday |",
        f"## Zebras\n| What | Who | When |\n{rule}\n| Welcome | Kari | first |\n| Songs | everyone | then |",
    ):
        assert extract(other, DAY, KNOWN).sections == [], other


@pytest.mark.parametrize("lines", [
    # Nobody that the app knows, and nothing "not stated": these can be what was talked about.
    "- Fair - Berlin - 12 March", "- Fair - Berlin - 12 March\n- Show - Rome - 3 April",
    "- Bake the cake - Nora - Friday",
    "- Fair - Berlin - 12 March\n- Workshop - Oslo - tbd", "- Website - Testphase - offen",
    "- Workshop - Oslo - not decided", "- Fair - unclear - 12 March", "- Stand - Paris - à confirmer",
    # Someone it knows, but in another place, or with no deadline.
    "- Kari - Bake the cake - Friday was fine", "- Kari said that the cake is good",
    "- The cake - Kari liked it - and so on", "- The cake - Kari",
    # One line in the form among others that are not.
    "- We talked about the cake\n- It was good\n- Bake the cake - Kari - Friday",
    # Under another line, and in code.
    "- The party\n    - Bake the cake - Kari - Friday\n    - Buy a cake - Kari - Friday",
    "```\n- Bake the cake - Kari - Friday\n```",
    "- not stated", "",
])
def test_other_lines_are_not_action_items(lines):
    assert extract(f"## Zebras\n{lines}\n", DAY, KNOWN).sections == []


OTHERS = {
    "en": [
        "Decisions", "Open questions", "Topics", "Dates ahead", "Ideas", "For next time", "Completed",
        "Done since last time", "Absence", "Events", "Final decisions", "Progress", "Next meetings",
        "Decisions taken today", "Questions not yet answered", "Not yet decided", "Preparations (completed)",
        "Ideas for tasks",
    ],
    "nb": [
        "Beslutninger", "Åpne spørsmål", "Viktige datoer", "Ideer", "Til neste gang", "Ferdig",
        "Dette er gjort", "Fravær", "Arrangementer", "Forslag", "Milepæler", "Utførte oppgaver",
        "Gjennomførte tiltak", "Spørsmål vi må avklare",
    ],
    "nn": [
        "Avgjerder", "Opne spørsmål", "Viktige datoar", "Idear", "Til neste gong", "Ferdig", "Fråvær",
        "Arrangement", "Framdrift", "Milepælar", "Utførte oppgåver", "Spørsmål vi må avklare",
    ],
    "sv": [
        "Beslut", "Öppna frågor", "Viktiga datum", "Idéer", "Till nästa gång", "Klart", "Slutförda uppgifter",
        "Frånvaro", "Evenemang", "Förslag", "Milstolpar", "Utförda uppgifter", "Klara uppgifter",
        "Frågor vi inte har besvarat",
    ],
    "da": [
        "Beslutninger", "Åbne spørgsmål", "Vigtige datoer", "Idéer", "Til næste gang", "Færdige opgaver",
        "Fravær", "Begivenheder", "Forslag", "Milepæle", "Udførte opgaver", "Færdigt arbejde",
        "Spørgsmål, der ikke er besvaret",
    ],
    "de": [
        "Entscheidungen", "Offene Fragen", "Wichtige Termine", "Ideen", "Für das nächste Mal", "Erledigt",
        "Erledigte Aufgaben", "Abwesenheiten", "Veranstaltungen", "Vorschläge", "Meilensteine",
        "Umgesetzte Maßnahmen", "Noch offene Fragen", "Stand der Dinge",
    ],
    "fr": [
        "Décisions", "Questions ouvertes", "Dates à venir", "Idées", "Pour la prochaine fois",
        "Tâches terminées", "Absences", "Événements", "Propositions", "Jalons", "Tâches réalisées",
        "Questions pas encore résolues",
    ],
    "nl": [
        "Besluiten", "Open vragen", "Belangrijke data", "Ideeën", "Voor de volgende keer", "Voltooide taken",
        "Afwezigheid", "Evenementen", "Voorstellen", "Mijlpalen", "Uitgevoerde taken", "Nog open vragen",
    ],
}


@pytest.mark.parametrize("name", sorted({name for names in OTHERS.values() for name in names}))
def test_a_section_about_something_else_is_never_read(name):
    lines = "- Bake the cake - Kari - not stated\n- Buy the drinks - Kari - Friday"
    for heading in (f"## {name}", f"## {name} (from today)", f"## ❓ {name}", f"**{name}**"):
        assert extract(f"{heading}\n{lines}", DAY, KNOWN).sections == [], heading
        assert extract(f"## Zebras\n- Rain\n### {heading.strip('#* ')}\n{lines}", DAY, KNOWN).sections == []


STILL_OPEN = {
    "en": [
        "What should be done", "Things to get done", "Must be done by Friday", "Not done yet",
        "Tasks for the event", "Action items with owners and deadlines", "Before the holidays", "Planning",
        "Website update", "Cake delivery", "Cake stand", "Database schema", "Next semester", "Klara",
        "Preparations (not done)",
    ],
    "nb": [
        "Ikke ferdig", "Skal være ferdig før jul", "Ansvar og frister", "Oppgaver før ferien",
        "Stand på messa", "Før ferien",
    ],
    "nn": ["Ikkje ferdig", "Må vere ferdig før jul", "Oppgåver før ferien", "Ansvar og fristar"],
    "sv": ["Inte klart", "Ska vara klart före jul", "Uppgifter före semestern", "Ansvar och tidsfrister"],
    "da": ["Ikke færdig", "Skal være færdigt før jul", "Opgaver til næste gang", "Ansvar og frister"],
    "de": [
        "Noch nicht erledigt", "Wer erledigt was", "Noch fertigzustellen", "Aufgaben bis zum nächsten Mal",
        "Fertigung",
    ],
    "fr": ["Ce qui doit être fait", "Pas encore fait", "Tâches avant les vacances", "Avant les vacances"],
    "nl": ["Nog niet klaar", "Moet klaar zijn voor de kerst", "Taken voor de vakantie", "Voor de vakantie"],
}


@pytest.mark.parametrize("name", sorted({name for names in STILL_OPEN.values() for name in names}))
def test_a_name_with_such_a_word_can_still_be_of_action_items(name):
    assert tasks(f"## {name}\n- Bake the cake - Kari - Friday") == ["Bake the cake"]


@pytest.mark.parametrize("name", ["Action items", "Tiltak", "Tâches", "Tasks to complete"])
def test_a_known_heading_goes_before_all_others(name):
    other = "- Buy a cake - Kari - not stated"
    for body in ("- Bake the cake - Lena - Friday", "- None", ""):
        summary = f"## Zebras\n{other}\n\n## {name}\n{body}\n\n## What must be done\n{other}\n"
        found = extract(summary, DAY, KNOWN)
        assert [item.task for item in found.items] == (["Bake the cake"] if "Lena" in body else [])
        assert [section[0].heading for section in found.sections] == [name.lower()]


@pytest.mark.parametrize("name", ["✅ Action items", "What must be done", "Tasks & owners"])
def test_a_name_goes_before_the_lines(name):
    summary = f"## Zebras\n- Fair - Kari - 12 March\n\n## {name}\n- Bake the cake\n- Call the school"
    assert tasks(summary) == ["Bake the cake", "Call the school"]


def test_a_part_with_other_lines_ends_the_section():
    line = "- Bake the cake - Kari - Friday"
    for inner in ("**Remarks**", "### Remarks", "### Remarks\n#### More"):
        assert tasks(f"## Zebras\n{line}\n{inner}\n- No nuts in it\n") == ["Bake the cake"], inner


def test_two_such_sections_and_those_inside_them_are_read_once():
    line = "- {} - Kari - not stated"
    summary = "\n".join([
        "## Kitchen", line.format("Bake"), "### Later", line.format("Clean"), "## Hall", line.format("Sweep"),
        "## Decisions", line.format("Paint"),
    ])
    assert tasks(summary) == ["Bake", "Clean", "Sweep"]


# The name tells, also over lines without who and when

NAMES = {
    "en": [
        "Points to complete", "Items to do", "Things to follow up on", "Work to be done",
        "What needs to be done", "Actions that must be completed", "Tasks / next steps", "Tasks & owners",
        "Action items and deadlines", "Key action items", "✅ Action items", "What we still have to do",
    ],
    "nb": [
        "Punkter å gjøre", "Ting å følge opp", "Saker som må følges opp", "Hva må gjøres",
        "Hva vi må gjøre", "Tiltak å gjennomføre", "Oppgaver/tiltak", "Oppgaver & ansvar",
        "Tiltak og frister", "Handlepunkter",
    ],
    "nn": [
        "Punkt å gjere", "Ting å følgje opp", "Saker som må følgjast opp", "Kva må gjerast",
        "Kva vi må gjere", "Tiltak å gjennomføre", "Oppgåver/tiltak", "Oppgåver & ansvar",
        "Tiltak og fristar", "Handlingsoppgåver",
    ],
    "sv": [
        "Punkter att göra", "Saker att följa upp", "Åtgärder som ska vidtas", "Vad ska göras",
        "Vad vi måste göra", "Åtgärder att genomföra", "Uppgifter/åtgärder", "Uppgifter & ansvariga",
        "Åtgärder och deadlines", "Handlingsuppgifter",
    ],
    "da": [
        "Punkter at gøre", "Ting at følge op på", "Opgaver, der skal udføres", "Hvad skal gøres",
        "Opgaver, vi skal udføre", "Tiltag at gennemføre", "Opgaver/handlinger", "Opgaver & ansvarlige",
        "Handlinger og deadlines", "Handlepunkter",
    ],
    "de": [
        "Zu erledigende Punkte", "Umzusetzende Maßnahmen", "Aufgaben, die erledigt werden müssen",
        "Was zu tun ist", "Was ist noch zu tun", "Aufgaben zur Erledigung", "Aufgaben/Maßnahmen",
        "Aufgaben & Fristen", "Maßnahmen und Verantwortliche", "Maßnahmenliste",
    ],
    "fr": [
        "Points à faire", "Points à réaliser", "Éléments à accomplir", "Points restants à finaliser",
        "Ce qu'il reste à faire", "Ce qu’il reste à faire", "Actions à prévoir", "Tâches/actions",
        "Tâches & responsables", "Actions et délais", "Mesures à prendre", "À accomplir",
    ],
    "nl": [
        "Punten om te doen", "Zaken om op te volgen", "Acties die uitgevoerd moeten worden",
        "Wat moet er nog gebeuren", "Wat we moeten doen", "Uit te voeren punten", "Taken/acties",
        "Taken & deadlines", "Actiepunten en verantwoordelijken", "Lijst met actiepunten",
    ],
}
ALL_NAMES = sorted({name for names in NAMES.values() for name in names})


@pytest.mark.parametrize("name", ALL_NAMES)
def test_a_name_that_says_what_is_to_be_done_is_enough(name):
    for heading in (f"## {name}", f"**{name}**", f"## 3. {name.upper()}", f"### {name} (Friday)"):
        found = extract(f"## Topics\n- Rain\n\n{heading}\n- Bake the cake\n- Call the school\n", DAY)
        assert [item.task for item in found.items] == ["Bake the cake", "Call the school"], heading
        # The page shows the list in the place of the section, but not when the heading says more than that.
        assert left_out(found) == ([] if "Friday" in heading else [(3, 6)]), heading


@pytest.mark.parametrize("name", [names[0] for names in NAMES.values()])
def test_the_commonest_names_count_without_marks(name):
    assert tasks(f"{name}:\n- Bake the cake\n") == ["Bake the cake"]


@pytest.mark.parametrize("name", [
    "Hva vi skal gjøre", "Kva vi skal gjere", "Vad vi ska göra", "Hvad vi skal lave",
    "Points to discuss", "Things to know", "Things to do in Berlin", "Items to buy",
    "Next steps and timing", "Roles and next steps", "Final decisions and next steps",
    "Follow-up and project work", "Administrative tasks", "Other moving tasks", "What has been done",
    "What to expect", "Work done", "Tasks, wages and holidays", "Deadlines", "Owners and deadlines", "And",
    "&", "Tasks and", "✅", "Andre oppgaver", "Punkter å diskutere", "Ting å vite", "Hva ble gjort",
    "Hva som er gjort", "Frister", "Andre oppgåver", "Punkt å drøfte", "Ting å vite om", "Kva som er gjort",
    "Fristar", "Framtida uppgifter", "Punkter att diskutera", "Vad har gjorts", "Saker att veta",
    "Handlingsplan", "Øvrige opgaver", "Punkter at drøfte", "Hvad er gjort", "Ting at vide",
    "Opgaver og økonomi", "Zu besprechende Punkte", "Was getan wurde", "Aufgaben und Rollen", "Fristen",
    "Weitere Punkte", "Points à traiter", "Points à régler", "Points à discuter", "Choses à savoir",
    "À traiter", "Ce qui est fait", "Tâches et budget", "Te bespreken punten", "Wat er gebeurde",
    "Taken en budget", "Dingen om te weten",
])
def test_a_name_that_can_be_a_topic_is_not(name):
    for heading in (f"## {name}", f"**{name}**"):
        assert extract(f"{heading}\n- Bake the cake\n- Call the school\n", DAY, KNOWN).sections == []


@pytest.mark.parametrize("name, line", [
    ("Points to complete", "No points to complete"), ("Things to follow up", "Nothing to follow up."),
    ("Punkter å gjøre", "Ingen punkter å gjøre"), ("Ting å følge opp", "Ingenting å følge opp"),
    ("Punkt å gjere", "Ingen punkt å gjere"), ("Ting å følgje opp", "Ingenting å følgje opp"),
    ("Saker att följa upp", "Inga saker att följa upp"), ("Åtgärder att vidta", "Inga åtgärder att vidta."),
    ("Punkter at gøre", "Ingen punkter at gøre"), ("Ting at følge op på", "Intet at følge op på"),
    ("Zu erledigende Punkte", "Keine zu erledigenden Punkte"), ("Was zu tun ist", "Nichts zu tun"),
    ("Points à faire", "Aucun point à faire"), ("Points à faire", "Pas de points à faire"),
    ("Points à faire", "Il n'y a pas de points à faire"), ("Action steps", "No action steps"),
    ("Handlepunkter", "Ingen handlepunkter"), ("Mesures à prendre", "Aucune mesure à prendre."),
    ("Punten om te doen", "Geen punten om te doen"), ("Zaken om op te volgen", "Geen zaken om op te volgen"),
])
def test_a_line_that_says_there_is_nothing_to_do_is_no_task(name, line):
    for heading in (name, "Action items"):
        found = extract(f"## {heading}\n- {line}\n", DAY)
        assert found.items == [] and left_out(found) == [(0, 2)]
    full = f"- {line} - not stated - not stated"
    assert extract(f"## {name}\n{full}", DAY).items == extract(f"## Zebras\n{full}", DAY).sections == []


def test_a_line_that_says_there_is_nothing_to_do_is_shown_beside_a_task():
    found = extract("## Action items\n- Bake the cake\n    - No points to complete\n", DAY)
    assert len(found.items) == 1 and left_out(found) == []


@pytest.mark.parametrize("line", [
    "No action to take", "No steps to take", "Ingen tiltak å gjennomføre", "Inga åtgärder att vidta",
    "Aucune mesure à prendre", "Geen stappen te ondernemen",
])
def test_nothing_to_do_can_be_a_decision(line):
    assert [decision.text for decision in decisions(f"## Decisions\n- {line}")] == [line]


def test_a_section_the_lines_gave_stays_in_the_summary():
    """Its heading can say more than that these are action items."""
    found = extract("## Kitchen\n- Bake the cake - Kari - not stated\n", DAY, KNOWN)
    assert len(found.items) == 1 and left_out(found) == []


def test_the_other_parts_are_read_as_before():
    summary = "## Points to complete\n- Bake\n\n## Decisions\n- We bake\n"
    assert tasks(summary) == ["Bake"]
    assert [decision.text for decision in decisions(summary)] == ["We bake"]


@pytest.mark.parametrize("text", [
    "", "\n", "Just a line", "- Bake the cake - Kari - not stated", "##", "## \n- A",
])
def test_a_summary_without_headings_has_none(text):
    assert extract(text, DAY, KNOWN).items == []


@pytest.mark.parametrize("summary", [
    "# a" + " " * 20_000 + "b\n- x", "# tasks" + " to" * 20_000 + "\n- x", "# tasks" + " and tasks" * 20_000,
    "# a\n- " + " - a" * 20_000, "# a\n- " + "- " * 20_000, "# " + "!_ " * 20_000 + "\n- x",
    "# ce qui" + " reste" * 20_000, "# a\n- b - Kari - not stated\n" * 2_000,
], ids=range(8))
def test_a_long_summary_is_read_at_once(summary):
    started = time.perf_counter()
    extract(summary, DAY, KNOWN)
    assert time.perf_counter() - started < 5


# Meetings that an earlier version read


@pytest.mark.parametrize("version", [3, 4])
def test_an_earlier_version_did_not_read_them(version):
    for name in [*UNKNOWN, *(name for name in ALL_NAMES if not is_action_heading(name.lower(), version))]:
        assert tasks(f"## {name}\n- Bake the cake - Kari - not stated", version=version) == [], name


@pytest.mark.parametrize("name", ["Points à traiter", *(names[0] for names in NAMES.values())])
@pytest.mark.parametrize("version", [3, 4])
def test_an_older_meeting_gets_the_items_it_missed(conn, version, name):
    lines = "- Bake the cake - Kari - not stated\n- Typed in - Kari - not stated"
    meeting = meeting_as_left_by(version, conn, f"## Topics\n- Rain\n\n## {name}\n{lines}")
    assert listed(conn, meeting) == []
    typed = store.add_action_item(conn, meeting, task="Typed in")
    store.update_action_item(conn, meeting, typed.id, done=True)
    assert store.backfill_action_items(conn) == 1 and store.backfill_action_items(conn) == 0
    now = {item.task: item for item in listed(conn, meeting)}
    assert set(now) == {"Bake the cake", "Typed in"}
    assert (now["Typed in"].id, now["Typed in"].done) == (typed.id, True)
    assert (now["Bake the cake"].owner, now["Bake the cake"].done) == ("Kari", False)


@pytest.mark.parametrize("line", ["Aucun point à faire", "No action steps", "Ingen handlepunkter"])
@pytest.mark.parametrize("version", [3, 4])
def test_an_older_meeting_loses_the_task_that_says_there_are_none(conn, version, line):
    meeting = meeting_as_left_by(version, conn, f"## Action items\n- {line}\n- Bake the cake - Kari - Friday")
    assert {item.task for item in listed(conn, meeting)} == {line, "Bake the cake"}
    assert store.backfill_action_items(conn) == 1
    assert [item.task for item in listed(conn, meeting)] == ["Bake the cake"]

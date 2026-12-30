"""Action items and decisions in summaries written in other languages than English and Norwegian."""

from dataclasses import fields
from datetime import date

import pytest

from fakes import make_deps
from meetingnotes import store
from meetingnotes.core.action_items import (
    Due,
    _is_day_alone,
    extract,
    is_none_line,
    match_key,
    parse_due,
)
from meetingnotes.core.decisions import extract as decisions
from meetingnotes.core.speaker_names import SpeakerNames
from meetingnotes.core.summary_lines import section_kind
from meetingnotes.core.summary_words import (
    DANISH,
    DUTCH,
    FRENCH,
    GERMAN,
    HALF_TRANSLATED,
    LANGUAGES,
    LATER_WORDS,
    MORE_WORDS,
    NYNORSK,
    SWEDISH,
    VERSION,
    numbered,
)
from meetingnotes.db.connection import connect, known_version
from test_action_items import items, left_out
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
    "fr": """## Résumé
Le lancement est reporté.

## Décisions
- Le lancement est reporté au 26 janvier.

## Actions à mener
- Appeler le fournisseur - Lena - demain
- **Chiffres** à envoyer – je – d’ici vendredi
- Préparer le matériel - Responsable : Jonas - Échéance : fin du mois
- Envoyer les invitations - non précisé - non précisé

## Questions ouvertes
- Combien coûtent les licences ?
""",
    "nl": """## Samenvatting
De lancering is uitgesteld.

## Besluiten
- De lancering is uitgesteld tot 26 januari.

## Actiepunten
- De leverancier bellen - Lena - morgen
- **Cijfers** sturen – ik – uiterlijk vrijdag
- Het materiaal voorbereiden - Verantwoordelijk: Jonas - Deadline: eind van de maand
- De uitnodigingen versturen - niet vermeld - niet vermeld

## Open vragen
- Wat kosten de licenties?
""",
    "nn": """## Samandrag
Opninga er flytta.

## Vedtak
- Opninga blir flytta til 26. januar.

## Oppgåver
- Ringje leverandøren - Lena - i morgon
- **Tala** blir sende – eg – innan fredag
- Førebu materialet - Ansvarleg: Jonas - Frist: slutten av månaden
- Sende invitasjonar - ikkje oppgitt - ikkje oppgitt

## Opne spørsmål
- Kva kostar lisensane?
""",
}


WHO_RECORDED = {"de": "ich", "sv": "jag", "da": "jeg", "nn": "eg", "fr": "je", "nl": "ik"}


@pytest.mark.parametrize("language", SUMMARIES)
def test_action_items_and_decisions_are_found_with_owner_and_deadline(language):
    summary = SUMMARIES[language]
    found = extract(summary, DAY)
    assert [(i.owner, i.due.date) for i in found.items] == [
        ("Lena", date(2026, 12, 4)),
        (WHO_RECORDED[language], date(2026, 12, 4)),
        ("Jonas", date(2026, 12, 31)),
        (None, None),
    ]
    assert found.items[3].due_text is None
    # Only the action items: the open questions after them are not tasks, and the list can stand in.
    lines = summary.splitlines()
    ((start, end),) = left_out(found)
    assert end - start == 6 and lines[end].startswith("## ")
    assert [d.text for d in decisions(summary)] == [lines[4].removeprefix("- ")]


ME = ("ich", "Ich", "jag", "mig", "jeg", "Jeg", "me", "je", "Je", "moi", "ik", "Ik", "mij")


def test_the_person_who_recorded_is_named_in_each_language():
    names = SpeakerNames({}, me="Kari")
    assert {names.person(word) for word in ME} == {"Kari"}
    # Someone can be called Jag, Mig or Moi.
    others = ["Lena", "Jag", "Mig", "Moi", "Mij", "JE", "IK"]
    assert [names.person(name) for name in others] == others


@pytest.mark.parametrize("line", [
    "Eg skal sende TASK-A", "Eg tek TASK-A", "Jeg må sende TASK-A", "I will send TASK-A",
    "Je vais envoyer TASK-A", "Je m'occupe de TASK-A", "Ik stuur TASK-A", "Ik ga TASK-A versturen",
])
def test_the_person_who_recorded_says_what_they_do(line):
    (item,) = extract(f"## Tiltak\n- {line} - fredag", DAY).items
    assert (item.task, item.owner, item.due_text) == (line, line.split()[0], "fredag")


@pytest.mark.parametrize(
    "words", LANGUAGES, ids=("en", "no", "sv", "da", "de", "nn", "later", "more", "fr", "nl", "half")
)
def test_every_heading_of_a_language_is_known_as_what_it_is(words):
    for kind in ("action", "decision", "question", "topic", "other"):
        for name in words.listed(kind):
            assert section_kind(name) == (None if kind == "other" else kind), name
    if words not in (NYNORSK, LATER_WORDS, MORE_WORDS, HALF_TRANSLATED):
        assert len(words.listed("months")) == 12 and len(words.listed("weekdays")) == 7
        empty = {f.name for f in fields(words) if not getattr(words, f.name)}
        # English has no article that can be "it", and "want" is not in its does_pattern.
        assert empty <= {
            "it", "within_pattern", "ordinal_pattern", "part_of_today", "period_pattern", "first_me_pattern",
            "short_me_pattern", "wants_pattern",
        }  # fmt: skip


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


def test_a_word_before_a_deadline_does_not_leave_out_what_it_says_in_another_language():
    """The page shows the day alone after a word in "by"."""
    by, before = ({word for words in LANGUAGES for word in words.listed(f)} for f in ("by", "before"))
    assert not by & before
    found = extract("## Åtgärder\n- Skicka avtalet - Kari - innan 18 december", DAY)
    assert found.items[0].due.date == date(2026, 12, 18) and left_out(found) == []


@pytest.mark.parametrize(
    "words",
    (SWEDISH, DANISH, GERMAN, FRENCH, DUTCH, HALF_TRANSLATED),
    ids=("sv", "da", "de", "fr", "nl", "half"),
)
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
        ("le 5 décembre", date(2026, 12, 5), False),
        ("d'ici le 5 décembre 2027", date(2027, 12, 5), False),
        ("vendredi 8 janvier", date(2027, 1, 8), False),
        ("1er février", date(2027, 2, 1), False),
        ("aujourd’hui", date(2026, 12, 3), False),
        ("pour demain", date(2026, 12, 4), False),
        ("après-demain", date(2026, 12, 5), False),
        ("au plus tard vendredi", date(2026, 12, 4), True),
        ("vendredi au plus tard", date(2026, 12, 4), True),
        ("avant lundi", date(2026, 12, 7), True),
        ("lundi matin", date(2026, 12, 7), True),
        ("lundi à 14h30", date(2026, 12, 7), True),
        ("lundi à 14 h", date(2026, 12, 7), True),
        ("cette semaine", date(2026, 12, 4), True),
        ("d'ici la fin de la semaine", date(2026, 12, 4), True),
        ("la semaine prochaine", date(2026, 12, 11), True),
        ("d'ici la fin de la semaine prochaine", date(2026, 12, 11), True),
        ("dans deux semaines", date(2026, 12, 17), True),
        ("d'ici 3 jours", date(2026, 12, 6), True),
        ("d’ici une semaine", date(2026, 12, 10), True),
        ("avant la fin du mois", date(2026, 12, 31), True),
        ("fin janvier", date(2027, 1, 31), True),
        ("semaine 2", date(2027, 1, 15), True),
        ("avant Noël", date(2026, 12, 23), True),
        ("op 5 december", date(2026, 12, 5), False),
        ("vrijdag 8 januari", date(2027, 1, 8), False),
        ("15 maart 2027", date(2027, 3, 15), False),
        ("1 mei", date(2027, 5, 1), False),
        ("vandaag", date(2026, 12, 3), False),
        ("uiterlijk morgen", date(2026, 12, 4), False),
        ("overmorgen", date(2026, 12, 5), False),
        ("uiterlijk vrijdag", date(2026, 12, 4), True),
        ("vóór maandag", date(2026, 12, 7), True),
        ("komende maandag", date(2026, 12, 7), True),
        ("maandag a.s.", date(2026, 12, 7), True),
        ("maandagochtend", date(2026, 12, 7), True),
        ("maandag om 14.30 uur", date(2026, 12, 7), True),
        ("deze week", date(2026, 12, 4), True),
        ("eind van de week", date(2026, 12, 4), True),
        ("volgende week", date(2026, 12, 11), True),
        ("voor het einde van volgende week", date(2026, 12, 11), True),
        ("over twee weken", date(2026, 12, 17), True),
        ("over een week", date(2026, 12, 10), True),
        ("binnen 3 dagen", date(2026, 12, 6), True),
        ("voor het einde van de maand", date(2026, 12, 31), True),
        ("eind januari", date(2027, 1, 31), True),
        ("week 2", date(2027, 1, 15), True),
        ("voor kerst", date(2026, 12, 23), True),
    ],
)
def test_deadlines_that_are_clear(text, day, approximate):
    due = parse_due(text, DAY)
    assert (due.date, due.approximate) == (day, approximate)


@pytest.mark.parametrize("text", [
    "bald", "nächsten Freitag", "nästa fredag", "næste fredag", "bientôt", "vendredi prochain",
    "volgende vrijdag", "binnenkort",
    # More than two weeks, in English and Norwegian.
    "over 2 weeks", "over to uker", "over 1 week",
])
def test_deadlines_that_are_not_clear_get_no_date(text):
    assert parse_due(text, DAY).date is None


def test_a_table_and_labels_in_brackets():
    table = "## Maßnahmen\n| Aufgabe | Verantwortlich | Frist |\n|---|---|---|\n| Testen | Lena | Freitag |\n"
    labelled = "## Åtgärder\n- Testa (ansvarig: Lena, deadline: fredag)\n"
    for summary in (table, labelled):
        ((owner, due),) = [(i.owner, i.due.date) for i in extract(summary, DAY).items]
        assert (owner, due) == ("Lena", date(2026, 12, 4))


def test_french_and_dutch_lines_in_other_shapes():
    people = frozenset({"Kari", "Ola"})
    summary = """## Points d’action :
| Tâche | Responsable : | Échéance : |
|---|---|---|
| Tester | Kari | vendredi |

Volgende stappen:
- Offerte sturen (verantwoordelijke: Ola, deadline: vrijdag)
- Kari et Ola envoient l'offre
- Kari et Ola vont envoyer l'offre
- Kari en Ola gaan testen
- Kari: de klant bellen
- Tester - l'équipe commerciale - vendredi
- Testen - het verkoopteam - vrijdag
- Tester - l'équipe de Berg - vendredi
"""
    found = extract(summary, DAY, people).items
    assert [i.owner for i in found] == [
        "Kari", "Ola", None, "Kari et Ola", "Kari en Ola", "Kari", "l'équipe commerciale",
        "het verkoopteam", None,
    ]
    assert [i.due.date for i in found[:2]] == [date(2026, 12, 4)] * 2


def test_a_heading_with_an_apostrophe_needs_no_marks():
    for heading in ("Points d'action :", "Points d’action:", "**Plan d'action**", "To-do's:"):
        assert len(extract(f"{heading}\n- Tester - Lena - vendredi\n", DAY).items) == 1, heading
    # The earlier versions did not know them so.
    assert extract("To-do's:\n- Testen - Lena - Freitag\n", DAY, version=4).items == []


@pytest.mark.parametrize("line, owner", [
    # "Et" and "en" are articles in Norwegian, and "Will" can be the start of a question or a name.
    ("Bestille et Teams-rom - Kari - fredag", "Kari"),
    ("Bestille en Tesla - Kari - fredag", "Kari"),
    ("Bestill et Teams-rom - fredag - Kari", "Kari"),
    ("Will finalise the contract", None),
    ("Kari finalise le contrat", "Kari"),
    ("Kari met the customer", None),
    ("Kari bellen", None),
    ("alle - Sjekke en Tesla - en uke", None),
    ("Berit - Bestille et Teams-rom - fredag", None),
    ("Envoyer l'offre - Julien et Camille - vendredi", "Julien et Camille"),
    ("Offerte sturen - Daan en Lotte - vrijdag", "Daan en Lotte"),
    ("Tester - Kari et Camille - vendredi", "Kari et Camille"),
    ("Bestill et Teams-rom - til kunden - Kari", "Kari"),
    ("Check it - Head of Sales - Friday", None),
    ("Renew it for the van - service contract - Friday", None),
    ("Envoyer l'offre - le service commercial - vendredi", "le service commercial"),
])
def test_words_that_mean_something_else_in_another_language(line, owner):
    (item,) = extract(f"## Tiltak\n- {line}\n", DAY, frozenset({"Kari", "Will"})).items
    assert item.owner == owner


GERMAN_TABLE = """## Aufgaben

| Aufgabe | Wer | Wie | Bis wann |
|---|---|---|---|
| Testen | {} | Telefon | Freitag |
"""


def test_the_dutch_word_for_who_is_how_in_german(tmp_path, monkeypatch):
    found = extract(GERMAN_TABLE.format("Lena"), DAY)
    assert [i.owner for i in found.items] == ["Lena"]
    # The list does not say how.
    assert left_out(found) == []
    (item,) = extract(GERMAN_TABLE.format("Lena").replace("| Wer | Wie |", "| Wo | Wie |"), DAY).items
    assert item.owner is None
    dutch = "## Actiepunten\n\n| Taak | Wie | Wanneer |\n|---|---|---|\n| Testen | Lotte | vrijdag |\n"
    found = extract(dutch, DAY)
    assert [(i.task, i.owner, i.due.date) for i in found.items] == [("Testen", "Lotte", date(2026, 12, 4))]
    assert len(left_out(found)) == 1

    # Nor does an older meeting that is read again get another owner.
    conn = connect(make_deps(tmp_path, monkeypatch).db_path)
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
    body = GERMAN_TABLE.format("Lena")
    summary = store.add_summary(
        conn, meeting.id, engine="e", model="m", template_id=None, body_markdown=body
    )
    conn.execute("UPDATE action_item_runs SET words = 4")
    assert store.reread_action_items(conn, meeting.id, summary.id, body)
    assert [i.owner for i in items(conn, meeting.id)] == ["Lena"]
    conn.close()


def test_a_column_of_what_is_taken_is_not_the_task():
    table = "## Tasks\n\n| Task | Owner | Taken |\n|---|---|---|\n| Send it | Kari | yes |\n"
    assert [(i.task, i.owner) for i in extract(table, DAY).items] == [("Send it", "Kari")]
    for heads in ("Taken | Wie | Wanneer", "Taken | Verantwoordelijke | Deadline"):
        dutch = f"## Actiepunten\n\n| {heads} |\n|---|---|---|\n| Testen | Lotte | vrijdag |\n"
        found = extract(dutch, DAY)
        assert [(i.task, i.owner) for i in found.items] == [("Testen", "Lotte")]
        assert len(left_out(found)) == 1


def test_a_french_summary_as_a_model_wrote_it():
    """Qwen3 14B, for the invented bakery meeting."""
    found = extract(
        "# Éléments à traiter  \n"
        "- Prévenir le journal de la nouvelle date d’ouverture – Julien – dès demain.  \n"
        "- Imprimer les nouvelles étiquettes de prix – Camille – d’ici vendredi.  \n"
        "- Appeler l’électricien pour les lampes – me – avant Noël.\n",
        DAY,
    )
    assert [(i.owner, i.due.date) for i in found.items] == [
        ("Julien", date(2026, 12, 4)), ("Camille", date(2026, 12, 4)), ("me", date(2026, 12, 23)),
    ]


def test_a_deadline_that_only_starts_on_a_day_keeps_its_word():
    (item,) = extract("## Actiepunten\n- Testen - Lotte - vanaf 5 januari\n", DAY).items
    assert item.due == Due(date(2027, 1, 5)) and not _is_day_alone(item.due_text, item.due.date)


def test_a_heading_of_two_names_needs_someone_the_app_knows_when_it_may_be_a_task():
    for label, owner in (("Kari et Camille", "Kari et Camille"), ("Bestille et Teams-rom", None)):
        summary = f"## Tiltak\n### {label}\n- Tester\n"
        assert extract(summary, DAY, frozenset({"Kari"})).items[0].owner == owner


def test_group_labels():
    summary = (
        "## Aufgaben\n### Lena\n- Testen\n### Sonstiges\n- Aufräumen\n### Nach dem Start\n- Messen\n"
        "### Till\n- Planen\n### Till nästa möte\n- Läsa\n"
    )
    assert [i.owner for i in extract(summary, DAY).items] == ["Lena", None, None, "Till", None]


def test_an_unsure_owner_is_no_owner():
    for owner in ("vermutlich Lena", "Lena oder Jonas", "kanske Lena", "Lena eller Jonas",
                  "måske Lena", "peut-être Lena", "Lena ou Jonas", "misschien Lena"):
        assert extract(f"## Aufgaben\n- Testen - {owner} - Freitag\n", DAY).items[0].owner is None, owner


def test_words_that_are_first_names_too_stay_owners():
    # As a label over a group, "Andra" and "Alla" are "Others" and "Everyone"; the section stays shown then.
    for name in ("Inga", "Till", "Andra", "Alla", "Mai", "Ab", "Mei", "Avril", "Anders",
                 "Allen"):
        assert extract(f"## Aufgaben\n- Testen - {name} - Freitag\n", DAY).items[0].owner == name
    for name in ("Inga", "Till", "Till Berg", "Mai", "Ab", "Mei", "Avril", "Anders", "Allen", "Na Li"):
        assert extract(f"## Aufgaben\n### {name}\n- Testen\n", DAY).items[0].owner == name


@pytest.mark.parametrize("name", [
    "Handlingar", "Uppföljande uppgifter", "Opfølgende opgaver", "Opfølgende handlinger",
    "Oppfølgende oppgaver", "Handlungsaufgaben", "Folgeaufgaben",
])
def test_headings_that_small_models_use_for_the_action_items(name):
    for heading in (f"# {name}", f"## {name}:", f"**{name}**", f"## **{name}**"):
        found = extract(f"## Beslut\n- Klart\n\n{heading}\n- Testa - Lena - 2026-12-18\n", DAY)
        assert [(i.task, i.owner, i.due.date) for i in found.items] == [("Testa", "Lena", date(2026, 12, 18))]


@pytest.mark.parametrize("line", ["Inga handlingar", "Ingen opfølgende opgaver", "Keine Handlungsaufgaben"])
def test_a_line_that_says_there_are_none_of_them_is_not_one(line):
    assert extract(f"## Aufgaben\n- {line}\n", DAY).items == []


def test_an_older_version_reads_a_line_as_it_did():
    # It did not know "owners:", so it saw seven words for the owner, and kept the line whole.
    summary = "## Action items\n- Send it - Owners: Kari, Ola, Per, Anne and Ida - Friday\n"
    now, before = (extract(summary, DAY, version=version).items[0] for version in (VERSION, 2))
    assert (now.task, now.owner) == ("Send it", "Kari, Ola, Per, Anne and Ida")
    assert before.task == "Send it - Owners: Kari, Ola, Per, Anne and Ida - Friday"


@pytest.mark.parametrize("words", [3, 4])
def test_older_french_and_dutch_meetings_are_read_once_more(tmp_path, monkeypatch, words):
    """The headings were in English then, and "non précisé" and "Aucun" were a deadline and a name."""
    conn = connect(make_deps(tmp_path, monkeypatch).db_path)
    def add(body: str, *rows: tuple[str, str | None, str | None]) -> int:
        meeting = store.create_notes_meeting(
            conn, title="Sync", space="work", engine="claude_api", started_at="2026-12-03T12:00:00+00:00"
        )
        read_by_0_3_1(conn, meeting.id, body, *((*row, 0) for row in rows))
        conn.execute("UPDATE action_item_runs SET words = ? WHERE meeting_id = ?", (words, meeting.id))
        return meeting.id

    sentence = "Aucune action n'a été définie pendant la réunion."
    english = add(
        "## Action items\n- Appeler Berg - Aucun - non précisé\n- Tester - Lena - vendredi\n"
        "- Supprimé - Lena - vendredi",
        ("Appeler Berg", "Aucun", "non précisé"), ("Tester", "Lena", "vendredi"),
    )
    empty = add(f"## Action items\n- {sentence}", (sentence, None, None))
    dutch = add("## Actiepunten\n- Berg bellen - Lena - vrijdag")
    assert store.backfill_action_items(conn) == 3
    found = {
        meeting_id: {(i.task, i.owner, i.due_text, i.due_date) for i in items(conn, meeting_id)}
        for meeting_id in (english, empty, dutch)
    }
    # What the person deleted stays away.
    assert found == {
        english: {("Appeler Berg", None, None, None), ("Tester", "Lena", "vendredi", "2026-12-04")},
        empty: set(),
        dutch: {("Berg bellen", "Lena", "vrijdag", "2026-12-04")},
    }
    conn.close()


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
             task.lower() if source == "summary" else None, int(source == "summary"), DAY.isoformat(),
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
    earlier = "- Gone - me - Friday\n- Merket - Lena - not stated"
    add(5, f"## Next steps\n{earlier}\n## Åtgärder\n- Ny - Lena - fredag\n")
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
        "## Actions\n### Tâches", "## Tasks\n**Suivi**", "## Action items\nTaken:",
        "## Action items\n### Aufgaben", "## Oppgaver\n### Handlinger", "## Tiltak\n### Oppgåver",
        "## Action items\n**To-do**",
        "## Action items\n### Handlingar", "## Action items\n**Handlungsaufgaben**",
        "**Action items**\nTo-do:", "# Follow up\n## Zusammenfassung\nText.\n## Aufgaben",
        # The same tasks in both.
        "## Next steps\n- Planen - me - Friday\n- Testen (Verantwortlich: Lena, Frist: Freitag)\n## Aufgaben",
    ]
    deleted = "- Testen (Verantwortlich: Lena, Frist: Freitag)\n- Planen - Lena - Freitag\n"
    for meeting_id, heading in enumerate(known, start=10):
        add(meeting_id, f"{heading}\n{deleted}")
    add(9, "## Oppgåver\n- Teste - Lena - fredag\n")
    # What was deleted from the first list stays away, and the ticked one is kept.
    add(100, f"## Action items\n{earlier}\n## Handlingar\n- Ny - Lena - fredag\n")
    add_item(4, 100, "Merket", "summary", 1)
    before = {row[0]: tuple(row) for row in old.execute("SELECT * FROM action_items")}
    old.close()

    conn = connect(deps.db_path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == known_version()
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert store.backfill_action_items(conn) == 10 + len(known)
    assert store.backfill_action_items(conn) == 0
    conn.close()

    with client_for(deps) as client:
        found = {}
        for item in client.get("/action-items").json():
            found.setdefault(item["meeting_id"], set()).add((item["task"], item["source"], item["done"]))
        # The interface leaves a section out of the summary only when its items are in the list.
        sections = {n: client.get(f"/meetings/{n}").json()["summary"] for n in (*range(1, 10), 100)}
    assert found == {
        1: {("Testen", "summary", False), ("Follow-up planen", "summary", False)},
        2: {("Testen", "summary", False)},
        3: {("Testen", "summary", False)},
        4: {("Teste", "manual", False), ("Rydde", "summary", False)},
        5: {("Merket", "summary", True), ("Ny", "summary", False)},
        6: {("Testa", "summary", True)},
        7: {("Neu", "summary", False)},
        8: {("Send it", "summary", False), ("Testen", "summary", False)},
        9: {("Teste", "summary", False)},
        100: {("Merket", "summary", True), ("Ny", "summary", False)},
    }
    assert [n for n, section in sections.items() if not section["action_item_lines"]] == [4, 7]

    conn = connect(deps.db_path)
    columns = len(before[1])
    rows = {row["id"]: tuple(row)[:columns] for row in conn.execute("SELECT * FROM action_items")}
    assert conn.execute("SELECT in_summary FROM action_items WHERE id = 3").fetchone()[0] == 1
    assert {key: rows[key] for key in before if key != 3} == {key: before[key] for key in before if key != 3}
    conn.close()


def test_an_older_meeting_gets_the_owners_and_deadlines_that_were_lost(tmp_path, monkeypatch):
    conn = connect(make_deps(tmp_path, monkeypatch).db_path)
    meeting = store.create_notes_meeting(
        conn, title="Sync", space="work", engine="claude_api", started_at="2026-12-03T12:00:00+00:00"
    )
    store.add_speaker(conn, meeting.id, "Lars")
    body = (
        "## Action items\n- Send it - Ola og Kari - uke 51\n- Lars - Call Berg - not stated\n"
        "- Check it - in the test room - Kari - Friday\n- Pay it - Ola og Kari - Friday\n"
        "- task - owner - deadline\n"
    )
    # What 0.3.1 made of it.
    summary = store.add_summary(
        conn, meeting.id, engine="e", model="m", template_id=None, body_markdown="## Summary\nNothing.\n"
    )
    conn.execute("UPDATE summaries SET body_markdown = ? WHERE id = ?", (body, summary.id))
    conn.execute("UPDATE action_item_runs SET words = 1")
    for position, (task, due, done, edited) in enumerate((
        ("Send it", "uke 51", 1, 0), ("Lars", None, 0, 0),
        ("Check it - in the test room - Kari - Friday", None, 0, 0), ("Pay all of it", "Friday", 0, 1),
        ("task", "deadline", 0, 0),
    )):
        conn.execute(
            "INSERT INTO action_items (meeting_id, position, task, due_text, done, edited, source,"
            " summary_id, match_key, in_summary, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, 'summary', ?, ?, 1, 't', 't')",
            (meeting.id, position, task, due, done, edited, summary.id,
             "pay it" if edited else match_key(task)),
        )
    assert store.backfill_action_items(conn) == 1
    columns = "task, owner, due_text, due_date, done, updated_at = 't'"
    rows = [tuple(r) for r in conn.execute(f"SELECT {columns} FROM action_items ORDER BY position")]
    assert rows == [
        ("Send it", "Ola og Kari", "uke 51", "2026-12-18", 1, 0),
        ("Call Berg", "Lars", None, None, 0, 0),
        ("Check it - in the test room", "Kari", "Friday", "2026-12-04", 0, 0),
        # Changed by the person, so it stays.
        ("Pay all of it", None, "Friday", None, 0, 1),
        # Nothing is taken away by itself.
        ("task", None, "deadline", None, 0, 1),
    ]
    # Writing the summary again finds the same items, also the one that was changed.
    store.add_summary(conn, meeting.id, engine="e", model="m", template_id=None, body_markdown=body)
    tasks = [r[0] for r in conn.execute("SELECT task FROM action_items ORDER BY position")]
    assert tasks == ["Send it", "Call Berg", "Check it - in the test room", "Pay all of it"]
    conn.close()


def read_by_0_3_1(conn, meeting_id, body, *rows):
    """A summary with the items that 0.3.1 took from it: task, owner, deadline and done of each."""
    summary = store.add_summary(
        conn, meeting_id, engine="e", model="m", template_id=None, body_markdown="## Summary\nNothing.\n"
    )
    conn.execute("UPDATE summaries SET body_markdown = ? WHERE id = ?", (body, summary.id))
    conn.execute("UPDATE action_item_runs SET words = 1")
    for position, (task, owner, due, done) in enumerate(rows):
        conn.execute(
            "INSERT INTO action_items (meeting_id, position, task, owner, due_text, done, source, summary_id,"
            " match_key, in_summary, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, 'summary', ?, ?, 1, 't', 't')",
            (meeting_id, position, task, owner, due, done, summary.id, match_key(task)),
        )
    return summary


def test_an_older_meeting_with_a_named_speaker_and_an_item_typed_in(tmp_path, monkeypatch, caplog):
    conn = connect(make_deps(tmp_path, monkeypatch).db_path)
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
    store.add_speaker(conn, meeting.id, "Kari")
    body = "## Action items\n### Kari\n- Kari skal sende TASK-A\n- Book TASK-B\n"
    rows = ("Kari skal sende TASK-A", "Kari", None, 0), ("Book TASK-B", "Kari", None, 1)
    read_by_0_3_1(conn, meeting.id, body, *rows)
    store.add_action_item(conn, meeting.id, task="Call TASK-C", owner=None, due_text=None)
    assert store.backfill_action_items(conn) == 1 and not caplog.records
    assert {(i.task, i.owner, i.done, i.source) for i in items(conn, meeting.id)} == {
        ("Kari skal sende TASK-A", "Kari", False, "summary"),
        ("Book TASK-B", "Kari", True, "summary"),
        ("Call TASK-C", None, False, "manual"),
    }
    conn.close()


def test_a_deleted_item_is_told_from_the_others_or_nothing_is_changed(tmp_path, monkeypatch):
    # 0.3.1 kept only "Lars" of each of these lines.
    body = "## Action items\n- Lars - Call TASK-A - not stated\n- Lars - Send TASK-B - {}\n"
    for due, stored, expected, taken in (
        # The first was deleted and the second ticked.
        ("Friday", ("Lars", None, "Friday", 1), ("Send TASK-B", "Lars", "Friday", True), True),
        # One of them was deleted, but either could be: the summary goes on showing its own lines.
        ("not stated", ("Lars", None, None, 1), ("Lars", None, None, True), False),
    ):
        deps = make_deps(tmp_path / due, monkeypatch)
        conn = connect(deps.db_path)
        meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
        store.add_speaker(conn, meeting.id, "Lars")
        read_by_0_3_1(conn, meeting.id, body.format(due), stored)
        assert store.backfill_action_items(conn) == int(taken)
        assert [(i.task, i.owner, i.due_text, i.done) for i in items(conn, meeting.id)] == [expected]
        assert (store.action_items_taken_from(conn, meeting.id) is not None) == taken
        # Nobody saw the whole of the deleted one in the list.
        assert listed(conn, meeting.id) == []
        conn.close()


def test_a_ticked_item_of_an_earlier_summary_is_not_taken_for_a_line_of_this_one(tmp_path, monkeypatch):
    # 0.3.1 called all of these "Kari". The first is deleted, and the third is from the summary before.
    conn = connect(make_deps(tmp_path, monkeypatch).db_path)
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
    store.add_speaker(conn, meeting.id, "Kari")
    read_by_0_3_1(
        conn, meeting.id, "## Action items\n- Kari - Call Berg - Friday\n- Kari - Order chairs - Monday",
        ("Kari", None, "Monday", 0), ("Kari", None, "Tuesday", 1),
    )
    conn.execute("UPDATE action_items SET in_summary = 0 WHERE done = 1")
    assert store.backfill_action_items(conn) == 1
    assert {(i.task, i.owner, i.due_text, i.done) for i in items(conn, meeting.id)} == {
        ("Order chairs", "Kari", "Monday", False), ("Kari", None, "Tuesday", True)
    }
    assert listed(conn, meeting.id) == []
    conn.close()


def test_an_owner_stays_on_the_page_when_the_participant_gets_another_name(tmp_path, monkeypatch):
    conn = connect(make_deps(tmp_path, monkeypatch).db_path)
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
    name = "Anne Marie Berg Hansen"
    speaker = store.add_speaker(conn, meeting.id, name)
    body = f"## Action items\n- Send it - {name} - Friday"
    store.add_summary(conn, meeting.id, engine="e", model="m", template_id=None, body_markdown=body)
    store.rename_speaker(conn, meeting.id, speaker.label, "Anne")
    assert [i.owner for i in items(conn, meeting.id)] == [name]
    assert listed(conn, meeting.id) == body.split("\n")
    conn.close()


def test_an_older_item_keeps_the_owner_that_the_app_would_not_take_now(tmp_path, monkeypatch):
    # 0.3.1 took any label for an owner. The second item is done and gone from the summary.
    conn = connect(make_deps(tmp_path, monkeypatch).db_path)
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
    lines = "- Send TASK-A\n- Call TASK-B - Friday\n- Pay TASK-C - Kari/Ola - Friday"
    body = f"## Action items\n### de Vries\n{lines}"
    read_by_0_3_1(
        conn, meeting.id, body, ("Send TASK-A", "de Vries", None, 0), ("Order TASK-D", "de Vries", None, 1),
        ("Call TASK-B - Friday", "de Vries", None, 0), ("Pay TASK-C", "de Vries", "Friday", 0),
    )
    conn.execute("UPDATE action_items SET in_summary = 0 WHERE done = 1")
    assert store.backfill_action_items(conn) == 1

    def owners():
        return {i.task: (i.owner, i.done) for i in items(conn, meeting.id)}

    expected = {
        "Send TASK-A": ("de Vries", False), "Call TASK-B": ("de Vries", False),
        "Order TASK-D": ("de Vries", True),
        # The line itself says who.
        "Pay TASK-C": ("Kari/Ola", False),
    }
    assert owners() == expected
    # An edit elsewhere in the text leaves them alone, and the new line is read as it is.
    summary = store.latest_summary(conn, meeting.id)
    new = f"Intro.\n\x0b\n{body}\n- Try TASK-E - Ida - Monday"
    store.rewrite_summary(conn, summary, new.replace("\n", "\r\n"))
    assert owners() == {**expected, "Try TASK-E": ("Ida", False)}
    # An edit of the line is what the person wants.
    summary = store.latest_summary(conn, meeting.id)
    store.rewrite_summary(conn, summary, "## Action items\n- Send TASK-A - Ida - Friday")
    assert owners() == {"Send TASK-A": ("Ida", False), "Order TASK-D": ("de Vries", True)}
    conn.close()


def test_an_older_item_never_loses_words_that_are_not_read_as_owner_or_deadline(tmp_path, monkeypatch):
    conn = connect(make_deps(tmp_path, monkeypatch).db_path)
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
    line = "Send TASK-A - to Berg only - probably Kari - Friday"
    body = f"## Action items\n- {line}\n- Send TASK-B - to Berg only - not stated - Friday"
    read_by_0_3_1(conn, meeting.id, body, (line, None, None, 1), (body.splitlines()[2][2:], None, None, 0))
    assert store.backfill_action_items(conn) == 1
    assert {(i.task, i.owner, i.due_text, i.done) for i in items(conn, meeting.id)} == {
        (line, None, None, True), ("Send TASK-B - to Berg only", None, "Friday", False)
    }
    conn.close()


def test_a_day_that_was_taken_for_the_owner_is_put_back_in_its_span(tmp_path, monkeypatch):
    conn = connect(make_deps(tmp_path, monkeypatch).db_path)
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
    store.add_speaker(conn, meeting.id, "Kari")
    lines = "Kari will cover TASK-A - Monday - Friday", "Cover TASK-B - January - March"
    read_by_0_3_1(
        conn, meeting.id, "## Action items\n" + "\n".join(f"- {line}" for line in lines),
        ("Kari will cover TASK-A", "Monday", "Friday", 1), ("Cover TASK-B", "January", "March", 0),
    )
    assert store.backfill_action_items(conn) == 1
    assert {(i.task, i.owner, i.done) for i in items(conn, meeting.id)} == {
        (lines[0], "Kari", True), (lines[1], None, False)
    }
    conn.close()


def test_a_new_summary_of_an_older_meeting_keeps_the_ticks(tmp_path, monkeypatch):
    # The start did not get to this meeting before the person wrote in it.
    body = "## Action items\n- Kari - Send TASK-A - Friday\n- Send TASK-B - to Berg - Kari - Monday"
    for again in ("edit", "redo"):
        conn = connect(make_deps(tmp_path / again, monkeypatch).db_path)
        meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
        store.add_speaker(conn, meeting.id, "Kari")
        summary = read_by_0_3_1(
            conn, meeting.id, body,
            ("Kari", None, "Friday", 1), ("Send TASK-B - to Berg - Kari - Monday", None, None, 1),
        )
        if again == "edit":
            store.rewrite_summary(conn, summary, f"Intro.\n\n{body}")
        else:
            store.add_summary(
                conn, meeting.id, engine="e", model="m", template_id=None, body_markdown=body
            )
        assert {(i.task, i.owner, i.done, i.in_summary) for i in items(conn, meeting.id)} == {
            ("Send TASK-A", "Kari", True, True), ("Send TASK-B - to Berg", "Kari", True, True)
        }
        conn.close()


def test_an_edit_after_one_whose_items_were_not_taken_gives_the_items_of_the_text(tmp_path, monkeypatch):
    conn = connect(make_deps(tmp_path, monkeypatch).db_path)
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
    text = "## Action items\n- Send TASK-A - Kari - {}\n"
    summary = store.add_summary(
        conn, meeting.id, engine="e", model="m", template_id=None, body_markdown=text.format("Friday")
    )
    with monkeypatch.context() as broken:
        broken.setattr(store, "sync_action_items", lambda *args, **kwargs: 1 / 0)
        summary = store.rewrite_summary(conn, summary, text.format("Monday"))
    assert [i.due_text for i in items(conn, meeting.id)] == ["Friday"]
    store.rewrite_summary(conn, summary, f"Intro.\n{text.format('Monday')}")
    assert [i.due_text for i in items(conn, meeting.id)] == ["Monday"]
    conn.close()


def test_a_new_summary_is_taken_also_when_the_one_before_cannot_be_read_again(tmp_path, monkeypatch, caplog):
    conn = connect(make_deps(tmp_path, monkeypatch).db_path)
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
    read_by_0_3_1(conn, meeting.id, "## Action items\n- Send TASK-A", ("Send TASK-A", None, None, 1))
    monkeypatch.setattr(store, "reread_action_items", lambda *args: 1 / 0)
    store.add_summary(
        conn, meeting.id, engine="e", model="m", template_id=None,
        body_markdown="## Action items\n- Send TASK-A - Kari - Friday",
    )
    assert [(i.task, i.owner, i.done) for i in items(conn, meeting.id)] == [("Send TASK-A", "Kari", True)]
    assert "not read again: ZeroDivisionError" in caplog.text
    conn.close()


@pytest.mark.parametrize("again", ["edit", "redo"])
def test_a_tick_and_an_owner_stay_when_someone_gets_another_name(tmp_path, monkeypatch, again):
    conn = connect(make_deps(tmp_path, monkeypatch).db_path)
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
    speaker = store.add_speaker(conn, meeting.id, "Kari (Sales)")
    lines = [
        "- Kari (Sales) - Send TASK-A - Friday", "- Send TASK-B - Kari (Sales) - Friday",
        "- Lars - Send the TASK-C - Friday", "- Send TASK-D - Lars - Friday",
    ]

    def write(text):
        if again == "edit" and (summary := store.latest_summary(conn, meeting.id)):
            store.rewrite_summary(conn, summary, text)
        else:
            store.add_summary(
                conn, meeting.id, engine="e", model="m", template_id=None, body_markdown=text
            )

    def found():
        return {i.task: (i.owner, i.done, i.in_summary) for i in items(conn, meeting.id)}

    write("\n".join(["## Action items", *lines]))
    # Nobody knows a Lars yet, so the third line is all task.
    assert found() == {
        "Send TASK-A": ("Kari (Sales)", False, True), "Send TASK-B": ("Kari (Sales)", False, True),
        "Lars - Send the TASK-C": (None, False, True), "Send TASK-D": ("Lars", False, True),
    }
    for item in items(conn, meeting.id):
        store.update_action_item(conn, meeting.id, item.id, done=True)
    store.rename_speaker(conn, meeting.id, speaker.label, "Karin")
    store.add_speaker(conn, meeting.id, "Lars")
    for intro in ("Once.", "Twice."):
        write("\n".join([intro, "## Action items", *lines]))
        read = found()
        assert read == {
            "Send TASK-A": ("Kari (Sales)", True, True), "Send TASK-B": ("Kari (Sales)", True, True),
            "Send the TASK-C": ("Lars", True, True), "Send TASK-D": ("Lars", True, True),
        }
    write("## Action items\n- None")
    assert {(owner, done, there) for owner, done, there in found().values()} <= {
        ("Kari (Sales)", True, False), ("Lars", True, False)
    }
    assert len(found()) == 4
    conn.close()


def test_a_line_that_was_read_wrongly_is_put_right_once_the_app_knows_the_person(tmp_path, monkeypatch):
    conn = connect(make_deps(tmp_path, monkeypatch).db_path)
    for owner, people in (("Kari", ["Kari"]), ("Lars og Ola", ["Lars", "Ola"])):
        meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
        for names, expected in (([], (owner, "Testing", False)), (people, ("Testing", owner, True))):
            for name in names:
                store.add_speaker(conn, meeting.id, name)
            store.add_summary(
                conn, meeting.id, engine="e", model="m", template_id=None,
                body_markdown=f"## Action items\n- {owner} - Testing - Friday",
            )
            (item,) = items(conn, meeting.id)
            assert (item.task, item.owner, item.done) == expected
            store.update_action_item(conn, meeting.id, item.id, done=True)
    conn.close()


def test_an_older_item_with_the_whole_line_as_its_task_keeps_its_tick(tmp_path, monkeypatch):
    # The app can't tell which of the first two was deleted, so it did not read this meeting again.
    first = "## Action items\n- Lars - Call Berg - not stated\n- Lars - Order chairs - not stated\n"
    for again in ("edit", "redo"):
        conn = connect(make_deps(tmp_path / again, monkeypatch).db_path)
        meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
        store.add_speaker(conn, meeting.id, "Lars")
        body = f"{first}- [Send TASK-A](https://example.com/a) - Friday\n- Send TASK-B - Friday"
        summary = read_by_0_3_1(
            conn, meeting.id, body,
            ("Lars", None, None, 0), ("Send TASK-A - Friday", None, None, 1),
            ("Send TASK-B - Friday", None, None, 0),
        )
        changed = next(i for i in items(conn, meeting.id) if "TASK-B" in i.task)
        store.update_action_item(conn, meeting.id, changed.id, task="Send all of TASK-B")
        assert store.backfill_action_items(conn) == 0
        if again == "edit":
            store.rewrite_summary(conn, summary, f"Intro.\n\n{body}")
        else:
            store.add_summary(conn, meeting.id, engine="e", model="m", template_id=None, body_markdown=body)
        assert [
            (i.task, i.due_text, i.done, i.in_summary) for i in items(conn, meeting.id) if "TASK" in i.task
        ] == [("Send all of TASK-B", None, False, True), ("Send TASK-A", "Friday", True, True)]
        conn.close()


def test_the_head_of_a_table_is_part_of_its_lines(tmp_path, monkeypatch):
    conn = connect(make_deps(tmp_path, monkeypatch).db_path)
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
    table = "## Action items\n| Task | {} |\n|---|---|\n| Send TASK-A | Kari |"
    summary = store.add_summary(
        conn, meeting.id, engine="e", model="m", template_id=None, body_markdown=table.format("Owner")
    )
    (item,) = items(conn, meeting.id)
    store.update_action_item(conn, meeting.id, item.id, done=True)
    # A row that changed is still the same task.
    for head, owner, text in (
        ("Owner", "Lars", table.replace("Kari", "Lars")), ("Asked by", None, table),
        ("Deadline", None, table.replace("Kari", "Friday")),
    ):
        store.rewrite_summary(conn, summary, text.format(head))
        assert [(i.task, i.owner, i.done, i.in_summary) for i in items(conn, meeting.id)] == [
            ("Send TASK-A", owner, True, True)
        ]
    conn.close()


def test_a_line_of_someone_else_with_the_same_words_does_not_take_the_tick(tmp_path, monkeypatch):
    conn = connect(make_deps(tmp_path, monkeypatch).db_path)
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
    for lines in ("### Kari\n- Fill in it", "### Lars\n- Fill in it\n### Kari\n- Fill in it - Friday"):
        store.add_summary(
            conn, meeting.id, engine="e", model="m", template_id=None,
            body_markdown=f"## Action items\n{lines}",
        )
        if "Lars" not in lines:
            store.update_action_item(conn, meeting.id, items(conn, meeting.id)[0].id, done=True)
    assert {(i.owner, i.due_text, i.done) for i in items(conn, meeting.id)} == {
        ("Lars", None, False), ("Kari", "Friday", True)
    }
    conn.close()


def test_an_older_item_goes_to_the_line_with_its_day(tmp_path, monkeypatch):
    # The words of the first line are the task of the older item too, which has no line of its own.
    conn = connect(make_deps(tmp_path, monkeypatch).db_path)
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
    store.add_summary(
        conn, meeting.id, engine="e", model="m", template_id=None,
        body_markdown="## Action items\n- Send TASK-A - Kari - Friday",
    )
    conn.execute("UPDATE action_items SET done = 1, read_from = NULL")
    store.add_summary(
        conn, meeting.id, engine="e", model="m", template_id=None,
        body_markdown="## Action items\n### Kari\n- Send TASK-A\n- Send TASK-A - Kari - Friday",
    )
    assert {(i.task, i.owner, i.due_text, i.done) for i in items(conn, meeting.id)} == {
        ("Send TASK-A", "Kari", None, False), ("Send TASK-A", "Kari", "Friday", True)
    }
    conn.close()


def test_an_older_item_gets_its_deadline_under_a_name_that_is_not_known(tmp_path, monkeypatch):
    conn = connect(make_deps(tmp_path, monkeypatch).db_path)
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
    line = "Kari skal sende TASK-A - fredag"
    read_by_0_3_1(conn, meeting.id, f"## Tiltak\n### Kari\n- {line}", (line, "Kari", None, 0))
    assert store.backfill_action_items(conn) == 1
    assert [(i.task, i.owner, i.due_text) for i in items(conn, meeting.id)] == [
        ("Kari skal sende TASK-A", "Kari", "fredag")
    ]
    conn.close()


@pytest.mark.parametrize("again", ["edit", "redo"])
@pytest.mark.parametrize("ticked, rest, after, expected", [
    # Without someone the app knows, the first two are task "Kari", and the next two task "Send the offer".
    ("Kari - Call Berg - Friday", "", "Kari - Book Hotel - Tuesday", ("Book Hotel", "Kari", "Tuesday")),
    ("Send the offer - Lars - Friday", "", "Send the offer - to the new customer - Kari",
     ("Send the offer - to the new customer", "Kari", None)),
    ("Send the offer", "", "Send the offer - to the new customer - Kari",
     ("Send the offer - to the new customer", "Kari", None)),
    # Two lines that only differ in the day.
    ("Send the report - Kari - Friday", "Send the report - Kari - Monday", "Send the report - Kari - Monday",
     ("Send the report", "Kari", "Monday")),
    # And here an owner came to the one that is left.
    ("Send the report - Friday", "Send the report - Monday", "Send the report - Kari - Monday",
     ("Send the report", "Kari", "Monday")),
])
def test_a_tick_does_not_land_on_another_task(
    tmp_path, monkeypatch, again, ticked, rest, after, expected
):
    conn = connect(make_deps(tmp_path, monkeypatch).db_path)
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")

    def write(*lines):
        text = "\n".join(["## Action items", *(f"- {line}" for line in lines if line)])
        if again == "edit" and (summary := store.latest_summary(conn, meeting.id)):
            store.rewrite_summary(conn, summary, text)
        else:
            store.add_summary(
                conn, meeting.id, engine="e", model="m", template_id=None, body_markdown=text
            )

    write(ticked, rest)
    first = min(items(conn, meeting.id), key=lambda i: i.id)
    store.update_action_item(conn, meeting.id, first.id, done=True)
    store.add_speaker(conn, meeting.id, "Kari")
    write(after)
    assert {(i.task, i.owner, i.due_text, i.done, i.in_summary) for i in items(conn, meeting.id)} == {
        (*expected, False, True), (first.task, first.owner, first.due_text, True, False),
    }
    conn.close()


@pytest.mark.parametrize("again", ["edit", "redo"])
def test_a_tick_stays_on_its_line_among_tasks_that_look_alike(tmp_path, monkeypatch, again):
    conn = connect(make_deps(tmp_path, monkeypatch).db_path)
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
    lines = [
        "### Kari", "- Send the offer", "### Lars", "- Send the offer",
        # Only "Send the offer" too, until the app knows Ida.
        "### Budget and more", "- Send the offer - to Berg only - Ida", "- Send the offer - Friday",
    ]

    def write(lines):
        text = "\n".join(["## Action items", *lines])
        if again == "edit" and (summary := store.latest_summary(conn, meeting.id)):
            store.rewrite_summary(conn, summary, text)
        else:
            store.add_summary(
                conn, meeting.id, engine="e", model="m", template_id=None, body_markdown=text
            )

    write(lines)
    by_line = sorted(items(conn, meeting.id), key=lambda i: i.position)
    for n in (1, 2):
        store.update_action_item(conn, meeting.id, by_line[n].id, done=True)
    store.add_speaker(conn, meeting.id, "Ida")
    write(lines[2:])
    assert {(i.task, i.owner, i.due_text, i.done, i.in_summary) for i in items(conn, meeting.id)} == {
        ("Send the offer", "Lars", None, True, True),
        ("Send the offer - to Berg only", "Ida", None, True, True),
        ("Send the offer", None, "Friday", False, True),
    }
    conn.close()


@pytest.mark.parametrize("heading, owner", [
    ("", None), ("### Website launch in January", None), ("### Kari Berg", "Kari Berg"),
])
def test_an_edit_of_the_heading_over_a_task_reaches_the_list(tmp_path, monkeypatch, heading, owner):
    conn = connect(make_deps(tmp_path, monkeypatch).db_path)
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
    body = "## Action items\n{}\n- Send TASK-A\n- Call TASK-B"
    summary = read_by_0_3_1(
        conn, meeting.id, body.format("### de Vries"),
        ("Send TASK-A", "de Vries", None, 0), ("Call TASK-B", "de Vries", None, 1),
    )
    summary = store.rewrite_summary(conn, summary, "Intro.\n" + body.format("### de Vries"))
    assert {i.owner for i in items(conn, meeting.id)} == {"de Vries"}
    store.rewrite_summary(conn, summary, body.format(heading))
    assert [(i.task, i.owner, i.done) for i in items(conn, meeting.id)] == [
        ("Send TASK-A", owner, False), ("Call TASK-B", owner, True)
    ]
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
    assert not store.reread_action_items(conn, meeting.id, summary.id + 1, body)
    assert store.reread_action_items(conn, meeting.id, summary.id, body)
    assert not store.reread_action_items(conn, meeting.id, summary.id, body)
    assert store.action_items_taken_from(conn, meeting.id) == summary.id
    assert len(items(conn, meeting.id)) == 1
    conn.close()


def listed(conn, meeting_id):
    """The lines that the interface leaves out of the summary, because the list has them."""
    summary = store.latest_summary(conn, meeting_id)
    lines = summary.body_markdown.split("\n")
    return [line for start, end in store.listed_lines(conn, summary) for line in lines[start:end]]


def test_naming_someone_later_never_hides_a_task_that_the_list_does_not_have(tmp_path, monkeypatch):
    # Read with these names known, each of them is a whole line. In the list they have no owner, or another.
    for body, stored in (
        ("## Action items\n- Lars og Kari - Send the budget", ("Lars og Kari - Send the budget", None)),
        ("## Action items\n### Lars\n- Kari gets the list", ("Kari gets the list", "Lars")),
    ):
        conn = connect(make_deps(tmp_path / stored[0], monkeypatch).db_path)
        meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
        store.add_summary(conn, meeting.id, engine="e", model="m", template_id=None, body_markdown=body)
        before = listed(conn, meeting.id)
        assert before == body.split("\n")
        for name in ("Lars", "Kari"):
            store.add_speaker(conn, meeting.id, name)
            store.backfill_action_items(conn)
            assert [(i.task, i.owner) for i in items(conn, meeting.id)] == [stored]
            assert listed(conn, meeting.id) == before
        # Written again, the app knows them.
        store.add_summary(conn, meeting.id, engine="e", model="m", template_id=None, body_markdown=body)
        if "budget" in stored[0]:
            (item,) = items(conn, meeting.id)
            assert (item.task, item.owner) == ("Send the budget", "Lars og Kari")
            assert listed(conn, meeting.id) == body.split("\n")
        conn.close()


def test_the_section_stays_away_when_an_item_is_changed_or_deleted(tmp_path, monkeypatch):
    conn = connect(make_deps(tmp_path, monkeypatch).db_path)
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
    body = "## Action items\n- Send it - Lars - Friday\n- Call Berg - Kari - not stated"
    store.add_summary(conn, meeting.id, engine="e", model="m", template_id=None, body_markdown=body)
    send, call = items(conn, meeting.id)
    store.delete_action_item(conn, meeting.id, send.id)
    store.update_action_item(conn, meeting.id, call.id, owner=None)
    assert listed(conn, meeting.id) == body.split("\n")
    # Written again, the owner that was taken away is in the summary, and not in the list.
    store.add_summary(conn, meeting.id, engine="e", model="m", template_id=None, body_markdown=body)
    assert [(i.task, i.owner) for i in items(conn, meeting.id)] == [("Send it", "Lars"), ("Call Berg", None)]
    assert listed(conn, meeting.id) == []
    conn.close()


@pytest.mark.parametrize("change, line, is_listed", [
    ({"due_text": "2026-12-22"}, "Send it - Ola - 10 January", False),
    ({"owner": "Nora"}, "Send it - Lars - Friday", False),
    ({"task": "Send the offer"}, "Send it - Lars - Friday", False),
    ({"owner": "Ola"}, "Send it - Ola - Friday", True),
    ({"done": True}, "Send it - Lars - Friday", True),
])
def test_a_changed_item_stands_in_only_for_what_it_says(tmp_path, monkeypatch, change, line, is_listed):
    conn = connect(make_deps(tmp_path, monkeypatch).db_path)
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
    body = "## Action items\n- Send it - Lars - Friday"
    redo = {"engine": "e", "model": "m", "template_id": None}
    first = store.add_summary(conn, meeting.id, body_markdown=body, **redo)
    (item,) = items(conn, meeting.id)
    store.update_action_item(conn, meeting.id, item.id, **change)
    (changed,) = items(conn, meeting.id)
    assert listed(conn, meeting.id) == body.split("\n")
    body = f"## Action items\n- {line}"
    store.rewrite_summary(conn, first, body)
    for _ in ("edited", "redone"):
        (now,) = items(conn, meeting.id)
        assert (now.task, now.owner, now.due_text) == (changed.task, changed.owner, changed.due_text)
        assert listed(conn, meeting.id) == (body.split("\n") if is_listed else [])
        store.add_summary(conn, meeting.id, body_markdown=body, **redo)
    conn.close()


def test_an_older_summary_whose_tasks_were_never_taken_is_shown(tmp_path, monkeypatch):
    # 0.3.1 kept the run when it could not save the items of a summary that was edited.
    conn = connect(make_deps(tmp_path, monkeypatch).db_path)
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
    read_by_0_3_1(
        conn, meeting.id, "## Action items\n- Send it - Lars - Monday", ("Call Berg", "Kari", "Friday", 0)
    )
    assert store.backfill_action_items(conn) == 1
    assert [i.task for i in items(conn, meeting.id)] == ["Call Berg"]
    assert listed(conn, meeting.id) == []
    conn.close()


def test_a_changed_summary_gets_new_lines_or_none(tmp_path, monkeypatch):
    conn = connect(make_deps(tmp_path, monkeypatch).db_path)
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
    section = "## Action items\n- Send it - Lars - Friday"
    summary = store.add_summary(
        conn, meeting.id, engine="e", model="m", template_id=None, body_markdown=section
    )
    longer = f"## Summary\nAll went well.\n{section}\n- Call Berg - Kari - Monday"
    summary = store.rewrite_summary(conn, summary, longer)
    assert listed(conn, meeting.id) == longer.split("\n")[2:]

    # The text is saved, but not its items: it shows its own lines until the next start.
    with monkeypatch.context() as patch:
        patch.setattr(store, "sync_action_items", lambda *args, **kwargs: 1 / 0)
        store.rewrite_summary(conn, summary, "## Action items\n- Pay it - Lars - Friday")
    assert listed(conn, meeting.id) == []
    assert store.backfill_action_items(conn) == 1
    assert [i.task for i in items(conn, meeting.id)] == ["Pay it"]
    assert listed(conn, meeting.id) == ["## Action items", "- Pay it - Lars - Friday"]
    conn.close()


def test_an_older_meeting_shows_a_task_that_the_person_never_saw_in_the_list(tmp_path, monkeypatch):
    # Of the first line 0.3.1 kept only "Lars", and the second as one task.
    part, whole = "Lars - Send the budget - Friday", "Send the budget - to Berg - Lars - Friday"
    for number, (line, stored, change, rows, is_listed) in enumerate((
        (part, ("Lars", None, "Friday", 0), None, [("Send the budget", "Lars")], True),
        (part, ("Lars", None, "Friday", 0), "delete", [], False),
        (part, ("Lars", None, "Friday", 0), "Ask Lars", [("Ask Lars", None)], False),
        (whole, (whole, None, None, 0), None, [("Send the budget - to Berg", "Lars")], True),
        # It can't be told whether this one was seen in full, so it is shown once more.
        (whole, (whole, None, None, 0), "delete", [], False),
    )):
        conn = connect(make_deps(tmp_path / str(number), monkeypatch).db_path)
        meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
        store.add_speaker(conn, meeting.id, "Lars")
        read_by_0_3_1(conn, meeting.id, f"## Action items\n- {line}", stored)
        (item,) = items(conn, meeting.id)
        if change == "delete":
            store.delete_action_item(conn, meeting.id, item.id)
        elif change:
            store.update_action_item(conn, meeting.id, item.id, task=change)
        assert listed(conn, meeting.id) == []
        assert store.backfill_action_items(conn) == 1
        assert [(i.task, i.owner) for i in items(conn, meeting.id)] == rows
        assert listed(conn, meeting.id) == (["## Action items", f"- {line}"] if is_listed else [])
        conn.close()


def test_an_older_meeting_gets_a_line_that_was_not_an_item_then(tmp_path, monkeypatch):
    # 0.3.1 took no line without a bullet when it knew neither of the two in the brackets.
    conn = connect(make_deps(tmp_path, monkeypatch).db_path)
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
    body = (
        "## Action items\n- Call Berg - Kari - Friday\n\n"
        "Send the budget (owner: Lars og Kari, deadline: not stated)\n\nPay it (owner: Lars, due: not stated)"
    )
    read_by_0_3_1(conn, meeting.id, body, ("Call Berg", "Kari", "Friday", 0), ("Pay it", "Lars", None, 0))
    assert store.backfill_action_items(conn) == 1
    assert {(i.task, i.owner) for i in items(conn, meeting.id)} == {
        ("Call Berg", "Kari"), ("Send the budget", "Lars og Kari"), ("Pay it", "Lars")
    }
    assert listed(conn, meeting.id) == body.split("\n")
    conn.close()


def test_an_older_changed_item_does_not_stand_for_its_line(tmp_path, monkeypatch):
    for number, due in enumerate((None, "Monday")):
        conn = connect(make_deps(tmp_path / str(number), monkeypatch).db_path)
        meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
        body = "## Action items\n- Send it - Lars - Friday"
        read_by_0_3_1(conn, meeting.id, body, ("Send it", "Lars", "Friday", 0))
        (item,) = items(conn, meeting.id)
        store.update_action_item(conn, meeting.id, item.id, task="Send all of it", due_text=due)
        assert store.backfill_action_items(conn) == 1
        assert [(i.task, i.owner, i.due_text) for i in items(conn, meeting.id)] == [
            ("Send all of it", "Lars", due)
        ]
        assert listed(conn, meeting.id) == []
        conn.close()

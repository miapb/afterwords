"""Sentences that say there are no action items or decisions, and tasks that begin like one."""

from dataclasses import fields
from time import monotonic

import pytest

from fakes import make_deps
from meetingnotes import store
from meetingnotes.core.action_items import extract, is_none_line
from meetingnotes.core.decisions import extract as decisions
from meetingnotes.core.summary_words import CODES, NONE_SENTENCES
from meetingnotes.db.connection import connect
from test_action_items import items, left_out
from test_summary_words import DAY, listed, read_by_0_3_1

NONE = {
    "en": """No action items were explicitly assigned during the meeting.
        No action items were assigned.
        No specific action items were mentioned.
        None were assigned.
        No decisions were explicitly made during the meeting.
        None were explicitly mentioned in the transcript.
        There were no specific action items assigned in this meeting.
        There were none.
        No action items, tasks or follow-ups were identified.
        No further action items were identified.
        No clear action items have been agreed yet.
        No action items were explicitly assigned - not stated - not stated
        No action items, no decisions.
        None - not stated - not stated
        In this meeting, there were no action items.
        There were no new tasks.
        In this meeting, no tasks were assigned to anyone.
        The meeting did not include any action items.
        *No action items were discussed.*
        (No formal decisions were made during the meeting.)
        Nothing was decided.""",
    "no": """Det ble ikke avtalt noen tiltak.
        Det ble ikke avtalt noen konkrete tiltak i møtet.
        Det ble ikke tatt noen beslutninger under møtet.
        Ingen konkrete tiltak ble avtalt under møtet.
        Det var ingen tiltak.
        Ingen spesifikke oppgaver nevnt.
        I møtet ble det ikke tatt noen beslutninger.
        Møtet inneholdt ingen tiltak eller beslutninger.
        Det ble ikke avtalt noe.
        Det vart ikkje avtalt nokon tiltak.
        Ingen oppgåver vart fordelte i møtet.
        Det ble ikke tatt noen avgjørelser.""",
    "sv": """Inga konkreta åtgärder beslutades under mötet.
        Inga specifika åtgärder tilldelades under mötet.
        Det avtalades inga åtgärder under mötet.
        Det fattades inga beslut under mötet.
        Det beslutades inga åtgärder.
        Under mötet fattades inga beslut.
        Inga uppgifter har tilldelats.
        Inget beslutades.""",
    "da": """Der blev ikke aftalt nogen opgaver.
        Der blev ikke aftalt nogen opgaver under mødet.
        Der blev ikke truffet nogen beslutninger i mødet.
        Ingen konkrete opgaver blev aftalt på mødet.
        På mødet blev der ikke truffet nogen beslutninger.
        Ingen handlingspunkter blev identificeret.
        Intet blev besluttet.""",
    "de": """Es wurden keine konkreten Aufgaben vereinbart.
        Es wurden keine konkreten Aufgaben während des Meetings zugewiesen.
        Es wurden keine Entscheidungen im Meeting getroffen.
        Keine konkreten Maßnahmen wurden im Meeting festgelegt.
        Im Meeting wurden keine Aufgaben explizit zugewiesen.
        Es gibt keine offenen Aufgaben.
        Es wurden in diesem Meeting keine Entscheidungen getroffen.
        Es wurde nichts beschlossen.
        Es wurden keine neuen Aufgaben vergeben.""",
    "fr": """Aucune action n'a été définie pendant la réunion.
        Aucune action n’a été définie pendant la réunion.
        Aucune action spécifique n'a été attribuée lors de la réunion.
        Aucune décision n'a été prise.
        Aucune tâche ni décision n'a été mentionnée dans la transcription.
        Aucune action.
        Aucune décision prise.
        Aucun point d'action n'a été identifié.
        Pendant la réunion, aucune décision formelle n'a été prise.
        Il n'y a pas d'actions.
        Il n’y a eu aucune décision.
        Il n'a pas été convenu d'actions.
        La réunion n'a donné lieu à aucune action.
        Rien n'a été décidé.
        Aucune - non précisé - non précisé""",
    "nl": """Er zijn geen concrete actiepunten afgesproken.
        Er zijn tijdens de vergadering geen besluiten genomen.
        Tijdens de vergadering zijn geen beslissingen genomen.
        Er werden geen specifieke taken toegewezen tijdens de vergadering.
        Er zijn geen actiepunten of besluiten genoemd in het gesprek.
        Geen concrete acties genoemd.
        Geen actiepunten.
        Er is niets besloten.
        De vergadering bevatte geen actiepunten.
        Er zijn geen nieuwe taken verdeeld.
        Geen - niet vermeld - niet vermeld""",
}
KEPT = """No release without a test
    No follow-up meeting in January
    No action until the customer has answered
    No action items were assigned, so Kari sends a list by Friday
    No tasks are to be closed without a test
    No decision without Kari
    No decision yet on the venue
    No decision yet
    No decision yet, follow-up planned
    No decision was made, and further follow-up is planned
    No decisions and follow-ups planned
    No decisions are made in the call
    No new tasks
    No, other tasks were assigned
    Nothing is recorded
    Nothing from the meeting is mentioned to anyone
    The meeting was not recorded and decisions were made
    The meeting was recorded, nothing was decided
    The call was planned, no further actions
    The meeting agreed on no further actions
    During the meeting, no new tasks
    No tasks to anyone
    No new tasks this week
    No one assigned the venue: ask Ola
    Nothing was decided about the venue
    None of the old desks are taken along
    There were tasks not assigned to anyone
    The meeting was not recorded
    The meeting identified tasks
    Tasks were assigned
    Not all tasks were assigned: ask Ola
    Do not mention the decision to the team
    Find out why no action items were recorded
    Ingen utgivelse uten test
    Ingen nye oppgaver til Kari før jul
    Det ble ikke avtalt hvem som bestiller rommet
    Det ble avtalt nye tiltak
    Ingen beslutninger ble tatt, det er flere oppgaver
    Ingen nye tiltak foreløpig
    Ingen ytterligere tiltak
    Inga er tildelt nye oppgaver
    I møtet fordelte Inga oppgaver
    Møtet er avtalt, ingen nye oppgaver
    Det er bestemt, ingen nye tiltak
    Ingen beslutninger direkte i møtet
    Møtet ble ikke notert
    Ikke del referatet
    Inga nya uppgifter till Kari före jul
    Det är inte bestämt
    Inget beslut fattades, nästa steg bestämdes
    Inga ytterligare åtgärder
    Inga har nästa steg
    Inget beslut ännu
    Det har beslutats, inga nya åtgärder
    Inga tilldelades nya uppgifter
    Ingen møder om fredagen
    Der er opgaver, der ikke er fordelt
    Ingen beslutninger endnu, næste skridt aftalt
    Ingen nye opgaver indtil videre
    Mødet er aftalt, ingen nye opgaver
    Keine neuen Aufgaben für Kari vor Weihnachten
    Keine Entscheidung ohne Kari
    Keine Entscheidungen getroffen, es gibt noch offene Aufgaben
    Keine Aufgaben vergeben
    Keine neuen Aufgaben vergeben
    Keine weiteren Maßnahmen
    Es wurde entschieden, keine weiteren Maßnahmen
    In der Besprechung keine neuen Aufgaben
    Nicht alle Aufgaben wurden verteilt
    Aucune livraison sans test
    Aucune décision sans Kari
    Aucune décision pour l'instant sur la salle
    Aucune décision n'a été prise, donc Kari envoie une liste
    Aucune nouvelle action avant Noël
    Aucune autre action
    Pas de réunion en janvier
    Pas de nouvelles tâches
    Rien n'a été décidé sur la salle
    Toutes les tâches n'ont pas été attribuées
    La réunion n'a pas été enregistrée
    Ne pas mentionner la décision
    Geen release zonder test
    Geen besluit zonder Kari
    Geen besluit nog over de zaal
    Geen nieuwe taken voor Kari voor kerst
    Geen nieuwe taken
    Geen verdere acties
    Er zijn geen besluiten genomen, dus Kari stuurt een lijst
    Niet alle taken zijn verdeeld
    De vergadering is niet opgenomen
    Er is besloten, geen nieuwe taken
    Niets is afgesproken over de zaal"""


def each(lines):
    return [line.strip() for line in lines.split("\n")]


@pytest.mark.parametrize("line", [line for lines in NONE.values() for line in each(lines)])
def test_a_sentence_that_says_there_are_none_is_no_item(line):
    for summary in (f"## Action items\n- {line}", f"## Action items\n{line}"):
        found = extract(summary, DAY)
        # The empty list says so too.
        assert found.items == [] and left_out(found) == [(0, 2)]
    assert decisions(f"## Decisions\n- {line}") == []


@pytest.mark.parametrize("line", each(KEPT))
def test_a_line_that_says_more_is_kept(line):
    (item,) = extract(f"## Action items\n- {line} - Ola - Friday", DAY).items
    assert (item.task, item.owner, item.due_text) == (line, "Ola", "Friday")
    assert len(extract(f"## Action items\n- {line}", DAY).items) == 1
    assert [found.text for found in decisions(f"## Decisions\n- {line}")] == [line]


@pytest.mark.parametrize("body, tasks", [
    ("- Order new chairs\n  - No decisions yet", [("Order new chairs", None)]),
    ("- Order new chairs\n  No decisions yet", [("Order new chairs", None)]),
    ("### No decisions yet\n- Order new chairs", [("Order new chairs", None)]),
    ("### Nothing was decided\n- Order new chairs", [("Order new chairs", None)]),
    ("- Send the contract - no decisions yet - Friday", [("Send the contract", None)]),
    ("- Order new chairs\n- No decisions yet", [("Order new chairs", None)]),
    ("- Order new chairs\n\nNo further tasks were identified.", [("Order new chairs", None)]),
])
def test_such_words_beside_a_task_keep_the_section_shown(body, tasks):
    found = extract(f"## Action items\n{body}", DAY)
    assert [(item.task, item.owner) for item in found.items] == tasks
    assert left_out(found) == []


def test_every_language_has_such_sentences():
    assert {words.language for words in NONE_SENTENCES} == CODES == set(NONE)


def test_a_table_that_says_there_are_none():
    table = extract(
        "## Action items\n| Task | Owner |\n|---|---|\n| No action items were assigned | - |", DAY
    )
    assert table.items == [] and left_out(table) == [(0, 4)]


@pytest.mark.parametrize("words", NONE_SENTENCES, ids=lambda words: words.language)
def test_a_line_that_repeats_itself_is_read_at_once(words):
    """A small model can write the same word over and over, and the app must not stand still."""
    every = [w.strip() for f in fields(words)[2:] for w in getattr(words, f.name).split("|") if w.strip()]
    what, start, no = (getattr(words, name).split("|")[0].strip() for name in ("what", "start", "no"))
    began = monotonic()
    for word in dict.fromkeys(every):
        for before in (f"{start} ", f"{no} ", f"{no} {what} ", f"{start} {no} {what} "):
            for between in (" ", ", "):
                assert not is_none_line(before + between.join([word] * 300) + " x")
    assert not is_none_line("No tasks" + " " * 40_000 + "x")
    assert monotonic() - began < 30


@pytest.mark.parametrize("change", ["none", "tick", "edit", "delete"])
def test_an_older_meeting_loses_the_sentence_when_the_person_left_it(tmp_path, monkeypatch, change):
    conn = connect(make_deps(tmp_path, monkeypatch).db_path)
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
    sentence = "No specific action items were assigned during the meeting."
    body = f"## Action items\n- {sentence}\n- Call Berg - Kari - Friday"
    read_by_0_3_1(conn, meeting.id, body, (sentence, None, None, 0), ("Call Berg", "Kari", "Friday", 0))
    first = items(conn, meeting.id)[0]
    if change == "tick":
        store.update_action_item(conn, meeting.id, first.id, done=True)
    elif change == "edit":
        store.update_action_item(conn, meeting.id, first.id, task="Ask why no tasks were assigned")
    elif change == "delete":
        store.delete_action_item(conn, meeting.id, first.id)
    assert store.backfill_action_items(conn) == 1
    left = {"tick": [sentence], "edit": ["Ask why no tasks were assigned"]}.get(change, [])
    assert {item.task for item in items(conn, meeting.id)} == {*left, "Call Berg"}
    # The list doesn't say so any more, and the summary does.
    assert listed(conn, meeting.id) == []
    conn.close()

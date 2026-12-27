""" "Jeg vil at Lena booker skolen" is not a task of the one who wants it, in every language."""

from datetime import date

import pytest

from fakes import make_deps
from meetingnotes import store
from meetingnotes.core import action_items
from meetingnotes.core.speaker_names import SpeakerNames
from meetingnotes.core.summary_words import LANGUAGES
from meetingnotes.db.connection import connect
from test_first_me import listed, meeting_as_left_by

THURSDAY = date(2026, 12, 17)
KNOWN = action_items.name_starts({"Lena", "Kari"})
ME = SpeakerNames({}, me="Mona")

# In each language: what I want Lena to do, said in its usual ways, and what I want to do or have myself.
SENTENCES = {
    "en": (
        "I", ["want Lena to book the school", "would like Lena to book the school"],
        ["will book the school", "will have time to book the school"],
    ),
    "nb": (
        "Jeg", [
            "vil at Lena booker skolen", "vil gjerne at Lena booker skolen",
            "vil veldig gjerne at Lena booker skolen", "vil også at Lena booker skolen",
            "vil ha Lena til å booke skolen", "vil helst ha Lena og Ola til å booke skolen",
            "vil ha Lena Berg og Ola Hansen til å booke skolen", "vil ha noen til å booke skolen",
            "skulle gjerne hatt Lena til å booke skolen", "skulle ønske at Lena booker skolen",
            "ser gjerne at Lena booker skolen", "skulle gjerne sett at Lena booker skolen",
            "vil ha alle til å booke skolen", "vil ha designteamet til å booke skolen",
            "vil ha hele teamet til å booke skolen", "vil ha noen andre til å booke skolen",
            "vil ha noen av dere til å booke skolen", "vil ha en av dere til å booke skolen",
            "vil ha en annen til å booke skolen", "vil ha Lena fra salg til å booke skolen",
            "vil ha Lena van der Berg til å booke skolen", "vil ha Anne-Marie til å booke skolen",
        ],
        [
            "vil booke skolen", "vil gjerne booke skolen", "vil ha hjelp til å booke skolen",
            "vil ha litt mer tid til å lese kontrakten", "vil ha rapporten klar til å sendes fredag",
            "vil ha tilgang til å redigere siden", "vil sjekke at Lena booker skolen", "vil ha en skole",
            "ser på skolen", "vil ha VPN-tilgang til å jobbe hjemmefra",
            "vil ha en liste til å jobbe etter",
        ],
    ),
    "nn": (
        "Eg", [
            "vil at Lena bookar skulen", "vil gjerne at Lena bookar skulen", "vil òg at Lena bookar skulen",
            "vil ha Lena til å booke skulen", "vil ha nokon til å booke skulen",
            "skulle ønskje at Lena bookar skulen", "vil ha alle saman til å booke skulen",
            "vil ha heile teamet til å booke skulen", "vil ha nokon andre til å booke skulen",
        ],
        [
            "vil booke skulen", "vil ha litt meir tid til å lese avtalen", "vil ha tilgang til å endre sida",
            "vil sjekke at Lena bookar skulen",
        ],
    ),
    "sv": (
        "Jag", [
            "vill att Lena bokar skolan", "vill gärna att Lena bokar skolan",
            "vill väldigt gärna att Lena bokar skolan", "vill ha Lena till att boka skolan",
            "vill ha Lena Berg och Ola Hansen till att boka skolan",
            "vill ha alla till att boka skolan", "vill ha hela teamet till att boka skolan",
            "vill ha någon annan till att boka skolan", "ser gärna att Lena bokar skolan",
        ],
        [
            "vill boka skolan", "vill gärna boka skolan", "vill ha lite mer tid till att läsa avtalet",
            "vill se till att Lena bokar skolan",
        ],
    ),
    "da": (
        "Jeg", [
            "vil have Lena til at booke skolen", "vil gerne have Lena til at booke skolen",
            "vil have Lena Berg og Ola Hansen til at booke skolen",
            "vil have, at Lena booker skolen", "vil gerne have at Lena booker skolen",
            "vil meget gerne have, at Lena booker skolen", "vil godt have, at Lena booker skolen",
            "vil gerne, at Lena booker skolen", "vil, at Lena booker skolen",
            "ser gerne, at Lena booker skolen", "skulle gerne se, at Lena booker skolen",
            "vil gerne have alle til at booke skolen", "vil have hele teamet til at booke skolen",
            "vil have nogen af jer til at booke skolen", "vil have en anden til at booke skolen",
        ],
        [
            "vil booke skolen", "vil gerne booke skolen", "vil have hjælp til at booke skolen",
            "vil have lidt mere tid til at læse kontrakten", "vil have rapporten klar til at sende fredag",
            "vil sikre, at Lena booker skolen",
        ],
    ),
    "de": (
        "Ich", [
            "will, dass Lena die Schule bucht", "will dass Lena die Schule bucht",
            "will auch, dass Lena die Schule bucht", "will unbedingt, dass Lena die Schule bucht",
            "will lieber, dass Lena die Schule bucht",
        ],
        [
            "will die Schule buchen", "will auch die Schule buchen", "will mehr Zeit haben, um das zu lesen",
            "will prüfen, dass Lena die Schule bucht",
        ],
    ),
    "fr": (
        "Je", [
            "veux que Lena réserve l'école", "veux bien que Lena réserve l'école",
            "veux aussi qu'Anne réserve l'école", "veux vraiment qu’une autre personne réserve l'école",
        ],
        [
            "veux réserver l'école", "veux bien réserver l'école", "veux vérifier que Lena réserve l'école",
            "veux plus de temps pour lire le contrat",
        ],
    ),
    "nl": (
        "Ik", [
            "wil dat Lena de school boekt", "wil graag dat Lena de school boekt",
            "wil heel graag dat Lena de school boekt", "wil ook dat iemand anders de school boekt",
        ],
        [
            "wil de school boeken", "wil graag de school boeken", "wil controleren dat Lena de school boekt",
            "wil meer tijd om het contract te lezen", "wil Lena vragen om de school te boeken",
        ],
    ),
}


def read(line: str, version: int = 4) -> action_items.ExtractedItem:
    item, = action_items.extract(f"## Action items\n- {line}", THURSDAY, KNOWN, version).items
    return item


def test_every_language_of_the_app_is_here():
    languages = [words for words in LANGUAGES if words.weekdays]
    assert len(SENTENCES) == len(languages), "Add the same sentences in the new language to SENTENCES."


@pytest.mark.parametrize("language", SENTENCES)
def test_what_i_want_of_lena_is_not_mine(language):
    me, others, _ = SENTENCES[language]
    for wish in others:
        for line in (f"{me} {wish}", f"Kari {wish}", f"Kari {wish} - fredag"):
            item = read(line)
            assert (item.task, item.owner) == (line.partition(" - ")[0], None), line
        assert read(f"{me} {wish} - Lena").owner == "Lena"
        assert read(f"Kari: {me} {wish}").owner == "Kari"


@pytest.mark.parametrize("language", SENTENCES)
def test_what_i_want_to_do_is_mine(language):
    me, _, mine = SENTENCES[language]
    for wish in mine:
        assert ME.person(read(f"{me} {wish}").owner) == "Mona", wish
        assert read(f"Kari {wish} - fredag").owner == "Kari", wish


@pytest.fixture
def conn(tmp_path, monkeypatch):
    conn = connect(make_deps(tmp_path, monkeypatch).db_path)
    yield conn
    conn.close()


@pytest.mark.parametrize("line", [
    "Jeg vil at Lena booker skolen", "Jeg vil have Lena til at booke skolen",
    "Eg vil ha Lena til å booke skulen", "Ich will, dass Lena die Schule bucht",
])
def test_older_items_keep_their_ticks_and_the_owner_somebody_chose(conn, line):
    meeting = meeting_as_left_by(3, conn, f"## Action items\n- {line}\n- {line} i dag\n- {line} nå")
    before = listed(conn, meeting)
    assert {ME.person(item.owner) for item in before} == {"Mona"}
    store.update_action_item(conn, meeting, before[0].id, done=True)
    store.update_action_item(conn, meeting, before[1].id, owner="Lena")
    store.update_action_item(conn, meeting, before[2].id, owner="Kari")
    store.update_action_item(conn, meeting, before[2].id, owner=before[2].owner)
    store.backfill_action_items(conn)
    assert [(item.id, item.task, item.owner, item.done) for item in listed(conn, meeting)] == [
        (before[0].id, line, None, True), (before[1].id, f"{line} i dag", "Lena", False),
        (before[2].id, f"{line} nå", before[2].owner, False),
    ]


def test_an_older_item_under_a_name_stays_with_that_person(conn):
    meeting = meeting_as_left_by(3, conn, "## Action items\n### Kari\n- Jeg vil at Lena booker skolen")
    before, = listed(conn, meeting)
    store.backfill_action_items(conn)
    now, = listed(conn, meeting)
    assert (now.id, now.owner) == (before.id, "Kari")


@pytest.mark.parametrize(("line", "who"), [
    ("Kari vil at Lena booker skolen", "Kari"), ("Kari og Ola vil at Lena booker skolen", "Kari og Ola"),
    ("Kari vill att Lena bokar skolan", "Kari"), ("Kari skulle gärna vilja att Lena bokar skolan", "Kari"),
    ("Kari skulle gärna se att Lena bokar skolan", "Kari"),
    ("Kari vil gerne have, at Lena booker skolen", "Kari"), ("Kari will, dass Lena die Schule bucht", "Kari"),
])
def test_an_older_wish_of_somebody_is_nobodys_too(conn, line, who):
    meeting = meeting_as_left_by(3, conn, f"## Action items\n- {line}")
    conn.execute("UPDATE action_items SET owner = ? WHERE meeting_id = ?", (who, meeting))
    store.backfill_action_items(conn)
    item, = listed(conn, meeting)
    assert (item.task, item.owner) == (line, None)


def test_an_older_wish_keeps_the_owner_from_the_label(conn):
    # Lena's line makes a topic of the label, so it says no more than before.
    body = "## Action items\n### Kari\n- Kari vil at Lena booker skolen\n- Send listen - Lena - fredag"
    meeting = meeting_as_left_by(3, conn, body)
    conn.execute("UPDATE action_items SET owner = 'Kari' WHERE meeting_id = ? AND position = 2", (meeting,))
    before = listed(conn, meeting)
    assert [item.owner for item in before] == ["Kari", "Lena"]
    store.backfill_action_items(conn)
    assert [(item.id, item.owner) for item in listed(conn, meeting)] == [(i.id, i.owner) for i in before]

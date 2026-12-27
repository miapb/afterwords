"""An action item that begins with "I" belongs to the person who recorded, in every language."""

import json
from datetime import date

import pytest

from fakes import make_deps
from meetingnotes import store
from meetingnotes.core import action_items
from meetingnotes.core.speaker_names import SpeakerNames
from meetingnotes.core.summary_words import LANGUAGES
from meetingnotes.db.connection import connect

THURSDAY = date(2026, 12, 17)
KNOWN = action_items.name_starts({"Lena", "Ola"})
ME = SpeakerNames({}, me="Kari")


def read(line: str, people: frozenset[str] = KNOWN, version: int = 4) -> action_items.ExtractedItem:
    item, = action_items.extract(f"## Action items\n- {line}", THURSDAY, people, version).items
    return item


# The same in each language: I book the school, I will make the poster (Friday), I send the list to Lena,
# I check the price, and then what is nobody's: who made it says little about who the task is for.
SENTENCES = {
    "en": (
        "I book the school", "I will make the poster - Friday", "I send the list to Lena",
        "I check the price", "The poster is made by me",
    ),
    "nb": (
        "Jeg booker skolen", "Jeg skal lage plakaten - fredag", "Jeg sender listen til Lena",
        "Jeg sjekker prisen", "Plakaten lages av meg",
    ),
    "nn": (
        "Eg bookar skulen", "Eg skal lage plakaten - fredag", "Eg sender lista til Lena", "Eg sjekkar prisen",
        "Plakaten blir laga av meg",
    ),
    "sv": (
        "Jag bokar skolan", "Jag ska göra affischen - fredag", "Jag skickar listan till Lena",
        "Jag kollar priset", "Affischen skapas av mig",
    ),
    "da": (
        "Jeg booker skolen", "Jeg skal lave plakaten - fredag", "Jeg sender listen til Lena",
        "Jeg tjekker prisen", "Plakaten laves af mig",
    ),
    "de": (
        "Ich buche die Schule", "Ich werde das Plakat machen - Freitag", "Ich schicke die Liste an Lena",
        "Ich prüfe den Preis", "Das Plakat wird von mir gemacht",
    ),
    "fr": (
        "Je réserve l'école", "Je vais faire l'affiche - vendredi", "J'envoie la liste à Lena",
        "Je vérifie le prix", "J’appelle l’électricien", "L'affiche est faite par moi",
    ),
    "nl": (
        "Ik boek de school", "Ik zal de poster maken - vrijdag", "Ik stuur de lijst naar Lena",
        "Ik check de prijs", "De poster wordt door mij gemaakt",
    ),
}


def test_every_language_of_the_app_is_here():
    # LATER_WORDS is no language of its own.
    languages = [words for words in LANGUAGES if words.weekdays]
    assert len(SENTENCES) == len(languages), (
        "Add the same sentences in the new language to SENTENCES, one of them with the short form of its word"
        " for I if it has one, such as J'envoie."
    )


@pytest.mark.parametrize("language", SENTENCES)
def test_what_i_do_is_mine(language):
    *mine, made_by_me = SENTENCES[language]
    for line in mine:
        item = read(line)
        assert ME.person(item.owner) == "Kari", line
        assert (item.task, item.due_text) == (line.partition(" - ")[0], line.partition(" - ")[2] or None)
    assert read(made_by_me).owner is None


@pytest.mark.parametrize("line", [
    "Je veux que Lena réserve l'école", "Je veux qu'Ola réserve l'école", "Ik wil dat Lena de school boekt",
    "J'ai envoyé la liste", "J'espère que Lena vient", "JE bookt de school", "Je stuurt de lijst",
])
def test_what_i_want_or_did_in_french_and_dutch_is_not_for_me(line):
    assert read(line, version=5).owner is None


def test_jag_can_be_a_name_too():
    assert read("Boka skolan - Jag - fredag").owner == "Jag"
    assert ME.person("Jag") == "Jag"
    # Someone the app knows by that name.
    jag = action_items.name_starts({"Jag"})
    assert read("Jag bokar skolan", jag).owner == read("Jag: boka skolan", jag).owner == "Jag"


def test_the_deadline_after_the_same_word_is_read():
    item = read("Jag bokar skolan - Jag (fredag)")
    assert (item.task, item.owner, item.due_text) == ("Jag bokar skolan", "Jag", "fredag")


@pytest.mark.parametrize("line", [
    # Not the start of a Swedish sentence, or unsure who.
    "Jag tester skolen", "Jag books the school", "Jag: boka skolan", "Jag eller Lena bokar skolan",
    "Jag ska kanske boka", "Jag vill att Lena bokar skolan",
    "JAG bokar skolan", "Jagarna bokar skolan", "Be Jag boka skolan",
])
def test_other_lines_with_jag_are_left_as_they_are(line):
    assert (read(line).task, read(line).owner) == (read(line, version=3).task, read(line, version=3).owner)


def meeting_as_left_by(version: int, conn, body: str) -> int:
    """A meeting with the items that an earlier version of the app read from its summary."""
    meeting = store.create_notes_meeting(
        conn, title="Sync", space="work", engine="claude_api", started_at="2026-12-17T12:00:00+00:00"
    ).id
    summary = store.add_summary(
        conn, meeting, engine="claude_api", model="m", template_id=None, body_markdown=body
    )
    conn.execute("DELETE FROM action_items WHERE meeting_id = ?", (meeting,))
    for item in action_items.extract(body, THURSDAY, version=version).items:
        conn.execute(
            "INSERT INTO action_items (meeting_id, position, task, owner, due_text, due_date, source,"
            " summary_id, match_key, read_from, in_summary, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, 'summary', ?, ?, ?, 1, 'x', 'x')",
            (meeting, item.line, item.task, item.owner, item.due_text, item.due.date and str(item.due.date),
             summary.id, action_items.match_key(item.task), item.read_from if version == 3 else None),
        )
    conn.execute(
        "UPDATE action_item_runs SET words = ?, listed_lines = ? WHERE meeting_id = ?",
        (version, json.dumps([]), meeting),
    )
    return meeting


def listed(conn, meeting: int) -> list:
    return sorted(store.list_action_items(conn, meeting_id=meeting), key=lambda item: item.position)


@pytest.fixture
def conn(tmp_path, monkeypatch):
    conn = connect(make_deps(tmp_path, monkeypatch).db_path)
    yield conn
    conn.close()


@pytest.mark.parametrize("version", [1, 2, 3])
def test_older_meetings_get_it_right_and_keep_their_ticks(conn, version):
    body = "## Action items\n- Jag bokar skolan\n- Jag ska göra affischen\n- Kolla priset - Lena - fredag"
    meeting = meeting_as_left_by(version, conn, body)
    before = listed(conn, meeting)
    assert [item.owner for item in before] == [None, None, "Lena"]
    store.update_action_item(conn, meeting, before[0].id, done=True)
    store.update_action_item(conn, meeting, before[1].id, owner="Lena")
    store.backfill_action_items(conn)
    assert [(item.id, item.owner, item.done) for item in listed(conn, meeting)] == [
        (before[0].id, "jag", True), (before[1].id, "Lena", False), (before[2].id, "Lena", False),
    ]


@pytest.mark.parametrize("line", ["Jag bokar skolan", "Jeg booker skolen", "Ich buche die Schule"])
def test_an_older_item_stays_with_the_person_over_it(conn, line):
    meeting = meeting_as_left_by(3, conn, f"## Action items\n### Lena\n- {line}\n- Send the list")
    before = listed(conn, meeting)
    conn.execute("UPDATE action_items SET owner = 'Lena' WHERE meeting_id = ?", (meeting,))
    store.backfill_action_items(conn)
    assert [(item.id, item.owner) for item in listed(conn, meeting)] == [(item.id, "Lena") for item in before]

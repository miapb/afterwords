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
}


def test_every_language_of_the_app_is_here():
    assert len(SENTENCES) == len([words for words in LANGUAGES if words.me_pattern])


@pytest.mark.parametrize("language", SENTENCES)
def test_what_i_do_is_mine(language):
    *mine, made_by_me = SENTENCES[language]
    for line in mine:
        item = read(line)
        assert ME.person(item.owner) == "Kari", line
        assert (item.task, item.due_text) == (line.partition(" - ")[0], line.partition(" - ")[2] or None)
    assert read(made_by_me).owner is None


def test_jag_can_be_a_name_too():
    assert read("Boka skolan - Jag - fredag").owner == "Jag"
    assert ME.person("Jag") == "Jag"
    # Someone the app knows by that name.
    jag = action_items.name_starts({"Jag"})
    assert read("Jag bokar skolan", jag).owner == read("Jag: boka skolan", jag).owner == "Jag"


@pytest.mark.parametrize("line", [
    # Not the start of a Swedish sentence, or unsure who.
    "Jag tester skolen", "Jag books the school", "Jag: boka skolan", "Jag eller Lena bokar skolan",
    "Jag ska kanske boka", "JAG bokar skolan", "Jagarna bokar skolan", "Be Jag boka skolan",
])
def test_other_lines_with_jag_are_left_as_they_are(line):
    assert (read(line).task, read(line).owner) == (read(line, version=3).task, read(line, version=3).owner)


BODY = "## Åtgärder\n- Jag bokar skolan\n- Jag ska göra affischen - fredag\n- Kolla priset - Lena - fredag"


@pytest.mark.parametrize("version", [1, 2, 3])
def test_older_meetings_get_it_right_and_keep_their_ticks(tmp_path, monkeypatch, version):
    conn = connect(make_deps(tmp_path, monkeypatch).db_path)
    meeting = store.create_notes_meeting(
        conn, title="Sync", space="work", engine="claude_api", started_at="2026-12-17T12:00:00+00:00"
    ).id
    store.add_summary(
        conn, meeting, engine="claude_api", model="m", template_id=None, body_markdown=BODY
    )
    # As an earlier version of the app left them: nobody's, one done and one given to Lena by hand.
    conn.execute("UPDATE action_items SET owner = NULL WHERE meeting_id = ? AND owner = 'jag'", (meeting,))
    conn.execute(
        "UPDATE action_item_runs SET words = ?, listed_lines = ? WHERE meeting_id = ?",
        (version, json.dumps([]), meeting),
    )
    before = sorted(store.list_action_items(conn, meeting_id=meeting), key=lambda item: item.position)
    assert [item.owner for item in before] == [None, None, "Lena"]
    store.update_action_item(conn, meeting, before[0].id, done=True)
    store.update_action_item(conn, meeting, before[1].id, owner="Lena")
    store.backfill_action_items(conn)
    after = sorted(store.list_action_items(conn, meeting_id=meeting), key=lambda item: item.position)
    conn.close()
    assert [(item.id, item.owner, item.done) for item in after] == [
        (before[0].id, "jag", True), (before[1].id, "Lena", False), (before[2].id, "Lena", False),
    ]

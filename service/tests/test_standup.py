import pytest

from fakes import FakeEngine
from meetingnotes import decisions, meeting_types, pipeline, standups, store
from meetingnotes.core import standup
from meetingnotes.core.prompts import STANDUP_TYPE
from meetingnotes.core.standup import Update
from test_api import client_for
from test_decisions import add_meeting
from test_pipeline import make_ctx, make_meeting, run_until_summary

ANSWER = """\
Kari | done | Finished the **export** dialog
- Kari | next | Start on the migration script
Ola | blocker | Waiting for the test database
Ola | Blocked | waiting for the test database
Ola | maybe | not a part
just a sentence
| done | no name
"""


def answer(system, user):
    return ANSWER if system == standup.STANDUP_TEMPLATE else "## Summary\nTalked."


def standup_type(conn):
    return meeting_types.built_in_id(conn, STANDUP_TYPE)


def type_id(client, label):
    return next(t["id"] for t in client.get("/templates").json() if t["label"] == label)


def test_parse_keeps_well_formed_lines_once():
    assert standup.parse(ANSWER) == [
        Update("Kari", "done", "Finished the export dialog"),
        Update("Kari", "next", "Start on the migration script"),
        Update("Ola", "blocker", "Waiting for the test database"),
    ]
    assert standup.parse("NONE") == []
    assert len(standup.parse("\n".join(f"P | done | task {i}" for i in range(200)))) == standup.MAX_ITEMS


@pytest.mark.parametrize(
    "nothing",
    [
        *("NONE", "none", "None.", "**None**", "(none)", "-", "–", "N/A", "Nothing", "Not stated"),
        *("Not mentioned", "No blockers", "No blockers mentioned", "There are no blockers", "Ingen hindring"),
        *("Kein Hindernis", "Es gibt keine Probleme", "Il n'y a aucun blocage", "Er is geen blokkade"),
        *("Nothing to report", "Ingen", "Ingen hindringer", "Ikke oppgitt", "Ingenting å melde"),
        *("Ikkje oppgitt", "Ingen hindringar"),
        *("Inget", "Inga hinder", "Inga hinder nämndes", "Ej angivet", "Intet", "Ingen forhindringer"),
        *("Ikke nævnt", "Keine", "Keine Blocker", "Keine Hindernisse genannt", "Nicht angegeben", "k. A."),
        *("Aucun", "Aucun blocage", "Pas de blocage", "Rien à signaler", "Non précisé", "Néant"),
        *("Geen", "Geen blokkades", "Geen belemmeringen genoemd", "Niet vermeld", "n.v.t."),
        *("Niets te melden", "Er zijn geen problemen"),
    ],
)
@pytest.mark.parametrize("part", standup.PARTS)
def test_a_part_that_only_says_that_there_is_nothing_is_left_out(part, nothing):
    answer = f"Lotte | done | Checked the invoices\nLotte | {part} | {nothing}\nSem | next | Call the printer"
    assert standup.parse(answer) == [
        Update("Lotte", "done", "Checked the invoices"),
        Update("Sem", "next", "Call the printer"),
    ]


@pytest.mark.parametrize(
    "said",
    [
        *("No access to the test database", "None of the tests pass", "Nothing works since the update"),
        *("No decision", "No deadline", "Unclear who decides", "Not decided", "No problems but the login"),
        *("Ingen beslutning", "Ingen svar fra leverandøren", "Inget beslut", "Ingen tilgang", "Kein Zugang"),
        *("Keine Entscheidung", "Aucun responsable", "Pas de réponse", "Geen besluit", "Geen eigenaar"),
    ],
)
def test_what_is_missing_can_be_what_blocks_someone(said):
    assert standup.parse(f"Lotte | blocker | {said}") == [Update("Lotte", "blocker", said)]


@pytest.mark.parametrize("hyphen", ["-", "\u2010", "\u2011"])
def test_a_name_is_the_same_person_with_any_hyphen(hyphen):
    answer = f"Anne-Marie | done | The price list\nAnne{hyphen}Marie | done | the price list\n"
    answer += f"Anne{hyphen}Marie | next | The invoices"
    assert standup.parse(answer) == [
        Update("Anne-Marie", "done", "The price list"),
        Update("Anne-Marie", "next", "The invoices"),
    ]


@pytest.mark.parametrize("hyphen", ["-", "\u2010", "\u2011"])
def test_updates_that_are_logged_already_are_one_person_with_any_hyphen(deps, hyphen):
    first = add_meeting(deps, None, "2026-12-01T08:00:00+00:00", title="Daily")
    second = add_meeting(deps, None, "2026-12-02T08:00:00+00:00", title="Daily")
    conn = deps.connect()
    try:
        series = decisions.create_series(conn, "Daily", standup_type(conn))
        for meeting_id, name in ((first, "Anne-Marie"), (second, f"Anne{hyphen}Marie")):
            decisions.set_meeting_series(conn, meeting_id, series.id)
            standups.set_found(conn, meeting_id, [Update(name, "blocker", "Waiting for the test database")])
            assert standups.log_found_if_new(conn, meeting_id)
        # Saved under both spellings before, now shown once.
        twice = [Update(name, "next", "The invoices") for name in ("Anne-Marie", f"Anne{hyphen}Marie")]
        standups.set_found(conn, first, twice)
        assert standups.meeting_standup(conn, first).found == twice[:1]
        for meeting_id in (first, second):
            shown = standups.meeting_standup(conn, meeting_id)
            assert {u.person for u in shown.found + shown.logged} == {"Anne-Marie"}
        latest, earlier = standups.standup_log(conn)[0].entries
        assert (latest.person, earlier.person) == ("Anne-Marie", "Anne-Marie")
        assert latest.also_on == ["2026-12-01"]
    finally:
        conn.close()


def test_related_needs_shared_words_not_just_one():
    assert standup.related("Waiting for the test database", "still waiting on the test database")
    assert not standup.related("Waiting for the test database", "Review the export dialog")
    assert not standup.related("the export", "the migration")
    assert not standup.related("", "anything")


@pytest.mark.parametrize(
    ("one", "other"),
    [
        ("Go on with the error messages", "Go on with the contrast faults"),
        ("Working on the login page", "Working on the price table"),
        ("Jobber videre med innlogging", "Jobber videre med fakturaeksport"),
        ("Fortsetter med testing av betaling", "Fortsetter med testing av eksport"),
        ("Error messages in the checkout", "Error messages in the search"),
        ("Go on with the keyboard order in the date picker", "Go on with the contrast in the date picker"),
        ("Waiting for the test database", "Write the script that moves the test database to a new server"),
        ("Still waiting", "Still working"),
        ("Review pull request 412", "Review pull request 415"),
        ("Need to fix the login page", "Need to fix the export page"),
        ("Jeg må få fikset innlogging", "Jeg må få fikset eksport"),
        ("Fix the start page", "Fix the price page"),
        ("Je travaille toujours sur la page de connexion", "Je travaille toujours sur le tableau des prix"),
        ("J'attends encore les accès", "J'attends encore la facture"),
        ("Ik werk nog aan de inlogpagina", "Ik werk nog aan de prijstabel"),
        ("Wacht nog op de testdatabase", "Wacht nog op de factuur"),
        ("Jag jobbar fortfarande med inloggningen", "Jag jobbar fortfarande med fakturan"),
        ("Väntar på behörigheten", "Väntar på fakturan"),
        ("Jeg arbejder stadig på loginsiden", "Jeg arbejder stadig på prislisten"),
        ("Venter endnu på adgangen", "Venter endnu på fakturaen"),
        ("Ich arbeite noch an der Anmeldeseite", "Ich arbeite noch an der Preisliste"),
        ("Wartet immer noch auf den Zugang", "Wartet immer noch auf die Rechnung"),
    ],
)
def test_the_same_small_words_do_not_make_two_updates_one(one, other):
    assert not standup.related(one, other)
    assert not standup.related(other, one)


@pytest.mark.parametrize(
    ("one", "other"),
    [
        ("Go on with the error messages", "Going on with the error messages today"),
        ("Keyboard order in the date picker", "Go on with the keyboard order in the date picker"),
        ("Waiting for the test database", "Still waiting on the test database from Ops"),
        ("Jobber videre med innlogging", "Fortsetter med innlogging i dag"),
        ("Venter på tilgang til testdatabasen", "Venter fortsatt på tilgang til testdatabasen"),
        ("Testing", "testing"),
        ("Venter på testdatabasen", "Venter ennå på testdatabasen"),
        ("Review pull request 412", "Still reviewing pull request 412"),
        ("Still waiting", "still waiting."),
        ("Attend l'accès à la base de test", "Attend toujours l'accès à la base de test"),
        ("Wacht op toegang tot de testdatabase", "Wacht nog steeds op toegang tot de testdatabase"),
        ("Väntar på testdatabasen", "Vi väntar fortfarande på testdatabasen idag"),
        ("Venter på testdatabasen", "Vi har ventet på testdatabasen i dag"),
        ("Wartet auf die Testdatenbank", "Ich warte immer noch auf die Testdatenbank"),
    ],
)
def test_the_same_task_in_nearly_the_same_words_is_said_again(one, other):
    assert standup.related(one, other)
    assert standup.related(other, one)


def test_a_standup_series_logs_what_the_person_confirms_and_marks_repeats(deps):
    first = add_meeting(deps, None, "2026-12-01T08:00:00+00:00", title="Daily")
    second = add_meeting(deps, None, "2026-12-02T08:00:00+00:00", title="Daily")
    other = add_meeting(deps, None, "2026-12-02T09:00:00+00:00", title="Planning")
    with client_for(deps) as client:
        series = client.post("/series", json={"name": "Daily", "type_id": type_id(client, "Standup")}).json()
        assert series["kind"] == "standup"
        general = type_id(client, "General")
        plain = client.post("/series", json={"name": "Planning"}).json()
        assert plain["kind"] == "other"
        for meeting_id in (first, second):
            client.put(f"/meetings/{meeting_id}/series", json={"series_id": series["id"]})
        client.put(f"/meetings/{other}/series", json={"series_id": plain["id"]})

        conn = deps.connect()
        try:
            standups.set_found(conn, first, standup.parse(ANSWER))
            store.update_meeting(conn, first, language="no")
        finally:
            conn.close()
        found = client.get(f"/meetings/{first}/standup").json()
        assert [u["person"] for u in found["found"]] == ["Kari", "Kari", "Ola"] and found["logged"] == []

        blocker = {"person": "Ola", "part": "blocker", "text": "Waiting for the test database"}
        done = {"person": "Kari", "part": "done", "text": "Finished the export dialog"}
        logged = client.put(f"/meetings/{first}/standup", json={"updates": [done, blocker]}).json()
        assert logged["logged"] == [done, blocker]
        again = {"person": "Ola", "part": "blocker", "text": "Still waiting for the test database"}
        client.put(f"/meetings/{second}/standup", json={"updates": [done, again]})
        response = client.put(f"/meetings/{other}/standup", json={"updates": [done]})
        assert response.status_code == 409

        log = client.get("/standups").json()
        assert [x["name"] for x in log] == ["Daily"]
        entries = log[0]["entries"]
        assert [(e["said_on"], e["person"], e["part"]) for e in entries] == [
            ("2026-12-02", "Ola", "blocker"),
            ("2026-12-02", "Kari", "done"),
            ("2026-12-01", "Ola", "blocker"),
            ("2026-12-01", "Kari", "done"),
        ]
        assert [e["meeting_language"] for e in entries] == [None, None, "no", "no"]
        # The updates come from the transcript, the title from a summary in another language.
        conn = deps.connect()
        store.update_meeting(conn, first, other_language=1)
        conn.close()
        last = client.get("/standups").json()[0]["entries"][-1]
        assert (last["meeting_language"], last["title_language"]) == ("no", None)
        # A finished task said twice is not a repeat; a blocker is.
        assert [e["also_on"] for e in entries] == [["2026-12-01"], [], [], []]

        assert client.put(f"/meetings/{first}/standup", json={"updates": []}).json()["logged"] == []
        assert client.put(f"/series/{series['id']}/type", json={"type_id": general}).json()["kind"] == "other"
        assert client.get("/standups").json() == []
        assert client.put("/series/999/type", json={"type_id": general}).status_code == 404


def test_the_summary_step_finds_updates_only_in_a_standup_series(conn, tmp_path):
    engine = FakeEngine(reply=answer)
    meeting = make_meeting(conn, tmp_path / "a")
    series = decisions.create_series(conn, "Daily", standup_type(conn))
    decisions.set_meeting_series(conn, meeting.id, series.id)
    store.enqueue_job(conn, meeting.id)
    ctx = make_ctx(conn, engine=engine)
    run_until_summary(conn, meeting.id, ctx)
    pipeline.summarize(ctx, meeting.id, lambda p: None)
    assert len(standups.meeting_standup(conn, meeting.id).found) == 3
    assert len(standups.meeting_standup(conn, meeting.id).logged) == 3

    plain = make_meeting(conn, tmp_path / "b")
    store.enqueue_job(conn, plain.id)
    run_until_summary(conn, plain.id, ctx)
    calls = len(engine.calls)
    pipeline.summarize(ctx, plain.id, lambda p: None)
    assert len(engine.calls) == calls + 1
    assert standups.meeting_standup(conn, plain.id).found == []


def test_a_failed_search_for_updates_keeps_the_summary(conn, tmp_path):
    def reply(system, user):
        if system == standup.STANDUP_TEMPLATE:
            raise RuntimeError("engine down")
        return "## Summary\nTalked."

    meeting = make_meeting(conn, tmp_path / "a")
    series = decisions.create_series(conn, "Daily", standup_type(conn))
    decisions.set_meeting_series(conn, meeting.id, series.id)
    store.enqueue_job(conn, meeting.id)
    ctx = make_ctx(conn, engine=FakeEngine(reply=reply))
    run_until_summary(conn, meeting.id, ctx)
    pipeline.summarize(ctx, meeting.id, lambda p: None)
    assert store.latest_summary(conn, meeting.id) is not None
    assert standups.meeting_standup(conn, meeting.id).found == []


def test_a_redone_summary_keeps_what_the_person_logged(conn, tmp_path):
    engine = FakeEngine(reply=answer)
    meeting = make_meeting(conn, tmp_path / "a")
    series = decisions.create_series(conn, "Daily", standup_type(conn))
    decisions.set_meeting_series(conn, meeting.id, series.id)
    store.enqueue_job(conn, meeting.id)
    ctx = make_ctx(conn, engine=engine)
    run_until_summary(conn, meeting.id, ctx)
    pipeline.summarize(ctx, meeting.id, lambda p: None)
    kept = standups.meeting_standup(conn, meeting.id).logged[:1]
    standups.log(conn, meeting.id, kept)
    pipeline.summarize(ctx, meeting.id, lambda p: None)
    assert standups.meeting_standup(conn, meeting.id).logged == kept


def test_correcting_a_meetings_date_moves_its_updates_in_the_log(deps):
    meeting = add_meeting(deps, None, "2026-12-23T08:00:00+00:00", title="Daily")
    with client_for(deps) as client:
        body = {"name": "Daily", "type_id": type_id(client, "Standup")}
        series = client.post("/series", json=body).json()["id"]
        client.put(f"/meetings/{meeting}/series", json={"series_id": series})
        update = {"person": "Ola", "part": "blocker", "text": "Waiting for the test database"}
        client.put(f"/meetings/{meeting}/standup", json={"updates": [update]})
        client.patch(f"/meetings/{meeting}", json={"started_at": "2026-12-01T08:00:00Z"})
        assert [e["said_on"] for e in client.get("/standups").json()[0]["entries"]] == ["2026-12-01"]


@pytest.mark.parametrize(
    "name",
    (
        "Ben Dan Alla Andra Anders Inga Klara Mange Mina Till Vår Ville Hans Kun Mine Ned Sine Tage Ved Bin "
        "Hennes Lasse Nur Sina Ute"
    ).split(),
)
def test_a_first_name_is_no_small_word(name):
    other = "Waiting for Ida to review the contract"
    assert not standup.related(f"Waiting for {name} to review the contract", other)


@pytest.mark.parametrize(
    ("one", "other"),
    [
        # Swedish "could" is a customer in German, Danish and Norwegian.
        ("Ruf den Kunden an: Kunde Nord", "Ruf den Lieferanten an: Lieferant Nord"),
        # Danish "us" is an operating system.
        ("Update the OS", "Update the app"),
        # Norwegian "enough" is the currency, and German "am" is where deleted notes are.
        ("Show the prices in NOK", "Show the prices in EUR"),
        ("Restore notes from the bin", "Restore notes from the backup"),
    ],
)
def test_a_small_word_is_not_the_thing_itself_in_another_language(one, other):
    assert not standup.related(one, other)

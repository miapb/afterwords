"""The names of the invited: there to choose from, used for nothing else, and gone when not needed."""
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from fakes import make_deps
from meetingnotes import api, store, tidy
from meetingnotes.models import ME_LABEL, OTHERS_LABEL, Segment
from test_calendar_link import LINK, NOW, TITLE, TOKEN, Desk, event

NAMES = ["Freja Lind", "Ines Duarte"]


@pytest.fixture
def desk():
    desk = Desk()
    people = [f"ATTENDEE;CN={n}:mailto:{n.split()[0].lower()}@example.com" for n in NAMES]
    people.append("ATTENDEE;CN=Kim Berg:mailto:kim@example.com")
    desk.events = [event(TITLE, NOW, **{f"p{i}": line for i, line in enumerate(people)})]
    return desk


@pytest.fixture
def deps(tmp_path):
    return make_deps(tmp_path)


@pytest.fixture
def client(deps, desk, fake_keyring):
    app = api.create_app(deps, TOKEN, run_jobs=False, calendar=desk.calendar)
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        client.put("/calendar/link", json={"link": LINK})
        yield client


@pytest.fixture
def conn(deps, client):
    conn = deps.connect()
    yield conn
    conn.close()


def record(client, **body):
    planned = client.get("/calendar").json()["meetings"][0]["id"]
    return client.post("/recording/start", json={"calendar_meeting_id": planned, **body}).json()["meeting_id"]


def invited(client, meeting):
    return client.get(f"/meetings/{meeting}").json()["invited"]


def give_voices(conn, meeting, *labels):
    lines = [Segment(i, i + 1, "Hello", "system", label) for i, label in enumerate(labels)]
    store.replace_segments(conn, meeting, lines)


def rename(client, meeting, label, name):
    assert client.put(f"/meetings/{meeting}/speakers/{label}", json={"display_name": name}).status_code == 200


def rows(conn):
    return conn.execute("SELECT COUNT(*) FROM invited").fetchone()[0]


@pytest.mark.parametrize("body", [{}, {"title": "Typed"}])
def test_a_recording_from_the_calendar_has_the_names_to_choose_from(client, body):
    assert invited(client, record(client, **body)) == NAMES


def test_another_recording_has_none(client):
    meeting = client.post("/recording/start", json={}).json()["meeting_id"]
    assert invited(client, meeting) == []


def test_the_calendar_itself_does_not_tell_who_is_invited(client):
    assert "Ines" not in client.get("/calendar").text


def test_nobody_is_in_the_meeting_until_chosen(client, conn):
    meeting = record(client)
    give_voices(conn, meeting, "Speaker 1", "Speaker 2")
    assert {s.display_name for s in store.list_speakers(conn, meeting)} == {None}
    assert "Ines" not in "".join(str(tuple(row)) for row in conn.execute("SELECT * FROM meetings"))


def test_a_chosen_name_is_no_longer_offered_and_the_rest_goes_with_the_last_voice(client, conn):
    meeting = record(client)
    give_voices(conn, meeting, ME_LABEL, "Speaker 1", "Speaker 2")
    rename(client, meeting, "Speaker 1", "Ines Duarte")
    assert invited(client, meeting) == ["Freja Lind"]
    assert rows(conn) == 2
    rename(client, meeting, "Speaker 2", "Somebody else")
    assert invited(client, meeting) == []
    assert rows(conn) == 0


def test_removing_the_last_voice_without_a_name_is_enough(client, conn):
    meeting = record(client)
    client.post("/recording/stop")
    conn.execute("DELETE FROM jobs")
    give_voices(conn, meeting, ME_LABEL, "Speaker 1", "Speaker 2")
    rename(client, meeting, "Speaker 1", "Ines Duarte")
    assert client.delete(f"/meetings/{meeting}/speakers/Speaker 2").status_code == 200
    assert rows(conn) == 0


def test_they_stay_while_the_voices_are_not_told_apart(client, conn):
    meeting = record(client)
    give_voices(conn, meeting, ME_LABEL, OTHERS_LABEL)
    rename(client, meeting, ME_LABEL, "Kim Berg")
    client.post(f"/meetings/{meeting}/speakers", json={"name": "Ines Duarte"})
    assert invited(client, meeting) == ["Freja Lind"]


def test_the_person_is_not_offered_their_own_name(client, conn):
    earlier = store.create_notes_meeting(conn, title="Before", space="work", engine="claude_api").id
    give_voices(conn, earlier, ME_LABEL)
    rename(client, earlier, ME_LABEL, "freja lind")
    assert invited(client, record(client)) == ["Ines Duarte"]


def test_a_name_that_the_app_uses_for_a_voice_is_left_out(client, conn):
    meeting = record(client)
    store.set_invited(conn, meeting, ["Speaker 2", "added 1", "Me", "others", "Speaker Two"])
    assert invited(client, meeting) == [*NAMES, "Speaker Two"]


def test_they_go_with_the_meeting(client, conn):
    meeting = record(client)
    assert rows(conn) == 2
    store.delete_meeting(conn, meeting)
    assert rows(conn) == 0


def test_after_a_month_they_are_gone(client, conn):
    record(client)
    now = datetime.now(UTC)
    store.forget_old_invited(conn, now + timedelta(days=29))
    assert rows(conn) == 2
    store.forget_old_invited(conn, now + timedelta(days=30, minutes=1))
    assert rows(conn) == 0


def test_the_app_looks_for_old_ones_by_itself(client, conn):
    record(client)
    conn.execute("UPDATE invited SET added_at = '2026-01-01T00:00:00+00:00'")
    tidy.clean_at_stop(conn)
    assert rows(conn) == 0


def test_the_recording_runs_when_the_names_cannot_be_saved(client, monkeypatch):
    def fail(*args):
        raise sqlite3.OperationalError("no")

    monkeypatch.setattr(store, "set_invited", fail)
    assert invited(client, record(client)) == []
    assert client.get("/recording/status").json()["state"] == "recording"

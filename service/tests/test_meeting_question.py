"""The question about a meeting in the calendar that starts without a call, as in a room."""
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from fakes import make_deps
from meetingnotes import api
from meetingnotes.calls import Call, Recording
from meetingnotes.config import Settings
from test_calendar_link import LINK, NOW, TITLE, TOKEN, Desk, event
from test_calls import Desk as PC
from test_calls import FakeCalls

CALL = Call(4, "Zoom", "2027-03-24T09:00:00+00:00")


class Room:
    def __init__(self, client, desk, calls, deps):
        self.client, self.desk, self.calls, self.deps = client, desk, calls, deps

    def asked(self):
        """What is asked now: the kind and the title."""
        question = self.client.get("/events/state").json()["call_question"]
        planned = question and question["calendar_meeting"]
        return question and (question["kind"], planned and planned["title"])

    def meeting_id(self):
        return self.client.get("/calendar").json()["meetings"][0]["id"]

    def later(self, **time):
        self.desk.now += timedelta(**time)

    def not_now(self):
        assert self.client.post(f"/calendar/meetings/{self.meeting_id()}/not-now").status_code == 204


def opened(deps, desk, calls):
    app = api.create_app(deps, TOKEN, run_jobs=False, calls=calls, calendar=desk.calendar)
    return TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"})


@pytest.fixture
def room(tmp_path, fake_keyring):
    desk, calls = Desk(), FakeCalls()
    deps = make_deps(tmp_path, settings=Settings(setup_done=True))
    with opened(deps, desk, calls) as client:
        client.put("/calendar/link", json={"link": LINK})
        deps.settings.ask_at_meetings = True
        yield Room(client, desk, calls, deps)


def test_it_is_off_until_turned_on(room):
    assert Settings().ask_at_meetings is False
    assert room.asked() is not None
    changed = room.client.patch("/settings", json={"ask_at_meetings": False})
    assert changed.json()["ask_at_meetings"] is False
    # Saving reads the file, which this test did not write.
    room.deps.settings.setup_done = True
    assert room.asked() is None


def test_it_comes_at_the_start_and_leaves_by_itself(room):
    room.later(seconds=-1)
    assert room.asked() is None
    room.later(seconds=1)
    assert room.asked() == ("meeting", TITLE)
    room.later(minutes=4, seconds=59)
    assert room.asked() == ("meeting", TITLE)
    room.later(seconds=1)
    assert room.asked() is None


def test_a_yes_is_a_recording_with_the_title_and_no_more_questions(room):
    started = room.client.post("/recording/start", json={"calendar_meeting_id": room.meeting_id()}).json()
    title = room.client.get(f"/meetings/{started['meeting_id']}").json()["meeting"]["title"]
    assert title == TITLE
    assert room.asked() is None
    room.client.post("/recording/stop")
    assert room.asked() is None


@pytest.mark.parametrize("ends_after", [-5, 2])
def test_a_recording_of_the_meeting_before_does_not_keep_it_quiet(room, ends_after):
    room.later(minutes=-30)
    room.client.post("/recording/start", json={})
    room.later(minutes=30 + ends_after)
    assert room.asked() is None
    room.client.post("/recording/stop")
    room.later(minutes=max(0, -ends_after))
    assert room.asked() == ("meeting", TITLE)


def test_a_recording_started_just_before_it_is_of_this_meeting(room):
    room.later(minutes=-3)
    room.client.post("/recording/start", json={})
    room.later(minutes=4)
    room.client.post("/recording/stop")
    assert room.asked() is None


def test_a_recording_from_one_meeting_does_not_answer_for_the_next(room):
    room.desk.events = [event("Before", NOW - timedelta(hours=1)), *room.desk.events]
    room.later(minutes=-3)
    room.client.post("/calendar/read")
    room.client.post("/recording/start", json={"calendar_meeting_id": room.meeting_id()})
    room.client.post("/recording/stop")
    room.later(minutes=3)
    assert room.asked() == ("meeting", TITLE)


def test_no_to_a_call_before_the_meeting_says_nothing_about_it(room):
    room.later(minutes=-3)
    room.calls.call = CALL
    room.client.post("/calls/4/answer", json={"answer": "not_now"})
    room.later(minutes=3)
    assert room.asked() == ("meeting", TITLE)


def test_nobody_asks_whether_a_call_is_over_when_there_was_none(tmp_path, fake_keyring):
    pc = PC()
    desk, deps = Desk(), make_deps(tmp_path, settings=Settings(setup_done=True, ask_at_meetings=True))
    pc.watcher.start = pc.watcher.stop = lambda: None
    with opened(deps, desk, pc.watcher) as client:
        client.put("/calendar/link", json={"link": LINK})
        room = Room(client, desk, pc.watcher, deps)
        pc.passes(5)
        started = client.post("/recording/start", json={"calendar_meeting_id": room.meeting_id()}).json()
        pc.recording = Recording(started["meeting_id"], quiet_s=600.0)
        pc.passes(600)
        assert room.asked() is None


def test_a_call_takes_its_place(room):
    assert room.asked() == ("meeting", TITLE)
    room.calls.call = CALL
    assert room.asked() == ("record", TITLE)


def test_nobody_is_asked_about_the_room_while_on_a_call(room, monkeypatch):
    room.calls.call = CALL
    monkeypatch.setattr(room.calls, "to_record", lambda: None)
    assert room.asked() is None


def test_not_now_holds_for_a_call_in_the_same_meeting_only(room):
    room.not_now()
    assert room.asked() is None
    room.calls.call = CALL
    assert room.asked() is None
    # The call was answered with the meeting, so it does not come back once that is over.
    assert room.calls.call is None
    room.later(minutes=61)
    room.calls.call = Call(5, "Zoom", CALL.since)
    assert room.asked() == ("record", None)


def test_no_to_a_call_is_no_to_the_room_but_not_to_another_call(room):
    room.calls.call = CALL
    assert room.asked() == ("record", TITLE)
    room.client.post("/calls/4/answer", json={"answer": "not_now"})
    assert room.asked() is None
    room.calls.call = Call(5, "Zoom", CALL.since)
    assert room.asked() == ("record", TITLE)


def test_the_next_meeting_is_asked_about_again(room):
    room.desk.events.append(event("Next", NOW + timedelta(hours=1)))
    room.client.post("/calendar/read")
    room.not_now()
    room.later(hours=1)
    assert room.asked() == ("meeting", "Next")


def test_it_does_not_choose_between_two(room):
    room.desk.events.append(event("Also", NOW))
    room.client.post("/calendar/read")
    assert room.asked() is None


def test_it_works_where_calls_are_not_noticed(tmp_path, fake_keyring):
    desk = Desk()
    deps = make_deps(tmp_path, settings=Settings(setup_done=True))
    with opened(deps, desk, None) as client:
        client.put("/calendar/link", json={"link": LINK})
        deps.settings.ask_at_meetings = True
        assert client.get("/events/state").json()["call_question"]["kind"] == "meeting"


def test_nobody_is_asked_before_the_app_is_set_up(tmp_path, fake_keyring):
    desk = Desk()
    deps = make_deps(tmp_path, settings=Settings(setup_done=False))
    with opened(deps, desk, None) as client:
        client.put("/calendar/link", json={"link": LINK})
        deps.settings.ask_at_meetings = True
        assert client.get("/events/state").json()["call_question"] is None

"""The calendar of classic Outlook, read from an invented Outlook."""

import gc
import logging
import sys
import threading
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from fakes import make_deps
from meetingnotes import api, calendar_link, outlook, secrets
from meetingnotes.calendar_link import CalendarError, CalendarLink
from meetingnotes.config import Settings
from meetingnotes.outlook import FailedError, Outlook, RefusedError

NOW = datetime(2027, 3, 24, 9, 0, tzinfo=UTC)
TITLE = "Budget for Ærø"


def days(moment):
    return (moment - datetime(1899, 12, 30, tzinfo=UTC)) / timedelta(days=1)


def fault(kind):
    return kind("Outlook says why, with the title in it")


class Thing:
    """An object in Outlook. A value that is an exception is raised, and a function is called."""

    def __init__(self, **values):
        self.values = values

    def get(self, name, *args):
        value = self.values[name]
        if isinstance(value, Exception):
            raise value
        return value(*args) if callable(value) else value

    def put(self, name, value):
        self.values[name] = value


def person(name, answer=0, kind=1, display=0):
    return Thing(Name=name, MeetingResponseStatus=answer, Type=kind, DisplayType=display)


def appointment(title=TITLE, start=NOW, minutes=60, people=(), **more):
    return Thing(**{
        "Class": 26, "AllDayEvent": False, "MeetingStatus": 1, "ResponseStatus": 0, "Subject": title,
        "StartUTC": days(start), "EndUTC": days(start + timedelta(minutes=minutes)), "Organizer": "Kim Berg",
        "GlobalAppointmentID": title,
        "Recipients": Thing(Count=len(people), Item=lambda place: people[place - 1]),
    } | more)  # fmt: skip


class PC:
    """A PC with Outlook, as outlook_com shows it."""

    def __init__(self):
        self.items = [appointment()]
        self.here = self.is_open = self.unasked = True
        self.me = "Kim Berg"
        self.asked, self.filter, self.clock = [], "", 0.0

    def installed(self):
        return self.here

    def gives_names_unasked(self):
        return self.unasked

    def short_date(self, day):
        return day.strftime("%d.%m.%Y")

    def running(self):
        if not self.is_open:
            return None
        rows = Thing(Sort=lambda by: self.asked.append(by), Restrict=self.near)
        user = Thing(CurrentUser=lambda: Thing(Name=self.name), GetDefaultFolder=lambda n: Thing(Items=rows))
        self.rows = rows
        return Thing(GetNamespace=lambda kind: user)

    def name(self):
        self.asked.append("names")
        if isinstance(self.me, Exception):
            raise self.me
        return self.me

    def near(self, how):
        # Outlook gives the times of meetings that repeat only when it was told so after sorting.
        assert self.asked[-1] == "[Start]" and self.rows.values["IncludeRecurrences"] is True
        self.filter = how
        left = iter(self.items)
        return Thing(GetFirst=lambda: next(left, None), GetNext=lambda: next(left, None))


class Desk:
    def __init__(self, pc):
        self.pc, self.connected, self.now = pc, False, NOW
        self.calendar = self.opened()

    def opened(self):
        return CalendarLink(
            lambda: self.connected, self.remember, outlook=Outlook(self.pc, clock=lambda: self.pc.clock),
            now=lambda: self.now,
        )  # fmt: skip

    def remember(self, connected):
        self.connected = connected

    def meetings(self):
        return [(m.title, m.invited) for m in self.calendar.upcoming()]


@pytest.fixture
def pc():
    return PC()


@pytest.fixture
def desk(pc, fake_keyring):
    return Desk(pc)


def test_the_meetings_of_an_open_outlook_are_read_with_the_names(desk, pc):
    pc.items = [
        appointment(people=[
            person("Kim Berg"), person("Freja Lind"), person("tomasz.zielinski@example.com"),
            person("Ines Duarte", answer=4), person("Room 4", kind=3), person("Everyone", display=1),
            person("info@example.com"),
        ]),
        appointment("Weekly sync", NOW + timedelta(days=1), Organizer="Ada Holm", MeetingStatus=3),
        appointment("Lunch", NOW + timedelta(days=2), MeetingStatus=0),
    ]  # fmt: skip
    desk.calendar.connect_outlook()
    assert desk.meetings() == [
        (TITLE, ("Freja Lind", "Tomasz Zielinski")), ("Weekly sync", ("Ada Holm",)), ("Lunch", ()),
    ]  # fmt: skip
    first = desk.calendar.upcoming()[0]
    assert (first.start, first.end) == (NOW, NOW + timedelta(hours=1))
    assert pc.filter == "[Start] < '04.04.2027' AND [End] > '22.03.2027'"
    status = desk.calendar.status()
    assert (status.connected, status.outlook, status.host, status.names_left_out) == (True, True, None, False)


@pytest.mark.parametrize(
    "more",
    [
        {"AllDayEvent": True}, {"MeetingStatus": 5}, {"MeetingStatus": 7}, {"ResponseStatus": 4},
        {"Class": 53}, {"start": NOW - timedelta(days=1)}, {"start": NOW + timedelta(days=12)},
        {"minutes": 24 * 60}, {"Subject": fault(FailedError)},
    ],
)  # fmt: skip
def test_what_is_no_meeting_to_come_is_left_out(desk, pc, more):
    pc.items = [appointment("Left out", **more), appointment()]
    desk.calendar.connect_outlook()
    assert [title for title, _ in desk.meetings()] == [TITLE]


def test_a_meeting_keeps_its_id_and_each_time_of_a_series_has_its_own(desk, pc):
    pc.items = [appointment(start=NOW + timedelta(days=day)) for day in range(3)]
    desk.calendar.connect_outlook()
    ids = [m.id for m in desk.calendar.upcoming()]
    desk.calendar.read()
    assert [m.id for m in desk.calendar.upcoming()] == ids and len(set(ids)) == 3


def test_a_series_without_an_end_does_not_go_on_for_ever(desk, pc, monkeypatch):
    monkeypatch.setattr(outlook, "LOOK_AT_MAX", 50)
    looked = []

    def forever():
        while True:
            looked.append(1)
            yield appointment(start=NOW - timedelta(days=30))

    pc.items = forever()
    desk.calendar.connect_outlook()
    assert desk.meetings() == [] and len(looked) <= 51


def test_a_closed_outlook_is_not_opened_and_the_meetings_stay(desk, pc):
    pc.is_open = False
    with pytest.raises(CalendarError, match="not open"):
        desk.calendar.connect_outlook()
    assert not desk.connected and secrets.get_secret(calendar_link.LINK_NAME) is None
    pc.is_open = True
    desk.calendar.connect_outlook()
    pc.is_open = False
    desk.calendar.read()
    assert desk.calendar.status().problem == calendar_link.OUTLOOK_CLOSED
    assert len(desk.meetings()) == 1


def no_names(pc):
    pc.me = fault(RefusedError)


def the_person_took_a_while(pc):
    def name():
        pc.asked.append("names")
        pc.clock += 6
        return "Kim Berg"

    pc.name = name


def a_no_in_other_words(pc):
    def name():
        pc.asked.append("names")
        pc.clock += 6
        raise fault(FailedError)

    pc.name = name


@pytest.mark.parametrize("asks", [no_names, the_person_took_a_while, a_no_in_other_words])
def test_outlook_is_not_asked_for_names_again_when_it_asked_the_person(desk, pc, asks):
    pc.items = [appointment(people=[person("Freja Lind")])]
    asks(pc)
    desk.calendar.connect_outlook()
    assert desk.meetings() == [(TITLE, ())]
    assert desk.calendar.status().names_left_out
    for calendar in (desk.calendar, desk.opened()):
        calendar.read()
        assert calendar.status().names_left_out and calendar.status().outlook
        assert [m.title for m in calendar.upcoming()] == [TITLE]
    assert pc.asked.count("names") == 1
    pc.name = lambda: "Kim Berg"
    desk.calendar.disconnect()
    desk.calendar.connect_outlook()
    assert desk.meetings() == [(TITLE, ("Freja Lind",))]


def test_an_answer_that_comes_when_nobody_waits_any_more_still_counts(desk, pc, monkeypatch):
    monkeypatch.setattr(outlook, "ANSWER_S", 0.1)
    answers, asked = threading.Event(), []

    def name():
        asked.append(1)
        answers.wait(20)
        raise fault(RefusedError)

    pc.name = name
    with pytest.raises(CalendarError, match="did not answer"):
        desk.calendar.connect_outlook()
    answers.set()
    monkeypatch.setattr(outlook, "ANSWER_S", 20)
    desk.calendar.connect_outlook()
    assert desk.meetings() == [(TITLE, ())] and desk.calendar.status().names_left_out
    assert len(asked) == 1


def test_the_titles_are_there_when_outlook_cannot_say_who_the_person_is(desk, pc):
    pc.items = [appointment(people=[person("Freja Lind")])]
    pc.me = fault(FailedError)
    desk.calendar.connect_outlook()
    assert desk.meetings() == [(TITLE, ())] and not desk.calendar.status().names_left_out
    pc.me = "Kim Berg"
    desk.calendar.read()
    assert desk.meetings() == [(TITLE, ("Freja Lind",))]


def test_one_meeting_with_somebody_unknown_does_not_cost_the_other_names(desk, pc):
    pc.items = [
        appointment(people=[Thing(Name=fault(FailedError))]),
        appointment("Weekly sync", NOW + timedelta(days=1), people=[person("Freja Lind")]),
    ]
    desk.calendar.connect_outlook()
    assert desk.meetings() == [(TITLE, ()), ("Weekly sync", ("Freja Lind",))]


@pytest.mark.parametrize("where", ["Subject", "Recipients"])
def test_outlooks_objects_are_let_go_by_the_thread_that_read_them(desk, pc, where):
    let_go = []

    class Counted(Thing):
        def __del__(self):
            let_go.append(threading.current_thread().name)

    def closed():
        raise fault(OSError)

    def rows():
        yield Counted(**appointment().values)
        yield Counted(**appointment(**{where: closed}).values)

    pc.items = rows()
    gc.disable()
    try:
        with pytest.raises(CalendarError):
            desk.calendar.connect_outlook()
        pc.items = []
        assert let_go == ["outlook", "outlook"]
    finally:
        gc.enable()


def test_quitting_does_not_wait_for_a_silent_outlook(desk, pc):
    silent, asked, ended = threading.Event(), threading.Event(), []

    def running():
        asked.set()
        silent.wait(20)

    def connect():
        with pytest.raises(CalendarError):
            desk.calendar.connect_outlook()
        ended.append(1)

    pc.running = running
    person_waits = threading.Thread(target=connect)
    person_waits.start()
    asked.wait(10)
    desk.calendar.stop()
    person_waits.join(5)
    silent.set()
    assert ended


def test_names_already_read_go_when_outlook_begins_to_ask(desk, pc):
    desk.calendar.connect_outlook()
    slow = appointment("Weekly sync", NOW + timedelta(days=1), Recipients=fault(RefusedError))
    pc.items = [appointment(people=[person("Freja Lind")]), slow]
    desk.calendar.read()
    assert desk.meetings() == [(TITLE, ()), ("Weekly sync", ())]
    assert secrets.get_secret(calendar_link.LINK_NAME) == calendar_link.OUTLOOK_WITHOUT_NAMES


def test_without_a_working_antivirus_names_wait(desk, pc):
    pc.items = [appointment(people=[person("Freja Lind")])]
    pc.unasked = False
    desk.calendar.connect_outlook()
    assert desk.meetings() == [(TITLE, ())] and "names" not in pc.asked
    pc.unasked = True
    desk.calendar.read()
    assert desk.meetings() == [(TITLE, ("Freja Lind",))]


def test_an_outlook_that_does_not_answer_holds_nothing_up(desk, pc, monkeypatch):
    desk.calendar.connect_outlook()
    monkeypatch.setattr(outlook, "ANSWER_S", 0.05)
    waits, begun = threading.Event(), []

    def silent():
        begun.append(1)
        waits.wait(20)

    pc.running = silent
    desk.calendar.read()
    desk.calendar.read()
    waits.set()
    assert desk.calendar.status().problem == calendar_link.OUTLOOK_SILENT
    assert len(begun) == 1 and len(desk.meetings()) == 1


def test_an_outlook_that_closes_meanwhile_is_a_problem_and_nothing_of_it_is_logged(desk, pc, caplog):
    caplog.set_level(logging.DEBUG)
    desk.calendar.connect_outlook()
    pc.items = [appointment(Subject=fault(OSError))]
    desk.calendar.read()
    assert desk.calendar.status().problem == calendar_link.OUTLOOK_SILENT
    assert TITLE not in caplog.text and "title" not in caplog.text and "Kim" not in caplog.text


def test_disconnected_while_outlook_says_no_to_names_stays_disconnected(desk, pc):
    desk.calendar.connect_outlook()

    def leaves():
        desk.calendar.disconnect()
        raise fault(RefusedError)

    pc.name = leaves
    desk.calendar.read()
    assert not desk.connected and secrets.get_secret(calendar_link.LINK_NAME) is None


def test_it_is_offered_only_where_there_is_a_classic_outlook(tmp_path, pc, desk):
    deps = make_deps(tmp_path, settings=Settings(setup_done=True))
    app = api.create_app(deps, token="t" * 20, calendar=desk.calendar, run_jobs=False)
    with TestClient(app, headers={"Authorization": f"Bearer {'t' * 20}"}) as client:
        assert client.get("/calendar").json()["outlook_here"] is True
        answer = client.put("/calendar/outlook").json()
        assert (answer["connected"], answer["outlook"], answer["host"]) == (True, True, None)
        assert client.delete("/calendar/link").json()["connected"] is False
        pc.here = False
        assert client.get("/calendar").json()["outlook_here"] is False
        refused = client.put("/calendar/outlook")
        assert (refused.status_code, refused.json()["detail"]) == (409, calendar_link.NO_OUTLOOK)


@pytest.mark.skipif(sys.platform == "win32", reason="Windows can have an Outlook")
def test_there_is_none_outside_windows():
    assert outlook.on_this_pc() is None

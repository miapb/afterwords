"""The connection to a calendar: the link stays secret, and nothing waits for it."""
import gzip
import logging
import threading
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from fakes import make_deps
from meetingnotes import api, calendar_link, secrets
from meetingnotes.calendar_link import CalendarError, CalendarLink, CalendarStoreError
from meetingnotes.calls import Call
from meetingnotes.config import Settings
from test_calls import FakeCalls

TOKEN = "test-token-0123456789abcdef"
SECRET = "private-made-up"
LINK = f"https://calendar.google.com/calendar/ical/kim%40example.com/{SECRET}/basic.ics"
TITLE = "Budget for Ærø"
NOW = datetime(2027, 3, 24, 9, 0, tzinfo=UTC)


def event(title, start, minutes=60, **more):
    def text(moment):
        return moment.strftime("%Y%m%dT%H%M%SZ")

    lines = [f"UID:{title}", f"SUMMARY:{title}", f"DTSTART:{text(start)}"]
    lines += [f"DTEND:{text(start + timedelta(minutes=minutes))}", *more.values()]
    return "\r\n".join(["BEGIN:VEVENT", *lines, "END:VEVENT", ""])


class Desk:
    """A calendar on the internet, a clock, and the connection to it."""

    def __init__(self):
        self.now = NOW
        self.events = [event(TITLE, NOW)]
        self.answer = None
        self.asked = []
        self.connected = False
        self.calendar = self.opened()

    def opened(self):
        """As at a new start of the app."""
        return CalendarLink(
            lambda: self.connected, self.remember, transport=httpx.MockTransport(self.serve),
            now=lambda: self.now,
        )  # fmt: skip

    def remember(self, connected):
        self.connected = connected

    def serve(self, request):
        self.asked.append(str(request.url))
        if isinstance(self.answer, Exception):
            raise self.answer
        if self.answer is not None:
            return self.answer(request)
        text = "BEGIN:VCALENDAR\r\n" + "".join(self.events) + "END:VCALENDAR\r\n"
        return httpx.Response(200, content=text.encode(), headers={"Content-Type": "text/calendar"})

    def titles(self):
        return [m.title for m in self.calendar.upcoming()]


@pytest.fixture
def desk():
    return Desk()


def test_a_calendar_is_read_before_its_link_is_saved(desk, fake_keyring):
    desk.calendar.connect(f"  {LINK} ")
    assert desk.asked == [LINK]
    assert secrets.get_secret(calendar_link.LINK_NAME) == LINK
    status = desk.calendar.status()
    assert (status.connected, status.host, status.problem) == (True, "calendar.google.com", None)
    assert status.read_at == NOW
    assert desk.titles() == [TITLE]


def test_a_link_for_calendar_apps_is_read_over_a_secure_connection(desk):
    desk.calendar.connect("webcal://cloud.example.com/feed?export")
    assert desk.asked == ["https://cloud.example.com/feed?export"]


@pytest.mark.parametrize(
    "link, problem",
    [
        ("calendar.google.com", calendar_link.NOT_A_LINK),
        ("file:///etc/passwd", calendar_link.NOT_A_LINK),
        ("https://", calendar_link.NOT_A_LINK),
        ("https://a.example/x y", calendar_link.NOT_A_LINK),
        ("https://a.example/" + "x" * 1200, calendar_link.NOT_A_LINK),
        ("https://a.example:port/", calendar_link.NOT_A_LINK),
        ("http://a.example/basic.ics", calendar_link.NOT_SECURE),
    ],
)
def test_what_is_no_secure_link_is_refused_unasked(desk, link, problem):
    with pytest.raises(CalendarError) as caught:
        desk.calendar.connect(link)
    assert str(caught.value) == problem
    assert not desk.asked and not desk.connected


def web_page(request):
    return httpx.Response(200, text="<!DOCTYPE html><title>Sign in</title>")


def too_large(request):
    return httpx.Response(200, content=b"BEGIN:VCALENDAR\r\n" + b"X-A:b\r\n" * (calendar_link.MAX_BYTES // 6))


@pytest.mark.parametrize(
    "answer, problem",
    [
        (lambda r: httpx.Response(404), calendar_link.NOT_FOUND),
        (lambda r: httpx.Response(503), calendar_link.NO_ANSWER),
        (web_page, calendar_link.NOT_A_CALENDAR),
        (lambda r: httpx.Response(200, content=b"\xff\x00\xfe" * 100), calendar_link.NOT_A_CALENDAR),
        (too_large, calendar_link.TOO_LARGE),
        (lambda r: httpx.Response(302, headers={"Location": LINK}), calendar_link.NOT_FOUND),
        (lambda r: httpx.Response(302, headers={"Location": "http://a.example/"}), calendar_link.NOT_SECURE),
        (httpx.ConnectError(f"no way to {LINK}"), calendar_link.NO_ANSWER),
        (httpx.ReadTimeout("slow"), calendar_link.NO_ANSWER),
        (httpx.ProxyError("refused"), calendar_link.NO_SECURE_CONNECTION),
    ],
)
def test_a_calendar_that_cannot_be_read_is_not_connected_and_says_why(
    desk, answer, problem, caplog, fake_keyring
):
    caplog.set_level(logging.DEBUG)
    desk.answer = answer
    with pytest.raises(CalendarError) as caught:
        desk.calendar.connect(LINK)
    assert str(caught.value) == problem
    assert not desk.connected and not fake_keyring
    assert SECRET not in caplog.text


def packed(times, encoding):
    body = b"BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n"
    for _ in range(times):
        body = gzip.compress(body)
    # As a stream: httpx unpacks it while it is read, as it does from the network.
    return lambda request: httpx.Response(200, stream=httpx.ByteStream(body), headers=encoding)


@pytest.mark.parametrize(
    "encoding",
    [
        [("Content-Encoding", "gzip, gzip")],
        [("Content-Encoding", "gzip")] * 2,
        [("Content-Encoding", "GZIP, identity, deflate")],
    ],
)
def test_an_answer_packed_more_than_once_is_refused(desk, encoding, fake_keyring):
    desk.answer = packed(2, encoding)
    with pytest.raises(CalendarError) as caught:
        desk.calendar.connect(LINK)
    assert str(caught.value) == calendar_link.NOT_A_CALENDAR
    assert not desk.connected and not fake_keyring


@pytest.mark.parametrize("times, encoding", [(1, "gzip"), (1, "GZIP"), (0, "identity"), (0, "utf-8")])
def test_a_calendar_that_is_packed_once_or_not_at_all_is_read(desk, times, encoding):
    desk.answer = packed(times, [("Content-Encoding", encoding)])
    desk.calendar.connect(LINK)
    assert desk.connected


def test_a_moved_calendar_is_followed(desk):
    desk.answer = lambda r: (
        httpx.Response(301, headers={"Location": "/new.ics"})
        if r.url.path != "/new.ics"
        else httpx.Response(200, text="BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n")
    )
    desk.calendar.connect("https://a.example/old.ics")
    assert desk.asked[-1] == "https://a.example/new.ics"


def test_neither_the_link_nor_a_title_is_logged(desk, caplog):
    caplog.set_level(logging.DEBUG)
    desk.calendar.connect(LINK)
    desk.calendar.read()
    desk.calendar.disconnect()
    assert "calendar connected" in caplog.text
    for secret in (SECRET, "kim", TITLE, "calendar.google.com"):
        assert secret not in caplog.text
    # Other requests are still logged.
    with httpx.Client(transport=httpx.MockTransport(web_page)) as client:
        client.get("https://other.example/")
    assert "other.example" in caplog.text


def test_after_a_failure_the_last_meetings_stay_and_the_reason_is_told(desk):
    desk.calendar.connect(LINK)
    desk.answer = httpx.ConnectError("gone")
    desk.now += timedelta(minutes=15)
    desk.calendar.read()
    status = desk.calendar.status()
    assert (status.problem, status.read_at) == (calendar_link.NO_ANSWER, NOW)
    assert desk.titles() == [TITLE]
    desk.answer = None
    desk.calendar.read()
    assert desk.calendar.status().problem is None


def test_it_is_read_every_quarter_and_sooner_after_a_failure_or_a_changed_clock(desk):
    due = desk.calendar._due
    assert not due()
    desk.calendar.connect(LINK)
    assert not due()
    desk.now = NOW + timedelta(minutes=14)
    assert not due()
    desk.now = NOW + timedelta(minutes=15)
    assert due()
    desk.now = NOW - timedelta(hours=1)
    assert due()
    desk.now = NOW + timedelta(minutes=15)
    desk.answer = httpx.ConnectError("gone")
    desk.calendar.read()
    assert not due()
    desk.now += timedelta(minutes=2)
    assert due()


def test_the_next_start_reads_the_saved_link(desk):
    desk.calendar.connect(LINK)
    desk.calendar = desk.opened()
    assert desk.calendar._due()
    assert desk.calendar.status() == calendar_link.CalendarStatus(True, None, False, False, None, None)
    desk.calendar.read()
    assert desk.titles() == [TITLE]


def test_without_a_calendar_the_credential_store_is_left_alone(desk, monkeypatch):
    monkeypatch.setattr(secrets, "get_secret", lambda name: pytest.fail("asked"))
    desk.calendar.read()
    assert not desk.calendar._due() and not desk.asked


def test_a_missing_link_or_a_locked_store_is_told_and_not_asked_again_and_again(desk, monkeypatch):
    desk.connected = True
    desk.calendar.read()
    assert desk.calendar.status().problem == calendar_link.LINK_GONE

    def locked(name):
        raise secrets.StoreLockedError

    monkeypatch.setattr(secrets, "get_secret", locked)
    desk.calendar.read()
    assert desk.calendar.status().problem == secrets.LOCKED
    desk.now += timedelta(hours=5)
    assert not desk.calendar._due()


def test_a_store_that_cannot_save_the_link_leaves_nothing_connected(desk, monkeypatch, caplog):
    def broken(name, value):
        raise OSError(value)

    monkeypatch.setattr(secrets, "set_secret", broken)
    with pytest.raises(CalendarStoreError) as caught:
        desk.calendar.connect(LINK)
    assert SECRET not in str(caught.value) + caplog.text
    assert not desk.connected and not desk.titles()


def test_settings_that_cannot_be_saved_leave_no_link_behind(desk, fake_keyring):
    def full(connected):
        raise OSError("full")

    calendar = CalendarLink(lambda: False, full, transport=httpx.MockTransport(desk.serve), now=lambda: NOW)
    with pytest.raises(OSError):
        calendar.connect(LINK)
    assert not fake_keyring


def test_a_calendar_that_took_too_long_is_not_connected_after_all(desk, monkeypatch, fake_keyring):
    monkeypatch.setattr(calendar_link, "CONNECT_S", -1)
    with pytest.raises(CalendarError):
        desk.calendar.connect(LINK)
    assert not desk.connected and not fake_keyring


def test_disconnecting_forgets_the_link_and_the_meetings(desk, fake_keyring):
    desk.calendar.connect(LINK)
    desk.calendar.disconnect()
    assert not fake_keyring and not desk.connected
    assert not desk.titles() and desk.calendar.current() is None
    desk.calendar.read()
    assert len(desk.asked) == 1


def test_disconnecting_works_without_a_credential_store(desk, monkeypatch):
    desk.calendar.connect(LINK)

    def gone(name):
        raise secrets.NoStoreError

    monkeypatch.setattr(secrets, "delete_secret", gone)
    with pytest.raises(CalendarStoreError) as caught:
        desk.calendar.disconnect()
    assert str(caught.value) == calendar_link.STILL_STORED
    assert not desk.connected and not desk.titles()


def test_what_was_being_read_while_disconnecting_does_not_come_back(desk):
    desk.calendar.connect(LINK)
    begun, go_on = threading.Event(), threading.Event()

    def slowly(request):
        begun.set()
        go_on.wait(10)
        return httpx.Response(200, text="BEGIN:VCALENDAR\r\n" + event("Late", NOW) + "END:VCALENDAR\r\n")

    desk.answer = slowly
    reading = threading.Thread(target=desk.calendar.read)
    reading.start()
    assert begun.wait(10)
    # Nothing waits for the reading.
    assert desk.calendar.current().title == TITLE
    desk.calendar.disconnect()
    go_on.set()
    reading.join(10)
    desk.connected = True
    assert not desk.titles()


def test_the_thread_reads_and_stops(desk):
    desk.calendar.connect(LINK)
    desk.calendar = desk.opened()
    asked = threading.Event()
    desk.answer = lambda r: (asked.set(), httpx.Response(500))[1]
    desk.calendar.start()
    assert asked.wait(10)
    desk.calendar.stop()
    assert not desk.calendar._thread.is_alive()


# Which meeting a call belongs to


def at(minutes):
    return NOW + timedelta(minutes=minutes)


@pytest.mark.parametrize(
    "events, minute, expected",
    [
        ([event("A", at(0))], 0, "A"),
        ([event("A", at(0))], 59, "A"),
        ([event("A", at(0))], 60, None),
        ([event("A", at(5))], 0, "A"),
        ([event("A", at(6))], 0, None),
        ([event("A", at(0)), event("B", at(30))], 10, "A"),
        ([event("A", at(0)), event("B", at(30))], 40, None),
        # One after the other: a call just before the second is for that one.
        ([event("A", at(0)), event("B", at(60))], 50, "A"),
        ([event("A", at(0)), event("B", at(60))], 57, "B"),
        ([event("A", at(0)), event("B", at(60))], 60, "B"),
        ([event("A", at(0), 5), event("B", at(5))], 0, None),
        ([event("", at(0))], 10, None),
    ],
)
def test_which_meeting_is_on(desk, events, minute, expected):
    desk.events = events
    desk.calendar.connect(LINK)
    desk.now = at(minute)
    current = desk.calendar.current()
    assert (current.title if current else None) == expected


def test_a_meeting_the_person_said_no_to_is_not_on(desk):
    no = "ATTENDEE;PARTSTAT=DECLINED:mailto:kim@example.com"
    desk.events = [event("No", NOW, answer=no), event("Yes", NOW)]
    desk.calendar.connect(LINK)
    assert desk.titles() == ["Yes"]
    assert desk.calendar.current().title == "Yes"


def test_the_next_meetings_are_those_of_the_next_week(desk):
    desk.events = [event("Over", at(-30), 29), event("On", at(-30)), event("Far", at(7 * 24 * 60 + 1))]
    desk.calendar.connect(LINK)
    assert desk.titles() == ["On"]


# The service


@pytest.fixture
def client(tmp_path, desk):
    deps = make_deps(tmp_path, settings=Settings(setup_done=True))
    call = FakeCalls(Call(4, "Zoom", "2027-03-24T09:00:00+00:00"))
    app = api.create_app(deps, TOKEN, run_jobs=False, calls=call, calendar=desk.calendar)
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as opened:
        yield opened


def test_connecting_over_the_api_never_gives_the_link_back(client, desk):
    assert client.get("/calendar").json() == {
        "connected": False, "host": None, "outlook": False, "outlook_here": False, "names_left_out": False,
        "problem": None, "read_at": None, "meetings": [],
    }  # fmt: skip
    answer = client.put("/calendar/link", json={"link": LINK})
    assert answer.status_code == 200
    [meeting] = answer.json()["meetings"]
    assert (meeting["title"], meeting["start"]) == (TITLE, "2027-03-24T09:00:00+00:00")
    for path in ("/calendar", "/settings", "/events/state"):
        assert SECRET not in client.get(path).text
    assert client.post("/calendar/read").json()["meetings"] == [meeting]
    assert client.delete("/calendar/link").json()["connected"] is False


def test_a_link_that_does_not_work_is_answered_with_why(client, desk):
    for link in ("http://a.example/" + SECRET, "x" * 5000 + SECRET, LINK):
        desk.answer = web_page
        answer = client.put("/calendar/link", json={"link": link})
        assert answer.status_code in (409, 422)
        assert SECRET not in answer.text
    assert answer.json() == {"detail": calendar_link.NOT_A_CALENDAR}


def test_the_question_about_a_call_has_the_meeting_and_the_recording_its_title(client, desk):
    def question():
        return client.get("/events/state").json()["call_question"]

    assert question()["calendar_meeting"] is None
    client.put("/calendar/link", json={"link": LINK})
    planned = question()["calendar_meeting"]
    assert planned["title"] == TITLE
    # A calendar that does not answer changes nothing.
    desk.answer = httpx.ConnectError("gone")
    client.post("/calendar/read")
    assert question()["calendar_meeting"] == planned

    recording = client.post("/recording/start", json={"calendar_meeting_id": planned["id"]}).json()
    assert client.get(f"/meetings/{recording['meeting_id']}").json()["meeting"]["title"] == TITLE


@pytest.mark.parametrize("body", [{}, {"calendar_meeting_id": "gone"}, {"title": "Typed"}])
def test_other_recordings_are_named_as_before(client, desk, body):
    client.put("/calendar/link", json={"link": LINK})
    if "title" in body:
        body = {**body, "calendar_meeting_id": client.get("/calendar").json()["meetings"][0]["id"]}
    recording = client.post("/recording/start", json=body).json()
    title = client.get(f"/meetings/{recording['meeting_id']}").json()["meeting"]["title"]
    assert title != TITLE
    assert title == body.get("title", title)


def test_the_connection_is_a_setting_of_the_service_only(tmp_path):
    deps = make_deps(tmp_path)
    app = api.create_app(deps, TOKEN, run_jobs=False)
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        assert "calendar_connected" not in client.get("/settings").json()
        assert client.patch("/settings", json={"calendar_connected": True}).status_code == 422

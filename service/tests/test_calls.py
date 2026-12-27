"""Noticing calls: what counts as one, what is left out. With a real sound server: test_pulse.py."""
import ctypes
import logging
import os
import sys
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from fakes import make_deps
from meetingnotes import api, calls
from meetingnotes.calls import AWAY_S, CALL_AFTER_S, RETRY_S, SILENT_S, Call, CallWatcher
from meetingnotes.config import Settings

TOKEN = "test-token-0123456789abcdef"
TEAMS, CHROME = "Microsoft Teams", "Google Chrome"


class Desk:
    """A computer with programs on it, and a clock."""

    def __init__(self):
        self.now = 1000.0
        self.microphone, self.speakers = set(), set()
        self.asked = []
        self.fails = self.recording = False
        self.opened = self.closed = 0
        self.settings = Settings()
        self.watcher = CallWatcher(
            enabled=lambda: self.settings.notice_calls,
            left_alone=lambda: self.settings.calls_left_alone,
            recording=lambda: self.recording,
            open_look=self.open,
            clock=lambda: self.now,
        )

    def open(self):
        if self.fails:
            raise OSError("no sound server")
        self.opened += 1
        return self

    def on_microphone(self):
        if self.fails:
            raise OSError("gone")
        self.asked.append("microphone")
        return set(self.microphone)

    def playing(self):
        self.asked.append("speakers")
        return set(self.speakers)

    def close(self):
        self.closed += 1

    def passes(self, seconds):
        for _ in range(int(seconds // calls.LOOK_EVERY_S) + 1):
            self.watcher.step()
            self.now += calls.LOOK_EVERY_S

    @property
    def question(self):
        found = self.watcher.to_record()
        return found and (found.id, found.program)

    @property
    def call(self):
        found = self.watcher.current()
        return found and (found.id, found.program)


@pytest.fixture
def desk():
    return Desk()


def test_a_program_is_on_a_call_once_it_has_used_the_microphone_for_a_while(desk):
    desk.microphone = {TEAMS}
    desk.watcher.step()
    desk.now += CALL_AFTER_S - 0.1
    desk.watcher.step()
    assert desk.call is None
    desk.now += 0.1
    desk.watcher.step()
    assert desk.call == (1, TEAMS)


def test_the_call_says_when_the_program_took_the_microphone(desk, monkeypatch):
    monkeypatch.setattr(calls.store, "now_iso", lambda: f"at {desk.now:.0f}")
    desk.microphone = {TEAMS}
    desk.passes(60)
    assert desk.watcher.current() == Call(1, TEAMS, "at 1000")


def test_short_uses_one_after_another_are_no_call(desk):
    for _ in range(5):
        desk.microphone = {CHROME}
        desk.passes(6)
        desk.microphone = set()
        desk.passes(1)
    assert desk.call is None


def test_a_mute_that_lets_go_of_the_microphone_does_not_end_the_call(desk):
    desk.microphone = {CHROME}
    desk.passes(30)
    desk.microphone, desk.speakers = set(), {CHROME}
    desk.passes(AWAY_S - 30)
    assert desk.call == (1, CHROME)
    desk.microphone = {CHROME}
    desk.passes(30)
    assert desk.call == (1, CHROME)
    # The time it was away does not add up over several mutes.
    desk.microphone = set()
    desk.passes(AWAY_S - 30)
    assert desk.call == (1, CHROME)


def test_a_call_is_over_when_its_program_is_silent_too(desk):
    desk.microphone, desk.speakers = {TEAMS}, {CHROME}
    desk.passes(30)
    desk.microphone = set()
    desk.passes(SILENT_S - 4)
    assert desk.call == (1, TEAMS)
    desk.passes(6)
    assert desk.call is None
    # The next meeting in the same program, a minute later.
    desk.microphone = {TEAMS}
    desk.passes(CALL_AFTER_S + 3)
    assert desk.call == (2, TEAMS)


def test_music_in_another_tab_does_not_keep_a_call_alive_for_ever(desk):
    desk.microphone, desk.speakers = {CHROME}, {CHROME}
    desk.passes(30)
    desk.microphone = set()
    desk.passes(AWAY_S + 3)
    assert desk.call is None


def test_with_two_calls_the_first_one_counts_until_it_ends(desk):
    desk.microphone = {TEAMS}
    desk.passes(30)
    desk.microphone = {TEAMS, CHROME}
    desk.passes(30)
    assert desk.call == (1, TEAMS)
    desk.microphone = {CHROME}
    desk.passes(SILENT_S + 3)
    assert desk.call == (2, CHROME)


def test_who_plays_sound_is_only_asked_for_after_a_call(desk):
    desk.passes(30)
    desk.microphone = {TEAMS}
    desk.passes(60)
    assert "speakers" not in desk.asked
    desk.microphone = set()
    desk.passes(3)
    assert "speakers" in desk.asked
    desk.passes(60)
    desk.asked.clear()
    desk.passes(60)
    assert "speakers" not in desk.asked


def test_a_program_on_the_list_is_no_call_whatever_its_case(desk):
    desk.settings.calls_left_alone = ["microsoft teams"]
    desk.microphone = {TEAMS}
    desk.passes(60)
    assert desk.call is None
    desk.microphone = {TEAMS, CHROME}
    desk.passes(30)
    assert desk.call == (1, CHROME)
    # Put on the list during the call: gone at once, not at the next look.
    desk.settings.calls_left_alone = [CHROME]
    assert desk.call is None


def test_nothing_is_looked_at_while_it_is_off(desk):
    desk.microphone = {TEAMS}
    desk.passes(30)
    desk.settings.notice_calls = False
    assert desk.call is None
    desk.watcher.step()
    desk.asked.clear()
    desk.passes(60)
    assert desk.asked == [] and (desk.opened, desk.closed) == (1, 1)
    desk.settings.notice_calls = True
    desk.passes(3)
    assert desk.call is None
    desk.passes(CALL_AFTER_S)
    assert desk.call == (2, TEAMS)


def test_a_sound_server_that_starts_again_does_not_end_the_call(desk):
    desk.microphone = {TEAMS}
    desk.passes(30)
    desk.fails = True
    desk.watcher.step()
    desk.fails = False
    desk.now += calls.LOOK_EVERY_S
    desk.watcher.step()
    assert desk.call == (1, TEAMS) and (desk.opened, desk.closed) == (2, 1)


def test_without_a_sound_server_it_tries_again_now_and_then(desk, caplog):
    caplog.set_level(logging.DEBUG)
    desk.microphone, desk.fails = {TEAMS}, True
    desk.passes(RETRY_S * 4)
    assert desk.call is None
    assert caplog.messages == ["calls cannot be noticed now: OSError"]
    desk.fails = False
    desk.passes(RETRY_S + CALL_AFTER_S + 3)
    assert desk.call == (1, TEAMS)


def test_the_question_comes_once_for_each_call(desk):
    desk.microphone = {TEAMS}
    desk.passes(6)
    assert desk.question is None
    desk.passes(9)
    # It stays while nobody answers.
    assert desk.question == (1, TEAMS)
    desk.passes(300)
    assert desk.question == (1, TEAMS)
    assert desk.watcher.answer(1).program == TEAMS
    assert desk.question is None and desk.call == (1, TEAMS)
    # Muted, and back again: still the same call.
    desk.microphone, desk.speakers = set(), {TEAMS}
    desk.passes(60)
    desk.microphone = {TEAMS}
    desk.passes(30)
    assert desk.question is None
    # The next one.
    desk.microphone, desk.speakers = set(), set()
    desk.passes(30)
    desk.microphone = {TEAMS}
    desk.passes(15)
    assert desk.question == (2, TEAMS)


def test_the_question_goes_away_when_the_call_ends(desk):
    desk.microphone = {TEAMS}
    desk.passes(30)
    desk.microphone = set()
    desk.passes(SILENT_S + 3)
    assert desk.question is None
    assert desk.watcher.answer(1) is None


def test_a_call_that_was_recorded_is_not_asked_about(desk):
    desk.recording = True
    desk.microphone = {TEAMS}
    desk.passes(30)
    assert desk.question is None
    # Stopped in the middle of the call, which was a choice.
    desk.recording = False
    desk.passes(30)
    assert desk.question is None
    desk.microphone = {TEAMS, CHROME}
    desk.passes(15)
    assert desk.question == (2, CHROME)


def test_the_name_of_a_program_is_never_logged(desk, caplog):
    caplog.set_level(logging.DEBUG)
    desk.microphone = {TEAMS}
    desk.passes(30)
    desk.microphone = set()
    desk.passes(60)
    assert TEAMS not in caplog.text


@pytest.mark.parametrize(
    "file_name, name",
    [
        ("ms-teams.exe", "Microsoft Teams"),
        ("Zoom.exe", "Zoom"),
        ("zoom", "Zoom"),
        ("CHROME.EXE", "Google Chrome"),
        ("firefox-bin", "Firefox"),
        ("Jitsi Meet.exe", "Jitsi Meet"),
        ("a\nb\x00.exe", "ab"),
        ("x" * 200, "x" * 60),
        ("SystemSettings.exe", None),
        ("obs64.exe", None),
        ("pavucontrol", None),
        ("AfterWords.exe", None),
        (".exe", None),
        ("", None),
    ],
)
def test_programs_have_the_names_people_know(file_name, name):
    assert calls.program_name(file_name) == name


def test_a_web_view_counts_as_the_program_around_it():
    from meetingnotes.calls_windows import WindowsLook

    look = object.__new__(WindowsLook)
    look._processes = lambda: {
        10: ("ms-teams.exe", 1),
        20: ("msedgewebview2.exe", 10),
        21: ("msedgewebview2.exe", 20),
        # Its program has ended.
        30: ("msedgewebview2.exe", 29),
        # Numbers are used again, so there can be a circle.
        40: ("msedgewebview2.exe", 41),
        41: ("msedgewebview2.exe", 40),
    }
    look._file_name = lambda pid: look._processes()[pid][0]
    assert [look._name(pid) for pid in (10, 21, 30, 40)] == ["Microsoft Teams", "Microsoft Teams", None, None]


def test_a_paused_stream_and_a_part_of_the_sound_server_use_no_microphone():
    from meetingnotes.calls_linux import LinuxLook, _SourceOutputInfo
    from meetingnotes.recorder import pulse

    look = object.__new__(LinuxLook)
    look._property = lambda stream, key: "zoom" if key == b"application.process.binary" else "1"

    def found(**fields):
        look._found = []
        look._output_info(None, ctypes.pointer(_SourceOutputInfo(source=7, **fields)), 0, None)
        return look._found

    assert found(client=3) == [(7, "Zoom")]
    assert found(client=3, corked=1) == []
    assert found(client=pulse._UNSET) == []


def test_a_sound_server_that_cannot_answer_is_a_failure_not_an_empty_list():
    from meetingnotes.calls_linux import LinuxLook
    from meetingnotes.recorder.core import DeviceLost

    look = object.__new__(LinuxLook)
    look._on_output, look._context, look._changed = None, None, True
    look.pump, look.sources = lambda: None, list
    look._lib = SimpleNamespace(pa_context_get_source_output_info_list=lambda *_: None)
    look._start = lambda _operation: look._output_info(None, None, -1, None)
    look.wait = lambda _done: None
    for _ in range(2):
        with pytest.raises(DeviceLost):
            look.on_microphone()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_windows_answers_who_uses_the_microphone_and_who_plays():
    from meetingnotes.calls_windows import WindowsLook

    look = WindowsLook()
    try:
        # GitHub's machines have no sound card, so these are empty there.
        assert look.on_microphone() == look.on_microphone()
        assert isinstance(look.playing(), set)
        assert look._processes()[os.getpid()][0].casefold() == look._file_name(os.getpid()).casefold()
    finally:
        look.close()


# The API


class FakeCalls:
    def __init__(self, call=None):
        self.call, self.started, self.stopped = call, False, False

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True

    def current(self):
        return self.call

    def to_record(self):
        return self.call

    def answer(self, call_id):
        answered, self.call = self.call, None
        return answered if answered and answered.id == call_id else None


def client_for(deps, **kwargs):
    app = api.create_app(deps, TOKEN, run_jobs=False, **kwargs)
    return TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"})


def test_the_state_says_which_program_is_on_a_call(tmp_path):
    found = FakeCalls(Call(4, "Zoom", "2026-03-02T09:00:00+00:00"))
    with client_for(make_deps(tmp_path), calls=found) as client:
        assert found.started
        assert client.get("/events/state").json()["call"] == {
            "id": 4, "program": "Zoom", "since": "2026-03-02T09:00:00+00:00",
        }  # fmt: skip
        found.call = None
        assert client.get("/events/state").json()["call"] is None
    assert found.stopped


def test_the_question_is_answered_with_no_or_never(tmp_path):
    zoom = Call(4, "Zoom", "2026-03-02T09:00:00+00:00")
    found = FakeCalls(zoom)
    deps = make_deps(tmp_path, settings=Settings(setup_done=True))
    with client_for(deps, calls=found) as client:

        def question():
            return client.get("/events/state").json()["call_question"]

        assert question() == {"kind": "record", "call_id": 4, "program": "Zoom"}
        assert client.post("/calls/4/answer", json={"answer": "not_now"}).status_code == 204
        assert question() is None
        assert client.post("/calls/4/answer", json={"answer": "not_now"}).status_code == 404
        assert client.get("/settings").json()["calls_left_alone"] == []
        for _ in range(2):
            found.call = zoom
            assert client.post("/calls/4/answer", json={"answer": "never"}).status_code == 204
        assert client.get("/settings").json()["calls_left_alone"] == ["Zoom"]
        assert client.post("/calls/4/answer", json={"answer": "yes"}).status_code == 422


def test_nobody_is_asked_before_the_app_is_set_up(tmp_path):
    found = FakeCalls(Call(1, "Zoom", "2026-03-02T09:00:00+00:00"))
    with client_for(make_deps(tmp_path, settings=Settings(setup_done=False)), calls=found) as client:
        assert client.get("/events/state").json()["call_question"] is None


def test_the_choices_are_settings(tmp_path):
    with client_for(make_deps(tmp_path)) as client:
        settings = client.get("/settings").json()
        assert (settings["notice_calls"], settings["calls_left_alone"]) == (True, [])
        changed = {"notice_calls": False, "calls_left_alone": ["Zoom", " zoom ", "Discord"]}
        assert client.patch("/settings", json=changed).json()["calls_left_alone"] == ["Zoom", "Discord"]
        saved = Settings.load(tmp_path)
        assert (saved.notice_calls, saved.calls_left_alone) == (False, ["Zoom", "Discord"])
        for bad in ("Zoom", [""], ["x" * 61], ["a"] * 101, [3]):
            assert client.patch("/settings", json={"calls_left_alone": bad}).status_code == 422

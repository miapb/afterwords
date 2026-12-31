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
from meetingnotes.calls import (
    AWAY_S,
    CALL_AFTER_S,
    QUIET_S,
    RETRY_S,
    RETRY_SOON_S,
    SHORT_FREE_S,
    SILENT_S,
    SURE_AFTER_S,
    Call,
    CallWatcher,
    Recording,
)
from meetingnotes.config import Settings

TOKEN = "test-token-0123456789abcdef"
TEAMS, CHROME = "Microsoft Teams", "Google Chrome"


class Desk:
    """A computer with programs on it, and a clock."""

    def __init__(self):
        self.now = 1000.0
        self.microphone, self.speakers = set(), set()
        self.asked = []
        self.fails = False
        self.recording = None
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
    def stop_question(self):
        found = self.watcher.to_stop()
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


def test_programs_that_only_try_the_microphone_are_no_call(desk):
    for _ in range(5):
        desk.microphone = {CHROME}
        desk.passes(CALL_AFTER_S / 2)
        desk.microphone = set()
        desk.passes(1)
    assert desk.call is None


def test_the_question_is_there_within_a_second_and_a_half(desk):
    desk.microphone = {TEAMS}
    # The shell asks every half second, and its window needs a moment too.
    desk.passes(1.2)
    assert desk.question == (1, TEAMS)


def test_the_question_goes_away_soon_after_a_voice_search(desk):
    # Music in another tab makes no difference.
    desk.microphone, desk.speakers = {CHROME}, {CHROME}
    desk.passes(5)
    assert desk.question == (1, CHROME)
    desk.microphone = set()
    desk.passes(SHORT_FREE_S + 1)
    assert desk.question is None


def test_a_call_joined_after_a_look_at_the_camera_page_is_asked_about_once(desk):
    desk.microphone = {CHROME}
    desk.passes(4)
    desk.watcher.answer(1)
    # The page lets go of the microphone and takes it again to join.
    desk.microphone = set()
    desk.passes(SHORT_FREE_S + 2)
    desk.microphone = {CHROME}
    desk.passes(60)
    assert desk.question is None and desk.call == (1, CHROME)


def test_the_question_comes_back_when_nobody_answered_and_the_microphone_is_used_again(desk):
    desk.microphone = {CHROME}
    desk.passes(4)
    desk.microphone = set()
    desk.passes(SHORT_FREE_S + 2)
    assert desk.question is None
    desk.microphone = {CHROME}
    desk.watcher.step()
    assert desk.question == (1, CHROME)


def test_the_question_stays_through_a_mute_in_a_longer_call(desk):
    desk.microphone, desk.speakers = {CHROME}, {CHROME}
    desk.passes(SURE_AFTER_S + 1)
    desk.microphone = set()
    desk.passes(60)
    assert desk.question == (1, CHROME)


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


def test_who_plays_sound_is_not_asked_for_at_every_look(desk):
    desk.microphone, desk.speakers = {TEAMS}, {TEAMS}
    desk.passes(30)
    desk.microphone = set()
    desk.asked.clear()
    desk.passes(60)
    assert 10 < desk.asked.count("speakers") <= 60 / calls.PLAYING_EVERY_S + 1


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
    desk.watcher.step()
    assert desk.call is None
    desk.passes(CALL_AFTER_S + 1)
    assert desk.call == (2, TEAMS)


def test_a_sound_server_that_starts_again_does_not_end_the_call(desk):
    desk.microphone = {TEAMS}
    desk.passes(30)
    desk.fails = True
    desk.watcher.step()
    # Looks come faster than it starts.
    desk.passes(RETRY_SOON_S - 1)
    desk.fails = False
    desk.passes(2)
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
    desk.watcher.step()
    assert desk.question is None
    desk.passes(3)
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
    desk.recording = Recording(1)
    desk.microphone = {TEAMS}
    desk.passes(30)
    assert desk.question is None
    # Stopped in the middle of the call, which was a choice.
    desk.recording = None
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

    # The same when it can't say which devices are the computer's own sound: the next look asks again.
    def no_sources():
        raise DeviceLost("the sound server did not say which devices there are")

    look.sources = no_sources
    look._start = lambda _operation: look._output_info(None, None, 1, None)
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


def recorded(desk, *programs):
    desk.microphone = set(programs)
    desk.passes(30)
    desk.recording = Recording(1)
    desk.passes(6)


def test_a_recorded_call_that_is_over_is_asked_about(desk):
    recorded(desk, TEAMS)
    desk.microphone = set()
    desk.passes(SILENT_S - 4)
    assert desk.stop_question is None
    desk.passes(6)
    assert desk.stop_question == (1, TEAMS)
    assert desk.call is None
    # Something else in that program, such as a film, does not take the question away.
    desk.speakers = {TEAMS}
    desk.passes(AWAY_S)
    assert desk.stop_question == (1, TEAMS)
    desk.recording = None
    assert desk.stop_question is None
    desk.passes(3)
    desk.recording = Recording(2)
    desk.passes(AWAY_S)
    assert desk.stop_question is None


def test_a_mute_while_others_talk_does_not_ask_to_stop(desk):
    recorded(desk, CHROME)
    desk.microphone, desk.speakers = set(), {CHROME}
    for _ in range(20):
        # Nobody is quiet for a whole minute.
        for quiet_s in (0.0, QUIET_S / 2, QUIET_S - 1):
            desk.recording = Recording(1, quiet_s)
            desk.passes(9)
            assert desk.stop_question is None
    desk.recording = Recording(1)
    desk.passes(AWAY_S)
    assert desk.stop_question is None


def test_a_program_that_plays_silence_is_asked_about_after_a_quiet_minute(desk):
    recorded(desk, CHROME)
    desk.speakers = {CHROME}
    # Long quiet before somebody mutes says nothing yet.
    desk.recording = Recording(1, 300.0)
    desk.passes(30)
    desk.microphone = set()
    desk.passes(QUIET_S - 6)
    assert desk.stop_question is None
    desk.passes(9)
    assert desk.stop_question == (1, CHROME)


def test_the_next_meeting_after_one_that_ended_in_silence_is_asked_about(desk):
    recorded(desk, CHROME)
    desk.microphone, desk.speakers = set(), {CHROME}
    desk.recording = Recording(1, 300.0)
    desk.passes(QUIET_S + 6)
    assert desk.stop_question == (1, CHROME)
    desk.recording = None
    desk.watcher.step()
    assert desk.call is None
    desk.microphone = {CHROME}
    desk.passes(CALL_AFTER_S + 5)
    assert desk.question == (2, CHROME)


def test_the_question_to_stop_goes_away_when_the_program_takes_the_microphone_again(desk):
    recorded(desk, TEAMS)
    desk.microphone = set()
    desk.passes(30)
    assert desk.stop_question == (1, TEAMS)
    desk.microphone = {TEAMS}
    desk.watcher.step()
    assert desk.stop_question is None and desk.call is None
    # Too short for a call, such as a test of the microphone.
    desk.microphone = set()
    desk.passes(3)
    assert desk.stop_question == (1, TEAMS)
    # The next meeting in the same program gets a question of its own.
    desk.microphone = {TEAMS}
    desk.passes(30)
    assert desk.stop_question is None and desk.call == (2, TEAMS)
    desk.microphone = set()
    desk.passes(30)
    assert desk.stop_question == (2, TEAMS)


def test_keep_recording_holds_for_that_call_only(desk):
    recorded(desk, TEAMS)
    desk.microphone = set()
    desk.passes(30)
    assert desk.watcher.keep_recording(1).program == TEAMS
    desk.passes(AWAY_S)
    assert desk.stop_question is None
    desk.microphone = {CHROME}
    desk.passes(30)
    assert desk.stop_question is None
    desk.microphone = set()
    desk.passes(30)
    assert desk.stop_question == (2, CHROME)
    # The next recording starts afresh.
    desk.recording = None
    desk.passes(3)
    recorded(desk, TEAMS)
    desk.microphone = set()
    desk.passes(30)
    assert desk.stop_question == (3, TEAMS)


def test_nobody_is_asked_to_stop_while_another_recorded_call_goes_on(desk):
    recorded(desk, TEAMS, CHROME)
    desk.microphone = {CHROME}
    desk.passes(60)
    assert desk.stop_question is None
    desk.microphone = set()
    desk.passes(30)
    # One answer is enough for all that are over.
    assert desk.watcher.keep_recording(desk.stop_question[0])
    assert desk.stop_question is None


def test_a_recording_in_a_room_is_never_asked_about(desk):
    desk.microphone = {TEAMS}
    desk.passes(30)
    # The call was hung up a moment before.
    desk.microphone = set()
    desk.passes(3)
    desk.recording = Recording(1, 300.0)
    desk.passes(300)
    # A voice search during it is no call.
    desk.microphone = {CHROME}
    desk.passes(3)
    desk.microphone = set()
    desk.passes(300)
    assert desk.stop_question is None
    assert desk.watcher.keep_recording(1) is None


def test_a_voice_search_after_a_recorded_call_does_not_take_its_question_away(desk):
    recorded(desk, CHROME)
    desk.microphone = set()
    desk.passes(30)
    assert desk.stop_question == (1, CHROME)
    desk.microphone = {CHROME}
    desk.passes(4)
    assert desk.stop_question is None
    desk.microphone = set()
    desk.watcher.step()
    assert desk.stop_question == (1, CHROME)
    desk.passes(60)
    assert desk.stop_question == (1, CHROME)


def test_a_call_recorded_when_asked_counts_also_when_it_is_muted_soon(desk):
    desk.microphone, desk.speakers = {CHROME}, {CHROME}
    desk.passes(3)
    assert desk.question == (1, CHROME)
    desk.recording = Recording(1)
    desk.passes(1)
    # Muted for the rest of the call.
    desk.microphone = set()
    desk.passes(AWAY_S + 60)
    assert desk.stop_question is None
    desk.speakers = set()
    desk.passes(SILENT_S + 3)
    assert desk.stop_question == (1, CHROME)


def test_a_yes_just_after_a_mute_counts_too(desk):
    desk.microphone, desk.speakers = {CHROME}, {CHROME}
    desk.passes(3)
    desk.microphone = set()
    desk.passes(1)
    assert desk.question == (1, CHROME)
    desk.recording = Recording(1)
    desk.passes(30)
    assert desk.stop_question is None
    desk.speakers = set()
    desk.passes(SILENT_S + 3)
    assert desk.stop_question == (1, CHROME)


def test_a_yes_from_somebody_who_stays_muted_leads_to_the_question_to_stop(desk):
    desk.microphone, desk.speakers = {CHROME}, {CHROME}
    desk.passes(60)
    desk.microphone = set()
    desk.passes(30)
    assert desk.question == (1, CHROME)
    desk.recording = Recording(1)
    desk.watcher.recording_started(1)
    desk.passes(AWAY_S + 60)
    assert desk.stop_question is None
    desk.speakers = set()
    desk.passes(SILENT_S + 3)
    assert desk.stop_question == (1, CHROME)
    # The yes was for that recording only.
    desk.recording = None
    desk.watcher.step()
    desk.recording = Recording(2)
    desk.passes(300)
    assert desk.stop_question is None


def test_a_yes_to_a_call_that_is_over_changes_nothing(desk):
    desk.recording = Recording(1)
    desk.watcher.recording_started(7)
    desk.passes(300)
    assert desk.stop_question is None


def test_a_voice_search_during_a_recording_does_not_answer_for_the_next_call(desk):
    desk.recording = Recording(1)
    desk.microphone = {CHROME}
    desk.passes(4)
    desk.microphone = set()
    desk.passes(3)
    desk.recording = None
    desk.watcher.step()
    assert desk.question is None
    desk.microphone = {CHROME}
    desk.passes(3)
    assert desk.question == (1, CHROME)


def test_a_film_in_another_tab_does_not_put_an_old_call_in_a_room_recording(desk):
    desk.microphone, desk.speakers = {CHROME}, {CHROME}
    desk.passes(30)
    desk.microphone = set()
    desk.passes(6)
    desk.recording = Recording(1)
    desk.passes(AWAY_S + 30)
    desk.speakers = set()
    desk.passes(300)
    assert desk.stop_question is None


def test_a_long_mute_with_people_talking_is_asked_about_once_they_stop(desk):
    recorded(desk, CHROME)
    desk.microphone, desk.speakers = set(), {CHROME}
    desk.passes(AWAY_S + 30)
    assert desk.stop_question is None
    desk.speakers = set()
    desk.passes(SILENT_S + 3)
    assert desk.stop_question == (1, CHROME)


def test_a_meeting_joined_just_before_stop_is_asked_about(desk):
    recorded(desk, TEAMS)
    desk.microphone = set()
    desk.passes(30)
    desk.microphone = {TEAMS}
    desk.passes(4)
    desk.recording = None
    desk.passes(30)
    assert desk.question == (2, TEAMS)


def test_a_call_that_starts_during_the_recording_counts(desk):
    desk.recording = Recording(1)
    desk.passes(30)
    desk.microphone = {TEAMS}
    desk.passes(30)
    desk.microphone = set()
    desk.passes(30)
    assert desk.stop_question == (1, TEAMS)
    desk.settings.calls_left_alone = [TEAMS]
    assert desk.stop_question is None


def test_the_next_meeting_after_a_recorded_one_is_asked_about(desk):
    recorded(desk, TEAMS)
    desk.microphone = set()
    desk.passes(30)
    desk.recording = None
    desk.microphone = {TEAMS}
    desk.passes(30)
    assert desk.question == (2, TEAMS)


# The API


class FakeCalls:
    def __init__(self, call=None):
        self.call, self.over, self.started, self.stopped = call, None, False, False

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True

    def current(self):
        return self.call

    def to_record(self):
        return self.call

    def to_stop(self):
        return self.over

    def recording_started(self, call_id):
        self.recorded = call_id

    def keep_recording(self, call_id):
        kept, self.over = self.over, None
        return kept if kept and kept.id == call_id else None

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

        assert question() == {"kind": "record", "call_id": 4, "program": "Zoom", "calendar_meeting": None}
        assert client.post("/calls/4/answer", json={"answer": "not_now"}).status_code == 204
        assert question() is None
        assert client.post("/calls/4/answer", json={"answer": "not_now"}).status_code == 404
        assert client.get("/settings").json()["calls_left_alone"] == []
        for _ in range(2):
            found.call = zoom
            assert client.post("/calls/4/answer", json={"answer": "never"}).status_code == 204
        assert client.get("/settings").json()["calls_left_alone"] == ["Zoom"]
        assert client.post("/calls/4/answer", json={"answer": "yes"}).status_code == 422


def test_a_recording_started_from_the_question_says_which_call_it_is_of(tmp_path):
    found = FakeCalls()
    found.recorded = None
    with client_for(make_deps(tmp_path), calls=found) as client:
        assert client.post("/recording/start").status_code == 200
        assert client.post("/recording/stop").status_code == 200
        assert found.recorded is None
        assert client.post("/recording/start", json={"call_id": 4}).status_code == 200
        assert found.recorded == 4


def test_the_question_to_stop_is_answered_with_keep_recording(tmp_path):
    found = FakeCalls()
    found.over = Call(4, "Zoom", "2026-03-02T09:00:00+00:00")
    with client_for(make_deps(tmp_path), calls=found) as client:
        question = client.get("/events/state").json()["call_question"]
        assert question == {"kind": "stop", "call_id": 4, "program": "Zoom", "calendar_meeting": None}
        assert client.post("/calls/4/answer", json={"answer": "keep_recording"}).status_code == 204
        assert client.get("/events/state").json()["call_question"] is None
        assert client.post("/calls/4/answer", json={"answer": "keep_recording"}).status_code == 404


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

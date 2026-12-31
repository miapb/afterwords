"""Which program is on a call: one that has used the microphone for a while.

Only the name of a program is looked at, and whether it plays sound once it has let go of the microphone.
No microphone is opened, nothing is saved, and no name is written in the log.
"""
import logging
import sys
import threading
import time
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass
from typing import Protocol

from meetingnotes import store
from meetingnotes.config import PROGRAM_NAME_MAX

log = logging.getLogger(__name__)

LOOK_EVERY_S = 0.4
# After a failure, and after a second one in a row, as without a sound server.
RETRY_SOON_S = 3.0
RETRY_S = 30.0
# Seen in three looks, so that a program which only tries the microphone is left out. The question has to
# come within two seconds, so a voice search is asked about too.
CALL_AFTER_S = 0.75
# With shorter use of the microphone it can still be a voice search or a test. Then the question goes away
# once the microphone has been free for SHORT_FREE_S, and nobody is asked to stop recording after it.
SURE_AFTER_S = 10.0
SHORT_FREE_S = 2.0
# Who plays sound takes longer to find out, and a mute can last long.
PLAYING_EVERY_S = 2.0
# A call is over when its program has let go of the microphone and played nothing for this long. A page that
# lets go of it for a mute goes on playing the others.
SILENT_S = 15.0
# The same without a word about the sound, which can be music in another tab.
AWAY_S = 180.0
# A recorded call is also over when its program has let go of the microphone for this long, and the computer
# has been quiet for as long: some programs go on playing silence.
QUIET_S = 60.0

# What people call a program, by the name of its file.
_NAMES = {
    "ms-teams": "Microsoft Teams",
    "msteams": "Microsoft Teams",
    "teams": "Microsoft Teams",
    "teams-for-linux": "Microsoft Teams",
    "zoom": "Zoom",
    "chrome": "Google Chrome",
    "google-chrome": "Google Chrome",
    "chromium": "Chromium",
    "chromium-browser": "Chromium",
    "msedge": "Microsoft Edge",
    "microsoft-edge": "Microsoft Edge",
    "firefox": "Firefox",
    "firefox-bin": "Firefox",
    "firefox-esr": "Firefox",
    "brave": "Brave",
    "opera": "Opera",
    "vivaldi": "Vivaldi",
    "vivaldi-bin": "Vivaldi",
    "slack": "Slack",
    "discord": "Discord",
    "skype": "Skype",
    "skypeforlinux": "Skype",
    "webex": "Webex",
    "ciscocollabhost": "Webex",
    "whatsapp": "WhatsApp",
    "whatsapp.root": "WhatsApp",
    "signal": "Signal",
    "signal-desktop": "Signal",
    "telegram": "Telegram",
    "telegram-desktop": "Telegram",
}
# These use the microphone without anyone being on a call. By the name of the file, too.
_NEVER_A_CALL = frozenset(
    (
        # AfterWords itself; its recorder is left out by its process as well.
        "afterwords",
        # Sound settings
        "systemsettings", "sndvol", "rundll32", "pavucontrol", "pavucontrol-qt", "gnome-control-center",
        "gnome-shell", "plasmashell", "systemsettings5", "kcmshell5", "kcmshell6", "cinnamon",
        "cinnamon-settings",
        # Noise removers and mixers, which hold the microphone all the time
        "krisp", "nvidia broadcast", "nvidia broadcast ui", "nvbroadcast.container", "rtx voice",
        "easyeffects", "noisetorch", "voicemeeter", "voicemeeterpro", "voicemeeter8", "voicemeeter8x64",
        "steelseriessonar",
        # Dictation and voice control
        "searchhost", "textinputhost", "speechruntime", "voiceaccess", "narrator",
        # Recorders
        "obs", "obs64", "audacity", "soundrecorder", "voicerecorder", "gnome-sound-recorder",
    )
)  # fmt: skip


def program_name(file_name: str) -> str | None:
    """The name to show for a program's file, such as ms-teams.exe. None when it is never on a call."""
    plain = "".join(c for c in file_name if c.isprintable()).strip()
    if plain.casefold().endswith(".exe"):
        plain = plain[:-4].strip()
    if not plain or plain.casefold() in _NEVER_A_CALL:
        return None
    return _NAMES.get(plain.casefold(), plain[:PROGRAM_NAME_MAX])


@dataclass(frozen=True)
class Call:
    id: int
    program: str
    # When the program took the microphone, in UTC.
    since: str


@dataclass(frozen=True)
class Recording:
    """What AfterWords records now."""

    id: int
    # How long the computer's sound has been quiet. None when that says nothing about a call.
    quiet_s: float | None = None


@dataclass
class _Use:
    """One program that uses the microphone, or has let go of it a moment ago."""

    # Since when it has used the microphone without a break.
    from_s: float
    since: str
    call_id: int | None = None
    # A call without doubt: a long use, or the person started recording when asked about it.
    sure: bool = False
    free_from_s: float | None = None
    silent_from_s: float | None = None
    # The person was asked about this call and answered, or recorded some of it.
    answered: bool = False
    # The recording that the call is in: its program used the microphone meanwhile.
    recording_id: int | None = None
    # Nobody is on the call any more, so whether to stop can be asked.
    left: bool = False
    # The person wants to go on recording after this call.
    kept: bool = False

    def in_doubt(self, now: float) -> bool:
        """Whether it looks like a short use that has ended."""
        return not self.sure and self.free_for(now) >= SHORT_FREE_S

    def over(self, now: float) -> bool:
        return self.free_for(now) >= AWAY_S or self.silent_for(now) >= SILENT_S

    def free_for(self, now: float) -> float:
        return 0.0 if self.free_from_s is None else now - self.free_from_s

    def silent_for(self, now: float) -> float:
        return 0.0 if self.silent_from_s is None else now - self.silent_from_s


class CallTracker:
    """Makes calls out of one look after another. `now` is a clock that never goes back."""

    def __init__(self) -> None:
        self._uses: dict[str, _Use] = {}
        # The calls in this recording that are over, by their program.
        self._over: dict[str, _Use] = {}
        self._last_id = 0
        # The call that the person was asked about at the last look.
        self._asked_id: int | None = None
        # The call whose question was answered with a recording, until the next look.
        self._said_yes_id: int | None = None
        self._now = 0.0

    def clear(self) -> None:
        self._uses.clear()
        self._over.clear()

    def forget(self, programs: Iterable[str]) -> None:
        left = {p.casefold() for p in programs}
        for uses in (self._uses, self._over):
            for program in [p for p in uses if p.casefold() in left]:
                del uses[program]

    def asks_who_plays(self, on_microphone: Collection[str]) -> bool:
        """Whether the next update needs to know who plays sound: a call has let go of the microphone."""
        waiting = [(p, use) for p, use in self._uses.items() if use.call_id is not None]
        waiting += [(p, use) for p, use in self._over.items() if not use.left]
        return any(program not in on_microphone for program, _ in waiting)

    def update(
        self,
        now: float,
        on_microphone: Collection[str],
        playing: Collection[str],
        recording: Recording | None = None,
    ) -> None:
        self._now = now
        recording_id = None if recording is None else recording.id
        for program, use in list(self._uses.items()):
            if use.recording_id != recording_id:
                if use.left:
                    # Over, though its program still plays silence: the next use is another call.
                    del self._uses[program]
                use.recording_id, use.kept = None, False
        for program in [p for p, use in self._over.items() if use.recording_id != recording_id]:
            del self._over[program]
        for use in self._uses.values():
            if recording is None or use.call_id is None:
                continue
            # Muted or not: whoever says yes to the question is on a call. A recording that was started
            # otherwise can be of a room, also when a call has just ended.
            if use.call_id == self._said_yes_id or (use.call_id == self._asked_id and not use.sure):
                use.sure, use.recording_id = True, recording_id
        self._said_yes_id = None
        for program in on_microphone:
            use = self._uses.setdefault(program, _Use(now, store.now_iso()))
            if use.free_from_s is not None:
                use.from_s = now
            use.free_from_s = use.silent_from_s = None
            # After a mute it is the same call, also one that the person records on after.
            use.left = False
            if use.call_id is None and now - use.from_s >= CALL_AFTER_S:
                self._last_id += 1
                use.call_id = self._last_id
            use.sure = use.sure or now - use.from_s >= SURE_AFTER_S
            if use.sure:
                # The question is about this call from now on.
                self._over.pop(program, None)
                if recording is not None:
                    use.recording_id = recording_id
        quiet_s = (recording.quiet_s if recording is not None else None) or 0.0
        for program, use in [*self._uses.items(), *self._over.items()]:
            if program in on_microphone:
                continue
            if use.free_from_s is None:
                use.free_from_s = now
            if program in playing:
                use.silent_from_s = None
            elif use.silent_from_s is None:
                use.silent_from_s = now
            if use.recording_id is not None and (
                use.silent_for(now) >= SILENT_S or min(use.free_for(now), quiet_s) >= QUIET_S
            ):
                use.left = True
        for program, use in list(self._uses.items()):
            if program not in on_microphone and (use.call_id is None or use.over(now)):
                del self._uses[program]
                if use.recording_id is not None:
                    self._over[program] = use
            elif recording is not None and use.sure:
                # One in doubt can be the next meeting, joined just before the recording stops.
                use.answered = True
        asked = self.unanswered() if recording is None else None
        self._asked_id = None if asked is None else asked.id

    def current(self) -> Call | None:
        """The call that has lasted longest."""
        return min(self._calls(), key=lambda call: call.id, default=None)

    def unanswered(self) -> Call | None:
        """The latest call that nobody was asked about yet."""
        calls = [
            c
            for c in self._calls()
            if not self._uses[c.program].answered and not self._uses[c.program].in_doubt(self._now)
        ]
        return max(calls, key=lambda call: call.id, default=None)

    def recorded_and_over(self, recording_id: int) -> Call | None:
        """The latest call in this recording, once nobody is on any of them. Not one after which the person
        records on."""
        # Its program has the microphone again. If that is no new call, the question comes back.
        if any(p in self._uses and self._uses[p].free_from_s is None for p in self._over):
            return None
        uses = [*self._uses.items(), *self._over.items()]
        calls = [(p, use) for p, use in uses if use.recording_id == recording_id]
        if not all(use.left for _, use in calls):
            return None
        asked = [Call(use.call_id, p, use.since) for p, use in calls if use.call_id and not use.kept]
        return max(asked, key=lambda call: call.id, default=None)

    def answer(self, call_id: int) -> Call | None:
        """Takes the call as answered. None when it is over."""
        for call in self._calls():
            if call.id == call_id:
                self._uses[call.program].answered = True
                return call
        return None

    def said_yes(self, call_id: int) -> None:
        """The recording that runs now was started from the question about this call."""
        self._said_yes_id = call_id

    def keep(self, call_id: int) -> Call | None:
        """The person records on after this call, and after the others that are over. None when it is in no
        recording."""
        uses = [*self._uses.items(), *self._over.items()]
        for program, use in uses:
            if use.call_id == call_id and use.recording_id is not None:
                for _, other in uses:
                    other.kept = other.kept or other.left
                use.kept = True
                return Call(call_id, program, use.since)
        return None

    def _calls(self) -> list[Call]:
        return [
            Call(use.call_id, program, use.since)
            for program, use in self._uses.items()
            if use.call_id is not None
        ]


class Look(Protocol):
    """Asks the computer. Used from one thread, the one that opened it."""

    def on_microphone(self) -> set[str]:
        """The programs that use a microphone now, without AfterWords."""

    def playing(self) -> set[str]:
        """The programs that play sound now."""

    def close(self) -> None: ...


def open_look() -> Look:
    if sys.platform == "win32":
        from meetingnotes.calls_windows import WindowsLook

        return WindowsLook()
    if sys.platform == "linux":
        from meetingnotes.calls_linux import LinuxLook

        return LinuxLook()
    raise OSError("calls are noticed on Windows and Linux only")


class CallWatcher:
    """Looks several times a second in a thread of its own, and not at all while it is turned off."""

    def __init__(
        self,
        enabled: Callable[[], bool],
        left_alone: Callable[[], Collection[str]],
        recording: Callable[[], Recording | None] = lambda: None,
        *,
        open_look: Callable[[], Look] = open_look,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._enabled, self._left_alone = enabled, left_alone
        self._recording = recording
        self._open_look, self._clock = open_look, clock
        self._tracker = CallTracker()
        self._lock = threading.Lock()
        self._look: Look | None = None
        self._playing: set[str] = set()
        self._playing_until = 0.0
        self._failures = 0
        self._retry_at = 0.0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="calls", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)

    def current(self) -> Call | None:
        """The call that goes on now."""
        return self._ask(CallTracker.current)

    def to_record(self) -> Call | None:
        """The call to ask about: whether to record it."""
        return None if self._recording() is not None else self._ask(CallTracker.unanswered)

    def to_stop(self) -> Call | None:
        """The recorded call to ask about: whether to stop recording, now that it is over."""
        recording = self._recording()
        if recording is None:
            return None
        return self._ask(lambda tracker: tracker.recorded_and_over(recording.id))

    def answer(self, call_id: int) -> Call | None:
        """Never asks about this call again. None when it is over."""
        with self._lock:
            return self._tracker.answer(call_id)

    def recording_started(self, call_id: int) -> None:
        """The recording that runs now was started from the question about this call, so it is in it."""
        with self._lock:
            self._tracker.said_yes(call_id)

    def keep_recording(self, call_id: int) -> Call | None:
        """Never asks again whether to stop after this call. None when it is in no recording."""
        with self._lock:
            return self._tracker.keep(call_id)

    def _ask(self, question: Callable[[CallTracker], Call | None]) -> Call | None:
        if not self._enabled():
            return None
        with self._lock:
            # A program can be put on the list between two looks.
            self._tracker.forget(self._left_alone())
            return question(self._tracker)

    def step(self) -> None:
        """One look. Never raises: without an answer the app works as if nobody were on a call."""
        if not self._enabled():
            self._close()
            self._failures, self._retry_at = 0, 0.0
            with self._lock:
                self._tracker.clear()
            return
        if self._look is None and self._clock() < self._retry_at:
            return
        try:
            if self._look is None:
                self._look = self._open_look()
            left = {p.casefold() for p in self._left_alone()}
            on_microphone = {p for p in self._look.on_microphone() if p.casefold() not in left}
            with self._lock:
                asks = self._tracker.asks_who_plays(on_microphone)
            if not asks:
                self._playing, self._playing_until = set(), 0.0
            elif self._clock() >= self._playing_until:
                self._playing = self._look.playing()
                self._playing_until = self._clock() + PLAYING_EVERY_S
        except Exception as exc:
            self._failed(exc)
            return
        self._failures = 0
        with self._lock:
            self._tracker.update(self._clock(), on_microphone, self._playing, self._recording())

    def _failed(self, exc: Exception) -> None:
        self._close()
        self._failures += 1
        # The sound server can start again in the middle of a call, so the first failure changes nothing.
        if self._failures < 2:
            self._retry_at = self._clock() + RETRY_SOON_S
            return
        if self._failures == 2:
            log.info("calls cannot be noticed now: %s", type(exc).__name__)
        self._retry_at = self._clock() + RETRY_S
        with self._lock:
            self._tracker.clear()

    def _close(self) -> None:
        look, self._look = self._look, None
        if look is not None:
            try:
                look.close()
            except Exception as exc:
                log.debug("looking for calls did not close: %s", type(exc).__name__)

    def _loop(self) -> None:
        try:
            while True:
                self.step()
                if self._stop.wait(LOOK_EVERY_S):
                    return
        finally:
            self._close()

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

LOOK_EVERY_S = 3.0
# After a second failure in a row, as without a sound server.
RETRY_S = 30.0
# Shorter use of the microphone is a voice search or a test of it.
CALL_AFTER_S = 10.0
# A call is over when its program has let go of the microphone and played nothing for this long. A page that
# lets go of it for a mute goes on playing the others.
SILENT_S = 15.0
# The same without a word about the sound, which can be music in another tab.
AWAY_S = 180.0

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


@dataclass
class _Use:
    """One program that uses the microphone, or has let go of it a moment ago."""

    from_s: float
    since: str
    call_id: int | None = None
    free_from_s: float | None = None
    silent_from_s: float | None = None
    # The person was asked about this call and answered, or recorded some of it.
    answered: bool = False

    def over(self, now: float) -> bool:
        return (self.free_from_s is not None and now - self.free_from_s >= AWAY_S) or (
            self.silent_from_s is not None and now - self.silent_from_s >= SILENT_S
        )


class CallTracker:
    """Makes calls out of one look after another. `now` is a clock that never goes back."""

    def __init__(self) -> None:
        self._uses: dict[str, _Use] = {}
        self._last_id = 0

    def clear(self) -> None:
        self._uses.clear()

    def forget(self, programs: Iterable[str]) -> None:
        left = {p.casefold() for p in programs}
        for program in [p for p in self._uses if p.casefold() in left]:
            del self._uses[program]

    def asks_who_plays(self, on_microphone: Collection[str]) -> bool:
        """Whether the next update needs to know who plays sound: a call has let go of the microphone."""
        return any(use.call_id is not None and p not in on_microphone for p, use in self._uses.items())

    def update(
        self, now: float, on_microphone: Collection[str], playing: Collection[str], recording: bool = False
    ) -> None:
        for program in on_microphone:
            use = self._uses.setdefault(program, _Use(now, store.now_iso()))
            use.free_from_s = use.silent_from_s = None
            if use.call_id is None and now - use.from_s >= CALL_AFTER_S:
                self._last_id += 1
                use.call_id = self._last_id
        for program, use in list(self._uses.items()):
            if program in on_microphone:
                continue
            if use.free_from_s is None:
                use.free_from_s = now
            if program in playing:
                use.silent_from_s = None
            elif use.silent_from_s is None:
                use.silent_from_s = now
            if use.call_id is None or use.over(now):
                del self._uses[program]
        if recording:
            for use in self._uses.values():
                use.answered = use.answered or use.call_id is not None

    def current(self) -> Call | None:
        """The call that has lasted longest."""
        return min(self._calls(), key=lambda call: call.id, default=None)

    def unanswered(self) -> Call | None:
        """The latest call that nobody was asked about yet."""
        calls = [c for c in self._calls() if not self._uses[c.program].answered]
        return max(calls, key=lambda call: call.id, default=None)

    def answer(self, call_id: int) -> Call | None:
        """Takes the call as answered. None when it is over."""
        for call in self._calls():
            if call.id == call_id:
                self._uses[call.program].answered = True
                return call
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
    """Looks every few seconds in a thread of its own, and not at all while it is turned off."""

    def __init__(
        self,
        enabled: Callable[[], bool],
        left_alone: Callable[[], Collection[str]],
        recording: Callable[[], bool] = lambda: False,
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
        return None if self._recording() else self._ask(CallTracker.unanswered)

    def answer(self, call_id: int) -> Call | None:
        """Never asks about this call again. None when it is over."""
        with self._lock:
            return self._tracker.answer(call_id)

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
            playing = self._look.playing() if asks else set()
        except Exception as exc:
            self._failed(exc)
            return
        self._failures = 0
        with self._lock:
            self._tracker.update(self._clock(), on_microphone, playing, self._recording())

    def _failed(self, exc: Exception) -> None:
        self._close()
        self._failures += 1
        # The sound server can start again in the middle of a call, so the first failure changes nothing.
        if self._failures < 2:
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

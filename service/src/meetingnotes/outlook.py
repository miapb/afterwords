"""The calendar of classic Outlook on this PC, read while Outlook is open.

AfterWords never starts Outlook and changes nothing in it. Outlook can ask the person before another program
gets names of people. That question must not come back every quarter of an hour, so names are asked for only
when Outlook should give them unasked, and no more once it did ask or said no.
"""

import hashlib
import logging
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from typing import Any, Protocol

from meetingnotes.core import ics
from meetingnotes.core.ics import CalendarMeeting

log = logging.getLogger(__name__)

# Outlook can be waiting for the person, in a window of its own.
ANSWER_S = 40.0
# Outlook gives names at once. When it takes longer, it was asking the person.
ASKED_S = 3.0
LOOK_EVERY_S = 0.25
# A calendar can hold a meeting that repeats without an end.
LOOK_AT_MAX = 5000

_CALENDAR = 9
_APPOINTMENT = 26
_NOT_A_MEETING = 0
_CANCELLED = (5, 7)
_DECLINED = 4
_A_THING = 3
# Somebody in the same company, and somebody outside it. The other kinds are groups and rooms.
_PERSON = (0, 6)
_FIRST_DAY = datetime(1899, 12, 30, tzinfo=UTC)


class NotOpenError(Exception):
    pass


class NoAnswerError(Exception):
    """Outlook is busy, waits for the person, or closed while it was read."""


class FailedError(Exception):
    """Outlook could not give this one thing. The rest can still be read."""


class RefusedError(FailedError):
    """The person or a rule of the PC does not let Outlook give it."""


class Com(Protocol):
    """Raises FailedError, or OSError when Outlook cannot be reached."""

    def get(self, name: str, *args: int | str) -> Any: ...
    def put(self, name: str, value: int | str | bool) -> None: ...


class System(Protocol):
    """What Windows is asked for; see outlook_com."""

    def installed(self) -> bool: ...
    def running(self) -> Com | None: ...
    def gives_names_unasked(self) -> bool: ...
    def short_date(self, day: date) -> str: ...


@dataclass(frozen=True)
class Found:
    meetings: list[CalendarMeeting]
    # Outlook asked the person or said no: asking for names again would bring the question back.
    refused: bool = False


class Outlook:
    def __init__(self, system: System, clock: Callable[[], float] = time.monotonic) -> None:
        self._system, self._clock = system, clock
        self._starting = threading.Lock()
        self._reader: threading.Thread | None = None
        # Set by the reader itself: the person can answer Outlook when nobody waits for the reader any more.
        self._names_refused = False

    def installed(self) -> bool:
        return self._system.installed()

    def forget(self) -> None:
        """Names may be asked for again: the person disconnected Outlook."""
        self._names_refused = False

    def read(self, start: datetime, end: datetime, *, names: bool, stop: Callable[[], bool]) -> Found:
        """What is on between the two. Raises NotOpenError, NoAnswerError or ics.StoppedError."""
        result: list[Found | type[Exception]] = []

        def read() -> None:
            # What went wrong stays here: it holds on to Outlook's objects, which this thread has to release.
            try:
                result.append(self._read(start, end, names))
            except NotOpenError:
                result.append(NotOpenError)
            except Exception as exc:
                # The class name only: a message could hold what is in the calendar.
                log.info("Outlook not read: %s", type(exc).__name__)
                result.append(NoAnswerError)

        # Outlook can keep a call waiting for as long as it likes, and nothing here may wait with it.
        until, mine = time.monotonic() + ANSWER_S, None
        while not result:
            if stop():
                raise ics.StoppedError
            if time.monotonic() > until:
                raise NoAnswerError
            with self._starting:
                # One at a time: while Outlook asks the person, a second one would wait as well.
                if mine is None and (self._reader is None or not self._reader.is_alive()):
                    mine = self._reader = threading.Thread(target=read, name="outlook", daemon=True)
                    mine.start()
                reader = self._reader
            reader.join(LOOK_EVERY_S)
        if isinstance(result[0], type):
            raise result[0]
        return result[0]

    def _read(self, start: datetime, end: datetime, names: bool) -> Found:
        app = self._system.running()
        if app is None:
            raise NotOpenError
        space = app.get("GetNamespace", "MAPI")
        items = space.get("GetDefaultFolder", _CALENDAR).get("Items")
        # Outlook gives each time of a meeting that repeats only in this order.
        items.get("Sort", "[Start]")
        items.put("IncludeRecurrences", True)
        # Whole days with room to spare; the exact times are looked at below.
        since = self._system.short_date((start - timedelta(days=2)).date())
        until = self._system.short_date((end + timedelta(days=2)).date())
        near = items.get("Restrict", f"[Start] < '{until}' AND [End] > '{since}'")
        me = ""
        asks = names and not self._names_refused and self._system.gives_names_unasked()
        if asks:
            try:
                me = self._ask(self._ask(space, "CurrentUser"), "Name").casefold()
            except FailedError:
                asks = False
        meetings: dict[str, CalendarMeeting] = {}
        # One at a time: Outlook can have only so many open.
        item = near.get("GetFirst")
        for _ in range(LOOK_AT_MAX):
            if item is None or len(meetings) >= ics.MEETINGS_MAX:
                break
            meeting = self._meeting(item)
            if meeting is not None and meeting.start < end and meeting.end > start:
                if asks:
                    try:
                        meeting = replace(meeting, invited=self._invited(item, me))
                    except RefusedError:
                        asks = False
                    except FailedError:
                        pass  # somebody whom Outlook does not know any more
                meetings[meeting.id] = meeting
            item = near.get("GetNext")
        found = ics.first(meetings.values())
        refused = names and self._names_refused
        if refused:
            found = [replace(m, invited=()) for m in found]
        return Found(found, refused)

    def _meeting(self, item: Com) -> CalendarMeeting | None:
        try:
            if item.get("Class") != _APPOINTMENT or item.get("AllDayEvent"):
                return None
            if item.get("MeetingStatus") in _CANCELLED or item.get("ResponseStatus") == _DECLINED:
                return None
            start, end = _moment(item.get("StartUTC")), _moment(item.get("EndUTC"))
            title, uid = item.get("Subject"), item.get("GlobalAppointmentID")
        except FailedError:
            return None  # one that Outlook cannot open itself
        if not timedelta(0) <= end - start < ics.LONGEST:
            return None
        return CalendarMeeting(
            id=hashlib.sha256(f"{uid}\n{start.isoformat()}".encode()).hexdigest()[:24],
            title=ics.tidy(title, ics.TITLE_MAX),
            start=start,
            end=end,
        )

    def _invited(self, item: Com, me: str) -> tuple[str, ...]:
        if item.get("MeetingStatus") == _NOT_A_MEETING:
            return ()

        found, gone = [], {me}
        recipients = self._ask(item, "Recipients")
        for place in range(1, min(self._ask(recipients, "Count"), ics.INVITED_MAX) + 1):
            person = self._ask(recipients, "Item", place)
            name = self._ask(person, "Name")
            if self._ask(person, "MeetingResponseStatus") == _DECLINED:
                gone.add(name.casefold())
            elif self._ask(person, "Type") != _A_THING and self._ask(person, "DisplayType") in _PERSON:
                found.append(name)
        # Who made the meeting is not always among them.
        found.append(self._ask(item, "Organizer"))
        return ics.names(ics.name_of(name, name) for name in found if name.casefold() not in gone)

    def _ask(self, thing: Com, name: str, *args: int) -> Any:
        """For what Outlook may ask the person about first."""
        begun = self._clock()
        try:
            answer = thing.get(name, *args)
        except (FailedError, OSError) as exc:
            self._names_refused |= isinstance(exc, RefusedError) or self._clock() - begun > ASKED_S
            if not self._names_refused:
                raise
        else:
            self._names_refused |= self._clock() - begun > ASKED_S
            if not self._names_refused:
                return answer
        log.info("Outlook does not give names unasked")
        raise RefusedError


def _moment(days: float) -> datetime:
    return _FIRST_DAY + timedelta(seconds=round(days * 86400))


def on_this_pc() -> Outlook | None:
    if sys.platform != "win32":
        return None
    from meetingnotes import outlook_com

    return Outlook(outlook_com)

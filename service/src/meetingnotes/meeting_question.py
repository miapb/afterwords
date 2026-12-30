"""Asks to record when a meeting in the calendar starts and nobody is on a call, as in a room."""
from collections.abc import Callable
from datetime import timedelta

from meetingnotes.calendar_link import CalendarLink
from meetingnotes.core.ics import CalendarMeeting

# Whoever has not answered by then is in the meeting, or not at the PC.
ASK_FOR = timedelta(minutes=5)


class MeetingQuestion:
    def __init__(self, calendar: CalendarLink, enabled: Callable[[], bool]) -> None:
        self._calendar, self._enabled = calendar, enabled
        # By the ids of meetings: those the person said no to here, and those there is nothing to ask about
        # any more, as some of it was recorded or they said no to its call.
        self._refused: set[str] = set()
        self._done: set[str] = set()

    def to_record(self) -> CalendarMeeting | None:
        """The meeting to ask about. The caller looks that nothing records and nobody is on a call."""
        if not self._enabled():
            return None
        meeting = self._calendar.begun(ASK_FOR)
        if meeting is None or meeting.id in self._refused | self._done:
            return None
        return meeting

    def recording_started(self, meeting_id: str | None) -> None:
        """For the meeting it was started from, or else the one that is on or starts in a moment. One that ran
        since long before says nothing about the meeting that begins during it."""
        if meeting_id is None:
            meeting = self._calendar.current()
            meeting_id = meeting.id if meeting is not None else None
        if meeting_id is not None:
            self._done.add(meeting_id)

    def refuse(self, meeting_id: str) -> None:
        self._refused.add(meeting_id)

    def call_refused(self) -> None:
        """The person does not want to record a call, so the meeting is not asked about once that is over.
        Another call in it is: this one can have been a voice search."""
        meeting = self._calendar.begun()
        if meeting is not None:
            self._done.add(meeting.id)

    def refused_current(self) -> bool:
        """Whether the person said no to the whole meeting that is on. While another one is on too, a call can
        be that one, so it is asked about."""
        meeting = self._calendar.current()
        return meeting is not None and meeting.id in self._refused

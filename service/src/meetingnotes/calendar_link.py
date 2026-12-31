"""The person's calendar, read while the app is open: through its private link, or from classic
Outlook on this PC.

Whoever has the link can read the calendar, so it is a secret: it is kept in the credential store, and never
logged, returned or put in an error. What the calendar says is kept in memory only, and no title or name is
logged.
Nothing that records waits for the calendar: questions are answered from what was read last.
"""
import io
import logging
import re
import ssl
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import unquote

import httpx

from meetingnotes import secrets
from meetingnotes.core import ics
from meetingnotes.core.ics import CalendarMeeting
from meetingnotes.outlook import NoAnswerError, NotOpenError, Outlook

log = logging.getLogger(__name__)

LINK_NAME = "calendar_link"
# The Windows Credential Manager takes no more than this.
MAX_LINK_CHARS = 1200
# Kept in place of a link, so that all that goes for a link goes for Outlook too.
OUTLOOK = "outlook:"
# Outlook asks the person before it gives names, so AfterWords does not ask it for them again.
OUTLOOK_WITHOUT_NAMES = "outlook:titles"
_OUTLOOKS = (OUTLOOK, OUTLOOK_WITHOUT_NAMES)
MAX_BYTES = 30 * 2**20
MAX_REDIRECTS = 5
TIMEOUT = httpx.Timeout(20.0)
# For the whole calendar, on top of TIMEOUT for each read.
DEADLINE_S = 40.0
# After this the app has told the person that it did not work (CALENDAR_TIMEOUT_MS), so nothing is saved.
CONNECT_S = 90.0
READ_EVERY = timedelta(minutes=15)
# After a failure, such as a PC that has just woken up and has no network yet.
RETRY_AFTER = timedelta(minutes=2)
# How often to see if it is time: a clock that goes on while the PC sleeps says so, a wait does not.
LOOK_EVERY_S = 15.0
STOP_WAIT_S = 2.0
AHEAD = timedelta(days=7)
# Read a little further, for when the calendar cannot be read for a while.
READ_AHEAD = AHEAD + timedelta(days=2)
# People join a call some minutes before the meeting.
EARLY = timedelta(minutes=5)

NOT_A_LINK = "That is not a calendar link. It starts with https:// or webcal://."
NOT_SECURE = "AfterWords reads a calendar only over a secure connection. Use a link that starts with https://."
NOT_FOUND = (
    "The calendar could not be opened with this link. It may be turned off or changed. Copy the link from"
    " your calendar again and connect it here."
)
NOT_A_CALENDAR = (
    "There is a web page behind this link, not a calendar. Follow the steps under"
    " “Where do I find the link?” and copy that link."
)
TOO_LARGE = "This calendar is too large to read."
NO_ANSWER = "The calendar did not answer. Check that this PC is on the internet."
NO_SECURE_CONNECTION = (
    "There is no secure connection to the calendar. A company network or a proxy may be blocking it."
)
NO_OUTLOOK = "Classic Outlook is not on this PC. Connect the calendar with a link."
OUTLOOK_CLOSED = (
    "Outlook is not open. AfterWords reads the calendar only while classic Outlook is open, and does not open"
    " it by itself. If you have just opened it, wait a moment and try again."
)
OUTLOOK_SILENT = "Outlook did not answer. See if it is asking you something, then try again."
LINK_GONE = "The connection to your calendar is not on this PC any more. Connect the calendar again."
STILL_STORED = "The calendar is disconnected, but its entry could not be removed from " + secrets.STORE + "."
STORE_PROBLEM = "The connection to your calendar could not be {} " + secrets.STORE + ". Try again."

_GOOGLE_OWNER = re.compile(r"/calendar/ical/([^/]+)/")


class CalendarError(Exception):
    """The text is ours and safe to show: it has no link and nothing the calendar sent."""


class CalendarStoreError(CalendarError):
    """The credential store could not be used."""


class _Stopped(Exception):
    pass


_quiet = threading.local()


class _HideCalendarRequests(logging.Filter):
    """httpx logs the full address of each request."""

    def filter(self, record: logging.LogRecord) -> bool:
        return not getattr(_quiet, "on", False)


for _name in ("httpx", "httpcore.connection", "httpcore.http11", "httpcore.http2", "httpcore.proxy"):
    logging.getLogger(_name).addFilter(_HideCalendarRequests())


@dataclass(frozen=True)
class CalendarStatus:
    connected: bool
    # Where the calendar is, such as calendar.google.com. None while that is not known.
    host: str | None
    # It is read from Outlook on this PC.
    outlook: bool
    # Outlook would ask the person before it gives the names of who is invited.
    names_left_out: bool
    # Why it could not be read the last time, in words for the person.
    problem: str | None
    # When it was last read, in UTC.
    read_at: datetime | None


@dataclass(frozen=True)
class _Reading:
    # What to read the next time: Outlook can turn out not to give names.
    link: str
    meetings: list[CalendarMeeting]


def check_link(value: str) -> str:
    link = value.strip()
    scheme, found, rest = link.partition("://")
    if (
        not found
        or len(link) > MAX_LINK_CHARS
        or any(c.isspace() or not c.isprintable() or c == "\\" for c in link)
    ):
        raise CalendarError(NOT_A_LINK)
    scheme = scheme.lower()
    if scheme == "http":
        raise CalendarError(NOT_SECURE)
    if scheme not in ("https", "webcal", "webcals"):
        raise CalendarError(NOT_A_LINK)
    link = f"https://{rest}"
    try:
        host = httpx.URL(link).host
    except (httpx.InvalidURL, ValueError):
        host = ""
    if not host:
        raise CalendarError(NOT_A_LINK)
    return link


def _owner(link: str) -> str:
    """Whose calendar it is, as far as the link says: Google's has the address in it."""
    found = _GOOGLE_OWNER.search(httpx.URL(link).path)
    owner = unquote(found[1]) if found else ""
    return owner if "@" in owner else ""


# Those that httpx unpacks. It passes over any other name, which some calendars send.
_PACKINGS = ("gzip", "deflate", "br", "zstd")


def _client(transport: httpx.BaseTransport | None) -> httpx.Client:
    # As for the model files: made to work on company networks, with TLS verification on.
    return httpx.Client(
        transport=transport,
        timeout=TIMEOUT,
        follow_redirects=False,
        trust_env=True,
        headers={"Accept": "text/calendar", "Accept-Encoding": "gzip"},
    )


class CalendarLink:
    """`connected` and `remember` read and save whether there is a calendar, so that the credential store is
    left alone at each start of an app without one."""

    def __init__(
        self,
        connected: Callable[[], bool],
        remember: Callable[[bool], None],
        *,
        transport: httpx.BaseTransport | None = None,
        outlook: Outlook | None = None,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._connected, self._remember = connected, remember
        self._transport, self._outlook, self._now = transport, outlook, now
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        # One change of the link at a time, and one reading.
        self._changing, self._reading = threading.Lock(), threading.Lock()
        # Guards everything below; never held while waiting for something.
        self._lock = threading.Lock()
        # Another link, or none: what was being read then no longer counts.
        self._version = 0
        self._link: str | None = None
        self._meetings: list[CalendarMeeting] = []
        self._read_at: datetime | None = None
        self._tried_at: datetime | None = None
        self._problem: str | None = None
        # The credential store may ask the person to unlock it, so it is not asked again and again.
        self._store_refused = False

    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="calendar", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(STOP_WAIT_S)

    def status(self) -> CalendarStatus:
        connected = self._connected()
        with self._lock:
            if not connected:
                return CalendarStatus(False, None, False, False, None, None)
            outlook = self._link in _OUTLOOKS
            host = httpx.URL(self._link).host if self._link and not outlook else None
            nameless = self._link == OUTLOOK_WITHOUT_NAMES
            return CalendarStatus(True, host, outlook, nameless, self._problem, self._read_at)

    def outlook_here(self) -> bool:
        """Whether this PC has a classic Outlook to connect."""
        return self._outlook is not None and self._outlook.installed()

    def upcoming(self) -> list[CalendarMeeting]:
        """What is on now and in the next days."""
        now = self._now()
        return [m for m in self._known() if m.end > now and m.start < now + AHEAD]

    def current(self) -> CalendarMeeting | None:
        """The meeting that a call which starts now belongs to. None when there could be two, or when the
        calendar has no title for it."""
        now = self._now()
        on = [m for m in self._known() if m.start - EARLY <= now < m.end]
        if any(m.start > now for m in on):
            # Whoever joins the next meeting a little early is done with the one before it.
            on = [m for m in on if m.start > now or m.end - now > EARLY or now - m.start < EARLY]
        return on[0] if len(on) == 1 and on[0].title else None

    def begun(self, within: timedelta | None = None) -> CalendarMeeting | None:
        """The meeting that is on, once it has started; with `within`, only for so long after its start."""
        meeting, now = self.current(), self._now()
        if meeting is None or meeting.start > now:
            return None
        return meeting if within is None or now - meeting.start < within else None

    def title(self, meeting_id: str) -> str | None:
        return next((m.title for m in self._known() if m.id == meeting_id and m.title), None)

    def invited(self, meeting_id: str) -> tuple[str, ...]:
        return next((m.invited for m in self._known() if m.id == meeting_id), ())

    def _known(self) -> list[CalendarMeeting]:
        if not self._connected():
            return []
        with self._lock:
            return self._meetings

    def connect(self, value: str) -> None:
        """Reads the calendar before anything is saved. Raises CalendarError."""
        self._connect(check_link(value))

    def connect_outlook(self) -> None:
        """As `connect`, for the Outlook on this PC."""
        if not self.outlook_here():
            raise CalendarError(NO_OUTLOOK)
        self._connect(OUTLOOK)

    def _connect(self, link: str) -> None:
        begun = time.monotonic()
        try:
            found = self._fetch(link)
        except _Stopped:
            raise CalendarError(NO_ANSWER) from None
        if time.monotonic() - begun > CONNECT_S:
            raise CalendarError(NO_ANSWER)
        with self._changing:
            try:
                secrets.set_secret(LINK_NAME, found.link)
            except Exception as exc:
                raise _store_error("saved in", exc) from None
            try:
                self._remember(True)
            except BaseException:
                self._set(None)
                _forget_link()
                raise
            self._set(found)
        log.info("calendar connected")

    def disconnect(self) -> None:
        with self._changing:
            # First, so that it is also possible without a credential store, as after a move to another PC.
            self._remember(False)
            self._set(None)
            if self._outlook is not None:
                self._outlook.forget()
            log.info("calendar disconnected")
            if not _forget_link():
                raise CalendarStoreError(STILL_STORED)

    def _set(self, found: _Reading | None) -> None:
        with self._lock:
            self._version += 1
            self._link, self._meetings = (found.link, found.meetings) if found else (None, [])
            self._read_at = self._tried_at = self._now() if found else None
            self._problem, self._store_refused = None, False

    def read(self) -> None:
        """Reads the calendar now. What was read before stays when that fails."""
        with self._reading:
            with self._lock:
                version, link = self._version, self._link
            if not self._connected():
                return
            found, problem, refused = None, None, False
            try:
                link = link or _saved_link()
                found = self._fetch(link)
            except CalendarStoreError as exc:
                problem, refused = str(exc), True
            except CalendarError as exc:
                problem = str(exc)
            except _Stopped:
                return
            with self._lock:
                if version != self._version:
                    return
                self._tried_at = self._now()
                self._problem, self._store_refused, self._link = problem, refused, link
                if found is not None:
                    self._link, self._meetings, self._read_at = found.link, found.meetings, self._tried_at
        if found is not None and found.link != link:
            self._keep(found.link, version)

    def _keep(self, link: str, version: int) -> None:
        with self._changing:
            if version != self._version:
                return
            try:
                secrets.set_secret(LINK_NAME, link)
            except Exception as exc:
                # It is known until the app closes.
                log.warning("calendar not saved again: %s", type(exc).__name__)

    def _loop(self) -> None:
        while True:
            try:
                if self._due():
                    self.read()
            except Exception as exc:
                log.warning("calendar not read: %s", type(exc).__name__)
                with self._lock:
                    self._tried_at, self._problem = self._now(), NO_ANSWER
            if self._stop.wait(LOOK_EVERY_S):
                return

    def _due(self) -> bool:
        if not self._connected():
            return False
        with self._lock:
            if self._tried_at is None:
                return True
            if self._store_refused:
                return False
            passed = self._now() - self._tried_at
            # Below zero when the PC's clock was put back.
            return passed < timedelta(0) or passed >= (RETRY_AFTER if self._problem else READ_EVERY)

    def _fetch(self, link: str) -> _Reading:
        now = self._now()
        if link in _OUTLOOKS:
            return self._from_outlook(link, now - EARLY, now + READ_AHEAD)
        _quiet.on = True
        try:
            with _client(self._transport) as client:
                body = self._download(client, link)
        except httpx.InvalidURL:
            raise CalendarError(NOT_FOUND) from None
        except httpx.HTTPError as exc:
            log.info("calendar not read: %s", type(exc).__name__)
            raise CalendarError(_connection_problem(exc)) from None
        finally:
            _quiet.on = False
        try:
            lines = io.TextIOWrapper(body, encoding="utf-8", errors="replace", newline=None)
            found = ics.meetings(
                lines, now - EARLY, now + READ_AHEAD, owner=_owner(link), stop=self._stop.is_set
            )
        except ics.StoppedError:
            raise _Stopped from None
        except ics.TooLargeError:
            raise CalendarError(TOO_LARGE) from None
        except (ics.NotACalendarError, ValueError, OverflowError) as exc:
            log.info("calendar not understood: %s", type(exc).__name__)
            raise CalendarError(NOT_A_CALENDAR) from None
        log.info("calendar read: %d meetings in the next days", len(found))
        return _Reading(link, found)

    def _from_outlook(self, link: str, start: datetime, end: datetime) -> _Reading:
        if self._outlook is None:
            raise CalendarError(NO_OUTLOOK)
        try:
            found = self._outlook.read(
                start, end, names=link == OUTLOOK, stop=self._stop.is_set
            )
        except ics.StoppedError:
            raise _Stopped from None
        except NotOpenError:
            raise CalendarError(OUTLOOK_CLOSED) from None
        except NoAnswerError:
            raise CalendarError(OUTLOOK_SILENT) from None
        log.info("Outlook read: %d meetings in the next days", len(found.meetings))
        return _Reading(OUTLOOK_WITHOUT_NAMES if found.refused else link, found.meetings)

    def _download(self, client: httpx.Client, link: str) -> io.BytesIO:
        url = httpx.URL(link)
        deadline = time.monotonic() + DEADLINE_S
        for _ in range(MAX_REDIRECTS + 1):
            if url.scheme != "https":
                raise CalendarError(NOT_SECURE)
            with client.stream("GET", url) as response:
                if response.is_redirect:
                    url = url.join(response.headers.get("location", ""))
                    continue
                if response.status_code != 200:
                    log.info("calendar not read: HTTP %d", response.status_code)
                    gone = response.status_code in (400, 401, 403, 404, 410)
                    raise CalendarError(NOT_FOUND if gone else NO_ANSWER)
                # Calendars pack their answer once, or not at all.
                names = response.headers.get_list("content-encoding", split_commas=True)
                if sum(n.strip().lower() in _PACKINGS for n in names) > 1:
                    log.info("calendar not read: packed more than once")
                    raise CalendarError(NOT_A_CALENDAR)
                body = io.BytesIO()
                for chunk in response.iter_bytes():
                    if self._stop.is_set():
                        raise _Stopped
                    if time.monotonic() > deadline:
                        raise CalendarError(NO_ANSWER)
                    body.write(chunk)
                    if body.tell() > MAX_BYTES:
                        raise CalendarError(TOO_LARGE)
                body.seek(0)
                return body
        raise CalendarError(NOT_FOUND)


def _connection_problem(exc: BaseException) -> str:
    cause: BaseException | None = exc
    while cause is not None:
        if isinstance(cause, (ssl.SSLError, httpx.ProxyError)):
            return NO_SECURE_CONNECTION
        cause = cause.__cause__ or cause.__context__
    return NO_ANSWER


def _saved_link() -> str:
    try:
        link = secrets.get_secret(LINK_NAME)
    except Exception as exc:
        raise _store_error("read from", exc) from None
    if not link:
        # Settings from a backup, on another PC.
        raise CalendarStoreError(LINK_GONE)
    return link if link in _OUTLOOKS else check_link(link)


def _forget_link() -> bool:
    try:
        secrets.delete_secret(LINK_NAME)
        return True
    except Exception as exc:
        log.warning("calendar link not removed: %s", type(exc).__name__)
        return False


def _store_error(what: str, exc: Exception) -> CalendarStoreError:
    if isinstance(exc, secrets.StoreUnavailableError):
        return CalendarStoreError(str(exc))
    # The class name only: a credential store's message could hold the link.
    log.warning("calendar link not %s the credential store: %s", what, type(exc).__name__)
    return CalendarStoreError(STORE_PROBLEM.format(what))

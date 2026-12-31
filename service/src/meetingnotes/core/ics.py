"""The meetings in a calendar file (iCalendar, RFC 5545) for the next days, repeating ones too.

Only what the app shows is taken from the file: when a meeting is, what it is called and who is
invited. Everything is read line by line, so that a large file does not hold up a recording in the same
process.
"""
import hashlib
import re
import time
from calendar import monthrange
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

TITLE_MAX = 200
# More than anyone has in some days; the rest is left out.
MEETINGS_MAX = 500
# As for a name typed in the app.
NAME_MAX = 100
# Of one meeting. Nobody looks for a voice among more.
INVITED_MAX = 100
# Lines about people in one entry.
PEOPLE_MAX = 1000
# What one file may cost: about the number of days and dates looked at, and the time.
STEPS_MAX = 1_000_000
SECONDS_MAX = 20.0
# The rest of a longer line is left out.
LINE_MAX = 100_000
# Parts of one rule, such as BYDAY.
RULE_PARTS_MAX = 100
# How often `stop` and the clock are asked.
STEPS_BETWEEN_LOOKS = 500
# An entry this long is a trip or a holiday, not a meeting.
LONGEST = timedelta(hours=24)
# Time zones are at most 14 hours from UTC, so this is enough to choose by the date alone.
NEAR = timedelta(days=2)

_KEPT = frozenset(
    ("UID", "SUMMARY", "DTSTART", "DTEND", "DURATION", "RRULE", "RDATE", "EXDATE", "RECURRENCE-ID", "STATUS",
     "ATTENDEE", "ORGANIZER")
)  # fmt: skip
_ZONE_KEPT = frozenset(("DTSTART", "TZOFFSETFROM", "TZOFFSETTO", "RRULE", "RDATE"))
_PARAM = re.compile(r';([A-Za-z0-9-]+)=("[^"]*"|[^";:]*)((?:,(?:"[^"]*"|[^";:,]*))*)')
_NAME = re.compile(r"[A-Za-z0-9-]+")
_WEEKDAYS = {"MO": 0, "TU": 1, "WE": 2, "TH": 3, "FR": 4, "SA": 5, "SU": 6}
_BYDAY = re.compile(r"([+-]?\d{1,2})?(MO|TU|WE|TH|FR|SA|SU)")
_OFFSET = re.compile(r"([+-])(\d{2})(\d{2})(\d{2})?")
_DURATION = re.compile(
    r"\+?P(?:(\d{1,4})W)?(?:(\d{1,4})D)?(?:T(?:(\d{1,5})H)?(?:(\d{1,6})M)?(?:(\d{1,7})S)?)?"
)


class NotACalendarError(ValueError):
    pass


class TooLargeError(ValueError):
    pass


class StoppedError(Exception):
    pass


@dataclass(frozen=True)
class CalendarMeeting:
    # The same for the same meeting each time the calendar is read.
    id: str
    # Empty when the calendar has none.
    title: str
    # In UTC.
    start: datetime
    end: datetime
    # The names of the others who are invited, without those who said no. Never an address.
    invited: tuple[str, ...] = ()


@dataclass(frozen=True)
class _Property:
    value: str
    params: dict[str, str]


@dataclass
class _Component:
    properties: dict[str, list[_Property]] = field(default_factory=dict)

    def first(self, name: str) -> _Property | None:
        found = self.properties.get(name)
        return found[0] if found else None

    def text(self, name: str) -> str:
        found = self.first(name)
        return found.value if found else ""


@dataclass(frozen=True)
class _When:
    """A time as the file has it: on the clock of a place, or in UTC."""

    local: datetime
    zone: str | None
    utc: bool
    day_only: bool


class _Budget:
    """What reading one file may cost. A small file can ask for endless work."""

    def __init__(self, stop: Callable[[], bool]) -> None:
        self._stop = stop
        self._left = STEPS_MAX
        self._until = time.monotonic() + SECONDS_MAX
        self._to_look = 0

    def take(self, steps: int = 1) -> None:
        self._left -= steps
        if self._left < 0:
            raise TooLargeError
        self.look(steps)

    def look(self, steps: int = 1) -> None:
        self._to_look -= steps
        if self._to_look > 0:
            return
        self._to_look = STEPS_BETWEEN_LOOKS
        if self._stop():
            raise StoppedError
        if time.monotonic() > self._until:
            raise TooLargeError


def meetings(
    lines: Iterable[str],
    start: datetime,
    end: datetime,
    *,
    owner: str = "",
    stop: Callable[[], bool] = lambda: False,
) -> list[CalendarMeeting]:
    """Those that go on at some time from start to end, first ones first. Left out: what lasts all day or
    longer, what is cancelled, and what the owner (an email address) said no to. Raises TooLargeError when
    it takes too much work."""
    calendar = _Calendar(start, end, owner, _Budget(stop))
    calendar.read(lines)
    return calendar.found()


class _Calendar:
    def __init__(self, start: datetime, end: datetime, owner: str, budget: _Budget) -> None:
        self._start, self._end = start, end
        # A day later at each end, in any time zone.
        self._from = (start - NEAR).date()
        self._to = (end + NEAR).date()
        self._owner = owner.strip().casefold()
        self._budget = budget
        self._zones: dict[str, _Zone] = {}
        self._events: list[_Component] = []

    def read(self, lines: Iterable[str]) -> None:
        begun = False
        # What is open: VCALENDAR, then VEVENT, or VTIMEZONE and one of its parts.
        path: list[str] = []
        current: _Component | None = None
        zone_id, parts = "", []
        for name, params, value in _properties(lines, self._budget.look):
            if name == "BEGIN":
                path.append(value.strip().upper())
                if len(path) == 1:
                    if path != ["VCALENDAR"]:
                        raise NotACalendarError
                    begun = True
                elif path == ["VCALENDAR", "VEVENT"] or path[:-1] == ["VCALENDAR", "VTIMEZONE"]:
                    current = _Component()
                elif path == ["VCALENDAR", "VTIMEZONE"]:
                    zone_id, parts = "", []
                if len(path) > 20:
                    raise NotACalendarError
                continue
            if not begun:
                raise NotACalendarError
            if name == "END":
                if path == ["VCALENDAR", "VEVENT"] and current is not None:
                    if self._may_matter(current):
                        self._events.append(current)
                    current = None
                elif path[:-1] == ["VCALENDAR", "VTIMEZONE"] and current is not None:
                    parts.append(current)
                    current = None
                elif path == ["VCALENDAR", "VTIMEZONE"] and zone_id and parts:
                    self._zones[zone_id] = _Zone(parts, self._budget)
                if path:
                    path.pop()
            elif path == ["VCALENDAR"]:
                # Google names a person's own calendar after their address.
                if name == "X-WR-CALNAME" and not self._owner and "@" in value:
                    self._owner = value.strip().casefold()
            elif path == ["VCALENDAR", "VTIMEZONE"]:
                if name == "TZID":
                    zone_id = value.strip()
            elif current is not None and (
                (path == ["VCALENDAR", "VEVENT"] and name in _KEPT)
                or (path[:-1] == ["VCALENDAR", "VTIMEZONE"] and name in _ZONE_KEPT)
            ):
                same = current.properties.setdefault(name, [])
                if name == "ATTENDEE" and len(same) >= PEOPLE_MAX and not _said_no(params):
                    continue
                same.append(_Property(value, params))
        if not begun:
            raise NotACalendarError

    def _may_matter(self, event: _Component) -> bool:
        """By its dates alone, so that years of old meetings are not kept in memory."""
        if event.first("RRULE") or event.first("RDATE"):
            return True
        for name in ("DTSTART", "RECURRENCE-ID"):
            when = _when(event.first(name))
            # A meeting that began the day before can still go on.
            if when is not None and self._from <= when.local.date() <= self._to:
                return True
        return False

    def found(self) -> list[CalendarMeeting]:
        # A meeting moved out of a series has the time it would have had. The latest version counts.
        moved: set[tuple[str, datetime]] = set()
        for event in self._events:
            self._budget.take()
            instead_of = _when(event.first("RECURRENCE-ID"))
            if instead_of is not None and self._near(instead_of):
                moved.add((event.text("UID"), self._utc(instead_of)))
        result: dict[str, CalendarMeeting] = {}
        for event in self._events:
            self._budget.take()
            for meeting in self._of(event, moved):
                result.setdefault(meeting.id, meeting)
            if len(result) > 4 * MEETINGS_MAX:
                result = {m.id: m for m in first(result.values())}
        return first(result.values())

    def _near(self, when: _When) -> bool:
        return self._from <= when.local.date() <= self._to

    def _of(self, event: _Component, moved: set[tuple[str, datetime]]) -> Iterator[CalendarMeeting]:
        first = _when(event.first("DTSTART"))
        if first is None or first.day_only or event.text("STATUS").strip().upper() == "CANCELLED":
            return
        if self._declined(event):
            return
        length = self._length(event, first)
        if length is None or not timedelta(0) <= length < LONGEST:
            return
        uid = event.text("UID")
        alone = event.first("RECURRENCE-ID") is not None
        invited: tuple[str, ...] | None = None
        left_out = set() if alone else {self._utc(w) for w in self._all(event, "EXDATE") if self._near(w)}
        for when in [first] if alone else self._times(event, first):
            if not self._near(when):
                continue
            start = self._utc(when)
            if start in left_out or (not alone and (uid, start) in moved):
                continue
            if start < self._end and start + length > self._start:
                if invited is None:
                    invited = self._invited(event)
                yield CalendarMeeting(
                    id=hashlib.sha256(f"{uid}\n{start.isoformat()}".encode()).hexdigest()[:24],
                    title=_title(event.text("SUMMARY")),
                    start=start,
                    end=start + length,
                    invited=invited,
                )

    def _times(self, event: _Component, first: _When) -> Iterator[_When]:
        def at(local: datetime) -> _When:
            return _When(local, first.zone, first.utc, False)

        rule = event.text("RRULE")
        repeated = repeats(first.local, rule, self._from, self._to, self._budget.take) if rule else None
        if repeated is None:
            # Not repeating, or by a rule we don't know: the first one is sure.
            yield first
        else:
            until = _until(rule)
            for local in repeated:
                if until is not None and self._after(at(local), until):
                    break
                yield at(local)
        yield from (w for w in self._all(event, "RDATE") if not w.day_only)

    def _after(self, when: _When, until: _When) -> bool:
        if until.day_only:
            return when.local.date() > until.local.date()
        return self._utc(when) > until.local.replace(tzinfo=UTC) if until.utc else when.local > until.local

    def _all(self, event: _Component, name: str) -> Iterator[_When]:
        for prop in event.properties.get(name, []):
            for value in prop.value.split(","):
                self._budget.take()
                when = _when(_Property(value, prop.params))
                if when is not None:
                    yield when

    def _length(self, event: _Component, first: _When) -> timedelta | None:
        end = _when(event.first("DTEND"))
        if end is None:
            return _duration(event.text("DURATION"))
        if end.day_only:
            return None
        if (end.zone, end.utc) == (first.zone, first.utc):
            return end.local - first.local
        try:
            return self._utc(end) - self._utc(first)
        except (OverflowError, OSError, ValueError):
            return None

    def _declined(self, event: _Component) -> bool:
        if not self._owner:
            return False
        return any(
            _said_no(p.params) and _address(p) == self._owner for p in event.properties.get("ATTENDEE", [])
        )

    def _invited(self, event: _Component) -> tuple[str, ...]:
        # Who made the meeting is often not among the invited.
        people = [*event.properties.get("ATTENDEE", []), *event.properties.get("ORGANIZER", [])[:1]]
        self._budget.take(1 + len(people))
        # Somebody who said no is not there because they made the meeting either.
        gone = {_address(p) for p in people if _said_no(p.params)} | ({self._owner} if self._owner else set())
        return names(
            _person(p)
            for p in people
            if _address(p) not in gone
            and not _said_no(p.params)
            and p.params.get("CUTYPE", "INDIVIDUAL").upper() not in ("ROOM", "RESOURCE", "GROUP")
        )

    def _utc(self, when: _When) -> datetime:
        if when.utc:
            return when.local.replace(tzinfo=UTC)
        if when.zone:
            # The file says itself what its zones are; Outlook has names of its own for them.
            own = self._zones.get(when.zone)
            if own is not None:
                return (when.local - own.offset(when.local)).replace(tzinfo=UTC)
            try:
                return when.local.replace(tzinfo=ZoneInfo(when.zone)).astimezone(UTC)
            except (OSError, ValueError, KeyError):
                pass
        # On the clock of this PC.
        return when.local.astimezone(UTC)


class _Zone:
    """The offsets from UTC of one place, with summer time."""

    def __init__(self, parts: list[_Component], budget: _Budget) -> None:
        self._budget = budget
        self._parts = []
        for part in parts:
            start, offset = _when(part.first("DTSTART")), _offset(part.text("TZOFFSETTO"))
            if start is None or offset is None:
                continue
            before = _offset(part.text("TZOFFSETFROM"))
            extra = []
            for change in _split(part.properties.get("RDATE", [])):
                budget.take()
                when = _when(change)
                if when is not None:
                    extra.append(when.local)
            self._parts.append((start.local, offset, offset if before is None else before,
                                part.text("RRULE"), extra))  # fmt: skip
        self._known: dict[date, list[tuple[datetime, timedelta]]] = {}

    def offset(self, local: datetime) -> timedelta:
        changes = self._changes(local.date())
        self._budget.take(1 + len(changes) // 8)
        latest = max((c for c in changes if c[0] <= local), key=lambda c: c[0], default=None)
        if latest is not None:
            return latest[1]
        first = min(self._parts, key=lambda p: p[0], default=None)
        return timedelta(0) if first is None else first[2]

    def _changes(self, day: date) -> list[tuple[datetime, timedelta]]:
        """The last change of each kind up to that day."""
        if day in self._known:
            return self._known[day]
        found = []
        for start, offset, before, rule, extra in self._parts:
            self._budget.take(1 + len(extra) // 8)
            times = [start, *extra]
            if rule:
                until = _until(rule)
                last = None if until is None else until.local + (before if until.utc else timedelta(0))
                since = date(max(day.year - 1, 1), 1, 1)
                repeated = repeats(start, rule, since, day, self._budget.take) or ()
                times += [t for t in repeated if last is None or t <= last]
                if last is not None and last.date() < since:
                    ended = date(max(last.year - 1, 1), 1, 1)
                    times += [t for t in repeats(start, rule, ended, last.date(), self._budget.take) or ()
                              if t <= last]  # fmt: skip
            passed = [t for t in times if t.date() <= day]
            # Both, as the change can be later on the day itself.
            found += [(t, offset) for t in sorted(passed)[-2:]]
        self._known[day] = found
        return found


def _split(properties: list[_Property]) -> Iterator[_Property]:
    for prop in properties:
        for value in prop.value.split(","):
            yield _Property(value, prop.params)


def _properties(lines: Iterable[str], look: Callable[[], None]) -> Iterator[tuple[str, dict[str, str], str]]:
    for line in _unfolded(lines, look):
        name = _NAME.match(line)
        if name is None:
            if line.strip():
                # A web page, for example. Inside a calendar, a line without a name is a fault to skip.
                yield "", {}, line
            continue
        at, params = name.end(), {}
        while (param := _PARAM.match(line, at)) is not None:
            # Only a name can go on after a comma: "Berg, Kim".
            key = param[1].upper()
            params[key] = (param[2] + param[3]).replace('"', "") if key == "CN" else param[2].strip('"')
            at = param.end()
        if line[at : at + 1] != ":":
            yield "", {}, line
            continue
        yield name[0].upper(), params, line[at + 1 :]


def _unfolded(lines: Iterable[str], look: Callable[[], None]) -> Iterator[str]:
    """A long line goes on in the next ones, which start with a space."""
    parts: list[str] = []
    size = 0
    for number, raw in enumerate(lines):
        look()
        line = raw[:LINE_MAX].rstrip("\r\n")
        if number == 0:
            line = line.removeprefix("\ufeff")
        if line[:1] in (" ", "\t") and parts:
            # A picture in a description, for example: nothing of it is used.
            if size < LINE_MAX:
                parts.append(line[1:])
                size += len(line)
            continue
        if parts:
            yield "".join(parts)
        parts, size = [line], len(line)
    if parts:
        yield "".join(parts)


def _when(prop: _Property | None) -> _When | None:
    if prop is None:
        return None
    text = prop.value.strip()
    try:
        if len(text) == 8:
            return _When(datetime.strptime(text, "%Y%m%d"), None, False, True)
        utc = text.endswith(("Z", "z"))
        local = datetime.strptime(text[:-1] if utc else text, "%Y%m%dT%H%M%S")
    except ValueError:
        return None
    return _When(local, None if utc else prop.params.get("TZID"), utc, False)


def _offset(text: str) -> timedelta | None:
    found = _OFFSET.fullmatch(text.strip())
    if found is None:
        return None
    offset = timedelta(hours=int(found[2]), minutes=int(found[3]), seconds=int(found[4] or 0))
    # As far as Python goes with a time zone.
    return None if offset >= timedelta(hours=24) else -offset if found[1] == "-" else offset


def _duration(text: str) -> timedelta | None:
    if not text:
        return timedelta(0)
    found = _DURATION.fullmatch(text.strip().upper())
    if found is None:
        return None
    weeks, days, hours, minutes, seconds = (int(x or 0) for x in found.groups())
    return timedelta(weeks=weeks, days=days, hours=hours, minutes=minutes, seconds=seconds)


def _title(text: str) -> str:
    return _plain(text, TITLE_MAX)


def _plain(text: str, most: int) -> str:
    return tidy(re.sub(r"\\(.)", lambda c: " " if c[1] in "nN" else c[1], text), most)


def tidy(text: str, most: int) -> str:
    plain = "".join(c if c.isprintable() else " " for c in text)
    return " ".join(plain.split())[:most].rstrip()


def _said_no(params: dict[str, str]) -> bool:
    return params.get("PARTSTAT", "").upper() == "DECLINED"


def _address(person: _Property) -> str:
    return person.value.strip().casefold().removeprefix("mailto:")


def _person(person: _Property) -> str:
    if _address(person).endswith(("@resource.calendar.google.com", "@group.calendar.google.com")):
        return ""
    return name_of(_plain(person.params.get("CN", ""), LINE_MAX), _address(person))


def name_of(name: str, address: str) -> str:
    """The name in the invitation, or the one that the address is made of: kim.berg@ is Kim Berg. Empty for
    any other address, as no address is kept."""
    name = tidy(name, LINE_MAX).strip("\"' ")
    if name and "@" not in name:
        return name[:NAME_MAX].rstrip()
    parts = address.strip().casefold().partition("@")[0].split(".")
    if len(parts) < 2 or not all(part.replace("-", "").isalpha() for part in parts):
        return ""
    return " ".join(part.title() for part in parts)[:NAME_MAX]


def names(people: Iterable[str]) -> tuple[str, ...]:
    """Each name once, by the alphabet."""
    found: dict[str, str] = {}
    for name in people:
        if name:
            found.setdefault(name.casefold(), name)
    return tuple(sorted(found.values(), key=str.casefold)[:INVITED_MAX])


def _parts_of(rule: str) -> dict[str, str]:
    pairs = (part.split("=", 1) for part in rule.upper().split(";") if "=" in part)
    return {name.strip(): value.strip() for name, value in pairs}


def _until(rule: str) -> _When | None:
    return _when(_Property(_parts_of(rule).get("UNTIL", ""), {}))


def repeats(
    start: datetime, rule: str, first: date, last: date, step: Callable[[int], None] = lambda cost: None
) -> Iterator[datetime] | None:
    """When something that starts at `start` is on again by an RRULE, from day `first` to day `last`. None for
    a rule that is not understood. UNTIL is the caller's to look at: it can be in another time zone. `step` is
    told what each day, week, month or year costs: about the days looked at, by eight."""
    try:
        parsed = _Rule(start, _parts_of(rule))
    except (ValueError, KeyError):
        return None
    return parsed.between(first, last, step)


class _Rule:
    def __init__(self, start: datetime, parts: dict[str, str]) -> None:
        self.start = start
        self.every = parts["FREQ"]
        if self.every not in ("DAILY", "WEEKLY", "MONTHLY", "YEARLY"):
            raise ValueError
        self.interval = int(parts.get("INTERVAL", "1"))
        self.count = int(parts["COUNT"]) if "COUNT" in parts else None
        if self.interval < 1:
            raise ValueError
        if parts.keys() & {"BYYEARDAY", "BYWEEKNO"}:
            raise ValueError
        for name, own in (("BYHOUR", start.hour), ("BYMINUTE", start.minute), ("BYSECOND", start.second)):
            if name in parts and _numbers(parts[name], 60) != [own]:
                raise ValueError
        self.months = _numbers(parts.get("BYMONTH", ""), 12)
        self.month_days = _numbers(parts.get("BYMONTHDAY", ""), 31)
        self.positions = _numbers(parts.get("BYSETPOS", ""), 366)
        self.week_start = _WEEKDAYS[parts.get("WKST", "MO")]
        self.days: list[tuple[int | None, int]] = []
        for text in _listed(parts.get("BYDAY", "")):
            day = _BYDAY.fullmatch(text.strip())
            if day is None:
                raise ValueError
            self.days.append((int(day[1]) if day[1] else None, _WEEKDAYS[day[2]]))
        self.weekdays = {weekday for _, weekday in self.days}
        in_month = len(self.month_days) + 5 * len(self.days)
        months = 1 if self.every == "MONTHLY" else len(self.months) or 12
        self.cost = 1 + (in_month * months // 8 if self.every in ("MONTHLY", "YEARLY") else 0)

    def between(self, first: date, last: date, step: Callable[[int], None]) -> Iterator[datetime]:
        begin = self.start.date()
        # Those before have to be counted; without a count they are skipped.
        number = 0 if self.count is not None else self._period_before(first)
        seen = 0
        while True:
            step(self.cost)
            try:
                period = self._period(number)
            except (OverflowError, ValueError):
                return
            if period > last:
                return
            number += 1
            for day in self._chosen(period):
                if day < begin:
                    continue
                seen += 1
                if self.count is not None and seen > self.count:
                    return
                if first <= day <= last:
                    yield datetime.combine(day, self.start.time())

    def _period(self, number: int) -> date:
        """The first day of the day, week, month or year with this number, counted from the start."""
        begin, ahead = self.start.date(), number * self.interval
        if self.every == "DAILY":
            return begin + timedelta(days=ahead)
        if self.every == "WEEKLY":
            return begin - timedelta(days=(begin.weekday() - self.week_start) % 7) + timedelta(weeks=ahead)
        if self.every == "MONTHLY":
            months = begin.year * 12 + begin.month - 1 + ahead
            return date(months // 12, months % 12 + 1, 1)
        return date(begin.year + ahead, 1, 1)

    def _period_before(self, day: date) -> int:
        begin = self.start.date()
        if day <= begin:
            return 0
        if self.every in ("DAILY", "WEEKLY"):
            apart = (day - begin).days // (1 if self.every == "DAILY" else 7)
        elif self.every == "MONTHLY":
            apart = (day.year - begin.year) * 12 + day.month - begin.month
        else:
            apart = day.year - begin.year
        return max(apart // self.interval - 1, 0)

    def _chosen(self, period: date) -> list[date]:
        days = sorted(set(self._days_in(period)))
        if not self.positions:
            return days
        # 1 is the first of them, -1 the last.
        at = {p - 1 if p > 0 else len(days) + p for p in self.positions}
        return [day for i, day in enumerate(days) if i in at]

    def _days_in(self, period: date) -> Iterable[date]:
        if self.every == "DAILY":
            return [period] if self._fits(period) else []
        if self.every == "WEEKLY":
            weekdays = self.weekdays or {self.start.weekday()}
            week = (period + timedelta(days=i) for i in range(7))
            months = self.months or range(1, 13)
            return [d for d in week if d.weekday() in weekdays and d.month in months]
        if self.every == "MONTHLY":
            return [] if self.months and period.month not in self.months else self._days_in_month(period)
        if self.days and not self.months and not self.month_days:
            return self._weekdays_in(period, 366 if monthrange(period.year, 2)[1] == 29 else 365)
        months = self.months or (range(1, 13) if self.month_days else [self.start.month])
        return [day for month in months for day in self._days_in_month(period.replace(month=month))]

    def _fits(self, day: date) -> bool:
        length = monthrange(day.year, day.month)[1]
        return (
            (not self.months or day.month in self.months)
            and (not self.month_days or day.day in self.month_days or day.day - length - 1 in self.month_days)
            and (not self.weekdays or day.weekday() in self.weekdays)
        )

    def _days_in_month(self, month: date) -> list[date]:
        length = monthrange(month.year, month.month)[1]
        if self.month_days:
            numbers = {n if n > 0 else length + 1 + n for n in self.month_days}
            days = [month.replace(day=n) for n in numbers if 1 <= n <= length]
            chosen = set(self._weekdays_in(month, length)) if self.days else set(days)
            return [d for d in days if d in chosen]
        if self.days:
            return self._weekdays_in(month, length)
        return [month.replace(day=self.start.day)] if self.start.day <= length else []

    def _weekdays_in(self, first: date, length: int) -> list[date]:
        """Every Monday, or the first, or the last one, in the days from `first`."""
        found = []
        for nth, weekday in self.days:
            earliest = first + timedelta(days=(weekday - first.weekday()) % 7)
            weeks = (length - (earliest - first).days + 6) // 7
            every = [earliest + timedelta(weeks=i) for i in range(weeks)]
            if nth is None:
                found += every
            elif 0 < abs(nth) <= len(every):
                found.append(every[nth - 1 if nth > 0 else nth])
        return found


def _numbers(text: str, most: int) -> list[int]:
    numbers = [int(n) for n in _listed(text)]
    if any(abs(n) > most for n in numbers):
        raise ValueError
    return list(dict.fromkeys(numbers))


def _listed(text: str) -> list[str]:
    found = list(dict.fromkeys(filter(None, (part.strip() for part in text.split(",")))))
    if len(found) > RULE_PARTS_MAX:
        raise ValueError
    return found


def first(meetings: Iterable[CalendarMeeting]) -> list[CalendarMeeting]:
    return sorted(meetings, key=lambda m: (m.start, m.end, m.title))[:MEETINGS_MAX]

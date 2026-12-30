"""Reading a calendar file: what is a meeting in the next days, and when."""
import time
from datetime import UTC, date, datetime, timedelta

import pytest

from meetingnotes.core import ics
from meetingnotes.core.ics import NotACalendarError, StoppedError, TooLargeError, repeats

START = datetime(2027, 3, 24, tzinfo=UTC)
END = START + timedelta(days=9)

OSLO = """
BEGIN:VTIMEZONE
TZID:{name}
BEGIN:STANDARD
DTSTART:{first}1028T030000
TZOFFSETFROM:+0200
TZOFFSETTO:+0100
RRULE:FREQ=YEARLY;BYDAY=-1SU;BYMONTH=10
END:STANDARD
BEGIN:DAYLIGHT
DTSTART:{first}0325T020000
TZOFFSETFROM:+0100
TZOFFSETTO:+0200
RRULE:FREQ=YEARLY;BYDAY=-1SU;BYMONTH=3
END:DAYLIGHT
END:VTIMEZONE
"""
# Outlook has names of its own for time zones, and starts them in 1601.
OUTLOOK = OSLO.format(name="W. Europe Standard Time", first="1601")


def calendar(*events, before="", newline="\r\n"):
    text = f"BEGIN:VCALENDAR\nVERSION:2.0\n{before.strip()}\n"
    for number, event in enumerate(events):
        uid = "" if "UID:" in event else f"UID:{number}\n"
        text += f"BEGIN:VEVENT\n{uid}{event.strip()}\nEND:VEVENT\n"
    lines = [line for line in (text + "END:VCALENDAR\n").split("\n") if line]
    return [line + newline for line in lines]


def found(*events, before="", start=START, end=END, **kwargs):
    meetings = ics.meetings(calendar(*events, before=before), start, end, **kwargs)
    return [(m.title, m.start.strftime("%d %H:%M"), m.end.strftime("%H:%M")) for m in meetings]


def test_meetings_in_the_days_asked_for_come_in_order():
    assert found(
        "SUMMARY:Second\nDTSTART:20270325T100000Z\nDTEND:20270325T103000Z",
        "SUMMARY:First\nDTSTART:20270324T080000Z\nDURATION:PT1H15M",
        "SUMMARY:Before\nDTSTART:20270323T080000Z\nDTEND:20270323T090000Z",
        "SUMMARY:After\nDTSTART:20270402T080000Z\nDTEND:20270402T090000Z",
        "SUMMARY:Goes on at the start\nDTSTART:20270323T233000Z\nDTEND:20270324T003000Z",
    ) == [
        ("Goes on at the start", "23 23:30", "00:30"),
        ("First", "24 08:00", "09:15"),
        ("Second", "25 10:00", "10:30"),
    ]


def test_what_is_no_meeting_is_left_out():
    when = "DTSTART:20270325T100000Z\nDTEND:20270325T110000Z"
    assert found(
        "SUMMARY:Holiday\nDTSTART;VALUE=DATE:20270325\nDTEND;VALUE=DATE:20270326",
        "SUMMARY:Trip\nDTSTART:20270325T100000Z\nDTEND:20270326T100000Z",
        f"SUMMARY:Cancelled\nSTATUS:CANCELLED\n{when}",
        "SUMMARY:No time\n",
        "SUMMARY:Broken time\nDTSTART:2027-03-25 10:00\nDTEND:20270325T110000Z",
        "SUMMARY:Backwards\nDTSTART:20270325T100000Z\nDTEND:20270325T090000Z",
    ) == []


def test_a_meeting_the_owner_said_no_to_is_left_out():
    when = "DTSTART:20270325T100000Z\nDTEND:20270325T110000Z"
    events = (
        f'SUMMARY:No\n{when}\nATTENDEE;CN="Kim: Berg";PARTSTAT=DECLINED;X-NUM=0:mailto:Kim@example.com',
        f"SUMMARY:Yes\n{when}\nATTENDEE;PARTSTAT=ACCEPTED:mailto:kim@example.com",
        f"SUMMARY:Another no\n{when}\nATTENDEE;PARTSTAT=DECLINED:mailto:robin@example.com",
    )
    assert [t for t, *_ in found(*events, owner="kim@example.com")] == ["Another no", "Yes"]
    assert [t for t, *_ in found(*events, before="X-WR-CALNAME:kim@example.com")] == ["Another no", "Yes"]
    assert len(found(*events)) == 3


def test_a_title_is_plain_text():
    when = "DTSTART:20270325T100000Z\nDTEND:20270325T110000Z"
    [(title, *_)] = found(f"SUMMARY;LANGUAGE=nb:Møte\\, budsjett\\nog\\; plan \\\\ \x07 pr\n  osjekt\n{when}")
    assert title == "Møte, budsjett og; plan \\ pr osjekt"
    [(title, *_)] = found(f"SUMMARY:{'long ' * 100}\n{when}")
    assert len(title) <= ics.TITLE_MAX
    assert found(when)[0][0] == ""


def test_a_repeating_meeting_keeps_its_time_on_the_clock_when_summer_time_starts():
    event = (
        "SUMMARY:Standup\nDTSTART;TZID={zone}:20250106T090000\nDTEND;TZID={zone}:20250106T091500\n"
        "RRULE:FREQ=WEEKLY;BYDAY=FR,MO"
    )
    # Summer time starts on Sunday 28 March 2027.
    expected = [("Standup", "26 08:00", "08:15"), ("Standup", "29 07:00", "07:15")]
    kwargs = {"end": datetime(2027, 4, 1, tzinfo=UTC)}
    assert found(event.format(zone="W. Europe Standard Time"), before=OUTLOOK, **kwargs) == expected
    assert found(event.format(zone='"W. Europe Standard Time"'), before=OUTLOOK, **kwargs) == expected
    own = OSLO.format(name="Europe/Oslo", first="1970")
    assert found(event.format(zone="Europe/Oslo"), before=own, **kwargs) == expected
    assert found(event.format(zone="Europe/Oslo"), **kwargs) == expected


def test_a_zone_that_changed_its_rules_uses_the_last_one():
    zone = """
BEGIN:VTIMEZONE
TZID:Somewhere
BEGIN:DAYLIGHT
DTSTART:20000326T020000
TZOFFSETFROM:+0100
TZOFFSETTO:+0200
RRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=-1SU;UNTIL=20160327T010000Z
END:DAYLIGHT
BEGIN:STANDARD
DTSTART:20001029T030000
TZOFFSETFROM:+0200
TZOFFSETTO:+0100
RRULE:FREQ=YEARLY;BYMONTH=10;BYDAY=-1SU;UNTIL=20151025T010000Z
END:STANDARD
BEGIN:STANDARD
DTSTART:20160907T000000
TZOFFSETFROM:+0200
TZOFFSETTO:+0300
END:STANDARD
END:VTIMEZONE"""
    event = "SUMMARY:x\nDTSTART;TZID=Somewhere:{day}T100000\nDTEND;TZID=Somewhere:{day}T110000"
    assert found(event.format(day="20270325"), before=zone)[0][1] == "25 07:00"
    july = datetime(2016, 7, 1, tzinfo=UTC)
    assert found(event.format(day="20160704"), before=zone, start=july, end=july + timedelta(9))[0][1] == (
        "04 08:00"
    )


def test_a_time_without_a_known_zone_is_on_this_pcs_clock():
    local = datetime(2027, 3, 25, 10, 0).astimezone(UTC).strftime("%d %H:%M")
    for name in ("", ";TZID=Nowhere/Known", ";TZID=../../etc/passwd"):
        event = f"SUMMARY:x\nDTSTART{name}:20270325T100000\nDTEND{name}:20270325T110000"
        assert found(event)[0][1] == local


def test_one_of_a_series_can_be_moved_renamed_cancelled_or_left_out():
    series = (
        "UID:a\nSUMMARY:Daily\nDTSTART;TZID=W. Europe Standard Time:20270301T090000\n"
        "DTEND;TZID=W. Europe Standard Time:20270301T093000\nRRULE:FREQ=DAILY;UNTIL=20270331T065959Z\n"
        "EXDATE;TZID=W. Europe Standard Time:20270325T090000,20270326T090000"
    )
    moved = (
        "UID:a\nSUMMARY:Moved\nRECURRENCE-ID:20270327T080000Z\n"
        "DTSTART:20270327T140000Z\nDTEND:20270327T150000Z"
    )
    cancelled = (
        "UID:a\nSUMMARY:Daily\nSTATUS:CANCELLED\nRECURRENCE-ID;TZID=W. Europe Standard Time:20270328T090000\n"
        "DTSTART:20270328T070000Z\nDTEND:20270328T073000Z"
    )
    out_of_sight = (
        "UID:a\nSUMMARY:Later\nRECURRENCE-ID:20270329T070000Z\nDTSTART:20270601T070000Z\nDTEND:20270601T080000Z"
    )
    # UNTIL is one second before the one on the 31st.
    assert found(moved, series, cancelled, out_of_sight, before=OUTLOOK) == [
        ("Daily", "24 08:00", "08:30"),
        ("Moved", "27 14:00", "15:00"),
        ("Daily", "30 07:00", "07:30"),
    ]


def test_extra_dates_and_rules_nobody_knows():
    extra = (
        "SUMMARY:Extra\nDTSTART:20270101T100000Z\nDTEND:20270101T110000Z\n"
        "RDATE:20270325T100000Z,20270326T100000Z"
    )
    assert [when for _, when, _ in found(extra)] == ["25 10:00", "26 10:00"]
    for rule in ("FREQ=HOURLY", "FREQ=WEEKLY;INTERVAL=0", "FREQ=DAILY;BYDAY=XX", "FREQ=YEARLY;BYWEEKNO=3"):
        event = f"SUMMARY:Once\nDTSTART:20270325T100000Z\nDTEND:20270325T110000Z\nRRULE:{rule}"
        assert found(event) == [("Once", "25 10:00", "11:00")], rule


def test_a_meeting_has_the_same_id_each_time_and_its_own():
    event = "UID:a\nSUMMARY:x\nDTSTART:20270101T100000Z\nDTEND:20270101T110000Z\nRRULE:FREQ=DAILY"
    first = ics.meetings(calendar(event), START, END)
    again = ics.meetings(calendar(event), START + timedelta(days=1), END)
    assert len({m.id for m in first}) == len(first) == 9
    assert [m.id for m in again] == [m.id for m in first[1:]]


@pytest.mark.parametrize(
    "rule, expected",
    [
        ("FREQ=DAILY;INTERVAL=10", ["01-05", "01-15", "01-25", "02-04", "02-14", "02-24"]),
        ("FREQ=WEEKLY;INTERVAL=3;BYDAY=TU,TH", ["01-05", "01-07", "01-26", "01-28", "02-16", "02-18"]),
        ("FREQ=WEEKLY;COUNT=3", ["01-05", "01-12", "01-19"]),
        ("FREQ=MONTHLY;BYDAY=1TU", ["01-05", "02-02"]),
        ("FREQ=MONTHLY;BYDAY=-1FR", ["01-29", "02-26"]),
        ("FREQ=MONTHLY;BYDAY=MO,TU,WE,TH,FR;BYSETPOS=-1", ["01-29", "02-26"]),
        ("FREQ=MONTHLY;BYMONTHDAY=31", ["01-31"]),
        ("FREQ=MONTHLY;BYMONTHDAY=-1", ["01-31", "02-28"]),
        ("FREQ=MONTHLY", ["01-05", "02-05"]),
        ("FREQ=YEARLY;BYMONTH=2;BYDAY=2WE", ["02-10"]),
        ("FREQ=YEARLY;BYMONTH=2;BYMONTHDAY=29", []),
        ("FREQ=YEARLY", ["01-05"]),
    ],
)  # fmt: skip
def test_how_meetings_repeat(rule, expected):
    times = repeats(datetime(2027, 1, 5, 9, 30), rule, date(2027, 1, 1), date(2027, 2, 28))
    assert [t.strftime("%m-%d") for t in times] == expected


def test_counting_starts_at_the_first_one_also_years_ago():
    def of(count):
        rule = f"FREQ=WEEKLY;COUNT={count}"
        return list(repeats(datetime(2017, 1, 3, 9, 0), rule, date(2027, 1, 1), date(2027, 1, 31)))

    # The 523rd is on 5 January 2027.
    assert of(522) == []
    assert [t.day for t in of(524)] == [5, 12]


def test_what_is_not_a_calendar_is_refused():
    for lines in ([], ["<!DOCTYPE html>\n", "<html>\n"], ["BEGIN:VCARD\n"], ["\n"], ["hello: world\n"]):
        with pytest.raises(NotACalendarError):
            ics.meetings(lines, START, END)
    assert ics.meetings(["\ufeffBEGIN:VCALENDAR\n", "END:VCALENDAR\n"], START, END) == []


def test_a_broken_line_or_a_cut_file_leaves_the_rest_readable():
    lines = calendar("SUMMARY:x\nno name and no value\nDTSTART:20270325T100000Z\nDTEND:20270325T110000Z")
    assert len(ics.meetings(lines, START, END)) == 1
    assert len(ics.meetings(lines[:-1], START, END)) == 1
    # An alarm has a time of its own.
    alarm = "BEGIN:VALARM\nSUMMARY:y\nDURATION:PT5M\nEND:VALARM"
    alarm = f"SUMMARY:x\nDTSTART:20270325T100000Z\n{alarm}\nDURATION:PT1H"
    assert found(alarm) == [("x", "25 10:00", "11:00")]


@pytest.mark.parametrize(
    "rule",
    [
        "FREQ=DAILY;COUNT=999999999;BYMONTH=2;BYMONTHDAY=30",
        "FREQ=MONTHLY;COUNT=999999;BYDAY=" + ",".join(["MO"] * 30_000),
        "FREQ=YEARLY;COUNT=999999;BYDAY=" + ",".join(f"{n}{d}" for n in range(1, 40) for d in ("MO", "TU")),
        "FREQ=YEARLY;COUNT=999999;BYMONTHDAY=" + ",".join(map(str, range(1, 32))) + ";BYDAY=MO,TU,WE,TH",
    ],
    ids=["never", "one day many times", "many days", "many dates"],
)
def test_rules_made_to_be_slow_cost_little_time(rule, monkeypatch):
    # A twentieth of what a file may cost, so that the tests beside this one get the processor too.
    monkeypatch.setattr(ics, "STEPS_MAX", ics.STEPS_MAX // 20)
    event = f"DTSTART:00010101T000000Z\nDTEND:00010101T000100Z\nRRULE:{rule}"
    started = time.monotonic()
    with pytest.raises(TooLargeError):
        ics.meetings(calendar(*[event] * 200), START, END)
    assert time.monotonic() - started < 5


def test_lists_and_lines_made_to_be_slow_cost_little_time(monkeypatch):
    monkeypatch.setattr(ics, "STEPS_MAX", ics.STEPS_MAX // 20)
    dates = ",".join(["20270325T100000Z"] * 5_000)
    event = f"DTSTART:20270325T100000Z\nDTEND:20270325T110000Z\nRRULE:FREQ=DAILY\nEXDATE:{dates}"
    with pytest.raises(TooLargeError):
        ics.meetings(calendar(*[event] * 12), START, END)
    # Of one endless line only the beginning is read.
    line = "EXDATE:" + ",".join(["20270325T100000Z"] * 500_000)
    event = f"SUMMARY:x\nDTSTART:20270325T100000Z\nDTEND:20270325T110000Z\n{line}"
    started = time.monotonic()
    after = "SUMMARY:ok\nDTSTART:20270326T100000Z\nDURATION:PT1H"
    assert found(event, after) == [("ok", "26 10:00", "11:00")]
    assert time.monotonic() - started < ics.SECONDS_MAX


def test_reading_can_be_stopped_inside_one_meeting():
    asked = iter([False] * 20)
    event = "DTSTART:00010101T000000Z\nRRULE:FREQ=DAILY;COUNT=999999999"
    with pytest.raises(StoppedError):
        ics.meetings(calendar(event), START, END, stop=lambda: next(asked, True))


def test_of_too_many_meetings_the_first_are_kept(monkeypatch):
    monkeypatch.setattr(ics, "MEETINGS_MAX", 3)
    events = [f"SUMMARY:{h}\nDTSTART:20270325T{h:02}0000Z\nDURATION:PT1H" for h in range(23, 0, -1)]
    assert [title for title, *_ in found(*events)] == ["1", "2", "3"]


def test_strange_dates_do_not_stop_the_rest():
    strange = [
        "DTSTART:00010101T000000\nDTEND:00010101T000100\nRRULE:FREQ=YEARLY",
        "DTSTART:99991231T230000Z\nDURATION:P9999W\nRRULE:FREQ=DAILY",
        "DTSTART:20270325T100000Z\nDTEND:20270325T110000Z\nRRULE:FREQ=DAILY;INTERVAL=99999999999999999999",
    ]
    assert ("ok", "25 10:00", "11:00") in found(
        *strange, "SUMMARY:ok\nDTSTART:20270325T100000Z\nDTEND:20270325T110000Z"
    )


def test_reading_can_be_stopped():
    with pytest.raises(StoppedError):
        ics.meetings(calendar(), START, END, stop=lambda: True)


def invited(*lines, owner="kim@example.com"):
    event = "SUMMARY:x\nDTSTART:20270325T100000Z\nDTEND:20270325T110000Z\n" + "\n".join(lines)
    [meeting] = ics.meetings(calendar(event), START, END, owner=owner)
    return list(meeting.invited)


def test_the_invited_are_known_by_name():
    assert invited(
        "ORGANIZER;CN=Tomasz Zieliński:mailto:tz@example.com",
        "ATTENDEE;CN=Ines Duarte;PARTSTAT=ACCEPTED:mailto:ines@example.com",
        "ATTENDEE;PARTSTAT=NEEDS-ACTION;CN=\"Lind, Freja\":mailto:fl@example.com",
        "ATTENDEE;CN=Holm\\, Åse:mailto:holm@example.com",
        "ATTENDEE;CN=Tomasz Zieliński:mailto:tz@example.com",
        "ATTENDEE;CN=INES DUARTE:mailto:ines.duarte@example.org",
    ) == ["Holm, Åse", "Ines Duarte", "Lind, Freja", "Tomasz Zieliński"]


@pytest.mark.parametrize("line, wanted", [
    ("ATTENDEE;CN=ines.duarte@example.com:mailto:ines.duarte@example.com", ["Ines Duarte"]),
    ("ATTENDEE:mailto:anne-marie.berg@example.com", ["Anne-Marie Berg"]),
    ("ATTENDEE;CN=ines@example.com:mailto:ines@example.com", []),
    ("ATTENDEE:mailto:team.2027@example.com", []),
    ("ATTENDEE;CN=:mailto:x@example.com", []),
])  # fmt: skip
def test_an_address_is_never_a_name(line, wanted):
    assert invited(line) == wanted


@pytest.mark.parametrize("line", [
    "ATTENDEE;CN=Kim Berg:mailto:KIM@example.com",
    "ATTENDEE;CN=Ines Duarte;PARTSTAT=DECLINED:mailto:ines@example.com",
    "ATTENDEE;CN=Room 4;CUTYPE=ROOM:mailto:room4@example.com",
    "ATTENDEE;CN=Projector;CUTYPE=RESOURCE:mailto:p@example.com",
    "ATTENDEE;CN=Everyone;CUTYPE=GROUP:mailto:all@example.com",
    "ATTENDEE;CN=Room 4:mailto:c_1@resource.calendar.google.com",
    "ORGANIZER;CN=Holidays:mailto:c_1@group.calendar.google.com",
    f"ATTENDEE;CN={'x' * 95}ines@example.com:mailto:ines@example.com",
])  # fmt: skip
def test_the_person_rooms_and_those_who_said_no_are_not_among_the_invited(line):
    assert invited(line) == []


def test_whoever_made_the_meeting_and_said_no_is_left_out():
    assert invited(
        "ORGANIZER;CN=Ines Duarte:mailto:ines@example.com",
        "ATTENDEE;CN=Ines Duarte;PARTSTAT=DECLINED:mailto:ines@example.com",
    ) == []


def test_a_no_counts_however_many_are_invited():
    many = [f"ATTENDEE;CN=Person {i}:mailto:p{i}@example.com" for i in range(ics.PEOPLE_MAX + 5)]
    assert len(invited(*many)) == ics.INVITED_MAX
    no = "ATTENDEE;PARTSTAT=DECLINED:mailto:kim@example.com"
    event = "\n".join(["SUMMARY:x", "DTSTART:20270325T100000Z", "DTEND:20270325T110000Z", *many, no])
    assert ics.meetings(calendar(event), START, END, owner="kim@example.com") == []

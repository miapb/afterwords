"""Action items that have their owner and deadline on lines under the task."""
from datetime import date

import pytest

from fakes import make_deps
from meetingnotes import store
from meetingnotes.core.action_items import extract, read_again
from meetingnotes.db.connection import connect
from test_action_items import left_out
from test_summary_words import listed

DAY = date(2026, 12, 17)
BOTH = [("Book the room", "Kari", "Friday"), ("Send the offer", "Lars", "Monday")]
SHAPES = {
    "numbered, in bold": (
        "1. **Book the room**\n   - Owner: Kari\n   - Deadline: Friday\n"
        "2. **Send the offer**\n   - Owner: Lars\n   - Deadline: Monday"
    ),
    "without indents": (
        "1. **Book the room**\n- Owner: Kari\n- Deadline: Friday\n\n"
        "2. **Send the offer**\n- Owner: Lars\n- Deadline: Monday"
    ),
    "labels in bold": (
        "**Book the room**\n- **Owner:** Kari\n- **Deadline:** Friday\n"
        "**Send the offer**\n- **Deadline:** Monday\n- **Owner:** Lars"
    ),
    "headings": (
        "### 1. Book the room\n\nOwner: Kari\nDeadline: Friday\n\n"
        "### 2. Send the offer\n\nOwner: Lars | Due: Monday"
    ),
    "points": (
        "- Book the room\n  - Owner: Kari\n  - Deadline: Friday\n"
        "- **Send the offer**\n  - Owner: Lars, due: Monday"
    ),
    "points in one row": (
        "- Book the room\n- Owner: Kari\n- Deadline: Friday\n"
        "- Send the offer\n- Owner: Lars\n- Deadline: Monday"
    ),
    "the task has its label": (
        "1. **Task:** Book the room\n   - **Owner:** Kari\n   - **Deadline:** Friday\n"
        "2. **Task:** Send the offer\n   - **Owner:** Lars\n   - **Deadline:** Monday"
    ),
    "one of the two in the task": (
        "- Book the room - Friday\n  - Owner: Kari\n"
        "- Send the offer (owner: Lars, deadline: tbd)\n  - Deadline: Monday"
    ),
}


def read(body: str):
    return extract(f"## Action items\n{body}", DAY)


def found(body: str):
    return [(i.task, i.owner, i.due_text) for i in read(body).items]


@pytest.mark.parametrize("body", SHAPES.values(), ids=SHAPES)
def test_the_owner_and_the_deadline_can_stand_under_the_task(body):
    assert found(body) == BOTH
    # The list says all of it, so the page needs no section beside it.
    assert left_out(read(body))


@pytest.mark.parametrize("body, wanted", [
    ("1. **Bestill rommet**\n   - Ansvarlig: Kari\n   - Frist: fredag", ("Bestill rommet", "Kari", "fredag")),
    ("1. **Boka rummet**\n   - Ansvarig: Kari\n   - Slutdatum: fredag", ("Boka rummet", "Kari", "fredag")),
    ("1. **Book lokalet**\n   - Ansvarlig: Kari\n   - Deadline: fredag", ("Book lokalet", "Kari", "fredag")),
    ("1. **Raum buchen**\n   - Zuständig: Kari\n   - Frist: Freitag", ("Raum buchen", "Kari", "Freitag")),
])
def test_it_is_so_in_each_language(body, wanted):
    assert found(body) == [wanted]


def test_a_missing_owner_or_deadline_is_none():
    body = "1. **Book the room**\n   - Owner: not stated\n   - Deadline: not stated"
    assert found(body) == [("Book the room", None, None)]
    assert left_out(read(body))


def test_what_more_is_said_of_the_task_is_no_item_and_stays_on_the_page():
    body = "1. **Book the room**\n   - Description: the big one\n   - Owner: Kari\n   - Deadline: Friday"
    assert found(body) == BOTH[:1]
    assert not left_out(read(body))


@pytest.mark.parametrize("body, wanted", [
    # Labels over a group are still that.
    ("**Kari**\n- Book the room - Friday\n- Send the offer - Monday",
     [("Book the room", "Kari", "Friday"), ("Send the offer", "Kari", "Monday")]),
    ("**1. Kari**\n- Book the room\n  - Deadline: Friday\n- Send the offer\n  - Deadline: Monday",
     [("Book the room", "Kari", "Friday"), ("Send the offer", "Kari", "Monday")]),
    ("### Kari\n1. **Book the room**\n   - Deadline: Friday\n2. **Send the offer**\n   - Deadline: Monday",
     [("Book the room", "Kari", "Friday"), ("Send the offer", "Kari", "Monday")]),
    ("**Owner: Kari**\n- Book the room - Friday\n- Send the offer - Monday",
     [("Book the room", "Kari", "Friday"), ("Send the offer", "Kari", "Monday")]),
    ("### Budget\n- Book the room\n  - Owner: Kari\n  - Deadline: Friday\n- Send the offer - Lars - Monday",
     BOTH),
    # The next task is no longer the one before's.
    ("1. **Book the room**\n   - Owner: Kari\n   - Deadline: Friday\n\n- Send the offer - Lars - Monday",
     BOTH),
    # A person over a task with a label.
    ("1. **Kari**\n   - Task: Book the room\n   - Deadline: Friday", BOTH[:1]),
])
def test_a_label_over_a_group_is_no_task(body, wanted):
    assert found(body) == wanted


def test_no_task_is_lost_under_a_topic_with_an_owner():
    body = "**Marketing**\n- Owner: Kari\n- Book the room\n- Send the offer"
    assert {"Book the room", "Send the offer"} <= {task for task, _, _ in found(body)}
    body = "1. **Marketing**\n   - Owner: Kari\n   - Book the room\n   - Send the offer"
    assert {"Book the room", "Send the offer"} <= {task for task, _, _ in found(body)}


@pytest.mark.parametrize("body", SHAPES.values(), ids=SHAPES)
def test_an_item_is_read_again_from_all_its_lines(body):
    for item in read(body).items:
        assert read_again(item.read_from, DAY, frozenset()) == item


# In the app


@pytest.fixture
def conn(tmp_path, monkeypatch):
    conn = connect(make_deps(tmp_path, monkeypatch).db_path)
    yield conn
    conn.close()


def write(conn, meeting_id: int, body: str):
    return store.add_summary(
        conn, meeting_id, engine="e", model="m", template_id=None, body_markdown=f"## Action items\n{body}\n"
    )


def read_by_0_4_0(conn, body: str):
    """A meeting as that version left it: each line under a task is an item of its own."""
    meeting = store.create_notes_meeting(
        conn, title="Sync", space="work", engine="claude_api", started_at="2026-12-17T12:00:00+00:00"
    )
    summary = write(conn, meeting.id, body)
    conn.execute("DELETE FROM action_items")
    for position, item in enumerate(extract(summary.body_markdown, DAY, version=3).items):
        store._insert_found(conn, meeting.id, summary.id, position, item, summary.created_at)
    conn.execute("UPDATE action_item_runs SET words = 3")
    return meeting


def items(conn, meeting_id: int):
    return sorted(store.list_action_items(conn, meeting_id=meeting_id), key=lambda item: item.position)


def on_page(conn, meeting_id: int):
    return [(i.task, i.owner, i.due_text) for i in items(conn, meeting_id)]


def test_older_meetings_get_the_task_in_place_of_the_lines_under_it(conn):
    meeting = read_by_0_4_0(conn, SHAPES["numbered, in bold"])
    assert [task for task, _, _ in on_page(conn, meeting.id)] == [
        "Owner: Kari", "Deadline: Friday", "Owner: Lars", "Deadline: Monday",
    ]
    assert store.backfill_action_items(conn) == 1
    assert on_page(conn, meeting.id) == BOTH
    assert listed(conn, meeting.id)
    # And only once.
    assert store.backfill_action_items(conn) == 0


def test_older_meetings_get_the_owner_that_stood_under_a_point(conn):
    meeting = read_by_0_4_0(conn, SHAPES["points"])
    first = items(conn, meeting.id)[0]
    store.update_action_item(conn, meeting.id, first.id, done=True)
    store.backfill_action_items(conn)
    assert on_page(conn, meeting.id) == BOTH
    assert [item.done for item in items(conn, meeting.id)] == [True, False]


@pytest.mark.parametrize("change", ["tick", "edit", "delete"])
def test_an_update_leaves_what_the_person_did_with_such_a_line(conn, change):
    meeting = read_by_0_4_0(conn, SHAPES["numbered, in bold"])
    owner = items(conn, meeting.id)[0]
    if change == "delete":
        store.delete_action_item(conn, meeting.id, owner.id)
    else:
        what = {"done": True} if change == "tick" else {"task": "Book the big room"}
        store.update_action_item(conn, meeting.id, owner.id, **what)
    before = [item for item in items(conn, meeting.id) if item.position < 2]
    store.backfill_action_items(conn)
    after = items(conn, meeting.id)
    assert [item for item in after if item.position < 2] == before
    assert [(i.task, i.owner, i.due_text) for i in after if i.position >= 2] == BOTH[1:]


def test_a_tick_stays_when_the_next_summary_has_the_task_on_one_line(conn):
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
    write(conn, meeting.id, SHAPES["numbered, in bold"])
    store.update_action_item(conn, meeting.id, items(conn, meeting.id)[1].id, done=True)
    for body in ("- Send the offer - Lars - Monday\n- Book the room - Kari - Friday", SHAPES["points"]):
        write(conn, meeting.id, body)
        assert {(i.task, i.owner, i.done) for i in items(conn, meeting.id)} == {
            ("Book the room", "Kari", False), ("Send the offer", "Lars", True),
        }

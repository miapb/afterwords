"""A heading for action items under another one, such as "### Follow-up" under "## Action items"."""

import pytest

from fakes import make_deps
from meetingnotes import store
from meetingnotes.core.action_items import extract, name_starts
from meetingnotes.db.connection import connect
from test_action_items import items
from test_summary_words import DAY, listed, read_by_0_3_1

KNOWN = name_starts(["Kari", "Ola"])


def tasks(body):
    return [(item.task, item.owner) for item in extract(body, DAY, KNOWN).items]


@pytest.mark.parametrize("inner", [
    "### Follow-up", "### Next steps", "#### To-dos", "**Follow-up**", "Next steps:", "### Neste steg",
    "### Nächste Schritte", "### Follow-up (next week)",
])
@pytest.mark.parametrize("group", ["###", "####"])
def test_a_group_after_an_inner_heading_is_read(inner, group):
    groups = f"{group} Kari\n- Call Berg\n{group} Budget\n- Check it"
    assert tasks(f"## Action items\n- Book the room\n{inner}\n- Send it\n{groups}") == [
        ("Book the room", None), ("Send it", None), ("Call Berg", "Kari"), ("Check it", "Budget")
    ]


@pytest.mark.parametrize("inner", ["#### Follow-up", "**Next steps**", "To-dos:"])
def test_what_is_right_under_someone_is_theirs(inner):
    for blank in ("", "\n"):
        group = f"### Kari\n{blank}{inner}\n{blank}- Send it\n- Call Berg - Ola"
        assert tasks(f"## Action items\n{group}\n### Ola\n- Check it") == [
            ("Send it", "Kari"), ("Call Berg", "Ola"), ("Check it", "Ola")
        ]


@pytest.mark.parametrize("inner, owner", [
    ("#### Follow-up", "Ola"), ("**Next steps**", None), ("To-dos:", None),
])
def test_a_line_without_a_level_after_someones_tasks_can_be_about_everyone(inner, owner):
    body = f"## Action items\n### Ola\n- Call Berg\n{inner}\n- Read the draft"
    assert tasks(body) == [("Call Berg", "Ola"), ("Read the draft", owner)]
    for nothing in ("- None", "Ola is on holiday."):
        body = f"## Action items\n### Ola\n{nothing}\n{inner}\n- Read the draft"
        assert tasks(body) == [("Read the draft", owner)]


def test_a_name_that_nobody_knows_stays_with_the_tasks_before_the_inner_heading():
    body = "## Action items\n### Berit\n- Send it\n#### Follow-up\n- Call Berg - Ola - Friday\n- Check it"
    assert tasks(body) == [("Send it", "Berit"), ("Call Berg", "Ola"), ("Check it", None)]
    body = "## Action items\n### Budget\n- Call Berg - Ola - Friday\n#### Follow-up\n- Check it"
    assert tasks(body) == [("Call Berg", "Ola"), ("Check it", None)]


@pytest.mark.parametrize("before", ["- Send the offer\n", "### Kari\n- Send the offer\n"])
def test_points_that_are_indented_under_an_inner_heading_are_tasks(before):
    body = f"## Action items\n{before}**Next steps:**\n  - Book the room\n    - with a screen\n  - Call Berg"
    assert [task for task, _ in tasks(body)] == ["Send the offer", "Book the room", "Call Berg"]


def test_a_table_after_an_inner_heading_has_its_own_columns():
    table = "| Task | Owner |\n|---|---|\n| Send it | Ola |"
    other = "| Owner | Task |\n|---|---|\n| Kari | Call Berg |"
    body = f"## Action items\n### Kari\n{table}\n#### Follow-up\n{other}"
    assert tasks(body) == [("Send it", "Ola"), ("Call Berg", "Kari")]


@pytest.mark.parametrize("body", [
    # As high as the first one, or another part of the summary.
    "## Action items\n- Send it\n## Follow-up\n- Call Berg\n## Attendees\n- Kari",
    "## Action items\n- Send it\n### Follow-up\n- Call Berg\n### Decisions\n- We go\n### Attendees\n- Kari",
    "**Action items**\n- Send it\n**Follow-up**\n- Call Berg\n**Attendees**\n- Kari",
    # The first one is the title.
    "# Follow-up\n## Action items\n- Send it\n- Call Berg\n## Dates ahead\n- 12 January",
])
def test_the_list_ends_where_it_did(body):
    assert tasks(body) == [("Send it", None), ("Call Berg", None)]
    assert tasks(body) == [(item.task, item.owner) for item in extract(body, DAY, KNOWN, version=3).items]


@pytest.mark.parametrize("lines, is_hidden", [
    ("### Follow-up\n- Send it\n### Kari\n- Call Berg", True),
    ("### Kari\nTo-dos:\n- Send it\n### Follow-up\n- Call Berg", True),
    ("### Follow-up\nNone", True),
    ("### 1. Follow-up\n- Send it\n### 2. Kari\n- Call Berg", True),
    ("### Kari\n- Send it\n#### Follow-up\n- Call Berg", True),
    ("### Kari\n- Send it\n### Ola\n  - Call Berg", True),
    # The list does not say these: the note, that Kari has nothing, and what the task is about.
    ("### Follow-up (after the holidays)\n- Send it", False),
    ("### Kari\n### Follow-up\n- Send it", False),
    ("### Kari\n- Send it\n**Follow-up**\n- Call Berg", False),
    ("### Kari\n\n**Follow-up**\n\n- Send it", True),
    ("### Kari\n- None\n**Follow-up**\n- Send it", False),
    ("- Send it\n### Kari\n- None\nTo-dos:\n- Call Berg", False),
    ("### Budget\nTo-dos:\n- Send it - Kari - Friday\n- Call Berg", False),
    ("### Kari\n  - Send it\n### Ola\n- Call Berg\n  - He is back on Monday", False),
    ("1. Send it\n1. **Call Berg**\n   - He is back on Monday", False),
])
def test_the_section_is_left_out_when_the_list_says_it_all(tmp_path, monkeypatch, lines, is_hidden):
    conn = connect(make_deps(tmp_path, monkeypatch).db_path)
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
    store.add_speaker(conn, meeting.id, "Kari")
    body = f"## Action items\n{lines}"
    store.add_summary(conn, meeting.id, engine="e", model="m", template_id=None, body_markdown=body)
    assert listed(conn, meeting.id) == (body.split("\n") if is_hidden else [])
    conn.close()


@pytest.mark.parametrize("version", [1, 3])
def test_meetings_people_already_have_get_the_tasks_of_the_group(tmp_path, monkeypatch, version):
    conn = connect(make_deps(tmp_path, monkeypatch).db_path)
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
    store.add_speaker(conn, meeting.id, "Kari")
    # "Order chairs" was deleted. Kari's tasks were never on the list, and neither was who has "Check it".
    body = (
        "## Action items\n### Follow-up\n- Send it\n- Order chairs\n### Kari\n- Call Berg\n- Order chairs\n"
        "## Action points\n### Kari\nTo-dos:\n- Check it\n"
    )
    read_by_0_3_1(conn, meeting.id, body, ("Send it", None, None, 1), ("Check it", None, None, 1))
    conn.execute("UPDATE action_item_runs SET words = ?", (version,))
    if version == 3:
        conn.execute("UPDATE action_items SET read_from = char(10) || task")
    assert store.backfill_action_items(conn) == 1
    assert {(i.task, i.owner, i.done) for i in items(conn, meeting.id)} == {
        ("Send it", None, True), ("Check it", "Kari", True), ("Call Berg", "Kari", False)
    }
    conn.close()


def older_meeting(tmp_path, monkeypatch, body, *rows):
    """A meeting whose summary has this body, with the items that 0.4.0 made of it."""
    conn = connect(make_deps(tmp_path, monkeypatch).db_path)
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
    store.add_speaker(conn, meeting.id, "Kari")
    store.add_speaker(conn, meeting.id, "Ola")
    read_by_0_3_1(conn, meeting.id, body, *rows)
    conn.execute("UPDATE action_item_runs SET words = 3")
    conn.execute("UPDATE action_items SET read_from = char(10) || task")
    return conn, meeting.id


def test_an_edit_after_the_update_keeps_the_indented_points(tmp_path, monkeypatch):
    body = "## Action items\n- Send the offer\n**Next steps:**\n  - Book the room\n  - Call Berg"
    rows = [("Send the offer", None, None, 0), ("Book the room", None, None, 0), ("Call Berg", None, None, 1)]
    conn, meeting_id = older_meeting(tmp_path, monkeypatch, body, *rows)
    assert store.backfill_action_items(conn) == 1
    store.rewrite_summary(conn, store.latest_summary(conn, meeting_id), f"{body}\n\n## Notes\nThanks")
    assert [(i.task, i.owner, i.due_text, i.done) for i in items(conn, meeting_id) if i.in_summary] == rows
    conn.close()


BOTH = "## Action items\n### Kari\nTo-dos:\n- Read the draft\n### Ola\nTo-dos:\n- Read the draft"


def test_the_same_line_under_two_people_is_left_when_one_was_deleted(tmp_path, monkeypatch):
    # 0.4.0 read both without an owner, so it can't be told whose is left.
    conn, meeting_id = older_meeting(tmp_path, monkeypatch, BOTH, ("Read the draft", None, None, 1))
    store.backfill_action_items(conn)
    assert [(i.task, i.owner, i.done) for i in items(conn, meeting_id)] == [("Read the draft", None, True)]
    conn.close()


def test_the_same_line_under_two_people_gets_both_of_them(tmp_path, monkeypatch):
    rows = ("Read the draft", None, None, 1), ("Read the draft", None, None, 0)
    conn, meeting_id = older_meeting(tmp_path, monkeypatch, BOTH, *rows)
    assert store.backfill_action_items(conn) == 1
    assert {(i.owner, i.done) for i in items(conn, meeting_id)} == {("Kari", True), ("Ola", False)}
    conn.close()


@pytest.mark.parametrize("lines, found", [
    # The points of one group are further in than those of the one before it.
    ("### Kari\n- Book the room\n### Ola\n  - Call Berg\n  - Send it",
     [("Book the room", "Kari"), ("Call Berg", "Ola"), ("Send it", "Ola")]),
    ("**Kari**\n* Book the room\n**Ola**\n    * Call Berg\n        * He is back on Monday\n    * Send it",
     [("Book the room", "Kari"), ("Call Berg", "Ola"), ("Send it", "Ola")]),
    # The other way round, a point under a task is no task.
    ("### Kari\n  - Book the room\n### Ola\n- Call Berg\n  - He is back on Monday",
     [("Book the room", "Kari"), ("Call Berg", "Ola")]),
    ("  **Kari**\n  - Book the room\n  **Ola**\n- Call Berg\n  - He is back on Monday",
     [("Book the room", "Kari"), ("Call Berg", "Ola")]),
    ("### Kari\n  - Book the room\n### Ola\n- Call Berg\n\t- He is back on Monday",
     [("Book the room", "Kari"), ("Call Berg", "Ola")]),
    ("- Book the room\n### Ola\n\t- Call Berg\n\t\t- He is back on Monday",
     [("Book the room", None), ("Call Berg", "Ola")]),
    # The first point of a group can be further in than the next ones.
    ("- Book the room\n### Ola\n  - Call Berg\n- Send it\n  - By mail",
     [("Book the room", None), ("Call Berg", "Ola"), ("Send it", "Ola")]),
    # A bold line under a task is about that task.
    ("- Book the room\n  **Details**\n  - For ten people\n  - With a screen", [("Book the room", None)]),
    ("- Book the room\n\t**Details**\n\t\t- For ten people", [("Book the room", None)]),
    ("- Book the room\n  ### Details\n  - For ten people", [("Book the room", None)]),
    # In a numbered list it is the next task, which is not read as one, and not a group.
    ("1. Book the room\n2. **Call Berg**\n   - He is back on Monday\n3. Send it\n   - By mail",
     [("Book the room", None), ("Send it", "Call Berg")]),
    # But numbered names are groups.
    ("1. **Kari**\n   - Book the room\n2. **Ola**\n      - Call Berg\n        - He is back on Monday",
     [("Book the room", "Kari"), ("Call Berg", "Ola")]),
])
def test_each_group_has_an_indent_of_its_own(lines, found):
    assert tasks(f"## Action items\n{lines}") == found


INDENTED = (
    "## Action items\n### Kari\n  - Book the room\n### Ola\n- Call Berg\n  - He is back on Monday\n"
    "  - He has the key\n### Budget\n    - Read the draft\n    - Order chairs"
)


@pytest.mark.parametrize("version", [3, 5])
def test_an_older_meeting_keeps_its_items_and_gets_those_that_are_further_in(tmp_path, monkeypatch, version):
    then = [item.task for item in extract(INDENTED, DAY, KNOWN, version).items]
    assert then == ["Book the room", "Call Berg", "He is back on Monday", "He has the key"]
    # "Call Berg" was deleted. What was no task of its own is one of the person's now, ticked or not.
    left = ("Book the room", "Kari", None, 1), ("He is back on Monday", "Ola", None, 1), (
        "He has the key", "Ola", None, 0
    )
    conn, meeting_id = older_meeting(tmp_path, monkeypatch, INDENTED, *left)
    conn.execute("UPDATE action_item_runs SET words = ?", (version,))
    conn.execute("UPDATE action_items SET read_from = owner || char(10) || task")
    assert store.backfill_action_items(conn) == 1
    now = {*left, ("Read the draft", "Budget", None, 0), ("Order chairs", "Budget", None, 0)}
    assert {(i.task, i.owner, i.due_text, i.done) for i in items(conn, meeting_id)} == now
    assert store.backfill_action_items(conn) == 0
    conn.close()


def test_a_deleted_task_stays_out_of_an_export_beside_a_note_that_was_a_task(tmp_path, monkeypatch):
    # One was deleted, and a note is on the list that is not read as a task any more: as many as are read.
    left = ("Call Berg", "Ola", None, 0), ("He is back on Monday", "Ola", None, 0)
    body = INDENTED.partition("  - He has")[0]
    conn, meeting_id = older_meeting(tmp_path, monkeypatch, body, *left)
    conn.execute("UPDATE action_item_runs SET words = 5")
    conn.execute("UPDATE action_items SET read_from = owner || char(10) || task")
    assert store.backfill_action_items(conn) == 1
    latest = store.latest_summary(conn, meeting_id)
    assert len(extract(body, DAY, KNOWN).items) == len(left)
    assert [i.task for i in store.changed_action_items(conn, latest)] == [task for task, *_ in left]
    conn.close()

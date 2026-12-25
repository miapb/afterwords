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
def test_what_is_under_someone_stays_theirs(inner):
    group = f"### Kari\n- Book the room\n{inner}\n- Send it\n- Call Berg - Ola"
    assert tasks(f"## Action items\n{group}\n### Ola\n- Check it") == [
        ("Book the room", "Kari"), ("Send it", "Kari"), ("Call Berg", "Ola"), ("Check it", "Ola")
    ]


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
])
def test_the_list_ends_where_it_did(body):
    assert tasks(body) == [("Send it", None), ("Call Berg", None)]
    assert tasks(body) == [(item.task, item.owner) for item in extract(body, DAY, KNOWN, version=3).items]


@pytest.mark.parametrize("lines, is_hidden", [
    ("### Follow-up\n- Send it\n### Kari\n- Call Berg", True),
    ("### Kari\nTo-dos:\n- Send it\n### Follow-up\n- Call Berg", True),
    ("### Follow-up\nNone", True),
    # The list does not say these: the note, that Kari has nothing, and what the task is about.
    ("### Follow-up (after the holidays)\n- Send it", False),
    ("### Kari\n### Follow-up\n- Send it", False),
    ("### Budget\nTo-dos:\n- Send it - Kari - Friday\n- Call Berg", False),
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

"""A topic called "Follow-up", with remarks and no action items."""

import pytest

from fakes import make_deps
from meetingnotes import store
from meetingnotes.core.action_items import extract
from meetingnotes.db.connection import connect
from test_action_items import items
from test_summary_words import DAY, read_by_0_3_1

LIST = "## Action items\n- Send the offer - Ola - Friday\n"
REMARKS = "- The next meeting is in half an hour\n- Everyone gets an e-mail\n"


def tasks(body, version=4):
    return [item.task for item in extract(body, DAY, version=version).items]


@pytest.mark.parametrize("before, name", [
    ("### Budget", "### Follow-up"), ("### Budget", "### Follow up"), ("### 1. Budget", "### 2. Follow-up"),
    ("### Budget", "### Follow-up (next meeting)"), ("**Budget**", "**Follow-up**"),
    ("Budget:", "Follow-up:"), ("### Budsjett", "### Oppfølging"), ("### Budget", "### Uppföljning"),
    ("### Budget", "### Opfølgning"), ("#### Budget", "#### Follow-up"),
])
@pytest.mark.parametrize("over", ["## Topics", "## Temaer", "## Key points"])
def test_a_topic_called_follow_up_has_no_action_items(before, name, over):
    topics = f"{over}\n{before}\n- It is tight\n{name}\n{REMARKS}"
    for body in (f"{LIST}\n{topics}", f"{topics}\n{LIST}"):
        assert tasks(body) == ["Send the offer"]
        # And the summary goes on showing it.
        (section,) = extract(body, DAY).sections
        assert section[0].text == "## Action items"
        assert len(tasks(body, version=3)) == 3


@pytest.mark.parametrize("body", [
    # The only list.
    f"## Summary\nWe met.\n## Topics\n### Budget\n- It is tight\n### Follow-up\n{REMARKS}",
    f"## Follow-up\n{REMARKS}",
    f"{LIST}## Follow-up\n{REMARKS}",
    f"{LIST}### Follow-up\n{REMARKS}",
    # What is to be done about one topic.
    f"{LIST}## Topics\n### Budget\n- It is tight\n#### Follow-up\n{REMARKS}",
    f"{LIST}## Topics\n### Budget\n- It is tight\n**Follow-up:**\n{REMARKS}",
    f"## Topics\n### Budget\n#### Action items\n- Send the offer\n### Follow-up\n{REMARKS}",
    # "Discussion" is the title.
    f"# Discussion\n{LIST}## Follow-up\n{REMARKS}",
    # Names that say what to do.
    f"{LIST}## Topics\n### Next steps\n{REMARKS}",
    f"{LIST}## Topics\n### Action items\n{REMARKS}",
    f"{LIST}## Next week\n### Follow-up\n{REMARKS}",
])
def test_other_lists_called_follow_up_are_read_as_before(body):
    found = extract(body, DAY)
    assert "Everyone gets an e-mail" in [item.task for item in found.items]
    assert [item.task for item in found.items] == tasks(body, version=3)


def test_the_topic_after_it_is_no_part_of_it():
    body = f"{LIST}## Topics\n### Follow-up\n{REMARKS}#### To-dos\n- Call Berg\n### Budget\n- It is tight"
    assert tasks(body) == ["Send the offer", "Call Berg"]


def test_an_older_meeting_keeps_what_the_person_has_seen_there(tmp_path, monkeypatch):
    conn = connect(make_deps(tmp_path, monkeypatch).db_path)
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api")
    body = f"{LIST}## Topics\n### Follow-up\n{REMARKS}"
    remark = "The next meeting is in half an hour"
    # The other remark was deleted, and stays away.
    read_by_0_3_1(conn, meeting.id, body, ("Send the offer", "Ola", "Friday", 0), (remark, None, None, 1))
    assert store.backfill_action_items(conn) == 1
    assert {(i.task, i.done) for i in items(conn, meeting.id)} == {("Send the offer", False), (remark, True)}
    summary = store.latest_summary(conn, meeting.id)
    assert store.listed_lines(conn, summary) == [(0, 2)]
    # A new summary has the remarks as text only.
    store.add_summary(conn, meeting.id, engine="e", model="m", template_id=None, body_markdown=body)
    assert {(i.task, i.done, i.in_summary) for i in items(conn, meeting.id)} == {
        ("Send the offer", False, True), (remark, True, False)
    }
    conn.close()

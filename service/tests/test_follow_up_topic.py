"""A topic called "Follow-up", with remarks and no action items."""

import pytest

from fakes import make_deps
from meetingnotes import store
from meetingnotes.core.action_items import extract, name_starts
from meetingnotes.db.connection import connect
from test_action_items import items
from test_summary_words import DAY, read_by_0_3_1

LIST = "## Action items\n- Send the offer - Ola - Friday\n"
REMARKS = "- The next meeting is in half an hour\n- Everyone gets an e-mail\n"


def tasks(body, version=4):
    return [item.task for item in extract(body, DAY, version=version).items]


TOPICS = f"## Topics\n### Budget\n- It is tight\n### Follow-up\n{REMARKS}"


@pytest.mark.parametrize("before, name", [
    ("### Budget", "### Follow-up"), ("### Budget", "### Follow up"), ("### 1. Budget", "### 2. Follow-up"),
    ("### Budget", "### Follow-up (next meeting)"), ("#### Budget", "#### Follow-up"),
    ("### Budsjett", "### Oppfølging"), ("### Budget", "### Uppföljning"), ("### Budget", "### Opfølgning"),
])
@pytest.mark.parametrize("over", ["## Topics", "## Temaer", "## Key points"])
def test_a_topic_called_follow_up_has_no_action_items(before, name, over):
    other, topic = f"{before}\n- It is tight\n", f"{name}\n{REMARKS}"
    for topics in (f"{over}\n{other}{topic}", f"{over}\n{topic}{other}"):
        for body in (f"{LIST}\n{topics}", f"{topics}\n{LIST}"):
            assert tasks(body) == ["Send the offer"]
            # And the summary goes on showing it.
            (section,) = extract(body, DAY).sections
            assert section[0].text == "## Action items"
            assert len(tasks(body, version=3)) == 3


def test_it_makes_no_difference_who_the_app_knows():
    remark = "Kari will be back next week"
    known = name_starts(["Kari"])
    assert extract(f"## Action items\n- {remark}", DAY, known).items[0].owner == "Kari"
    found = extract(f"{LIST}{TOPICS}- {remark}", DAY, known)
    assert [item.task for item in found.items] == ["Send the offer"]


@pytest.mark.parametrize("body", [
    # The only list.
    f"## Summary\nWe met.\n{TOPICS}",
    f"## Follow-up\n{REMARKS}",
    f"## Action items\n- None\n{TOPICS}",
    f"# Follow-up\n{TOPICS}",
    f"# Follow-up\n- Send the offer - Ola - Friday\n{TOPICS}",
    f"## Next steps\n- Next meeting on Friday\n{TOPICS}",
    f"{TOPICS}## Discussion\n### Travel\n- It was long\n### Follow-up\n{REMARKS}",
    # It is in another place.
    f"{LIST}## Follow-up\n{REMARKS}",
    f"{LIST}### Follow-up\n{REMARKS}",
    f"{LIST}## Next week\n### Budget\n- It is tight\n### Follow-up\n{REMARKS}",
    f"{LIST}## Topics\n### Follow-up\n{REMARKS}",
    # What is to be done about one topic.
    f"{LIST}## Topics\n### Budget\n- It is tight\n#### Follow-up\n{REMARKS}",
    f"{LIST}## Topics\n### Budget\n- It is tight\n**Follow-up:**\n{REMARKS}",
    f"{LIST}## Topics\n**Budget**\n- It is tight\n**Follow-up**\n{REMARKS}**Venue**\n- By the sea",
    f"{LIST}## Key points\n- It is tight\nFollow-up:\n{REMARKS}",
    f"{LIST}{TOPICS}### Venue\n- By the sea\n### Follow-up\n- Kari calls Berg",
    f"## Topics\n### Budget\n#### Action items\n- Send the offer - Ola - Friday\n### Follow-up\n{REMARKS}",
    # "Discussion" is the title.
    f"# Discussion\n## Summary\nWe met.\n{LIST}## Follow-up\n{REMARKS}",
    f"# Discussion\n## Summary\nWe met.\n{LIST}## Follow-up\n{REMARKS}# Next week\n{LIST}",
    # Names that say what to do.
    f"{LIST}## Topics\n### Budget\n- It is tight\n### Next steps\n{REMARKS}",
    f"{LIST}## Topics\n### Budget\n- It is tight\n### Action items\n{REMARKS}",
    # Something is written as a task.
    *(f"{LIST}{TOPICS}{task}" for task in (
        "- Call Berg - Kari - Friday", "- Call Berg - Kari", "- [ ] Call Berg",
        "- Call Berg – not stated – Monday", "#### Kari\n- Call Berg",
        "\n| Task | Owner |\n|---|---|\n| Call Berg | Kari |",
    )),
])
def test_other_lists_called_follow_up_are_read_as_before(body):
    found = extract(body, DAY)
    assert "Everyone gets an e-mail" in [item.task for item in found.items] and not found.remarks
    assert [item.task for item in found.items] == tasks(body, version=3)


def test_tasks_under_a_heading_of_their_own_are_a_list():
    body = f"{LIST}{TOPICS}#### To-dos\n- Call Berg\n### Venue\n- By the sea"
    assert tasks(body) == ["Send the offer", "Call Berg"]


@pytest.fixture
def conn(tmp_path, monkeypatch):
    conn = connect(make_deps(tmp_path, monkeypatch).db_path)
    yield conn
    conn.close()


@pytest.fixture
def meeting(conn):
    return store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api").id


def listed(conn, meeting):
    return [(i.task, i.owner, i.done, i.in_summary) for i in items(conn, meeting)]


def test_an_older_meeting_keeps_what_the_person_has_seen_there(conn, meeting):
    body = LIST + TOPICS
    remark = "The next meeting is in half an hour"
    # The other remark was deleted, and stays away.
    read_by_0_3_1(conn, meeting, body, ("Send the offer", "Ola", "Friday", 0), (remark, None, None, 1))
    assert store.backfill_action_items(conn) == 1
    seen = [("Send the offer", "Ola", False, True), (remark, None, True, True)]
    assert listed(conn, meeting) == seen
    summary = store.latest_summary(conn, meeting)
    assert store.listed_lines(conn, summary) == [(0, 2)]
    # Also after the summary is changed or made again.
    store.rewrite_summary(conn, summary, body + "## Notes\nThanks")
    assert listed(conn, meeting) == seen
    store.add_summary(conn, meeting, engine="e", model="m", template_id=None, body_markdown=body)
    assert listed(conn, meeting) == seen


@pytest.mark.parametrize("task", ["Call Berg - Ola - Monday", "Call Berg by Monday - Ola"])
def test_a_ticked_remark_with_the_words_of_a_task_is_not_that_task(conn, meeting, task):
    # The person deleted the task in the list and ticked the remark, and 0.3.1 kept only "Call Berg" of both.
    body = f"{LIST}- {task}\n{TOPICS}- Call Berg"
    read_by_0_3_1(conn, meeting, body, ("Send the offer", "Ola", "Friday", 0), ("Call Berg", None, None, 1))
    store.backfill_action_items(conn)
    seen = [("Send the offer", "Ola", False, True), ("Call Berg", None, True, True)]
    assert listed(conn, meeting) == seen
    store.rewrite_summary(conn, store.latest_summary(conn, meeting), body + "\n## Notes\nThanks")
    assert ("Call Berg", None, True, True) in listed(conn, meeting)
    assert not any(owner == "Ola" and done for _, owner, done, _ in listed(conn, meeting))


def test_an_older_meeting_gets_no_new_remarks(conn, meeting):
    # 0.4.0 did not know this heading, with a hyphen that does not break the line.
    body = LIST + TOPICS.replace("### Follow-up", "### Follow\N{NON-BREAKING HYPHEN}up")
    read_by_0_3_1(conn, meeting, body, ("Send the offer", "Ola", "Friday", 0))
    assert store.backfill_action_items(conn) == 1
    assert listed(conn, meeting) == [("Send the offer", "Ola", False, True)]


def add(conn, meeting, body):
    store.add_summary(conn, meeting, engine="e", model="m", template_id=None, body_markdown=body)


@pytest.mark.parametrize("before", ["Call Berg", "Call Berg - Kari - Monday"])
@pytest.mark.parametrize("is_topic_first", [True, False])
def test_a_task_that_a_remark_repeats_keeps_its_tick(conn, meeting, is_topic_first, before):
    add(conn, meeting, f"{LIST}- {before}\n{TOPICS}")
    conn.execute("UPDATE action_items SET done = 1 WHERE task = 'Call Berg'")
    task_list, topics = f"{LIST}- Call Berg\n", f"{TOPICS}- Call Berg\n"
    add(conn, meeting, topics + task_list if is_topic_first else task_list + topics)
    assert listed(conn, meeting) == [("Send the offer", "Ola", False, True), ("Call Berg", None, True, True)]


def test_a_ticked_task_that_is_gone_becomes_no_remark(conn, meeting):
    add(conn, meeting, f"{LIST}- Call Berg - Kari - Monday\n{TOPICS}")
    conn.execute("UPDATE action_items SET done = 1 WHERE task = 'Call Berg'")
    add(conn, meeting, f"{LIST}{TOPICS}- Call Berg")
    offer = ("Send the offer", "Ola", False, True)
    assert listed(conn, meeting) == [offer, ("Call Berg", "Kari", True, False)]

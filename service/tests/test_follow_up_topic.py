"""A topic called "Follow-up", with remarks and no action items."""

import time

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
    ("#### Budget", "#### Follow-up"),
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


@pytest.mark.parametrize("task", [
    "- Send the offer - not stated - not stated", "- [ ] Send the offer",
    "- Send the offer (owner: not stated, deadline: not stated)",
    "### Kari\n- Send the offer", "| Task |\n|---|\n| Send the offer |",
])
def test_the_list_has_tasks_when_they_are_written_so(task):
    assert tasks(f"## Action items\n{task}\n{TOPICS}") == ["Send the offer"]


def test_it_makes_no_difference_who_the_app_knows():
    remark = "Kari will be back next week"
    known = name_starts(["Kari"])
    assert extract(f"## Action items\n- {remark}", DAY, known).items[0].owner == "Kari"
    found = extract(f"{LIST}{TOPICS}- {remark}", DAY, known)
    assert [item.task for item in found.items] == ["Send the offer"]
    # Nor whether the summary has a list: nobody knows whether this one is all of it.
    assert len(extract(f"## Action items\n- Kari will send it\n{TOPICS}", DAY, known).items) == 3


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
    f"{LIST}# Discussion\n## Decisions\n- We go on\n## Follow-up\n{REMARKS}",
    # What is to be done about one topic.
    f"{LIST}## Topics\n### Budget\n- It is tight\n#### Follow-up\n{REMARKS}",
    f"{LIST}## Topics\n### Budget\n- It is tight\n**Follow-up:**\n{REMARKS}",
    f"{LIST}## Topics\n**Budget**\n- It is tight\n**Follow-up**\n{REMARKS}**Venue**\n- By the sea",
    f"{LIST}## Key points\n- It is tight\nFollow-up:\n{REMARKS}",
    f"{LIST}{TOPICS}### Venue\n- By the sea\n### Follow-up\n- Kari calls Berg",
    f"## Topics\n### Budget\n#### Action items\n- Send the offer - Ola - Friday\n### Follow-up\n{REMARKS}",
    # "Discussion" is the title.
    f"# Discussion\n## Summary\nWe met.\n{LIST}## Follow-up\n{REMARKS}",
    f"# Discussion\n## Budget\n- It is tight\n{LIST}## Follow-up\n{REMARKS}# Next week\n{LIST}",
    # Names that say what to do.
    f"{LIST}{TOPICS}".replace("### Follow-up", "### Follow-up (action items)"),
    f"{LIST}## Topics\n### Budget\n- It is tight\n### Next steps\n{REMARKS}",
    f"{LIST}## Topics\n### Budget\n- It is tight\n### Action items\n{REMARKS}",
    # Something is written as a task.
    *(f"{LIST}{TOPICS}{task}" for task in (
        "- Call Berg - Kari - Friday", "- Call Berg - Kari", "- Call Berg – not stated – Monday",
        "- Call Berg - not stated - not stated", "- Call Berg (owner: not stated, deadline: not stated)",
        "- Call Berg (Kari, Friday)", "- Call Berg (Kari, not stated)", "- Call Berg (Owner: Kari)",
        "- Call Berg (Deadline: Friday)", "- Call Berg (deadline: soon, owner: Kari)",
        "- Call Berg. Owner: Kari", "- Speaker 1: call Berg", "- Speaker 1 will call Berg",
        "- [ ] Call Berg", "- ☐ Call Berg", "#### To-dos\n- Call Berg", "#### Kari\n- Call Berg",
        "**Kari**\n- Call Berg", "\n| Task | Owner |\n|---|---|\n| Call Berg | Kari |",
        "\n|Task|\n|---|\n|Call Berg|",
        # Also when it is no item by itself.
        "- Call Berg\n  - Ask for the price - Kari - Friday", "- Call Berg\n  - [ ] Ask for the price",
        "- Call Berg\n  - Owner: Kari", "- Call Berg\n  - **Deadline:** Friday",
    )),
])
def test_other_lists_called_follow_up_are_read_as_before(body):
    found = extract(body, DAY)
    assert "Everyone gets an e-mail" in [item.task for item in found.items] and not found.remarks
    assert [item.task for item in found.items] == tasks(body, version=3)


@pytest.fixture
def conn(tmp_path, monkeypatch):
    conn = connect(make_deps(tmp_path, monkeypatch).db_path)
    yield conn
    conn.close()


@pytest.fixture
def meeting(conn):
    return store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api").id


def in_order(conn, meeting):
    return conn.execute(
        "SELECT * FROM action_items WHERE meeting_id = ? AND in_summary = 1 ORDER BY position", (meeting,)
    ).fetchall()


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


@pytest.mark.parametrize("line", ["Call Berg - Kari - Monday", "Call Berg - not stated - Monday"])
@pytest.mark.parametrize("is_old", [True, False])
def test_a_ticked_task_that_a_remark_repeats_can_be_changed(conn, meeting, line, is_old):
    body = f"{LIST}- Call Berg\n{TOPICS}- Call Berg\n"
    if is_old:
        rows = ("Call Berg", None, None, 1), ("Call Berg", None, None, 0)
        read_by_0_3_1(conn, meeting, body, ("Send the offer", "Ola", "Friday", 0), *rows)
        store.backfill_action_items(conn)
    else:
        add(conn, meeting, body)
        conn.execute("UPDATE action_items SET done = 1 WHERE task = 'Call Berg'")
    first, ticked, *remark = in_order(conn, meeting)
    assert ticked["done"] and len(remark) == is_old
    summary = store.latest_summary(conn, meeting)
    store.rewrite_summary(conn, summary, body.replace("- Call Berg\n", f"- {line}\n", 1))
    now = in_order(conn, meeting)
    assert [row["id"] for row in now] == [first["id"], ticked["id"], *(row["id"] for row in remark)]
    assert now[1]["done"] and now[1]["due_text"] == "Monday"
    assert [row["done"] for row in now[2:]] == [0] * is_old


@pytest.mark.parametrize("is_topic_first", [True, False])
def test_the_one_of_two_that_was_not_deleted_is_the_task_of_the_list(conn, meeting, is_topic_first):
    # 0.3.1 did not keep which of the two lines the item is of.
    task_list, topics = f"{LIST}- Call Berg\n", f"{TOPICS}- Call Berg\n"
    body = topics + task_list if is_topic_first else task_list + topics
    offer = ("Send the offer", "Ola", "Friday", 0)
    read_by_0_3_1(conn, meeting, body, offer, ("Call Berg", None, None, 1))
    store.backfill_action_items(conn)
    changed = body.replace(task_list, f"{LIST}- Call Berg - Kari - Monday\n")
    store.rewrite_summary(conn, store.latest_summary(conn, meeting), changed)
    offer = ("Send the offer", "Ola", False, True)
    assert sorted(listed(conn, meeting)) == [("Call Berg", "Kari", True, True), offer]


def test_an_item_stays_when_its_list_turns_out_to_be_a_topic(conn, meeting):
    # The first list has nothing written as a task, so what is under "Follow-up" may be the tasks.
    body = f"## Action items\n- Send the offer\n{TOPICS}"
    add(conn, meeting, body)
    before = listed(conn, meeting)
    assert len(before) == 3
    summary = store.latest_summary(conn, meeting)
    store.rewrite_summary(conn, summary, body.replace("Send the offer", "Send the offer - Ola"))
    assert [i.task for i in items(conn, meeting)][1:] == [task for task, *_ in before][1:]
    store.rewrite_summary(conn, store.latest_summary(conn, meeting), body)
    assert listed(conn, meeting) == before


def test_the_list_can_get_another_heading(conn, meeting):
    add(conn, meeting, f"{TOPICS}- Send the report")
    conn.execute("UPDATE action_items SET done = 1 WHERE task = 'Send the report'")
    add(conn, meeting, "## Action items\n- Send a report")
    assert ("Send a report", None, True, True) in listed(conn, meeting)


def test_a_remark_that_is_there_twice_takes_no_ticked_task(conn, meeting):
    body = f"{LIST}- Call Berg - Kari - Monday\n{TOPICS}- Call Berg\n"
    rows = ("Call Berg", "Kari", "Monday", 1), ("Call Berg", None, None, 0)
    read_by_0_3_1(conn, meeting, body, ("Send the offer", "Ola", "Friday", 0), *rows)
    store.backfill_action_items(conn)
    summary = store.latest_summary(conn, meeting)
    store.rewrite_summary(conn, summary, f"{LIST}{TOPICS}" + "- Call Berg\n" * 3)
    assert listed(conn, meeting) == [
        ("Send the offer", "Ola", False, True),
        ("Call Berg", None, False, True),
        ("Call Berg", "Kari", True, False),
    ]


def test_a_long_line_is_read_in_no_time():
    body = f"{LIST}{TOPICS}- Everyone" + " " * 50_000 + "gets an e-mail" + "(" * 50_000
    start = time.perf_counter()
    assert tasks(body) == ["Send the offer"]
    assert time.perf_counter() - start < 5

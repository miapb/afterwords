"""An action item that the person deleted stays away while they edit other lines of the summary."""

import pytest

from fakes import make_deps
from meetingnotes import store
from meetingnotes.db.connection import connect
from meetingnotes.models import ME_LABEL, ActionItem, Segment
from test_api import client_for

EMAIL = """Intro.

## Action items
- Read the e-mail - Ida - Friday
- Read the e-mail - Ola - Monday
- Call Berg"""


@pytest.fixture
def conn(tmp_path, monkeypatch):
    conn = connect(make_deps(tmp_path, monkeypatch).db_path)
    yield conn
    conn.close()


@pytest.fixture
def meeting(conn) -> int:
    return store.create_notes_meeting(
        conn, title="Sync", space="work", engine="claude_api", started_at="2026-12-17T12:00:00+00:00"
    ).id


def write(conn, meeting: int, body: str) -> None:
    store.add_summary(
        conn, meeting, engine="claude_api", model="claude-opus-4-8", template_id=None, body_markdown=body
    )


def edit(conn, meeting: int, body: str) -> None:
    """As the page saves it: the first edit is a new version, the next ones change that."""
    latest = store.latest_summary(conn, meeting)
    if latest.engine == store.EDITED_ENGINE:
        store.rewrite_summary(conn, latest, body)
    else:
        store.add_summary(
            conn, meeting, engine=store.EDITED_ENGINE, model="", template_id=None, body_markdown=body
        )


def items(conn, meeting: int) -> list[ActionItem]:
    listed = store.list_action_items(conn, meeting_id=meeting)
    return sorted(listed, key=lambda item: (item.position, item.id))


def shown(conn, meeting: int) -> list[str]:
    return [
        " - ".join(filter(None, (item.task, item.owner, item.due_text))) + " [x]" * item.done
        for item in items(conn, meeting)
    ]


def delete(conn, meeting: int, *places: int) -> None:
    listed = items(conn, meeting)
    for place in places:
        assert store.delete_action_item(conn, meeting, listed[place].id)


def test_a_deleted_item_stays_away_when_other_lines_are_edited(conn, meeting):
    write(conn, meeting, EMAIL)
    delete(conn, meeting, 1)
    left = ["Read the e-mail - Ida - Friday", "Call Berg"]
    for body in (
        EMAIL.replace("Intro.", "A better intro."),
        EMAIL.replace("Intro.", "The best intro."),
        EMAIL.replace("## Action items\n", "## Action items\n- Book the room\n"),
        EMAIL.replace("## Action items\n", "## Next steps\n### This week\n"),
    ):
        edit(conn, meeting, body)
        assert shown(conn, meeting) == ["Book the room"] * ("Book" in body) + left


@pytest.mark.parametrize("line", [
    "Read the e-mail - Ola - Friday",
    "Answer the e-mail - Ola - Monday",
    "Read the e-mail - Kari - Monday",
    "Read the E-mail! - Ola - Monday",
])
def test_it_comes_back_when_its_own_line_is_changed(conn, meeting, line):
    write(conn, meeting, EMAIL)
    delete(conn, meeting, 1)
    edit(conn, meeting, EMAIL.replace("Read the e-mail - Ola - Monday", line))
    assert shown(conn, meeting) == ["Read the e-mail - Ida - Friday", line, "Call Berg"]
    # It is an item like the others now, also with its first words.
    edit(conn, meeting, EMAIL)
    assert shown(conn, meeting)[1] == "Read the e-mail - Ola - Monday"


def test_it_comes_back_when_its_line_is_taken_away_and_written_again(conn, meeting):
    write(conn, meeting, EMAIL)
    delete(conn, meeting, 1)
    edit(conn, meeting, EMAIL.replace("- Read the e-mail - Ola - Monday\n", ""))
    assert len(items(conn, meeting)) == 2
    edit(conn, meeting, EMAIL)
    assert len(items(conn, meeting)) == 3


def test_the_only_line_comes_back_when_it_is_written_again(conn, meeting):
    body = "## Action items\n- Call Berg"
    write(conn, meeting, body)
    delete(conn, meeting, 0)
    edit(conn, meeting, "## Action items\n")
    edit(conn, meeting, body)
    assert shown(conn, meeting) == ["Call Berg"]


@pytest.mark.parametrize("edited_before", [False, True])
def test_it_comes_back_when_the_summary_is_made_again(conn, meeting, edited_before):
    write(conn, meeting, EMAIL)
    delete(conn, meeting, 1)
    if edited_before:
        edit(conn, meeting, EMAIL.replace("Intro.", "A better intro."))
    write(conn, meeting, EMAIL)
    assert len(items(conn, meeting)) == 3
    # And then it is like the others.
    edit(conn, meeting, EMAIL.replace("Intro.", "A better intro."))
    assert len(items(conn, meeting)) == 3


@pytest.mark.parametrize("ticked", [False, True])
@pytest.mark.parametrize("place", [0, 1])
def test_a_line_that_is_there_twice_gives_one_item(conn, meeting, place, ticked):
    body = "Intro.\n\n## Action items\n- Order the cake - Ida\n- Order the cake - Ida\n- Call Berg"
    write(conn, meeting, body)
    if ticked:
        store.update_action_item(conn, meeting, items(conn, meeting)[1 - place].id, done=True)
    delete(conn, meeting, place)
    left = ["Order the cake - Ida" + " [x]" * ticked, "Call Berg"]
    for text in (body.replace("Intro.", "More."), body):
        edit(conn, meeting, text)
        assert shown(conn, meeting) == left
    # The other one of the two lines goes away: the item that is left is that of the last line.
    once = body.replace("- Order the cake - Ida\n", "", 1)
    edit(conn, meeting, once)
    assert shown(conn, meeting) == left
    # A second line with these words is a new one now.
    edit(conn, meeting, body)
    assert sorted(shown(conn, meeting)) == sorted([*left, "Order the cake - Ida"])


@pytest.mark.parametrize("again", [write, edit])
def test_a_tick_does_not_go_to_the_one_whose_item_was_deleted(conn, meeting, again):
    write(conn, meeting, EMAIL)
    store.update_action_item(conn, meeting, items(conn, meeting)[0].id, done=True)
    delete(conn, meeting, 1)
    again(conn, meeting, "Intro.\n\n## Action items\n- Read the e-mail - Ola - Monday\n- Call Berg")
    new = [] if again is edit else ["Read the e-mail - Ola - Monday"]
    assert shown(conn, meeting) == [*new, "Call Berg", "Read the e-mail - Ida - Friday [x]"]


def test_a_new_heading_over_the_group_is_another_line(conn, meeting):
    body = "## Action items\n### Ida\n- Read the e-mail\n### Ola\n- Read the e-mail\n- Call Berg"
    write(conn, meeting, body)
    delete(conn, meeting, 1)
    left = shown(conn, meeting)
    assert left == ["Read the e-mail - Ida", "Call Berg - Ola"]
    edit(conn, meeting, body.replace("Ola", "Ola Berg"))
    assert shown(conn, meeting) == ["Read the e-mail - Ida", "Call Berg - Ola Berg"]
    edit(conn, meeting, body.replace("Ida", "Ida Lund"))
    assert shown(conn, meeting) == ["Read the e-mail - Ida Lund", "Call Berg - Ola"]


def test_it_stays_away_while_the_heading_is_typed(conn, meeting):
    write(conn, meeting, EMAIL)
    delete(conn, meeting, 1)
    left = shown(conn, meeting)
    for typed in ("", "Act", "A"):
        edit(conn, meeting, EMAIL.replace("Action items", typed))
        assert shown(conn, meeting) == []
    edit(conn, meeting, EMAIL.replace("Action items", "Actions"))
    assert shown(conn, meeting) == left


@pytest.mark.parametrize("other", ["Kitchen", "What must be done"])
def test_it_stays_away_while_another_section_is_read(conn, meeting, other):
    body = f"{EMAIL}\n\n## {other}\n- Bake the cake - Ida - not stated"
    write(conn, meeting, body)
    delete(conn, meeting, 1)
    left = shown(conn, meeting)
    for typed in ("Act", "A"):
        edit(conn, meeting, body.replace("Action items", typed))
        assert shown(conn, meeting) == ["Bake the cake - Ida"]
    edit(conn, meeting, body)
    assert shown(conn, meeting) == left


def test_a_row_of_a_table_stays_away_when_the_head_or_another_row_is_edited(conn, meeting):
    body = (
        "## Action items\n| Task | Owner | Deadline |\n|---|---|---|\n| Read the e-mail | Ida | Friday |\n"
        "| Read the e-mail | Ola | Monday |\n| Call Berg | Ola | Monday |"
    )
    write(conn, meeting, body)
    delete(conn, meeting, 1)
    for text in (body.replace("Call Berg", "Call Lund"), body.replace("Deadline", "Due")):
        edit(conn, meeting, text)
        call = "Lund" if "Lund" in text else "Berg"
        assert shown(conn, meeting) == ["Read the e-mail - Ida - Friday", f"Call {call} - Ola - Monday"]


def test_it_stays_away_when_a_speaker_got_a_name(conn, meeting):
    store.replace_segments(conn, meeting, [
        Segment(0, 900, "Hello.", "mic", ME_LABEL), Segment(900, 1800, "Hello.", "system", "Speaker 1"),
    ])
    body = "Intro.\n\n## Action items\n- Read the e-mail - Speaker 1\n- Call Berg - Speaker 1"
    write(conn, meeting, body)
    delete(conn, meeting, 0)
    store.rename_speaker(conn, meeting, "Speaker 1", "Kari")
    # The page shows the summary with the name in it, so that is what it saves.
    named = body.replace("Speaker 1", "Kari")
    for text in (named.replace("Intro.", "More."), named):
        edit(conn, meeting, text)
        assert shown(conn, meeting) == ["Call Berg - Kari"]


def test_one_that_was_changed_or_ticked_first_stays_away_too(conn, meeting):
    write(conn, meeting, EMAIL)
    ida, ola, _ = items(conn, meeting)
    store.update_action_item(conn, meeting, ida.id, done=True)
    store.update_action_item(conn, meeting, ola.id, task="Print the e-mail", owner="Kari", due_text=None)
    delete(conn, meeting, 0, 1)
    edit(conn, meeting, EMAIL.replace("Intro.", "More."))
    assert shown(conn, meeting) == ["Call Berg"]


def test_one_that_was_written_by_hand_or_is_no_longer_in_the_summary_is_only_deleted(conn, meeting):
    write(conn, meeting, EMAIL)
    store.update_action_item(conn, meeting, items(conn, meeting)[2].id, done=True)
    store.add_action_item(conn, meeting, task="Water the plants")
    write(conn, meeting, EMAIL.replace("\n- Call Berg", ""))
    delete(conn, meeting, 2, 3)
    assert len(items(conn, meeting)) == 2
    edit(conn, meeting, EMAIL + "\n- Water the plants")
    assert shown(conn, meeting)[2:] == ["Call Berg", "Water the plants"]


def test_the_summary_leaves_its_line_out_as_before_the_edit(conn, meeting):
    write(conn, meeting, EMAIL)
    before = store.listed_lines(conn, store.latest_summary(conn, meeting))
    delete(conn, meeting, 1)
    edit(conn, meeting, EMAIL.replace("Intro.", "More."))
    latest = store.latest_summary(conn, meeting)
    assert before and store.listed_lines(conn, latest) == before
    # What is copied and exported has the items as the list has them.
    changed = store.changed_action_items(conn, latest)
    assert [item.task for item in changed] == ["Read the e-mail", "Call Berg"]


@pytest.mark.parametrize("under, owner", [("### Kari", "Kari"), ("### Budget", "Budget")])
def test_a_line_that_is_moved_to_someone_else_is_theirs(conn, meeting, under, owner):
    body = f"## Action items\n### Ola\n- Call Berg\n- Send the offer\n{under}\n- Book the room"
    offer, room = "Send the offer - Ola", f"Book the room - {owner}"
    write(conn, meeting, body)
    delete(conn, meeting, 0)
    edit(conn, meeting, body.replace("- Call Berg\n", "") + "\n- Call Berg")
    assert shown(conn, meeting) == [offer, room, f"Call Berg - {owner}"]


@pytest.mark.parametrize("own_lines", [(0, 1), (1, 0)])
@pytest.mark.parametrize("by_hand", [False, True])
def test_a_new_summary_gives_the_tick_to_the_same_line(conn, meeting, own_lines, by_hand):
    """One of two equal items is deleted, and in the next summary the other line is someone else's."""
    write(conn, meeting, "## Action items\n- Order the cake - Ida\n- Order the cake - Ida\n- Call Berg")
    away, left = own_lines
    change = {"due_text": "Friday"} if by_hand else {"done": True}
    store.update_action_item(conn, meeting, items(conn, meeting)[left].id, **change)
    delete(conn, meeting, away)
    lines = ["", ""]
    lines[away], lines[left] = "- Order the cake - Ida", "- Order the cake - Ola"
    write(conn, meeting, "## Action items\n" + "\n".join(lines) + "\n- Call Berg")
    ida = "Order the cake - Ida" + (" - Friday" if by_hand else " [x]")
    wanted = ["", "", "Call Berg"]
    wanted[away], wanted[left] = ida, "Order the cake - Ola"
    assert shown(conn, meeting) == wanted


@pytest.mark.parametrize("now", ["Send report - Kari - Friday", "Send the report - Kari - Friday"])
def test_a_tick_stays_when_one_in_almost_the_same_words_was_deleted(conn, meeting, now):
    lines = "- Send the report - Kari - Friday\n- Send a report - Kari - Friday"
    write(conn, meeting, f"## Action items\n{lines}")
    store.update_action_item(conn, meeting, items(conn, meeting)[0].id, done=True)
    delete(conn, meeting, 1)
    write(conn, meeting, f"## Action items\n- {now}")
    assert shown(conn, meeting) == [f"{now} [x]"]


def test_a_tick_stays_when_those_of_two_people_were_deleted(conn, meeting):
    said = [("the", "Kari"), ("a", "Kari"), ("a", "Ola")]
    lines = "\n".join(f"- Send {word} report - {who} - Friday" for word, who in said)
    write(conn, meeting, f"## Action items\n{lines}")
    store.update_action_item(conn, meeting, items(conn, meeting)[0].id, done=True)
    delete(conn, meeting, 1, 2)
    write(conn, meeting, "## Action items\n- Send report - Kari - Friday\n- Send report - Ola - Friday")
    assert shown(conn, meeting) == ["Send report - Kari - Friday [x]", "Send report - Ola - Friday"]


def test_a_name_with_another_hyphen_is_the_same(conn, meeting):
    store.replace_segments(conn, meeting, [
        Segment(0, 900, "Hello.", "mic", ME_LABEL), Segment(900, 1800, "Hello.", "system", "Speaker 1"),
    ])
    body = "Intro.\n\n## Action items\n- Read the e-mail - Speaker 1\n- Call Berg"
    write(conn, meeting, body)
    delete(conn, meeting, 0)
    store.rename_speaker(conn, meeting, "Speaker 1", "Anne\u2011Marie")
    for name in ("Anne\u2011Marie", "Anne-Marie"):
        edit(conn, meeting, body.replace("Speaker 1", name).replace("Intro.", "More."))
        assert shown(conn, meeting) == ["Call Berg"]


def test_nothing_is_kept_of_a_meeting_that_is_deleted(conn, meeting):
    write(conn, meeting, EMAIL)
    delete(conn, meeting, 0, 1)
    assert conn.execute("SELECT COUNT(*) FROM deleted_action_items").fetchone()[0] == 2
    store.delete_meeting(conn, meeting)
    assert conn.execute("SELECT COUNT(*) FROM deleted_action_items").fetchone()[0] == 0


def test_the_page_keeps_it_away(tmp_path, monkeypatch):
    deps = make_deps(tmp_path, monkeypatch)
    conn = connect(deps.db_path)
    meeting = store.create_notes_meeting(conn, title="Sync", space="work", engine="claude_api").id
    write(conn, meeting, EMAIL)
    conn.close()
    with client_for(deps) as client:
        url = f"/meetings/{meeting}"
        item = client.get("/action-items").json()[1]
        assert client.delete(f"{url}/action-items/{item['id']}").status_code == 204
        for intro in ("More.", "Even more."):
            base = client.get(f"{url}/summary").json()["id"]
            body = EMAIL.replace("Intro.", intro)
            saved = client.put(f"{url}/summary", json={"base_id": base, "body_markdown": body})
            assert saved.status_code == 200
            assert len(client.get("/action-items").json()) == 2

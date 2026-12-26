"""The hyphens "‐" and "‑" in a summary, which look like "-" and which some models write."""

from datetime import date

import pytest

from fakes import make_deps
from meetingnotes import store
from meetingnotes.core.action_items import extract, name_starts
from meetingnotes.core.decisions import extract as decisions
from meetingnotes.core.speaker_names import SpeakerNames
from meetingnotes.db.connection import connect
from meetingnotes.models import Segment
from test_action_items import items, left_out
from test_summary_words import listed, read_by_0_3_1

DAY = date(2026, 12, 17)
DUE = date(2026, 12, 18)
HYPHENS = ("-", "\u2010", "\u2011")


def written(text, hyphen):
    """The text with this hyphen inside its words, and not between the parts of a line."""
    return text.replace("=", hyphen)


@pytest.mark.parametrize("hyphen", HYPHENS)
@pytest.mark.parametrize("line, people", [
    ("- Send the offer - Anne=Marie - 2026=12=18", ()),
    ("- Send the offer – Anne=Marie – by 2026=12=18", ()),
    ("- Send the offer (Owner: Anne=Marie, Deadline: 2026=12=18)", ()),
    ("### Anne=Marie\n- Send the offer - 2026=12=18", ()),
    ("| Task | Owner | Deadline |\n|---|---|---|\n| Send the offer | Anne=Marie | 2026=12=18 |", ()),
    # Those that need someone the app knows.
    ("- Anne=Marie: Send the offer - 2026=12=18", ("Anne-Marie Berg",)),
    ("- Send the offer - 2026=12=18 - Anne=Marie", ("Anne\u2011Marie",)),
])
def test_an_owner_and_a_day_with_any_hyphen(line, people, hyphen):
    found = extract(f"## Action items\n{written(line, hyphen)}", DAY, name_starts(people))
    (item,) = found.items
    assert (item.task, item.owner, item.due.date) == ("Send the offer", "Anne-Marie", DUE)
    assert left_out(found) == [(0, line.count("\n") + 2)]


@pytest.mark.parametrize("hyphen", HYPHENS)
def test_a_heading_a_sentence_and_a_deadline_with_any_hyphen(hyphen):
    for name in ("## To=dos", "## Follow=up", "**Follow=up**", "To=dos:"):
        assert len(extract(written(f"{name}\n- Call Kari", hyphen), DAY).items) == 1, name
    assert extract(written("## Action items\n- No follow=ups were agreed.", hyphen), DAY).items == []
    span = written("## Action items\n- Book it 2026=12=18 - 2026=12=20 - Kari", hyphen)
    (span,) = extract(span, DAY, frozenset({"Kari"})).items
    assert (span.task, span.owner) == ("Book it 2026-12-18 - 2026-12-20", "Kari")


@pytest.mark.parametrize("hyphen", HYPHENS)
def test_a_decision_and_a_range_of_speakers_with_any_hyphen(hyphen):
    text = written("The follow=up is on 2026=12=18", hyphen)
    (decision,) = decisions(f"## Decisions\n- {text}")
    # As the model wrote it, and the same decision whatever the hyphen.
    assert decision.text == text and decision.key == "the follow up is on 2026 12 18"
    assert SpeakerNames({"Speaker 1": "Kari"}).in_text(f"Speaker 1{hyphen}3") == f"Speaker 1{hyphen}3"


def older_meeting(tmp_path, monkeypatch, line, *rows):
    """A meeting whose summary has this line, with the items that 0.4.0 made of it."""
    conn = connect(make_deps(tmp_path, monkeypatch).db_path)
    meeting = store.create_notes_meeting(
        conn, title="Sync", space="work", engine="claude_api", started_at="2026-12-17T12:00:00+00:00"
    )
    store.add_speaker(conn, meeting.id, "Kari")
    read_by_0_3_1(conn, meeting.id, f"## Action items\n- {line}", *rows)
    conn.execute("UPDATE action_item_runs SET words = 3")
    conn.execute("UPDATE action_items SET read_from = ?", (f"\n{line}",))
    return conn, meeting.id


@pytest.mark.parametrize("line, was, owner", [
    # Without a day in it, the whole line was the task.
    ("Send the offer - 2026=12=18", ("Send the offer - 2026=12=18", None, None), None),
    ("Send it (not stated, 2026=12=18)", ("Send it (not stated, 2026=12=18)", None, None), None),
    ("Send the offer - 2026=12=18 - Kari", ("Send the offer - 2026=12=18", "Kari", None), "Kari"),
    # Read with Kari known.
    ("Kari - Send the offer - 2026=12=18", ("Send the offer", "Kari", "2026=12=18"), "Kari"),
    ("Kari: Send the offer - 2026=12=18", ("Send the offer - 2026=12=18", "Kari", None), "Kari"),
])
@pytest.mark.parametrize("done", [0, 1])
def test_a_line_that_was_read_without_its_day_gets_it(tmp_path, monkeypatch, line, was, owner, done):
    line, *was = (part and written(part, "\u2011") for part in (line, *was))
    conn, meeting_id = older_meeting(tmp_path, monkeypatch, line, (*was, done))
    assert store.backfill_action_items(conn) == 1
    (item,) = items(conn, meeting_id)
    assert (item.owner, item.due_date) == (owner, "2026-12-18")
    assert item.task in ("Send the offer", "Send it")
    assert item.done == bool(done) and listed(conn, meeting_id) == ["## Action items", f"- {line}"]
    conn.close()


def test_a_deleted_line_with_another_hyphen_stays_away(tmp_path, monkeypatch):
    line = written("Send the offer - 2026=12=18", "\u2011")
    conn, meeting_id = older_meeting(tmp_path, monkeypatch, line)
    assert store.backfill_action_items(conn) == 1 and items(conn, meeting_id) == []
    conn.close()


def test_an_item_stays_when_its_line_is_under_another_heading_now(tmp_path, monkeypatch):
    # "Follow-up" is a heading of its own for the app, so the lines under Kari are not among the action items.
    line = "not stated - Send the offer - Friday"
    conn, meeting_id = older_meeting(
        tmp_path, monkeypatch, f"Call Berg\n### Follow\u2011up\n- Book the room\n### Kari\n- {line}",
        ("Call Berg", None, None, 1), ("Book the room", None, None, 1), ("not stated", "Kari", "Friday", 0),
    )
    conn.execute("UPDATE action_items SET read_from = ? WHERE NOT done", (f"Kari\n{line}",))
    store.backfill_action_items(conn)
    (item,) = (item for item in items(conn, meeting_id) if not item.done)
    assert (item.task, item.owner, item.due_text) == ("not stated", "Kari", "Friday")
    conn.close()


@pytest.mark.parametrize("name", ["Kari", "Anne\u2011Marie"])
def test_a_deleted_line_that_only_someone_the_app_knew_made_an_item_stays_away(tmp_path, monkeypatch, name):
    line = f"Send the offer ({name}, Friday)"
    conn, meeting_id = older_meeting(tmp_path, monkeypatch, f"Call Berg\n\n{line}")
    if name != "Kari":
        store.add_speaker(conn, meeting_id, name)
    alone = f"## Action items\n{line}"
    assert len(extract(alone, DAY, name_starts([name])).items) == 1
    assert extract(alone, DAY, version=3).items == []
    assert store.backfill_action_items(conn) == 1 and items(conn, meeting_id) == []
    conn.close()


def test_a_line_under_a_heading_with_another_hyphen_is_found_again(tmp_path, monkeypatch):
    # 0.4.0 did not know the heading, so the item is one that is kept from an earlier summary.
    line = written("Send the offer - 2026=12=18", "\u2011")
    conn, meeting_id = older_meeting(
        tmp_path, monkeypatch, f"Call Berg\n## To\u2011dos\n- {line}",
        ("Call Berg", None, None, 0), (line, None, None, 1),
    )
    conn.execute("UPDATE action_items SET read_from = ?, in_summary = 0 WHERE done", (f"\n{line}",))
    conn.execute("UPDATE action_items SET read_from = ? WHERE NOT done", ("\nCall Berg",))
    assert store.backfill_action_items(conn) == 1
    assert [(i.task, i.due_date, i.done, i.in_summary) for i in items(conn, meeting_id)] == [
        ("Call Berg", None, False, True), ("Send the offer", "2026-12-18", True, True)
    ]
    conn.close()


@pytest.mark.parametrize("lines", [["Ola", "Kari"], ["Kari", "Ola"]])
def test_the_tick_stays_with_its_own_person_under_a_heading_with_another_hyphen(tmp_path, monkeypatch, lines):
    # Kari's was ticked before the summary was made again, with a heading that 0.4.0 did not know.
    body = "\n".join(f"- Review the draft - {name} - Friday" for name in lines)
    conn, meeting_id = older_meeting(
        tmp_path, monkeypatch, f"Call Berg\n## To\u2011dos\n{body}",
        ("Call Berg", None, None, 0), ("Review the draft", "Kari", "Friday", 1),
    )
    line = "\nReview the draft - Kari - Friday"
    conn.execute("UPDATE action_items SET read_from = ?, in_summary = 0 WHERE done", (line,))
    conn.execute("UPDATE action_items SET read_from = ? WHERE NOT done", ("\nCall Berg",))
    assert store.backfill_action_items(conn) == 1
    assert {(i.owner, i.done, i.in_summary) for i in items(conn, meeting_id)} == {
        (None, False, True), ("Ola", False, True), ("Kari", True, True)
    }
    conn.close()


@pytest.mark.parametrize("version", [1, 3])
@pytest.mark.parametrize("line, new", [
    ("Testing - de Vries - Monday", "Testing - de Vries"), ("Testing - not stated", "Testing - not stated"),
])
def test_a_tick_does_not_go_to_a_new_line_when_another_item_had_the_same_task(
    tmp_path, monkeypatch, line, new, version
):
    # Kari's was ticked in the summary before, where Ola had the same task. Nobody de Vries is known.
    conn, meeting_id = older_meeting(
        tmp_path, monkeypatch, f"Testing - Ola - Friday\n## To\u2011dos\n- {line}",
        ("Testing", "Ola", "Friday", 0), ("Testing", "Kari", "Friday", 1),
    )
    conn.execute("UPDATE action_items SET read_from = '\nTesting - ' || owner || ' - Friday'")
    conn.execute("UPDATE action_items SET in_summary = 0 WHERE done")
    if version == 1:
        conn.execute("UPDATE action_items SET read_from = NULL")
        conn.execute("UPDATE action_item_runs SET words = 1")
    assert store.backfill_action_items(conn) == 1
    assert {(i.task, i.owner, i.done, i.in_summary) for i in items(conn, meeting_id)} == {
        ("Testing", "Ola", False, True), ("Testing", "Kari", True, False), (new, None, False, True)
    }
    conn.close()


def test_the_owner_above_a_heading_with_another_hyphen_stays(tmp_path, monkeypatch):
    conn, meeting_id = older_meeting(
        tmp_path, monkeypatch, "Call Berg\n### Kari\nTo\u2011dos:\n- Send the offer - Friday",
        ("Call Berg", None, None, 0), ("Send the offer", "Kari", "Friday", 0),
    )
    conn.execute("UPDATE action_items SET read_from = 'Kari\nSend the offer - Friday' WHERE owner = 'Kari'")
    assert store.backfill_action_items(conn) == 1
    owners = {i.task: i.owner for i in items(conn, meeting_id)}
    assert owners == {"Call Berg": None, "Send the offer": "Kari"}
    conn.close()


def test_a_deleted_item_stays_away_when_its_line_is_under_another_heading_now(tmp_path, monkeypatch):
    # 0.4.0 took the first of the two lines, with the day in the task.
    line = written("- Send it - 2026=12=18", "\u2011")
    body = f"Call Berg\n### Follow\u2011up\n- Book the room\n### Kari\n{line}\n## To\u2011dos\n{line}"
    rows = ("Call Berg", None, None, 0), ("Book the room", None, None, 0)
    conn, meeting_id = older_meeting(tmp_path, monkeypatch, body, *rows)
    line = "Follow\u2011up\nBook the room"
    conn.execute("UPDATE action_items SET read_from = ? WHERE task = 'Book the room'", (line,))
    assert store.backfill_action_items(conn) == 1
    assert [i.task for i in items(conn, meeting_id)] == ["Call Berg", "Book the room"]
    conn.close()


def test_a_tick_stays_when_the_stored_line_has_another_hyphen(tmp_path, monkeypatch):
    # The line is not read at the update, as its group comes after "Follow-up", and is so when that is gone.
    line = written("Send the offer - Anne=Marie - Friday", "\u2011")
    body = f"Call Berg\n### Follow\u2011up\n- Book the room\n### Budget\n- {line}"
    first = [(task, None, None, 0) for task in ("Call Berg", "Book the room")]
    ticked = "Send the offer", None, "Friday", 1
    conn, meeting_id = older_meeting(tmp_path, monkeypatch, body, *first, ticked)
    conn.execute("UPDATE action_items SET read_from = ? WHERE done", (f"Budget\n{line}",))
    store.backfill_action_items(conn)
    assert conn.execute("SELECT read_from FROM action_items WHERE done").fetchone()[0] == f"Budget\n{line}"
    summary = store.latest_summary(conn, meeting_id)
    body = f"## Action items\n### Budget\n- Send the offer - Lars - Friday\n- {line}"
    store.rewrite_summary(conn, summary, body)
    assert {(i.task, i.owner, i.done) for i in items(conn, meeting_id)} == {
        ("Send the offer", "Anne-Marie", True), ("Send the offer", "Lars", False)
    }
    conn.close()


def test_an_earlier_version_reads_such_a_line_as_it_did():
    text = written("Send the offer - 2026=12=18", "\u2011")
    (item,) = extract(f"## Action items\n- {text}", DAY, version=3).items
    assert item.task == text
    assert extract(written("## To=dos\n- Call Kari", "\u2011"), DAY, version=3).items == []


@pytest.mark.parametrize("hyphen", HYPHENS)
def test_a_typed_deadline_and_owner_with_any_hyphen(tmp_path, monkeypatch, hyphen):
    conn, meeting_id = older_meeting(tmp_path, monkeypatch, "Call Berg", ("Call Berg", None, None, 0))
    store.add_speaker(conn, meeting_id, "Anne-Marie")
    (item,) = items(conn, meeting_id)
    owner, due = written("Anne=Marie", hyphen), written("2026=12=18", hyphen)
    changed = store.update_action_item(conn, meeting_id, item.id, owner=owner, due_text=due)
    assert (changed.owner, changed.due_text, changed.due_date) == (owner, due, "2026-12-18")
    assert changed.owner_is_participant
    changed = store.update_action_item(conn, meeting_id, item.id, owner=f"{owner} og Kari")
    assert changed.owners == [owner, "Kari"] and changed.owner_is_participant
    conn.close()


@pytest.mark.parametrize("hyphen", HYPHENS)
def test_a_task_stays_the_persons_when_their_own_name_has_any_hyphen(tmp_path, monkeypatch, hyphen):
    conn, meeting_id = older_meeting(tmp_path, monkeypatch, "Call Berg", ("Call Berg", None, None, 0))
    name = written("Anne=Marie", hyphen)
    conn.execute("INSERT INTO speakers (meeting_id, label, is_me) VALUES (?, 'me', 1)", (meeting_id,))
    store.rename_speaker(conn, meeting_id, "me", name)
    store.remember_own_name(conn, meeting_id, name)
    body = f"## Action items\n- Send the offer - {name} - Friday\n- Plan it - Anne-Marie - Friday\n"
    store.add_summary(conn, meeting_id, engine="e", model="m", template_id=None, body_markdown=body)
    assert all(item.owner_is_participant for item in items(conn, meeting_id) if item.in_summary)
    store.rename_speaker(conn, meeting_id, "me", "Anna")
    assert {item.owner for item in items(conn, meeting_id) if item.in_summary} == {"Anna"}
    conn.close()


@pytest.mark.parametrize("own, other", [("\u2011", "-"), ("-", "\u2010")])
def test_an_added_voice_is_not_called_what_someone_else_is(tmp_path, monkeypatch, own, other):
    conn, meeting_id = older_meeting(tmp_path, monkeypatch, "Call Berg", ("Call Berg", None, None, 0))
    lines = [Segment(0, 900, "hello", "mic", "me"), Segment(1000, 1900, "hi", "mic", "Speaker 1")]
    earlier = store.create_notes_meeting(conn, title="Earlier", space="work", engine="claude_api")
    store.replace_segments(conn, earlier.id, lines[:1])
    name = written("Anne=Marie", own)
    store.rename_speaker(conn, earlier.id, "me", name)
    store.replace_segments(conn, meeting_id, lines)
    store.set_own_speaker(conn, meeting_id, "Speaker 1")
    assert store.speaker_names(conn, meeting_id).in_text("Speaker 1 agreed") == f"{name} agreed"
    store.add_speaker(conn, meeting_id, written("Anne=Marie", other))
    assert store.speaker_names(conn, meeting_id).in_text("Speaker 1 agreed") == "me agreed"
    conn.close()


@pytest.mark.parametrize("change", ["none", "tick", "edit", "delete"])
def test_an_older_meeting_gets_the_owner_and_the_day(tmp_path, monkeypatch, change):
    conn = connect(make_deps(tmp_path, monkeypatch).db_path)
    meeting = store.create_notes_meeting(
        conn, title="Sync", space="work", engine="claude_api", started_at="2026-12-17T12:00:00+00:00"
    )
    body = written(
        "## Action items\n- Send the offer - Anne=Marie - 2026=12=18\n- Plan the follow=up - Kari - Friday",
        "\u2011",
    )
    follow_up = written("Plan the follow=up", "\u2011")
    rows = ("Send the offer", None, "2026\u201112\u201118", 0), (follow_up, "Kari", "Friday", 1)
    read_by_0_3_1(conn, meeting.id, body, *rows)
    conn.execute("UPDATE action_item_runs SET words = 3")
    first = next(item for item in items(conn, meeting.id) if item.task == "Send the offer")
    if change == "tick":
        store.update_action_item(conn, meeting.id, first.id, done=True)
    elif change == "edit":
        store.update_action_item(conn, meeting.id, first.id, task="Send both offers")
    elif change == "delete":
        store.delete_action_item(conn, meeting.id, first.id)
    assert store.backfill_action_items(conn) == 1
    offer = {
        "none": [("Send the offer", "Anne-Marie", "2026-12-18", False)],
        "tick": [("Send the offer", "Anne-Marie", "2026-12-18", True)],
        "edit": [("Send both offers", None, None, False)],
        "delete": [],
    }[change]
    found = {(item.task, item.owner, item.due_date, item.done) for item in items(conn, meeting.id)}
    assert found == {*offer, ("Plan the follow-up", "Kari", "2026-12-18", True)}
    assert store.latest_summary(conn, meeting.id).body_markdown == body
    assert listed(conn, meeting.id) == (body.split("\n") if change in ("none", "tick") else [])
    # Written again with the other hyphen, they are the same tasks.
    store.add_summary(
        conn, meeting.id, engine="e", model="m", template_id=None, body_markdown=body.replace("\u2011", "-")
    )
    assert {item.done for item in items(conn, meeting.id) if "follow" in item.task} == {True}
    conn.close()

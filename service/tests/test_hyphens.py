"""The hyphens "‐" and "‑" in a summary, which look like "-" and which some models write."""

from datetime import date

import pytest

from fakes import make_deps
from meetingnotes import store
from meetingnotes.core.action_items import extract, name_starts, parse_due
from meetingnotes.core.decisions import extract as decisions
from meetingnotes.core.speaker_names import SpeakerNames
from meetingnotes.db.connection import connect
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
    assert parse_due(written("2026=12=18", hyphen), DAY).date == DUE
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

"""Where tasks and decisions were said, from the summary to the window."""
import logging

import pytest

from fakes import FakeEngine, make_ctx
from meetingnotes import pipeline, store
from meetingnotes.core.said import SYSTEM
from meetingnotes.engines import EngineWaits
from meetingnotes.models import Segment
from test_api import client_for

TALK = [
    ("me", "mic", "Good morning, all."),
    ("Speaker 1", "system", "When do we open the shop?"),
    ("me", "mic", "On 3 May, as we said."),
    ("Speaker 1", "system", "Good. I order the sign by Friday."),
    ("Speaker 2", "system", "And somebody has to paint the door."),
    ("me", "mic", "Let us see about the door."),
]
SUMMARY = """## Summary
The shop.

## Decisions
- We open on 3 May.
- The door turns red.

## Action items
- Order the sign - Speaker 1 - Friday
- Paint the door - me - Tuesday
"""
START = "2027-01-13T09:00:00+00:00"
# In the order of the notes: the two decisions, then the two tasks.
LINES = "1: 2, 3\n2: 0\n3: 4\n4: 5"


class Engine(FakeEngine):
    """Writes the summary, and then the lines; asked holds what it was sent for the lines."""

    def __init__(self, summary=SUMMARY, lines=LINES, **kwargs):
        super().__init__(reply=self._reply, **kwargs)
        self.summary = summary
        self.lines = lines
        self.asked = []

    def _reply(self, system, user):
        if system != SYSTEM:
            return self.summary if "<transcript>" in user else "NONE"
        self.asked.append(user)
        if isinstance(self.lines, BaseException):
            raise self.lines
        return self.lines


def talk(conn, lines=TALK):
    return [
        Segment(i * 60_000, i * 60_000 + 5_000, text, track, speaker)
        for i, (speaker, track, text) in enumerate(lines)
    ]


def summarized(conn, engine, *, title="The shop", lines=TALK):
    meeting = store.create_meeting(conn, title=title, space="work", engine="ollama", started_at=START)
    store.update_meeting(conn, meeting.id, status="done", language="en")
    store.replace_segments(conn, meeting.id, talk(conn, lines))
    return summarize_again(conn, engine, meeting.id)


def summarize_again(conn, engine, meeting_id):
    store.enqueue_job(conn, meeting_id, step="summarize")
    pipeline.summarize(make_ctx(conn, engine=engine), meeting_id, lambda p: None)
    return meeting_id


@pytest.fixture
def conn(deps):
    """The window's own database."""
    conn = deps.connect()
    yield conn
    conn.close()


@pytest.fixture
def window(deps):
    """What the window gets to show, by the start of each text."""

    def shown(meeting_id):
        with client_for(deps) as client:
            tasks = client.get("/action-items", params={"meeting_id": meeting_id}).json()
            found = client.get(f"/meetings/{meeting_id}/decisions").json()["found"]
        return {row.get("task") or row.get("text"): row["said"] for row in [*tasks, *found]}

    return shown


def texts(said):
    return [line["text"] for line in said["lines"]]


def test_each_task_and_decision_has_its_lines_and_what_to_check(conn, deps, window):
    meeting_id = summarized(conn, Engine())
    shown = window(meeting_id)
    assert texts(shown["We open on 3 May."]) == ["When do we open the shop?", "On 3 May, as we said."]
    assert shown["We open on 3 May."]["doubts"] == []
    assert shown["The door turns red."] == {"lines": [], "doubts": [{"kind": "not_found", "what": None}]}
    (line,) = shown["Order the sign"]["lines"]
    assert (line["speaker"], line["start_ms"]) == ("Speaker 1", 180_000)
    assert shown["Order the sign"]["doubts"] == []
    # The day of the next line counts too, but nobody said Tuesday.
    assert shown["Paint the door"]["doubts"] == [{"kind": "date", "what": "Tuesday"}]


def test_the_engine_gets_only_what_it_had_for_the_summary(conn):
    engine = Engine()
    summarized(conn, engine)
    (asked,) = engine.asked
    first = engine.users[0]
    for speaker, _, text in TALK:
        if speaker != "me":
            assert f"{speaker}: {text}" in asked
        assert text in first
    assert "3: Task: Order the sign - Speaker 1 - Friday\n4: Task: Paint the door - me - Tuesday" in asked


def test_the_summary_stands_when_the_lines_are_not_found(conn, window, caplog):
    engine = Engine(lines=RuntimeError("secret words"))
    with caplog.at_level(logging.INFO):
        meeting_id = summarized(conn, engine)
    assert store.latest_summary(conn, meeting_id).body_markdown == SUMMARY.strip()
    assert set(window(meeting_id).values()) == {None}
    assert "nothing known of where it was said: RuntimeError" in caplog.text
    assert "secret words" not in caplog.text


def test_an_answer_that_is_no_list_says_nothing(conn, window):
    assert set(window(summarized(conn, Engine(lines="I am not sure what you mean."))).values()) == {None}


def test_a_model_that_makes_room_for_a_recording_is_asked_again(conn, window):
    engine = Engine(lines=EngineWaits("a recording started"))
    engine.name = "local"
    with pytest.raises(EngineWaits):
        summarized(conn, engine)
    (meeting,) = store.list_meetings(conn)
    engine.lines = LINES
    pipeline.summarize(make_ctx(conn, engine=engine), meeting.id, lambda p: None)
    assert len(window(meeting.id)["We open on 3 May."]["lines"]) == 2
    assert conn.execute("SELECT COUNT(*) FROM summaries").fetchone()[0] == 1


def test_another_engine_is_not_sent_what_the_first_one_wrote(conn):
    engine = Engine(lines=EngineWaits("a recording started"))
    engine.name = "local"
    with pytest.raises(EngineWaits):
        summarized(conn, engine)
    (meeting,) = store.list_meetings(conn)
    other = Engine()
    pipeline.summarize(make_ctx(conn, engine=other), meeting.id, lambda p: None)
    assert other.asked == []


def test_nothing_is_asked_about_a_summary_without_tasks_or_decisions(conn):
    engine = Engine(summary="## Summary\nA pleasant talk.")
    summarized(conn, engine)
    assert engine.asked == []


def test_what_somebody_says_without_a_pause_is_one_line_and_opens_where_the_task_is(conn, deps):
    words = ("So, the shop.", "I can order the sign.", "You have it by Friday.")
    pieces = [Segment(i * 3000, i * 3000 + 2900, text, "system", "Speaker 1") for i, text in enumerate(words)]
    meeting = store.create_meeting(conn, title="The shop", space="work", engine="ollama", started_at=START)
    store.update_meeting(conn, meeting.id, status="done", language="en")
    store.replace_segments(conn, meeting.id, pieces)
    engine = Engine(summary="## Action items\n- Order the sign - Speaker 1 - Friday\n", lines="1: 1")
    summarize_again(conn, engine, meeting.id)
    assert "1 Speaker 1: So, the shop. I can order the sign. You have it by Friday.\n" in engine.asked[0]
    with client_for(deps) as client:
        (shown,) = client.get("/action-items", params={"meeting_id": meeting.id}).json()
    assert texts(shown["said"]) == ["I can order the sign."]
    assert shown["said"]["doubts"] == []


def test_what_the_person_noted_themselves_is_not_missing(conn, window):
    engine = Engine(lines="1: 2, 3\n2: 0\n3: 0\n4: 5")
    meeting_id = summarized(conn, engine)
    store.save_note(conn, meeting_id, "- order the sign\n- door: Tuesday")
    summarize_again(conn, engine, meeting_id)
    shown = window(meeting_id)
    assert shown["Order the sign"] is None
    assert shown["Paint the door"]["doubts"] == []
    assert shown["The door turns red."]["doubts"] == [{"kind": "not_found", "what": None}]
    # The engine is not sent them once more.
    assert "door: Tuesday" not in engine.asked[-1]


def test_a_long_meeting_is_looked_through_in_parts(conn, window):
    lines = [("Speaker 1", "system", f"Something about the weather, number {i}.") for i in range(200)]
    lines[180] = ("Speaker 1", "system", "I order the sign by Friday.")
    lines[20] = ("Speaker 1", "system", "A sign would be nice some day.")

    class Reads(Engine):
        def _reply(self, system, user):
            if system != SYSTEM:
                return super()._reply(system, user)
            self.asked.append(user)
            rows = [row for row in user.splitlines() if " Speaker 1: " in row and "sign" in row]
            return "1: " + (", ".join(row.split()[0] for row in rows if row[0].isdigit()) or "0")

    engine = Reads(summary="## Action items\n- Order the sign - Speaker 1 - Friday\n", max_input_chars=7_000)
    engine.input_limit = lambda max_output_tokens=None: 7_000
    shown = window(summarized(conn, engine, lines=lines))
    assert len(engine.asked) > 1
    assert texts(shown["Order the sign"]) == ["I order the sign by Friday."]
    assert shown["Order the sign"]["doubts"] == []


def test_a_transcript_that_is_made_again_takes_the_lines_along(conn, window):
    meeting_id = summarized(conn, Engine())
    store.replace_segments(conn, meeting_id, talk(conn, [("me", "mic", "Another text.")] * 9))
    assert set(window(meeting_id).values()) == {None}
    assert conn.execute("SELECT COUNT(*) FROM said_lines").fetchone()[0] == 0


def test_a_new_summary_replaces_what_was_known(conn, window):
    engine = Engine()
    meeting_id = summarized(conn, engine)
    engine.summary = "## Action items\n- Order the sign - Speaker 1 - Friday\n"
    engine.lines = "1: 2"
    summarize_again(conn, engine, meeting_id)
    shown = window(meeting_id)
    assert texts(shown["Order the sign"]) == ["When do we open the shop?"]
    assert conn.execute("SELECT COUNT(*) FROM said_notes").fetchone()[0] == 1


def test_a_failed_request_keeps_the_lines_of_tasks_that_are_the_same(conn, window):
    engine = Engine()
    meeting_id = summarized(conn, engine)
    engine.summary = "## Action items\n- Order the sign - Speaker 1 - Friday\n- Buy paint - me - not stated\n"
    engine.lines = RuntimeError()
    summarize_again(conn, engine, meeting_id)
    shown = window(meeting_id)
    assert texts(shown["Order the sign"]) == ["Good. I order the sign by Friday."]
    assert shown["Buy paint"] is None


def item(conn, meeting_id, task):
    return next(i for i in store.list_action_items(conn, meeting_id=meeting_id) if i.task == task)


def test_what_a_person_changes_is_not_doubted_any_more(conn, window):
    meeting_id = summarized(conn, Engine(lines="1: 0\n2: 0\n3: 2\n4: 5"))
    paint = item(conn, meeting_id, "Paint the door")
    assert window(meeting_id)["Paint the door"]["doubts"] == [{"kind": "date", "what": "Tuesday"}]
    store.update_action_item(conn, meeting_id, paint.id, due_text="Thursday")
    shown = window(meeting_id)["Paint the door"]
    assert (texts(shown), shown["doubts"]) == (["And somebody has to paint the door."], [])


def test_a_task_in_other_words_is_not_said_to_be_missing(conn, window):
    meeting_id = summarized(conn, Engine(lines="1: 0\n2: 0\n3: 0\n4: 5"))
    sign = item(conn, meeting_id, "Order the sign")
    assert window(meeting_id)["Order the sign"]["doubts"] == [{"kind": "not_found", "what": None}]
    store.update_action_item(conn, meeting_id, sign.id, task="Order the big sign")
    assert window(meeting_id)["Order the big sign"] is None


def test_a_summary_edited_by_hand_shows_no_wrong_lines(conn, deps, window):
    meeting_id = summarized(conn, Engine())
    edited = SUMMARY.replace("Order the sign", "Order flowers").replace("3 May", "5 May")
    summary = store.latest_summary(conn, meeting_id)
    with client_for(deps) as client:
        body = {"body_markdown": edited, "base_id": summary.id}
        saved = client.put(f"/meetings/{meeting_id}/summary", json=body)
        assert saved.status_code == 200, saved.text
    shown = window(meeting_id)
    assert shown["Order flowers"] is None
    assert shown["We open on 5 May."] is None
    assert len(shown["Paint the door"]["lines"]) == 1


def test_a_voice_that_gets_a_name_settles_who_it_is(conn, window):
    summary = "## Action items\n- Order the sign - Ola - Friday\n- Paint the door - Speaker 2 - not stated\n"
    lines = [("me", "mic", "Ola wrote to us."), *TALK[1:]]
    # The sign is ordered by a voice that has the name of somebody else.
    meeting_id = summarized(conn, Engine(summary=SUMMARY, lines=LINES), lines=lines)
    store.rename_speaker(conn, meeting_id, "Speaker 1", "Nora")
    engine = Engine(summary=summary, lines="1: 4\n2: 2")
    summarize_again(conn, engine, meeting_id)
    shown = window(meeting_id)
    assert shown["Order the sign"]["lines"][0]["speaker"] == "Nora"
    # Speaker 2 is next to them, and may be Ola.
    assert shown["Order the sign"]["doubts"] == []
    assert shown["Paint the door"]["doubts"] == [{"kind": "owner", "what": "Speaker 2"}]
    store.rename_speaker(conn, meeting_id, "Speaker 2", "Nora")
    assert window(meeting_id)["Paint the door"]["doubts"] == []


def test_two_tasks_in_the_same_words_keep_their_own_lines(conn, window, deps):
    summary = "## Action items\n- Call the bank - Speaker 1 - Friday\n- Call the bank - me - not stated\n"
    meeting_id = summarized(conn, Engine(summary=summary, lines="1: 4\n2: 6"))
    with client_for(deps) as client:
        items = client.get("/action-items", params={"meeting_id": meeting_id}).json()
    assert {i["owner"]: texts(i["said"])[0] for i in items} == {
        "Speaker 1": "Good. I order the sign by Friday.", "me": "Let us see about the door.",
    }  # fmt: skip


def test_a_task_added_by_hand_has_no_lines(conn, deps, window):
    meeting_id = summarized(conn, Engine())
    with client_for(deps) as client:
        added = client.post(f"/meetings/{meeting_id}/action-items", json={"task": "Buy a ladder"})
        assert (added.status_code, added.json()["said"]) == (201, None)
        sign = item(conn, meeting_id, "Order the sign")
        ticked = client.patch(f"/meetings/{meeting_id}/action-items/{sign.id}", json={"done": True})
        assert texts(ticked.json()["said"]) == ["Good. I order the sign by Friday."]


def test_a_decision_in_the_log_shows_its_lines(conn, deps):
    meeting_id = summarized(conn, Engine())
    with client_for(deps) as client:
        series = client.post("/series", json={"name": "The shop"}).json()
        client.put(f"/meetings/{meeting_id}/series", json={"series_id": series["id"]})
        found = client.get(f"/meetings/{meeting_id}/decisions").json()
        recorded = found["recorded"]
        if not recorded:
            line = next(f for f in found["found"] if f["text"] == "We open on 3 May.")
            body = {"kind": "agreed", "text": line["text"], "candidate_key": line["key"]}
            sent = client.post(f"/meetings/{meeting_id}/decisions", json=body)
            assert sent.status_code < 300, sent.text
            recorded = client.get(f"/meetings/{meeting_id}/decisions").json()["recorded"]
    where = next(v["said"] for v in recorded if v["text"] == "We open on 3 May.")
    assert texts(where) == ["When do we open the shop?", "On 3 May, as we said."]

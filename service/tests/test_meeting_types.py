"""Meeting types: which one a summary is written with, and the person's own."""

import re
from datetime import date

import pytest

from fakes import FakeEngine
from meetingnotes import decisions, meeting_types, pipeline, standups, store
from meetingnotes.core import action_items, standup
from meetingnotes.core import decisions as decision_text
from meetingnotes.core.prompts import GENERAL_TYPE, MEETING_TYPES, STANDUP_TYPE
from test_api import client_for
from test_pipeline import make_ctx, make_meeting, run_until_summary

SUMMARY = "## Summary\nTalked.\n\n## Decisions\n- Ship on Friday."


def by_label(client):
    return {t["label"]: t for t in client.get("/templates").json() if t["kind"] == "summary"}


def summarize(conn, meeting, engine):
    store.enqueue_job(conn, meeting.id)
    ctx = make_ctx(conn, engine=engine)
    run_until_summary(conn, meeting.id, ctx)
    pipeline.summarize(ctx, meeting.id, lambda p: None)


@pytest.mark.parametrize(
    "prompt", [p for _, _, p in MEETING_TYPES], ids=[label for _, label, _ in MEETING_TYPES]
)
def test_every_type_asks_for_the_sections_the_app_reads(prompt):
    sections = re.findall(r"^- ([A-Z][^:\n]+):", prompt, re.MULTILINE)
    assert sections[0] == "Summary"
    assert sections.count("Decisions") == 1 and sections.count("Action items") == 1
    # The other sections must not be taken for one of those two.
    text = "\n\n".join(f"## {name}\n- {name} line" for name in sections)
    assert [c.text for c in decision_text.extract(text)] == ["Decisions line"]
    assert [i.task for i in action_items.extract(text, date(2026, 12, 1)).items] == ["Action items line"]


def test_the_summary_follows_the_meeting_then_its_summary_then_the_series(conn, tmp_path):
    engine = FakeEngine(reply=SUMMARY)
    store.seed_templates(conn)
    ids = {name: meeting_types.built_in_id(conn, name) for name, _, _ in MEETING_TYPES}
    prompts = {ids[name]: prompt for name, _, prompt in MEETING_TYPES}
    retro, status = ids["Default retro"], ids["Default project status"]
    series = decisions.create_series(conn, "Team", retro)
    meeting = make_meeting(conn, tmp_path / "a")

    def types():
        found = meeting_types.in_use(conn, [meeting.id])[meeting.id]
        return found.type_id, found.summary_type_id

    assert types() == (ids["Default summary"], None)
    decisions.set_meeting_series(conn, meeting.id, series.id)
    assert types() == (retro, None)
    summarize(conn, meeting, engine)
    assert engine.calls[0][0] == prompts[retro] and types() == (retro, retro)

    # The series' new type is for its coming meetings.
    decisions.set_series_type(conn, series.id, status)
    assert types() == (retro, retro)
    # An edited summary has no type of its own.
    store.add_summary(
        conn, meeting.id, engine="edited", model="", template_id=None, body_markdown="## Summary\nMine."
    )
    assert types() == (retro, retro)
    store.update_meeting(conn, meeting.id, type_id=status)
    assert types() == (status, retro)
    summarize(conn, meeting, engine)
    assert prompts[status] in [system for system, _ in engine.calls] and types() == (status, status)


def test_a_summary_is_kept_when_its_type_is_deleted_while_it_is_written(conn, tmp_path):
    store.seed_templates(conn)
    general = meeting_types.built_in_id(conn, GENERAL_TYPE)
    board = meeting_types.create(conn, "Board", "Write about the board.").id
    meeting = make_meeting(conn, tmp_path / "a")
    summarize(conn, meeting, FakeEngine(reply=SUMMARY))
    store.update_meeting(conn, meeting.id, type_id=board)

    class DeletesTheType(FakeEngine):
        def complete(self, **kwargs):
            if any(t.id == board for t in store.list_templates(conn)):
                meeting_types.delete(conn, board)
            return super().complete(**kwargs)

    summarize(conn, meeting, DeletesTheType(reply="## Summary\nThe board met."))
    latest = store.latest_summary(conn, meeting.id)
    assert latest.body_markdown == "## Summary\nThe board met." and latest.template_id is None
    # It has no type any more, and does not borrow that of the version before it.
    assert meeting_types.in_use(conn, [meeting.id])[meeting.id] == meeting_types.TypeInUse(general, None)


def test_an_odd_meeting_in_a_standup_series_is_not_searched_for_updates(conn, tmp_path):
    engine = FakeEngine(reply=SUMMARY)
    store.seed_templates(conn)
    series = decisions.create_series(conn, "Daily", meeting_types.built_in_id(conn, STANDUP_TYPE))
    meeting = make_meeting(conn, tmp_path / "a")
    decisions.set_meeting_series(conn, meeting.id, series.id)
    assert standups.wants_updates(conn, store.get_meeting(conn, meeting.id))
    store.update_meeting(conn, meeting.id, type_id=meeting_types.built_in_id(conn, "Default retro"))
    summarize(conn, meeting, engine)
    assert standup.STANDUP_TEMPLATE not in [system for system, _ in engine.calls]


def test_a_standup_series_from_before_types_becomes_one_of_the_standup_type(conn):
    conn.execute(
        "INSERT INTO series (name, created_at, kind) VALUES ('Daily', 't', 'standup'), ('X', 't', 'other')"
    )
    store.seed_templates(conn)
    daily, other = decisions.list_series(conn)
    assert daily.type_id == meeting_types.built_in_id(conn, STANDUP_TYPE) and other.type_id is None


def test_own_types_are_made_renamed_and_deleted(deps):
    with client_for(deps) as client:
        types = by_label(client)
        assert list(types) == [
            "General", "Standup", "1-1", "Retro", "Project status", "Customer meeting"
        ]
        assert not any(t["own"] for t in types.values())
        mine = client.post("/templates", json={"name": " Board ", "prompt": "Short."})
        assert mine.status_code == 201
        mine = mine.json()
        assert mine["name"] == mine["label"] == "Board"
        assert mine["own"] and not mine["has_default"]
        for taken in ("board", "retro", "Default retro", "default ASK"):
            assert client.post("/templates", json={"name": taken, "prompt": "x"}).status_code == 409
            if taken != "board":
                assert client.patch(f"/templates/{mine['id']}", json={"name": taken}).status_code == 409
        body = {"name": "BOARD", "prompt": "Shorter."}
        renamed = client.patch(f"/templates/{mine['id']}", json=body).json()
        assert (renamed["label"], renamed["prompt"]) == ("BOARD", "Shorter.")
        retro = types["Retro"]["id"]
        assert client.patch(f"/templates/{retro}", json={"name": "Look back"}).status_code == 409
        assert client.delete(f"/templates/{retro}").status_code == 409

        series = client.post("/series", json={"name": "Board", "type_id": mine["id"]}).json()
        meeting = client.post("/meetings", json={"title": "Notes"}).json()["id"]
        patched = client.patch(f"/meetings/{meeting}", json={"type_id": mine["id"]}).json()
        assert patched["type_id"] == mine["id"] and patched["summary_type_id"] is None
        assert client.delete(f"/templates/{mine['id']}").status_code == 204
        assert client.delete(f"/templates/{mine['id']}").status_code == 404
        assert client.get("/series").json()[0] == series | {"type_id": None}
        detail = client.get(f"/meetings/{meeting}").json()
        assert detail["meeting"]["type_id"] == types["General"]["id"]


def test_only_summary_templates_are_types(deps):
    with client_for(deps) as client:
        ask = next(t["id"] for t in client.get("/templates").json() if t["kind"] == "ask")
        meeting = client.post("/meetings", json={"title": "Notes"}).json()["id"]
        series = client.post("/series", json={"name": "Board"}).json()["id"]
        for wrong in (ask, 999):
            assert client.patch(f"/meetings/{meeting}", json={"type_id": wrong}).status_code == 404
            assert client.put(f"/series/{series}/type", json={"type_id": wrong}).status_code == 404
            assert client.post("/series", json={"name": "New", "type_id": wrong}).status_code == 404
            assert client.post("/recording/start", json={"type_id": wrong}).status_code == 404
        assert client.post("/recording/start", json={"series_id": 999}).status_code == 404
        assert client.get("/recording/status").json()["active"] is False


def test_a_recording_starts_with_a_type_and_in_a_series(deps):
    with client_for(deps) as client:
        types = by_label(client)
        series = client.post("/series", json={"name": "Team retro", "type_id": types["Retro"]["id"]}).json()
        started = client.post("/recording/start", json={"series_id": series["id"]}).json()
        meeting = client.get(f"/meetings/{started['meeting_id']}").json()["meeting"]
        assert (meeting["series_id"], meeting["type_id"]) == (series["id"], types["Retro"]["id"])
        client.post("/recording/stop")
        started = client.post("/recording/start", json={"type_id": types["1-1"]["id"]}).json()
        meeting = client.get(f"/meetings/{started['meeting_id']}").json()["meeting"]
        assert (meeting["series_id"], meeting["type_id"]) == (None, types["1-1"]["id"])
        client.post("/recording/stop")

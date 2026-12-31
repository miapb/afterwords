import dataclasses
import json
import logging
import re
from pathlib import Path

import pytest

from fakes import FakeEngine
from meetingnotes import app, decisions, pipeline, store
from meetingnotes.core import decisions as text
from meetingnotes.models import Segment
from test_api import client_for

FIRST = """## Summary
Talked.

## Decisions
- **Delivery** by 20 December.
- We keep the weekly meeting.
- None

## Topics
- Not a decision line"""
SECOND = "## Decisions\n- Delivery moves to 15 January, not 20 December.\n- We keep the weekly meeting.\n"


def add_meeting(deps, summary, started_at, title="Customer sync", language=None):
    conn = deps.connect()
    try:
        meeting = store.create_meeting(
            conn, title=title, space="work", engine="ollama", started_at=started_at
        )
        store.update_meeting(conn, meeting.id, status="done", language=language)
        if summary:
            store.add_summary(
                conn, meeting.id, engine="ollama", model="m", template_id=None, body_markdown=summary,
                other_language=False,
            )
        return meeting.id
    finally:
        conn.close()


def test_extract_takes_the_lines_under_a_decisions_heading_once():
    found = text.extract(FIRST + "\n\n## Vedtak\n- Delivery by 20 december\n- Ny leverandør velges i mars.")
    assert [c.text for c in found] == [
        "Delivery by 20 December.",
        "We keep the weekly meeting.",
        "Ny leverandør velges i mars.",
    ]
    assert text.extract("## Summary\n- nothing decided here") == []


def test_suggest_tells_a_repeat_from_a_change_and_leaves_unrelated_lines():
    standing = [(1, "Delivery by 20 December."), (2, "We keep the weekly meeting.")]
    assert text.suggest("We keep the weekly meeting", standing) == text.Suggestion(2, "same")
    assert text.suggest("Delivery moves to 15 January, not 20 December.", standing) == text.Suggestion(
        1, "changed"
    )
    assert text.suggest("A new supplier is chosen in March.", standing) is None
    assert text.suggest("", standing) is None
    assert text.title_of("x " * 100).endswith("…") and len(text.title_of("x " * 100)) == text.MAX_TITLE_CHARS


def test_earlier_meetings_are_those_before_in_the_same_series(deps):
    first = add_meeting(deps, FIRST, "2026-11-20T09:00:00+00:00", "One")
    second = add_meeting(deps, SECOND, "2026-11-27T09:00:00+00:00", "Two")
    outside = add_meeting(deps, FIRST, "2026-11-28T09:00:00+00:00", "Elsewhere")
    third = add_meeting(deps, None, "2026-12-04T09:00:00+00:00", "Three")
    later = add_meeting(deps, FIRST, "2026-12-11T09:00:00+00:00", "Four")
    with client_for(deps) as client:

        def earlier(meeting_id):
            found = client.get(f"/meetings/{meeting_id}/earlier")
            assert found.status_code == 200, found.text
            return [(e["meeting_id"], e["title"], e["to_decide"]) for e in found.json()]

        assert earlier(third) == []
        series = client.post("/series", json={"name": "Customer sync"}).json()
        for meeting_id in (first, second, third, later):
            client.put(f"/meetings/{meeting_id}/series", json={"series_id": series["id"]})
        assert earlier(third) == [(second, "Two", 2), (first, "One", 2)]
        assert earlier(first) == [] and earlier(outside) == []

        key = client.get(f"/meetings/{second}/decisions").json()["found"][0]["key"]
        client.put(f"/meetings/{second}/decisions/found", json={"key": key, "outcome": "ignored"})
        client.patch(f"/meetings/{first}", json={"archived": True})
        assert earlier(third) == [(second, "Two", 1)]
        assert client.get("/meetings/999/earlier").status_code == 404


def test_series_are_made_renamed_and_removed_only_without_decisions(deps):
    meeting_id = add_meeting(deps, FIRST, "2026-11-20T09:00:00+00:00")
    with client_for(deps) as client:
        series = client.post("/series", json={"name": " Customer X "}).json()
        assert series == {
            "id": series["id"],
            "name": "Customer X",
            "meetings": 0,
            "decisions": 0,
            "kind": "other",
            "type_id": None,
        }
        assert client.post("/series", json={"name": "customer x"}).status_code == 409
        other = client.post("/series", json={"name": "Other"}).json()
        assert client.patch(f"/series/{other['id']}", json={"name": "Customer X"}).status_code == 409
        assert client.patch(f"/series/{other['id']}", json={"name": "Board"}).json()["name"] == "Board"
        assert [s["name"] for s in client.get("/series").json()] == ["Board", "Customer X"]

        assert client.put(f"/meetings/{meeting_id}/series", json={"series_id": 999}).status_code == 404
        meeting = client.put(f"/meetings/{meeting_id}/series", json={"series_id": series["id"]}).json()
        assert meeting["series_id"] == series["id"]
        assert client.get("/series").json()[1]["meetings"] == 1
        client.post(f"/meetings/{meeting_id}/decisions", json={"kind": "agreed", "text": "Ship on Friday"})
        assert client.delete(f"/series/{series['id']}").status_code == 409
        assert client.get("/series").json()[1]["decisions"] == 1
        assert client.delete(f"/series/{other['id']}").status_code == 204
        assert client.delete(f"/series/{other['id']}").status_code == 404
        assert (
            client.put(f"/meetings/{meeting_id}/series", json={"series_id": None}).json()["series_id"] is None
        )


def test_deleting_a_series_with_its_log_keeps_the_meetings_and_asks_about_their_lines_again(deps):
    meeting_id = add_meeting(deps, FIRST, "2026-11-20T09:00:00+00:00")
    with client_for(deps) as client:
        series = client.post("/series", json={"name": "Customer X"}).json()["id"]
        kept = client.post("/series", json={"name": "Board"}).json()["id"]
        client.post(f"/series/{kept}/decisions", json={"kind": "agreed", "text": "Stays"})
        client.put(f"/meetings/{meeting_id}/series", json={"series_id": series})
        line = client.get(f"/meetings/{meeting_id}/decisions").json()["found"][0]
        body = {"kind": "agreed", "text": line["text"], "candidate_key": line["key"]}
        client.post(f"/meetings/{meeting_id}/decisions", json=body)

        assert client.delete(f"/series/{series}", params={"with_decisions": True}).status_code == 204
        assert [(s["id"], s["decisions"]) for s in client.get("/series").json()] == [(kept, 1)]
        detail = client.get(f"/meetings/{meeting_id}").json()
        assert detail["meeting"]["series_id"] is None and detail["summary"] is not None
        after = client.get(f"/meetings/{meeting_id}/decisions").json()
        assert after["recorded"] == [] and after["found"][0]["outcome"] is None


def test_a_decision_is_agreed_changed_and_dropped_across_meetings(deps, caplog):
    caplog.set_level(logging.DEBUG)
    first = add_meeting(deps, FIRST, "2026-11-20T09:00:00+00:00")
    second = add_meeting(deps, SECOND, "2026-12-04T09:00:00+00:00")
    third = add_meeting(deps, "", "2026-12-11T09:00:00+00:00")
    with client_for(deps) as client:
        without = client.get(f"/meetings/{first}/decisions").json()
        assert (without["series_id"], without["recorded"]) == (None, [])
        assert [(f["text"], f["suggestion"]) for f in without["found"]] == [
            ("Delivery by 20 December.", None),
            ("We keep the weekly meeting.", None),
        ]
        refused = client.post(f"/meetings/{first}/decisions", json={"kind": "agreed", "text": "x"})
        assert refused.status_code == 409 and "series" in refused.json()["detail"]
        series = client.post("/series", json={"name": "Customer X"}).json()["id"]
        for meeting_id in (first, second, third):
            client.put(f"/meetings/{meeting_id}/series", json={"series_id": series})

        found = client.get(f"/meetings/{first}/decisions").json()["found"]
        assert [(f["text"], f["suggestion"], f["outcome"]) for f in found] == [
            ("Delivery by 20 December.", None, None),
            ("We keep the weekly meeting.", None, None),
        ]
        for line in found:
            body = {"kind": "agreed", "text": line["text"], "candidate_key": line["key"], "person": "Kari"}
            after = client.post(f"/meetings/{first}/decisions", json=body)
            assert after.status_code == 201
        assert [f["outcome"] for f in after.json()["found"]] == ["recorded", "recorded"]
        assert client.post(f"/meetings/{first}/decisions", json=body).status_code == 409
        assert [v["decided_on"] for v in after.json()["recorded"]] == ["2026-11-20", "2026-11-20"]
        assert after.json()["recorded"][0]["meeting_title"] == "Customer sync"

        found = client.get(f"/meetings/{second}/decisions").json()["found"]
        delivery, weekly = (f["suggestion"] for f in found)
        log = client.get(f"/series/{series}/decisions").json()
        assert [(d["number"], d["status"], d["title"]) for d in log] == [
            (1, "agreed", "Delivery by 20 December."),
            (2, "agreed", "We keep the weekly meeting."),
        ]
        assert delivery == {"decision_id": log[0]["id"], "kind": "changed"}
        assert weekly == {"decision_id": log[1]["id"], "kind": "same"}
        assert (
            client.post(
                f"/meetings/{second}/decisions", json={"kind": "changed", "text": found[0]["text"]}
            ).status_code
            == 409
        )
        client.post(
            f"/meetings/{second}/decisions",
            json={
                "kind": "changed",
                "text": found[0]["text"],
                "decision_id": log[0]["id"],
                "candidate_key": found[0]["key"],
            },
        )
        after = client.put(
            f"/meetings/{second}/decisions/found", json={"key": found[1]["key"], "outcome": "same"}
        ).json()
        assert [f["outcome"] for f in after["found"]] == ["recorded", "same"]
        assert (
            client.put(
                f"/meetings/{second}/decisions/found", json={"key": found[0]["key"], "outcome": "ignored"}
            ).status_code
            == 409
        )
        again = client.put(
            f"/meetings/{second}/decisions/found", json={"key": found[1]["key"], "outcome": None}
        )
        assert again.json()["found"][1]["outcome"] is None

        dropped = client.post(
            f"/meetings/{third}/decisions",
            json={"kind": "dropped", "text": "The weekly meeting stops.", "decision_id": log[1]["id"]},
        ).json()
        log = client.get(f"/series/{series}/decisions").json()
        assert [d["status"] for d in log] == ["changed", "dropped"]
        assert [(v["kind"], v["decided_on"], v["person"]) for v in log[0]["versions"]] == [
            ("changed", "2026-12-04", None),
            ("agreed", "2026-11-20", "Kari"),
        ]

        version = dropped["recorded"][0]["id"]
        assert client.delete(f"/decisions/versions/{version}").status_code == 204
        assert client.delete(f"/decisions/versions/{version}").status_code == 404
        assert client.get(f"/series/{series}/decisions").json()[1]["status"] == "agreed"
        changed = client.get(f"/meetings/{second}/decisions").json()
        client.delete(f"/decisions/versions/{changed['recorded'][0]['id']}")
        assert client.get(f"/meetings/{second}/decisions").json()["found"][0]["outcome"] is None

        client.delete(f"/meetings/{first}")
        log = client.get(f"/series/{series}/decisions").json()
        assert [v["meeting_id"] for d in log for v in d["versions"]] == [None, None]
    for secret in ("Delivery", "weekly", "Kari", "Customer X"):
        assert secret not in caplog.text


def test_a_decision_of_another_series_is_refused_and_one_without_versions_goes(deps):
    one = add_meeting(deps, "", "2026-11-20T09:00:00+00:00")
    two = add_meeting(deps, "", "2026-11-21T09:00:00+00:00")
    with client_for(deps) as client:
        a = client.post("/series", json={"name": "A"}).json()["id"]
        b = client.post("/series", json={"name": "B"}).json()["id"]
        client.put(f"/meetings/{one}/series", json={"series_id": a})
        client.put(f"/meetings/{two}/series", json={"series_id": b})
        made = client.post(f"/meetings/{one}/decisions", json={"kind": "agreed", "text": "Only in A"}).json()
        decision = made["recorded"][0]["decision_id"]
        refused = client.post(
            f"/meetings/{two}/decisions", json={"kind": "dropped", "text": "x", "decision_id": decision}
        )
        assert refused.status_code == 409
        client.delete(f"/decisions/versions/{made['recorded'][0]['id']}")
        assert client.get(f"/series/{a}/decisions").json() == []
        assert client.delete(f"/series/{a}").status_code == 204
        assert client.get(f"/meetings/{one}").json()["meeting"]["series_id"] is None


def log_with_two_meetings(client, deps):
    first = add_meeting(deps, FIRST, "2026-11-20T09:00:00+00:00")
    second = add_meeting(deps, SECOND, "2026-12-04T09:00:00+00:00")
    series = client.post("/series", json={"name": "Customer X"}).json()["id"]
    for meeting_id in (first, second):
        client.put(f"/meetings/{meeting_id}/series", json={"series_id": series})
    return series, first, second


def test_suggestions_go_by_what_stood_when_the_meeting_was_held(deps):
    with client_for(deps) as client:
        series, first, second = log_with_two_meetings(client, deps)
        later = {"kind": "agreed", "text": "Delivery by 20 December"}
        client.post(f"/meetings/{second}/decisions", json=later)
        assert [f["suggestion"] for f in client.get(f"/meetings/{first}/decisions").json()["found"]] == [
            None,
            None,
        ]


def test_a_version_keeps_its_number_when_its_meeting_moves_to_another_series(deps):
    with client_for(deps) as client:
        series, first, _ = log_with_two_meetings(client, deps)
        client.post(f"/meetings/{first}/decisions", json={"kind": "agreed", "text": "One"})
        client.post(f"/meetings/{first}/decisions", json={"kind": "agreed", "text": "Two"})
        other = client.post("/series", json={"name": "Other"}).json()["id"]
        client.put(f"/meetings/{first}/series", json={"series_id": other})
        recorded = client.get(f"/meetings/{first}/decisions").json()["recorded"]
        assert [(v["number"], v["series_id"]) for v in recorded] == [(1, series), (2, series)]


def test_the_log_is_exported_as_one_markdown_or_word_document(deps, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    out = tmp_path / "out"
    with client_for(deps) as client:
        client.patch("/settings", json={"export_dir": str(out)})
        series, first, second = log_with_two_meetings(client, deps)
        assert client.post("/series/999/export", json={}).status_code == 404
        assert client.get("/series/999/export").status_code == 404
        one = client.post(
            f"/meetings/{first}/decisions",
            json={"kind": "agreed", "text": "Delivery by 20 December", "person": "Kari"},
        ).json()["recorded"][0]
        client.post(f"/meetings/{first}/decisions", json={"kind": "agreed", "text": "Weekly stays"})
        client.post(
            f"/meetings/{second}/decisions",
            json={"kind": "changed", "text": "Delivery by 15 January", "decision_id": one["decision_id"]},
        )

        result = client.post(f"/series/{series}/export", json={}).json()
        path = out.resolve() / "Decision log" / "Customer X decisions.md"
        assert result == {"path": str(path)}
        assert path.read_text(encoding="utf-8") == (
            "# Customer X: decisions\n\n"
            "## 2026-12-04\n\n"
            "- **D-1 Changed** Delivery by 15 January\n\n"
            "## 2026-11-20\n\n"
            "- **D-1 Agreed** Delivery by 20 December *(replaced later)*\n"
            "- **D-2 Agreed** Weekly stays\n"
        )
        shown = client.get(f"/series/{series}/export", params={"show_people": True}).json()["text"]
        assert "Delivery by 20 December (Kari) *(replaced later)*" in shown

        word = client.post(f"/series/{series}/export", json={"format": "word", "show_people": True}).json()
        assert word["path"].endswith("Customer X decisions.docx")
        assert (path.parent / "Customer X decisions.docx").read_bytes().startswith(b"PK")

        picked = client.post(f"/series/{series}/export", json={"folder": str(out.parent / "picked")}).json()
        assert picked == {"path": str((out.parent / "picked").resolve() / "Customer X decisions.md")}

        # Exporting again replaces the app's own file; an edited one stops the export.
        client.post(f"/meetings/{second}/decisions", json={"kind": "agreed", "text": "New supplier"})
        assert client.post(f"/series/{series}/export", json={}).status_code == 200
        assert "New supplier" in path.read_text(encoding="utf-8")
        path.write_text("mine", encoding="utf-8")
        refused = client.post(f"/series/{series}/export", json={})
        assert refused.status_code == 409 and str(tmp_path) not in refused.text
        assert path.read_text(encoding="utf-8") == "mine"
        path.unlink()
        assert client.post(f"/series/{series}/export", json={}).status_code == 200

        # Another series whose name gives the same file does not take it over.
        twin = client.post("/series", json={"name": "Customer/X"}).json()["id"]
        client.patch(f"/series/{series}", json={"name": "Customer-X"})
        client.post(f"/series/{series}/export", json={})
        assert client.post(f"/series/{twin}/export", json={}).status_code == 409
        (path.parent / "Customer-X decisions.md").unlink()
        assert client.post(f"/series/{twin}/export", json={}).status_code == 200
    logged = caplog.text
    assert "Delivery" not in logged and "Kari" not in logged and "Customer" not in logged


def test_a_new_series_does_not_replace_the_exported_log_of_a_deleted_one(deps, tmp_path):
    meeting_id = add_meeting(deps, FIRST, "2026-11-20T09:00:00+00:00")
    manifest = tmp_path / "out" / "Decision log" / ".decision-log.json"

    def made(series_id, when):
        conn = deps.connect()
        try:
            conn.execute("UPDATE series SET created_at = ? WHERE id = ?", (when, series_id))
        finally:
            conn.close()

    with client_for(deps) as client:
        client.patch("/settings", json={"export_dir": str(tmp_path / "out")})
        old = client.post("/series", json={"name": "Customer X"}).json()["id"]
        made(old, "2026-11-01T09:00:00+00:00")
        client.post(f"/series/{old}/decisions", json={"kind": "agreed", "text": "Delivery by 20 December"})
        client.put(f"/meetings/{meeting_id}/series", json={"series_id": old})
        path = Path(client.post(f"/series/{old}/export", json={}).json()["path"])
        exported = path.read_bytes()
        client.delete(f"/series/{old}", params={"with_decisions": True})

        new = client.post("/series", json={"name": "Customer X"}).json()["id"]
        assert new == old  # The id comes back, so it cannot tell the two apart.
        made(new, "2100-01-01T09:00:00+00:00")
        assert client.post(f"/series/{new}/export", json={}).status_code == 409

        # The same with what an older version wrote down, which did not say when the series was made.
        written = json.loads(manifest.read_text(encoding="utf-8"))
        for entry in written["files"].values():
            del entry["made"]
        manifest.write_text(json.dumps(written), encoding="utf-8")
        assert client.post(f"/series/{new}/export", json={}).status_code == 409
        assert path.read_bytes() == exported

        # A file of this series from the older version is still replaced.
        made(new, "2026-11-01T09:00:00+00:00")
        assert client.post(f"/series/{new}/export", json={}).status_code == 200


def test_a_series_without_decisions_exports_a_document_that_says_so(deps, tmp_path):
    with client_for(deps) as client:
        client.patch("/settings", json={"export_dir": str(tmp_path / "out")})
        series = client.post("/series", json={"name": "Board"}).json()["id"]
        text_out = client.get(f"/series/{series}/export").json()["text"]
        assert text_out == "# Board: decisions\n\nNo decisions yet.\n"


def test_waiting_and_logged_decisions_carry_the_language_of_their_meeting(deps):
    first = add_meeting(deps, FIRST, "2026-11-20T09:00:00+00:00", language="no")
    second = add_meeting(deps, SECOND, "2026-12-04T09:00:00+00:00")
    with client_for(deps) as client:
        pending = client.get("/decisions/pending").json()
        assert [(p["meeting_id"], p["language"]) for p in pending] == [(second, None), (first, "no")]
        series = client.post("/series", json={"name": "Customer"}).json()["id"]
        client.put(f"/meetings/{first}/series", json={"series_id": series})
        body = {"kind": "agreed", "text": "Delivery by 20 December."}
        client.post(f"/meetings/{first}/decisions", json=body)
        logged = client.get(f"/series/{series}/decisions").json()[0]["versions"][0]
        assert logged["meeting_language"] == "no"

        # A summary asked for in another language: what comes from it is not in the meeting's.
        conn = deps.connect()
        store.update_meeting(conn, first, other_language=1)
        conn.close()
        meeting = client.get(f"/meetings/{first}").json()["meeting"]
        assert (meeting["language"], meeting["text_language"]) == ("no", None)
        assert [p["language"] for p in client.get("/decisions/pending").json()] == [None, None]
        logged = client.get(f"/series/{series}/decisions").json()[0]["versions"][0]
        assert logged["meeting_language"] is None


def test_meetings_with_decisions_nobody_answered_are_listed_until_they_are(deps):
    first = add_meeting(deps, FIRST, "2026-11-20T09:00:00+00:00", title="Older")
    second = add_meeting(deps, SECOND, "2026-12-04T09:00:00+00:00", title="Newer")
    add_meeting(deps, "## Decisions\n- None\n", "2026-12-05T09:00:00+00:00")
    add_meeting(deps, "", "2026-12-06T09:00:00+00:00")
    with client_for(deps) as client:
        pending = client.get("/decisions/pending").json()
        assert [(p["meeting_id"], p["title"], p["series_id"], p["count"]) for p in pending] == [
            (second, "Newer", None, 2),
            (first, "Older", None, 2),
        ]
        series = client.post("/series", json={"name": "Customer X"}).json()["id"]
        client.put(f"/meetings/{first}/series", json={"series_id": series})
        one, two = client.get(f"/meetings/{first}/decisions").json()["found"]
        body = {"kind": "agreed", "text": one["text"], "candidate_key": one["key"]}
        client.post(f"/meetings/{first}/decisions", json=body)
        assert [(p["meeting_id"], p["count"]) for p in client.get("/decisions/pending").json()] == [
            (second, 2),
            (first, 1),
        ]
        client.put(f"/meetings/{first}/decisions/found", json={"key": two["key"], "outcome": "ignored"})
        assert [p["meeting_id"] for p in client.get("/decisions/pending").json()] == [second]


def test_a_decision_that_waits_in_an_old_meeting_is_listed_however_many_came_after(deps):
    old = add_meeting(deps, FIRST, "2026-01-05T09:00:00+00:00", title="Old")
    for day in range(1, 41):
        add_meeting(deps, "", f"2026-{2 + day // 29:02}-{1 + day % 28:02}T09:00:00+00:00")
    with client_for(deps) as client:
        assert [p["meeting_id"] for p in client.get("/decisions/pending").json()] == [old]
        client.patch(f"/meetings/{old}", json={"archived": True})
        assert client.get("/decisions/pending").json() == []


def test_a_decision_is_added_by_hand_without_a_meeting(deps):
    with client_for(deps) as client:
        series = client.post("/series", json={"name": "Customer X"}).json()["id"]
        other = client.post("/series", json={"name": "Customer Y"}).json()["id"]
        made = client.post(
            f"/series/{series}/decisions",
            json={"kind": "agreed", "text": "Exports never hold the transcript.", "decided_on": "2026-12-01"},
        )
        assert made.status_code == 201
        (decision,) = made.json()
        (version,) = decision["versions"]
        assert (decision["number"], version["meeting_id"], version["decided_on"]) == (1, None, "2026-12-01")

        changed = client.post(
            f"/series/{series}/decisions",
            json={"kind": "changed", "text": "Exports hold it on request.", "decision_id": decision["id"]},
        ).json()
        assert (changed[0]["status"], len(changed[0]["versions"])) == ("changed", 2)

        body = {"kind": "changed", "text": "x", "decision_id": decision["id"]}
        assert client.post(f"/series/{other}/decisions", json=body).status_code == 409
        new = {"kind": "dropped", "text": "x"}
        assert client.post(f"/series/{series}/decisions", json=new).status_code == 409
        assert client.post("/series/999/decisions", json={"kind": "agreed", "text": "x"}).status_code == 404


def test_the_kind_of_a_version_is_corrected_but_the_first_stays_agreed(deps):
    with client_for(deps) as client:
        series = client.post("/series", json={"name": "Customer X"}).json()["id"]
        url = f"/series/{series}/decisions"
        first = client.post(url, json={"kind": "agreed", "text": "Ship in May.", "decided_on": "2026-12-01"})
        decision = first.json()[0]
        body = {"kind": "changed", "text": "Ship in June.", "decision_id": decision["id"]}
        later = client.post(url, json=body).json()[0]["versions"][0]["id"]
        conn = deps.connect()
        before = store.revision(conn)

        assert client.patch(f"/decisions/versions/{later}", json={"kind": "dropped"}).status_code == 204
        assert client.get(url).json()[0]["status"] == "dropped"
        assert store.revision(conn) > before

        oldest = decision["versions"][0]["id"]
        assert client.patch(f"/decisions/versions/{oldest}", json={"kind": "changed"}).status_code == 409
        assert client.patch(f"/decisions/versions/{oldest}", json={"kind": "agreed"}).status_code == 204
        assert client.patch("/decisions/versions/999", json={"kind": "agreed"}).status_code == 404
        assert client.get(url).json()[0]["versions"][0]["meeting_title"] is None

        assert client.patch(f"/decisions/versions/{later}", json={"text": "Ship in July."}).status_code == 204
        assert client.patch(f"/decisions/versions/{oldest}", json={"text": "In April."}).status_code == 204
        assert client.patch(f"/decisions/versions/{oldest}", json={"text": " "}).status_code == 422
        (corrected,) = client.get(url).json()
        assert [v["text"] for v in corrected["versions"]] == ["Ship in July.", "In April."]
        assert (corrected["title"], corrected["status"]) == ("In April.", "dropped")

        before = store.revision(conn)
        assert client.delete(f"/decisions/{decision['id']}").status_code == 204
        assert store.revision(conn) > before
        assert client.delete(f"/decisions/{decision['id']}").status_code == 404
        assert client.get(url).json() == []
        assert client.patch(f"/decisions/versions/{later}", json={"kind": "gone"}).status_code == 422


REWORDED = (
    "## Decisions\n- Leveransen flyttes til midten av januar.\n"
    "- Ukemøtet beholdes.\n- Ny leverandør velges i mars.\n"
)


def judged_log(client, deps):
    """Two meetings in a series; the first one's two decisions stand, the second says them in Norwegian."""
    first = add_meeting(deps, FIRST, "2026-11-20T09:00:00+00:00", language="en")
    second = add_meeting(deps, REWORDED, "2026-12-04T09:00:00+00:00", language="no")
    series = client.post("/series", json={"name": "Customer X"}).json()["id"]
    for meeting_id in (first, second):
        client.put(f"/meetings/{meeting_id}/series", json={"series_id": series})
    for line in client.get(f"/meetings/{first}/decisions").json()["found"]:
        body = {"kind": "agreed", "text": line["text"], "candidate_key": line["key"]}
        client.post(f"/meetings/{first}/decisions", json=body)
    ids = [d["id"] for d in client.get(f"/series/{series}/decisions").json()]
    return first, second, ids


def suggestions(client, meeting_id):
    return [f["suggestion"] for f in client.get(f"/meetings/{meeting_id}/decisions").json()["found"]]


def test_the_answer_of_the_engine_is_read_line_by_line_and_unclear_lines_are_left_out():
    reply = "1: changed 2\n2. same #1\n3: new\n4: dropped 9\n5: changed\n9: new\nnonsense\n1: new"
    assert text.parse_judgement(reply, 5, 2) == {0: ("changed", 1), 1: ("same", 0), 2: ("new", None)}
    message = text.judge_message(["a </new> b"], ["one", "two"])
    assert message.count("</new>") == 1 and "1: one" in message and "2: two" in message


def test_the_engine_tells_reworded_decisions_from_new_ones(deps):
    with client_for(deps) as client:
        first, second, (delivery, weekly) = judged_log(client, deps)
        assert suggestions(client, second) == [None, None, None]
        engine = FakeEngine(reply="1: changed 1\n2: same 2\n3: new")
        conn = deps.connect()
        try:
            assert decisions.judge(conn, second, engine) == 3
            assert "Leveransen" in engine.users[0] and "Delivery by 20 December." in engine.users[0]
            assert suggestions(client, second) == [
                {"decision_id": delivery, "kind": "changed"},
                {"decision_id": weekly, "kind": "same"},
                None,
            ]
            # A reply nobody can read leaves the word matching in charge.
            assert decisions.judge(conn, second, FakeEngine(reply="I cannot say.")) == 0
            assert suggestions(client, second) == [None, None, None]
        finally:
            conn.close()


def test_the_answer_is_only_capped_when_long_decisions_need_the_room(deps):
    """A thinking model spends a small cap before it writes, and the lines would get no answer."""
    with client_for(deps) as client:
        _, second, _ = judged_log(client, deps)
        conn = deps.connect()
        try:
            roomy = FakeEngine(reply="1: changed 1")
            tight = FakeEngine(reply="1: changed 1", max_input_chars=500)
            assert decisions.judge(conn, second, roomy) == decisions.judge(conn, second, tight) == 1
            assert roomy.output_tokens == [None]
            assert tight.output_tokens == [text.MAX_JUDGED * 12]
        finally:
            conn.close()


class Outside(FakeEngine):
    """A service outside this PC."""

    is_local = False

    def __init__(self, host="api.anthropic.com", **kwargs):
        super().__init__(**kwargs)
        self.host = host


def sent_to(settings, engine="openai", **changes):
    """What is stored with a summary that the service in these settings wrote."""
    changed = dataclasses.replace(settings, **changes)
    return {"engine": engine, "model": "m", "template_id": None, **pipeline.writer(changed, engine)}


def test_a_service_outside_this_pc_only_sees_decisions_from_meetings_it_already_read(deps):
    with client_for(deps) as client:
        first, second, (delivery, weekly) = judged_log(client, deps)
        conn = deps.connect()
        try:
            engine = Outside(reply="1: changed 1")
            assert decisions.judge(conn, second, engine) == 0
            assert engine.calls == []
            store.add_summary(conn, first, body_markdown=FIRST, **sent_to(deps.settings, "claude_api"))
            assert decisions.judge(conn, second, engine) == 1
            assert len(engine.calls) == 1
            assert suggestions(client, second)[0] == {"decision_id": delivery, "kind": "changed"}
            # A decision added by hand never left this PC: it is not shown, and shared words decide here.
            series = store.get_meeting(conn, second).series_id
            decisions.record_by_hand(conn, series, "2026-11-25", kind="agreed", body="Budget is fixed.")
            engine = Outside(reply="1: changed 1\n3: new")
            decisions.judge(conn, second, engine)
            assert "Budget" not in engine.users[0]
            kinds = conn.execute("SELECT kind FROM decision_judgements WHERE meeting_id = ?", (second,))
            assert sorted(r[0] for r in kinds) == ["changed", "new"]
        finally:
            conn.close()


def test_a_new_service_does_not_see_decisions_from_meetings_only_the_old_one_read(deps):
    with client_for(deps) as client:
        first, second, _ = judged_log(client, deps)
        conn = deps.connect()

        def sees(host):
            engine = Outside(host, reply="1: changed 1\n3: new")
            decisions.judge(conn, second, engine)
            return len(engine.calls) == 1

        try:
            old = sent_to(deps.settings, openai_base_url="https://api.old.example/v1", openai_name="Old one")
            store.add_summary(conn, first, body_markdown=FIRST, **old)
            # Also after the person gives the service another name: only its address counts.
            assert sees("api.old.example")
            for other in ("api.new.example", "old.example", "api.anthropic.com"):
                assert not sees(other)
            assert decisions.log_found_if_new(conn, second) == 0

            # Once the new service has read the meeting too, it sees what was decided there.
            unnamed = sent_to(deps.settings, openai_base_url="https://api.new.example/v1", openai_name="")
            store.add_summary(conn, first, body_markdown=FIRST, **unnamed)
            assert sees("api.new.example") and sees("api.old.example")
        finally:
            conn.close()


def test_a_decision_stays_here_when_it_is_not_known_which_service_read_its_meeting(deps):
    with client_for(deps) as client:
        first, second, _ = judged_log(client, deps)
        conn = deps.connect()
        try:
            on_this_pc = sent_to(deps.settings, openai_base_url="http://127.0.0.1:1234/v1")
            unknown = {**sent_to(deps.settings, "claude_api"), "destination": None}
            for stored in (on_this_pc, unknown):
                store.add_summary(conn, first, body_markdown=FIRST, **stored)
            engine = Outside()
            assert decisions.judge(conn, second, engine) == 0
            assert engine.calls == []
        finally:
            conn.close()


def test_a_decision_from_two_meetings_is_only_seen_by_a_service_that_read_both(deps):
    with client_for(deps) as client:
        first, second, (delivery, weekly) = judged_log(client, deps)
        conn = deps.connect()
        try:
            series = store.get_meeting(conn, second).series_id
            between = add_meeting(deps, None, "2026-11-27T09:00:00+00:00")
            client.put(f"/meetings/{between}/series", json={"series_id": series})
            body = {"kind": "changed", "text": "Delivery by 23 December.", "decision_id": delivery}
            client.post(f"/meetings/{between}/decisions", json=body)
            claude = sent_to(deps.settings, "claude_api")
            store.add_summary(conn, first, body_markdown=FIRST, **claude)

            engine = Outside(reply="1: same 1")
            decisions.judge(conn, second, engine)
            assert "Delivery" not in engine.users[0].split("</standing>")[0]

            store.add_summary(conn, between, body_markdown="Notes", **claude)
            decisions.judge(conn, second, engine)
            assert "Delivery by 23 December." in engine.users[1].split("</standing>")[0]
        finally:
            conn.close()


def test_a_decision_written_by_hand_does_not_stop_new_ones_from_being_logged(deps):
    """An engine outside this PC never sees it; a line about it waits, and the others go in the log."""
    notes = "## Decisions\n- The budget is raised to 50 000.\n- Coffee is free on Fridays."
    with client_for(deps) as client:
        conn = deps.connect()
        try:
            series = client.post("/series", json={"name": "Customer X"}).json()["id"]
            decisions.record_by_hand(conn, series, "2026-11-25", kind="agreed", body="Budget is fixed.")
            claude = sent_to(deps.settings, "claude_api")
            for day in ("2026-12-04", "2026-12-11"):
                meeting = add_meeting(deps, None, f"{day}T09:00:00+00:00", language="en")
                client.put(f"/meetings/{meeting}/series", json={"series_id": series})
                store.add_summary(conn, meeting, body_markdown=notes.replace("Fridays", day), **claude)
                engine = Outside(reply="1: new\n2: new")
                decisions.judge(conn, meeting, engine)
                assert decisions.log_found_if_new(conn, meeting) == 1
                found = client.get(f"/meetings/{meeting}/decisions").json()["found"]
                assert [(f["outcome"], f["unchecked"]) for f in found] == [(None, True), ("recorded", False)]
                if day == "2026-12-04":
                    assert engine.calls == [], "there was nothing to show it"
            standing = engine.users[0].split("</standing>")[0]
            assert "Coffee is free on 2026-12-04." in standing and "Budget" not in standing
        finally:
            conn.close()


def test_a_line_about_what_a_decision_said_before_it_was_changed_waits(deps):
    """The newest text only says what changed, so the older ones and their language count too."""
    with client_for(deps) as client:
        first, second, (delivery, _) = judged_log(client, deps)
        conn = deps.connect()
        try:
            series = store.get_meeting(conn, second).series_id
            decisions.record_by_hand(
                conn, series, "2026-11-25", kind="changed", body="Moved to January.", decision_id=delivery
            )
            notes = "## Decisions\n- The delivery is cancelled.\n- Coffee is free on Fridays."
            third = add_meeting(deps, notes, "2026-12-11T09:00:00+00:00", language="en")
            client.put(f"/meetings/{third}/series", json={"series_id": series})
            decisions.judge(conn, third, Outside())
            assert decisions.log_found_if_new(conn, third) == 1
            found = client.get(f"/meetings/{third}/decisions").json()["found"]
            assert [(f["outcome"], f["unchecked"]) for f in found] == [(None, True), ("recorded", False)]

            conn.execute("DELETE FROM decision_versions WHERE decision_id != ?", (delivery,))
            assert decisions.judge(conn, second, Outside()) == 0, "the first version was in English"
        finally:
            conn.close()


def test_shared_words_decide_nothing_about_a_decision_in_another_language(deps):
    """The new service may not see the English decisions, so the Norwegian lines about them wait."""
    with client_for(deps) as client:
        first, second, _ = judged_log(client, deps)
        conn = deps.connect()
        try:
            for language, new in (("en", 0), ("no", 3), (None, 3)):
                store.update_meeting(conn, first, language=language)
                decisions.judge(conn, second, Outside())
                assert conn.execute("SELECT COUNT(*) FROM decision_judgements").fetchone()[0] == new
            # An engine on this PC sees them all, so its word counts.
            store.update_meeting(conn, first, language="en")
            decisions.judge(conn, second, FakeEngine(reply="1: changed 1\n2: same 2\n3: new"))
            assert decisions.log_found_if_new(conn, second) == 2
        finally:
            conn.close()


def test_the_language_of_the_summary_counts_and_not_only_that_of_the_meeting(deps):
    """A meeting type can ask for another language than the meeting's, and the app does not know which. So a
    line waits unless the same type asked for both summaries, of meetings in one language."""
    with client_for(deps) as client:
        first, second, _ = judged_log(client, deps)
        general, english, french = (t["id"] for t in client.get("/templates").json()[:3])
        conn = deps.connect()
        store.set_template_prompt(conn, english, "Write in English.")
        store.set_template_prompt(conn, french, "Write in French.")

        def wrote(meeting, *types, language="no"):
            """The meeting gets a summary by each of these types, the last one is its latest."""
            conn.execute("DELETE FROM summaries WHERE meeting_id = ?", (meeting,))
            store.update_meeting(conn, meeting, language=language)
            for type_id in types:
                store.add_summary(
                    conn, meeting, engine="ollama", model="m", template_id=type_id, body_markdown=REWORDED,
                    other_language=type_id != general,
                )

        def logged():
            decisions.judge(conn, second, Outside())
            return conn.execute("SELECT COUNT(*) FROM decision_judgements").fetchone()[0]

        try:
            for theirs, mine, new in (
                ([general], [general], 3),
                ([english], [general], 0),
                ([general], [english], 0),
                ([english], [english], 3),
                ([english], [french], 0),
                # The log can have what an earlier summary said. This meeting's lines are from its latest one.
                ([english, general], [general], 0),
                ([general, general], [english, general], 3),
            ):
                wrote(first, *theirs)
                wrote(second, *mine)
                assert logged() == new, (theirs, mine)
            # Instructions can name a language without asking for it, so the meetings' languages count too.
            wrote(first, english, language="de")
            wrote(second, english)
            assert logged() == 0
            # The first was taken to be in another language when its summary was written.
            wrote(first, general)
            wrote(second, general)
            conn.execute("UPDATE summaries SET created_at = '2026-11-20T10:00:00+00:00'")
            job = store.enqueue_job(conn, first, step="transcribe", kind="redo", language="no")
            assert logged() == 3, "not transcribed again yet"
            store.update_job(conn, job.id, step="label")
            assert logged() == 0
            store.delete_job(conn, job.id)
            # Summaries from before the app kept it, with a type that is deleted: nobody knows.
            conn.execute("UPDATE summaries SET template_id = NULL")
            store.update_meeting(conn, first, other_language=None)
            assert logged() == 0
        finally:
            conn.close()


def test_a_comparison_counts_as_read_when_the_whole_meeting_was_sent(deps):
    with client_for(deps) as client:
        first, second, _ = judged_log(client, deps)
        conn = deps.connect()

        def sees():
            engine = Outside(reply="1: same 1")
            decisions.judge(conn, second, engine)
            return len(engine.calls) == 1

        def compare(with_transcript, **kwargs):
            result = json.dumps({"transcript_used": with_transcript})
            stored = {**sent_to(deps.settings, "claude_api"), **kwargs}
            return store.add_comparison(conn, first, result_json=result, draft_markdown="Notes", **stored)

        try:
            store.replace_segments(conn, first, [Segment(0, 1000, "Delivery by 20 December.", "mic", "me")])
            # The transcript was too long for the service, so it only got the notes.
            compare(False)
            assert not sees()
            # An update with the person's choices sends the draft and nothing else.
            on_this_pc = compare(True, destination="this PC")
            compare(True, updated_from_id=on_this_pc.id)
            assert not sees()
            compare(True)
            assert sees()

            # Without a transcript the notes are all there is.
            conn.execute("DELETE FROM comparisons")
            assert not sees()
            compare(False)
            assert not sees()
            store.replace_segments(conn, first, [])
            assert sees()
        finally:
            conn.close()


def test_the_decisions_the_lines_are_most_likely_about_come_first_and_then_the_newest():
    standing = [
        "Budsjettet er 40 000 kroner",
        "The kitchen is painted blue",
        "The report is sent in March",
        "The report has two parts",
        "Lunch is at noon",
    ]
    assert text.most_likely(["We raise the budsjett"], standing, 1) == {0}
    # The rarest shared word counts most, and each line has its turn.
    assert text.most_likely(["The report is sent in May"], standing, 1) == {2}
    assert text.most_likely(["The report is sent in May", "A green kitchen"], standing, 2) == {1, 2}
    # With as much in common the newer one comes first.
    assert text.most_likely(["A report"], standing, 1) == {3}
    # Filler words say nothing, so the newest fill what is left.
    assert text.most_likely(["The parking is free"], standing, 2) == {3, 4}
    assert text.most_likely([], standing, 2) == {3, 4}
    assert text.most_likely(["The parking is free"], standing, 9) == {0, 1, 2, 3, 4}


def test_a_line_is_about_none_of_the_decisions_only_when_no_word_is_shared():
    left_out = ["Prisen er 400 kroner", "Møter holdes på mandag", "The buses are blue", "Anna's plan stays"]
    left_out += ["We will not do this", "Tilbudet gjelder til 2027"]

    def about_none(line):
        return text.about_none([line], left_out) == {0}

    assert about_none("Kaffen er gratis") and about_none("The room is painted")
    # The same word with another ending, also the other way round.
    for line in ("Ny pris: 500 euro", "Møtet flyttes til tirsdag", "The bus is late", "Planlegging nå"):
        assert not about_none(line), line
    # Numbers and the letters after an apostrophe are no words with an ending.
    assert not about_none("400 it is") and about_none("4000 it is") and about_none("Kaffe i 2026")
    assert about_none("Kari's laptop")
    # Only filler words.
    assert not about_none("We will not do this") and not about_none("We will do it")
    assert text.about_none(["We will do it", "Coffee"], []) == {0, 1}
    # In some scripts words are written together, or are too short to compare without their ending.
    for line in ("バスは月曜日に出る", "预算是五万", "예산은 5만", "बजट तय है"):
        assert not about_none(line), line
    assert text.about_none(["KPI 120"], ["来期のKPIを見直す"]) == set()


class Reader(FakeEngine):
    """Says of each line which shown decision is about the same room; the others are new."""

    def complete(self, system, user, **limits):
        super().complete(system, user, **limits)
        standing, new = user.split("</standing>")
        rooms = {body.split()[1]: n for n, body in re.findall(r"^(\d+): (Room .*)$", standing, re.M)}
        lines = re.findall(r"^(\d+): (.*)$", new, re.M)
        about = [(n, rooms.get(body.split()[1])) for n, body in lines]
        return "\n".join(f"{n}: changed {room}" if room else f"{n}: new" for n, room in about)


def rooms_log(client, deps, conn, count, lines):
    """A series with one standing decision for each room from 101, and a later meeting with these lines."""
    series = client.post("/series", json={"name": "Rooms"}).json()["id"]
    ids = []
    for i in range(count):
        day, body = f"2026-{1 + i // 28:02}-{1 + i % 28:02}", f"Room {101 + i} gets a lamp."
        ids.append(decisions.record_by_hand(conn, series, day, kind="agreed", body=body).decision_id)
    notes = "## Decisions\n" + "".join(f"- {line}\n" for line in lines)
    meeting = add_meeting(deps, notes, "2026-12-04T09:00:00+00:00")
    client.put(f"/meetings/{meeting}/series", json={"series_id": series})
    return meeting, ids


def test_in_a_long_series_the_engine_sees_the_decisions_the_lines_are_about(deps):
    lines = ["Room 165 stays dark.", "Room 103 gets two lamps.", "Coffee is free on Fridays."]
    with client_for(deps) as client:
        conn = deps.connect()
        try:
            meeting, ids = rooms_log(client, deps, conn, 65, lines)
            engine = Reader()
            assert decisions.judge(conn, meeting, engine) == 3
            assert engine.users[0].split("</standing>")[0].count("gets a lamp") == text.MAX_JUDGED
            assert decisions.log_found_if_new(conn, meeting) == 1
            found = client.get(f"/meetings/{meeting}/decisions").json()["found"]
            about = [f["suggestion"] and f["suggestion"]["decision_id"] for f in found]
            assert about == [ids[64], ids[2], None]
            assert [f["outcome"] for f in found] == [None, None, "recorded"]
            assert not any(f["unchecked"] for f in found)
        finally:
            conn.close()


def test_a_line_that_may_be_about_a_decision_left_out_waits_and_says_so(deps):
    with client_for(deps) as client:
        conn = deps.connect()
        try:
            meeting, _ = rooms_log(client, deps, conn, 65, ["Room 300 needs paint."])
            decisions.judge(conn, meeting, Reader())
            assert decisions.log_found_if_new(conn, meeting) == 0
            (line,) = client.get(f"/meetings/{meeting}/decisions").json()["found"]
            assert (line["suggestion"], line["outcome"], line["unchecked"]) == (None, None, True)
            decisions.set_aside(conn, meeting, line["key"], "ignored")
            (line,) = client.get(f"/meetings/{meeting}/decisions").json()["found"]
            assert not line["unchecked"]
        finally:
            conn.close()


def test_an_old_decision_that_was_changed_lately_is_among_the_newest(deps):
    with client_for(deps) as client:
        conn = deps.connect()
        try:
            meeting, ids = rooms_log(client, deps, conn, 65, ["Coffee is free on Fridays."])
            series = store.get_meeting(conn, meeting).series_id
            decisions.record_by_hand(
                conn, series, "2026-11-01", kind="changed", body="Room 102 gets a door.", decision_id=ids[1]
            )
            engine = Reader()
            decisions.judge(conn, meeting, engine)
            assert "Room 102 gets a door" in engine.users[0] and "Room 103" not in engine.users[0]
        finally:
            conn.close()


def test_a_meeting_put_in_a_long_series_later_was_never_compared(deps):
    """The engine was not asked, but shared words can still give a suggestion."""
    with client_for(deps) as client:
        conn = deps.connect()
        try:
            lines = ["Coffee is free on Fridays.", "Room 102 gets a lamp"]
            meeting, ids = rooms_log(client, deps, conn, 65, lines)
            found = client.get(f"/meetings/{meeting}/decisions").json()["found"]
            assert [f["unchecked"] for f in found] == [True, False]
            assert found[1]["suggestion"] == {"decision_id": ids[1], "kind": "same"}
        finally:
            conn.close()


def test_a_shorter_series_is_shown_whole_and_in_order(deps):
    with client_for(deps) as client:
        conn = deps.connect()
        try:
            meeting, _ = rooms_log(client, deps, conn, text.MAX_JUDGED, ["Room 300 needs paint."])
            (line,) = client.get(f"/meetings/{meeting}/decisions").json()["found"]
            assert line["unchecked"], "nobody has compared it yet"
            engine = Reader()
            decisions.judge(conn, meeting, engine)
            rooms = [f"Room {101 + i} gets a lamp." for i in range(text.MAX_JUDGED)]
            assert engine.users == [text.judge_message(["Room 300 needs paint."], rooms)]
            assert decisions.log_found_if_new(conn, meeting) == 1
        finally:
            conn.close()


def test_a_long_series_shows_an_engine_outside_this_pc_no_more_than_before(deps):
    """The most likely decision was written by hand, so it stays here, and the line about it waits."""
    class OutsideReader(Reader):
        is_local = False
        host = "api.anthropic.com"

    with client_for(deps) as client:
        conn = deps.connect()
        try:
            meeting, ids = rooms_log(client, deps, conn, 70, ["Room 170 stays dark.", "Coffee is free."])
            sent = add_meeting(deps, FIRST, "2026-11-20T09:00:00+00:00")
            store.add_summary(conn, sent, body_markdown=FIRST, **sent_to(deps.settings, "claude_api"))
            conn.execute(
                "UPDATE decision_versions SET meeting_id = ? WHERE decision_id != ?", (sent, ids[-1])
            )
            engine = OutsideReader()
            decisions.judge(conn, meeting, engine)
            shown = engine.users[0].split("</standing>")[0]
            assert "Room 170" not in shown and shown.count("gets a lamp") == text.MAX_JUDGED
            assert decisions.log_found_if_new(conn, meeting) == 1
            found = client.get(f"/meetings/{meeting}/decisions").json()["found"]
            assert [(f["outcome"], f["unchecked"]) for f in found] == [(None, True), ("recorded", False)]
        finally:
            conn.close()


def test_new_decisions_are_logged_and_repeats_marked_but_changes_wait_for_the_person(deps):
    with client_for(deps) as client:
        first, second, (delivery, weekly) = judged_log(client, deps)
        conn = deps.connect()
        try:
            decisions.judge(conn, second, FakeEngine(reply="1: changed 1\n2: same 2\n3: new"))
            assert decisions.log_found_if_new(conn, second) == 2
            found = client.get(f"/meetings/{second}/decisions").json()["found"]
            assert [f["outcome"] for f in found] == [None, "same", "recorded"]
            log = client.get(f"/series/{store.get_meeting(conn, second).series_id}/decisions").json()
            assert len(log) == 3 and log[-1]["versions"][0]["meeting_title"] == "Customer sync"
            # A redo keeps what is there, and what the person settled since.
            decisions.set_aside(conn, second, found[0]["key"], "ignored")
            assert decisions.log_found_if_new(conn, second) == 0
            assert len(client.get(f"/series/{log[0]['series_id']}/decisions").json()) == 3
        finally:
            conn.close()


def test_with_an_empty_log_every_line_of_the_first_meeting_is_logged(deps):
    with client_for(deps) as client:
        meeting = add_meeting(deps, FIRST, "2026-11-20T09:00:00+00:00")
        series = client.post("/series", json={"name": "Customer X"}).json()["id"]
        conn = deps.connect()
        try:
            assert decisions.log_found_if_new(conn, meeting) == 0
            client.put(f"/meetings/{meeting}/series", json={"series_id": series})
            assert decisions.log_found_if_new(conn, meeting) == 2
            titles = [d["title"] for d in client.get(f"/series/{series}/decisions").json()]
            assert len(titles) == 2
        finally:
            conn.close()


def test_correcting_a_meetings_date_moves_what_it_put_in_the_log(deps):
    agreed = add_meeting(deps, FIRST, "2026-11-20T09:00:00+00:00")
    later = add_meeting(deps, SECOND, "2026-11-27T09:00:00+00:00")
    imported = add_meeting(deps, SECOND, "2026-12-23T09:00:00+00:00")
    with client_for(deps) as client:
        series = client.post("/series", json={"name": "Customer X"}).json()["id"]
        for meeting in (agreed, later, imported):
            client.put(f"/meetings/{meeting}/series", json={"series_id": series})
        conn = deps.connect()
        try:
            first = decisions.record(conn, agreed, kind="agreed", body="Delivery by 20 December.")
            decisions.record(
                conn, imported, kind="changed", body="Delivery 15 January.", decision_id=first.decision_id
            )
            decisions.record(
                conn, later, kind="dropped", body="No delivery.", decision_id=first.decision_id
            )
        finally:
            conn.close()
        assert client.get(f"/series/{series}/decisions").json()[0]["status"] == "changed"

        # An imported recording gets the day of the import until the person corrects it.
        moved = client.patch(f"/meetings/{imported}", json={"started_at": "2026-11-24T09:00:00Z"})
        assert moved.status_code == 200
        decision = client.get(f"/series/{series}/decisions").json()[0]
        assert sorted(v["decided_on"] for v in decision["versions"]) == [
            "2026-11-20",
            "2026-11-24",
            "2026-11-27",
        ]
        # The meeting of the 27th has the last word now.
        assert decision["status"] == "dropped"


@pytest.mark.parametrize("label", ["Speaker 12", "Speaker 1/2", "speaker 3"])
def test_a_title_is_never_cut_inside_a_speakers_label(label):
    for before in range(60, 90):
        line = "x" * (before - 1) + f" {label} takes the paper cups to the harbour"
        title = text.title_of(line)
        assert len(title) <= text.MAX_TITLE_CHARS
        kept = title.removesuffix("…")[before:]
        assert not kept or kept.startswith(label)
        assert text.is_cut_from(title, line)
        assert not text.is_cut_from(title, "y" + line) and not text.is_cut_from(line, line)


def test_a_title_that_was_cut_inside_a_label_shows_no_other_speaker(deps):
    conn = deps.connect()
    series = decisions.create_series(conn, "Weekly sync")
    meeting_id = add_meeting(deps, None, "2026-11-20T09:00:00+00:00", "One")
    store.update_meeting(conn, meeting_id, series_id=series.id)
    for label, name in (("Speaker 1", "Anna"), ("Speaker 12", "Bo")):
        conn.execute(
            "INSERT INTO speakers (meeting_id, label, display_name) VALUES (?, ?, ?)",
            (meeting_id, label, name),
        )
    fits = "x" * 68 + " Speaker 12 sends it"
    decisions.record(conn, meeting_id, kind="agreed", body=fits, person=None)
    body = "x" * 69 + " Speaker 12 sends it"
    logged = decisions.record(conn, meeting_id, kind="agreed", body=body, person=None)
    by_hand = decisions.record(conn, meeting_id, kind="agreed", body=body, person=None)
    conn.execute(
        "UPDATE decision_versions SET meeting_id = NULL WHERE decision_id = ?", (by_hand.decision_id,)
    )
    # As 0.5.0 saved it.
    for decision_id in (logged.decision_id, by_hand.decision_id):
        conn.execute("UPDATE decisions SET title = ? WHERE id = ?", (body[:79] + "…", decision_id))

    def titles():
        return [d.title for d in decisions.series_decisions(conn, series.id)]

    shown = ["x" * 68 + " Bo…", "x" * 69 + "…", "x" * 69 + "…"]
    assert titles() == shown
    assert app.delete_meeting(deps, conn, store.get_meeting(conn, meeting_id))
    assert titles() == shown


def test_a_logged_decision_keeps_its_names_when_its_meeting_is_deleted(deps):
    meetings = [
        add_meeting(deps, None, f"2026-11-{day}T09:00:00+00:00", title)
        for day, title in ((20, "One"), (27, "Two"))
    ]
    conn = deps.connect()
    series = decisions.create_series(conn, "Weekly sync")
    for meeting_id, name in zip(meetings, ("Anna", "Bo"), strict=True):
        store.update_meeting(conn, meeting_id, series_id=series.id)
        conn.execute(
            "INSERT INTO speakers (meeting_id, label, display_name) VALUES (?, 'Speaker 2', ?)",
            (meeting_id, name),
        )
    first, second = meetings
    plan = decisions.record(conn, first, kind="agreed", body="Speaker 2 sends the plan", person="Speaker 2")
    decisions.record(
        conn,
        second,
        kind="changed",
        body="Speaker 2 sends it",
        person="Speaker 2",
        decision_id=plan.decision_id,
    )

    def logged():
        found = decisions.series_decisions(conn, series.id)
        return [(d.title, [(v.text, v.person) for v in d.versions]) for d in found]

    before = logged()
    assert before == [("Anna sends the plan", [("Bo sends it", "Bo"), ("Anna sends the plan", "Anna")])]

    # A rule for old meetings leaves a protected one, and its texts, as they are.
    store.update_meeting(conn, first, keep=True)
    assert not app.delete_meeting(deps, conn, store.get_meeting(conn, first), only_if_open=True)
    raw = conn.execute("SELECT text FROM decision_versions WHERE meeting_id = ?", (first,)).fetchone()[0]
    assert raw == "Speaker 2 sends the plan"

    assert app.delete_meeting(deps, conn, store.get_meeting(conn, second), only_if_open=True)
    assert logged() == before
    assert app.delete_meeting(deps, conn, store.get_meeting(conn, first))
    assert logged() == before


def test_what_a_deleted_meeting_leaves_in_the_log_names_the_user_and_keeps_typed_names(deps):
    meeting_id = add_meeting(deps, None, "2026-11-20T09:00:00+00:00")
    conn = deps.connect()
    series = decisions.create_series(conn, "Weekly sync")
    store.update_meeting(conn, meeting_id, series_id=series.id)
    conn.execute(
        "INSERT INTO speakers (meeting_id, label, display_name, is_me) VALUES (?, 'me', 'Kari', 1)",
        (meeting_id,),
    )
    decisions.record(conn, meeting_id, kind="agreed", body="We move", person="me")
    decisions.record(conn, meeting_id, kind="agreed", body="We stay", person="Meg")
    decisions.record_by_hand(conn, series.id, kind="agreed", body="Speaker 2 stays", decided_on="2026-11-21")

    assert app.delete_meeting(deps, conn, store.get_meeting(conn, meeting_id))
    found = decisions.series_decisions(conn, series.id)
    assert [(d.title, d.versions[0].person) for d in found] == [
        ("We move", "Kari"),
        ("We stay", "Meg"),
        ("Speaker 2 stays", None),
    ]

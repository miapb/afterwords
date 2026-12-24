import json
import logging
from pathlib import Path

from fakes import FakeEngine
from meetingnotes import decisions, store
from meetingnotes.core import decisions as text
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


def add_meeting(deps, summary, started_at, title="Customer sync"):
    conn = deps.connect()
    try:
        meeting = store.create_meeting(
            conn, title=title, space="work", engine="ollama", started_at=started_at
        )
        store.update_meeting(conn, meeting.id, status="done")
        if summary:
            store.add_summary(
                conn, meeting.id, engine="ollama", model="m", template_id=None, body_markdown=summary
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
    """Two meetings in a series; the first one's two decisions stand, the second says them in other words."""
    first = add_meeting(deps, FIRST, "2026-11-20T09:00:00+00:00")
    second = add_meeting(deps, REWORDED, "2026-12-04T09:00:00+00:00")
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


def test_an_engine_outside_this_pc_only_sees_decisions_from_meetings_it_already_read(deps):
    class Outside(FakeEngine):
        is_local = False

    with client_for(deps) as client:
        first, second, (delivery, weekly) = judged_log(client, deps)
        conn = deps.connect()
        try:
            engine = Outside(reply="1: changed 1")
            assert decisions.judge(conn, second, engine) == 0
            assert engine.calls == []
            store.add_summary(
                conn, first, engine="claude_api", model="m", template_id=None, body_markdown=FIRST
            )
            assert decisions.judge(conn, second, engine) == 1
            assert len(engine.calls) == 1
            assert suggestions(client, second)[0] == {"decision_id": delivery, "kind": "changed"}
            # A decision added by hand never left this PC: it is not shown, so "new" is not known.
            series = store.get_meeting(conn, second).series_id
            decisions.record_by_hand(conn, series, "2026-11-25", kind="agreed", body="Budget is fixed.")
            engine = Outside(reply="1: changed 1\n3: new")
            decisions.judge(conn, second, engine)
            assert "Budget" not in engine.users[0]
            kinds = conn.execute("SELECT kind FROM decision_judgements WHERE meeting_id = ?", (second,))
            assert [r[0] for r in kinds] == ["changed"]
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

"""Names in place of "Speaker N" in the summary, action items and other texts, also once speakers were
named, made one, or removed."""

import pytest

from meetingnotes import decisions, exporter, meeting_types, standups, store
from meetingnotes.core.prompts import STANDUP_TYPE
from meetingnotes.core.speaker_names import SpeakerNames, labels_in
from meetingnotes.core.speakers import final_labels
from meetingnotes.core.standup import Update
from meetingnotes.models import Segment
from test_api import client_for

NAMES = SpeakerNames(
    {"Speaker 1": "Kari", "Speaker 4": "Ola", "Speaker 9": "Kari", "Speaker 3": "Speaker 3"}, "Mia"
)

SUMMARY = """## Summary
Speaker 1 and Speaker 9 agreed with **Speaker 4**.

## Decisions
- Speaker 9 owns the rollout.

## Action items
- Get Speaker 1 access - Speaker 4 - Friday
- Book the forum - Speaker 9 - not stated
- Write the notes - me - not stated
"""


@pytest.mark.parametrize(
    ("text", "shown"),
    [
        ("Get Speaker 1 access", "Get Kari access"),
        ("**Speaker 4**'s and speaker 1's part", "**Ola**'s and Kari's part"),
        ("Speaker 10 and Speaker 14", "Speaker 10 and Speaker 14"),
        ("Speaker 3 is not named", "Speaker 3 is not named"),
        ("Loudspeaker 4 and Speaker 4th", "Loudspeaker 4 and Speaker 4th"),
        ("Speaker 1/4 and Speaker 1-4", "Speaker 1/4 and Speaker 1-4"),
        ("Task - Speaker 4 - 12 January", "Task - Ola - 12 January"),
        ("Speaker 1 and Speaker 9 agreed", "Kari agreed"),
        ("Speaker 1, Speaker 9, and Speaker 4 agreed", "Kari, and Ola agreed"),
        ("Speaker 1 og Speaker 4 og Speaker 9", "Kari og Ola"),
        ("Speaker 1/Speaker 9", "Kari"),
        ("Speaker 1, 12 days", "Kari, 12 days"),
        ("me and Speaker 1", "me and Kari"),
    ],
)
def test_labels_in_text_become_names(text, shown):
    assert NAMES.in_text(text) == shown


def test_me_is_a_name_only_where_a_person_stands():
    assert [NAMES.person(x) for x in ("me", "Meg", "Speaker 9", "Nora")] == ["Mia", "Mia", "Kari", "Nora"]
    assert SpeakerNames().person("me") == "me"


def test_long_text_is_quick_and_names_are_never_read_as_patterns():
    assert SpeakerNames({"Speaker 1": r"\1 \g<0>"}).in_text("Speaker 1") == r"\1 \g<0>"
    text = "Speaker 1, " * 20_000
    assert NAMES.in_text(text).startswith("Kari")
    assert labels_in("speaker 2, Speaker 12 and Speaker 3-4") == {"Speaker 2", "Speaker 12"}


def test_a_reserved_label_is_not_given_to_a_new_voice():
    assert final_labels(["others"], ["A"], [10], reserved={"Speaker 1", "Speaker 2"}) == ["Speaker 3"]


def make(conn, *labels, summary=SUMMARY):
    meeting = store.create_meeting(
        conn, title="Sync", space="work", engine="ollama", started_at="2026-12-14T09:00:00+00:00"
    )
    store.update_meeting(conn, meeting.id, status="done")
    segments = [
        Segment(i * 1000, i * 1000 + 900, f"line {i}", "mic" if label == "me" else "system", label)
        for i, label in enumerate(labels)
    ]
    store.replace_segments(conn, meeting.id, segments)
    if summary:
        store.add_summary(
            conn, meeting.id, engine="ollama", model="m", template_id=None, body_markdown=summary
        )
    return meeting.id


def items(conn, meeting_id):
    return [(i.task, i.owner) for i in store.list_action_items(conn, meeting_id=meeting_id)]


LABELS = ("me", "Speaker 1", "Speaker 4", "Speaker 9")


def test_items_follow_names_given_corrected_made_one_and_taken_away(conn):
    meeting_id = make(conn, *LABELS)
    store.rename_speaker(conn, meeting_id, "Speaker 4", "Oal")
    store.rename_speaker(conn, meeting_id, "Speaker 4", "Ola")
    store.rename_speaker(conn, meeting_id, "Speaker 1", "Kari")
    store.rename_speaker(conn, meeting_id, "me", "Mia")
    # Naming Speaker 9 as someone who is there makes the two one; its label is still known.
    store.rename_speaker(conn, meeting_id, "Speaker 9", "kari")
    assert [s.label for s in store.list_speakers(conn, meeting_id)] == ["me", "Speaker 1", "Speaker 4"]
    found = dict(items(conn, meeting_id))
    assert found == {"Get kari access": "Ola", "Book the forum": "kari", "Write the notes": "Mia"}
    assert all(i.owner_is_participant for i in store.list_action_items(conn, meeting_id=meeting_id))
    assert len(store.list_action_items(conn, owner="KARI")) == 1
    assert store.list_action_items(conn, owner="Speaker 9") == []

    # Made one again with a third: both old labels follow.
    store.rename_speaker(conn, meeting_id, "Speaker 1", "Ola")
    assert dict(items(conn, meeting_id))["Book the forum"] == "Ola"
    store.rename_speaker(conn, meeting_id, "Speaker 4", None)
    assert dict(items(conn, meeting_id))["Book the forum"] == "Speaker 4"


def test_saving_the_shown_owner_is_no_edit(conn):
    meeting_id = make(conn, *LABELS)
    store.rename_speaker(conn, meeting_id, "Speaker 4", "Ola")
    item = next(i for i in store.list_action_items(conn, meeting_id=meeting_id) if i.owner == "Ola")
    assert not store.update_action_item(conn, meeting_id, item.id, owner="Ola", task=item.task).edited
    assert store.update_action_item(conn, meeting_id, item.id, owner="Nora").owner == "Nora"


def test_a_new_summary_with_the_names_keeps_ticks(conn):
    meeting_id = make(conn, *LABELS)
    item = next(i for i in store.list_action_items(conn, meeting_id=meeting_id) if "Speaker 1" in i.task)
    store.update_action_item(conn, meeting_id, item.id, done=True)
    store.rename_speaker(conn, meeting_id, "Speaker 1", "Kari Nordmann")
    names = store.speaker_names(conn, meeting_id)
    store.add_summary(
        conn, meeting_id, engine="edited", model="", template_id=None, body_markdown=names.in_text(SUMMARY)
    )
    again = [i for i in store.list_action_items(conn, meeting_id=meeting_id) if "access" in i.task]
    assert [(i.id, i.task, i.done) for i in again] == [(item.id, "Get Kari Nordmann access", True)]


def test_a_label_lost_earlier_can_be_given_to_someone_in_the_meeting(deps):
    conn = deps.connect()
    # As older versions left it: Speaker 9 is gone without a trace, and Speaker 4 never was there.
    meeting_id = make(conn, "me", "Speaker 1", "others")
    store.rename_speaker(conn, meeting_id, "Speaker 1", "Kari")
    with client_for(deps) as client:
        path = f"/meetings/{meeting_id}"
        assert client.get(path).json()["mentioned_labels"] == [
            {"label": "Speaker 4", "name": None},
            {"label": "Speaker 9", "name": None},
        ]

        def say(label, name):
            return client.put(f"{path}/speakers/{label}", json={"display_name": name})

        assert say("Speaker 9", "Nobody").status_code == 409
        assert say("Speaker 9", "others").status_code == 409
        assert say("Speaker 9", None).status_code == 409
        assert say("Speaker 77", "Kari").status_code == 404
        assert say("Speaker 9", "Kari").json()["label"] == "Speaker 1"
        assert client.get(path).json()["mentioned_labels"][1] == {"label": "Speaker 9", "name": "Kari"}
        assert "Kari agreed with **Speaker 4**" in client.get(path).json()["summary"]["body_markdown"]
        # A wrong answer can be put right.
        assert say("Speaker 9", "me").status_code == 200
        assert client.get(path).json()["mentioned_labels"][1]["name"] == "me"
    conn.close()


def test_every_place_shows_the_name(deps):
    conn = deps.connect()
    meeting_id = make(conn, *LABELS)
    with client_for(deps) as client:
        path = f"/meetings/{meeting_id}"
        client.put(f"{path}/speakers/Speaker 9", json={"display_name": "Kari"})
        client.put(f"{path}/speakers/Speaker 1", json={"display_name": "Kari"})
        summary = client.get(path).json()["summary"]
        assert "Kari agreed with **Speaker 4**" in summary["body_markdown"]
        # The section the action items stand in for is still the same lines.
        first = summary["action_item_lines"][0]["start"]
        assert summary["body_markdown"].splitlines()[first] == "## Action items"
        hits = client.post("/search", json={"q": "agreed"}).json()["meetings"][0]["hits"]
        assert "Kari agreed" in "".join(p["text"] for p in hits[0]["snippet"])
        owners = {i["owner"] for i in client.get("/action-items").json()}
        assert owners == {"Speaker 4", "Kari", "me"}
    exported = exporter.load(conn, meeting_id)
    assert "Speaker 9" not in exported.summary and "Kari" in exported.summary
    conn.close()


def test_the_decision_log_shows_names_and_does_not_ask_again(conn):
    meeting_id = make(conn, *LABELS)
    series = decisions.create_series(conn, "Weekly")
    decisions.set_meeting_series(conn, meeting_id, series.id)
    assert decisions.log_found_if_new(conn, meeting_id) == 1
    store.rename_speaker(conn, meeting_id, "Speaker 9", "Kari")
    [decision] = decisions.series_decisions(conn, series.id)
    assert (decision.title, decision.versions[0].text) == ("Kari owns the rollout.",) * 2
    # The summary edited by hand is saved with the names in it.
    names = store.speaker_names(conn, meeting_id)
    store.add_summary(
        conn, meeting_id, engine="edited", model="", template_id=None, body_markdown=names.in_text(SUMMARY)
    )
    [line] = decisions.meeting_decisions(conn, meeting_id).found
    assert (line.text, line.outcome) == ("Kari owns the rollout.", "recorded")
    assert decisions.pending(conn) == []
    # The key it is known by is the one a choice about it is saved under.
    decisions.remove_version(conn, decision.versions[0].id)
    [line] = decisions.meeting_decisions(conn, meeting_id).found
    decisions.set_aside(conn, meeting_id, line.key, "ignored")
    assert [f.outcome for f in decisions.meeting_decisions(conn, meeting_id).found] == ["ignored"]
    decisions.set_aside(conn, meeting_id, line.key, None)
    assert [f.outcome for f in decisions.meeting_decisions(conn, meeting_id).found] == [None]


def test_the_standup_log_shows_names(conn):
    meeting_id = make(conn, *LABELS)
    series = decisions.create_series(
        conn, "Daily", meeting_types.built_in_id(conn, STANDUP_TYPE)
    )
    decisions.set_meeting_series(conn, meeting_id, series.id)
    found = [Update("Speaker 9", "next", "Help Speaker 4"), Update("me", "done", "x")]
    standups.set_found(conn, meeting_id, found)
    standups.log_found_if_new(conn, meeting_id)
    store.rename_speaker(conn, meeting_id, "Speaker 9", "Kari")
    store.rename_speaker(conn, meeting_id, "me", "Mia")
    expected = {("Kari", "Help Speaker 4"), ("Mia", "x")}
    assert {(u.person, u.text) for u in standups.meeting_standup(conn, meeting_id).logged} == expected
    assert {(e.person, e.text) for e in standups.standup_log(conn)[0].entries} == expected


def test_labels_a_text_or_an_old_speaker_has_are_used(conn):
    meeting_id = make(conn, "me", "Speaker 2", "Speaker 3")
    store.rename_speaker(conn, meeting_id, "Speaker 3", "Speaker 2")
    assert store.used_labels(conn, meeting_id) == {"Speaker 1", "Speaker 3", "Speaker 4", "Speaker 9"}
    # An old label goes with the one it was made one with.
    store.remove_speaker(conn, meeting_id, "Speaker 2")
    assert store.used_labels(conn, meeting_id) == {"Speaker 1", "Speaker 4", "Speaker 9"}


def test_the_users_own_name_counts_in_meetings_where_they_have_none(conn):
    unnamed = make(conn, "me", "Speaker 1")
    assert [i.owner for i in store.list_action_items(conn, owner="me")] == ["me"]
    named = make(conn, "me", summary="")
    store.rename_speaker(conn, named, "me", "Mia")
    (item,) = store.list_action_items(conn, owner="Mia")
    assert (item.meeting_id, item.owner_is_participant) == (unnamed, True)
    assert store.list_action_items(conn, owner="me") == []


def test_people_are_the_named_participants_with_their_meetings(deps):
    conn = deps.connect()
    first = make(conn, "me", "Speaker 1", "Speaker 2", "others")
    with client_for(deps) as client:

        def people():
            return [(p["name"], p["is_me"], p["meeting_ids"]) for p in client.get("/people").json()]

        # Voices nobody named are not offered as people.
        assert people() == [("me", True, [first])]

        second = store.create_meeting(
            conn, title="Forum", space="work", engine="ollama", started_at="2026-12-15T09:00:00+00:00"
        ).id
        store.replace_segments(
            conn, second, [Segment(0, 900, "a", "mic", "me"), Segment(1000, 1900, "b", "system", "Speaker 1")]
        )
        store.rename_speaker(conn, second, "Speaker 1", "Kari")
        store.rename_speaker(conn, second, "me", "Mia")
        store.rename_speaker(conn, first, "Speaker 1", "kari")
        store.add_speaker(conn, first, "Ola")
        assert people() == [
            ("Mia", True, [second, first]),
            ("Kari", False, [second, first]),
            ("Ola", False, [first]),
        ]
        kari = client.get("/people").json()[1]
        assert kari["last_meeting_title"] == "Forum"
        assert kari["last_meeting_started_at"].startswith("2026-12-15T09:00:00")

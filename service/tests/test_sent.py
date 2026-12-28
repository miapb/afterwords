"""Where a meeting's text has been, whatever the settings say now. Every name and text here is invented."""
import pytest

from fakes import make_ctx, make_meeting
from meetingnotes import pipeline, sent, store
from meetingnotes.core.prices import CallUsage
from meetingnotes.engines import EngineError
from meetingnotes.models import Segment
from test_api import add_meeting, client_for
from test_usage import CountingEngine

LOCAL = "this PC (localhost)"
CLAUDE = "Anthropic (api.anthropic.com)"


def written(conn, meeting_id, engine="openai", destination=LOCAL):
    store.add_summary(
        conn, meeting_id, engine=engine, model="m", template_id=None, body_markdown="Notes",
        destination=destination,
    )


def used(conn, meeting_id, destination, basis="unknown"):
    conn.execute(
        "INSERT INTO engine_usage (created_at, meeting_id, run, purpose, engine, model, cost_basis,"
        " destination) VALUES ('2026-03-02T10:00:00+00:00', ?, 'r', 'ask', 'openai', 'm', ?, ?)",
        (meeting_id, basis, destination),
    )


@pytest.fixture
def meeting_id(conn, tmp_path):
    return make_meeting(conn, tmp_path / "a").id


def hosts(conn, meeting_id):
    return [s.host for s in sent.of_meeting(conn, meeting_id).services]


def test_nothing_was_sent_before_an_answer(conn, meeting_id):
    assert sent.of_meeting(conn, meeting_id) == sent.Sent([], [])


@pytest.mark.parametrize("where", ["this PC", LOCAL, "this PC (127.0.0.1)", "this PC (::1)"])
def test_a_meeting_read_on_this_pc_was_kept_there(conn, meeting_id, where):
    written(conn, meeting_id, destination=where)
    assert sent.of_meeting(conn, meeting_id) == sent.Sent([], ["openai"])


@pytest.mark.parametrize(
    ("where", "host"),
    [
        (CLAUDE, "api.anthropic.com"),
        ("ai.example.com", "ai.example.com"),
        # The person names the service, and the name proves nothing.
        ("this PC (ai.example.com)", "ai.example.com"),
        ("Ours (Oslo) (ai.example.com)", "ai.example.com"),
    ],
)
def test_a_service_outside_is_named_and_the_meeting_was_not_kept_here(conn, meeting_id, where, host):
    written(conn, meeting_id)
    written(conn, meeting_id, destination=where)
    assert sent.of_meeting(conn, meeting_id) == sent.Sent([sent.Service(where, host)], [])


def test_a_service_counts_once_and_the_first_comes_first(conn, meeting_id):
    for where in ("One (one.example.com)", CLAUDE, "Renamed (one.example.com)"):
        written(conn, meeting_id, destination=where)
    found = sent.of_meeting(conn, meeting_id).services
    assert [s.destination for s in found] == ["Renamed (one.example.com)", CLAUDE]


def test_a_comparison_and_an_answer_count_too(conn, meeting_id):
    store.add_comparison(
        conn, meeting_id, engine="openai", model="m", template_id=None, result_json="{}", draft_markdown="x",
        destination="two.example.com",
    )
    conn.execute(
        "INSERT INTO questions (meeting_id, question, state, engine, destination, created_at, answered_at)"
        " VALUES (?, 'Why?', 'answered', 'claude_api', ?, '2026-03-02', '2099-03-02')",
        (meeting_id, CLAUDE),
    )
    assert hosts(conn, meeting_id) == ["two.example.com", "api.anthropic.com"]


def test_summaries_from_before_the_destination_was_kept(conn, meeting_id):
    written(conn, meeting_id, "ollama", None)
    written(conn, meeting_id, store.EDITED_ENGINE, None)
    assert sent.of_meeting(conn, meeting_id) == sent.Sent([], ["ollama"])
    written(conn, meeting_id, "claude_api", None)
    assert hosts(conn, meeting_id) == ["api.anthropic.com"]


def test_older_usage_without_a_destination(conn, meeting_id):
    written(conn, meeting_id)
    used(conn, meeting_id, None, "local")
    assert sent.of_meeting(conn, meeting_id).kept_engines == ["openai"]
    # It left this PC, and nobody can say where to.
    used(conn, meeting_id, None)
    assert sent.of_meeting(conn, meeting_id) == sent.Sent([], [])


def test_an_answer_that_was_not_kept_still_says_where_the_text_went(conn, tmp_path):
    """The run fails after the service answered, so no summary names it."""
    meeting = make_meeting(conn, tmp_path / "a", engine="claude_api")
    store.replace_segments(conn, meeting.id, [Segment(0, 1000, "hello", "mic")], track="mic")
    store.enqueue_job(conn, meeting.id, step="summarize")
    engine = CountingEngine(error=EngineError("cut off"))
    engine.name, engine.used = "claude_api", CallUsage("m", 1, 1, 0.1, "list")
    with pytest.raises(EngineError):
        pipeline.summarize(make_ctx(conn, engine=engine), meeting.id, lambda p: None)
    assert store.latest_summary(conn, meeting.id) is None
    assert hosts(conn, meeting.id) == ["api.anthropic.com"]


def test_the_meeting_says_where_its_text_went_not_where_the_next_goes(deps):
    conn = deps.connect()
    meeting_id = add_meeting(deps, processed=False)
    written(conn, meeting_id, "claude_api", CLAUDE)
    kept = add_meeting(deps, processed=False)
    written(conn, kept, "ollama", "this PC")
    conn.close()
    with client_for(deps) as client:
        detail = client.get(f"/meetings/{meeting_id}").json()
        assert detail["sent_to"] == [{"destination": CLAUDE, "host": "api.anthropic.com"}]
        assert detail["kept_engines"] == []
        detail = client.get(f"/meetings/{kept}").json()
        assert (detail["sent_to"], detail["kept_engines"]) == ([], ["ollama"])

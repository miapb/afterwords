"""What engines' answers used and cost. Every price, count and answer here is invented or published."""
import dataclasses
import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from fakes import FakeEngine, make_ctx, make_meeting
from meetingnotes import pipeline, store, usage
from meetingnotes.core.prices import (
    CLAUDE_PRICES,
    OPENAI_PRICES,
    CallUsage,
    Tiered,
    Tokens,
    amount,
    cost,
    count,
)
from meetingnotes.engines import AnswerCutOff, EngineError
from meetingnotes.engines.ollama import OllamaEngine
from meetingnotes.engines.openai_compat import OpenAICompatibleEngine
from meetingnotes.models import Segment
from test_api import add_meeting, client_for
from test_engines_keyed import KEY, claude_api

OPENAI_URL = "https://api.openai.com/v1"
MILLION = 1_000_000


# Prices


def test_input_and_output_are_priced_apart():
    assert cost(CLAUDE_PRICES, [Tokens("claude-sonnet-5-5", MILLION, 0)]) == pytest.approx(2)
    assert cost(CLAUDE_PRICES, [Tokens("claude-sonnet-5-5", 0, MILLION)]) == pytest.approx(10)
    assert cost(CLAUDE_PRICES, [Tokens("claude-sonnet-5-5", 20_000, 3_000)]) == pytest.approx(0.07)


def test_cached_input_has_its_own_prices():
    tokens = Tokens("claude-opus-5-6", 0, 0, cached=MILLION, cache_write=MILLION)
    assert cost(CLAUDE_PRICES, [tokens]) == pytest.approx(0.20 + 5)


@pytest.mark.parametrize(
    ("prompt", "dollars"), [(100_000, 100_000 * 0.10 / MILLION), (100_001, 100_001 * 0.50 / MILLION)]
)
def test_a_long_prompt_costs_more_where_the_service_says_so(prompt, dollars):
    assert cost(CLAUDE_PRICES, [Tokens("claude-haiku-5-5", prompt, 0)]) == pytest.approx(dollars)


def test_cached_input_counts_towards_a_long_prompt():
    tokens = Tokens("claude-haiku-5-5", 1, 0, cached=100_000)
    assert cost(CLAUDE_PRICES, [tokens]) == pytest.approx((0.50 + 100_000 * 0.05) / MILLION)


@pytest.mark.parametrize(
    ("prices", "model"),
    [(CLAUDE_PRICES, "claude-haiku-4-5-20251001"), (OPENAI_PRICES, "gpt-4o-2024-08-06")],
)
def test_a_release_date_after_the_name_is_the_same_model(prices, model):
    assert cost(prices, [Tokens(model, 10, 10)]) is not None


@pytest.mark.parametrize("model", ["gpt-4o-audio-preview", "gpt-5.5-pro", "gpt-9", "", "GPT 4o"])
def test_a_model_that_is_not_listed_has_no_price(model):
    assert cost(OPENAI_PRICES, [Tokens(model, 10, 10)]) is None


def test_one_unknown_price_makes_the_whole_unknown():
    known = Tokens("claude-opus-5-6", 10, 10)
    assert cost(CLAUDE_PRICES, [known, Tokens("claude-later", 10, 10)]) is None


def test_every_listed_price_is_sane():
    for listed in [*CLAUDE_PRICES.values(), *OPENAI_PRICES.values()]:
        for price in (listed.short, listed.long) if isinstance(listed, Tiered) else (listed,):
            assert 0 < price.cached < price.input < price.output


@pytest.mark.parametrize("value", [None, True, -1, 1.5, "12", [1]])
def test_a_count_that_is_not_one_is_none(value):
    assert count(value) is None


@pytest.mark.parametrize("value", [None, True, -0.1, "1", float("nan"), float("inf")])
def test_an_amount_that_is_not_one_is_none(value):
    assert amount(value) is None


# What each engine reports


def answer(engine, *, error=None):
    """Asks the engine once and returns what it reported."""
    seen: list[CallUsage] = []
    engine.on_usage = seen.append
    if error:
        with pytest.raises(error):
            engine.complete("s", "u")
    else:
        engine.complete("s", "u")
    assert len(seen) == 1
    return seen[0]


def openai(url=OPENAI_URL, model="gpt-6.2-sol", *, finish="stop", key=KEY, **body):
    data = {"choices": [{"message": {"content": "Notes"}, "finish_reason": finish}], **body}
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, json=data)))
    return OpenAICompatibleEngine(url, model, key, client=client)


def test_openai_tokens_are_priced_from_the_list():
    tokens = {
        "prompt_tokens": 10_000,
        "completion_tokens": 1_000,
        "prompt_tokens_details": {"cached_tokens": 4_000},
    }
    used = answer(openai(usage=tokens, service_tier="default"))
    assert (used.input_tokens, used.output_tokens, used.basis) == (10_000, 1_000, "list")
    assert used.cost_usd == pytest.approx((6_000 * 2 + 4_000 * 0.10 + 1_000 * 10) / MILLION)


def test_an_answer_cut_off_at_the_limit_is_counted_too():
    used = answer(
        openai(usage={"prompt_tokens": 10, "completion_tokens": 5}, finish="length"), error=AnswerCutOff
    )
    assert (used.input_tokens, used.output_tokens) == (10, 5)


@pytest.mark.parametrize(
    "engine",
    [
        lambda t: openai(usage=t, service_tier="priority"),
        lambda t: openai(usage=t, model="gpt-later"),
        lambda t: openai("https://llm.example.test/v1", usage=t),
        lambda t: openai("https://eu.api.openai.com/v1", usage=t),
        lambda t: openai("https://openrouter.ai/api/v1", usage=t),
    ],
)
def test_a_service_or_tier_without_a_known_price_still_gives_tokens(engine):
    used = answer(engine({"prompt_tokens": 10, "completion_tokens": 5}))
    assert (used.input_tokens, used.output_tokens, used.cost_usd, used.basis) == (10, 5, None, "unknown")


@pytest.mark.parametrize("body", [{}, {"usage": None}, {"usage": [1]}, {"usage": {"prompt_tokens": "9"}}])
def test_a_service_that_gives_no_counts_is_known_to_have_answered(body):
    used = answer(openai(**body))
    assert (used.input_tokens, used.output_tokens, used.basis) == (None, None, "unknown")


@pytest.mark.parametrize(
    ("extra", "dollars"),
    [
        ({"cost": 0.0123}, 0.0123),
        ({"cost": 0.001, "is_byok": True, "cost_details": {"upstream_inference_cost": 0.02}}, 0.021),
        ({"cost": 0.001, "is_byok": True}, None),
    ],
)
def test_openrouter_says_itself_what_it_charged(extra, dollars):
    tokens = {"prompt_tokens": 10, "completion_tokens": 5, **extra}
    used = answer(openai("https://openrouter.ai/api/v1", "maker/model", usage=tokens))
    assert used.cost_usd == (None if dollars is None else pytest.approx(dollars))
    assert used.basis == ("unknown" if dollars is None else "reported")


def test_a_server_on_this_pc_costs_nothing():
    used = answer(openai("http://127.0.0.1:1234/v1", key=None, usage={"prompt_tokens": 10}))
    assert (used.input_tokens, used.output_tokens, used.cost_usd, used.basis) == (10, None, 0.0, "local")


@pytest.mark.parametrize(
    ("model", "dollars", "basis"), [("gemma:4b", 0.0, "local"), ("large:120b-cloud", None, "unknown")]
)
def test_ollama_is_free_except_for_its_cloud_models(model, dollars, basis):
    data = {"message": {"content": "Notes"}, "prompt_eval_count": 30, "eval_count": 7}
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, json=data)))
    used = answer(OllamaEngine("http://127.0.0.1:11434", model, client=client))
    assert used == CallUsage(model, 30, 7, dollars, basis)


def claude_reply(tokens, *, model="claude-sonnet-5-5", stop="end_turn"):
    httpx2 = pytest.importorskip("httpx2")
    message = {
        "id": "msg_test", "type": "message", "role": "assistant", "model": model, "content": [],
        "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 0},
    }  # fmt: skip
    events = [
        {"type": "message_start", "message": message},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Notes"}},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None}, "usage": tokens},
        {"type": "message_stop"},
    ]
    body = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)
    return httpx2.Response(200, headers={"content-type": "text/event-stream"}, content=body.encode())


def test_claude_tokens_are_priced_from_the_list():
    reply = claude_reply({"input_tokens": 20_000, "output_tokens": 3_000})
    used = answer(claude_api(lambda request: reply))
    assert used == CallUsage("claude-sonnet-5-5", 20_000, 3_000, pytest.approx(0.07), "list")


def test_a_claude_answer_cut_off_is_counted_too():
    reply = claude_reply({"input_tokens": 20_000, "output_tokens": 64_000}, stop="max_tokens")
    assert answer(claude_api(lambda request: reply), error=EngineError).output_tokens == 64_000


def test_claude_fallback_counts_every_model_that_answered():
    part = {"cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}
    reply = claude_reply(
        {
            "input_tokens": 1_000,
            "output_tokens": 500,
            "iterations": [
                {"type": "message", "model": "claude-sonnet-5-5", "input_tokens": 1_000, "output_tokens": 100}
                | part,
                {"type": "fallback_message", "model": "claude-opus-4-8", "input_tokens": 1_000}
                | {"output_tokens": 500}
                | part,
            ],
        }
    )
    used = answer(claude_api(lambda request: reply))
    assert (used.input_tokens, used.output_tokens) == (2_000, 600)
    assert used.cost_usd == pytest.approx((1_000 * 2 + 100 * 10 + 1_000 * 5 + 500 * 25) / MILLION)


def test_counts_that_cannot_be_read_never_cost_the_answer(caplog):
    usage = {"input_tokens": 20_000, "output_tokens": 3_000, "iterations": [{"type": "message"}]}
    reply = claude_reply(usage)
    engine = claude_api(lambda request: reply)
    seen = []
    engine.on_usage = seen.append
    assert engine.complete("s", "u") == "Notes"
    assert seen == [] and "engine usage not counted" in caplog.text


# Kept with the meeting


class CountingEngine(FakeEngine):
    used = CallUsage("fake-1", 100, 20, 0.5, "list")

    def complete(self, system, user, **kwargs):
        self.on_usage(self.used)
        return super().complete(system, user, **kwargs)


def summarized(conn, tmp_path, engine=None, name="a"):
    meeting = make_meeting(conn, tmp_path / name)
    store.replace_segments(conn, meeting.id, [Segment(0, 1000, "hello", "mic")], track="mic")
    job = store.enqueue_job(conn, meeting.id, step="summarize")
    pipeline.summarize(make_ctx(conn, engine=engine or CountingEngine()), meeting.id, lambda p: None)
    return meeting.id, job.id


def test_everything_a_summary_asks_for_is_its_cost(conn, tmp_path):
    engine = CountingEngine()
    meeting_id, _ = summarized(conn, tmp_path, engine)
    calls = len(engine.calls)
    found = usage.summary_totals(conn, meeting_id)
    assert list(found) == [store.latest_summary(conn, meeting_id).id]
    total = next(iter(found.values()))
    assert (total.answers, total.input_tokens, total.output_tokens) == (calls, calls * 100, calls * 20)
    assert total.cost_usd == pytest.approx(calls * 0.5)
    assert total == usage.meeting_totals(conn, meeting_id)
    (purpose,) = usage.by_purpose(conn, None, None)
    assert (purpose.purpose, purpose.runs, purpose.answers) == ("summary", 1, calls)


def test_an_answer_that_fails_afterwards_is_still_counted(conn, tmp_path):
    with pytest.raises(EngineError):
        summarized(conn, tmp_path, CountingEngine(error=EngineError("cut off")))
    assert usage.totals(conn, None, None).answers == 1
    assert store.list_summaries(conn, 1) == []


def test_counting_that_fails_never_costs_the_summary(conn, tmp_path, caplog):
    conn.execute("DROP TABLE engine_usage")
    meeting_id, _ = summarized(conn, tmp_path)
    assert store.latest_summary(conn, meeting_id) is not None
    assert "engine usage not kept" in caplog.text


def test_totals_stay_when_a_meeting_is_deleted(conn, tmp_path):
    first, _ = summarized(conn, tmp_path, name="a")
    second, _ = summarized(conn, tmp_path, name="b")
    before = usage.totals(conn, None, None)
    store.delete_meeting(conn, first)
    store.delete_meeting(conn, second)
    assert usage.totals(conn, None, None) == before
    assert usage.by_purpose(conn, None, None)[0].runs == 2
    assert {tuple(r) for r in conn.execute("SELECT meeting_id, job_id FROM engine_usage")} == {(None, None)}


def keep(conn, when, used, **fields):
    values = {
        "purpose": "summary", "engine": "openai", "engine_display_name": "Service", "meeting_id": None,
        "job_id": None, "run": "r",
    }  # fmt: skip
    usage.record(conn, used, **(values | fields))
    conn.execute(
        "UPDATE engine_usage SET created_at = ? WHERE id = (SELECT MAX(id) FROM engine_usage)",
        (pipeline.iso(when),),
    )


def test_a_period_starts_at_since_and_ends_before_until(conn):
    start = datetime(2026, 12, 1, tzinfo=UTC)
    end = datetime(2027, 1, 1, tzinfo=UTC)
    second = timedelta(seconds=1)
    for when in (start - second, start, end - second, end):
        keep(conn, when, CallUsage("m", 1, 1, 1.0, "list"))
    assert usage.totals(conn, start, end).answers == 2
    assert usage.totals(conn, None, end).answers == 3
    assert usage.totals(conn, start, None).answers == 3
    assert usage.first_kept(conn) == pipeline.iso(start - second)


def test_what_is_not_known_is_counted_apart(conn):
    now = datetime(2026, 12, 1, tzinfo=UTC)
    keep(conn, now, CallUsage("a", 10, 1, 0.25, "list"))
    keep(conn, now, CallUsage("b", 10, 1, 0.5, "reported"))
    keep(conn, now, CallUsage("c", 10, 1, 0.0, "local"))
    keep(conn, now, CallUsage("d", None, None, None, "unknown"))
    total = usage.totals(conn, None, None)
    assert dataclasses.astuple(total) == (4, 30, 3, 0.75, 1, 1, 1, 1, 1)
    assert [t.model for t in usage.by_model(conn, None, None)] == ["b", "a", "c", "d"]


def test_the_api_gives_a_period_and_a_meeting(deps):
    meeting_id = add_meeting(deps)
    conn = deps.connect()
    try:
        used = CallUsage("m", 10, 2, 0.1, "list")
        keep(conn, datetime(2026, 12, 5, tzinfo=UTC), used, meeting_id=meeting_id)
        keep(conn, datetime(2026, 11, 5, tzinfo=UTC), used)
    finally:
        conn.close()
    with client_for(deps) as client:
        everything = client.get("/usage").json()
        december = client.get("/usage", params={"since": "2026-12-01T00:00:00+01:00"}).json()
        meeting = client.get(f"/meetings/{meeting_id}/usage").json()
        assert client.get("/usage", params={"since": "2026-12-01T00:00:00"}).status_code == 422
        assert client.get("/meetings/999/usage").status_code == 404
    assert everything["total"]["answers"] == 2 and december["total"]["answers"] == 1
    assert december["first_at"] == everything["first_at"] == "2026-11-05T00:00:00Z"
    assert december["models"][0]["engine_display_name"] == "Service"
    assert december["purposes"][0]["runs"] == 1
    assert meeting["total"]["cost_usd"] == pytest.approx(0.1) and meeting["summaries"] == []


def test_an_empty_period_is_zero(conn):
    assert dataclasses.astuple(usage.totals(conn, None, None)) == (0, 0, 0, 0.0, 0, 0, 0, 0, 0)
    assert usage.first_kept(conn) is None

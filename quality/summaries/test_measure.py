import json

import httpx
import httpx2
import pytest
from meetingnotes.config import Settings
from meetingnotes.core.summarize import SummarizeError
from meetingnotes.engines import EngineError, claude_api
from meetingnotes.engines.ollama import OllamaEngine

import measure
from measure import KEY, MEASURED, ClaudeWithALimit, is_the_models_fault, is_there, prepare_model, summarize
from meetings import INVENTED, read

BOOKING = read(INVENTED / "no-booking.json")


def test_a_meeting_goes_through_the_apps_own_steps():
    asked = []

    def answer(request):
        asked.append(json.loads(request.content))
        message = {"role": "assistant", "content": "# Beslutninger\n- Lansering 15. februar."}
        return httpx.Response(200, json={"message": message, "prompt_eval_count": 1500, "eval_count": 20})

    client = httpx.Client(transport=httpx.MockTransport(answer))
    settings = Settings(ollama_model=MEASURED)
    engine = OllamaEngine(settings.ollama_url, MEASURED, num_ctx=settings.ollama_num_ctx, client=client)
    body, spent = summarize(BOOKING, engine, settings)

    assert body == "# Beslutninger\n- Lansering 15. februar."
    assert (spent["answers"], spent["tokens_in"], spent["tokens_out"]) == (1, 1500, 20)
    assert len(asked) == 1
    transcript = asked[0]["messages"][1]["content"]
    assert "Thursday 2026-12-17" in transcript
    assert "Lars: Det kan jeg gjøre. Jeg sender dem en e-post i morgen." in transcript
    assert "Speaker 1" not in transcript


def test_an_answer_the_model_spoiled_is_told_from_ollama_stopping():
    def engine(**reply):
        client = httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(**reply)))
        return OllamaEngine("http://127.0.0.1:11434", MEASURED, client=client)

    def fault(**reply):
        with pytest.raises(EngineError) as raised:
            engine(**reply).complete("system", "user")
        return is_the_models_fault(raised.value)

    assert fault(status_code=200, json={"message": {"content": ""}})
    assert fault(status_code=200, json={"message": {"content": "- a"}, "done_reason": "length"})
    assert not fault(status_code=500, json={"error": "unexpected EOF"})
    assert is_the_models_fault(EngineError("Claude declined to answer this request (refusal)."))


def test_the_model_gets_a_fixed_seed_under_a_name_of_its_own():
    made = []

    def answer(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "small:1b", "digest": "abc"}]})
        made.append(json.loads(request.content))
        return httpx.Response(200, json={"status": "success"})

    client = httpx.Client(base_url="http://127.0.0.1:11434", transport=httpx.MockTransport(answer))
    assert prepare_model(client, "small:1b", 1) == "abc"
    assert made[0]["model"] == MEASURED
    assert made[0]["parameters"] == {"seed": 1}
    with pytest.raises(SystemExit, match="ollama pull large:70b"):
        prepare_model(client, "large:70b", 1)
    with pytest.raises(SystemExit, match="does not run on this computer"):
        prepare_model(client, "large:480b-cloud", 1)


def test_an_answer_that_is_there_is_kept_unless_it_was_made_in_another_way(tmp_path):
    how = {"model": "small:1b", "seed": 1}
    assert not is_there(tmp_path, "a", how)
    (tmp_path / "a.md").write_text("# Decisions\n", encoding="utf-8")
    (tmp_path / "a.json").write_text(json.dumps(how | {"spent": {"seconds": 5}}), encoding="utf-8")
    assert is_there(tmp_path, "a", how)
    with pytest.raises(SystemExit, match="another model or seed"):
        is_there(tmp_path, "a", how | {"seed": 2})


def test_a_meeting_where_ollama_stops_is_left_out(monkeypatch, tmp_path):
    def written(meeting, engine, settings):
        if meeting.name == "no-booking":
            raise EngineError("unexpected EOF")
        if meeting.name == "en-office":
            raise SummarizeError("did not shorten the text")
        return "# Decisions", {"seconds": 1}

    client = httpx.Client
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"version": "1"}))
    monkeypatch.setattr(httpx, "Client", lambda **kw: client(**kw, transport=transport))
    monkeypatch.setattr(measure, "OUT", tmp_path)
    monkeypatch.setattr(measure, "prepare_model", lambda *_: "abc")
    monkeypatch.setattr(measure, "summarize", written)
    monkeypatch.setattr("sys.argv", ["measure.py", "--name", "a", "no-booking", "en-office", "en-release"])
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "no-booking.json").write_text("{}", encoding="utf-8")
    with pytest.raises(SystemExit, match="no-booking: unexpected EOF"):
        measure.main()
    names = {path.name for path in (tmp_path / "a").iterdir()}
    assert names == {"en-office.json", "en-release.json", "en-release.md"}


def claude(tmp_path, stop_at=2.0, fails=None):
    """The engine with a service of our own behind it, and what it was asked."""
    asked = []

    text = "# Beslutninger\n- Lansering 15. februar."

    def events():
        usage = {"input_tokens": 100_000, "output_tokens": 0}
        yield "message_start", {
            "message": {
                "id": "msg_1", "type": "message", "role": "assistant", "model": claude_api.DEFAULT_MODEL,
                "content": [], "stop_reason": None, "stop_sequence": None, "usage": usage,
            }
        }  # fmt: skip
        yield "content_block_start", {"index": 0, "content_block": {"type": "text", "text": ""}}
        yield "content_block_delta", {"index": 0, "delta": {"type": "text_delta", "text": text}}
        yield "content_block_stop", {"index": 0}
        yield (
            "message_delta",
            {
                "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                "usage": {"output_tokens": 50_000},
            },
        )
        yield "message_stop", {}

    def reply(request):
        asked.append(request)
        if fails:
            return httpx2.Response(fails, json={"error": {"type": "api_error", "message": "no"}})
        body = "".join(f"event: {n}\ndata: {json.dumps({'type': n} | data)}\n\n" for n, data in events())
        return httpx2.Response(200, headers={"content-type": "text/event-stream"}, text=body)

    client = httpx2.Client(transport=httpx2.MockTransport(reply))
    return ClaudeWithALimit("invented-key", stop_at, tmp_path / "dollars.json", http_client=client), asked


def test_claude_is_asked_through_the_apps_own_steps_and_the_cost_is_kept(tmp_path):
    engine, asked = claude(tmp_path, stop_at=10)
    body, spent = summarize(BOOKING, engine, Settings())
    assert body == "# Beslutninger\n- Lansering 15. februar."
    assert "Lars: Det kan jeg gjøre." in json.loads(asked[0].content)["messages"][0]["content"]
    assert {request.url.host for request in asked} == {claude_api.API_HOST}
    # 100,000 tokens in and 50,000 out are 70 cents.
    assert spent["dollars"] == pytest.approx(0.70 * len(asked))
    assert engine.spent == pytest.approx(spent["dollars"])


def test_claude_is_not_asked_when_the_answer_could_bring_the_cost_over_the_limit(tmp_path):
    engine, asked = claude(tmp_path)
    engine.complete("system", "user")
    engine.complete("system", "user")
    assert engine.spent == pytest.approx(1.40)
    # A second run on this computer goes on from the same sum.
    engine, more = claude(tmp_path)
    with pytest.raises(SystemExit, match="Stopped at 1.40 dollars"):
        engine.complete("system", "user")
    assert (len(asked), len(more)) == (2, 0)


def test_a_request_that_failed_is_counted_as_the_most_it_can_cost(tmp_path):
    engine, _ = claude(tmp_path, fails=500)
    with pytest.raises(EngineError):
        engine.complete("system", "user")
    assert engine.spent == pytest.approx(0.704, abs=0.001)


def test_a_request_is_sent_once_to_one_model_so_that_the_most_it_can_cost_is_known(tmp_path):
    engine, asked = claude(tmp_path, fails=529)
    with pytest.raises(EngineError):
        engine.complete("system", "user")
    assert len(asked) == 1
    assert "fallbacks" not in json.loads(asked[0].content)


def run_claude(monkeypatch, tmp_path, engine, *names):
    monkeypatch.setattr(measure, "OUT", tmp_path)
    monkeypatch.setattr(measure, "ClaudeWithALimit", lambda *_: engine)
    monkeypatch.setattr("sys.argv", ["measure.py", "--name", "a", "--claude", *names])
    measure.main()


def test_claude_needs_a_key_and_never_shows_it(monkeypatch, tmp_path, capsys):
    engine, asked = claude(tmp_path, fails=401)
    monkeypatch.delenv(KEY, raising=False)
    with pytest.raises(SystemExit, match=f"no key in {KEY}"):
        run_claude(monkeypatch, tmp_path, engine, "no-booking")
    assert asked == []
    monkeypatch.setenv(KEY, "invented-key")
    with pytest.raises(SystemExit, match="no-booking: Claude: the key was refused"):
        run_claude(monkeypatch, tmp_path, engine, "no-booking")
    shown = capsys.readouterr()
    assert "invented-key" not in shown.out + shown.err


def test_a_meeting_that_is_not_public_is_not_sent(monkeypatch, tmp_path, capsys):
    engine, asked = claude(tmp_path)
    monkeypatch.setenv(KEY, "invented-key")
    monkeypatch.setattr(measure, "AMI", tmp_path / "data")
    (tmp_path / "data").mkdir()
    for end in (".json", ".txt"):
        text = (INVENTED / f"no-booking{end}").read_text(encoding="utf-8")
        (tmp_path / "data" / f"of-my-own{end}").write_text(text, encoding="utf-8")
    with pytest.raises(SystemExit):
        run_claude(monkeypatch, tmp_path, engine)
    assert "not a public meeting, so not sent: of-my-own" in capsys.readouterr().err
    assert asked == []

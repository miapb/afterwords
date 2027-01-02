"""The engines that take the person's own API key: any OpenAI-compatible service, and Claude through
the Anthropic API. Only fake transports; nothing is sent anywhere and no real key is used."""

import io
import json
import logging
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import httpx
import pytest

from fakes import SECRET_SPEECH, SECRET_SUMMARY, FakeEngine, make_deps, queue_wav_meeting
from meetingnotes import cli, jobqueue, pipeline, secrets, store
from meetingnotes.config import Settings
from meetingnotes.core.prices import CLAUDE_PRICES
from meetingnotes.engines import AnswerCutOff, EngineConfigError, EngineError, KeyRefused, catalog, get_engine
from meetingnotes.engines import claude_api as claude_api_module
from meetingnotes.engines import keys as engine_keys
from meetingnotes.engines import status as engine_status
from meetingnotes.engines.claude_api import ClaudeApiEngine
from meetingnotes.engines.openai_compat import OpenAICompatibleEngine, check_base_url
from test_api import add_meeting, client_for
from test_compare import AUTHOR, OTHER, compare_reply, with_notes

KEY = "sk-test-" + "Zq9" * 8
OTHER_KEY = "sk-test-" + "Wx7" * 8
HOSTED = "https://llm.example.test/v1"
LOCAL = "http://127.0.0.1:1234/v1"


@pytest.fixture(autouse=True)
def no_sockets(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("a test tried to open a socket")

    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)


def chat_reply(content="Notes", finish="stop"):
    return httpx.Response(
        200,
        json={"choices": [{"message": {"role": "assistant", "content": content}, "finish_reason": finish}]},
    )


def openai(handler, *, url=HOSTED, key=KEY, model="model-x", sleeps=None, **kwargs):
    client = httpx.Client(transport=httpx.MockTransport(handler))
    sleep = sleeps.append if sleeps is not None else (lambda s: None)
    return OpenAICompatibleEngine(url, model, key, client=client, sleep=sleep, **kwargs)


def messages_reply(*blocks, stop="end_turn", details=None):
    """A streamed Messages API answer, as the SDK reads it."""
    httpx2 = pytest.importorskip("httpx2")
    blocks = list(blocks) or [{"type": "text", "text": "Notes"}]
    message = {
        "id": "msg_test",
        "type": "message",
        "role": "assistant",
        "model": "claude-opus-5-5",
        "content": [],
        "stop_reason": None,
        "stop_sequence": None,
        "usage": {"input_tokens": 1, "output_tokens": 0},
    }
    events = [{"type": "message_start", "message": message}]
    for index, block in enumerate(blocks):
        if block["type"] == "text":
            start = {"type": "text", "text": ""}
            deltas = [{"type": "text_delta", "text": block["text"]}]
        else:
            start, deltas = {"type": "thinking", "thinking": "", "signature": ""}, []
        events.append({"type": "content_block_start", "index": index, "content_block": start})
        events += [{"type": "content_block_delta", "index": index, "delta": d} for d in deltas]
        events.append({"type": "content_block_stop", "index": index})
    delta = {"stop_reason": stop, "stop_sequence": None, "stop_details": details}
    events += [
        {"type": "message_delta", "delta": delta, "usage": {"output_tokens": 5}},
        {"type": "message_stop"},
    ]
    body = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)
    return httpx2.Response(200, headers={"content-type": "text/event-stream"}, content=body.encode())


def api_error(status, error_type, message=KEY, headers=None):
    httpx2 = pytest.importorskip("httpx2")
    body = {"type": "error", "error": {"type": error_type, "message": message}}
    return httpx2.Response(status, json=body, headers=headers or {})


def claude_api(handler, *, key=KEY, model="", max_retries=0):
    httpx2 = pytest.importorskip("httpx2")
    client = httpx2.Client(transport=httpx2.MockTransport(handler), follow_redirects=False)
    return ClaudeApiEngine(model, key, max_retries=max_retries, http_client=client)


# The address


@pytest.mark.parametrize(
    ("url", "local"),
    [
        ("https://llm.example.test/v1", False),
        ("https://llm.example.test:8443/v1/", False),
        ("http://127.0.0.1:1234/v1", True),
        ("http://localhost:8080/v1", True),
        ("http://[::1]:1234/v1", True),
        ("https://localhost:1234/v1", True),
    ],
)
def test_base_urls_that_are_accepted(url, local):
    endpoint = check_base_url(url)
    assert endpoint.is_local is local
    assert not endpoint.url.endswith("/")


@pytest.mark.parametrize(
    ("url", "words"),
    [
        ("http://llm.example.test/v1", "https://"),
        ("http://10.0.0.5:1234/v1", "https://"),
        ("ftp://llm.example.test", "https://"),
        ("https://user:pa55word@llm.example.test/v1", "user name"),
        ("https://llm.example.test/v1?api-key=pa55word", "query"),
        ("https:///v1", "no host"),
    ],
)
def test_base_urls_that_are_refused_say_why_without_echoing_secrets(url, words):
    with pytest.raises(EngineConfigError, match=words) as caught:
        check_base_url(url)
    assert "pa55word" not in str(caught.value)


def test_settings_file_drops_an_unsafe_base_url(tmp_path):
    (tmp_path / "settings.json").write_text(
        json.dumps({"openai_base_url": "http://llm.example.test/v1", "openai_model": "m"}), encoding="utf-8"
    )
    settings = Settings.load(tmp_path)
    assert settings.openai_base_url == "" and settings.openai_model == "m"


# The OpenAI-compatible engine


def test_openai_posts_a_chat_completion_with_the_key_and_answer_room():
    seen = []

    def handler(request):
        seen.append(request)
        return chat_reply(" The summary ")

    engine = openai(handler)
    assert engine.complete("SYSTEM", "USER", max_output_tokens=4096) == "The summary"
    request = seen[0]
    assert str(request.url) == f"{HOSTED}/chat/completions"
    assert request.headers["authorization"] == f"Bearer {KEY}"
    body = json.loads(request.content)
    assert body["model"] == "model-x" and body["stream"] is False and body["max_tokens"] == 4096
    assert body["messages"] == [{"role": "system", "content": "SYSTEM"}, {"role": "user", "content": "USER"}]
    assert (engine.name, engine.is_local, engine.host, engine.provider) == (
        "openai",
        False,
        "llm.example.test",
        "llm.example.test",
    )


def test_openai_summary_leaves_the_answer_length_to_the_service():
    seen = []
    openai(lambda r: seen.append(json.loads(r.content)) or chat_reply()).complete("s", "u")
    assert "max_tokens" not in seen[0]


def test_openai_local_server_needs_no_key_and_is_local():
    seen = []
    engine = openai(lambda r: seen.append(r) or chat_reply(), url=LOCAL, key=None, display_name="LM Studio")
    assert engine.is_local and engine.provider == "LM Studio"
    assert engine.complete("s", "u") == "Notes"
    assert "authorization" not in seen[0].headers


def test_openai_hosted_without_a_key_fails_before_sending():
    engine = openai(lambda r: pytest.fail("sent"), key=None)
    with pytest.raises(EngineError, match="No API key"):
        engine.complete("s", "u")


def test_openai_without_a_model_fails_before_sending():
    with pytest.raises(EngineError, match="No model"):
        openai(lambda r: pytest.fail("sent"), model=" ").complete("s", "u")


def refuses_over(most, status, bodies):
    def handler(request):
        bodies.append(json.loads(request.content))
        if (bodies[-1].get("max_tokens") or bodies[-1]["max_completion_tokens"]) > most:
            return httpx.Response(status, json={"error": {"message": "not that many"}})
        return chat_reply("Whole")

    return handler


def test_openai_gives_an_answer_with_room_all_that_is_left_of_the_context():
    bodies, told = [], []
    engine = openai(refuses_over(32_768, 400, bodies), context_tokens=32_768)
    engine.on_usage = told.append
    assert engine.complete("s", "x" * 2999, room=2048) == "Whole"
    assert [b["max_tokens"] for b in bodies] == [32_768 - 512 - 1000]
    # Never less than the room.
    engine.complete("s", "x" * (engine.input_limit(2048) - 1), room=2048)
    assert bodies[-1]["max_tokens"] == 2048 and len(told) == 2


@pytest.mark.parametrize("status", [400, 402, 404, 413, 422, 429])
def test_openai_lowers_a_limit_the_service_refuses(status):
    """A refused request is not answered, so there is one answer to pay for."""
    bodies, told, sleeps = [], [], []
    engine = openai(refuses_over(4096, status, bodies), context_tokens=131_072, sleeps=sleeps)
    engine.on_usage = told.append
    assert engine.complete("s", "u", room=9000) == "Whole"
    # The first is tried again after a wait, since the minute may be over by then.
    waited = [32_768] * len(sleeps)
    assert [b["max_tokens"] for b in bodies] == [*waited, 32_768, 9000, 4096]
    assert len(sleeps) == (status == 429) and len(told) == 1


def test_a_small_plan_still_gets_its_wait():
    """Groq answers 413 when one request alone is over the minute, and 429 when the ones before it were."""
    bodies, sleeps = [], []

    def handler(request):
        bodies.append(json.loads(request.content)["max_tokens"])
        if bodies[-1] > 2048:
            return httpx.Response(413, json={"error": {"code": "rate_limit_exceeded"}})
        return chat_reply("Whole") if sleeps else httpx.Response(429, headers={"retry-after": "12"})

    assert openai(handler, sleeps=sleeps).complete("s", "u", room=2048) == "Whole"
    assert bodies[1:] == [2048, 2048] and sleeps == [12.0]


def test_a_large_context_does_not_cost_the_room_to_think():
    """The app takes over the model's own context, and most write far less than that."""
    bodies = []
    engine = openai(refuses_over(65_536, 400, bodies), context_tokens=200_000)
    assert engine.complete("s", "u", room=2048) == "Whole"
    assert [b["max_tokens"] for b in bodies] == [32_768]


@pytest.mark.parametrize(
    ("status", "code", "asked"),
    [(400, None, 2), (401, None, 1), (429, "insufficient_quota", 1), (500, None, 1)],
)
def test_openai_says_why_when_every_limit_is_refused(status, code, asked):
    bodies = []

    def handler(request):
        bodies.append(json.loads(request.content))
        # Too long to wait for.
        error = {"error": {"message": "not that many", "code": code}}
        return httpx.Response(status, json=error, headers={"retry-after": "3600"})

    with pytest.raises(EngineError, match=str(status)):
        openai(handler).complete("s", "u", room=4096)
    assert len(bodies) == asked


def test_an_answer_that_was_cut_off_is_not_asked_for_again():
    bodies = []
    engine = openai(lambda r: bodies.append(r) or chat_reply("Half a", "length"))
    with pytest.raises(AnswerCutOff):
        engine.complete("s", "u", room=2048)
    assert len(bodies) == 1


def test_an_answer_cut_off_says_what_to_do():
    with pytest.raises(AnswerCutOff, match="cut off. Choose a model or an engine with room"):
        openai(lambda r: chat_reply("Half a", "length")).complete("s", "u", room=2048)


def test_openai_input_limit_keeps_room_for_the_answer_and_refuses_more():
    engine = openai(lambda r: pytest.fail("sent"), context_tokens=8192)
    assert engine.input_limit() == (8192 - 2560) * 3
    assert engine.input_limit(4096) == (8192 - 512 - 4096) * 3
    with pytest.raises(EngineError, match="over this engine's limit"):
        engine.complete("s", "u" * engine.input_limit(4096), max_output_tokens=4096)
    with pytest.raises(EngineError, match="over this engine's limit"):
        engine.complete("s", "u" * engine.input_limit(4096), room=4096)
    with pytest.raises(EngineConfigError):
        openai(lambda r: chat_reply(), context_tokens=1000)


@pytest.mark.parametrize("status", [401, 403])
def test_openai_refused_key_says_so_without_the_key(status):
    engine = openai(
        lambda r: httpx.Response(status, json={"error": {"message": f"bad key {KEY}", "code": "x"}})
    )
    with pytest.raises(EngineError, match="the key was refused") as caught:
        engine.complete("s", "u")
    assert isinstance(caught.value, KeyRefused) == (status == 401)
    assert KEY not in str(caught.value) and "bad key" not in str(caught.value)


def test_openai_unknown_model_is_a_clear_error():
    engine = openai(
        lambda r: httpx.Response(404, json={"error": {"message": "no", "code": "model_not_found"}})
    )
    with pytest.raises(EngineError, match="does not know the model model-x,"):
        engine.complete("s", "u")


def test_openai_429_is_retried_once_after_retry_after():
    sleeps = []
    replies = iter([httpx.Response(429, headers={"Retry-After": "3"}), chat_reply("Later")])
    assert openai(lambda r: next(replies), sleeps=sleeps).complete("s", "u") == "Later"
    assert sleeps == [3.0]


def test_openai_429_twice_fails_after_one_retry():
    sleeps = []
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(429, json={"error": {"code": "rate_limit_exceeded"}})

    with pytest.raises(EngineError, match="rate limit"):
        openai(handler, sleeps=sleeps).complete("s", "u")
    assert len(calls) == 2 and sleeps == [2.0]


def test_openai_429_with_a_long_wait_is_not_retried():
    sleeps = []
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(429, headers={"Retry-After": "600"})

    with pytest.raises(EngineError, match="rate limit"):
        openai(handler, sleeps=sleeps).complete("s", "u")
    assert len(calls) == 1 and sleeps == []


def test_openai_context_too_long_is_explained_without_the_servers_text():
    message = f"This model's maximum context length is 8192 tokens: {SECRET_SPEECH}"

    def handler(request):
        return httpx.Response(400, json={"error": {"message": message, "code": "context_length_exceeded"}})

    with pytest.raises(EngineError, match="too long for this model") as caught:
        openai(handler).complete("s", "u")
    assert SECRET_SPEECH not in str(caught.value)


def test_openai_other_errors_show_the_status_and_code_only():
    def handler(request):
        return httpx.Response(500, json={"error": {"message": SECRET_SPEECH, "type": "server_error"}})

    with pytest.raises(EngineError, match=r"HTTP 500 \(server_error\)") as caught:
        openai(handler).complete("s", "u")
    assert SECRET_SPEECH not in str(caught.value)


def test_openai_cut_off_answer_is_reported():
    with pytest.raises(AnswerCutOff, match="cut off"):
        openai(lambda r: chat_reply("half an ans", finish="length")).complete("s", "u")


@pytest.mark.parametrize(
    "response",
    [
        chat_reply("   "),
        httpx.Response(200, json={"choices": []}),
        httpx.Response(200, text="not json"),
        httpx.Response(200, json=[1]),
    ],
)
def test_openai_empty_or_odd_answers_raise(response):
    with pytest.raises(EngineError):
        openai(lambda r: response).complete("s", "u")


def test_openai_answers_come_without_the_thoughts_of_the_model():
    """LM Studio and others can run the same models as Ollama."""
    assert openai(lambda r: chat_reply("Let me see.\n</think>\n\n- A")).complete("s", "u") == "- A"
    with pytest.raises(EngineError, match="empty answer"):
        openai(lambda r: chat_reply("Let me see.\n</think>")).complete("s", "u")


def test_openai_content_as_parts_is_joined():
    parts = [{"type": "text", "text": "One"}, {"type": "image_url"}, {"type": "text", "text": "Two"}]
    assert openai(lambda r: chat_reply(parts)).complete("s", "u") == "One\n\nTwo"


def test_openai_timeout_and_no_server_are_clear_errors():
    def slow(request):
        raise httpx.ReadTimeout("timed out", request=request)

    def down(request):
        raise httpx.ConnectError(f"refused {KEY}", request=request)

    with pytest.raises(EngineError, match="did not answer within 600 s"):
        openai(slow).complete("s", "u")
    with pytest.raises(EngineError, match="could not be reached") as caught:
        openai(down).complete("s", "u")
    assert KEY not in str(caught.value) and caught.value.__cause__ is None


def test_openai_default_client_uses_no_proxy_for_a_local_server():
    engine = OpenAICompatibleEngine(LOCAL, "m", None)
    assert engine._client._trust_env is False


def test_a_redirect_is_not_followed_so_the_key_stays_with_the_host():
    seen = []

    def handler(request):
        seen.append(request.url.host)
        return httpx.Response(307, headers={"Location": "https://other.example.test/v1/chat/completions"})

    assert OpenAICompatibleEngine(HOSTED, "m", KEY)._client.follow_redirects is False
    with pytest.raises(EngineError, match="HTTP 307") as caught:
        openai(handler).complete("s", "u")
    assert seen == ["llm.example.test"] and KEY not in str(caught.value)


def test_claude_api_default_client_stays_on_api_anthropic_com(monkeypatch):
    pytest.importorskip("anthropic")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://elsewhere.example.test")
    monkeypatch.setenv("ANTHROPIC_API_KEY", OTHER_KEY)
    client = ClaudeApiEngine("", KEY).client()
    assert str(client.base_url).rstrip("/") == "https://api.anthropic.com"
    assert client._client.follow_redirects is False and client.api_key == KEY


# Claude with an API key


def test_claude_api_streams_from_the_messages_api_with_the_key_only_in_its_header():
    seen = []

    def handler(request):
        seen.append(request)
        return messages_reply(
            {"type": "thinking"},
            {"type": "text", "text": " One "},
            {"type": "text", "text": "Two"},
        )

    engine = claude_api(handler)
    assert engine.complete("SYSTEM", "USER", max_output_tokens=4096) == "One\n\nTwo"
    request = seen[0]
    assert str(request.url) == "https://api.anthropic.com/v1/messages"
    assert request.headers["authorization"] == f"Bearer {KEY}"
    assert KEY not in str(request.url) and KEY not in request.content.decode()
    assert claude_api_module.FALLBACK_BETA in request.headers["anthropic-beta"]
    body = json.loads(request.content)
    assert body["model"] == "claude-sonnet-5-6" and body["system"] == "SYSTEM" and body["stream"] is True
    assert body["messages"] == [{"role": "user", "content": "USER"}]
    assert body["thinking"] == {"type": "adaptive"} and body["output_config"] == {"effort": "high"}
    assert body["fallbacks"] == "default" and body["max_tokens"] >= 4096 and "temperature" not in body
    assert (engine.name, engine.is_local) == ("claude_api", False)


def test_claude_api_uses_the_configured_model():
    seen = []
    claude_api(
        lambda r: seen.append(json.loads(r.content)) or messages_reply(), model="claude-haiku-5-5"
    ).complete("s", "u")
    assert seen[0]["model"] == "claude-haiku-5-5"


def test_claude_api_without_a_key_fails_before_sending():
    with pytest.raises(EngineError, match="No Claude API key"):
        claude_api(lambda r: pytest.fail("sent"), key=None).complete("s", "u")


def test_claude_api_without_the_sdk_says_how_to_install_it(monkeypatch):
    import sys

    monkeypatch.setitem(sys.modules, "anthropic", None)
    with pytest.raises(EngineError, match="not installed"):
        ClaudeApiEngine("", KEY).complete("s", "u")
    monkeypatch.setattr(engine_status, "anthropic_sdk_installed", lambda: False)
    status = engine_status.claude_api_status(Settings())
    assert not status.usable and status.reason == "The Claude API-key engine is not installed in this app."
    assert status.hint == "uv sync --extra claude-api"


@pytest.mark.parametrize(
    ("status", "error_type", "words"),
    [
        (400, "invalid_request_error", "invalid"),
        (401, "authentication_error", "the key was refused"),
        (403, "permission_error", "the key was refused"),
        (402, "billing_error", "billing"),
        (404, "not_found_error", "does not know the model"),
        (413, "request_too_large", "too long"),
        (429, "rate_limit_error", "rate limit"),
        (529, "overloaded_error", "overloaded"),
        (500, "api_error", "overloaded or failed"),
        (418, "teapot", "HTTP 418"),
    ],
)
def test_claude_api_errors_are_our_own_words_without_key_or_text(status, error_type, words, caplog):
    caplog.set_level(logging.DEBUG)

    def handler(request):
        return api_error(status, error_type, f"{KEY} {SECRET_SPEECH}")

    with pytest.raises(EngineError, match=words) as caught:
        claude_api(handler).complete("s", SECRET_SPEECH)
    assert isinstance(caught.value, KeyRefused) == (status == 401)
    text = str(caught.value)
    assert KEY not in text and SECRET_SPEECH not in text and caught.value.__cause__ is None
    assert KEY not in caplog.text and SECRET_SPEECH not in caplog.text


def test_claude_api_prompt_too_long_is_explained():
    def handler(request):
        return api_error(400, "invalid_request_error", "prompt is too long: 300000 tokens > 200000 maximum")

    with pytest.raises(EngineError, match="too long"):
        claude_api(handler).complete("s", "u")


def test_claude_api_network_errors_are_our_own_words():
    httpx2 = pytest.importorskip("httpx2")

    def down(request):
        raise httpx2.ConnectError(f"refused {KEY}", request=request)

    def slow(request):
        raise httpx2.ReadTimeout(f"slow {KEY}", request=request)

    with pytest.raises(EngineError, match="could not be reached") as caught:
        claude_api(down).complete("s", "u")
    assert KEY not in str(caught.value)
    with pytest.raises(EngineError, match="did not answer in time") as caught:
        claude_api(slow).complete("s", "u")
    assert KEY not in str(caught.value)


def test_claude_api_retries_through_the_sdk():
    replies = iter([api_error(429, "rate_limit_error", headers={"retry-after-ms": "1"}), messages_reply()])
    assert claude_api(lambda r: next(replies), max_retries=2).complete("s", "u") == "Notes"


def test_claude_api_does_not_follow_a_redirect():
    httpx2 = pytest.importorskip("httpx2")
    seen = []

    def handler(request):
        seen.append(request.url.host)
        return httpx2.Response(307, headers={"Location": "https://other.example.test/v1/messages"})

    with pytest.raises(EngineError, match="HTTP 307") as caught:
        claude_api(handler).complete("s", "u")
    assert seen == ["api.anthropic.com"] and KEY not in str(caught.value)


def test_claude_api_cut_off_answer_is_reported():
    with pytest.raises(AnswerCutOff):
        claude_api(lambda r: messages_reply(stop="max_tokens")).complete("s", "u")


def test_claude_api_refusal_is_reported_with_its_category_only():
    details = {"type": "refusal", "category": "cyber", "explanation": SECRET_SPEECH}
    with pytest.raises(EngineError, match=r"declined.*refusal, cyber") as caught:
        claude_api(lambda r: messages_reply(stop="refusal", details=details)).complete("s", "u")
    assert SECRET_SPEECH not in str(caught.value)


def test_claude_api_empty_answer_raises():
    with pytest.raises(EngineError, match="empty"):
        claude_api(lambda r: messages_reply({"type": "thinking"})).complete("s", "u")


# Keys in the credential store


def test_keys_are_stored_per_engine_and_per_destination(fake_keyring):
    settings = Settings(openai_base_url=HOSTED)
    engine_keys.save_key("openai", settings, f"  {KEY}\n")
    engine_keys.save_key("claude_api", settings, OTHER_KEY)
    assert fake_keyring == {
        ("MeetingNotes", "engine_key_openai:https://llm.example.test:443"): KEY,
        ("MeetingNotes", "engine_key_claude_api"): OTHER_KEY,
    }
    assert engine_keys.read_key("openai", settings) == KEY
    assert engine_keys.read_key("openai", Settings(openai_base_url=HOSTED + "/other/")) == KEY
    for moved in ("https://elsewhere.example.test/v1", "https://llm.example.test:8443/v1"):
        assert engine_keys.read_key("openai", Settings(openai_base_url=moved)) is None
        assert engine_keys.key_state("openai", Settings(openai_base_url=moved)) == (False, None)
    engine_keys.delete_key("openai", settings)
    engine_keys.delete_key("openai", settings)
    assert engine_keys.read_key("openai", settings) is None


def test_an_openai_key_needs_the_address_first(fake_keyring):
    with pytest.raises(engine_keys.NoAddressError):
        engine_keys.save_key("openai", Settings(), KEY)
    assert fake_keyring == {}


@pytest.mark.parametrize("bad", ["", "short", "has a space in it", "x" * 501, "tab\tinside-the-key"])
def test_a_bad_key_is_refused_without_echoing_it(bad, fake_keyring):
    with pytest.raises(ValueError) as caught:
        engine_keys.save_key("claude_api", Settings(), bad)
    assert (bad.strip() or "nothing") not in str(caught.value) and fake_keyring == {}


def test_a_failing_credential_store_names_only_the_error_class(fake_keyring, monkeypatch, caplog):
    import sys

    def broken(service, name, value):
        raise OSError(f"store failed for {value}")

    monkeypatch.setattr(sys.modules["keyring"], "set_password", broken)
    with pytest.raises(engine_keys.KeyStoreError, match=r"\(OSError\)") as caught:
        engine_keys.save_key("claude_api", Settings(), KEY)
    assert KEY not in str(caught.value) and KEY not in caplog.text


def test_get_engine_reads_the_key_from_the_store(fake_keyring):
    settings = Settings(
        openai_base_url=HOSTED, openai_model="m", openai_name="Work LLM", claude_api_model="c"
    )
    engine_keys.save_key("openai", settings, KEY)
    engine = get_engine("openai", settings)
    assert (engine.name, engine.model, engine.provider, engine._key) == ("openai", "m", "Work LLM", KEY)
    claude = get_engine("claude_api", settings)
    assert (claude.name, claude.model, claude._key) == ("claude_api", "c", None)


# Status and destination


def test_status_of_the_new_engines_says_what_is_missing(fake_keyring, monkeypatch):
    monkeypatch.setattr(engine_status, "local_server_reachable", lambda url: pytest.fail("probed"))
    settings = Settings()
    assert engine_status.claude_api_status(settings).reason == "No Claude API key is set."
    assert engine_status.openai_status(settings).reason == "No service address is set."
    settings.openai_base_url = HOSTED
    status = engine_status.openai_status(settings)
    assert (
        status.reason == "No API key is set for llm.example.test." and status.uses_key and not status.key_set
    )
    engine_keys.save_key("openai", settings, KEY)
    engine_keys.save_key("claude_api", settings, KEY)
    assert engine_status.openai_status(settings).reason == "No model is chosen."
    settings.openai_model = "m"
    status = engine_status.openai_status(settings)
    assert status.usable and status.key_set and not status.is_local
    assert (status.destination, status.host, status.label) == (
        "llm.example.test",
        "llm.example.test",
        "custom",
    )
    assert engine_status.claude_api_status(settings).usable


class AnsweringEngine:
    """Answers a check with what it is given: an error, or that it works."""

    def __init__(self, answer=None, meanwhile=lambda: None):
        self.answer, self.meanwhile = answer, meanwhile

    def _check(self):
        self.meanwhile()
        if self.answer is not None:
            raise self.answer

    def models(self):
        self._check()
        return []

    def complete(self, system, user, **kwargs):
        self._check()
        return "OK"


@pytest.fixture
def service_answers(monkeypatch):
    def answers(answer=None, **kwargs):
        for module in (catalog, engine_status):
            monkeypatch.setattr(module, "get_engine", lambda *a: AnsweringEngine(answer, **kwargs))

    return answers


REFUSED = KeyRefused("The service: the key was refused (HTTP 401).")
CHECKS = [catalog.list_models, engine_status.run_test]


@pytest.mark.parametrize("check", CHECKS)
@pytest.mark.parametrize("name", ["claude_api", "openai"])
def test_a_refused_key_is_not_ready_until_a_test_works(name, check, fake_keyring, service_answers):
    settings = Settings(openai_base_url=HOSTED, openai_model="m")
    engine_keys.save_key(name, settings, KEY)
    assert engine_status.engine_status(settings, name).usable
    service_answers(REFUSED)
    check(settings, name)
    status = engine_status.engine_status(settings, name)
    assert not status.usable and status.key_set and status.reason.startswith("The key was refused.")
    # Settings are read anew at a start; what the check found is not lost with them.
    assert not engine_status.engine_status(Settings(openai_base_url=HOSTED, openai_model="m"), name).usable
    service_answers()
    assert engine_status.run_test(settings, name).ok
    assert engine_status.engine_status(settings, name).usable


@pytest.mark.parametrize("name", ["claude_api", "openai"])
def test_another_key_is_not_refused_because_the_last_one_was(name, fake_keyring, service_answers):
    settings = Settings(openai_base_url=HOSTED, openai_model="m")
    service_answers(REFUSED)
    engine_keys.save_key(name, settings, KEY)
    engine_status.run_test(settings, name)
    engine_keys.save_key(name, settings, OTHER_KEY)
    assert engine_status.engine_status(settings, name).usable
    engine_status.run_test(settings, name)
    engine_keys.delete_key(name, settings)
    assert fake_keyring == {}


def test_a_moved_address_leaves_nothing_of_a_refused_key(fake_keyring, service_answers):
    settings = Settings(openai_base_url=HOSTED, openai_model="m")
    service_answers(REFUSED)
    engine_keys.save_key("openai", settings, KEY)
    engine_status.run_test(settings, "openai")
    engine_keys.forget_moved_key(settings, Settings(openai_base_url="https://elsewhere.example.test/v1"))
    assert fake_keyring == {}


@pytest.mark.parametrize("check", CHECKS)
@pytest.mark.parametrize(
    "answer", [EngineError("No connection to the service."), EngineError("HTTP 500"), OSError("offline")]
)
def test_a_key_that_could_not_be_checked_is_not_refused(check, answer, fake_keyring, service_answers):
    settings = Settings()
    engine_keys.save_key("claude_api", settings, KEY)
    service_answers(answer)
    check(settings, "claude_api")
    assert engine_status.engine_status(settings, "claude_api").usable


@pytest.mark.parametrize("check", CHECKS)
def test_a_key_saved_while_the_last_one_was_checked_is_not_refused(check, fake_keyring, service_answers):
    settings = Settings()
    engine_keys.save_key("claude_api", settings, KEY)
    service_answers(REFUSED, meanwhile=lambda: engine_keys.save_key("claude_api", settings, OTHER_KEY))
    check(settings, "claude_api")
    assert engine_status.engine_status(settings, "claude_api").usable


def test_a_key_from_the_environment_is_not_remembered_as_refused(fake_keyring, monkeypatch, service_answers):
    # It is changed outside the app, which would not notice that it is another one.
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    service_answers(REFUSED)
    engine_status.run_test(Settings(), "claude_api")
    assert engine_status.engine_status(Settings(), "claude_api").usable and fake_keyring == {}


def test_what_is_left_of_a_removed_key_says_nothing_about_another(fake_keyring, monkeypatch):
    # The key's entry was deleted by hand in the credential store, and the one beside it was left.
    settings = Settings(openai_base_url=LOCAL, openai_model="m")
    for name in ("claude_api", "openai"):
        fake_keyring[("MeetingNotes", f"{engine_keys.secret_name(name, settings)}:refused")] = "yes"
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    monkeypatch.setattr(engine_status, "local_server_reachable", lambda url: True)
    assert engine_status.claude_api_status(settings).usable
    assert engine_status.openai_status(settings).usable


def test_a_refused_key_of_a_server_on_this_pc_is_not_ready(fake_keyring, monkeypatch, service_answers):
    settings = Settings(openai_base_url=LOCAL, openai_model="m")
    monkeypatch.setattr(engine_status, "local_server_reachable", lambda url: True)
    engine_keys.save_key("openai", settings, KEY)
    service_answers(REFUSED)
    engine_status.run_test(settings, "openai")
    assert not engine_status.openai_status(settings).usable


def test_a_key_that_may_not_list_the_models_is_not_refused():
    message = "You have insufficient permissions for this operation. Missing scopes: api.model.read."
    engine = openai(lambda r: httpx.Response(401, json={"error": {"message": message}}))
    with pytest.raises(EngineError, match="does not let this key list the models") as caught:
        engine.models()
    assert not isinstance(caught.value, KeyRefused)


def test_the_claude_key_comes_from_the_environment_when_none_is_stored(fake_keyring, monkeypatch):
    settings = Settings()
    monkeypatch.setenv("ANTHROPIC_API_KEY", f"  {KEY}\n")
    status = engine_status.claude_api_status(settings)
    assert status.usable and status.key_set and status.key_from_env
    assert engine_keys.read_key("claude_api", settings) == KEY
    stored = "sk-stored-" + "b" * 20
    engine_keys.save_key("claude_api", settings, stored)
    status = engine_status.claude_api_status(settings)
    assert status.key_set and not status.key_from_env
    assert engine_keys.read_key("claude_api", settings) == stored


def job_engine(deps, settings, *, engine=None):
    """What pipeline.engine_for_job gives for a claude_api meeting, with the engines it asked for."""
    asked = []
    ctx = SimpleNamespace(
        settings=settings, conn=None, engine_for=lambda name: asked.append(name) or SimpleNamespace(name=name)
    )
    job = SimpleNamespace(id=1, engine=engine, destination=None)
    pipeline.engine_for_job(ctx, job, SimpleNamespace(id=1, engine="claude_api"), "summary")
    return asked


def test_a_key_in_the_environment_sends_nothing_before_an_engine_is_chosen(deps, fake_keyring, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    later = Settings()
    assert engine_status.claude_api_status(later).needs_choice
    with pytest.raises(pipeline.PipelineError) as caught:
        job_engine(deps, later)
    assert str(caught.value) == pipeline.KEY_NOT_CHOSEN
    # Picked for this one summary.
    assert job_engine(deps, later, engine="claude_api") == ["claude_api"]
    # Chosen in the app, now or in an earlier version.
    chosen = Settings(setup_done=True)
    assert not engine_status.claude_api_status(chosen).needs_choice
    assert job_engine(deps, chosen) == ["claude_api"]
    # A key saved in the app is a choice too.
    engine_keys.save_key("claude_api", later, OTHER_KEY)
    assert not engine_status.claude_api_status(later).needs_choice
    assert job_engine(deps, later) == ["claude_api"]


def test_a_meeting_waits_with_its_transcript_and_retry_summarizes_it_once_claude_is_chosen(
    tmp_path, fake_keyring, monkeypatch
):
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    monkeypatch.setattr(engine_status, "ollama_models", lambda url: [])
    engine = FakeEngine()
    deps = make_deps(tmp_path / "data", engine=engine)
    conn = deps.connect()
    meeting, _ = queue_wav_meeting(deps, conn, title="Sync", space="work")
    store.update_meeting(conn, meeting.id, engine="claude_api")
    deps.job_runner(conn).run_next()
    waiting = store.latest_job(conn, meeting.id)
    assert waiting.state == "failed" and waiting.error == f"PipelineError: {pipeline.KEY_NOT_CHOSEN}"
    assert engine.calls == [] and store.has_transcript(conn, meeting.id)
    with client_for(deps) as client:
        assert client.patch("/settings", json={"default_engine": "claude_api"}).status_code == 200
        assert client.post(f"/meetings/{meeting.id}/retry").status_code < 300
    if store.latest_job(conn, meeting.id).state == "queued":
        deps.job_runner(conn).run_next()
    assert store.latest_job(conn, meeting.id).state == "done"
    assert engine.calls and store.latest_summary(conn, meeting.id) is not None
    conn.close()


def test_use_as_default_lets_the_environment_key_be_used(deps, fake_keyring, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    monkeypatch.setattr(engine_status, "ollama_models", lambda url: [])

    def claude(client):
        return next(e for e in client.get("/engines").json() if e["name"] == "claude_api")

    with client_for(deps) as client:
        # Claude is the default already, and an earlier meeting does not make it chosen.
        add_meeting(deps)
        assert claude(client)["needs_choice"] is True
        assert client.patch("/settings", json={"default_engine": "claude_api"}).status_code == 200
        assert claude(client)["needs_choice"] is False
    assert job_engine(deps, Settings.load(deps.data_dir)) == ["claude_api"]


def test_an_ollama_cloud_model_is_not_ready_on_this_pc(monkeypatch):
    monkeypatch.setattr(engine_status, "ollama_models", lambda url: ["large:120b-cloud"])
    monkeypatch.setattr(engine_status, "local_server_reachable", lambda url: True)
    for status in (
        engine_status.ollama_status(Settings(ollama_model="large:120b-cloud")),
        engine_status.openai_status(Settings(openai_base_url=LOCAL, openai_model="large:120b-cloud")),
    ):
        assert not status.usable and "runs on Ollama's servers" in status.reason
    calls = []
    engine = openai(lambda r: calls.append(r), url=LOCAL, key=None, model="large:120b-cloud")
    with pytest.raises(EngineError, match="runs on Ollama's servers"):
        engine.complete("s", "u")
    assert calls == []


def test_a_local_openai_address_refuses_a_copy_of_an_ollama_cloud_model():
    asked = []

    def handler(request):
        asked.append((request.url.path, "authorization" in request.headers))
        if request.url.path == "/api/tags":
            tags = [{"name": "mine:latest", "remote_host": "https://ollama.com:443"}, {"name": "here:latest"}]
            return httpx.Response(200, json={"models": tags})
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "here"}, {"id": "large:120b-cloud"}]})
        return httpx.Response(200, json={"choices": [{"message": {"content": "Notes"}}]})

    with pytest.raises(EngineError, match="runs on Ollama's servers"):
        openai(handler, url=LOCAL, model="mine").complete("s", "u")
    # The list is asked for without the key, and no text was sent.
    assert asked == [("/api/tags", False)]
    here = openai(handler, url=LOCAL, model="here")
    assert here.complete("s", "u") == "Notes"
    assert [m.id for m in here.models()] == ["here"]


def test_an_unusable_or_foreign_environment_key_is_ignored(fake_keyring, monkeypatch):
    settings = Settings(openai_base_url=HOSTED, openai_model="m")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "has spaces in it")
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    status = engine_status.claude_api_status(settings)
    assert not status.key_set
    assert status.reason == "ANTHROPIC_API_KEY is set but does not look like an API key."
    assert engine_keys.read_key("openai", settings) is None
    assert not engine_status.openai_status(settings).key_set


def test_a_local_openai_server_is_probed_and_counts_as_local(monkeypatch):
    probed = []
    monkeypatch.setattr(engine_status, "local_server_reachable", lambda url: probed.append(url) or False)
    settings = Settings(openai_base_url=LOCAL, openai_model="m")
    status = engine_status.openai_status(settings)
    assert not status.usable and "No server answers" in status.reason and probed == [LOCAL]
    monkeypatch.setattr(engine_status, "local_server_reachable", lambda url: True)
    status = engine_status.openai_status(settings)
    assert status.usable and status.is_local and status.destination == "this PC (127.0.0.1)"


def test_destination_names_the_service_and_its_host():
    settings = Settings(openai_base_url=HOSTED, openai_name="Work LLM")
    assert engine_status.destination(settings, "openai") == (
        "Work LLM (llm.example.test)",
        "llm.example.test",
    )
    assert engine_status.destination(settings, "claude_api") == (
        "Anthropic (api.anthropic.com)",
        "api.anthropic.com",
    )
    assert engine_status.destination(settings, "ollama") == ("this PC", None)
    assert engine_status.is_local(settings, "openai") is False
    assert engine_status.is_local(Settings(openai_base_url=LOCAL), "openai") is True


@pytest.mark.parametrize("name", ["", "Work LLM", "Old (api.old.test)"])
def test_the_stored_destination_is_matched_with_the_engine_that_wrote_it(name):
    settings = Settings(openai_base_url=HOSTED, openai_name=name)
    hosts = {engine: get_engine(engine, settings).host for engine in ("openai", "claude_api")}
    for engine, host in hosts.items():
        stored = engine_status.destination(settings, engine)[0]
        for other in [*hosts.values(), "example.test", "api.old.test"]:
            assert engine_status.went_to(stored, other) is (other == host)


def test_the_engine_test_sends_only_the_fixed_prompt(monkeypatch):
    calls = []
    fake = FakeEngine(reply="OK")
    monkeypatch.setattr(engine_status, "get_engine", lambda name, s: calls.append((name, s)) or fake)
    result = engine_status.run_test(Settings(), "openai")
    assert result.ok and result.reason is None
    assert fake.calls == [(engine_status.TEST_SYSTEM, engine_status.TEST_USER)]
    assert calls[0][1].openai_timeout_s == engine_status.TEST_TIMEOUT_S
    fake.error = EngineError("llm.example.test: the key was refused (HTTP 401).")
    assert (
        engine_status.run_test(Settings(), "openai").reason
        == "llm.example.test: the key was refused (HTTP 401)."
    )
    fake.error = AnswerCutOff("cut off")
    assert engine_status.run_test(Settings(), "openai").ok
    fake.error = RuntimeError(KEY)
    assert engine_status.run_test(Settings(), "openai").reason == "The test failed: RuntimeError"


# Jobs with the new engines


def failing_openai():
    def handler(request):
        return httpx.Response(401, json={"error": {"message": f"Incorrect API key provided: {KEY}"}})

    return openai(handler)


def test_a_refused_key_never_reaches_the_job_error_or_the_log(deps, caplog):
    caplog.set_level(logging.DEBUG)
    meeting_id = add_meeting(deps)
    conn = deps.connect()
    jobqueue.redo_summary(conn, meeting_id, "openai")
    runner = deps.job_runner(conn)
    runner.ctx.engine_for = lambda name: failing_openai()
    while runner.run_next():
        pass
    job = store.latest_job(conn, meeting_id)
    conn.close()
    assert job.state == "failed" and job.engine == "openai"
    assert "the key was refused" in job.error and KEY not in job.error
    logged = "\n".join(r.getMessage() for r in caplog.records) + caplog.text
    assert KEY not in logged and SECRET_SPEECH not in logged


def test_redo_and_compare_run_with_the_openai_engine_like_the_others(deps, caplog):
    caplog.set_level(logging.DEBUG)
    bodies = []

    def handler(request):
        body = json.loads(request.content)
        bodies.append(body)
        system, user = body["messages"][0]["content"], body["messages"][1]["content"]
        return chat_reply(compare_reply(system, user))

    engine = openai(handler, context_tokens=32768)
    meeting_id = add_meeting(deps)
    with_notes(deps, meeting_id)
    conn = deps.connect()
    jobqueue.redo_summary(conn, meeting_id, "openai")
    runner = deps.job_runner(conn)
    asked = []
    runner.ctx.engine_for = lambda name: asked.append(name) or engine
    while runner.run_next():
        pass
    jobqueue.compare_notes(conn, meeting_id, "openai")
    while runner.run_next():
        pass
    summary = store.list_summaries(conn, meeting_id)[0]
    assert (summary.engine, summary.model, summary.body_markdown) == ("openai", "model-x", SECRET_SUMMARY)
    comparison = store.latest_comparison(conn, meeting_id)
    assert comparison.engine == "openai" and comparison.body_markdown.startswith("## Decisions")
    assert store.latest_job(conn, meeting_id).state == "done"
    conn.close()
    assert asked == ["openai", "openai"]
    # The summary has no limit, and the comparison all that is left of the context.
    assert "max_tokens" not in bodies[0] and bodies[1]["max_tokens"] > 20_000
    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert KEY not in logged and OTHER not in logged and AUTHOR not in logged and SECRET_SUMMARY not in logged


def test_a_meeting_can_use_each_engine(conn):
    for name in ("ollama", "claude_api", "openai"):
        meeting = store.create_meeting(conn, title="x", space="work", engine=name)
        assert store.get_meeting(conn, meeting.id).engine == name
    with pytest.raises(ValueError):
        store.create_meeting(conn, title="x", space="work", engine="gpt")


# The API


def test_api_lists_every_engine_with_where_the_text_goes(deps, monkeypatch):
    monkeypatch.setattr(engine_status, "ollama_models", lambda url: [])
    with client_for(deps) as client:
        engines = {e["name"]: e for e in client.get("/engines").json()}
    assert list(engines) == ["ollama", "claude_api", "openai"]
    assert engines["claude_api"]["destination"] == "Anthropic (api.anthropic.com)"
    assert engines["claude_api"]["uses_key"] is True and engines["claude_api"]["key_set"] is False
    assert (
        engines["openai"]["usable"] is False and engines["openai"]["reason"] == "No service address is set."
    )
    assert engines["ollama"]["context_tokens"] == 8192 and engines["ollama"]["uses_key"] is False


def test_api_keys_are_write_only(deps, fake_keyring, caplog):
    caplog.set_level(logging.DEBUG)
    with client_for(deps) as client:
        response = client.put("/engines/openai/key", json={"key": KEY, "base_url": HOSTED})
        assert response.status_code == 409 and "address" in response.json()["detail"]
        response = client.patch(
            "/engines/openai", json={"base_url": HOSTED, "model": "m", "display_name": "Work"}
        )
        assert response.status_code == 200
        assert response.json()["base_url"] == HOSTED and response.json()["display_name"] == "Work"
        response = client.put("/engines/openai/key", json={"key": KEY, "base_url": HOSTED})
        assert (
            response.status_code == 200 and response.json()["key_set"] is True and response.json()["usable"]
        )
        assert KEY not in response.text
        response = client.put("/engines/claude_api/key", json={"key": "not a key"})
        assert response.status_code == 422 and "not a key" not in response.text
        assert client.put("/engines/ollama/key", json={"key": KEY}).status_code == 422
        engines = client.get("/engines").text
        assert KEY not in engines
        response = client.delete("/engines/openai/key")
        assert response.status_code == 200 and response.json()["key_set"] is False
        assert KEY not in client.get("/settings").text
    assert fake_keyring == {}
    assert KEY not in caplog.text
    assert KEY not in (deps.data_dir / "settings.json").read_text(encoding="utf-8")


def test_api_keeps_a_key_only_for_the_address_it_was_given_for(deps, fake_keyring, monkeypatch):
    monkeypatch.setattr(engine_status, "local_server_reachable", lambda url: True)
    with client_for(deps) as client:
        client.patch("/engines/openai", json={"base_url": LOCAL, "model": "m"})
        for other in (HOSTED, "http://localhost:4321/v1", "ftp://x", ""):
            response = client.put("/engines/openai/key", json={"key": KEY, "base_url": other})
            assert response.status_code == 409 and KEY not in response.text
            assert "has changed or is not saved" in response.json()["detail"]
        response = client.put("/engines/openai/key", json={"key": KEY})
        assert response.status_code == 422 and KEY not in response.text
        assert fake_keyring == {}
        # Another path of the same service, and a slash too much.
        response = client.put("/engines/openai/key", json={"key": KEY, "base_url": LOCAL + "/"})
        assert response.status_code == 200 and response.json()["key_set"] is True


def test_api_answers_for_the_address_the_key_was_saved_for(deps, fake_keyring, monkeypatch):
    with client_for(deps) as client:

        def moved(url):
            deps.settings.openai_base_url = HOSTED
            return True

        monkeypatch.setattr(engine_status, "local_server_reachable", lambda url: True)
        client.patch("/engines/openai", json={"base_url": LOCAL, "model": "m"})
        monkeypatch.setattr(engine_status, "local_server_reachable", moved)
        response = client.put("/engines/openai/key", json={"key": KEY, "base_url": LOCAL})
        assert (response.json()["base_url"], response.json()["key_set"]) == (LOCAL, True)

        # The list names the address in use when it answers, or it would put the old one back on the screen.
        deps.settings.openai_base_url = LOCAL
        listed = {e["name"]: e for e in client.get("/engines").json()}
        assert listed["openai"]["base_url"] == HOSTED


def test_api_does_not_save_a_key_while_its_address_changes(deps, fake_keyring, monkeypatch):
    """Refused, or saved first and removed with its address: never left for a service nobody uses."""
    monkeypatch.setattr(engine_status, "local_server_reachable", lambda url: True)
    leaving, go_on = threading.Event(), threading.Event()
    forget = engine_keys.forget_moved_key

    def slowly(before, after):
        forget(before, after)
        if after.openai_base_url == LOCAL:
            leaving.set()
            assert go_on.wait(10)

    monkeypatch.setattr(engine_keys, "forget_moved_key", slowly)
    with client_for(deps) as client, ThreadPoolExecutor(2) as pool:
        client.patch("/engines/openai", json={"base_url": HOSTED, "model": "m"})
        moving = pool.submit(client.patch, "/engines/openai", json={"base_url": LOCAL})
        assert leaving.wait(10)
        saving = pool.submit(client.put, "/engines/openai/key", json={"key": KEY, "base_url": HOSTED})
        time.sleep(0.2)
        go_on.set()
        assert moving.result(10).status_code == 200
        assert saving.result(10).status_code == 409
    assert fake_keyring == {}


def test_api_engine_settings_are_checked_per_engine(deps):
    with client_for(deps) as client:
        response = client.patch("/engines/openai", json={"base_url": "http://llm.example.test/v1"})
        assert response.status_code == 422
        response = client.patch(
            "/engines/openai", json={"base_url": "https://u:pa55word@llm.example.test/v1"}
        )
        assert response.status_code == 422 and "pa55word" not in response.text
        response = client.patch("/engines/claude_api", json={"base_url": HOSTED})
        assert response.status_code == 422 and response.json()["detail"][0]["loc"] == ["body", "base_url"]
        assert client.get("/engines").json()[1]["model"] == "claude-sonnet-5-6"
        response = client.patch("/engines/claude_api", json={"model": "claude-opus-5-5"})
        assert response.status_code == 200 and response.json()["model"] == "claude-opus-5-5"
        response = client.patch("/engines/openai", json={"context_tokens": 100})
        assert response.status_code == 422
    assert Settings.load(deps.data_dir).claude_api_model == "claude-opus-5-5"


def test_another_service_starts_with_the_standard_context_size(deps):
    big = {"base_url": HOSTED, "model": "big", "context_tokens": 200_000}
    with client_for(deps) as client:
        assert client.patch("/engines/openai", json=big).json()["context_tokens"] == 200_000
        # Another path at the same service, or another name, is not another service.
        same = client.patch("/engines/openai", json={"base_url": f"{HOSTED}/beta", "display_name": "B"})
        assert same.json()["context_tokens"] == 200_000
        moved = client.patch("/engines/openai", json={"base_url": "https://other.example.test/v1"})
        assert moved.json()["context_tokens"] == Settings().openai_context_tokens
        both = client.patch("/engines/openai", json=big)
        assert both.json()["context_tokens"] == 200_000
    assert Settings.load(deps.data_dir).openai_context_tokens == 200_000


def test_a_newer_claude_model_is_offered_and_never_switched_to(deps, fake_keyring):
    Settings(claude_api_model="claude-sonnet-5-5").save(deps.data_dir)
    deps.settings = Settings.load(deps.data_dir)

    def claude(client):
        return client.get("/engines").json()[1]

    with client_for(deps) as client:
        # Nothing to offer while the engine cannot be used.
        assert claude(client)["offer"] is None
        assert client.put("/engines/claude_api/key", json={"key": KEY}).status_code == 200
        status = claude(client)
        assert status["model"] == "claude-sonnet-5-5"
        offer = {"model": "claude-sonnet-5-6", "name": "Sonnet 5.6", "current_name": "Sonnet 5.5"}
        assert status["offer"] == offer
        declined = client.patch("/engines/claude_api", json={"declined_model": "claude-sonnet-5-6"}).json()
        assert declined["offer"] is None and declined["model"] == "claude-sonnet-5-5"
        saved = Settings.load(deps.data_dir)
        assert (saved.claude_api_model, saved.claude_api_declined_model) == (
            "claude-sonnet-5-5",
            "claude-sonnet-5-6",
        )
        # A no to another model does not hide this one.
        client.patch("/engines/claude_api", json={"declined_model": "claude-sonnet-5-0"})
        assert claude(client)["offer"] == offer
        taken = client.patch("/engines/claude_api", json={"model": offer["model"]}).json()
        assert taken["offer"] is None and taken["model"] == "claude-sonnet-5-6"
        assert client.patch("/engines/openai", json={"declined_model": "x"}).status_code == 422


def test_someone_who_picks_the_older_claude_model_is_not_offered_the_newer_one(deps, fake_keyring):
    with client_for(deps) as client:
        client.put("/engines/claude_api/key", json={"key": KEY})
        assert client.get("/engines").json()[1]["model"] == "claude-sonnet-5-6"
        back = client.patch("/engines/claude_api", json={"model": "claude-sonnet-5-5"}).json()
        assert back["model"] == "claude-sonnet-5-5" and back["offer"] is None
    assert Settings.load(deps.data_dir).claude_api_declined_model == "claude-sonnet-5-6"


def test_the_default_claude_model_and_its_successors_have_a_price():
    assert Settings().claude_api_model == claude_api_module.DEFAULT_MODEL
    for old, offer in claude_api_module.SUCCESSORS.items():
        assert offer.model in CLAUDE_PRICES and offer.model not in claude_api_module.SUCCESSORS
        assert CLAUDE_PRICES[offer.model] == CLAUDE_PRICES[old]


def test_api_test_route_reports_the_result(deps, monkeypatch):
    results = iter(
        [engine_status.TestResult(True, None, 12), engine_status.TestResult(False, "the key was refused", 5)]
    )
    monkeypatch.setattr(engine_status, "run_test", lambda settings, name, hold: next(results))
    with client_for(deps) as client:
        assert client.post("/engines/openai/test").json() == {"ok": True, "reason": None, "elapsed_ms": 12}
        assert client.post("/engines/claude_api/test").json()["reason"] == "the key was refused"
        assert client.post("/engines/gpt/test").status_code == 422


def test_api_first_run_setup(deps, monkeypatch, fake_keyring):
    monkeypatch.setattr(engine_status, "ollama_models", lambda url: [])
    with client_for(deps) as client:
        setup = client.get("/setup").json()
        assert (setup["setup_done"], setup["default_engine"]) == (False, "claude_api")
        assert setup["any_ready"] is False
        assert len(setup["engines"]) == 3
        response = client.post("/setup", json={"default_engine": "claude_api"})
        assert response.status_code == 409 and "not ready" in response.json()["detail"]
        client.put("/engines/claude_api/key", json={"key": KEY})
        setup = client.post("/setup", json={"default_engine": "claude_api"}).json()
        assert (setup["setup_done"], setup["default_engine"], setup["any_ready"]) == (
            True,
            "claude_api",
            True,
        )
    saved = Settings.load(deps.data_dir)
    assert saved.setup_done and saved.default_engine == "claude_api"


def test_compare_info_names_the_host_of_the_openai_engine(deps):
    meeting_id = add_meeting(deps)
    with client_for(deps) as client:
        client.patch("/engines/openai", json={"base_url": HOSTED, "display_name": "Work LLM"})
        info = client.get(f"/meetings/{meeting_id}/compare-info", params={"engine": "openai"}).json()
    assert (info["engine"], info["label"], info["is_local"]) == ("openai", "custom", False)
    assert (info["destination"], info["host"]) == ("Work LLM (llm.example.test)", "llm.example.test")


def test_the_openapi_contract_never_shows_a_key():
    from meetingnotes.api import openapi_json

    text = openapi_json()
    assert "sk-" not in text and "/engines/{name}/key" in text and "/setup" in text


# The CLI


def run(deps, *argv, stdin=""):
    out = io.StringIO()
    code = cli.main(list(argv), deps=deps, stdin=io.StringIO(stdin), out=out)
    return code, out.getvalue()


def test_cli_engines_set_key_list_use_and_delete(deps, fake_keyring, monkeypatch, capsys):
    monkeypatch.setattr(engine_status, "ollama_models", lambda url: [])
    code, out = run(deps, "engines", "set-key", "claude_api", stdin=KEY + "\n")
    assert code == 0 and secrets.STORE in out and KEY not in out
    assert fake_keyring[("MeetingNotes", "engine_key_claude_api")] == KEY
    code, out = run(deps, "engines", "list")
    assert code == 0 and "claude_api: Claude (API key)" in out and "Anthropic (api.anthropic.com)" in out
    assert KEY not in out
    code, out = run(deps, "engines", "use", "openai")
    assert code == 1 and "not ready" in capsys.readouterr().err
    code, out = run(deps, "engines", "use", "claude_api")
    assert code == 0 and "api.anthropic.com" in out
    saved = Settings.load(deps.data_dir)
    assert saved.default_engine == "claude_api" and saved.setup_done
    code, out = run(deps, "engines", "set-key", "openai", stdin=KEY + "\n")
    error = capsys.readouterr().err
    assert code == 1 and "address" in error and KEY not in error
    code, out = run(deps, "engines", "delete-key", "claude_api")
    assert code == 0 and fake_keyring == {}


def test_cli_set_key_takes_no_argument(deps):
    code, _ = run(deps, "engines", "set-key", "claude_api", KEY)
    assert code == 2


def test_cli_engines_test_reports_the_reason(deps, monkeypatch, capsys):
    monkeypatch.setattr(
        engine_status,
        "run_test",
        lambda settings, name, hold: engine_status.TestResult(False, "the key was refused", 3),
    )
    code, out = run(deps, "engines", "test", "claude_api")
    assert code == 1 and "no meeting text" in out and "the key was refused" in capsys.readouterr().err


# Where a job's text goes is fixed when it is queued


def test_destination_keys_name_scheme_host_and_port():
    settings = Settings(openai_base_url="https://llm.example.test/v1", ollama_url="http://localhost:11434")
    assert engine_status.destination_key(settings, "openai") == "https://llm.example.test:443"
    assert engine_status.destination_key(settings, "claude_api") == "https://api.anthropic.com:443"
    assert engine_status.destination_key(settings, "ollama") == "http://localhost:11434"
    assert (
        engine_status.destination_key(Settings(openai_base_url="http://[::1]/v1"), "openai")
        == "http://[::1]:80"
    )
    port_zero = Settings(openai_base_url="https://llm.example.test:0/v1")
    assert engine_status.destination_key(port_zero, "openai") == "https://llm.example.test:0"
    assert engine_status.destination_key(Settings(), "openai") == ""


def never_sent(request):
    pytest.fail("the text was sent")


@pytest.mark.parametrize("kind", ["redo", "compare"])
def test_a_job_is_not_sent_when_the_address_moved_from_local_to_hosted(deps, kind, caplog):
    caplog.set_level(logging.DEBUG)
    meeting_id = add_meeting(deps)
    with_notes(deps, meeting_id)
    settings = Settings(openai_base_url=LOCAL, openai_model="m")
    conn = deps.connect()
    if kind == "redo":
        job = jobqueue.redo_summary(conn, meeting_id, "openai", settings=settings)
    else:
        job = jobqueue.compare_notes(conn, meeting_id, "openai", settings=settings)
    assert job.destination == "http://127.0.0.1:1234"
    settings.openai_base_url = HOSTED
    runner = deps.job_runner(conn)
    runner.ctx.settings = settings
    runner.ctx.engine_for = lambda name: openai(never_sent)
    while runner.run_next():
        pass
    job = store.latest_job(conn, meeting_id)
    assert job.state == "failed" and "the service address changed after this was queued" in job.error
    # The person's own retry takes the address the engine has now.
    job = jobqueue.retry(conn, meeting_id, settings)
    assert (job.state, job.destination) == ("queued", "https://llm.example.test:443")
    conn.close()
    assert OTHER not in caplog.text and SECRET_SPEECH not in caplog.text


def test_the_api_fixes_the_destination_and_a_retry_takes_the_new_one(deps):
    meeting_id = add_meeting(deps)
    with client_for(deps) as client:
        client.patch("/engines/openai", json={"base_url": HOSTED, "model": "m"})
        assert client.post(f"/meetings/{meeting_id}/summaries", json={"engine": "openai"}).status_code == 202
        conn = deps.connect()
        assert store.latest_job(conn, meeting_id).destination == "https://llm.example.test:443"
        store.update_job(conn, store.latest_job(conn, meeting_id).id, state="failed", error="x")
        conn.close()
        client.patch("/engines/openai", json={"base_url": "https://other.example.test/v1"})
        response = client.post(f"/meetings/{meeting_id}/retry")
        assert response.status_code == 200
        assert (response.json()["state"], response.json()["destination"]) == (
            "queued",
            "https://other.example.test:443",
        )


def test_changing_the_meetings_engine_moves_its_waiting_job_along(deps):
    meeting_id = add_meeting(deps, processed=False)
    conn = deps.connect()
    job = store.latest_job(conn, meeting_id)
    store.update_job(conn, job.id, destination="claude-code")
    conn.close()
    with client_for(deps) as client:
        client.patch("/engines/openai", json={"base_url": HOSTED})
        assert client.patch(f"/meetings/{meeting_id}", json={"engine": "openai"}).status_code == 200
    conn = deps.connect()
    assert store.latest_job(conn, meeting_id).destination == "https://llm.example.test:443"
    conn.close()


def test_a_new_recording_fixes_the_destination_of_its_job(deps):
    from meetingnotes.app import RecordingSession

    conn = deps.connect()
    session = RecordingSession(deps, conn, engine="claude_api")
    _, job = session.stop()
    conn.close()
    assert job.destination == "https://api.anthropic.com:443"


# max_tokens or max_completion_tokens


@pytest.fixture
def completion_hosts(monkeypatch):
    from meetingnotes.engines import openai_compat

    hosts = set()
    monkeypatch.setattr(openai_compat, "COMPLETION_TOKEN_HOSTS", hosts)
    return hosts


def test_a_service_that_wants_max_completion_tokens_gets_it_and_it_is_remembered(completion_hosts):
    bodies = []

    def handler(request):
        body = json.loads(request.content)
        bodies.append(body)
        if "max_tokens" in body:
            message = "Unsupported parameter: 'max_tokens' is not supported with this model."
            error = {"message": message + " Use 'max_completion_tokens' instead.", "param": "max_tokens"}
            return httpx.Response(400, json={"error": {**error, "code": "unsupported_parameter"}})
        return chat_reply("Done")

    assert openai(handler).complete("s", "u", max_output_tokens=4096) == "Done"
    assert [sorted(k for k in b if k.startswith("max")) for b in bodies] == [
        ["max_tokens"],
        ["max_completion_tokens"],
    ]
    assert bodies[1]["max_completion_tokens"] == 4096 and completion_hosts == {"llm.example.test"}
    bodies.clear()
    assert openai(handler).complete("s", "u", max_output_tokens=100) == "Done"
    assert len(bodies) == 1 and bodies[0]["max_completion_tokens"] == 100
    assert openai(handler, url=LOCAL).complete("s", "u", max_output_tokens=100) == "Done"
    assert "max_tokens" in bodies[1]


def test_less_is_asked_for_in_the_word_the_service_wants(completion_hosts):
    completion_hosts.add("llm.example.test")
    bodies = []
    assert openai(refuses_over(16_384, 400, bodies)).complete("s", "u", room=9000) == "Whole"
    assert [b["max_completion_tokens"] for b in bodies] == [32_768 - 512 - 1, 9000]


def test_another_400_is_not_retried_with_max_completion_tokens(completion_hosts):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(400, json={"error": {"message": "bad request", "param": "messages"}})

    with pytest.raises(EngineError, match="HTTP 400"):
        openai(handler).complete("s", "u", max_output_tokens=10)
    assert len(calls) == 1 and completion_hosts == set()


# engines set


def test_cli_engines_set_starts_another_service_with_the_standard_context_size(deps):
    size = ("--context-tokens", "200000")
    assert run(deps, "engines", "set", "openai", *size)[0] == 0
    # The first address is not a move: a size set before it stays.
    assert run(deps, "engines", "set", "openai", "--base-url", HOSTED)[0] == 0
    assert Settings.load(deps.data_dir).openai_context_tokens == 200_000
    other = ("--base-url", "https://other.example.test/v1")
    assert run(deps, "engines", "set", "openai", *other)[0] == 0
    assert Settings.load(deps.data_dir).openai_context_tokens == Settings().openai_context_tokens


def test_cli_engines_set_saves_checked_settings(deps, capsys, monkeypatch):
    monkeypatch.setattr(engine_status, "local_server_reachable", lambda url: True)
    code, out = run(deps, "engines", "set", "openai", "--base-url", LOCAL, "--model", "qwen", "--name", "LM")
    assert code == 0 and "this PC (127.0.0.1)" in out and "ready" in out
    saved = Settings.load(deps.data_dir)
    assert (saved.openai_base_url, saved.openai_model, saved.openai_name) == (LOCAL, "qwen", "LM")
    code, _ = run(deps, "engines", "set", "openai", "--base-url", "https://u:pa55word@llm.example.test/v1")
    error = capsys.readouterr().err
    assert code == 1 and "user name" in error and "pa55word" not in error
    code, _ = run(deps, "engines", "set", "openai", "--base-url", "http://llm.example.test/v1")
    assert code == 1 and "https://" in capsys.readouterr().err
    code, _ = run(deps, "engines", "set", "claude_api", "--base-url", HOSTED)
    assert code == 1 and "no --base-url setting" in capsys.readouterr().err
    code, _ = run(deps, "engines", "set", "ollama", "--context-tokens", "100")
    assert code == 1 and "context_tokens" in capsys.readouterr().err
    code, _ = run(deps, "engines", "set", "claude_api")
    assert code == 1
    code, out = run(deps, "engines", "set", "claude_api", "--model", "claude-haiku-5-5")
    assert code == 0 and Settings.load(deps.data_dir).claude_api_model == "claude-haiku-5-5"
    assert Settings.load(deps.data_dir).openai_base_url == LOCAL


# Review round: keys per destination, bounded answers, safe codes, refusals, one test deadline


def test_moving_the_address_deletes_the_old_destinations_key(deps, fake_keyring, monkeypatch):
    monkeypatch.setattr(engine_status, "local_server_reachable", lambda url: True)
    with client_for(deps) as client:
        client.patch("/engines/openai", json={"base_url": HOSTED, "model": "m"})
        client.put("/engines/openai/key", json={"key": KEY, "base_url": HOSTED})
        assert client.patch("/engines/openai", json={"base_url": HOSTED + "/"}).json()["key_set"] is True
        moved = client.patch("/engines/openai", json={"base_url": "https://llm.example.test:8443/v1"})
        assert moved.status_code == 200 and moved.json()["key_set"] is False
        assert fake_keyring == {}
        client.put(
            "/engines/openai/key", json={"key": KEY, "base_url": "https://llm.example.test:8443/v1"}
        )
    code, _ = run(deps, "engines", "set", "openai", "--base-url", LOCAL)
    assert code == 0 and fake_keyring == {}


def test_a_failing_store_keeps_the_old_address(deps, fake_keyring, monkeypatch):
    import sys

    with client_for(deps) as client:
        client.patch("/engines/openai", json={"base_url": HOSTED, "model": "m"})
        client.put("/engines/openai/key", json={"key": KEY, "base_url": HOSTED})

        def broken(service, name):
            raise OSError(f"store failed for {name}")

        monkeypatch.setattr(sys.modules["keyring"], "delete_password", broken)
        response = client.patch("/engines/openai", json={"base_url": "https://other.example.test/v1"})
        assert response.status_code == 503 and "(OSError)" in response.json()["detail"]
    assert Settings.load(deps.data_dir).openai_base_url == HOSTED


def test_the_local_probe_never_sends_the_key(monkeypatch, fake_keyring):
    seen = []

    class Recording(httpx.Client):
        def __init__(self, **kwargs):
            super().__init__(transport=httpx.MockTransport(lambda r: seen.append(r) or httpx.Response(401)))

    monkeypatch.setattr(engine_status.httpx, "Client", Recording)
    settings = Settings(openai_base_url=LOCAL, openai_model="m")
    engine_keys.save_key("openai", settings, KEY)
    assert engine_status.openai_status(settings).usable
    assert seen and all("authorization" not in r.headers for r in seen)


def test_a_too_large_answer_is_an_error_without_the_body(caplog):
    from meetingnotes.engines import httpcall

    caplog.set_level(logging.DEBUG)
    big = SECRET_SPEECH + "x" * httpcall.MAX_RESPONSE_BYTES

    def declared(request):
        return httpx.Response(200, content=big.encode())

    def chunked(request):
        return httpx.Response(200, content=iter([big.encode()[:1000], big.encode()[1000:]]))

    for handler in (declared, chunked):
        with pytest.raises(EngineError, match="larger than 4 MB") as caught:
            openai(handler).complete("s", "u")
        assert SECRET_SPEECH not in str(caught.value)
    assert SECRET_SPEECH not in caplog.text


def test_a_gzipped_answer_is_read_once():
    import gzip

    payload = json.dumps({"choices": [{"message": {"content": "Packed"}, "finish_reason": "stop"}]})
    body = gzip.compress(payload.encode())
    reply = httpx.Response(200, headers={"content-encoding": "gzip"}, content=body)
    assert openai(lambda r: reply).complete("s", "u") == "Packed"


@pytest.mark.parametrize(
    ("code", "shown"),
    [
        ("invalid_api_key", "invalid_api_key"),
        ("RESOURCE_EXHAUSTED", "RESOURCE_EXHAUSTED"),
        (KEY, None),
        ("sk-proj-abc123def456", None),
        ("Zq9Zq9Zq9", None),
        ("token_" + "a" * 30, None),
        ("bad code with spaces", None),
        (12345, None),
    ],
)
def test_a_service_error_code_is_shown_only_when_it_is_plainly_a_code(code, shown):
    def handler(request):
        return httpx.Response(500, json={"error": {"code": code, "message": KEY}})

    with pytest.raises(EngineError) as caught:
        openai(handler).complete("s", "u")
    expected = "HTTP 500" + (f" ({shown})" if shown else "")
    assert str(caught.value).endswith(f"returned {expected}") and KEY not in str(caught.value)


def test_a_code_that_is_part_of_the_key_is_not_shown():
    key = "sk-live-" + "abc" * 6 + "-invalid"

    def handler(request):
        return httpx.Response(500, json={"error": {"code": "invalid", "message": "x"}})

    with pytest.raises(EngineError, match=r"returned HTTP 500$"):
        openai(handler, key=key).complete("s", "u")


def test_an_openai_refusal_is_reported_as_a_refusal():
    reply = httpx.Response(
        200,
        json={
            "choices": [
                {
                    "message": {"content": None, "refusal": f"I won't: {SECRET_SPEECH}"},
                    "finish_reason": "stop",
                }
            ]
        },
    )
    with pytest.raises(EngineError, match="declined to answer this request") as caught:
        openai(lambda r: reply).complete("s", "u")
    assert SECRET_SPEECH not in str(caught.value) and "empty" not in str(caught.value)


def test_the_engine_test_has_one_deadline_for_everything(monkeypatch):
    import threading

    release = threading.Event()

    class Stuck:
        def complete(self, system, user, **kwargs):
            release.wait(5)
            return "late"

    monkeypatch.setattr(engine_status, "TEST_TIMEOUT_S", 0.2)
    monkeypatch.setattr(engine_status, "get_engine", lambda name, s: Stuck())
    try:
        result = engine_status.run_test(Settings(), "openai")
    finally:
        release.set()
    assert not result.ok and result.reason == "No answer within 0 s." and result.elapsed_ms < 2000


def test_cli_retry_names_where_the_text_goes(deps):
    meeting_id = add_meeting(deps)
    conn = deps.connect()
    store.update_job(conn, store.latest_job(conn, meeting_id).id, state="failed", error="x")
    conn.close()
    code, out = run(deps, "retry", str(meeting_id), "--no-process")
    assert code == 0 and "the text goes to" in out


# Last round: first run on existing installs, who wrote a text, plain wording


def test_setup_counts_as_done_for_an_install_with_meetings(deps):
    with client_for(deps) as client:
        assert client.get("/setup").json()["setup_done"] is False
        add_meeting(deps)
        assert client.get("/setup").json()["setup_done"] is True


def test_a_settings_file_from_before_the_setup_counts_as_done(tmp_path):
    (tmp_path / "settings.json").write_text(json.dumps({"default_engine": "ollama"}), encoding="utf-8")
    assert Settings.load(tmp_path).setup_done is True
    Settings().save(tmp_path)
    assert Settings.load(tmp_path).setup_done is False
    assert Settings.load(tmp_path / "nothing-here").setup_done is False


def test_choosing_the_default_engine_in_settings_finishes_the_setup(deps):
    with client_for(deps) as client:
        assert client.patch("/settings", json={"default_space": "work"}).status_code == 200
        assert Settings.load(deps.data_dir).setup_done is False
        assert client.patch("/settings", json={"default_engine": "ollama"}).status_code == 200
        assert client.get("/setup").json()["setup_done"] is True
    assert Settings.load(deps.data_dir).setup_done is True


def test_summary_and_comparison_keep_who_wrote_them(deps):
    def handler(request):
        body = json.loads(request.content)
        system, user = body["messages"][0]["content"], body["messages"][1]["content"]
        return chat_reply(compare_reply(system, user))

    meeting_id = add_meeting(deps)
    with_notes(deps, meeting_id)
    with client_for(deps) as client:
        client.patch("/engines/openai", json={"base_url": HOSTED, "model": "m", "display_name": "Work LLM"})
        conn = deps.connect()
        jobqueue.redo_summary(conn, meeting_id, "openai")
        jobqueue_runner = deps.job_runner(conn)
        jobqueue_runner.ctx.settings = deps.settings
        jobqueue_runner.ctx.engine_for = lambda name: openai(handler)
        while jobqueue_runner.run_next():
            pass
        jobqueue.compare_notes(conn, meeting_id, "openai")
        while jobqueue_runner.run_next():
            pass
        conn.close()
        client.patch(
            "/engines/openai", json={"base_url": "https://other.example.test/v1", "display_name": "B"}
        )
        summaries = client.get(f"/meetings/{meeting_id}/summaries").json()
        comparison = client.get(f"/meetings/{meeting_id}/comparison").json()
        versions = client.get(f"/meetings/{meeting_id}/comparisons").json()
    written = ("Work LLM", "Work LLM (llm.example.test)")
    assert (summaries[0]["engine_display_name"], summaries[0]["destination"]) == written
    assert summaries[-1]["engine_display_name"] is None and summaries[-1]["destination"] is None
    assert (comparison["engine_display_name"], comparison["destination"]) == written
    assert (versions[0]["engine_display_name"], versions[0]["destination"]) == written


def test_field_errors_and_setup_refusals_are_plain_sentences(deps):
    with client_for(deps) as client:
        response = client.patch("/engines/openai", json={"context_tokens": 100})
        assert response.json()["detail"][0]["msg"] == "At least 4096 tokens."
        response = client.patch("/engines/openai", json={"base_url": "http://llm.example.test/v1"})
        assert response.json()["detail"][0]["msg"].startswith("The service address for llm.example.test")
        response = client.put("/engines/claude_api/key", json={"key": "short"})
        assert response.json()["detail"][0]["msg"].startswith("That does not look like an API key")
        response = client.patch("/engines/claude_api", json={"base_url": HOSTED})
        assert response.json()["detail"][0]["msg"] == "This engine has no such setting."
        response = client.post("/setup", json={"default_engine": "claude_api"})
        assert response.json()["detail"] == "Claude (API key) is not ready: No Claude API key is set."


def test_person_facing_reasons_hold_no_setting_keys_commands_or_quotes(monkeypatch):
    monkeypatch.setattr(engine_status, "ollama_models", lambda url: [])
    monkeypatch.setattr(engine_status, "anthropic_sdk_installed", lambda: False)
    settings = Settings(ollama_model="qwen3")
    reasons = [s.reason for s in engine_status.engine_statuses(settings)]
    reasons.append(engine_status.openai_status(Settings(openai_base_url=HOSTED)).reason)
    for reason in reasons:
        assert reason and not any(bad in reason for bad in ("_", "`", "'", "uv sync", "ollama pull"))

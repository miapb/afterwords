import json
import socket

import httpx
import pytest

from meetingnotes.config import Settings
from meetingnotes.core.summarize import summarize_text
from meetingnotes.engines import ENGINE_NAMES, AnswerCutOff, EngineConfigError, EngineError, get_engine
from meetingnotes.engines.ollama import OllamaEngine, check_loopback_url


@pytest.fixture(autouse=True)
def no_sockets(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("a test tried to open a socket")

    # socket.socket itself stays: asyncio's loop on Windows needs a local socketpair.
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)


# Ollama


def ok_reply(content="Notes"):
    return httpx.Response(
        200,
        json={
            "model": "m",
            "message": {"role": "assistant", "content": content},
            "done": True,
            "done_reason": "stop",
        },
    )


def ollama(handler, *, model="qwen3:8b", url="http://127.0.0.1:11434", tags=None, **kwargs):
    def answer(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": tags or []})
        return handler(request)

    client = httpx.Client(transport=httpx.MockTransport(answer))
    return OllamaEngine(url, model, client=client, **kwargs)


@pytest.mark.parametrize(
    ("model", "tags"),
    [
        ("large:120b-cloud", []),
        ("Large:Cloud", []),
        # A copy of a cloud model under a name of its own.
        ("mine", [{"name": "mine:latest", "remote_host": "https://ollama.com:443"}]),
    ],
)
def test_ollama_sends_nothing_to_a_model_on_its_own_servers(model, tags):
    calls = []
    engine = ollama(lambda r: calls.append(r) or ok_reply(), model=model, tags=tags)
    with pytest.raises(EngineError, match="runs on Ollama's servers, not on this PC"):
        engine.complete("s", "u")
    assert calls == []


def test_ollama_still_answers_when_its_model_list_does_not():
    def handler(request):
        return httpx.Response(500) if request.url.path == "/api/tags" else ok_reply("Notes")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    assert OllamaEngine("http://127.0.0.1:11434", "m", client=client).complete("s", "u") == "Notes"


def test_ollama_uses_a_model_on_this_pc_beside_one_in_the_cloud():
    tags = [{"name": "mine:latest"}, {"name": "other:latest", "remote_host": "https://ollama.com:443"}]
    assert ollama(lambda r: ok_reply("Notes"), model="mine", tags=tags).complete("s", "u") == "Notes"


def test_ollama_posts_system_and_user_messages_with_num_ctx():
    seen = []

    def handler(request):
        seen.append(request)
        return ok_reply("  The summary  ")

    engine = ollama(handler, num_ctx=16384)

    assert engine.complete("Template", "Transcript") == "The summary"
    request = seen[0]
    assert request.method == "POST"
    assert str(request.url) == "http://127.0.0.1:11434/api/chat"
    body = json.loads(request.content)
    assert body == {
        "model": "qwen3:8b",
        "messages": [
            {"role": "system", "content": "Template"},
            {"role": "user", "content": "Transcript"},
        ],
        "stream": True,
        "think": False,
        # Or Ollama drops half of the text when text and answer don't fit, and says nothing.
        "shift": False,
        "options": {"num_ctx": 16384, "num_predict": 16384},
    }


def test_ollama_asks_again_without_the_thinking_setting_when_it_is_refused():
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        if "think" in seen[-1]:
            return httpx.Response(400, json={"error": '"m" does not support thinking'})
        return ok_reply()

    assert ollama(handler).complete("s", "u") == "Notes"
    assert ["think" in body for body in seen] == [True, False]


def test_ollama_asks_without_the_thinking_setting_only_once():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(400, json={"error": "think is not supported"})

    with pytest.raises(EngineError, match="HTTP 400"):
        ollama(handler).complete("s", "u")
    assert len(seen) == 2


def test_ollama_engine_identifies_as_local():
    engine = ollama(lambda r: ok_reply())
    assert (engine.name, engine.is_local, engine.model) == ("ollama", True, "qwen3:8b")


def test_ollama_trailing_slash_in_url_is_ignored():
    seen = []
    engine = ollama(lambda r: seen.append(r) or ok_reply(), url="http://localhost:11434/")
    engine.complete("s", "u")
    assert str(seen[0].url) == "http://localhost:11434/api/chat"


def test_ollama_max_input_chars_follows_num_ctx():
    small = ollama(lambda r: ok_reply(), num_ctx=8192)
    large = ollama(lambda r: ok_reply(), num_ctx=32768)
    assert small.max_input_chars == (8192 - 2560) * 3
    assert large.max_input_chars > small.max_input_chars


def test_ollama_rejects_tiny_num_ctx():
    with pytest.raises(ValueError, match="num_ctx"):
        ollama(lambda r: ok_reply(), num_ctx=2048)


def test_ollama_refuses_input_over_its_limit_without_calling():
    calls = []
    engine = ollama(lambda r: calls.append(r) or ok_reply())
    with pytest.raises(EngineError, match="over this engine's limit"):
        engine.complete("s", "x" * engine.max_input_chars)
    assert calls == []


@pytest.mark.parametrize("model", ["", "   "])
def test_ollama_empty_model_is_a_clear_error(model):
    calls = []
    engine = ollama(lambda r: calls.append(r) or ok_reply(), model=model)
    with pytest.raises(EngineError, match="No Ollama model is chosen"):
        engine.complete("s", "u")
    assert calls == []


def test_ollama_not_running_is_a_clear_error():
    def handler(request):
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(EngineError, match="not running"):
        ollama(handler).complete("s", "u")


def test_ollama_model_not_pulled_says_to_download_it():
    engine = ollama(lambda r: httpx.Response(404, json={"error": "model 'qwen3:8b' not found"}))
    with pytest.raises(EngineError, match="qwen3:8b is not downloaded yet"):
        engine.complete("s", "u")


def test_ollama_timeout_is_a_clear_error():
    def handler(request):
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(EngineError, match="sent nothing for 30 s. Restart Ollama"):
        ollama(handler, timeout_s=30).complete("s", "u")


def test_ollama_can_write_every_sign():
    text = "one\x85two\u2028three"
    line = json.dumps({"message": {"content": text}, "done": True}, ensure_ascii=False).encode()
    assert ollama(lambda r: httpx.Response(200, content=line)).complete("s", "u") == text


def test_half_an_answer_of_ollama_is_no_answer():
    lines = b'{"message": {"content": "We decided"}, "done": false}\n'
    with pytest.raises(EngineError, match="stopped in the middle"):
        ollama(lambda r: httpx.Response(200, content=lines)).complete("s", "u")
    failed = lines + b'{"error": "out of memory"}\n'
    with pytest.raises(EngineError, match="Ollama error: out of memory"):
        ollama(lambda r: httpx.Response(200, content=failed)).complete("s", "u")


def test_an_ollama_model_that_repeats_itself_is_stopped():
    seen = []
    ollama(lambda r: seen.append(json.loads(r.content)) or ok_reply(), num_ctx=8192).complete("s", "u")
    assert seen[0]["options"]["num_predict"] == 8192


def test_ollama_server_error_includes_its_message():
    engine = ollama(lambda r: httpx.Response(500, json={"error": "out of memory"}))
    with pytest.raises(EngineError, match="HTTP 500: out of memory"):
        engine.complete("s", "u")


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, text="not json"),
        httpx.Response(200, json=["a list"]),
        httpx.Response(200, json={"done": True}),
        httpx.Response(200, json={"message": {"role": "assistant", "content": "   "}, "done": True}),
        httpx.Response(200, json={"error": "failed to generate"}),
    ],
)
def test_ollama_bad_or_empty_responses_raise(response):
    with pytest.raises(EngineError):
        ollama(lambda r: response).complete("s", "u")


@pytest.mark.parametrize(
    ("answer", "kept"),
    [
        ("We are to write notes.\n 1. Topics\n</think>\n\n## Summary\n- A", "## Summary\n- A"),
        ("<think>\nLet me see.</think>\n- A", "- A"),
        ("<think>Let me see.</think>- A", "- A"),
        ("Let me see.\n</think>- A", "- A"),
        ("- A\n- It fails on </think>\n- B", "- A\n- It fails on </think>\n- B"),
        ("- Kari showed the </think> tag to us.\n- B", "- Kari showed the </think> tag to us.\n- B"),
        ("- A", "- A"),
    ],
)
def test_the_thoughts_of_a_model_are_not_in_its_answer(answer, kept):
    """qwen3:4b in Ollama writes them although it is asked not to, with only the tag at their end."""
    assert ollama(lambda r: ok_reply(answer)).complete("s", "u") == kept


def test_an_answer_of_thoughts_alone_is_empty():
    with pytest.raises(EngineError, match="empty answer"):
        ollama(lambda r: ok_reply("We are to write notes.\n</think>\n")).complete("s", "u")


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:11434",
        "http://localhost:11434",
        "http://LOCALHOST:11434",
        "http://[::1]:11434",
        "https://127.0.0.1",
        "http://127.0.0.2:11434",
    ],
)
def test_loopback_urls_are_accepted(url):
    assert check_loopback_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1.evil.com:11434",
        "http://localhost@evil.com:11434",
        "http://evil.com@localhost:11434",
        "http://user:pw@127.0.0.1:11434",
        "http://localhost.evil.com",
        "http://evil.com/127.0.0.1",
        "http://192.168.1.10:11434",
        "http://0.0.0.0:11434",
        "http://[::ffff:8.8.8.8]:11434",
        "http://127.1:11434",
        "ftp://127.0.0.1",
        "127.0.0.1:11434",
        "",
        "http://127.0.0.1:notaport",
    ],
)
def test_non_loopback_urls_are_refused(url):
    with pytest.raises(ValueError):
        check_loopback_url(url)


def test_ollama_engine_refuses_remote_url_at_construction():
    with pytest.raises(ValueError, match="is not this PC"):
        OllamaEngine("http://ollama.example.com:11434", "m")


def test_ollama_default_client_ignores_proxy_env(monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.example.com:8080")
    engine = OllamaEngine("http://127.0.0.1:11434", "m")
    assert engine._client.trust_env is False
    engine._client.close()


# Registry


def test_get_engine_builds_each_engine_from_settings():
    settings = Settings(ollama_url="http://localhost:11434", ollama_model="llama3")
    ollama_engine = get_engine("ollama", settings)
    assert (ollama_engine.name, ollama_engine.model) == ("ollama", "llama3")
    assert set(ENGINE_NAMES) == {"ollama", "claude_api", "openai", "local"}


def test_get_engine_unknown_name_lists_valid_names():
    with pytest.raises(ValueError, match="ollama, claude_api"):
        get_engine("gpt", Settings())


def test_get_engine_refuses_remote_ollama_url():
    with pytest.raises(ValueError, match="is not this PC"):
        get_engine("ollama", Settings(ollama_url="http://10.0.0.5:11434"))


def test_a_bad_ollama_url_does_not_echo_the_url():
    with pytest.raises(EngineConfigError) as info:
        check_loopback_url("ftp://user:secret@127.0.0.1")
    assert "secret" not in str(info.value)
    assert isinstance(info.value, ValueError)


def test_ollama_keeps_room_for_a_long_answer_when_asked():
    seen = []
    engine = ollama(lambda r: seen.append(json.loads(r.content)) or ok_reply(), num_ctx=8192)
    limit = engine.input_limit(4096)
    assert limit == (8192 - 512 - 4096) * 3 < engine.max_input_chars
    engine.complete("s", "x" * (limit - 1), max_output_tokens=4096)
    assert seen[-1]["options"] == {"num_ctx": 8192, "num_predict": 4096}
    with pytest.raises(EngineError, match="over this engine's limit"):
        engine.complete("s", "x" * limit, max_output_tokens=4096)
    assert len(seen) == 1
    assert ollama(lambda r: ok_reply(), num_ctx=4096).input_limit(4096) == 0


def test_ollama_gives_an_answer_with_room_all_that_is_left_of_the_context():
    seen = []
    engine = ollama(lambda r: seen.append(json.loads(r.content)) or ok_reply(), num_ctx=8192)
    engine.complete("s", "x" * 2999, room=2048)
    assert seen[-1]["options"] == {"num_ctx": 8192, "num_predict": 8192 - 512 - 1000}
    # Never less than the room, and never more than fits.
    limit = engine.input_limit(2048)
    engine.complete("s", "x" * (limit - 1), room=2048)
    assert seen[-1]["options"] == {"num_ctx": 8192, "num_predict": 2048}
    with pytest.raises(EngineError, match="over this engine's limit"):
        engine.complete("s", "x" * limit, room=2048)
    assert len(seen) == 2


def test_ollama_refuses_an_answer_cut_off_at_the_length_limit():
    reply = {
        "model": "m",
        "message": {"role": "assistant", "content": "It was decided to"},
        "done": True,
        "done_reason": "length",
    }
    with pytest.raises(AnswerCutOff, match="cut off") as info:
        ollama(lambda r: httpx.Response(200, json=reply)).complete("s", "u", max_output_tokens=4)
    assert "decided" not in str(info.value)


def test_a_part_that_fills_ollamas_room_is_done_in_halves_also_when_it_wrote_nothing():
    """A model that thinks can use all the room for that."""
    asked = []

    def handler(request):
        user = json.loads(request.content)["messages"][1]["content"]
        asked.append(user)
        if "Part 1 of" in user or len(user) < 1500:
            return ok_reply("- We move in May.")
        return httpx.Response(200, json={"message": {"content": ""}, "done": True, "done_reason": "length"})

    transcript = "".join(f"[00:00:{i % 60:02}] me: This is line {i} of the meeting.\n" for i in range(200))
    engine = ollama(handler, num_ctx=4096)
    assert summarize_text(engine, "Write notes.", transcript) == "- We move in May."
    assert any(len(user) >= 1500 for user in asked)
    halves = "".join(user for user in asked if len(user) < 1500)
    assert all(f"line {i} of" in halves for i in range(200))

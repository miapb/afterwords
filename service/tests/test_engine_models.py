"""Listing the models a service offers, and what an account's problems are called. Only fake transports;
no real key is used."""
import httpx
import pytest

from meetingnotes.config import Settings
from meetingnotes.engines import EngineError, KeyRefused, catalog
from meetingnotes.engines.catalog import ModelChoice
from meetingnotes.engines.ollama import OllamaEngine
from test_api import client_for
from test_engines_keyed import KEY, LOCAL, api_error, claude_api, no_sockets, openai  # noqa: F401


def listing(*items):
    return httpx.Response(200, json={"object": "list", "data": list(items)})


def ids(choices):
    return [choice.id for choice in choices]


def test_openai_models_are_the_chat_ones_newest_first_with_one_suggested():
    seen = []

    def handler(request):
        seen.append(request)
        names = (
            "gpt-6-luna", "gpt-6.2-sol", "gpt-6.3-astra", "gpt-6.2-sol-2026-09-01", "gpt-6.2-sol-pro",
            "gpt-4-0613", "gpt-6-codex", "text-embedding-3-large", "whisper-1", "gpt-audio", "tts-1",
            "gpt-image-2", "omni-moderation-latest", "gpt-realtime", "davinci-002",
        )
        return listing(*({"id": n, "created": 100 + i} for i, n in enumerate(names)))

    models = openai(handler, url="https://api.openai.com/v1").models()
    assert ids(models) == ["gpt-6.3-astra", "gpt-6.2-sol", "gpt-6-luna"]
    assert [c.id for c in models if c.recommended] == ["gpt-6.2-sol"]
    assert {c.context_tokens for c in models} == {1_050_000}
    (request,) = seen
    assert request.method == "GET" and str(request.url) == "https://api.openai.com/v1/models"
    assert request.headers["authorization"] == f"Bearer {KEY}" and not request.content


def test_openrouter_lists_what_the_key_can_use_and_only_text_models():
    def handler(request):
        assert request.url.path == "/api/v1/models/user"
        return listing(
            {"id": "a/chat", "name": "A: Chat", "context_length": 200000,
             "architecture": {"output_modalities": ["text"]}},
            {"id": "a/chat:batch", "architecture": {"output_modalities": ["text"]}},
            {"id": "a/pictures", "architecture": {"output_modalities": ["image", "text"]}},
        )

    models = openai(handler, url="https://openrouter.ai/api/v1").models()
    assert models == [ModelChoice("a/chat", "A: Chat", 200000)]


def test_mistral_lists_each_chat_model_once_under_its_lasting_name():
    chat = {"completion_chat": True}
    aliases = ["mistral-medium-2610", "mistral-medium-latest"]

    def handler(request):
        return listing(
            {"id": "mistral-medium-2610", "aliases": aliases, "capabilities": chat},
            {"id": "mistral-medium-latest", "aliases": aliases, "capabilities": chat,
             "max_context_length": 131072},
            {"id": "mistral-moderation-latest", "capabilities": {"completion_chat": False}},
            {"id": "old-latest", "capabilities": chat, "deprecation": "2026-01-01T00:00:00Z"},
            {"id": "open-small", "aliases": [], "capabilities": chat},
        )

    models = openai(handler, url="https://api.mistral.ai/v1").models()
    assert ids(models) == ["mistral-medium-latest", "open-small"]
    assert models[0].recommended and models[0].context_tokens == 131072


def test_groq_models_that_are_off_or_guards_are_left_out():
    def handler(request):
        return listing(
            {"id": "openai/gpt-oss-120b", "active": True, "context_window": 131072},
            {"id": "openai/gpt-oss-safeguard-20b", "active": True},
            {"id": "meta-llama/llama-prompt-guard-2-86m", "active": True},
            {"id": "whisper-large-v3", "active": True},
            {"id": "gone", "active": False},
        )

    models = openai(handler, url="https://api.groq.com/openai/v1").models()
    assert models == [ModelChoice("openai/gpt-oss-120b", "openai/gpt-oss-120b", 131072, True)]


def test_a_local_server_lists_its_models_without_a_key():
    def handler(request):
        assert "authorization" not in request.headers
        return listing({"id": "qwen"}, {"id": "text-embedding-nomic"}, {"id": 7}, "odd", {"id": ""})

    assert ids(openai(handler, url=LOCAL, key=None).models()) == ["qwen"]


def test_a_hosted_service_is_not_asked_without_a_key():
    def handler(request):
        raise AssertionError("asked")

    with pytest.raises(EngineError, match="No API key"):
        openai(handler, key=None).models()


@pytest.mark.parametrize(
    ("status", "words"),
    [(401, "key was refused"), (403, "does not let this key"), (404, "no list of models"), (500, "HTTP 500")],
)
def test_a_refused_model_list_never_passes_the_services_text_on(status, words, caplog):
    engine = openai(lambda r: httpx.Response(status, json={"error": {"message": f"bad key {KEY}"}}))
    with pytest.raises(EngineError, match=words) as caught:
        engine.models()
    assert isinstance(caught.value, KeyRefused) == (status == 401)
    assert KEY not in str(caught.value) and KEY not in caplog.text


@pytest.mark.parametrize("body", [b"<html>", b'{"data": 3}', b"7"])
def test_a_model_list_that_is_none(body):
    with pytest.raises(EngineError):
        openai(lambda r: httpx.Response(200, content=body)).models()


def claude_model(model_id, *, adaptive=True, lifecycle="active"):
    no, yes = {"supported": False}, {"supported": True}
    effort = {"supported": adaptive, "low": yes, "medium": yes, "high": yes if adaptive else no, "max": yes}
    return {
        "type": "model",
        "id": model_id,
        "display_name": model_id.replace("-", " ").title(),
        "created_at": "2026-10-01T00:00:00Z",
        "lifecycle": lifecycle,
        "max_input_tokens": 1000000,
        "capabilities": {
            "effort": effort,
            "thinking": {"supported": True, "types": {"adaptive": yes if adaptive else no, "enabled": yes}},
        },
    }


def test_claude_models_are_those_that_take_our_request():
    httpx2 = pytest.importorskip("httpx2")
    seen = []

    def handler(request):
        seen.append(request)
        data = [
            claude_model("claude-opus-5-6"),
            claude_model("claude-sonnet-5-6"),
            claude_model("claude-haiku-4-5", adaptive=False),
            claude_model("claude-old", lifecycle="retired"),
        ]
        return httpx2.Response(200, json={"data": data, "has_more": False, "first_id": "a", "last_id": "b"})

    models = claude_api(handler).models()
    assert ids(models) == ["claude-opus-5-6", "claude-sonnet-5-6"]
    assert models[1] == ModelChoice("claude-sonnet-5-6", "Claude Sonnet 5 6", 1000000, True)
    assert seen[0].method == "GET" and seen[0].url.path == "/v1/models"


def test_a_wrong_claude_key_is_told_by_the_model_list():
    with pytest.raises(EngineError, match="401"):
        claude_api(lambda r: api_error(401, "authentication_error")).models()


@pytest.mark.parametrize(
    ("message", "words"),
    [
        (f"Your credit balance is too low {KEY}", "no credit left"),
        ("You have reached your specified API usage limits.", "spend limit"),
        ("The anthropic-workspace-id header is required", "one workspace"),
    ],
)
def test_claude_account_problems_have_their_own_words(message, words):
    engine = claude_api(lambda r: api_error(400, "invalid_request_error", message))
    with pytest.raises(EngineError, match=words) as caught:
        engine.complete("s", "u")
    assert KEY not in str(caught.value)


@pytest.mark.parametrize(
    ("status", "code", "words"),
    [
        (402, None, "no credit left"),
        (429, "insufficient_quota", "no credit left"),
        (429, "rate_limit_exceeded", "rate limit"),
        (413, "rate_limit_exceeded", "per minute"),
        (413, "too_big", "too long"),
    ],
)
def test_account_problems_at_an_openai_compatible_service(status, code, words):
    engine = openai(lambda r: httpx.Response(status, json={"error": {"code": code, "message": KEY}}))
    with pytest.raises(EngineError, match=words) as caught:
        engine.complete("s", "u")
    assert KEY not in str(caught.value)


def test_ollama_lists_downloaded_models_that_run_here():
    tags = [
        {"name": "gemma:9b"},
        {"name": "qwen3:14b"},
        {"name": "nomic-embed-text:latest"},
        {"name": "big:120b-cloud"},
        {"name": "renamed", "remote_host": "https://ollama.com"},
    ]
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"models": tags})))
    models = OllamaEngine("http://127.0.0.1:11434", "", client=client).models()
    assert ids(models) == ["gemma:9b", "qwen3:14b"] and models[1].recommended


def test_the_endpoint_puts_the_suggestion_first_and_says_why_a_list_is_missing(deps, monkeypatch):
    class Engine:
        def models(self):
            return [ModelChoice("new", "New"), ModelChoice("good", "Good", 9000, True)]

    def failing(name, settings):
        raise EngineError("The key was refused.")

    with client_for(deps) as client:
        monkeypatch.setattr(catalog, "get_engine", lambda name, settings: Engine())
        body = client.get("/engines/claude_api/models").json()
        assert [x["id"] for x in body["models"]] == ["good", "new"] and body["reason"] is None
        good = {"id": "good", "name": "Good", "context_tokens": 9000, "recommended": True}
        assert body["models"][0] == good
        monkeypatch.setattr(catalog, "get_engine", failing)
        body = client.get("/engines/openai/models").json()
        assert body == {"models": [], "reason": "The key was refused."}


def test_an_unexpected_error_names_its_class_only(monkeypatch):
    def broken(name, settings):
        raise RuntimeError(KEY)

    monkeypatch.setattr(catalog, "get_engine", broken)
    reason = catalog.list_models(Settings(), "ollama").reason
    assert reason == "The models could not be listed (RuntimeError)."


def test_no_address_yet():
    assert "address" in catalog.list_models(Settings(), "openai").reason

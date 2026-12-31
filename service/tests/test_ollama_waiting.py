"""How long Ollama is waited for, with a real connection: the time between two words is what counts. And what
happens when its model stops by itself."""
import contextlib
import http.server
import json
import threading
import time

import pytest

from meetingnotes.engines import EngineError
from meetingnotes.engines.ollama import OllamaEngine


class Slow(http.server.BaseHTTPRequestHandler):
    """An Ollama that takes `reading` seconds for the text and `pause` for each word after the first."""

    reading, pause, words = 0.0, 0.0, ()

    def do_GET(self):
        self._send(b'{"models": []}')

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        time.sleep(self.reading)
        self.send_response(200)
        self.end_headers()
        for n, word in enumerate(self.words):
            time.sleep(self.pause if n else 0)
            self._line({"message": {"content": word}, "done": False})
        self._line({"message": {"content": ""}, "done": True, "done_reason": "stop", "eval_count": 9})

    def _line(self, data):
        with contextlib.suppress(OSError):
            self.wfile.write(json.dumps(data).encode() + b"\n")
            self.wfile.flush()

    def _send(self, body):
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def slow_ollama():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Slow)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def engine(timeout_s, **how):
        server.RequestHandlerClass = type("Handler", (Slow,), how)
        return OllamaEngine(f"http://127.0.0.1:{server.server_port}", "m", timeout_s=timeout_s)

    yield engine
    server.shutdown()
    server.server_close()


def test_ollama_is_waited_for_as_long_as_it_writes(slow_ollama):
    engine = slow_ollama(1.5, pause=0.4, words=("We", " move", " in", " May", ".", " \n"))
    used = []
    engine.on_usage = used.append
    started = time.monotonic()
    assert engine.complete("s", "u") == "We move in May."
    assert time.monotonic() - started > 1.5 and used[0].output_tokens == 9


def test_ollama_that_is_stuck_ends_with_what_to_do(slow_ollama):
    with pytest.raises(EngineError, match="sent nothing for 0 s. Restart Ollama and try again, or choose a"):
        slow_ollama(0.4, pause=2, words=("We", " move")).complete("s", "u")


def test_the_time_for_reading_does_not_count_once_it_writes(slow_ollama):
    with pytest.raises(EngineError, match="sent nothing for 0 s"):
        slow_ollama(0.4, pause=2, words=("We", " move")).complete("s", "x" * 1000)


def test_ollama_gets_more_time_to_read_a_long_text(slow_ollama):
    # 1,000 characters are at most 334 tokens: 167 s at the slowest.
    assert slow_ollama(0.4, reading=1, words=("Notes",)).complete("s", "x" * 1000) == "Notes"


# As Ollama 0.40 says it, before the answer and in the middle of it. What follows the colon differs.
RUNNING = "an error was encountered while running the model: "
BEFORE = [
    "model runner has unexpectedly stopped, this may be due to resource limitations or an internal error",
    RUNNING + "unexpected EOF",
]
DURING = [
    RUNNING + "unexpected EOF",
    RUNNING + "read: An existing connection was forcibly closed by the remote host.",
    RUNNING + "out of memory",
]
STOPS = [(error, False) for error in BEFORE] + [(error, True) for error in DURING]


def stopping(errors, *, during):
    """An Ollama whose model stops by itself, with these errors, before it answers. It notes each request."""
    asked = []

    def do_POST(self):
        error = errors[len(asked)] if len(asked) < len(errors) else None
        asked.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        self.send_response(500 if error and not during else 200)
        self.end_headers()
        if error and during:
            self._line({"message": {"content": "Half an"}, "done": False})
        if error:
            self._line({"error": error})
        else:
            self._line({"message": {"content": "We move."}, "done": True, "eval_count": 9})

    return {"do_POST": do_POST}, asked


@pytest.mark.parametrize(("error", "during"), STOPS)
def test_a_model_that_stops_once_is_asked_again(slow_ollama, error, during):
    how, asked = stopping([error], during=during)
    engine = slow_ollama(5, **how)
    used = []
    engine.on_usage = used.append
    assert engine.complete("s", "u") == "We move."
    assert len(asked) == 2 and asked[0] == asked[1]
    assert [u.output_tokens for u in used] == [9]


@pytest.mark.parametrize(("error", "during"), [*STOPS, ("model failed to load, this may be due to", False)])
def test_a_model_that_stops_again_ends_with_what_to_do(slow_ollama, error, during):
    how, asked = stopping([DURING[0] if during else BEFORE[0], error, error], during=during)
    with pytest.raises(EngineError, match="could not go on, .* Close other programs and try again, or"):
        slow_ollama(5, **how).complete("s", "u")
    assert len(asked) == 2


@pytest.mark.parametrize("error", ["the model file is damaged", "model failed to load: unknown model"])
def test_another_error_is_shown_and_not_tried_again(slow_ollama, error):
    how, asked = stopping([error], during=False)
    with pytest.raises(EngineError, match=f"HTTP 500: {error}"):
        slow_ollama(5, **how).complete("s", "u")
    assert len(asked) == 1

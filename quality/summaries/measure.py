"""Writes a summary of each test meeting with a model on this computer, through the app's own steps.

  uv run python summaries/measure.py --name new                   every meeting that is not kept apart
  uv run python summaries/measure.py --name new no-booking        only this one
  uv run python summaries/measure.py --name redo --seed 2         again, as Redo summary does
  uv run python summaries/measure.py --name paid --claude         with Claude, which costs money
  uv run python summaries/measure.py --name gpt --openai gpt-6-luna    with OpenAI, which costs money

Needs Ollama, running and with the model. Each answer is saved in summaries/out/<name>/ as soon as it is
there, and is not asked for again: use a new name after a change. Nothing is sent to another computer, except
with --claude and --openai: then the test meetings go to that service, with the key in CLAUDE_API_KEY or
OPENAI_API_KEY. All such runs on this computer together stop before --stop-at dollars."""

import argparse
import json
import logging
import os
import tempfile
import time
from pathlib import Path

import httpx
from meetingnotes import pipeline, store
from meetingnotes.config import Settings
from meetingnotes.core.prices import CLAUDE_PRICES, OPENAI_HOST, OPENAI_PRICES, CallUsage, Tokens, cost
from meetingnotes.core.summarize import SummarizeError
from meetingnotes.engines import AnswerCutOff, EngineError, claude_api
from meetingnotes.engines.catalog import RECOMMENDED, RECOMMENDED_OLLAMA
from meetingnotes.engines.ollama import OllamaEngine
from meetingnotes.engines.openai_compat import COMPLETION_TOKEN_HOSTS, OpenAICompatibleEngine
from meetingnotes.ports import SummaryEngine

from meetings import AMI, APART, HERE, INVENTED, LONG, Meeting, add_to_app, all_in

OUT = HERE / "out"
MEASURED = "afterwords-measure"
CLAUDE_KEY = "CLAUDE_API_KEY"
OPENAI_KEY = "OPENAI_API_KEY"
# Both services take a tenth more when the text has to stay in one region.
IN_ONE_REGION = 1.1
# The most an answer from OpenAI may hold, with what the model thinks. The app sets no limit, and then it is
# 128,000: one answer could cost so much that a run would stop early. Claude has the same limit in the app.
OPENAI_ANSWER_TOKENS = 64_000
# How OpenAI says that it did not take a request, so wrote nothing.
REFUSED = (400, 401, 403, 404, 413, 422, 429)
# What the app sets for these models, which can read more.
OPENAI_CONTEXT = 200_000
# What the app suggests at OpenAI, and the cheap one.
OPENAI_MODELS = (*RECOMMENDED[OPENAI_HOST], "gpt-6-luna")


class CostLimit:
    """Before an engine of the app, so that it asks nothing that could bring the cost over a limit.

    Each request is first written down at the most it can cost, and at what it did cost when the answer is
    there. One that failed keeps the most, since nobody knows. The file outlives the program, so that a
    second run goes on from the same sum. For that, the engine may not pay for an answer twice."""

    stop_at: float
    spent_file: Path
    # What the service may take on top of a cost that the engine counted, without saying so.
    surcharge = 1.0
    # The sum before the request that is under way.
    _before: float

    def dearest(self, text_tokens: int) -> float:
        """The most dollars that one request with this much text can cost."""
        raise NotImplementedError

    @property
    def spent(self) -> float:
        return json.loads(self.spent_file.read_text(encoding="utf-8")) if self.spent_file.exists() else 0.0

    def _write_down(self, dollars: float) -> None:
        self.spent_file.parent.mkdir(parents=True, exist_ok=True)
        self.spent_file.write_text(json.dumps(dollars), encoding="utf-8")

    def complete(self, system: str, user: str, **limits) -> str:
        before = self._before = self.spent
        # No text has more tokens than bytes.
        most = before + self.dearest(len((system + user).encode()))
        if most > self.stop_at:
            # Not an EngineError: the app goes on without a title or judged decisions after one of those.
            raise SystemExit(f"Stopped at {before:.2f} dollars: one more answer could cost too much.")
        self._write_down(most)
        tell = self.on_usage

        def settle(used: CallUsage) -> None:
            if used.cost_usd is not None:
                self._write_down(before + used.cost_usd * self.surcharge)
            if tell is not None:
                tell(used)

        self.on_usage = settle
        try:
            return super().complete(system, user, **limits)
        finally:
            self.on_usage = tell


class ClaudeWithALimit(CostLimit, claude_api.ClaudeApiEngine):
    """The app's own Claude engine with a limit on the cost. Unlike in the app, a request is not sent again
    after a fault, nor to another model after a refusal: that could cost more than was written down."""

    def __init__(self, api_key: str, stop_at: float, spent_file: Path, *, http_client=None) -> None:
        super().__init__(
            claude_api.DEFAULT_MODEL, api_key, max_retries=0, fallback=False, http_client=http_client
        )
        self.stop_at = stop_at
        self.spent_file = spent_file

    def dearest(self, text_tokens: int) -> float:
        most = Tokens(self.model, text_tokens, claude_api.MAX_TOKENS)
        return cost(CLAUDE_PRICES, [most]) * IN_ONE_REGION


class OpenAIWithALimit(CostLimit, OpenAICompatibleEngine):
    """The app's own engine for OpenAI with a limit on the cost. Unlike in the app, the answer has a longest
    length and the price is always the standard one. A request that OpenAI refuses costs nothing, so it may be
    sent once more when there were too many in a minute."""

    surcharge = IN_ONE_REGION

    def __init__(self, model: str, api_key: str, stop_at: float, spent_file: Path, *, client=None) -> None:
        super().__init__(
            f"https://{OPENAI_HOST}/v1", model, api_key,
            display_name="OpenAI", context_tokens=OPENAI_CONTEXT, client=client,
        )  # fmt: skip
        self.stop_at = stop_at
        self.spent_file = spent_file
        # Known here, so that the engine need not learn it from a first request that is refused.
        COMPLETION_TOKEN_HOSTS.add(OPENAI_HOST)

    def dearest(self, text_tokens: int) -> float:
        # Text that the service keeps for a next request costs more than text it only reads.
        most = Tokens(self.model, 0, OPENAI_ANSWER_TOKENS, cache_write=text_tokens)
        return cost(OPENAI_PRICES, [most]) * self.surcharge

    def _ask(self, body: dict, max_output_tokens: int | None, *, waits: bool = True) -> httpx.Response:
        # A project can be set to a faster service, which costs more.
        body = body | {"service_tier": "default"}
        limit = min(max_output_tokens or OPENAI_ANSWER_TOKENS, OPENAI_ANSWER_TOKENS)
        return super()._ask(body, limit, waits=waits)

    def _check_status(self, response: httpx.Response) -> None:
        if response.status_code in REFUSED:
            self._write_down(self._before)
        super()._check_status(response)


def prepare_model(client: httpx.Client, model: str, seed: int) -> str:
    """Makes the model known under a name of its own, with a fixed seed, so that a run can be repeated. The
    rest stays as the model comes, as in the app: at temperature 0, qwen3:14b wrote far too much in long
    meetings. Gives the fingerprint of the model."""
    # Ollama passes these on to a service on the internet, and the name of our own would hide it.
    if model.lower().endswith((":cloud", "-cloud")):
        raise SystemExit(f"{model} does not run on this computer.")
    models = client.get("/api/tags").raise_for_status().json()["models"]
    digest = next((m["digest"] for m in models if m["name"] == model), None)
    if digest is None:
        raise SystemExit(f"Ollama does not have {model}. Run: ollama pull {model}")
    client.post(
        "/api/create", json={"model": MEASURED, "from": model, "parameters": {"seed": seed}, "stream": False}
    ).raise_for_status()
    return digest


def summarize(meeting: Meeting, engine: SummaryEngine, settings: Settings) -> tuple[str, dict]:
    """The summary as the app would store it, and what it took."""
    with tempfile.TemporaryDirectory() as scratch:
        conn, meeting_id = add_to_app(meeting, Path(scratch) / "meetingnotes.db")
        try:
            context = pipeline.PipelineContext(
                conn=conn, settings=settings, transcriber=None, engine_for=lambda name: engine
            )
            began = time.monotonic()
            pipeline.summarize(context, meeting_id, lambda share: None)
            seconds = round(time.monotonic() - began)
            used = conn.execute(
                "SELECT COUNT(*), SUM(input_tokens), SUM(output_tokens), TOTAL(cost_usd) FROM engine_usage"
            ).fetchone()
            body = store.latest_summary(conn, meeting_id).body_markdown
        finally:
            conn.close()
    spent = {"seconds": seconds, "answers": used[0], "tokens_in": used[1], "tokens_out": used[2]}
    return body, spent if engine.is_local else spent | {"dollars": used[3]}


def is_the_models_fault(exc: Exception) -> bool:
    """Whether there is no summary because of what the model wrote: far too much, nothing, or a refusal."""
    said_no = "empty answer" in str(exc) or "declined to answer" in str(exc)
    return isinstance(exc, SummarizeError | AnswerCutOff) or said_no


def is_there(out: Path, name: str, how: dict) -> bool:
    """Whether the answer was written before, in the same way."""
    if not (out / f"{name}.md").is_file():
        return False
    before = json.loads((out / f"{name}.json").read_text(encoding="utf-8"))
    if any(before.get(key) != value for key, value in how.items()):
        raise SystemExit(f"{out} has answers from another model or seed. Choose another --name.")
    return True


def with_ollama(model: str, seed: int) -> tuple[Settings, OllamaEngine, dict]:
    # A processor alone can take longer than the app would wait for a graphics card.
    settings = Settings(ollama_model=MEASURED, ollama_timeout_s=3 * 3600)
    engine = OllamaEngine(
        settings.ollama_url, MEASURED, num_ctx=settings.ollama_num_ctx, timeout_s=settings.ollama_timeout_s
    )
    with httpx.Client(base_url=engine.base_url, timeout=600, trust_env=False) as client:
        digest = prepare_model(client, model, seed)
        version = client.get("/api/version").raise_for_status().json()["version"]
    how = {
        "model": model, "digest": digest, "ollama": version, "seed": seed,
        "context": settings.ollama_num_ctx,
    }  # fmt: skip
    return settings, engine, how


def key_in(name: str) -> str:
    key = os.environ.get(name, "").strip()
    if not key:
        raise SystemExit(f"There is no key in {name}.")
    return key


def with_claude(stop_at: float) -> tuple[ClaudeWithALimit, dict]:
    engine = ClaudeWithALimit(key_in(CLAUDE_KEY), stop_at, OUT / "dollars.json")
    return engine, {"model": engine.model, "effort": claude_api.EFFORT}


def with_openai(model: str, stop_at: float) -> tuple[OpenAIWithALimit, dict]:
    engine = OpenAIWithALimit(model, key_in(OPENAI_KEY), stop_at, OUT / "dollars.json")
    return engine, {"model": engine.model, "longest_answer": OPENAI_ANSWER_TOKENS}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("meetings", nargs="*", help="names; without any, all that are not kept apart")
    parser.add_argument("--name", required=True, help="what to call this run")
    parser.add_argument("--apart", action="store_true", help="the meetings kept apart, before a release")
    parser.add_argument("--model", default=RECOMMENDED_OLLAMA, help="a model in Ollama")
    parser.add_argument("--seed", type=int, default=1)
    paid = parser.add_mutually_exclusive_group()
    paid.add_argument(
        "--claude", action="store_true", help=f"with Claude and the key in {CLAUDE_KEY}: costs money"
    )
    paid.add_argument(
        "--openai", metavar="MODEL", choices=OPENAI_MODELS,
        help=f"with {' or '.join(OPENAI_MODELS)} and the key in {OPENAI_KEY}: costs money",
    )  # fmt: skip
    parser.add_argument("--stop-at", type=float, default=2.0, help="the most dollars, all runs together")
    args = parser.parse_args()

    found = {m.name: m for folder in (INVENTED, LONG, AMI, APART) for m in all_in(folder)}
    names = args.meetings or [
        m.name for f in ((APART,) if args.apart else (INVENTED, LONG, AMI)) for m in all_in(f)
    ]
    if unknown := [name for name in names if name not in found]:
        parser.error(f"no such meeting: {', '.join(unknown)}")

    if args.claude or args.openai:
        # The folder for AMI is not in git, so something else could lie there.
        public = json.loads((HERE / "ami.json").read_text(encoding="utf-8"))
        if others := [name for name in names if (AMI / f"{name}.json").exists() and name not in public]:
            parser.error(f"not a public meeting, so not sent: {', '.join(others)}")
        settings = Settings()
        engine, how = with_openai(args.openai, args.stop_at) if args.openai else with_claude(args.stop_at)
    else:
        settings, engine, how = with_ollama(args.model, args.seed)

    logging.basicConfig(level=logging.WARNING)
    out = OUT / args.name
    out.mkdir(parents=True, exist_ok=True)
    stopped = []
    for name in names:
        if is_there(out, name, how):
            print(f"{name}: kept the answer that is there", flush=True)
            continue
        try:
            body, spent = summarize(found[name], engine, settings)
            facts = how | {"spent": spent}
        except (EngineError, SummarizeError) as exc:
            if not is_the_models_fault(exc):
                # Ollama or the service itself stopped. That says nothing about the summary: keep nothing.
                (out / f"{name}.json").unlink(missing_ok=True)
                stopped.append(f"{name}: {exc}")
                print(stopped[-1], flush=True)
                continue
            # The app would have no summary either, so it counts as one that misses everything.
            body, facts = "", how | {"error": str(exc)}
        (out / f"{name}.json").write_text(json.dumps(facts, indent=1) + "\n", encoding="utf-8")
        if body:
            (out / f"{name}.md").write_text(body + "\n", encoding="utf-8")
        print(f"{name}: {facts.get('spent', facts.get('error'))}", flush=True)
    if args.claude or args.openai:
        print(f"All paid runs on this computer: {engine.spent:.2f} dollars", flush=True)
    if stopped:
        raise SystemExit("Not measured:\n" + "\n".join(stopped))


if __name__ == "__main__":
    main()

"""Throwaway: try232.py where|inline <name> <model in Ollama> <part 0 or 1>"""
import json, re, sys, tempfile, time
from pathlib import Path
from meetings import INVENTED, LONG, all_in, add_to_app
import where as W
from measure import OUT, with_ollama, summarize
from meetingnotes import pipeline, store
from meetingnotes.core import summarize as S, merge
what, name, model, part = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4])
found = {m.name: m for f in (INVENTED, LONG) for m in all_in(f)}
settings, engine, how = with_ollama(model, 1)
def save(run, meeting, text, ending="md"):
    (OUT / run).mkdir(parents=True, exist_ok=True); (OUT / run / f"{meeting}.{ending}").write_text(text, encoding="utf-8")
if what == "where":
    run = ("2026-12-25-gpt-6-luna", "2026-12-25-claude-sonnet-5-6")[part]
    for meeting, body in W.answers_in(W.folder(f"answers/{run}")).items():
        if meeting not in found: continue
        m = found[meeting]; asked = W.notes_of(m, body); kept = how | {"summaries": run}
        for kind, notes in ((W.AS_WRITTEN, asked), (W.MADE_WRONG, W.made_wrong(m, asked))):
            t = time.time(); raw = []
            real = engine.complete
            def complete(system, user, **k):
                reply = real(system, user, **k); raw.append(reply); return reply
            engine.complete = complete
            kept[kind] = W.ask(engine, m, notes); engine.complete = real
            print(f"######## {meeting} {kind} {time.time()-t:.0f} s, {len(raw)} requests\n" + "\n----\n".join(raw), flush=True)
        save(f"{name}-{run}", meeting, json.dumps(kept, indent=1), "json")
else:
    # Written as today, and with the numbers of the lines asked for in the summary itself.
    if name == "gemma": engine.name = "local"
    pipeline._where_said = lambda *a, **k: None
    plain = merge.format_transcript
    def numbered(segments):
        rows = plain(segments).splitlines(); return "\n".join(f"{i} {r}" for i, r in enumerate(rows, 1))
    EXTRA = ("\n\nEach line of the transcript starts with its number. End every line under Decisions and Action items with "
             "the numbers of the one to four transcript lines that show it, in square brackets, like [14, 15]. Write "
             "no line numbers anywhere else.")
    S._OWN_LINE = re.compile(r'^(?:\d+ )?\[[\d:]+\] me: ', re.MULTILINE)
    names = sorted(found)[part::2]
    real = engine.complete
    for meeting in names:
        for run in ("plain", "inline"):
            S.format_transcript = numbered if run == "inline" else plain
            def complete(system, user, **k):
                return real(system + EXTRA if run == "inline" and "Action items" in system else system, user, **k)
            engine.complete = complete
            t = time.time()
            try: body, spent = summarize(found[meeting], engine, settings)
            except Exception as exc: body, spent = f"FAILED {exc}", {}
            print(f"######## {meeting} {run} {time.time()-t:.0f} s {spent}\n{body}", flush=True)
            save(f"{name}-{run}", meeting, body); save(f"{name}-{run}", meeting, json.dumps(how | {"spent": spent}), "json")

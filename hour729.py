"""The summary of an invented hour, every answer printed: hour729.py <language> <model> [this-pc]"""
import json, re, sys, time
from datetime import date
from pathlib import Path
sys.path.insert(0, "e2e/scenes")
import hour
from meetingnotes.core import summarize as S, prompts
from meetingnotes.engines.ollama import OllamaEngine
from meetingnotes.models import Segment
language, model = sys.argv[1:3]; this_pc = "this-pc" in sys.argv
said = hour.meeting(language, 20); talk = json.loads(Path(f"e2e/scenes/hour/{language}.json").read_text(encoding="utf-8"))
segs, at = [], 0
for person, text, _, _ in said:
    long = len(text) * 65; segs.append(Segment(at, at + long, text, "mic" if person == "me" else "system", speaker=person if person == "me" else person.title())); at += long + 1000
if model == "pc":
    import logging, tempfile
    from meetingnotes.engines.local import LocalEngine
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s"); this_pc = True
    engine = LocalEngine(Path(tempfile.mkdtemp(prefix="hour729-")))
else:
    engine = OllamaEngine("http://127.0.0.1:11434", model)
places = [p["place"] for p in talk["places"]]
def there(text): return [p for p in places if p.lower() in text.lower()]
def thirds(names): return [sum(p in names for p in places[a:b]) for a, b in ((0, 6), (6, 13), (13, 20))]
ask, n, began = engine.complete, 0, time.time()
def complete(system, user, **k):
    global n; n += 1; t = time.time()
    answer = ask(system, user, **k)
    a, b = there(user), there(answer)
    print(f"\n######## answer {n}: {time.time()-t:.0f} s, {len(user)} characters read, {len(answer)} written ({len(answer.split())} words); shops read {len(a)}, kept {len([p for p in a if p in b])}, lost {[p for p in a if p not in b]}\n{re.findall('Write at most.*', system)}\n{answer}", flush=True)
    return answer
engine.complete = complete
variant = sys.argv[3]
if "B" in variant:
    S.LENGTH = """
Write at most {count} {unit} in all. Before you write, look which topics there are from the first line to the last, and share \
the {unit} among them: a few for each, and as many for the last one as for the first."""
if "C" in variant:
    S.LENGTH += """ For each topic write what was decided and who took a task first. Leave out talk that led to neither when \
the {unit} are short."""
if "S" in variant: S.PART_OF_ROOM = 0.5
text = S.format_transcript(segs); about = S.describe_meeting(None, date(2027, 2, 1), at)
prompt = prompts.for_this_pc(prompts.DEFAULT_SUMMARY_TEMPLATE, language, speaks=True)
room = engine.max_input_chars - S.text_size(prompt, S.build_user_message("", "", about) + S._final_closing(prompt, about, language, speaks=True))
body = S._summarize_parts(engine, text, about, language, room, of_notes=False)
def stems(t): return {w.lower()[:6] for w in re.findall(r"\w{6,}", t)}
common = {}
for p in talk["places"]:
    for w in stems(p["task"]): common[w] = common.get(w, 0) + 1
def kept(p):
    keys = {w for w in stems(p["task"]) if common[w] == 1}
    return any(k in l.lower() and p["who"] in l.lower() for k in keys for l in body.splitlines())
tasks = [p["place"] for p in talk["places"] if kept(p)]
print(f"\nEND {variant} {language}: {(time.time()-began)/60:.0f} min, {n} parts, {len(body)} characters, room {room}; shops {len(there(body))} {thirds(there(body))}, missing {[p for p in places if p not in there(body)]}; tasks with the owner {len(tasks)} {thirds(tasks)}")

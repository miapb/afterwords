"""The summary of an invented hour, every answer printed: hour729.py <language> <model> [this-pc]"""
import json, re, sys, time
from datetime import date
from pathlib import Path
sys.path.insert(0, "e2e/scenes")
import hour
from meetingnotes.core import summarize as S, prompts
from meetingnotes.engines.ollama import OllamaEngine
from meetingnotes.models import Segment
language, model = sys.argv[1:3]; SHOPS = int(sys.argv[3]); this_pc = "this-pc" in sys.argv
said = hour.meeting(language, SHOPS); talk = json.loads(Path(f"e2e/scenes/hour/{language}.json").read_text(encoding="utf-8"))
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
raw = OllamaEngine._parse
def parse(data):
    content = data["message"]["content"]
    print("RAW", len(content), "characters, end tag of thoughts:", "</think>" in content, "| begins:", content[:150].replace("\n", " "), flush=True)
    return raw(data)
engine._parse = parse
engine.complete = complete
prompt = prompts.DEFAULT_SUMMARY_TEMPLATE
if this_pc: prompt = prompts.for_this_pc(prompt, language, speaks=True)
about = S.describe_meeting(None, date(2027, 2, 1), at)
text = S.format_transcript(segs); print("transcript", len(text), "characters,", at // 60000, "minutes", engine.name, flush=True)
body = S.summarize(engine, prompt, segs, "", about, language)
print(f"\nEND {n} answers in {(time.time()-began)/60:.0f} minutes; shops {len(there(body))} of 20, by thirds {thirds(there(body))} of [6, 7, 7]; missing {[p for p in places if p not in there(body)]}")
sys.stdout.reconfigure(encoding="utf-8")
part = re.split(r"(?m)^## +(?:Action items|Handlingspunkter|Gjøremål).*$", body); part = re.split(r"(?m)^## ", part[1])[0] if len(part) > 1 else body
rows = [l for l in part.splitlines() if l.strip() and l.strip()[0] in "|-*"]
def stems(text): return {w.lower()[:6] for w in re.findall(r"\w{6,}", text)}
common = {}
for p in talk["places"]:
    for s in stems(p["task"]): common[s] = common.get(s, 0) + 1
found = owned = 0
for p in talk["places"]:
    keys = {s for s in stems(p["task"]) if common[s] == 1} | {p["place"].lower()}
    hits = [r for r in rows if any(k in r.lower() for k in keys)]
    own = [r for r in hits if p["who"].lower() in r.lower()]
    found += bool(hits); owned += bool(own); print("task", p["place"], p["who"], "FOUND" if hits else "missing", "owner right" if own else "")
print(f"TASKS {found} of 20, with the right owner {owned}; rows in the table {len(rows)}")
dec = re.split(r"(?m)^## ", (re.split(r"(?m)^## +(?:Decisions|Beslutninger).*$", body) + [""])[1])[0].splitlines(); print("DECISIONS", len([l for l in dec if l.strip()[:1] in ("-", "*")]))
print("DECISIONS shops named under the decisions", len(there("\n".join(dec))))
if model == "pc": engine.close()

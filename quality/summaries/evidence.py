"""A second request in the same talk: where was each item said? Args: base url, model, run folder, meetings..."""
import json, sys, time, tempfile
import httpx
from meetings import *
import count as C
from meetingnotes import pipeline
from meetingnotes.config import Settings
SPOIL='--spoil' in sys.argv
class Grab:
    name='grab'; is_local=True; max_input_chars=16000; on_usage=None; model='x'
    def input_limit(self,m=None): return self.max_input_chars
    def __init__(s): s.asked=[]
    def complete(s,system,user,**k): s.asked.append((system,user)); return '# Summary\nx'
def asked(m):
    g=Grab()
    with tempfile.TemporaryDirectory() as t:
        conn,mid=add_to_app(m,Path(t)/'a.db')
        pipeline.summarize(pipeline.PipelineContext(conn=conn,settings=Settings(),transcriber=None,engine_for=lambda n:g),mid,lambda s:None)
        conn.close()
    return g.asked[-1]
ASK='''Now check your notes against the transcript, strictly. These are the items:
{items}

For each number write one line with four parts, separated by " | ":
1. the number
2. the times of the one to three transcript lines where this was agreed or taken on, such as 02:15, 02:40, or "nowhere" when nobody agreed to it or took it on
3. for a task: who says that they will do it or is asked and says yes, by the name in the transcript, or "nobody". For a decision: "-"
4. for a task: the words that give its deadline, copied exactly from the transcript, or "none". For a decision: "-"
Write only these lines.'''
def main():
    base,model,run,*names=[a for a in sys.argv[1:] if a!='--spoil']
    found={m.name:m for f in (INVENTED,LONG) for m in all_in(f)}
    p=Path(run); p=p if p.is_dir() else HERE/run
    out=Path(str(p)+('-spoilt' if SPOIL else '-evidence')); out.mkdir(exist_ok=True)
    for n in names or sorted(f.stem for f in p.glob('*.md')):
        if n not in found or not (p/f'{n}.md').exists() or (out/f'{n}.json').exists(): continue
        m=found[n]; body=(p/f'{n}.md').read_text().strip()
        dec,tasks=C.what_the_app_shows(m,body)
        items=[f'Decision: {d.text}' for d in dec]+[f'Task: {t.text} - {t.owner or "no owner"} - {t.due or "no deadline"}' for t in tasks]
        if not items: continue
        truth=['as written']*len(items)
        if SPOIL:
            who=sorted({w for w,_ in m.lines}); k=0
            for i,t in enumerate(tasks,len(dec)):
                if not any(e.fits(t.text) for e in m.tasks): continue
                owner,due=t.owner or 'no owner',t.due or 'no deadline'
                if k%3==0:
                    owner=next(w for w in who[k%len(who):]+who if w.casefold() not in C.people(t.owner or '')); truth[i]='wrong owner'
                elif k%3==1:
                    due=str((date.fromisoformat(t.due[:10]) if t.due else m.day)+timedelta(9)); truth[i]='wrong deadline'
                items[i]=f'Task: {t.text} - {owner} - {due}'; k+=1
            for e in m.traps: items.append(f'Decision: {e.what}'); truth.append('trap')
        system,user=asked(m)
        msgs=[{'role':'system','content':system},{'role':'user','content':user},{'role':'assistant','content':body},
              {'role':'user','content':ASK.format(items='\n'.join(f'{i}. {t}' for i,t in enumerate(items,1)))}]
        t0=time.time()
        r=httpx.post(base+'/chat/completions',json={'model':model,'messages':msgs,'temperature':0.2,'max_tokens':1200,'seed':1,'reasoning_effort':'none'},timeout=7200,trust_env=False).json()
        ans=r['choices'][0]['message']['content']
        (out/f'{n}.json').write_text(json.dumps({'truth':truth,'seconds':round(time.time()-t0),'usage':r['usage'],'items':items,'answer':ans,'transcript':user},ensure_ascii=False,indent=1))
        print(n,round(time.time()-t0),r['usage'].get('completion_tokens'),flush=True)
if __name__=='__main__': main()

"""measure.py with llama-server on this machine. args: name seed meetings..."""
import os,sys,json,time

from meetings import *
from measure import summarize
from meetingnotes.config import Settings
from meetingnotes.engines.openai_compat import OpenAICompatibleEngine
name,seed,*names=sys.argv[1:]
found={m.name:m for f in (INVENTED,LONG,AMI) for m in all_in(f)}
class E(OpenAICompatibleEngine):
    name = 'local' if os.environ.get('TWEAK') else 'openai'  # the app's own instructions for this engine
    def _ask(self,body,m,*,waits=True):
        return super()._ask(body|{'seed':int(seed)},m,waits=waits)
eng=E('http://127.0.0.1:8099/v1',name,None,context_tokens=8192,timeout_s=7200)
out=HERE/'out'/name; out.mkdir(parents=True,exist_ok=True)
for n in names:
    if (out/f'{n}.md').exists(): continue
    try: body,spent=summarize(found[n],eng,Settings())
    except Exception as e: print(n,'FAILED',type(e).__name__,str(e)[:200],flush=True); continue
    (out/f'{n}.md').write_text(body+'\n'); (out/f'{n}.json').write_text(json.dumps({'model':name,'seed':int(seed),'spent':spent},indent=1))
    print(n,spent,flush=True)

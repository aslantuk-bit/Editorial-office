"""Small synthetic live probe. Invoke only inside the existing flash-server run lease."""
import json,time
from pathlib import Path
from urllib.request import Request,urlopen
base='http://127.0.0.1:8002/v1'
start=time.monotonic()
models=json.load(urlopen(base+'/models',timeout=10))
ids=[m['id'] for m in models.get('data',[])]
expected='mtplx-flash-next-uncensored-optimized-speed'
if expected not in ids:raise SystemExit('Expected configured model ID not served')
payload={'model':expected,'messages':[{'role':'user','content':'Ответь только JSON с тремя полями ru, kk, en: короткое приветствие на русском, казахском и английском. Без пояснений.'}],'max_tokens':4096,'temperature':0.2,'stream':False}
with urlopen(Request(base+'/chat/completions',data=json.dumps(payload,ensure_ascii=False).encode(),headers={'Content-Type':'application/json'}),timeout=180) as r:result=json.load(r)
choice=result['choices'][0];message=choice['message'];content=message.get('content','')
if content.strip().startswith('```'):content=content.strip().split('\n',1)[1].rsplit('```',1)[0]
try: parsed=json.loads(content)
except ValueError:parsed=None
report={'model':expected,'seconds':round(time.monotonic()-start,2),'finish_reason':choice.get('finish_reason'),'usage':result.get('usage'),'reasoning_characters':len(message.get('reasoning_content') or ''),'valid_json':isinstance(parsed,dict) and all(isinstance(parsed.get(k),str) for k in ('ru','kk','en')),'content_characters':len(content)}
Path('artifacts').mkdir(exist_ok=True);Path('artifacts/local-model-probe.json').write_text(json.dumps(report,ensure_ascii=False,indent=2));print(json.dumps(report,ensure_ascii=False,indent=2))
if not report['valid_json']:raise SystemExit('Live JSON capability not confirmed')


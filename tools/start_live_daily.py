"""Start one real public-source daily run and record its ID; no publication or cloud use."""
import json,time
from pathlib import Path
from urllib.request import Request,urlopen
base='http://127.0.0.1:6420'
for _ in range(60):
    try:
        json.load(urlopen(base+'/api/health',timeout=2));break
    except OSError:time.sleep(.1)
token=Path('data/session.key').read_text().strip()
def api(path,data=None):
    req=Request(base+path,data=json.dumps(data).encode() if data is not None else None,headers={'Content-Type':'application/json','X-Editorial-Session':token})
    return json.load(urlopen(req,timeout=20))
config=api('/api/config')
ids=[config['roles'].get('prepare'),config['roles'].get('review') or config['roles'].get('prepare')]
if any(p['kind']=='cloud' for p in config['providers'] if p['id'] in ids):raise SystemExit('Live test skipped: selected cloud role requires explicit user consent')
job=api('/api/daily',{'allow_external':False,'force':False})
Path('artifacts/live-daily-job.json').write_text(json.dumps(job,ensure_ascii=False,indent=2))
print(json.dumps({k:job.get(k) for k in ('id','day','status','stage','message')},ensure_ascii=False))


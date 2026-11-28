"""Live security smoke test. Only a random, unusable test key is created and removed."""
import json, secrets, urllib.request, urllib.error
import time
from pathlib import Path
from studio.store import Store
from studio.providers import Profiles
base='http://127.0.0.1:6420'
token=''
def request(path,method='GET',data=None,auth=True):
    headers={'Content-Type':'application/json'}
    if auth:headers['X-Editorial-Session']=token
    encoded=json.dumps(data).encode() if data is not None else None
    with urllib.request.urlopen(urllib.request.Request(base+path,data=encoded,method=method,headers=headers),timeout=15) as response:return json.load(response)
for attempt in range(50):
    try:
        request('/api/health',auth=False)
        break
    except (urllib.error.URLError,TimeoutError):
        if attempt==49:raise
        time.sleep(.1)
token=Path('data/session.key').read_text().strip()
try:
    request('/api/materials',auth=False)
    raise AssertionError('Unauthenticated access was accepted')
except urllib.error.HTTPError as e:assert e.code==401
secret='QA-NOT-A-REAL-API-KEY-'+secrets.token_urlsafe(24)
profile=None
try:
    profile=request('/api/providers','POST',{'name':'QA protected cloud key','kind':'cloud','base_url':'https://example.com/v1','model':'qa-not-connected','api_key':secret})
    assert profile['key_present'] and secret not in json.dumps(profile)
    all_profiles=request('/api/providers')
    assert secret not in json.dumps(all_profiles)
    store=Store('data/studio.sqlite')
    # Server wrote the key; this separate process reads it through Keychain.
    assert Profiles(store).key(profile['id'])==secret
    for file in Path('data').glob('*'):
        if file.is_file():assert secret.encode() not in file.read_bytes(), 'Test key found in '+file.name
    request('/api/providers','POST',{**profile,'api_key':''})
    assert Profiles(store).key(profile['id'])==secret
    request('/api/providers/'+profile['id']+'/key','DELETE',{})
    assert Profiles(store).key(profile['id']) is None
    print('PASS unauthorized API rejected; native Keychain persists across processes; blank key preserves; delete removes; no plaintext in app data or API output')
finally:
    if profile:request('/api/providers/'+profile['id'],'DELETE',{})


#!/usr/bin/env python3
"""After moving the app folder: bind the saved model keys to the new database path.

Keys stay in the macOS Keychain; a connection finds its key only when its credential_namespace
matches the hash of the database path. Moving the folder silently breaks that and every cloud
call returns HTTP 401. This rebinds the connections and refreshes the schedule and screening
consents, which are computed from the same binding. Run it with the service stopped or running.
"""
import hashlib, json, sqlite3, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from studio.providers import Profiles
from studio.credentials import Keychain

db = ROOT / 'data' / 'studio.sqlite'
new = hashlib.sha256(str(db.resolve()).encode()).hexdigest()[:24]
con = sqlite3.connect(db, timeout=15)
get = lambda k: json.loads((con.execute('SELECT data FROM settings WHERE key=?', (k,)).fetchone() or ['{}'])[0])
providers = get('providers') or []
old = {p['id']: Profiles.revision(None, p) for p in providers}
for p in providers:
    if p.get('has_key') and not Keychain().get(p['credential_id']):
        sys.exit('Ключ «' + p['name'] + '» не найден в связке ключей: введите его заново в настройках')
    p['credential_namespace'] = new
fresh = {p['id']: Profiles.revision(None, p) for p in providers}
schedule = get('daily_schedule');consent = schedule.get('cloud_consent', {})
for pid, value in list(consent.items()):
    if old.get(pid) == value:consent[pid] = fresh[pid]
screening = get('topic_screening')
if screening.get('provider_id') and screening.get('consent') == old.get(screening['provider_id']):
    screening['consent'] = fresh[screening['provider_id']]
with con:
    for key, value in (('providers', providers), ('daily_schedule', schedule), ('topic_screening', screening)):
        con.execute('INSERT OR REPLACE INTO settings VALUES(?,?)', (key, json.dumps(value, ensure_ascii=False)))
print('Ключи привязаны к', db)

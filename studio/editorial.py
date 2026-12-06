"""Owner editorial settings and aggregate work overview."""
from collections import Counter
from datetime import datetime,timedelta,timezone
from .store import CATEGORIES
DEFAULT_POLICY={'instructions':'','excluded_topics':[]}
def validate_policy(data):
 if not isinstance(data,dict) or set(data)-set(DEFAULT_POLICY):raise ValueError('Недопустимые редакционные настройки')
 value={**DEFAULT_POLICY,**data};instructions=value['instructions'];excluded=value['excluded_topics']
 if not isinstance(instructions,str) or len(instructions)>4000:raise ValueError('Редакционные указания: до 4000 символов')
 if not isinstance(excluded,list) or len(excluded)>30 or any(not isinstance(x,str) or not x.strip() or len(x)>120 for x in excluded):raise ValueError('До 30 исключённых тем, по одной фразе до 120 символов')
 return {'instructions':instructions.strip(),'excluded_topics':list(dict.fromkeys(x.strip() for x in excluded))}
def balance(store,days=30):
 cutoff=datetime.now(timezone.utc)-timedelta(days=days);prepared=Counter();approved=Counter()
 for m in store.list():
  if m.get('archived_at'):continue
  try:when=datetime.fromisoformat(m['created_at'])
  except (ValueError,KeyError):continue
  if when<cutoff:continue
  if m.get('body'):prepared[m['category']]+=1
  if m['status']=='approved':approved[m['category']]+=1
 published=Counter()
 with store.connect() as con:
  exists=con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='publication_deliveries'").fetchone()
  rows=con.execute("SELECT material_id,updated_at FROM publication_deliveries WHERE status='published'").fetchall() if exists else []
 seen=set()
 for mid,stamp in rows:
  try:when=datetime.fromisoformat(stamp)
  except (ValueError,TypeError):continue
  if when<cutoff or mid in seen:continue
  seen.add(mid)
  try:
   material=store.get(mid)
   published[material['category']]+=1
  except KeyError:pass
 # Посты утренней подборки уходят на площадки напрямую: отметка в pick.published_at.
 for m in store.list():
  stamp=(m.get('pick') or {}).get('published_at')
  if not stamp or m['id'] in seen or m.get('archived_at'):continue
  try:when=datetime.fromisoformat(stamp)
  except (ValueError,TypeError):continue
  if when<cutoff:continue
  seen.add(m['id']);published[m['category']]+=1
 return {'days':days,'prepared':{k:prepared[k] for k in CATEGORIES},'approved':{k:approved[k] for k in CATEGORIES},'published':{k:published[k] for k in CATEGORIES}}
def dashboard(store):
 materials=[m for m in store.list() if not m.get('archived_at')];counts=Counter(m['status'] for m in materials)
 return {'total':len(materials),'counts':dict(counts),'balance':balance(store),'recent':[{'id':m['id'],'title':m['title'],'status':m['status'],'category':m['category'],'updated_at':m['updated_at']} for m in materials[:8]]}

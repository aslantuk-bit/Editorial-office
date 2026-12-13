"""Persistent source catalogue with lossless legacy migration and observed health."""
import hashlib,json,re,threading
from urllib.parse import urlsplit,urlunsplit
from .sources import public_url_shape
from .store import now
from .source_catalog import CATALOG,RETIRED

_LOCK=threading.RLock()
ALIASES={'uchet':('https://uchet.kz/news/','Uchet.kz'),'учет':('https://uchet.kz/news/','Uchet.kz'),'параграф':('https://prg.kz/','Параграф'),'tengri':('https://tengrinews.kz/rss/','Tengrinews'),'казинформ':('https://www.inform.kz/ru','Казинформ'),'24.kg':('https://24.kg/','24.kg')}

def normalize_source_inputs(value):
 if isinstance(value,str):value=value.splitlines()
 if not isinstance(value,list) or len(value)>2000:raise ValueError('Укажите список до 2000 источников')
 rows=[]
 for raw in value:
  if not isinstance(raw,(str,dict)):raise ValueError('Источник должен быть адресом или описанием')
  d=dict(raw) if isinstance(raw,dict) else {};original=d.get('url','') if d else raw
  if not isinstance(original,str) or len(original)>4000:raise ValueError('Слишком длинный адрес источника')
  text=original.strip()
  if not text:continue
  markdown=re.search(r'\[[^\]]*\]\((https?://[^\s)]+)\)',text)
  match=markdown or re.search(r'https?://[^\s<>\[\]]+',text)
  url=(match.group(1) if markdown else match.group(0)).rstrip(').,;\\') if match else text
  note='';name=str(d.get('name') or (text[text.find(' (')+2:].rstrip(')') if ' (' in text else url))[:250]
  try:host=(urlsplit(url).hostname or '').lower()
  except ValueError:host=''
  if host in ('google.com','www.google.com'):
   alias=next((v for k,v in ALIASES.items() if k in text.casefold()),None)
   if alias:url,name=alias;note='Вместо Google восстановлен адрес из подписи исходной строки'
  if host=='zan.kz':url='https://adilet.zan.kz/rus';d['kind']='reference';note='Уточнён адрес справочной базы Әділет'
  valid=public_url_shape(url) and not any(ord(c)<33 or c in '\\' for c in url) and (urlsplit(url).hostname or '') not in ('google.com','www.google.com')
  kind=d.get('kind','auto');stream=d.get('stream','life')
  if kind not in ('auto','feed','html','reference','api') or stream not in ('life','technology','workflow','institutions'):raise ValueError('Неизвестный тип или направление источника')
  if valid:
   p=urlsplit(url);url=urlunsplit((p.scheme.lower(),p.netloc.lower(),p.path or '/',p.query,''))
  rows.append(dict(id=hashlib.sha256(url.encode()).hexdigest()[:24],url=url,name=name,kind=kind,stream=stream,jurisdiction=str(d.get('jurisdiction','World'))[:30],language=str(d.get('language',''))[:12],enabled=bool(d.get('enabled',True)) and valid,raw_input=original,note=note,status='pending' if valid else 'invalid',error=None if valid else 'Нужен адрес конкретного публичного источника HTTP(S); строка сохранена для исправления',last_checked_at=None,last_success_at=None,count=0))
 return rows

class SourceRegistry:
 def __init__(self,store):
  self.store=store
  with _LOCK,self.store.connect() as con:
   con.execute('CREATE TABLE IF NOT EXISTS source_registry(id TEXT PRIMARY KEY,url TEXT UNIQUE NOT NULL,data TEXT NOT NULL)')
   if not con.execute("SELECT 1 FROM settings WHERE key='source_registry_migrated'").fetchone():
    legacy=store.setting('feeds',[])
    for row in normalize_source_inputs(legacy):con.execute('INSERT OR IGNORE INTO source_registry VALUES(?,?,?)',(row['id'],row['url'],json.dumps(row,ensure_ascii=False)))
    for key,value in (('feeds_before_registry',legacy),('source_registry_migrated',True)):
     con.execute('INSERT OR REPLACE INTO settings VALUES(?,?)',(key,json.dumps(value,ensure_ascii=False)))
 def list(self):
  with self.store.connect() as con:return [json.loads(row[0]) for row in con.execute('SELECT data FROM source_registry ORDER BY rowid')]
 def import_inputs(self,value,replace=False):
  rows=normalize_source_inputs(value)
  with _LOCK,self.store.connect() as con:
   con.execute('BEGIN IMMEDIATE')
   if replace:
    # Replacing the legacy textarea disables removed entries; it never erases health/history.
    ids={r['id'] for r in rows}
    for (encoded,) in con.execute('SELECT data FROM source_registry').fetchall():
     old=json.loads(encoded)
     if old['id'] not in ids:old['enabled']=False;con.execute('UPDATE source_registry SET data=? WHERE id=?',(json.dumps(old,ensure_ascii=False),old['id']))
   for row in rows:
    con.execute('INSERT OR IGNORE INTO source_registry VALUES(?,?,?)',(row['id'],row['url'],json.dumps(row,ensure_ascii=False)))
    if replace and row['enabled']:
     saved=json.loads(con.execute('SELECT data FROM source_registry WHERE id=?',(row['id'],)).fetchone()[0]);saved['enabled']=True
     con.execute('UPDATE source_registry SET data=? WHERE id=?',(json.dumps(saved,ensure_ascii=False),row['id']))
  return self.list()
 def install_catalog(self):
  self.import_inputs(CATALOG);installed=self.store.setting('source_catalog_version',0)
  retired=[url for version,urls in RETIRED.items() if version>installed for url in urls]
  if retired:
   with _LOCK,self.store.connect() as con:
    con.execute('BEGIN IMMEDIATE')
    for (encoded,) in con.execute('SELECT data FROM source_registry WHERE url IN (%s)'%','.join('?'*len(retired)),retired).fetchall():
     row=json.loads(encoded);row.update(enabled=False,note='Заменён адресом из нового каталога')
     con.execute('UPDATE source_registry SET data=? WHERE id=?',(json.dumps(row,ensure_ascii=False),row['id']))
  self.store.set_setting('source_catalog_version',max([installed,1,*RETIRED]));return self.list()
 def update(self,id,changes):
  if not isinstance(changes,dict) or set(changes)-{'enabled','name','kind','stream'}:raise ValueError('Недопустимые поля источника')
  if 'enabled' in changes and type(changes['enabled']) is not bool:raise ValueError('Неверное состояние источника')
  with _LOCK,self.store.connect() as con:
   con.execute('BEGIN IMMEDIATE');found=con.execute('SELECT data FROM source_registry WHERE id=?',(id,)).fetchone()
   if not found:raise KeyError(id)
   row={**json.loads(found[0]),**changes};normalize_source_inputs([row])
   if row['enabled'] and row['status']=='invalid':raise ValueError('Сначала добавьте правильный публичный адрес')
   con.execute('UPDATE source_registry SET data=? WHERE id=?',(json.dumps(row,ensure_ascii=False),id))
  return row
 def health(self,id,observation):
  with _LOCK,self.store.connect() as con:
   con.execute('BEGIN IMMEDIATE');found=con.execute('SELECT data FROM source_registry WHERE id=?',(id,)).fetchone()
   if not found:return
   row=json.loads(found[0]);row.update({k:observation[k] for k in ('status','count','error','last_checked_at') if k in observation})
   if row['status']=='read':row['last_success_at']=row['last_checked_at']
   con.execute('UPDATE source_registry SET data=? WHERE id=?',(json.dumps(row,ensure_ascii=False),id))

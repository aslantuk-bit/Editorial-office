"""Bounded direct public discovery: RSS/Atom and real article links from news pages."""
import threading,re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timedelta,timezone
from urllib.parse import urlsplit,urlunsplit
from zoneinfo import ZoneInfo
from .sources import fetch_public,parse_feed,extract_links
from .store import now

def topic_eligible(item):
 path=urlsplit(item.get('url','')).path.lower().rstrip('/')
 # Static website notices and navigation are valid sources for evidence, not new topics.
 return not re.search(r'/(?:privacy(?:[-_]policy)?|personal[-_]data[-_](?:policy|security)|terms(?:[-_]of[-_](?:use|service))?|cookies?(?:[-_]policy)?|subscribe|newsletter|about(?:[-_]us)?|contact(?:[-_]us)?)(?:\.html)?$',path)

def filter_candidates(items,at):
 local=at.astimezone(ZoneInfo('Asia/Almaty'));cutoff=at-timedelta(hours=72 if local.weekday()==0 else 24)
 seen=set();result=[]
 for raw in items:
  item=dict(raw)
  if not topic_eligible(item):continue
  item['title']=str(item.get('title') or item['url'])[:600]
  if item['url'] in seen:continue
  seen.add(item['url']);parsed=None
  if item.get('published_at'):
   try:parsed=datetime.fromisoformat(item['published_at'])
   except ValueError:pass
  if parsed and parsed.tzinfo:
   if parsed<cutoff or parsed>at+timedelta(minutes=10):continue
   item['freshness']='in_window'
  else:item['freshness']='unknown'
  result.append(item)
 return result

def _read(row,at):
 observation=dict(source_id=row['id'],name=row['name'],url=row['url'],kind=row['kind'],stream=row['stream'],jurisdiction=row['jurisdiction'],count=0,error=None,last_checked_at=at.isoformat())
 if row['kind']=='reference':return [],{**observation,'status':'reference','error':'Справочная база: документ читается по конкретной ссылке; не используется как новостная лента'}
 try:
  if row['kind']=='api':
   from .lawmakers import read_listing
   found=read_listing(row['url'],at)
   items=[{**c,'source_id':row['id'],'source_name':row['name'],'stream':row['stream'],'jurisdiction':row['jurisdiction'],'source_language':row.get('language','')} for c in found]
   return items,{**observation,'status':'read' if found else 'empty','count':len(found),'error':None if found else 'Новых записей за последние дни нет'}
  response=fetch_public(row['url']);text=response['text'];kind=row['kind']
  if kind=='feed' or (kind=='auto' and ('xml' in response['content_type'] or text.lstrip().startswith(('<?xml','<rss','<feed')))):
   found=parse_feed(text,response['url'])
  else:
   base=urlsplit(response['url']);found=[]
   for link in extract_links(text,response['url'],limit=500):
    p=urlsplit(link['url']);title=link['title']
    if p.hostname!=base.hostname or len(title)<25 or len(title.split())<4:continue
    if p.path.rstrip('/')==base.path.rstrip('/') or p.path.endswith(('.jpg','.png','.pdf','.zip')):continue
    found.append({'url':urlunsplit((p.scheme,p.netloc,p.path,p.query,'')),'title':title,'published_at':None,'feed':row['url']})
   found=found[:40]
  items=[{**c,'source_id':row['id'],'source_name':row['name'],'stream':row['stream'],'jurisdiction':row['jurisdiction'],'source_language':row.get('language','')} for c in found]
  return items,{**observation,'status':'read' if found else 'empty','count':len(found),'error':None if found else 'Не найдено доступных записей; источник может требовать JavaScript или иметь другой формат'}
 except Exception as e:
  return [],{**observation,'status':'unread','error':str(e) if isinstance(e,ValueError) else 'Источник недоступен ('+type(e).__name__+')'}

def _scan(rows,at):
 items=[];coverage=[]
 with ThreadPoolExecutor(max_workers=4,thread_name_prefix='public-source') as workers:
  for found,observation in workers.map(lambda row:_read(row,at),rows):items.extend(found);coverage.append(observation)
 return {'candidates':filter_candidates(items,at),'coverage':coverage,'checked_at':at.isoformat(),'scope':'Прямое чтение подключённых публичных RSS/Atom и новостных страниц. Это ограниченный каталог, не весь интернет.'}

def discover(feed_urls,at=None):
 from .source_registry import normalize_source_inputs
 return _scan(normalize_source_inputs(feed_urls),at or datetime.now(timezone.utc))

_LOCKS={};_GUARD=threading.Lock()
class RegistryResearch:
 def __init__(self,store,progress=None):
  from .source_registry import SourceRegistry
  self.store=store;self.registry=SourceRegistry(store);self.progress=progress or (lambda *args:None)
  with _GUARD:self.lock=_LOCKS.setdefault(store.path,threading.Lock())
 def run(self,full=False,at=None):
  if not self.lock.acquire(blocking=False):return {'candidates':[],'coverage':[],'checked_at':None,'running':True,'stale':True,'persisted':True,'scope':'Идёт другой обход; для подготовки используется сохранённый банк с исходными датами'}
  try:
   at=at or datetime.now(timezone.utc)
   rows=sorted([r for r in self.registry.list() if r['enabled'] and r['kind']!='reference'],key=lambda r:r['last_checked_at'] or '')
   rows=rows if full else rows[:24]
   self.store.set_setting('research_worker',{'running':True,'started_at':now(),'total':len(rows)})
   result=_scan(rows,at)
   for observation in result['coverage']:self.registry.health(observation['source_id'],observation)
   result['stale']=not bool(result['candidates']);result['persisted']=True;self.store.record_research(result)
   self.store.set_setting('research_worker',{'running':False,'finished_at':now(),'total':len(rows),'read':sum(c['status']=='read' for c in result['coverage'])})
   return result
  except Exception:
   self.store.set_setting('research_worker',{'running':False,'finished_at':now(),'error':'Обход прерван; ранее найденные темы сохранены'})
   raise
  finally:
   self.lock.release()

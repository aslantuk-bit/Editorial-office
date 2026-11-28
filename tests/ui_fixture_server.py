"""Isolated UI fixture: all transport/model behavior is synthetic, never uses working data."""
import json,tempfile,sys
from threading import Lock
from pathlib import Path
from datetime import datetime,timedelta,timezone
from http.server import ThreadingHTTPServer
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from studio.store import Store
from studio.server import Application,make_handler
from studio.distribution import Distribution
class FixtureClient:
 def __init__(self,generation):
  self.generation=generation
 def integrations(self):
  account='fixture-linkedin' if self.generation==1 else f'fixture-linkedin-{self.generation}'
  return [{'id':account,'name':f'Учебный аккаунт {self.generation}','identifier':'linkedin','disabled':False}]
 def create_post(self,integration_id,platform,content,text_format='plain'):
  assert integration_id==self.integrations()[0]['id'] and platform=='linkedin'
  return {'post_id':'fixture-receipt','integration_id':integration_id}

class FixtureConnection:
 def __init__(self):
  self.generation=1
  self.account_id='fixture-linkedin'
  self.metadata={'name':'Учебный аккаунт','platform':'linkedin','target':'urn:li:person:fixture'}
  self.base_url='http://127.0.0.1:1/api/public/v1'
  self.key_present=True
  self.lock=Lock()
 def _snapshot(self):
  return {'accounts':[{'id':self.account_id,'name':'Учебный аккаунт','platform':'linkedin','target':'urn:li:person:fixture',**self.metadata,'verified':self.key_present,'key_present':self.key_present}], 'key_present':self.key_present,'configured':self.key_present,'revision':f'fixture-v{self.generation}'}
 def public(self):
  with self.lock:return self._snapshot()
 def save(self,data):
  with self.lock:
   if 'revision' in data and data['revision']!=self._snapshot()['revision']:raise ValueError('Fixture connection changed')
   if data.get('target')!=self.base_url or data.get('token'):
    self.generation+=1
    self.account_id=f'fixture-linkedin-{self.generation}'
    self.base_url=data.get('target','')
    self.key_present=bool(data.get('token'))
   self.metadata.update({k:data[k] for k in ('name','platform','target','auth_mode','test_url','response_id_path','payload_template') if k in data})
   if isinstance(self.metadata.get('payload_template'),str):self.metadata['payload_template']=json.loads(self.metadata['payload_template'])
   return self._snapshot()
 def cleanup(self):return self.public()
 def test(self,id,revision):return self.public()
 def remove_key(self,id=None,delete=False):
  with self.lock:
   self.generation+=1
   self.key_present=False
   return self._snapshot()
 def client(self,expected_revision=None):
  with self.lock:
   if not self.key_present or expected_revision not in (None,self._snapshot()['revision']):raise ValueError('Fixture connection changed')
   return FixtureClient(self.generation)

class FixtureApplication(Application):
 def dispatch(self,method,path,data):
  if path=='/api/fixture/project-topics' and method=='POST':
   from tests.project_fixtures import CloudFixture
   self.projects.model_factory=lambda cfg,key_loader=None:CloudFixture()
   self.projects.reader=lambda url:{'id':'act' if 'official.' in url else 'article','url':url,'title':'Учебный документ','text':('Официальный документ о передаче прав на программный код. ' if 'official.' in url else '')+'Договор предусматривает передачу исходного кода.','links':[],'read_status':'read','provenance':'direct','authority':'unclassified','fetched_at':'2026-11-24T00:00:00+00:00'}
   self.store.set_setting('candidate_bank',{url:{'title':'Учебная тема '+str(i),'url':url,'stream':'technology'} for i,url in enumerate(['https://news.example.org/story','https://news.example.org/other'])})
   return 200,{'fixture':True}
  if path=='/api/fixture/screened-topics' and method=='POST':
   bank={u:{'title':t,'url':u,'stream':'life','source_name':'Лента'} for u,t in (('https://news.example.org/sale','Скидки на смартфоны до конца ноября'),('https://news.example.org/court','Суд обязал акимат возместить вред'),('https://news.example.org/law','Сенат принял поправки о закупках'))}
   self.store.set_setting('candidate_bank',bank)
   haiku=self.profiles.save({'name':'Claude Haiku 5.5','kind':'cloud','base_url':'https://api.anthropic.com/v1','model':'claude-haiku-5-5','web_search':'anthropic'})
   super().dispatch('POST','/api/config',{'roles':{'prepare':'','review':'','search':'','screen':haiku['id']}})
   fits={'Скидки':'no','Суд':'strong','Сенат':'possible'}
   class Fake:
    served_model='claude-haiku-5-5'
    def complete(self,messages,schema=None):
     topics=json.loads(messages[-1]['content'])['topics']
     return {'topics':[{'id':t['id'],'fit':next(v for k,v in fits.items() if t['title'].startswith(k)),'reason':'учебная причина'} for t in topics]}
   self.screening.screen(Fake(),list(bank.values()))
   return 200,{'screen':haiku['id']}
  if path=='/api/fixture/decision-material' and method=='POST':
   m=self.store.create('Учебный материал для решений','life','Русский текст автора. Это моё мнение. Ещё одно мнение. И третье мнение.')
   m=self.store.revise(m['id'],m['revision'],{'kk_body':'Ескі қазақша мәтін.','en_body':'Old English text.','claims':[{'id':'c1','text':'Это моё мнение','kind':'opinion','central':True,'evidence':[]}]})
   remarks=[{'id':'r1','type':'opinion','language':'ru','phrase':'Ещё одно мнение','problem':'Похоже на оценку автора.','suggestion':[],'replaceable':False,'resolved':None},{'id':'r2','type':'opinion','language':'ru','phrase':'И третье мнение','problem':'Тоже оценка.','suggestion':[],'replaceable':False,'resolved':None}]
   m=self.store.save_result(m['id'],m['revision'],{'kk_body':'Жаңа қазақша мәтін.','en_body':'New English text.'},{'method':'fixture','review_notes':'','remarks':remarks,'findings':[],'status':'blocked'})
   return 200,self.material_view(m)
  if path=='/api/fixture/research-material' and method=='POST':
   first=self.profiles.save({'name':'Облако подготовки','kind':'cloud','base_url':'https://prepare.example.org/v1','model':'prepare-model'})
   second=self.profiles.save({'name':'Облако проверки','kind':'cloud','base_url':'https://review.example.org/v1','model':'review-model'})
   self.store.set_setting('roles',{'prepare':first['id'],'review':second['id']})
   m=self.store.create('Материал для поиска источника','life','Закон принят в 2024 году.')
   claim={'id':'c1','text':'Закон принят в 2024 году','kind':'fact','central':True,'evidence':[],'verdict':'unchecked'}
   m=self.store.revise(m['id'],m['revision'],{'kk_body':'Заң 2024 жылы қабылданды.','en_body':'The law was adopted in 2024.','claims':[claim]})
   m=self.store.save_result(m['id'],m['revision'],{},{'method':'fixture','review_notes':'','remarks':[],'findings':[],'status':'blocked'})
   return 200,{**self.material_view(m),'prepare_profile':first['id'],'review_profile':second['id']}
  if path=='/api/fixture/dispatch' and method=='POST':return 200,self.distribution.process_due(datetime.now(timezone.utc)+timedelta(days=2))
  return super().dispatch(method,path,data)
with tempfile.TemporaryDirectory(prefix='editorial-ui-') as directory:
 app=FixtureApplication(Store(Path(directory)/'studio.sqlite'));app.accounts=FixtureConnection();app.distribution=Distribution(app.store,app.accounts)
 server=ThreadingHTTPServer(('127.0.0.1',0),make_handler(app))
 print(json.dumps({'port':server.server_port,'token':app.auth_token}),flush=True)
 try:server.serve_forever()
 finally:app.projects.shutdown();server.server_close();app.executor.shutdown(wait=False,cancel_futures=True);app.research_executor.shutdown(wait=False,cancel_futures=True)

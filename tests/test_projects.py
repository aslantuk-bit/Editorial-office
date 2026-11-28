import copy,json,tempfile,threading,unittest
from pathlib import Path
from studio.server import Application
from studio.store import Store

from tests.project_fixtures import CloudFixture

class ProjectTests(unittest.TestCase):
 def setUp(self):
  tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.store=Store(Path(tmp.name)/'db');self.app=Application(self.store)
  self.addCleanup(self.app.executor.shutdown);self.addCleanup(self.app.research_executor.shutdown)
  self.assertTrue(hasattr(self.app,'projects'),'Project intake coordinator missing')
  self.projects=self.app.projects;self.addCleanup(self.projects.shutdown)
  self.item={'title':'Права на код','url':'https://news.example.org/story?utm_source=rss','stream':'technology'}
  self.store.set_setting('candidate_bank',{self.item['url']:self.item});self.model=CloudFixture();self.projects.model_factory=lambda cfg,key_loader=None:self.model;self.projects.reader=self.read
 def read(self,url):
  primary='official.' in url
  return {'id':'act' if primary else 'article','title':'Документ' if primary else 'Обзор','url':url,'text':('Официальный документ о передаче прав на программный код. ' if primary else '')+'Договор предусматривает передачу исходного кода.','links':[],'read_status':'read','provenance':'direct','authority':'unclassified','fetched_at':'2026-11-24T00:00:00+00:00'}
 def cloud(self):return self.app.profiles.save({'name':'Облачная учебная','kind':'cloud','base_url':'https://api.example.org/v1','model':'fixture','web_search':'responses'})
 def request(self,cloud=True):
  data={'url':self.item['url'],'instructions':'Показать связь договора и реальной работы ИТ-команды.'}
  if cloud:
   p=self.cloud();data.update(provider_id=p['id'],provider_revision=p['revision'],allow_external=True)
  return data
 def start(self,data=None):
  code,project=self.app.dispatch('POST','/api/projects',data or self.request());self.assertEqual(code,202,project);return project
 def finish(self,p):self.projects.futures[p['job_id']].result(timeout=3);return self.projects.get(p['material_id'])
 def test_brief_becomes_project_with_sources_and_three_language_draft(self):
  p=self.finish(self.start());m=self.store.get(p['material_id'])
  self.assertTrue(all(m[k] for k in ('body','kk_body','en_body')));self.assertEqual(len(m['sources']),2);self.assertTrue(all(s.get('receipt') for s in m['sources']))
  self.assertEqual(p['status'],'prepared');self.assertGreater(p['decisions_left'],0);self.assertIn('Осталось решить',p['message']);self.assertNotIn('audit',p);self.assertIsNone(m['approved_revision'])
  self.assertTrue(any('реальной работы ИТ-команды' in json.dumps(call,ensure_ascii=False) for call in self.model.calls));self.assertEqual(len(self.model.searches),2)
  self.assertTrue(all('Текст договора' in s[0] or 'Практика' in s[0] for s in self.model.searches))
  self.assertEqual([s['found_by'] for s in m['sources'] if 'official.' in s['url']],['search'])
  self.assertEqual(len(self.model.calls),4);self.assertNotIn('audit_date_almaty',json.dumps(self.model.calls,ensure_ascii=False))
  from studio import pipeline
  self.assertEqual(self.model.schemas[2:],[pipeline.PREPARE_SCHEMA,pipeline.REVIEW_SCHEMA])
  self.assertIn(pipeline.PROJECT_TEXT_RULE,self.model.calls[2][-1]['content'])
  _,research=self.app.dispatch('GET','/api/research',{});self.assertEqual(research['candidates'],[])
 def test_search_role_searches_and_chosen_model_writes_and_checks(self):
  writer,searcher=CloudFixture(),CloudFixture();self.projects.model_factory=lambda cfg,key_loader=None:searcher if cfg['model']=='search-fixture' else writer
  finder=self.app.profiles.save({'name':'Поиск','kind':'cloud','base_url':'https://api.example.org/v1','model':'search-fixture','web_search':'responses'})
  self.store.set_setting('roles',{'search':finder['id']})
  data=self.request();code,error=self.app.dispatch('POST','/api/projects',data);self.assertEqual(code,422,error);self.assertEqual(self.store.list(),[])
  p=self.finish(self.start({**data,'search_provider_revision':finder['revision']}))
  self.assertEqual(p['status'],'prepared');self.assertEqual((len(searcher.searches),len(writer.searches)),(2,0))
  prompts=lambda model:[c[-1]['content'] for c in model.calls]
  self.assertTrue(all('поисковых вопросов' in c or 'support_urls' in c for c in prompts(searcher)));self.assertEqual(len(searcher.calls),2)
  self.assertEqual(len(writer.calls),2);self.assertFalse(any('support_urls' in c or 'поисковых вопросов' in c for c in prompts(writer)))
 def test_library_prepare_button_inside_a_project_prepares_it_anew(self):
  p=self.finish(self.start());m=self.store.get(p['material_id']);m=self.store.revise(m['id'],m['revision'],{'body':'Старый текст. Пределы вывода: мнение автора не подтверждено.'})
  prof=self.app.profiles.get(p['provider_id']);rev=self.app.profiles.revision(prof);self.store.set_setting('roles',{'prepare':prof['id'],'review':prof['id']})
  code,job=self.app.dispatch('POST','/api/materials/'+m['id']+'/jobs',{'revision':m['revision'],'task':'prepare','allow_external':True,'cloud_consent':{prof['id']:rev}})
  self.assertEqual(code,202,job);self.assertEqual((job['task'],job['regenerate']),('project',True))
  self.projects.futures[job['id']].result(timeout=3);after=self.store.get(m['id'])
  self.assertNotIn('Пределы вывода',after['body']);self.assertTrue(after['body']);self.assertTrue(self.app.material_view(after)['project'])
  code,_=self.app.dispatch('POST','/api/materials/'+m['id']+'/jobs',{'revision':after['revision'],'task':'prepare','allow_external':True,'cloud_consent':{}});self.assertEqual(code,422)
 def test_archived_project_leaves_the_project_list(self):
  p=self.finish(self.start());m=self.store.get(p['material_id']);m=self.store.archive(m['id'],m['revision'],True)
  self.assertEqual(self.projects.list(),[]);self.store.archive(m['id'],m['revision'],False);self.assertEqual(len(self.projects.list()),1)
 def test_no_cloud_saves_brief_and_sources_without_local_fallback(self):
  p=self.finish(self.start(self.request(False)));m=self.store.get(p['material_id'])
  self.assertEqual(p['status'],'awaiting_model');self.assertTrue(m['sources']);self.assertEqual(m['body'],'');self.assertFalse(self.model.calls);self.assertFalse(self.model.searches)
 def test_duplicate_submission_keeps_first_brief_and_one_job(self):
  data=self.request(False);one=self.finish(self.start(data));two=self.start({**data,'url':'https://news.example.org/story?utm_medium=mail','instructions':'Другая инструкция'})
  self.assertEqual(one['material_id'],two['material_id']);self.assertEqual(one['job_id'],two['job_id']);self.assertEqual(two['instructions'],data['instructions']);self.assertEqual(len(self.store.list()),1)
 def test_stale_cloud_revision_is_refused_before_reservation(self):
  data=self.request();self.app.profiles.save({'id':data['provider_id'],'name':'Обновлённая'})
  code,error=self.app.dispatch('POST','/api/projects',data);self.assertEqual(code,422);self.assertEqual(self.store.list(),[])
 def test_cloud_requires_explicit_consent_and_search_capability(self):
  data=self.request();data['allow_external']=False
  code,_=self.app.dispatch('POST','/api/projects',data);self.assertEqual(code,422)
  p=self.app.profiles.save({'id':data['provider_id'],'web_search':'none'});data.update(allow_external=True,provider_revision=p['revision'])
  code,_=self.app.dispatch('POST','/api/projects',data);self.assertEqual(code,422);self.assertEqual(self.store.list(),[])
 def test_rejection_survives_rescan_and_can_be_undone(self):
  code,_=self.app.dispatch('POST','/api/topic-decisions',{'url':self.item['url'],'action':'reject'});self.assertEqual(code,200)
  self.store.record_research({'candidates':[self.item],'coverage':[],'checked_at':'2026-11-24T00:00:00+00:00'})
  _,result=self.app.dispatch('GET','/api/research',{});self.assertEqual(result['candidates'],[]);self.assertEqual(len(result['rejected_candidates']),1)
  code,_=self.app.dispatch('POST','/api/topic-decisions',{'url':self.item['url'],'action':'restore'});self.assertEqual(code,200)
  _,result=self.app.dispatch('GET','/api/research',{});self.assertEqual(len(result['candidates']),1)
 def test_initial_source_failure_preserves_author_brief(self):
  self.projects.reader=lambda url:(_ for _ in ()).throw(ValueError('Источник недоступен'))
  p=self.finish(self.start(self.request(False)));self.assertEqual(p['status'],'failed');self.assertTrue(p['instructions']);self.assertEqual(self.store.get(p['material_id'])['body'],'')
 def test_invented_support_url_never_fetched_and_project_continues(self):
  original=self.model.complete;fetched=[]
  self.projects.reader=lambda url:(fetched.append(url),self.read(url))[1]
  self.model.complete=lambda messages,schema=None:{'support_urls':['https://invented.example.org/act']} if 'support_urls' in messages[-1]['content'] else original(messages,schema)
  p=self.finish(self.start());self.assertEqual(p['status'],'prepared');self.assertNotIn('https://invented.example.org/act',fetched)
  self.assertIn('https://official.example.org/act',fetched);self.assertEqual(len(self.store.get(p['material_id'])['sources']),2)
 def test_manual_edit_during_reading_is_not_overwritten(self):
  entered,release=threading.Event(),threading.Event()
  def read(url):entered.set();release.wait(2);return self.read(url)
  self.projects.reader=read;p=self.start(self.request(False));self.assertTrue(entered.wait(1));m=self.store.get(p['material_id']);self.store.revise(m['id'],m['revision'],{'body':'Собственный текст автора'});release.set();p=self.finish(p)
  self.assertEqual(p['status'],'failed');self.assertEqual(self.store.get(m['id'])['body'],'Собственный текст автора')
 def test_review_failure_does_not_discard_generated_text(self):
  original=self.model.complete
  self.model.complete=lambda messages,schema=None:(_ for _ in ()).throw(ValueError('Проверка временно недоступна')) if 'verdicts' in messages[-1]['content'] else original(messages)
  p=self.finish(self.start());self.assertEqual(p['status'],'failed');m=self.store.get(p['material_id']);self.assertTrue(m['body']);self.assertTrue(m['sources'])
 def test_retry_after_configuration_uses_saved_brief(self):
  p=self.finish(self.start(self.request(False)));data=self.request();code,p=self.app.dispatch('POST','/api/projects/'+p['material_id']+'/prepare',data);self.assertEqual(code,202,p);p=self.finish(p);self.assertTrue(self.store.get(p['material_id'])['body'])
 def test_selected_project_cannot_be_rejected(self):
  self.finish(self.start(self.request(False)));code,_=self.app.dispatch('POST','/api/topic-decisions',{'url':self.item['url'],'action':'reject'});self.assertEqual(code,409)
 def test_saved_generated_project_cannot_be_blindly_regenerated(self):
  p=self.finish(self.start());code,_=self.app.dispatch('POST','/api/projects/'+p['material_id']+'/prepare',self.request());self.assertEqual(code,409)
 def test_regenerate_writes_anew_and_keeps_history(self):
  p=self.finish(self.start());m=self.store.get(p['material_id']);m=self.store.revise(m['id'],m['revision'],{'body':'Старый текст с оговорками.'})
  data=self.request();data.update(revision=m['revision'],regenerate=True,instructions='Новая мысль автора о коде.')
  code,p=self.app.dispatch('POST','/api/projects/'+m['id']+'/prepare',data);self.assertEqual(code,202,p);p=self.finish(p);after=self.store.get(m['id'])
  self.assertNotEqual(after['body'],'Старый текст с оговорками.');self.assertEqual(p['status'],'prepared');self.assertEqual(p['instructions'],'Новая мысль автора о коде.')
  _,history=self.app.dispatch('GET','/api/materials/'+m['id']+'/history',{})
  self.assertTrue(any('Старый текст с оговорками.' in json.dumps(r,ensure_ascii=False) for r in history))
 def test_rejected_topic_is_excluded_from_daily_bank_fallback(self):
  from studio.daily import DailyDraft
  self.projects.decision(self.item['url'],'reject')
  result=DailyDraft(self.store,None,discoverer=lambda feeds:{'candidates':[self.item],'coverage':[],'persisted':True}).run('2026-11-24','r')
  self.assertEqual(result['outcome'],'no_draft');self.assertEqual(self.store.list(),[])
 def test_project_queue_is_independent_of_local_model_queue(self):
  release=threading.Event();self.app.executor.submit(lambda:release.wait(2))
  try:p=self.finish(self.start(self.request(False)));self.assertEqual(p['status'],'awaiting_model')
  finally:release.set()
 def test_cloud_never_receives_unrelated_library_materials(self):
  self.store.create('PRIVATE-UNRELATED-TITLE','life','PRIVATE-UNRELATED-BODY')
  self.finish(self.start());packet=json.dumps(self.model.calls+self.model.searches,ensure_ascii=False)
  self.assertNotIn('PRIVATE-UNRELATED',packet)
 def test_restart_marks_project_interrupted_and_keeps_brief(self):
  p=self.finish(self.start(self.request(False)));job=self.store.job(p['job_id']);job['status']='running';self.store.job(job['id'],job);self.projects._update(p['material_id'],status='running')
  self.store.interrupt_jobs();p=self.projects.get(p['material_id']);self.assertEqual(p['status'],'failed');self.assertTrue(p['instructions']);self.assertTrue(self.store.get(p['material_id'])['sources'])

 def test_regenerate_failure_keeps_the_old_text(self):
  p=self.finish(self.start());m=self.store.get(p['material_id']);old=m['body'];original=self.model.complete
  self.model.complete=lambda messages,schema=None:(_ for _ in ()).throw(ValueError('Модель недоступна')) if 'Подготовь черновик' in messages[-1]['content'] else original(messages,schema)
  data=self.request();data.update(revision=m['revision'],regenerate=True)
  code,p=self.app.dispatch('POST','/api/projects/'+m['id']+'/prepare',data);self.assertEqual(code,202,p);p=self.finish(p)
  self.assertEqual(p['status'],'failed');self.assertEqual(self.store.get(m['id'])['body'],old)
 def test_regenerate_searches_afresh_and_refuses_approved(self):
  p=self.finish(self.start());m=self.store.get(p['material_id']);searches=len(self.model.searches)
  data=self.request();data.update(revision=m['revision'],regenerate=True)
  code,p=self.app.dispatch('POST','/api/projects/'+m['id']+'/prepare',data);self.assertEqual(code,202,p);p=self.finish(p);m=self.store.get(m['id'])
  self.assertEqual(len(self.model.searches),searches+2);self.assertEqual(len(m['sources']),2);self.assertTrue(any(s.get('found_by')=='search' for s in m['sources']))
  m=self.store.resolve(m['id'],m['revision'],'all_opinions','opinion');m=self.store.resolve(m['id'],m['revision'],'translations','accept')
  m=self.store.review(m['id'],m['revision'],'approve')
  data.update(revision=m['revision']);code,_=self.app.dispatch('POST','/api/projects/'+m['id']+'/prepare',data);self.assertEqual(code,409)
 def test_failed_search_question_is_noted_and_project_continues(self):
  search=self.model.search;calls=[]
  def flaky(brief,*a,**k):
   calls.append(brief)
   if len(calls)==1:raise ValueError('сбой поиска')
   return search(brief,*a,**k)
  self.model.search=flaky;p=self.finish(self.start());m=self.store.get(p['material_id'])
  self.assertEqual(p['status'],'prepared');self.assertIn('Поиск по вопросу не удался',' '.join(p['limitations']));self.assertNotIn('не удался',m['notes']);self.assertEqual(len(m['sources']),2)
 def test_edit_after_preparation_is_not_ready(self):
  p=self.finish(self.start());m=self.store.get(p['material_id']);self.store.revise(m['id'],m['revision'],{'body':'Изменённый автором текст'})
  p=self.projects.get(m['id']);self.assertEqual(p['status'],'prepared')
 def test_old_audit_project_gets_the_new_status(self):
  p=self.finish(self.start());m=self.store.get(p['material_id'])
  report={**m['report'],'findings':m['report']['findings']+[{'code':'strict_pending','message':'Проект ожидает строгой проверки именно этой версии.','severity':'error'},{'code':'audit_dates','message':'Даты не сверены.','severity':'error'}]}
  with self.store.connect() as con:
   con.execute('UPDATE materials SET data=json_set(data,"$.report",json(?)) WHERE id=?',(json.dumps(report,ensure_ascii=False),m['id']))
  self.projects._update(m['id'],status='needs_review',audit={'checks':{}},audit_historical=True)
  p=self.projects.get(m['id']);self.assertEqual(p['status'],'prepared');self.assertNotIn('audit',p)
  from studio import decisions
  self.assertFalse(any(i['id'].startswith('finding:') for i in decisions.open_items(self.store.get(m['id']))))
 def test_check_can_resume_after_review_failure_without_rewriting_draft(self):
  original=self.model.complete
  self.model.complete=lambda messages,schema=None:(_ for _ in ()).throw(ValueError('Проверка недоступна')) if 'verdicts' in messages[-1]['content'] else original(messages,schema)
  p=self.finish(self.start());before=self.store.get(p['material_id']);self.model.complete=original;searches=len(self.model.searches)
  data=self.request();data.update(revision=before['revision'],check_only=True)
  code,p=self.app.dispatch('POST','/api/projects/'+p['material_id']+'/prepare',data);self.assertEqual(code,202,p);p=self.finish(p);after=self.store.get(p['material_id'])
  for field in ('body','kk_body','en_body'):self.assertEqual(before[field],after[field])
  self.assertEqual(p['status'],'prepared');self.assertEqual(len(self.model.searches),searches)
 def test_project_cannot_be_approved_before_decisions(self):
  p=self.finish(self.start());m=self.store.get(p['material_id']);self.assertNotEqual(m['status'],'ready_for_review')
  code,_=self.app.dispatch('POST','/api/materials/'+m['id']+'/review',{'revision':m['revision'],'action':'approve'});self.assertEqual(code,422)
 def test_continuing_saved_intent_preserves_notes_sources_and_language_text(self):
  p=self.finish(self.start(self.request(False)));m=self.store.get(p['material_id']);extra=self.read('https://official.example.org/manual');extra['id']='manual'
  m=self.store.revise(m['id'],m['revision'],{'notes':'Мои отдельные заметки','sources':m['sources']+[extra],'kk_body':'Өз мәтінім.'})
  data=self.request();data['revision']=m['revision'];code,_=self.app.dispatch('POST','/api/projects/'+p['material_id']+'/prepare',data)
  self.assertEqual(code,409);after=self.store.get(m['id']);self.assertEqual(after['notes'],m['notes']);self.assertEqual(after['sources'],m['sources']);self.assertEqual(after['kk_body'],m['kk_body'])
 def test_rejected_topic_can_be_restored_after_bank_eviction(self):
  self.projects.decision(self.item['url'],'reject');self.store.set_setting('candidate_bank',{})
  _,research=self.app.dispatch('GET','/api/research',{});self.assertEqual(len(research['rejected_candidates']),1)
  code,_=self.app.dispatch('POST','/api/topic-decisions',{'url':self.item['url'],'action':'restore'});self.assertEqual(code,200)
 def test_owner_approves_after_deciding(self):
  p=self.finish(self.start());m=self.store.get(p['material_id'])
  m=self.store.resolve(m['id'],m['revision'],'all_opinions','opinion');m=self.store.resolve(m['id'],m['revision'],'translations','accept')
  p=self.projects.get(m['id']);self.assertEqual((p['status'],p['decisions_left']),('ready_for_review',0),self.app.material_view(m)['decision_items'])
  code,result=self.app.dispatch('POST','/api/materials/'+m['id']+'/review',{'revision':m['revision'],'action':'approve'});self.assertEqual(code,200,result)
  self.assertEqual(self.projects.get(m['id'])['status'],'approved')

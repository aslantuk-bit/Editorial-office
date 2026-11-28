import tempfile,unittest
from pathlib import Path
from studio.store import Store
from studio.server import Application
class ReleaseAPITests(unittest.TestCase):
 def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.store=Store(Path(self.tmp.name)/'db');self.app=Application(self.store)
 def tearDown(self):self.app.executor.shutdown(wait=True);self.app.research_executor.shutdown(wait=True);self.tmp.cleanup()
 def call(self,method,path,data=None):return self.app.dispatch(method,path,data or {})
 def test_dashboard_counts_actual_materials(self):
  self.store.create('Входящий','life','Текст');status,d=self.call('GET','/api/dashboard');self.assertEqual(status,200);self.assertEqual(d['total'],1)
 def test_schedule_disabled_by_default_and_validated(self):
  status,d=self.call('GET','/api/schedule');self.assertEqual(status,200);self.assertFalse(d['schedule']['enabled'])
  status,d=self.call('POST','/api/schedule',{'time':'99:99'});self.assertEqual(status,422)
 def test_editorial_rules_roundtrip(self):
  status,p=self.call('POST','/api/editorial',{'instructions':'Указывать юрисдикцию','excluded_topics':['Кадровые новости']});self.assertEqual(status,200);self.assertEqual(self.call('GET','/api/editorial')[1],p)
 def test_unapproved_variant_cannot_be_scheduled(self):
  m=self.store.create('Входящий','life','Текст');m=self.store.revise(m['id'],1,{'kk_body':'Мәтін','en_body':'Text'});m=self.store.save_result(m['id'],m['revision'],{}, {'status':'ready_for_review','findings':[]});m=self.store.review(m['id'],m['revision'],'approve')
  status,v=self.call('POST','/api/materials/'+m['id']+'/variants',{'language':'ru','platform':'linkedin'});self.assertEqual(status,201)
  status,r=self.call('POST','/api/variants/'+v['id']+'/schedule',{'revision':v['revision'],'target_id':'manual','scheduled_at':'2026-12-01T08:00:00+05:00','armed':False,'connection_revision':''});self.assertIn(status,(409,422))
 def test_native_accounts_empty_is_actionable_without_request(self):
  status,c=self.call('GET','/api/accounts');self.assertEqual(status,200);self.assertFalse(c['configured'])
 def test_delivery_list_empty(self):self.assertEqual(self.call('GET','/api/deliveries'),(200,[]))

 def test_legacy_ready_flag_does_not_bypass_current_evidence_gate(self):
  m=self.store.create('Старый материал','life','Текст');m=self.store.save_result(m['id'],1,{'kk_body':'Мәтін','en_body':'Text'}, {'status':'ready_for_review','findings':[]})
  status,r=self.call('POST','/api/materials/'+m['id']+'/review',{'revision':m['revision'],'action':'approve'})
  self.assertEqual(status,422);self.assertIn('проверку',r['error']);self.assertNotEqual(self.store.get(m['id'])['status'],'approved')

 def test_legacy_cloud_credential_rotation_invalidates_consent_and_job_uses_snapshot(self):
  import os
  from unittest.mock import patch
  self.store.set_setting('model',{'base_url':'https://example.com/v1','model':'test','key_env':'EDITORIAL_TEST_KEY','allow_external':True})
  with patch.dict(os.environ,{'EDITORIAL_TEST_KEY':'old-synthetic-key'}):
   first=self.app.config()['model_revision'];model,_=self.app.model_pair('prepare',True,{'legacy':first})
  with patch.dict(os.environ,{'EDITORIAL_TEST_KEY':'new-synthetic-key'}):
   second=self.app.config()['model_revision']
   self.assertNotEqual(first,second)
   with self.assertRaisesRegex(ValueError,'измен'):self.app.model_pair('prepare',True,{'legacy':first})
   self.assertEqual(model.key_loader(),'old-synthetic-key')

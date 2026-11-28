import tempfile,unittest
from pathlib import Path
from datetime import datetime,timedelta,timezone
from studio.store import Store,Conflict
from studio.distribution import Distribution
class Connection:
 def public(self):return {'revision':'r','configured':True,'accounts':[{'id':'a','target':'42','platform':'instagram','verified':True,'key_present':True}]}
 def client(self,expected_revision=None):return self
 def create_post(self,id,platform,content,media=None,pending=None,text_format='plain'):
  if pending:return {'post_id':'900','integration_id':id}
  at=datetime.now(timezone.utc)
  return {'pending':True,'integration_id':id,'platform':platform,'target':'42','remote_id':'700','started_at':at.isoformat(),'next_check_at':(at+timedelta(seconds=60)).isoformat()}
class PendingTests(unittest.TestCase):
 def setUp(self):
  t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.store=Store(Path(t.name)/'db');self.conn=Connection();self.s=Distribution(self.store,self.conn)
  m=self.store.create('Учебный','life','Текст')
  m=self.store.revise(m['id'],m['revision'],{'kk_body':'Мәтін','en_body':'Text'})
  m=self.store.save_result(m['id'],m['revision'],{},{'status':'ready_for_review','findings':[]})
  m=self.store.review(m['id'],m['revision'],'approve')
  v=self.s.create_variant(m['id'],'ru','instagram');v=self.s.edit_variant(v['id'],v['revision'],'Подпись',media={'kind':'image','url':'https://example.org/image.jpg'});self.v=self.s.approve_variant(v['id'],v['revision'])
  self.at=datetime.now(timezone.utc);self.d=self.s.schedule(v['id'],self.v['revision'],'a',(self.at-timedelta(seconds=1)).isoformat(),'r',True)
 def test_processing_survives_recovery_and_resumes_same_snapshot(self):
  first=self.s.process_due(self.at)[0];self.assertEqual(first['status'],'processing');self.assertEqual(first['receipt']['remote_id'],'700')
  self.s.recover();self.assertEqual(self.s.get_delivery(self.d['id'])['status'],'processing')
  self.assertEqual(self.s.process_due(self.at),[])
  last=self.s.process_due(self.at+timedelta(seconds=65))[0];self.assertEqual(last['status'],'submitted');self.assertEqual(last['receipt']['post_id'],'900')
 def test_edit_or_cancel_processing_prevents_final_publish(self):
  self.s.process_due(self.at);self.s.edit_variant(self.v['id'],self.v['revision'],'Изменённая подпись')
  last=self.s.process_due(self.at+timedelta(seconds=65))[0];self.assertEqual(last['status'],'blocked')
 def test_processing_reserves_duplicate_slot_and_can_be_cancelled(self):
  self.s.process_due(self.at)
  with self.assertRaises(Conflict):self.s.schedule(self.v['id'],self.v['revision'],'a',(self.at+timedelta(hours=1)).isoformat(),'r',True)
  self.assertEqual(self.s.cancel_delivery(self.d['id'])['status'],'cancelled');self.assertEqual(self.s.process_due(self.at+timedelta(seconds=65)),[])
 def test_claim_rechecks_poll_time_after_another_worker_updated_it(self):
  self.s.process_due(self.at)
  self.assertIsNone(self.s._claim(self.d['id'],self.at.isoformat()))
 def test_tiktok_init_cannot_be_cancelled_and_unreserved(self):
  with self.store.connect() as con:
   con.execute("UPDATE publication_deliveries SET platform='tiktok',status='processing',receipt=? WHERE id=?",(__import__('json').dumps({'remote_id':'accepted','pending':True}),self.d['id']))
  with self.assertRaises(Conflict):self.s.cancel_delivery(self.d['id'])
  self.assertEqual(self.s.get_delivery(self.d['id'])['status'],'processing')
 def test_accepted_handoff_verification_failure_keeps_reservation(self):
  from studio.delivery import DeliveryRejected
  self.s.cancel_delivery(self.d['id']);mid=self.v['material_id']
  self.conn.public=lambda:{'revision':'r','configured':True,'accounts':[{'id':'a','target':'42','platform':'tiktok','verified':True,'key_present':True}]}
  v=self.s.create_variant(mid,'ru','tiktok');v=self.s.edit_variant(v['id'],v['revision'],'Text',media={'kind':'video','url':'https://example.org/video.mp4'});v=self.s.approve_variant(v['id'],v['revision'])
  self.d=self.s.schedule(v['id'],v['revision'],'a',(self.at-timedelta(seconds=1)).isoformat(),'r',True)
  self.s.process_due(self.at)
  self.conn.create_post=lambda *a,**k:(_ for _ in ()).throw(DeliveryRejected('Token unavailable'))
  result=self.s.process_due(self.at+timedelta(seconds=65))[0]
  self.assertEqual(result['status'],'unknown');self.assertEqual(result['receipt']['remote_id'],'700')

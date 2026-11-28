import tempfile,unittest
from datetime import datetime,timezone
from pathlib import Path
from studio.store import Store
from studio.scheduler import Scheduler,validate_schedule
class App:
 def __init__(self,store):self.store=store;self.calls=[];self.dispatches=0;self.roles={'prepare':'local','review':'local'}
 def config(self):return {'roles':self.roles,'providers':[{'id':'local','kind':'local','revision':'v1'},{'id':'cloud','kind':'cloud','revision':'v2'}],'model':{}}
 def start_daily(self,**kwargs):self.calls.append(kwargs);return {'id':'job','status':'queued'}
class SchedulerTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.store=Store(Path(self.tmp.name)/'db');self.app=App(self.store)
 def at(self,h,m=0):return datetime(2026,11,24,h,m,tzinfo=timezone.utc) # Tue +5
 def enable(self,**extra):self.store.set_setting('daily_schedule',{'enabled':True,'time':'08:00','weekdays':[0,1,2,3,4],'cloud_consent':{},**extra})
 def test_disabled_does_not_start(self):Scheduler(self.app).tick(self.at(3));self.assertEqual(self.app.calls,[])
 def test_almaty_slot_runs_once_across_scheduler_restart(self):
  self.enable();Scheduler(self.app).tick(self.at(2,59));self.assertFalse(self.app.calls)
  Scheduler(self.app).tick(self.at(3));Scheduler(self.app).tick(self.at(3,5));self.assertEqual(len(self.app.calls),1)
 def test_old_slot_not_caught_up_hours_later(self):
  self.enable();Scheduler(self.app).tick(self.at(9));self.assertEqual(self.app.calls,[])
 def test_cloud_change_requires_explicit_matching_standing_consent(self):
  self.enable();self.app.roles['review']='cloud';Scheduler(self.app).tick(self.at(3));self.assertFalse(self.app.calls)
  self.assertIn('облач',self.store.setting('scheduler_status')['error'].lower())
 def test_matching_standing_consent_passes_exact_map(self):
  self.enable(cloud_consent={'cloud':'v2'});self.app.roles['review']='cloud';Scheduler(self.app).tick(self.at(3));self.assertTrue(self.app.calls[0]['allow_external']);self.assertEqual(self.app.calls[0]['cloud_consent'],{'cloud':'v2'})
 def test_search_role_needs_standing_consent_too(self):
  self.enable(cloud_consent={'cloud':'v2'});self.app.roles['search']='cloud';Scheduler(self.app).tick(self.at(3))
  self.assertEqual(self.app.calls[0]['cloud_consent'],{'cloud':'v2'})
  self.assertEqual(Scheduler(self.app).cloud_targets(),{'cloud':'v2'})
  self.app.config=lambda:{'roles':{'prepare':'local','review':'local','search':'other'},'providers':[{'id':'local','kind':'local','revision':'v1'},{'id':'other','kind':'cloud','revision':'v9'}],'model':{}}
  self.assertEqual(Scheduler(self.app).cloud_targets(),{'other':'v9'})
 def test_waits_for_network_without_claiming_the_slot(self):
  self.enable();self.app.network_ready=lambda:False
  Scheduler(self.app).tick(self.at(3,26));Scheduler(self.app).tick(self.at(3,27))
  self.assertEqual(self.app.calls,[]);status=self.store.setting('scheduler_status')
  self.assertEqual((status['status'],status['day']),('waiting_network','2026-11-24'));self.assertIn('интернет',status['message'])
  with self.store.connect() as con:self.assertIsNone(con.execute('SELECT 1 FROM schedule_slots').fetchone())
  self.app.network_ready=lambda:True;Scheduler(self.app).tick(self.at(3,28));self.assertEqual(len(self.app.calls),1)
  self.assertEqual(self.store.setting('scheduler_status')['status'],'queued')
 def test_offline_after_the_run_does_not_touch_its_status(self):
  self.enable();Scheduler(self.app).tick(self.at(3));before=self.store.setting('scheduler_status')
  self.app.network_ready=lambda:False;Scheduler(self.app).tick(self.at(3,5))
  self.assertEqual(self.store.setting('scheduler_status'),before);self.assertEqual(len(self.app.calls),1)
 def test_legacy_cloud_cannot_bypass_consent(self):
  self.enable();self.app.roles={};self.app.config=lambda:{'roles':{},'providers':[],'model':{'allow_external':True},'model_revision':'v3'}
  Scheduler(self.app).tick(self.at(3));self.assertFalse(self.app.calls)
 def test_failure_is_not_retried_every_tick(self):
  self.enable()
  def fail(**kw):self.app.calls.append(kw);raise ValueError('Нет модели')
  self.app.start_daily=fail;Scheduler(self.app).tick(self.at(3));Scheduler(self.app).tick(self.at(3,1));self.assertEqual(len(self.app.calls),1)
 def test_invalid_settings_and_boolean_weekdays_rejected(self):
  for change in ({'time':'25:00'},{'time':'8:00'},{'weekdays':[True]},{'enabled':'yes'},{'cloud_consent':{'x':True}},{'weekdays':[]}):
   with self.subTest(change=change),self.assertRaises(ValueError):validate_schedule({'enabled':True,'time':'08:00','weekdays':[0],**change})

 def test_four_hour_catchup_preserves_previous_calendar_day(self):
  self.enable(time='23:30',weekdays=[0])
  Scheduler(self.app).tick(datetime(2026,11,23,19,30,tzinfo=timezone.utc)) # Tue00:30 Almaty, missed Mon
  self.assertEqual(len(self.app.calls),1);self.assertEqual(self.app.calls[0]['day'],'2026-11-23')
 def test_stop_waits_for_dispatch_worker_before_workspace_unlock(self):
  import threading
  entered=threading.Event();release=threading.Event();finished=threading.Event()
  class Delivery:
   def process_due(self):entered.set();release.wait(3)
  self.app.distribution=Delivery();worker=Scheduler(self.app);worker.start();self.assertTrue(entered.wait(2))
  closer=threading.Thread(target=lambda:(worker.stop(),finished.set()));closer.start()
  try:self.assertFalse(finished.wait(.05))
  finally:release.set();closer.join(2)
  self.assertTrue(finished.is_set())

import tempfile,unittest,threading,time
from pathlib import Path
from unittest.mock import patch
from studio.store import Store
from studio.server import Application
class DailyAPITests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.store=Store(Path(self.tmp.name)/'db');self.app=Application(self.store)
        self.store.set_setting('feeds',['https://example.com/rss'])
    def tearDown(self):self.app.executor.shutdown(wait=True);self.tmp.cleanup()
    def local(self):
        p=self.app.profiles.save({'name':'Local test','kind':'local','base_url':'http://127.0.0.1:1234/v1','model':'test'})
        self.store.set_setting('roles',{'prepare':p['id'],'review':p['id']})
    def test_missing_provider_is_actionable(self):
        status,result=self.app.dispatch('POST','/api/daily',{})
        self.assertEqual(status,422);self.assertIn('адрес',result['error'])
    def test_daily_cloud_needs_explicit_consent(self):
        p=self.app.profiles.save({'name':'Cloud','kind':'cloud','base_url':'https://example.com/v1','model':'test'})
        self.store.set_setting('roles',{'prepare':p['id'],'review':p['id']})
        status,result=self.app.dispatch('POST','/api/daily',{})
        self.assertEqual(status,422);self.assertIn('подтверждения',result['error'])
    def test_cloud_consent_cannot_follow_a_changed_endpoint(self):
        p=self.app.profiles.save({'name':'Cloud','kind':'cloud','base_url':'https://example.com/v1','model':'test'})
        self.store.set_setting('roles',{'prepare':p['id'],'review':p['id']})
        self.assertIn('revision',p)
        self.app.profiles.save({**p,'base_url':'https://other.example/v1'})
        status,result=self.app.dispatch('POST','/api/daily',{'allow_external':True,'cloud_consent':{p['id']:p['revision']}})
        self.assertEqual(status,422);self.assertIn('измен',result['error'])
    def test_matching_cloud_snapshot_is_accepted_without_real_network(self):
        p=self.app.profiles.save({'name':'Cloud','kind':'cloud','base_url':'https://example.com/v1','model':'test'})
        self.store.set_setting('roles',{'prepare':p['id'],'review':p['id']})
        with patch('studio.morning.MorningPicks') as service:
            service.return_value.run.return_value={'outcome':'no_draft','material_id':None,'message':'Учебный результат'}
            status,job=self.app.dispatch('POST','/api/daily',{'allow_external':True,'cloud_consent':{p['id']:p['revision']}})
            self.assertEqual(status,202)
    def test_search_role_selects_the_topic_and_prepare_role_writes(self):
        writer=self.app.profiles.save({'name':'Writer','kind':'cloud','base_url':'https://example.com/v1','model':'writer'})
        finder=self.app.profiles.save({'name':'Finder','kind':'cloud','base_url':'https://example.com/v1','model':'finder'})
        self.store.set_setting('roles',{'prepare':writer['id'],'review':writer['id'],'search':finder['id']})
        status,result=self.app.dispatch('POST','/api/daily',{'allow_external':True,'cloud_consent':{writer['id']:writer['revision']}})
        self.assertEqual(status,422,result)
        with patch('studio.morning.MorningPicks') as service:
            service.return_value.run.return_value={'outcome':'no_draft','material_id':None,'message':'Учебный результат'}
            status,job=self.app.dispatch('POST','/api/daily',{'allow_external':True,'cloud_consent':{writer['id']:writer['revision'],finder['id']:finder['revision']}})
            self.assertEqual(status,202,job);self.app.executor.submit(lambda:None).result()
            args,kwargs=service.call_args
        self.assertEqual((args[1].config['model'],args[2].config['model'],args[3].config['model']),('writer','writer','finder'))
    def test_network_ready_needs_one_resolving_host(self):
        from studio import sources
        def fail(host,port):raise OSError('DNS недоступен')
        with patch.object(sources,'_resolve',fail):self.assertFalse(self.app.network_ready())
        seen=[]
        def ok(host,port):seen.append(host);return [('addr',)] if host=='api.anthropic.com' else fail(host,port)
        with patch.object(sources,'_resolve',ok):self.assertTrue(self.app.network_ready())
        self.assertEqual(seen[-1],'api.anthropic.com')
    def test_legacy_cloud_has_a_confirmable_revision(self):
        self.store.set_setting('model',{'base_url':'https://example.com/v1','model':'test','key_env':'EDITORIAL_TEST_KEY','allow_external':True})
        cfg=self.app.config();self.assertTrue(cfg['model_revision'])
        with patch('studio.morning.MorningPicks') as service:
            service.return_value.run.return_value={'outcome':'no_draft','material_id':None,'message':'Учебный результат'}
            status,job=self.app.dispatch('POST','/api/daily',{'allow_external':True,'cloud_consent':{'legacy':cfg['model_revision']}})
            self.assertEqual(status,202)
    def test_duplicate_click_reuses_running_job(self):
        self.local();release=threading.Event()
        def complete(*args):
            release.wait(2)
            return {'outcome':'no_draft','material_id':None,'message':'Нет проверенных кандидатов'}
        with patch('studio.morning.MorningPicks') as service:
            service.return_value.run.side_effect=complete
            s1,j1=self.app.dispatch('POST','/api/daily',{})
            s2,j2=self.app.dispatch('POST','/api/daily',{})
            release.set()
            self.assertEqual((s1,s2),(202,202));self.assertEqual(j1['id'],j2['id'])
            for _ in range(100):
                result=self.store.job(j1['id'])
                if result['status']=='done':break
                time.sleep(.01)
            self.assertEqual(result['outcome'],'no_draft')
            status,current=self.app.dispatch('GET','/api/daily',{})
            self.assertEqual(status,200);self.assertEqual(current['id'],j1['id'])
    def test_completed_material_cannot_be_regenerated_by_force(self):
        self.assertTrue(hasattr(self.store,'reserve_daily'),'Persistent daily reservation missing')
        first,fresh=self.store.reserve_daily('2026-11-23','one')
        first.update(status='done',material_id='existing')
        self.store.update_daily(first)
        second,fresh=self.store.reserve_daily('2026-11-23','two',force=True)
        self.assertFalse(fresh);self.assertEqual(second['id'],'one')
    def test_material_is_bound_before_generation_and_survives_restart(self):
        job,fresh=self.store.reserve_daily('2026-11-23','owned-run')
        m=self.store.create('Начатый выпуск','life',origin_url='https://example.com/a',created_by='owned-run')
        self.assertEqual(self.store.daily_run('2026-11-23')['material_id'],m['id'])
        self.store.update_daily({**job,'status':'running','message':'Проверка'})
        self.assertEqual(self.store.daily_run('2026-11-23')['material_id'],m['id'])
        self.store.interrupt_jobs()
        recovered=self.store.daily_run('2026-11-23')
        self.assertEqual(recovered['status'],'failed');self.assertEqual(recovered['material_id'],m['id'])
        again,fresh=self.store.reserve_daily('2026-11-23','second',force=True)
        self.assertFalse(fresh);self.assertEqual(again['material_id'],m['id'])


import os,stat,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
from studio.model import ModelError
from studio.store import Store
from studio.server import Application

def failure(text='{"a": '):
    e=ModelError('Claude вернул некорректный JSON. Уточните задание и повторите запрос.')
    e.model_output=text
    return e

class ModelDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.dir=Path(self.tmp.name)
        self.store=Store(self.dir/'db');self.app=Application(self.store)
        self.store.set_setting('feeds',['https://example.com/rss'])
        p=self.app.profiles.save({'name':'Local test','kind':'local','base_url':'http://127.0.0.1:1234/v1','model':'test'})
        self.store.set_setting('roles',{'prepare':p['id'],'review':p['id']})
    def tearDown(self):self.app.executor.shutdown(wait=True);self.tmp.cleanup()
    def files(self):
        d=self.dir/'diagnostics'
        return sorted(d.glob('model-output-*.txt')) if d.exists() else []
    def wait(self,get):
        for _ in range(200):
            job=get()
            if job and job['status'] in ('done','failed'):return job
            time.sleep(.01)
        self.fail('job did not finish')
    def run_daily(self,error,day):
        with patch('studio.morning.MorningPicks') as service:
            service.return_value.run.side_effect=error
            status,job=self.app.dispatch('POST','/api/daily',{})
            self.assertEqual(status,202)
            return self.wait(lambda:self.store.job(job['id']))
    def test_daily_failure_writes_private_file_and_keeps_error_text(self):
        job=self.run_daily(failure('сырой ответ'),None)
        self.assertEqual(job['status'],'failed')
        self.assertEqual(job['error'],'Claude вернул некорректный JSON. Уточните задание и повторите запрос.')
        files=self.files();self.assertEqual(len(files),1)
        self.assertEqual(files[0].read_text(encoding='utf-8'),'сырой ответ')
        self.assertEqual(stat.S_IMODE(files[0].stat().st_mode),0o600)
        self.assertEqual(stat.S_IMODE(files[0].parent.stat().st_mode),0o700)
    def test_loose_existing_directory_is_tightened(self):
        d=self.dir/'diagnostics';d.mkdir();os.chmod(d,0o755)
        self.run_daily(failure('x'),None)
        self.assertEqual(stat.S_IMODE(d.stat().st_mode),0o700)
    def test_translation_failure_also_writes_file(self):
        from studio.translations import Translations
        t=Translations(self.store)
        rec=t.queue_text('m1','Заголовок','Текст для перевода','ru')
        with patch.object(t,'_translate_source',side_effect=failure('перевод')):
            t.translate_article(object(),rec['id'])
        self.assertEqual([f.read_text(encoding='utf-8') for f in self.files()],['перевод'])
    def test_failure_without_model_output_writes_nothing(self):
        self.run_daily(ModelError('другое'),None)
        self.assertEqual(self.files(),[])
    def test_only_five_newest_files_are_kept(self):
        d=self.dir/'diagnostics';d.mkdir(mode=0o700)
        for i in range(7):(d/f'model-output-20260101-00000{i}.txt').write_text('old')
        self.run_daily(failure('новый'),None)
        names=[f.name for f in self.files()]
        self.assertEqual(len(names),5)
        self.assertNotIn('model-output-20260101-000000.txt',names)
        self.assertTrue(any(f.read_text(encoding='utf-8')=='новый' for f in self.files()))
    def test_write_failure_does_not_mask_original_error(self):
        with patch('studio.diagnostics.os.open',side_effect=OSError('disk')):
            job=self.run_daily(failure(),None)
        self.assertEqual(job['status'],'failed')
        self.assertIn('некорректный JSON',job['error'])
    def test_job_runner_failure_also_writes_file(self):
        m=self.store.create('Тема','life')
        m=self.store.revise(m['id'],m['revision'],{'sources':[{'id':'s','url':'https://example.com/a','title':'t','text':'Текст источника'}]})
        with patch('studio.server.Pipeline') as pipe:
            pipe.return_value.run.side_effect=failure('из этапа')
            job=self.app.start_job(m['id'],m['revision'],'prepare')
            done=self.wait(lambda:self.store.job(job['id']))
        self.assertEqual(done['status'],'failed')
        self.assertEqual([f.read_text(encoding='utf-8') for f in self.files()],['из этапа'])

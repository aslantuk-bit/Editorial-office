"""Фоновые задачи «Редакции» не загружают Flash-Next сами (решение пользователя 02.12.2026)."""
import json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from studio import local_runtime,scheduler
from studio.store import Store
from studio.server import Application,WAIT_FOR_MODEL

FLASH={'local_runtime':'flash_next','base_url':'http://127.0.0.1:8002/v1','model':'mtplx-flash-next-uncensored-optimized-speed'}

class Translator:
    config=dict(FLASH)
    def complete(self,messages,schema=None):
        p=json.loads(messages[-1]['content'])
        return {'translations':[{'id':x['id'],'title_ru':'Перевод'} for x in p['headlines']]}

class AlreadyServing(unittest.TestCase):
    def test_non_local_model_always_allowed(self):
        self.assertTrue(local_runtime.already_serving({}))
    def test_flash_not_loaded(self):
        with patch('studio.local_runtime.verify_served_identity',side_effect=ValueError('нет')):
            self.assertFalse(local_runtime.already_serving(FLASH))
    def test_flash_loaded(self):
        with patch('studio.local_runtime.verify_served_identity',return_value=None):
            self.assertTrue(local_runtime.already_serving(FLASH))

class Workers(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup)
        self.store=Store(Path(t.name)/'db');self.app=Application(self.store)
        self.addCleanup(self.app.executor.shutdown);self.addCleanup(self.app.research_executor.shutdown)
        self.app.translation_model=lambda:Translator()
        item={'url':'https://example.org/a','title':'Rights','source_language':'en'}
        self.store.set_setting('candidate_bank',{item['url']:item})
    def test_translation_waits_when_flash_not_loaded(self):
        with patch('studio.server.already_serving',return_value=False),patch.object(self.app,'model_lease') as lease:
            self.app.start_translations()
        lease.assert_not_called()
        self.assertIsNone(self.app.translation_future)
        self.assertEqual(self.store.setting('translation_worker')['message'],WAIT_FOR_MODEL)
    def test_translation_runs_when_flash_loaded(self):
        with patch('studio.server.already_serving',return_value=True),patch('studio.server.ModelLease'):
            self.app.start_translations();self.app.translation_future.result(timeout=2)
        self.assertEqual(self.store.setting('translation_worker')['translated'],1)

class ResearchInterval(unittest.TestCase):
    def test_six_hours(self):
        self.assertEqual(scheduler.RESEARCH_EVERY_S,6*3600)

if __name__=='__main__':unittest.main()

import json,tempfile,unittest
from pathlib import Path
from studio.store import Store
from studio.server import Application
class Translator:
 config={}
 def complete(self,messages,schema=None):
  p=json.loads(messages[-1]['content'])
  if 'headlines' in p:return {'translations':[{'id':x['id'],'title_ru':'Право и лицензии программ'} for x in p['headlines']]}
  return {'title_ru':'Право и лицензии программ','text_ru':'Русский перевод исходного текста.'}
class TranslationAPITests(unittest.TestCase):
 def setUp(self):
  t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.store=Store(Path(t.name)/'db');self.app=Application(self.store)
  self.addCleanup(self.app.executor.shutdown);self.addCleanup(self.app.research_executor.shutdown)
 def test_headline_is_separate_from_original_bank_record(self):
  self.assertTrue(hasattr(self.app,'translations'))
  self.app.translation_model=lambda:Translator()
  item={'url':'https://example.org/story','title':'Rights and software licences','source_language':'en'}
  self.store.set_setting('candidate_bank',{item['url']:item});self.app.start_translations();self.app.translation_future.result(timeout=2)
  code,result=self.app.dispatch('GET','/api/research',{})
  self.assertEqual(code,200);self.assertEqual(result['candidates'][0]['title_ru'],'Право и лицензии программ');self.assertEqual(self.store.setting('candidate_bank')[item['url']]['title'],item['title'])
 def test_library_translation_does_not_rewrite_original(self):
  self.app.translation_model=lambda:Translator()
  m=self.store.create('Rights and software licences','life','Original English text.')
  code,job=self.app.dispatch('POST','/api/materials/'+m['id']+'/translate',{'revision':m['revision'],'language':'ru'})
  self.assertEqual(code,202);self.app.reader_futures[job['id']].result(timeout=2)
  code,result=self.app.dispatch('GET','/api/reader/'+job['id'],{})
  self.assertEqual(result['text_original'],'Original English text.');self.assertEqual(result['text_ru'],'Русский перевод исходного текста.');self.assertEqual(self.store.get(m['id'])['body'],'Original English text.');self.assertEqual(self.store.get(m['id'])['revision'],m['revision'])
 def test_automatic_translation_never_selects_cloud(self):
  self.app.profiles.save({'name':'Cloud','kind':'cloud','base_url':'https://example.com/v1','model':'m'})
  with self.assertRaises(ValueError):self.app.translation_model()
 def test_reader_rejects_private_addresses(self):
  code,result=self.app.dispatch('POST','/api/reader',{'url':'http://127.0.0.1/private'})
  self.assertEqual(code,422)
 def test_cached_reading_remains_available_without_model(self):
  self.app.translation_model=lambda:Translator();m=self.store.create('Rights and software licences','life','Original English text.')
  _,job=self.app.dispatch('POST','/api/materials/'+m['id']+'/translate',{'revision':m['revision'],'language':'ru'});self.app.reader_futures[job['id']].result(timeout=2)
  self.app.translation_model=lambda:(_ for _ in ()).throw(ValueError('Нет модели'))
  code,cached=self.app.dispatch('POST','/api/materials/'+m['id']+'/translate',{'revision':m['revision'],'language':'ru'})
  self.assertEqual(code,202);self.assertEqual(cached['status'],'done');self.assertEqual(cached['id'],job['id'])
 def test_selected_kazakh_language_is_preserved_for_reading(self):
  self.app.translation_model=lambda:Translator();m=self.store.create('Заголовок','life','Текст');m=self.store.revise(m['id'],m['revision'],{'kk_body':'Астана туралы хабар'})
  _,job=self.app.dispatch('POST','/api/materials/'+m['id']+'/translate',{'revision':m['revision'],'language':'kk'});self.app.reader_futures[job['id']].result(timeout=2)
  record=self.app.translations.article(job['id']);self.assertEqual(record['source_language'],'kk');self.assertNotEqual(record['text_ru'],record['text_original'])

 def test_russian_library_title_is_retained_with_english_body(self):
  class EchoTitle(Translator):
   def complete(self,messages,schema=None):
    payload=json.loads(messages[-1]['content'])
    if 'headlines' in payload:raise AssertionError('Russian title needs no translation')
    return {'text_ru':'Русский перевод исходного текста.'}
  self.app.translation_model=lambda:EchoTitle()
  m=self.store.create('Права на программный код','life','Текст');m=self.store.revise(m['id'],m['revision'],{'en_body':'Original English paragraph about software rights.'})
  _,job=self.app.dispatch('POST','/api/materials/'+m['id']+'/translate',{'revision':m['revision'],'language':'en'});self.app.reader_futures[job['id']].result(timeout=2)
  record=self.app.reader_view(job['id']);self.assertEqual(record['status'],'done');self.assertEqual(record['title_ru'],m['title']);self.assertEqual(record['text_original'],m['en_body'])
 def test_retry_during_model_release_does_not_queue_second_job(self):
  from concurrent.futures import Future
  record=self.app.translations.queue_text('lease-test','A test headline','Original English paragraph.','en')
  self.app.translations.fail_article(record['id'],'Test failure')
  self.app.reader_futures[record['id']]=Future()
  self.app.translation_model=lambda:(_ for _ in ()).throw(AssertionError('No second model job'))
  result=self.app.retry_reader(record['id'])
  self.assertEqual(result['status'],'running');self.assertEqual(self.app.translations.article(record['id'])['status'],'failed')

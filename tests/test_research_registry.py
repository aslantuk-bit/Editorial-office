import tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from datetime import datetime,timezone
from studio.store import Store
from studio import research

class RegistryTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.store=Store(Path(self.tmp.name)/'db')
 def tearDown(self):self.tmp.cleanup()
 def registry(self):
  from studio.source_registry import SourceRegistry
  return SourceRegistry(self.store)
 def test_normalizes_pasted_sources_and_preserves_original(self):
  raw=['• [https://www.zakon.kz/rss.xml](https://www.zakon.kz/rss.xml) (Zakon.kz — общий поток)','• https://google.com (Uchet.kz — налоги)','file:///etc/passwd']
  self.store.set_setting('feeds',raw);reg=self.registry();rows=reg.list()
  self.assertEqual(self.store.setting('feeds_before_registry'),raw)
  self.assertEqual(rows[0]['url'],'https://www.zakon.kz/rss.xml')
  self.assertEqual(rows[1]['url'],'https://uchet.kz/news/')
  self.assertFalse(rows[2]['enabled']);self.assertTrue(rows[2]['error'])
  reg.update(rows[0]['id'],{'enabled':False});reg.install_catalog();reg.install_catalog()
  self.assertFalse(next(r for r in reg.list() if r['id']==rows[0]['id'])['enabled'])
 def test_catalog_is_large_diverse_and_reference_is_explicit(self):
  reg=self.registry();reg.install_catalog();rows=reg.list()
  self.assertGreaterEqual(len(rows),55);self.assertEqual(len({r['url'] for r in rows}),len(rows))
  self.assertEqual({r['stream'] for r in rows},{'life','technology','workflow','institutions'})
  self.assertTrue(any(r['kind']=='reference' for r in rows))
 def test_more_than_twelve_and_html_hubs(self):
  reg=self.registry();reg.import_inputs([{'url':f'https://example.org/{i}','kind':'html'} for i in range(19)])
  html='<main><article><a href="/story/123">Право на защиту персональных данных сегодня</a></article><nav><a href="/about">О нас</a></nav></main>'
  with patch('studio.research.fetch_public',side_effect=lambda url:{'url':url,'content_type':'text/html','text':html}) as fetch:
   result=research.RegistryResearch(self.store).run(full=True)
  self.assertEqual(fetch.call_count,19);self.assertEqual(len(result['coverage']),19)
  self.assertEqual(len(result['candidates']),1);self.assertEqual(result['candidates'][0]['freshness'],'unknown')
 def test_partial_scan_retains_bank_and_rotates(self):
  reg=self.registry();reg.import_inputs([f'https://example.org/{i}' for i in range(30)])
  def feed(url):return {'url':url,'content_type':'text/xml','text':f'<rss><channel><item><title>Law update</title><link>{url}/story</link></item></channel></rss>'}
  service=research.RegistryResearch(self.store)
  with patch('studio.research.fetch_public',side_effect=feed):a=service.run()
  with patch('studio.research.fetch_public',side_effect=ValueError('offline')):b=service.run()
  self.assertEqual(len(a['coverage']),24);self.assertTrue(b['stale']);self.assertTrue(self.store.setting('candidate_bank'))
  self.assertFalse({x['url'] for x in a['coverage']}&{x['url'] for x in b['coverage'][:6]})
 def test_no_global_hundred_item_starvation(self):
  items=[{'title':'Law','url':f'https://example.org/{i}','published_at':None} for i in range(140)]
  self.assertEqual(len(research.filter_candidates(items,datetime.now(timezone.utc))),140)
 def test_api_async_refresh_has_full_registry_and_bank(self):
  from studio.server import Application
  app=Application(self.store)
  try:
   code,rows=app.dispatch('GET','/api/sources',{})
   self.assertEqual(code,200);self.assertGreaterEqual(len(rows),55)
   code,result=app.dispatch('POST','/api/sources',{'sources':'• https://example.org/rss (Лента)'})
   self.assertEqual(code,200);self.assertTrue(any(r['url']=='https://example.org/rss' for r in result))
   self.store.record_research({'candidates':[{'url':'https://example.org/old','title':'Saved','published_at':None}], 'coverage':[],'checked_at':'2026-11-24T10:00:00+00:00'})
   self.store.record_research({'candidates':[], 'coverage':[],'checked_at':'2026-11-24T10:01:00+00:00'})
   code,result=app.dispatch('GET','/api/research',{})
   self.assertEqual(code,200);self.assertEqual(result['candidates'][0]['title'],'Saved')
   self.assertTrue(result['candidates'][0]['cached']);self.assertIn('worker',result)
  finally:app.executor.shutdown();app.research_executor.shutdown()
 def test_readding_source_in_explicit_settings_enables_it(self):
  r=self.registry();row=r.import_inputs(['https://example.org/news'])[0];r.update(row['id'],{'enabled':False})
  r.import_inputs(['https://example.org/news'],replace=True)
  self.assertTrue(r.list()[0]['enabled'])
 def test_scan_failure_always_clears_running(self):
  reg=self.registry();reg.import_inputs(['https://example.org/rss'])
  with patch.object(self.store,'record_research',side_effect=OSError('full')):
   with patch('studio.research.fetch_public',side_effect=ValueError('offline')):
    with self.assertRaises(OSError):research.RegistryResearch(self.store).run()
  self.assertFalse(self.store.setting('research_worker')['running'])
 def test_overlapping_scan_returns_dated_cache_not_new_observation(self):
  self.registry();svc=research.RegistryResearch(self.store)
  self.store.set_setting('research',{'candidates':[{'url':'https://example.org/old','title':'Old','published_at':'2026-01-01T00:00:00+00:00','freshness':'in_window'}],'coverage':[],'checked_at':'2026-01-01T00:00:00+00:00'})
  svc.lock.acquire()
  try:result=svc.run()
  finally:svc.lock.release()
  self.assertTrue(result['stale']);self.assertEqual(result['candidates'],[])
 def test_static_privacy_footer_is_not_offered_as_news(self):
  r=self.registry();r.import_inputs([{'url':'https://example.org/news/','kind':'html'}])
  html='<a href="/privacy-policy/">Политика обработки персональных данных</a><a href="/news/ai-rights-case-123">Суд определил права на результаты работы искусственного интеллекта</a>'
  with patch('studio.research.fetch_public',return_value={'url':'https://example.org/news/','content_type':'text/html','text':html}):result=research.RegistryResearch(self.store).run(full=True)
  self.assertEqual(len(result['candidates']),1);self.assertIn('ai-rights',result['candidates'][0]['url'])

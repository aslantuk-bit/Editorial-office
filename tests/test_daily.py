import copy,tempfile,unittest
from pathlib import Path
from studio.store import Store
from studio import daily, pipeline
class SequenceModel:
    def __init__(self,responses):self.responses=list(responses);self.calls=[]
    def complete(self,messages,schema=None):
        self.calls.append(messages);self.schemas=getattr(self,'schemas',[])+[schema]
        item=self.responses.pop(0)
        if isinstance(item,Exception):raise item
        return copy.deepcopy(item)
class DailyTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(hasattr(daily,'DailyDraft'),'Daily coordinator missing')
        self.tmp=tempfile.TemporaryDirectory();self.store=Store(Path(self.tmp.name)/'db')
        self.store.set_setting('feeds',['https://example.com/rss'])
        self.item={'title':'Право и цифровые данные','url':'https://example.com/story','published_at':'2026-11-23T10:00:00+00:00','freshness':'in_window'}
        self.source={'id':'s','url':self.item['url'],'title':self.item['title'],'text':'Учебный документ предусматривает передачу исходного кода.','read_status':'read','provenance':'direct','authority':'primary','links':[{'url':'https://example.com/act','title':'Документ'}]}
    def tearDown(self):
        if hasattr(self,'tmp'):self.tmp.cleanup()
    def discover(self,feeds):return {'candidates':[self.item],'coverage':[],'checked_at':'2026-11-23T10:00:00+00:00'}
    def read(self,url):return copy.deepcopy(self.source)
    def responses(self,review_error=None):
        return [
          {'selected_url':self.item['url'],'category':'technology','angle':'Что получает заказчик','reason':'Конкретная связь права и ИТ','support_urls':[]},
          {'title':'Передача кода','body':'Русский учебный текст о передаче кода.','kk_body':'Бастапқы кодты беру туралы оқу мәтіні.','en_body':'Training text about code handover.','angle':'Что получает заказчик','claims':[{'id':'c','text':'Предусмотрена передача исходного кода','kind':'fact','central':True,'evidence':[{'source_id':'s','quote':'предусматривает передачу исходного кода','role':'support'}]}],'notes':''},
          review_error or {'verdicts':[{'id':'c','verdict':'supported'}],'notes':'Учебная проверка','omissions':[]}]
    def service(self,model,reader=None,discoverer=None):
        return daily.DailyDraft(self.store,model,discoverer=discoverer or self.discover,reader=reader or self.read)
    def test_full_fixture_run_produces_three_language_review(self):
        model=SequenceModel(self.responses())
        result=self.service(model).run('2026-11-23','run1')
        m=self.store.get(result['material_id'])
        self.assertEqual(m['status'],'ready_for_review')
        self.assertTrue(all(m[k] for k in ('body','kk_body','en_body')))
        self.assertEqual(len(model.calls),3)
        self.assertIs(model.schemas[0],daily.SELECTION_SCHEMA);self.assertEqual(model.schemas[1:],[pipeline.LEGACY_PREPARE_SCHEMA,pipeline.LEGACY_REVIEW_SCHEMA])
    def test_selector_picks_the_topic_and_the_writer_prepares(self):
        responses=self.responses();selector=SequenceModel(responses[:1]);writer=SequenceModel(responses[1:])
        result=daily.DailyDraft(self.store,writer,discoverer=self.discover,reader=self.read,selector=selector).run('2026-11-23','run1')
        self.assertEqual(self.store.get(result['material_id'])['status'],'ready_for_review')
        self.assertEqual((len(selector.calls),len(writer.calls)),(1,2))
        self.assertIs(selector.schemas[0],daily.SELECTION_SCHEMA)
    def test_no_news_is_honest_and_does_not_call_model(self):
        model=SequenceModel([])
        result=self.service(model,discoverer=lambda f:{'candidates':[],'coverage':[],'checked_at':'2026-11-23T10:00:00+00:00'}).run('2026-11-23','r')
        self.assertEqual(result['outcome'],'no_draft');self.assertEqual(model.calls,[])
        self.assertEqual(self.store.list(),[])
    def test_all_unread_sources_do_not_create_fake_draft(self):
        def fail(url):raise ValueError('Недоступен источник')
        result=self.service(SequenceModel([]),reader=fail).run('2026-11-23','r')
        self.assertEqual(result['outcome'],'no_draft');self.assertTrue(result['limitations'])
    def test_invented_support_url_is_rejected(self):
        responses=self.responses();responses[0]['support_urls']=['https://invented.example/act']
        with self.assertRaises(ValueError):
            self.service(SequenceModel(responses)).run('2026-11-23','r')
        self.assertEqual(self.store.list(),[])
    def test_existing_author_material_is_never_overwritten(self):
        old=self.store.create('Авторский текст','life','Не менять',origin_url=self.item['url'])
        result=self.service(SequenceModel([])).run('2026-11-23','r')
        self.assertEqual(result['outcome'],'no_draft')
        self.assertEqual(self.store.get(old['id'])['body'],'Не менять')
    def test_audit_failure_preserves_generated_versions(self):
        model=SequenceModel(self.responses(ValueError('Проверяющий недоступен')))
        with self.assertRaises(daily.DailyError) as caught:self.service(model).run('2026-11-23','r')
        m=self.store.get(caught.exception.material_id)
        self.assertTrue(all(m[k] for k in ('body','kk_body','en_body')))
    def test_unclassified_sources_do_not_become_primary_automatically(self):
        def reader(url):
            s=self.read(url);s['authority']='unclassified';return s
        result=self.service(SequenceModel(self.responses()),reader=reader).run('2026-11-23','r')
        self.assertEqual(result['outcome'],'needs_review')


    def test_excluded_topic_does_not_load_model_or_read_source(self):
        self.store.set_setting('editorial_policy',{'instructions':'','excluded_topics':['цифровые данные']})
        model=SequenceModel([])
        result=self.service(model,reader=lambda url:self.fail('Excluded topic must not be read')).run('2026-11-24','r')
        self.assertEqual(result['outcome'],'no_draft');self.assertFalse(model.calls)
    def test_selector_gets_aggregate_balance_and_owner_rules_not_private_text(self):
        self.store.create('Личное тайное дело','life','Нельзя отправлять в модель')
        self.store.set_setting('editorial_policy',{'instructions':'Указывать юрисдикцию.','excluded_topics':[]})
        model=SequenceModel(self.responses());self.service(model).run('2026-11-24','r')
        prompt=str(model.calls[0]);self.assertIn('Указывать юрисдикцию.',prompt);self.assertIn('prepared',prompt)
        self.assertNotIn('Личное тайное дело',prompt);self.assertNotIn('Нельзя отправлять',prompt)
    def test_selection_includes_multiple_publishers_and_editorial_streams(self):
        items=[dict(self.item,url=f'https://example.com/a{i}',source_id='large',stream='technology') for i in range(15)]
        items += [dict(self.item,url='https://example.org/life',title='Договор и трудовые права',source_id='small',stream='life')]
        model=SequenceModel([{'selected_url':None,'reason':'Недостаточно оснований'}])
        self.service(model,discoverer=lambda f:{'candidates':items,'coverage':[],'checked_at':'2026-11-24T10:00:00+00:00'}).run('2026-11-24','r')
        self.assertIn('https://example.org/life',str(model.calls[0]))
    def test_large_valid_metadata_stays_within_selector_packet_budget(self):
        items=[dict(self.item,url=f'https://example.com/a{i}',title='Заголовок '*400,source_id=str(i),stream='life') for i in range(6)]
        def reader(url):
            s=self.read(url);s['text']='Text '*2500;s['links']=[{'url':'https://example.org/'+str(i)+'a'*1150,'title':'Title'*40} for i in range(12)];return s
        model=SequenceModel([{'selected_url':None,'reason':'Не выбран'}])
        result=self.service(model,reader=reader,discoverer=lambda f:{'candidates':items,'coverage':[],'checked_at':'2026-11-24T10:00:00+00:00'}).run('2026-11-24','r')
        self.assertEqual(result['outcome'],'no_draft');self.assertLess(len(model.calls[0][1]['content']),66000)
class SelectionSchemaTests(unittest.TestCase):
    def test_category_enum_matches_store_categories(self):
        from studio.store import CATEGORIES
        self.assertEqual(set(daily.SELECTION_SCHEMA['properties']['category']['enum']),set(CATEGORIES))

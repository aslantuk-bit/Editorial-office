import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from studio.store import Store, Conflict
from studio.distribution import Distribution
from studio.native import NativeClient, request
from studio.delivery import DeliveryRejected
from tests import test_distribution as fixture
DUE = fixture.DUE

MESSAGE = 'Telegram не принял оформление текста. Уберите оформление в версии и одобрите заново.'

class FormatVariants(unittest.TestCase):
    setUp = fixture.DistributionTests.setUp
    variant = fixture.DistributionTests.variant
    approved = fixture.DistributionTests.approved
    schedule = fixture.DistributionTests.schedule

    def formatted(self):
        m = self.db.revise(self.material['id'], self.material['revision'], {'body':'## Тема\n\n**Текст** [сайт](https://example.kz)'})
        m = self.db.save_result(m['id'],m['revision'],{}, {'status':'ready_for_review','findings':[]})
        with patch('studio.store.now',return_value='2026-11-23T04:00:00+00:00'):
            self.material = self.db.review(m['id'],m['revision'],'approve')

    def test_new_telegram_variant_is_markdown(self):
        self.formatted();v=self.variant('ru','telegram')
        self.assertEqual(v['format'],'markdown');self.assertEqual(v['content'],self.material['body'])
        v=self.service.edit_variant(v['id'],v['revision'],'**Другой**')
        self.assertEqual(self.service.approve_variant(v['id'],v['revision'])['format'],'markdown')

    def test_new_linkedin_variant_is_plain_without_markup(self):
        self.formatted();v=self.variant('ru','linkedin')
        self.assertEqual(v['format'],'plain');self.assertEqual(v['content'],'Тема\n\nТекст сайт (https://example.kz)')

    def test_delivery_copies_format_and_passes_it(self):
        seen=[];post=self.connection.create_post
        def capture(*args,**kwargs):seen.append(kwargs.pop('text_format',None));return post(*args,**kwargs)
        self.connection.create_post=capture
        v=self.approved();d=self.schedule(v)
        self.assertEqual(d['format'],'markdown')
        self.service.process_due(DUE);self.assertEqual(seen,['markdown'])

    def test_changed_delivery_format_blocks_dispatch(self):
        v=self.approved();d=self.schedule(v)
        with self.db.connect() as con:con.execute("UPDATE publication_deliveries SET format='plain' WHERE id=?",(d['id'],))
        self.assertEqual(self.service.process_due(DUE)[0]['status'],'blocked');self.assertEqual(self.connection.posts,[])

    def test_format_is_checked_again_at_last_network_guard(self):
        from contextlib import nullcontext
        v=self.approved();d=self.schedule(v);post=self.connection.create_post
        self.connection.write_guard=nullcontext
        def guarded(*args,**kwargs):
            with self.db.connect() as con:
                con.execute("UPDATE publication_deliveries SET format='plain' WHERE id=?",(d['id'],))
            with self.connection.write_guard():
                return post(*args,**kwargs)
        self.connection.create_post=guarded
        self.assertEqual(self.service.process_due(DUE)[0]['status'],'failed')
        self.assertEqual(self.connection.posts,[])

    def test_format_error_preserves_only_fixed_safe_message(self):
        v=self.approved();self.schedule(v);self.connection.reply=DeliveryRejected(MESSAGE)
        self.assertEqual(self.service.process_due(DUE)[0]['error'],MESSAGE)

    def test_api_preview_escapes_source_html_and_updates_after_patch(self):
        from studio.server import Application
        app=Application(self.db)
        self.addCleanup(app.executor.shutdown,wait=False);self.addCleanup(app.research_executor.shutdown,wait=False);self.addCleanup(app.projects.shutdown)
        v=self.variant();path='/api/variants/'+v['id']
        _,v=app.dispatch('PATCH',path,{'revision':v['revision'],'content':'**Текст** <script>bad</script>'})
        self.assertEqual(v['preview_html'],'<b>Текст</b> &lt;script&gt;bad&lt;/script&gt;')
        self.assertEqual(app.dispatch('GET',path,{})[1]['preview_html'],v['preview_html'])

class LegacyFormat(unittest.TestCase):
    def test_old_variant_rows_default_plain_without_changing_approval(self):
        with tempfile.TemporaryDirectory() as directory:
            store=Store(Path(directory)/'legacy.db')
            with store.connect() as con:
                con.executescript('''CREATE TABLE publication_variants(id TEXT,revision INTEGER,material_id TEXT,source_revision INTEGER,language TEXT,platform TEXT,content TEXT,content_hash TEXT,status TEXT,approved_revision INTEGER,created_at TEXT,updated_at TEXT,PRIMARY KEY(id,revision));
                CREATE TABLE publication_deliveries(id TEXT PRIMARY KEY,variant_id TEXT,variant_revision INTEGER,material_id TEXT,source_revision INTEGER,platform TEXT,language TEXT,content TEXT,content_hash TEXT,target_id TEXT,scheduled_at TEXT,connection_revision TEXT,armed INTEGER,status TEXT,error TEXT,receipt TEXT,created_at TEXT,updated_at TEXT);''')
                con.execute('INSERT INTO publication_variants VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',('v',2,'m',3,'ru','telegram','**literal**','unchanged','approved',2,'date','date'))
                con.execute('INSERT INTO publication_deliveries VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',('d','v',2,'m',3,'telegram','ru','**literal**','unchanged','account',DUE,'connection',1,'queued',None,None,'date','date'))
            Distribution(store);Distribution(store)
            with store.connect() as con:
                self.assertEqual(con.execute('SELECT content,content_hash,status,approved_revision,format FROM publication_variants').fetchone(),('**literal**','unchanged','approved',2,'plain'))
                self.assertEqual(con.execute('SELECT content,content_hash,status,format FROM publication_deliveries').fetchone(),('**literal**','unchanged','queued','plain'))

class TelegramFormat(unittest.TestCase):
    def client(self, reply=None):
        calls=[]
        def transport(host,path,token,payload=None,write=False):
            calls.append(payload)
            if path.endswith('getMe'):return {'ok':True,'result':{'id':123,'is_bot':True}}
            if path.endswith('getChat'):return {'ok':True,'result':{'id':-100123,'type':'channel','title':'Канал'}}
            if path.endswith('getChatMember'):return {'ok':True,'result':{'status':'administrator','can_post_messages':True,'user':{'id':123}}}
            return reply or {'ok':True,'result':{'message_id':9,'chat':{'id':-100123}}}
        return NativeClient([{'id':'a','platform':'telegram','target':'-100123','verified':True,'token':'fake'}],transport=transport),calls

    def test_telegram_markdown_sent_as_html(self):
        c,calls=self.client();c.create_post('a','telegram','**Қазақ** & <b>',text_format='markdown')
        self.assertEqual(calls[-1]['text'],'<b>Қазақ</b> &amp; &lt;b&gt;');self.assertEqual(calls[-1]['parse_mode'],'HTML')

    def test_telegram_plain_sent_without_parse_mode(self):
        c,calls=self.client();c.create_post('a','telegram','**literal**')
        self.assertEqual(calls[-1]['text'],'**literal**');self.assertNotIn('parse_mode',calls[-1])

    def test_telegram_limit_counts_visible_text(self):
        c,calls=self.client();text='**a** '*1999+'**ab**'
        self.assertGreater(len(text),4096)
        c.create_post('a','telegram',text,text_format='markdown');self.assertEqual(calls[-1]['parse_mode'],'HTML')
        with self.assertRaises(DeliveryRejected):c.create_post('a','telegram','**'+('a'*4097)+'**',text_format='markdown')

    def test_telegram_entity_error_rejected(self):
        c,_=self.client({'ok':False,'description':"Bad Request: can't parse entities SECRET"})
        with self.assertRaisesRegex(DeliveryRejected,'^'+MESSAGE+'$'):c.create_post('a','telegram','**x**',text_format='markdown')

    def test_actual_http_400_entity_body_is_bounded_and_not_exposed(self):
        body=json.dumps({'ok':False,'description':"can't parse entities SECRET"}).encode()
        class Response:
            status=400;length=len(body)
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def read(self,n):return body[:n]
        class Connection:
            sock=None
            def __init__(self,*args,**kwargs):pass
            def connect(self):pass
            def request(self,*args,**kwargs):pass
            def getresponse(self):return Response()
            def close(self):pass
        with patch('studio.native.http.client.HTTPSConnection',Connection):
            with self.assertRaisesRegex(DeliveryRejected,'^'+MESSAGE+'$'):request('api.telegram.org','/botFAKE/sendMessage','fake',{'text':'x'},True)

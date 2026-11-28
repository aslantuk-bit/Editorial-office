import json,tempfile,unittest
from pathlib import Path
from studio.store import Store
from studio.pipeline import Pipeline
from studio.evidence import check_evidence
from studio.export import export_markdown
from tests import test_evidence as fixtures
from tests.test_pipeline import FakeModel
from studio.demo import create_demo

KK="Қазақша нұсқа: құқық, өмір және технологиялар. Ә, Ғ, Қ, Ң, Ө, Ұ, Ү, Һ, І."
class KazakhTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)/'db';self.store=Store(self.path)
    def tearDown(self):self.tmp.cleanup()
    def test_kazakh_roundtrip_reopen_and_history(self):
        from studio.store import EDITABLE
        self.assertIn('kk_body',EDITABLE)
        m=self.store.create("Тақырып","technology","Русский")
        m=self.store.revise(m['id'],1,{'kk_body':KK,'en_body':'English'})
        reopened=Store(self.path)
        self.assertEqual(reopened.get(m['id'])['kk_body'],KK)
        self.assertEqual(reopened.history(m['id'])[-1]['snapshot']['kk_body'],KK)
    def test_missing_kazakh_blocks_readiness(self):
        material=fixtures.EvidenceTests().material()
        material.pop('kk_body',None)
        self.assertEqual(check_evidence(material)['status'],'blocked')
    def test_export_contains_kazakh(self):
        material=fixtures.EvidenceTests().material()
        material.update(title='Тақырып',category='technology',revision=1,status='draft',kk_body=KK)
        output=export_markdown(material,[])
        self.assertIn('## Қазақша',output);self.assertIn(KK,output)
    def test_legacy_approval_requires_new_language_review(self):
        m=self.store.create('Старый материал','life','Старый русский текст')
        legacy=dict(m,status='approved',approved_revision=1,en_body='English')
        legacy.pop('kk_body',None)
        with self.store.connect() as con:
            con.execute('UPDATE materials SET data=? WHERE id=?',(json.dumps(legacy),m['id']))
        reopened=Store(self.path);updated=reopened.get(m['id'])
        self.assertEqual(updated['body'],legacy['body']);self.assertEqual(updated['en_body'],'English')
        self.assertEqual(updated.get('kk_body'),'')
        self.assertEqual(updated['status'],'draft');self.assertIsNone(updated['approved_revision'])
        self.assertGreater(updated['revision'],m['revision'])
    def test_prepare_requires_kazakh_before_replacing_existing_text(self):
        m=self.store.create('Тема','life','Оригинал')
        m=self.store.revise(m['id'],1,{'sources':[{'id':'s','text':'Учебный источник подтверждает передачу кода.'}]})
        response={'title':'Тема','body':'Новый текст','en_body':'New text','angle':'Угол','claims':[],'notes':''}
        with self.assertRaises(ValueError):Pipeline(self.store,FakeModel(response)).run(m['id'],m['revision'],'prepare')
        self.assertEqual(self.store.get(m['id'])['body'],'Оригинал')
    def test_prepare_and_audit_include_all_three_versions(self):
        data=fixtures.EvidenceTests().material()
        m=self.store.create('Тема','life')
        m=self.store.revise(m['id'],1,{'sources':data['sources']})
        class ThreeLanguageModel:
            calls=[]
            def complete(self,messages,schema=None):
                self.calls.append(messages)
                if len(self.calls)==1:
                    return dict(title='Тема',body=data['body'],kk_body=KK,en_body=data['en_body'],angle='Угол',claims=data['claims'],notes='')
                return {'verdicts':[{'id':'c1','verdict':'supported'}],'notes':'Учебная проверка трёх языков','omissions':[]}
        model=ThreeLanguageModel()
        result=Pipeline(self.store,model).run(m['id'],m['revision'],'prepare')
        self.assertEqual(result['kk_body'],KK)
        self.assertEqual(result['status'],'ready_for_review')
        self.assertIn('kk_body',model.calls[1][1]['content'])
    def test_kazakh_edit_resets_approval(self):
        data=fixtures.EvidenceTests().material()
        m=self.store.create('Тема','life')
        m=self.store.revise(m['id'],1,{k:data[k] for k in ('body','kk_body','en_body','sources','claims')})
        m=Pipeline(self.store,None).run(m['id'],m['revision'],'human_check')
        m=self.store.review(m['id'],m['revision'],'approve')
        updated=self.store.revise(m['id'],m['revision'],{'kk_body':KK})
        self.assertEqual(updated['status'],'draft');self.assertIsNone(updated['approved_revision'])
        self.assertEqual(updated['body'],data['body']);self.assertEqual(updated['en_body'],data['en_body'])
    def test_translation_problem_blocks_audit(self):
        data=fixtures.EvidenceTests().material()
        m=self.store.create('Тема','life')
        m=self.store.revise(m['id'],1,{k:data[k] for k in ('body','kk_body','en_body','sources','claims')})
        model=FakeModel({'verdicts':[{'id':'c1','verdict':'supported'}],'notes':'Нужна сверка перевода','omissions':['В казахской версии изменён смысл условия']})
        checked=Pipeline(self.store,model).run(m['id'],m['revision'],'check')
        self.assertEqual(checked['status'],'blocked')
    def _make_legacy_demo(self):
        m=create_demo(self.store);m.pop('kk_body')
        with self.store.connect() as con:con.execute('UPDATE materials SET data=? WHERE id=?',(json.dumps(m),m['id']))
        return m
    def test_demo_does_not_reopen_rejected_legacy_material(self):
        m=self._make_legacy_demo()
        m=self.store.review(m['id'],m['revision'],'reject','Не использовать')
        # Simulate an old client that did not know the Kazakh field.
        m.pop('kk_body')
        with self.store.connect() as con:con.execute('UPDATE materials SET data=? WHERE id=?',(json.dumps(m),m['id']))
        self.assertEqual(create_demo(self.store)['status'],'rejected')
    def test_demo_does_not_repopulate_intentionally_cleared_kazakh(self):
        m=create_demo(self.store)
        m=self.store.revise(m['id'],m['revision'],{'kk_body':''})
        self.assertEqual(create_demo(self.store)['kk_body'],'')
    def test_demo_does_not_upgrade_changed_legacy_evidence(self):
        m=self._make_legacy_demo();m['sources'][0]['text']='Изменённый автором источник'
        with self.store.connect() as con:con.execute('UPDATE materials SET data=? WHERE id=?',(json.dumps(m),m['id']))
        self.assertEqual(create_demo(self.store)['kk_body'],'')
    def test_original_legacy_demo_gets_kazakh_only_once(self):
        from studio.demo import DEMO_KK
        self._make_legacy_demo()
        m=create_demo(self.store)
        self.assertEqual(m['kk_body'],DEMO_KK)
        self.assertEqual(create_demo(self.store)['revision'],m['revision'])


import unittest,tempfile,json
from pathlib import Path
from studio import server,decisions
from studio.store import Store
class APITests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(hasattr(server,"Application"),"Local API missing")
        self.tmp=tempfile.TemporaryDirectory();self.store=Store(Path(self.tmp.name)/"db")
        self.app=server.Application(self.store)
    def tearDown(self):
        if hasattr(self,"tmp"): self.tmp.cleanup()
    def test_unknown_route_is_404(self):
        status,_=self.app.dispatch("GET","/api/unknown",{})
        self.assertEqual(status,404)
    def test_stale_edit_is_409(self):
        m=self.store.create("Тема","life")
        status,_=self.app.dispatch("PATCH","/api/materials/"+m["id"],{"revision":0,"changes":{"body":"Изменение"}})
        self.assertEqual(status,409)
    def test_unready_approval_is_422(self):
        m=self.store.create("Тема","life")
        status,_=self.app.dispatch("POST","/api/materials/"+m["id"]+"/review",{"revision":1,"action":"approve"})
        self.assertEqual(status,422)
    def test_config_does_not_return_secrets(self):
        self.store.set_setting("model",{"base_url":"http://127.0.0.1:1234/v1","model":"m","api_key":"PRIVATE","key_env":"EDITORIAL_MODEL_KEY"})
        status,result=self.app.dispatch("GET","/api/config",{})
        self.assertEqual(status,200);self.assertNotIn("PRIVATE",json.dumps(result))
    def test_invalid_material_is_422(self):
        self.assertEqual(self.app.dispatch("POST","/api/materials",{"title":"","category":"bad"})[0],422)
    def test_source_schema_rejects_malformed_entries(self):
        m=self.store.create("Тема","life")
        status,_=self.app.dispatch("PATCH","/api/materials/"+m["id"],{"revision":1,"changes":{"sources":[{"id":"x","text":42}]}})
        self.assertEqual(status,422)
    def test_web_origin_and_request_size(self):
        self.assertFalse(server.allowed_origin("https://evil.example","127.0.0.1:6420"))
        self.assertTrue(server.allowed_origin("http://127.0.0.1:6420","127.0.0.1:6420"))
        self.assertFalse(server.valid_length("99999999"))
        self.assertFalse(server.valid_length("-1"))
    def test_cloud_request_requires_explicit_consent(self):
        p=self.app.profiles.save({'name':'Cloud','base_url':'https://example.com/v1','model':'m','kind':'cloud'})
        self.store.set_setting('roles',{'prepare':p['id'],'review':p['id']})
        m=self.store.create('Тема','life')
        status,result=self.app.dispatch('POST','/api/materials/'+m['id']+'/jobs',{'revision':1,'task':'prepare'})
        self.assertEqual(status,422)
        self.assertIn('подтверждения',result['error'])


    def blocked_material(self):
        m=self.store.create('Тема','life','Мы считаем, что закон плох.')
        claim={'id':'c','text':'Закон плох','kind':'opinion','central':True,'evidence':[],'verdict':'unchecked'}
        return self.store.revise(m['id'],m['revision'],{'kk_body':'Қ','en_body':'E','claims':[claim]})
    def test_resolve_route_returns_items(self):
        m=self.blocked_material()
        _,view=self.app.dispatch('GET','/api/materials/'+m['id'],{})
        self.assertEqual([i['id'] for i in view['decision_items']],['claim:c'])
        status,result=self.app.dispatch('POST','/api/materials/'+m['id']+'/resolve',{'revision':m['revision'],'item':'claim:c','action':'opinion'})
        self.assertEqual(status,200);self.assertEqual(result['decision_items'],[])
        self.assertEqual(result['claims'][0]['verdict'],'human_confirmed')
        status,_=self.app.dispatch('POST','/api/materials/'+m['id']+'/resolve',{'revision':m['revision'],'item':'claim:c','action':'opinion'})
        self.assertEqual(status,409)
        status,_=self.app.dispatch('POST','/api/materials/'+m['id']+'/resolve',{'revision':result['revision'],'item':'claim:c','action':'bogus'})
        self.assertEqual(status,422)
    def test_resolve_rejected_while_job_running(self):
        m=self.blocked_material()
        self.store.job('j1',{'id':'j1','material_id':m['id'],'status':'running'})
        status,result=self.app.dispatch('POST','/api/materials/'+m['id']+'/resolve',{'revision':m['revision'],'item':'claim:c','action':'opinion'})
        self.assertEqual((status,result['error']),(409,'Дождитесь окончания работы модели'))
        self.assertEqual(self.store.get(m['id'])['revision'],m['revision'])
        for task,extra in (('check',{}),('research',{'item':'claim:c'})):
            status,result=self.app.dispatch('POST','/api/materials/'+m['id']+'/jobs',{'revision':m['revision'],'task':task,**extra})
            self.assertEqual((status,result['error']),(409,'Дождитесь окончания работы модели'))
        self.store.job('j1',{'id':'j1','material_id':m['id'],'status':'done'})
        status,_=self.app.dispatch('POST','/api/materials/'+m['id']+'/resolve',{'revision':m['revision'],'item':'claim:c','action':'opinion'})
        self.assertEqual(status,200)
    def test_resolve_refused_on_approved_material(self):
        m=self.blocked_material()
        m=self.store.resolve(m['id'],m['revision'],'claim:c','opinion')
        m=self.store.review(m['id'],m['revision'],'approve','')
        status,result=self.app.dispatch('POST','/api/materials/'+m['id']+'/resolve',{'revision':m['revision'],'item':'claim:c','action':'opinion'})
        self.assertEqual((status,result['error']),(422,'Материал одобрен. Чтобы изменить решения, верните его на доработку.'))
        self.assertEqual(self.store.get(m['id'])['revision'],m['revision'])
    def test_patch_and_review_return_decision_items(self):
        m=self.blocked_material()
        status,result=self.app.dispatch('PATCH','/api/materials/'+m['id'],{'revision':m['revision'],'changes':{'notes':'n'}})
        self.assertEqual(status,200);self.assertEqual([i['id'] for i in result['decision_items']],['claim:c'])
        status,result=self.app.dispatch('POST','/api/materials/'+m['id']+'/review',{'revision':result['revision'],'action':'defer'})
        self.assertEqual(status,200);self.assertEqual([i['id'] for i in result['decision_items']],['claim:c'])
    def test_malformed_report_does_not_break_the_list(self):
        m=self.blocked_material()
        self.store._change(m['id'],m['revision'],lambda _c,x:x.update(report={'findings':'x','remarks':['x',1]}),'edited')
        with self.assertRaises(Exception):decisions.open_items(self.store.get(m['id']))
        status,rows=self.app.dispatch('GET','/api/materials',{})
        self.assertEqual(status,200);self.assertEqual(rows[0]['decision_items'],[])
    def test_demoted_source_loses_found_by_and_primary(self):
        m=self.store.create('Тема','life')
        source={'id':'s','title':'t','text':'x','url':'https://a.example/x','receipt':'bad','provenance':'direct','read_status':'read','authority':'primary','found_by':'search'}
        self.app.normalize_sources([source],m)
        self.assertEqual((source['provenance'],source['authority']),('user','unclassified'))
        self.assertNotIn('found_by',source);self.assertNotIn('receipt',source)
        own={'id':'u','title':'t','text':'x','provenance':'user','read_status':'supplied','authority':'primary'}
        self.app.normalize_sources([own],m);self.assertEqual(own['authority'],'primary')
    def test_research_job_requires_claim_or_remark_item(self):
        m=self.blocked_material()
        for item in (None,'translations','claim'):
            status,_=self.app.dispatch('POST','/api/materials/'+m['id']+'/jobs',{'revision':m['revision'],'task':'research','item':item})
            self.assertEqual(status,422)
    def test_material_view_has_decision_items(self):
        m=self.blocked_material()
        _,view=self.app.dispatch('GET','/api/materials/'+m['id'],{})
        self.assertEqual(view['decision_items'][0]['kind'],'opinion_claim')
        self.assertEqual(view['decision_items'][0]['actions'],['opinion'])
    def test_approve_blocked_by_unresolved_remark(self):
        m=self.blocked_material()
        m=self.store.resolve(m['id'],m['revision'],'claim:c','opinion')
        remark={'id':'r1','type':'fact','language':'ru','phrase':'закон плох','problem':'Нет источника','suggestion':[],'replaceable':False,'resolved':None}
        m=self.store.save_result(m['id'],m['revision'],{},{'status':'ready_for_review','findings':[],'remarks':[remark]})
        status,result=self.app.dispatch('POST','/api/materials/'+m['id']+'/review',{'revision':m['revision'],'action':'approve'})
        self.assertEqual(status,422);self.assertIn('Что решить',result['error'])
        m=self.store.resolve(m['id'],m['revision'],'remark:r1','opinion')
        status,_=self.app.dispatch('POST','/api/materials/'+m['id']+'/review',{'revision':m['revision'],'action':'approve'})
        self.assertEqual(status,200)
    def test_library_prepare_and_research_search_with_the_search_model(self):
        from types import SimpleNamespace
        m=self.store.create('Тема','life','Текст автора.');m=self.store.revise(m['id'],m['revision'],{'sources':[{'id':'s','url':'https://example.org/a','text':'Текст источника.'}]})
        seen=[]
        class FakePipeline:
            def __init__(self,store,provider,reviewer,progress=None,research=None,library=False):seen.append((provider,reviewer,research))
            def run(self,id,revision,task):return {'revision':revision}
        class FakeResearch:
            def __init__(self,reader,signer,progress=None,searcher=None):self.searcher=searcher;seen.append(('research',searcher))
            def find_more(self,store,material,model,item,revision=None):seen.append(('find_more',model));return {'revision':material['revision']}
        writer,finder=SimpleNamespace(config={}),SimpleNamespace(config={})
        self.app.model_pair=lambda *a,**k:(writer,writer);self.app.search_model=lambda *a,**k:finder
        for name,fake in (('Pipeline',FakePipeline),('LibraryResearch',FakeResearch)):
            original=getattr(server,name);setattr(server,name,fake);self.addCleanup(setattr,server,name,original)
        status,job=self.app.dispatch('POST','/api/materials/'+m['id']+'/jobs',{'revision':m['revision'],'task':'prepare'})
        self.assertEqual(status,202,job);self.app.executor.submit(lambda:None).result()
        self.assertEqual(self.store.job(job['id'])['status'],'done')
        self.assertEqual(seen[:2],[('research',finder),(writer,writer,seen[1][2])]);self.assertIs(seen[1][2].searcher,finder)
        seen.clear();m=self.store.get(m['id'])
        status,job=self.app.dispatch('POST','/api/materials/'+m['id']+'/jobs',{'revision':m['revision'],'task':'research','item':'claim:c1'})
        self.assertEqual(status,202,job);self.app.executor.submit(lambda:None).result()
        self.assertEqual(self.store.job(job['id'])['status'],'done',self.store.job(job['id']))
        self.assertEqual(seen,[('research',finder),('find_more',writer),(writer,writer,None)])
    def test_job_progress_message_recorded(self):
        m=self.store.create('Тема','life','Текст автора.')
        seen={}
        class FakePipeline:
            def __init__(self,store,provider,reviewer,progress=None,research=None,library=False):
                seen['research']=research;seen['library']=library;self.progress=progress
            def run(self,id,revision,task):
                self.progress('research','Ищем первоисточники в интернете')
                return {'revision':revision+1}
        self.app.model_pair=lambda *a,**k:(None,None);self.app.search_model=lambda *a,**k:None
        original=server.Pipeline;server.Pipeline=FakePipeline
        self.addCleanup(setattr,server,'Pipeline',original)
        status,job=self.app.dispatch('POST','/api/materials/'+m['id']+'/jobs',{'revision':m['revision'],'task':'prepare'})
        self.assertEqual(status,202)
        self.app.executor.submit(lambda:None).result()
        saved=self.store.job(job['id'])
        self.assertEqual((saved['status'],saved['stage'],saved['message']),('done','research','Ищем первоисточники в интернете'))
        self.assertIn('updated_at',saved);self.assertIsNotNone(seen['research']);self.assertTrue(seen['library'])

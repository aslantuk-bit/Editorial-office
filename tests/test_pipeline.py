import tempfile, unittest
from pathlib import Path
from studio.store import Store, Conflict
from studio import pipeline, model

class FakeModel:
    def __init__(self,result): self.result=result;self.calls=0
    def complete(self,messages,schema=None):
        self.calls+=1
        if isinstance(self.result,Exception): raise self.result
        return self.result

class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(hasattr(pipeline,"Pipeline"),"Draft pipeline missing")
        self.tmp=tempfile.TemporaryDirectory();self.store=Store(Path(self.tmp.name)/"db")
    def tearDown(self):
        if hasattr(self,"tmp"): self.tmp.cleanup()
    def seed(self):
        m=self.store.create("Учебный материал","technology","Существующий текст")
        return self.store.revise(m["id"],1,{"kk_body":"Оқу мысалы","sources":[{"id":"s","title":"Учебный источник","text":"Учебный договор предусматривает передачу исходного кода.","provenance":"synthetic","read_status":"supplied","authority":"primary"}]})
    def test_no_source_blocks_before_model_call(self):
        m=self.store.create("Тема","life");provider=FakeModel({})
        with self.assertRaises(ValueError): pipeline.Pipeline(self.store,provider).run(m["id"],1,"prepare")
        self.assertEqual(provider.calls,0)
    def test_invalid_output_preserves_user_text(self):
        m=self.seed();provider=FakeModel({"body":123})
        with self.assertRaises(ValueError): pipeline.Pipeline(self.store,provider).run(m["id"],m["revision"],"prepare")
        self.assertEqual(self.store.get(m["id"])["body"],"Существующий текст")
    def test_stale_model_result_is_rejected(self):
        m=self.seed();store=self.store
        class SlowModel:
            def complete(self,messages,schema=None):
                store.revise(m["id"],m["revision"],{"body":"Новая правка"})
                return {"title":"Тема","body":"Черновик","kk_body":"Жоба","en_body":"Draft","angle":"Угол","claims":[],"notes":""}
        with self.assertRaises(Conflict): pipeline.Pipeline(store,SlowModel()).run(m["id"],m["revision"],"prepare")
        self.assertEqual(store.get(m["id"])["body"],"Новая правка")
    def test_unsupported_central_claim_blocks_readiness(self):
        m=self.seed()
        m=self.store.revise(m["id"],m["revision"],{"en_body":"English text","claims":[{"id":"c","text":"Утверждение","kind":"fact","central":True,"evidence":[{"source_id":"s","quote":"передачу исходного кода","role":"support"}]}]})
        result=pipeline.Pipeline(self.store,FakeModel({"verdicts":[{"id":"c","verdict":"unsupported"}],"notes":"Не следует из источника","omissions":[]})).run(m["id"],m["revision"],"check")
        self.assertEqual(result["status"],"blocked")
    def test_explicit_human_check_can_approve_evidence_without_model(self):
        m=self.seed()
        m=self.store.revise(m["id"],m["revision"],{"en_body":"English text","claims":[{"id":"c","text":"Предусмотрена передача кода","kind":"fact","central":True,"evidence":[{"source_id":"s","quote":"передачу исходного кода","role":"support"}]}]})
        result=pipeline.Pipeline(self.store,FakeModel({})).run(m["id"],m["revision"],"human_check")
        self.assertEqual(result["status"],"ready_for_review")
        self.assertIn("Автор",result["report"]["method"])
    def test_external_model_requires_explicit_opt_in(self):
        with self.assertRaises(ValueError): model.Model({"base_url":"https://api.example.com/v1","model":"x","allow_external":False})
    def test_missing_model_address_has_actionable_error(self):
        with self.assertRaisesRegex(ValueError,"адрес"):
            model.Model({"base_url":"","model":""})
    def test_author_post_without_central_claim_gets_one(self):
        m=self.seed();result={"title":"Другой","body":"Другой текст","kk_body":"Мәтін","en_body":"Text","angle":"","notes":"",
            "claims":[{"id":"f","text":"Факт","kind":"fact","central":False,"evidence":[]},{"id":"o","text":"Мнение","kind":"opinion","central":False,"evidence":[]}]}
        class Seq:
            def __init__(self):self.n=0
            def complete(self,messages,schema=None):
                self.n+=1
                if self.n==1:return result
                return {"verdicts":[{"id":"f","verdict":"uncertain"}],"notes":"","remarks":[],"sources":[]}
        pipeline.Pipeline(self.store,Seq(),library=True).run(m["id"],m["revision"],"prepare")
        out=self.store.get(m["id"])
        self.assertEqual([c["central"] for c in out["claims"]],[False,True])
        self.assertEqual((out["body"],out["title"]),("Существующий текст","Учебный материал"))

    def test_project_text_rule_voices_the_author_and_picks_a_central_opinion(self):
        m=self.store.create("Проект","life","");m=self.store.revise(m["id"],m["revision"],{"sources":[{"id":"s","url":"https://example.org/a","text":"Статья 15. Вред возмещается государством."}]})
        result={"title":"Т","body":"Я считаю, что норма работает плохо.","kk_body":"М","en_body":"T","angle":"","notes":"",
            "claims":[{"id":"o","text":"Норма работает плохо","kind":"opinion","central":False,"evidence":[]}]}
        model=RecordingFake(result,{"verdicts":[],"notes":"","remarks":[],"sources":[]})
        pipeline.Pipeline(self.store,model,model,library=True,author_instructions="Норма реализована не полностью.").run(m["id"],m["revision"],"prepare")
        system,prompt=model.messages[0][0]["content"],model.messages[0][1]["content"]
        self.assertIn(pipeline.PROJECT_TEXT_RULE,prompt);self.assertNotIn(pipeline.AUTHOR_TEXT_RULE,prompt)
        self.assertIn("СООБРАЖЕНИЯ АВТОРА — его позиция",system);self.assertNotIn("не считай их доказанными",system)
        self.assertEqual([c["central"] for c in self.store.get(m["id"])["claims"]],[True])
    def test_legacy_project_keeps_the_old_direction(self):
        m=self.store.create("Проект","life","");m=self.store.revise(m["id"],m["revision"],{"sources":[{"id":"s","url":"https://example.org/a","text":"Статья 15. Вред возмещается государством."}]})
        model=RecordingFake({"title":"Т","body":"Б","kk_body":"М","en_body":"T","angle":"","notes":"","claims":[]},{"verdicts":[],"notes":"","omissions":[]})
        pipeline.Pipeline(self.store,model,model,author_instructions="Тезис.").run(m["id"],m["revision"],"prepare")
        self.assertIn("не считай их доказанными",model.messages[0][0]["content"]);self.assertNotIn(pipeline.PROJECT_TEXT_RULE,model.messages[0][1]["content"])

BODY="Мы считаем, что закон плох. Договор предусматривает передачу исходного кода."
SRC_TEXT="Статья 5. Договор предусматривает передачу исходного кода заказчику."
IDENT="Статья 5. Договор предусматривает"


class RecordingFake(FakeModel):
    def __init__(self,*results):
        super().__init__(None);self.queue=list(results);self.messages=[]
    def complete(self,messages,schema=None):
        self.messages.append(messages);self.calls+=1
        return self.queue.pop(0) if len(self.queue)>1 else self.queue[0]


class ReviewRemarksTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.store=Store(Path(self.tmp.name)/"db")
    def build(self,claims=None,sources=None):
        m=self.store.create("Тема","technology",BODY)
        sources=sources if sources is not None else [
            {"id":"s1","title":"Акт","text":SRC_TEXT,"provenance":"direct","read_status":"read","authority":"secondary"},
            {"id":"s2","title":"Свой","text":SRC_TEXT,"provenance":"synthetic","read_status":"supplied","authority":"secondary"}]
        claims=claims if claims is not None else [
            {"id":"c","text":"Передача кода","kind":"fact","central":True,"evidence":[{"source_id":"s1","quote":"передачу исходного кода","role":"support"}]},
            {"id":"o","text":"Закон плох","kind":"opinion","central":False,"evidence":[]}]
        m=self.store.revise(m["id"],1,{"kk_body":"Қазақша","en_body":"English","claims":claims,"sources":sources})
        return m
    def review(self,**over):
        r={"verdicts":[{"id":"c","verdict":"supported"}],"notes":"",
           "remarks":[{"type":"fact","language":"ru","phrase":"Мы считаем, что закон плох","problem":"Оценка","suggestion":[]}],
           "sources":[{"id":"s1","authority":"primary","document_type":"act","identity_quote":IDENT,"reason":"Текст акта"},
                      {"id":"s2","authority":"primary","document_type":"act","identity_quote":IDENT,"reason":"Текст акта"}]}
        r.update(over);return r
    def check(self,m,result):
        return pipeline.Pipeline(self.store,FakeModel(result),library=True).run(m["id"],m["revision"],"check")
    def test_review_new_path_stores_remarks_and_classifies_direct_sources(self):
        m=self.build();out=self.check(m,self.review())
        saved=self.store.get(m["id"])
        auth={s["id"]:s["authority"] for s in saved["sources"]}
        self.assertEqual(auth,{"s1":"primary","s2":"secondary"})
        self.assertEqual(saved["report"]["remarks"][0]["id"],"r1")
        self.assertEqual(saved["report"]["remarks"][0]["type"],"fact")
        self.assertEqual(out["status"],"blocked")
        self.assertNotIn("review_uncertainty",[f["code"] for f in saved["report"]["findings"]])
    def test_review_new_path_skips_opinion_verdicts(self):
        m=self.build()
        self.check(m,self.review(remarks=[]))
        saved=self.store.get(m["id"])
        self.assertEqual({c["id"]:c["verdict"] for c in saved["claims"]}["c"],"supported")
        self.check(self.store.get(m["id"]),self.review(verdicts=[{"id":"c","verdict":"supported"},{"id":"o","verdict":"supported"}],remarks=[]))
        saved=self.store.get(m["id"])
        self.assertEqual({c["id"]:c["verdict"] for c in saved["claims"]}["c"],"supported")
        self.assertNotEqual({c["id"]:c["verdict"] for c in saved["claims"]}["o"],"supported")
        with self.assertRaises(ValueError):
            self.check(self.store.get(m["id"]),self.review(verdicts=[],remarks=[]))
    def test_review_reapplies_author_decisions(self):
        m=self.build()
        decision={"type":"fact","language":"ru","phrase":"Мы считаем, что закон плох","action":"opinion"}
        m=self.store._change(m["id"],m["revision"],lambda _c,x:x["author_decisions"].append(decision),"resolved")
        self.check(m,self.review())
        self.assertEqual(self.store.get(m["id"])["report"]["remarks"][0]["resolved"],"opinion")
    def test_review_bad_source_rows_keep_authority(self):
        for rows in ([],[{"id":"s1","authority":"primary","document_type":"act","identity_quote":IDENT,"reason":"x"}],
                     [{"id":"s1","authority":"primary","document_type":"act","identity_quote":IDENT,"reason":"x"},
                      {"id":"zz","authority":"primary","document_type":"act","identity_quote":IDENT,"reason":"x"}]):
            with self.subTest(rows=rows):
                m=self.store.create("Тема","technology",BODY)
                m=self.store.revise(m["id"],m["revision"],{"kk_body":"Қ","en_body":"E","claims":[],"sources":[
                    {"id":"s1","title":"Акт","text":SRC_TEXT,"provenance":"direct","read_status":"read","authority":"secondary"},
                    {"id":"s2","title":"Свой","text":SRC_TEXT,"provenance":"synthetic","read_status":"supplied","authority":"secondary"}]})
                self.check(m,self.review(verdicts=[],remarks=[],sources=rows))
                saved=self.store.get(m["id"])
                self.assertEqual([s["authority"] for s in saved["sources"]],["secondary","secondary"])
                self.assertIn("классификац",saved["report"]["review_notes"])
    def test_legacy_omissions_path_unchanged(self):
        m=self.build(claims=[{"id":"c","text":"Передача кода","kind":"fact","central":True,"evidence":[{"source_id":"s1","quote":"передачу исходного кода","role":"support"}]}])
        out=self.check(m,{"verdicts":[{"id":"c","verdict":"supported"}],"notes":"","omissions":["RU: фраза"]})
        codes=[f["code"] for f in out["report"]["findings"]]
        self.assertIn("omissions",codes)
        self.assertNotIn("remarks",out["report"])
        self.assertEqual([s["authority"] for s in self.store.get(m["id"])["sources"]],["secondary","secondary"])
    def test_primary_without_identity_quote_in_text_becomes_unclassified(self):
        m=self.build()
        rows=[{"id":"s1","authority":"primary","document_type":"act","identity_quote":"такой фразы в тексте нет","reason":"Текст акта"},
              {"id":"s2","authority":"primary","document_type":"act","identity_quote":IDENT,"reason":"Текст акта"}]
        self.check(m,self.review(remarks=[],sources=rows))
        saved=self.store.get(m["id"])
        self.assertEqual({s["id"]:s["authority"] for s in saved["sources"]},{"s1":"unclassified","s2":"secondary"})
        self.assertTrue(saved["report"]["review_notes"].strip())
    def test_prepare_prompt_requires_full_translation_and_opinion_claims(self):
        m=self.build(claims=[],sources=[{"id":"s1","title":"Акт","text":SRC_TEXT,"provenance":"direct","read_status":"read","authority":"secondary"}])
        draft={"title":"x","body":"x","kk_body":"Қ","en_body":"E","angle":"","notes":"","claims":[]}
        fake=RecordingFake(draft,{"verdicts":[],"notes":"","remarks":[],"sources":[]})
        pipeline.Pipeline(self.store,fake,library=True).run(m["id"],m["revision"],"prepare")
        user=fake.messages[0][1]["content"]
        for part in ("полный точный перевод","opinion","evidence пустой","kk_body","en_body"):
            self.assertIn(part,user)
        self.assertIn("remarks",fake.messages[1][1]["content"])
    def test_prepare_calls_research_hook_first(self):
        m=self.build(claims=[])
        seen=[]
        class Hook:
            def before_prepare(inner,store,material,model):
                seen.append(material["revision"]);return store.revise(material["id"],material["revision"],{"notes":"hooked"})
        draft={"title":"x","body":"x","kk_body":"Қ","en_body":"E","angle":"","notes":"","claims":[]}
        fake=RecordingFake(draft,{"verdicts":[],"notes":"","remarks":[],"sources":[]})
        pipeline.Pipeline(self.store,fake,research=Hook(),library=True).run(m["id"],m["revision"],"prepare")
        self.assertEqual(seen,[m["revision"]])
        self.assertIn("hooked",self.store.get(m["id"])["notes"])


class CheckPacketTrimTests(unittest.TestCase):
    setUp=ReviewRemarksTests.setUp;review=ReviewRemarksTests.review;check=ReviewRemarksTests.check
    def big(self,search_text=7000):
        body="Слово. "*930
        def src(i,found=None,n=7000,prov="user"):
            d={"id":i,"title":"t","text":"ы"*n,"provenance":prov,"read_status":"supplied","authority":"unclassified"}
            if found:d["found_by"]=found
            return d
        sources=[src("s1",n=12000),src("s2",n=12000),src("s3",n=12000),src("s4","search"),src("s5","search")]
        claims=[{"id":"c","text":"Передача","kind":"fact","central":True,"evidence":[{"source_id":"s5","quote":"ы","role":"support"}]}]
        m=self.store.create("Тема","technology",body)
        return self.store.revise(m["id"],1,{"kk_body":body,"en_body":body,"claims":claims,"sources":sources})
    def test_check_packet_over_limit_drops_uncited_found_sources(self):
        m=self.big();self.assertGreater(len(pipeline.model_packet(m)),64000)
        review=self.review(sources=[{"id":i,"authority":"unclassified","document_type":"other","identity_quote":"","reason":"x"} for i in ("s1","s2","s3","s5")])
        self.check(m,review)
        saved=self.store.get(m["id"])
        self.assertEqual([s["id"] for s in saved["sources"]],["s1","s2","s3","s5"])
        self.assertIn(pipeline.TRIM_NOTE,saved["notes"])
    def test_trim_counts_the_note_it_adds(self):
        src=lambda i,n,found=None:{**{"id":i,"title":"t","text":"ы"*n,"provenance":"user","read_status":"supplied","authority":"unclassified"},**({"found_by":found} if found else {})}
        claims=[{"id":"c","text":"Т","kind":"fact","central":True,"evidence":[{"source_id":"s1","quote":"ы","role":"support"}]}]
        m=self.store.create("Тема","technology","Текст автора.")
        m=self.store.revise(m["id"],1,{"claims":claims,"sources":[src("s1",50000),src("s4",10,"search"),src("s6",5000,"search")]})
        # Size s4 so that the packet without s6 and without the note is 30 characters under the limit.
        n=10+(pipeline.PACKET_LIMIT-30)-len(pipeline.model_packet({**m,"sources":m["sources"][:2]}))
        m=self.store.revise(m["id"],m["revision"],{"sources":[src("s1",50000),src("s4",n,"search"),src("s6",5000,"search")]})
        self.assertEqual(len(pipeline.model_packet({**m,"sources":m["sources"][:2]})),pipeline.PACKET_LIMIT-30)
        out=pipeline.Pipeline(self.store,None,library=True).trim_found_sources(m)
        self.assertEqual([x["id"] for x in out["sources"]],["s1"])
        self.assertLessEqual(len(pipeline.model_packet(out)),pipeline.PACKET_LIMIT)
    def test_check_packet_still_too_large_raises(self):
        m=self.big()
        sources=[{**s,"text":"ы"*20000} for s in m["sources"][:3]]+[{**s,"found_by":None} for s in m["sources"][3:]]
        sources=[{k:v for k,v in s.items() if v is not None} for s in sources]
        m=self.store.revise(m["id"],m["revision"],{"sources":sources})
        with self.assertRaises(ValueError):self.check(m,self.review())

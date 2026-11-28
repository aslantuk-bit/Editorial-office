import tempfile, unittest
from pathlib import Path
from studio.store import Store
from studio import pipeline

DRAFT={"title":"Тема","body":"Русский текст.","kk_body":"Қазақ мәтіні.","en_body":"English text.","angle":"Угол","notes":"",
       "claims":[{"id":"c","text":"Передача кода","kind":"fact","central":True,
                  "evidence":[{"source_id":"s","quote":"передачу исходного кода","role":"support"}]}]}
REVIEW={"verdicts":[{"id":"c","verdict":"supported"}],"notes":"","omissions":[]}

class RecordingModel:
    def __init__(self):self.schemas=[]
    def complete(self,messages,schema=None):
        self.schemas.append(schema)
        return dict(REVIEW) if len(self.schemas)>1 else dict(DRAFT)

def walk(node):
    yield node
    if isinstance(node,dict):
        for v in node.values():yield from walk(v)
    elif isinstance(node,list):
        for v in node:yield from walk(v)

class PipelineSchemaTests(unittest.TestCase):
    def test_prepare_and_check_pass_their_schemas(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);store=Store(Path(tmp.name)/"db")
        m=store.create("Тема","technology","Текст")
        m=store.revise(m["id"],1,{"sources":[{"id":"s","title":"И","text":"Договор предусматривает передачу исходного кода.","provenance":"synthetic","read_status":"supplied","authority":"primary"}]})
        model=RecordingModel();pipeline.Pipeline(store,model,library=True).run(m["id"],m["revision"],"prepare")
        self.assertIs(model.schemas[0],pipeline.PREPARE_SCHEMA)
        self.assertIs(model.schemas[1],pipeline.REVIEW_SCHEMA)
    def test_plain_pipeline_passes_the_pre_library_schemas(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);store=Store(Path(tmp.name)/"db")
        m=store.create("Тема","technology","Текст")
        m=store.revise(m["id"],1,{"sources":[{"id":"s","title":"И","text":"Договор предусматривает передачу исходного кода.","provenance":"synthetic","read_status":"supplied","authority":"primary"}]})
        model=RecordingModel();pipeline.Pipeline(store,model).run(m["id"],m["revision"],"prepare")
        self.assertIs(model.schemas[0],pipeline.LEGACY_PREPARE_SCHEMA)
        self.assertIs(model.schemas[1],pipeline.LEGACY_REVIEW_SCHEMA)
        self.assertNotIn("opinion",pipeline.LEGACY_PREPARE_SCHEMA["properties"]["claims"]["items"]["properties"]["kind"]["enum"])
        self.assertEqual(set(pipeline.LEGACY_REVIEW_SCHEMA["properties"]),{"verdicts","notes","omissions"})
    def test_separate_reviewer_gets_review_schema(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);store=Store(Path(tmp.name)/"db")
        m=store.create("Тема","technology","Текст")
        m=store.revise(m["id"],1,{"en_body":"x","claims":DRAFT["claims"],"sources":[{"id":"s","title":"И","text":"Договор предусматривает передачу исходного кода.","provenance":"synthetic","read_status":"supplied","authority":"primary"}]})
        reviewer=RecordingModel();reviewer.schemas=[None]
        pipeline.Pipeline(store,RecordingModel(),review_model=reviewer,library=True).run(m["id"],m["revision"],"check")
        self.assertIs(reviewer.schemas[-1],pipeline.REVIEW_SCHEMA)
    def test_enums_match_validators(self):
        claim=pipeline.PREPARE_SCHEMA["properties"]["claims"]["items"]["properties"]
        self.assertEqual(set(claim["kind"]["enum"]),{"fact","comparison","inference","opinion"})
        self.assertEqual(set(claim["evidence"]["items"]["properties"]["role"]["enum"]),{"support","previous","current"})
        verdict=pipeline.REVIEW_SCHEMA["properties"]["verdicts"]["items"]["properties"]["verdict"]
        self.assertEqual(set(verdict["enum"]),{"supported","unsupported","uncertain"})
        # the validator accepts exactly these values and rejects others
        base=DRAFT["claims"][0]
        for kind in claim["kind"]["enum"]:pipeline.Pipeline.validate_claims([{**base,"kind":kind}])
        for role in claim["evidence"]["items"]["properties"]["role"]["enum"]:
            pipeline.Pipeline.validate_claims([{**base,"evidence":[{**base["evidence"][0],"role":role}]}])
        with self.assertRaises(ValueError):pipeline.Pipeline.validate_claims([{**base,"kind":"other"}])
    def test_every_object_is_closed_and_fully_required(self):
        for schema in (pipeline.PREPARE_SCHEMA,pipeline.REVIEW_SCHEMA):
            objects=[n for n in walk(schema) if isinstance(n,dict) and n.get("type")=="object"]
            self.assertGreaterEqual(len(objects),2)
            for o in objects:
                self.assertIs(o.get("additionalProperties"),False)
                self.assertEqual(set(o["required"]),set(o["properties"]))
    def test_no_unsupported_keywords(self):
        bad={"minLength","maxLength","minimum","maximum","minItems","maxItems","pattern"}
        for schema in (pipeline.PREPARE_SCHEMA,pipeline.REVIEW_SCHEMA):
            for n in walk(schema):
                if isinstance(n,dict):self.assertFalse(bad&set(n))
    def test_schemas_cover_fields_the_code_reads(self):
        self.assertEqual(set(pipeline.PREPARE_SCHEMA["required"]),{"title","body","kk_body","en_body","angle","claims","notes"})
        self.assertEqual(set(pipeline.REVIEW_SCHEMA["required"]),{"verdicts","notes","remarks","sources"})

class AuthorTextTests(unittest.TestCase):
    BODY="Мой текст.\n\nВторой абзац."
    def run_prepare(self,body,angle="",library=True):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);store=Store(Path(tmp.name)/"db")
        m=store.create("Мой заголовок","technology",body)
        m=store.revise(m["id"],1,{"angle":angle,"sources":[{"id":"s","title":"И","text":"Договор предусматривает передачу исходного кода.","provenance":"synthetic","read_status":"supplied","authority":"primary"}]})
        msgs=[]
        class M(RecordingModel):
            def complete(self,messages,schema=None):
                msgs.append(messages)
                if len(msgs)==1:return {**DRAFT,"title":"Чужой","body":"Чужой текст.\nс\nпереносом","angle":"Чужой угол"}
                return dict(REVIEW)
        pipeline.Pipeline(store,M(),library=library).run(m["id"],m["revision"],"prepare")
        return store.get(m["id"]),msgs[0][-1]["content"]
    def test_author_text_kept(self):
        m,msg=self.run_prepare(self.BODY,"Мой угол")
        self.assertEqual((m["body"],m["title"],m["angle"]),(self.BODY,"Мой заголовок","Мой угол"))
        self.assertEqual((m["kk_body"],m["en_body"]),(DRAFT["kk_body"],DRAFT["en_body"]))
        self.assertEqual(m["claims"][0]["id"],"c")
        self.assertNotIn("body",m["review_base"] or {})
        self.assertIn(pipeline.AUTHOR_TEXT_RULE,msg)
        self.assertLess(msg.index(pipeline.PREPARE),msg.index(pipeline.AUTHOR_TEXT_RULE))
    def test_plain_pipeline_uses_the_pre_library_author_rule(self):
        _,msg=self.run_prepare(self.BODY,"Мой угол",library=False)
        self.assertIn(pipeline.LEGACY_AUTHOR_TEXT_RULE+"\n",msg)
        self.assertNotIn(pipeline.AUTHOR_TEXT_RULE,msg)
        self.assertTrue(pipeline.LEGACY_AUTHOR_TEXT_RULE.endswith("перевод этого body. Утверждения выделяй из этого body."))
        self.assertNotIn("opinion",pipeline.LEGACY_PREPARE)
    def test_empty_angle_comes_from_model(self):
        m,_=self.run_prepare(self.BODY,"")
        self.assertEqual(m["angle"],"Чужой угол")
    def test_empty_body_uses_model_text(self):
        m,msg=self.run_prepare("  ")
        self.assertEqual((m["title"],m["body"]),("Чужой","Чужой текст.\nс\nпереносом"))
        self.assertNotIn(pipeline.AUTHOR_TEXT_RULE,msg)


class ReviewSchemaShapeTests(unittest.TestCase):
    def test_review_schema_shape(self):
        from studio.project_verification import DOCUMENT_TYPES
        schema=pipeline.REVIEW_SCHEMA
        self.assertEqual(set(schema["required"]),{"verdicts","notes","remarks","sources"})
        self.assertNotIn("omissions",schema["properties"])
        for node in walk(schema):
            if isinstance(node,dict) and node.get("type")=="object":
                self.assertIs(node["additionalProperties"],False)
                self.assertEqual(set(node["required"]),set(node["properties"]))
        remark=schema["properties"]["remarks"]["items"]["properties"]
        self.assertEqual(remark["type"]["enum"],["fact","opinion","translation","risk"])
        self.assertEqual(remark["language"]["enum"],["ru","kk","en"])
        self.assertEqual(set(remark),{"type","language","phrase","problem","suggestion"})
        sug=remark["suggestion"]["items"]["properties"]
        self.assertEqual(set(sug),{"language","from","to"})
        src=schema["properties"]["sources"]["items"]["properties"]
        self.assertEqual(set(src),{"id","authority","document_type","identity_quote","reason"})
        self.assertEqual(src["authority"]["enum"],["primary","secondary","unclassified"])
        self.assertEqual(src["document_type"]["enum"],list(DOCUMENT_TYPES))

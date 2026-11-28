import copy, unittest, tempfile
from pathlib import Path
from studio.store import Store
from studio.server import Application
from studio.pipeline import Pipeline
from studio.evidence import check_evidence
from studio.sources import parse_feed
from studio.export import export_markdown
from tests import test_evidence as evidence_fixtures
from tests.test_pipeline import FakeModel

class ReviewRegressionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.store=Store(Path(self.tmp.name)/"db");self.app=Application(self.store)
    def tearDown(self): self.app.executor.shutdown(wait=False);self.tmp.cleanup()
    def test_same_snapshot_cannot_be_both_editions(self):
        m=evidence_fixtures.EvidenceTests().material()
        m["sources"][1]["text"]=m["sources"][0]["text"]
        m["claims"][0]["evidence"][1]["quote"]="десять дней"
        self.assertEqual(check_evidence(m)["status"],"blocked")
    def test_forged_direct_source_becomes_user_supplied(self):
        m=self.store.create("Тема","life")
        status,result=self.app.dispatch("PATCH","/api/materials/"+m["id"],{"revision":1,"changes":{"sources":[{"id":"s","title":"Источник","url":"https://example.com","text":"Переданный вручную текст","provenance":"direct","read_status":"read","authority":"primary"}]}})
        self.assertEqual(status,200);self.assertEqual(result["sources"][0]["provenance"],"user")
    def test_atom_updated_is_not_publication(self):
        feed='<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Старое</title><link href="https://example.com/a"/><updated>2026-11-23T10:00:00Z</updated></entry></feed>'
        self.assertIsNone(parse_feed(feed,"https://example.com/feed")[0]["published_at"])
    def test_private_feed_link_is_not_a_candidate(self):
        feed='<rss><channel><item><title>Приватный адрес</title><link>http://127.0.0.1/secret</link></item></channel></rss>'
        self.assertEqual(parse_feed(feed,"https://example.com/feed"),[])
    def test_export_exposes_source_ids_for_traceability(self):
        m=evidence_fixtures.EvidenceTests().material();m.update(title="Тест",status="draft",revision=1,category="life")
        output=export_markdown(m,[])
        self.assertIn("[s1]",output)
    def test_incomplete_reviewer_response_is_rejected(self):
        for response in ({"verdicts":[{"id":"c1","verdict":"supported"}]},
                         {"verdicts":[{"id":"c1","verdict":"unsupported"},{"id":"c1","verdict":"supported"}],"notes":"","omissions":[]}):
            m=self.store.create("Тема","life")
            data=evidence_fixtures.EvidenceTests().material()
            m=self.store.revise(m["id"],1,{k:data[k] for k in ("body","en_body","claims","sources")})
            with self.subTest(response=response),self.assertRaises(ValueError):
                Pipeline(self.store,FakeModel(response)).run(m["id"],m["revision"],"check")
    def test_candidate_import_is_idempotent(self):
        data={"title":"Одна тема","url":"https://example.com/story","category":"life"}
        s1,m1=self.app.dispatch("POST","/api/candidates/import",data)
        s2,m2=self.app.dispatch("POST","/api/candidates/import",data)
        self.assertIn(s1,(200,201));self.assertEqual(m1["id"],m2["id"])


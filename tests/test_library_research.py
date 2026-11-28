import tempfile, unittest
from pathlib import Path
from studio.library_research import LibraryResearch
from studio.pipeline import model_packet
from studio.store import Conflict, Store

BODY = "Закон принят в 2024 году. Мы считаем, что он плох."
A, B, C = "https://example.org/a", "https://example.org/b", "https://example.org/c"


class FakeReader:
    def __init__(self, texts=None, fail=()):
        self.texts = texts or {}
        self.fail = set(fail)
        self.calls = []

    def __call__(self, url):
        self.calls.append(url)
        if url in self.fail:
            raise ValueError("нет доступа")
        return {"id": "id-" + url[-1], "url": url, "title": "T " + url, "text": self.texts.get(url, "Текст страницы " + url),
                "fetched_at": "2026-11-27T00:00:00+00:00", "published_at": None, "links": []}


class FakeModel:
    def __init__(self, found=None, picks=None, links=None):
        self.found = found if found is not None else {"sources": [], "summary": ""}
        self.picks = picks or []
        self.links = links or []
        self.searches = []
        self.completes = []

    def search(self, brief, title, url, *, gaps=None):
        self.searches.append((brief, title, url, gaps))
        return self.found

    def complete(self, messages, schema=None):
        self.completes.append((messages, schema))
        return {"links": self.links} if "links" in schema["properties"] else {"support_urls": self.picks}


D = "https://example.org/d"
BRIEF = "Норма о возмещении вреда реализована не полностью."


class QuestionModel(FakeModel):
    def __init__(self, questions, results, picks=None, fail=()):
        super().__init__(picks=picks)
        self.questions, self.results, self.fail = questions, results, set(fail)

    def search(self, brief, title, url, *, gaps=None):
        self.searches.append((brief, title, url, gaps))
        question = brief.split("\n")[0]
        if question in self.fail:
            raise ValueError("сбой поиска")
        return self.results.get(question, {"sources": [], "summary": ""})

    def complete(self, messages, schema=None):
        self.completes.append((messages, schema))
        if "questions" in schema["properties"]:
            return {"questions": self.questions}
        return {"support_urls": self.picks}


class NoSearchModel:
    def complete(self, messages, schema=None):
        raise AssertionError("must not be called")


def hits(*urls):
    return {"sources": [{"url": u, "title": "t"} for u in urls], "summary": "итог"}


class LibraryResearchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / "db")
        self.messages = []

    def material(self, body=BODY, origin=A, sources=None):
        m = self.store.create("Тема", "technology", body, origin_url=origin)
        if sources is not None:
            m = self.store.revise(m["id"], m["revision"], {"sources": sources})
        return m

    def research(self, reader):
        return LibraryResearch(reader, lambda s: "sig-" + s["id"], lambda stage, msg: self.messages.append(msg))

    def test_reads_origin_url_once_and_signs(self):
        reader = FakeReader()
        m = self.material()
        out = self.research(reader).before_prepare(self.store, m, FakeModel())
        self.assertEqual(reader.calls, [A])
        source = out["sources"][0]
        self.assertEqual((source["provenance"], source["authority"], source["found_by"], source["read_status"]),
                         ("direct", "unclassified", "reader", "read"))
        self.assertEqual(source["receipt"], "sig-id-a")
        self.assertEqual(self.store.get(m["id"])["body"], BODY)
        again = self.research(reader).before_prepare(self.store, out, FakeModel())
        self.assertEqual(reader.calls, [A])
        self.assertEqual(again["revision"], out["revision"])
        self.assertIn("Читаем статью по ссылке", self.messages)

    def user_source(self, url):
        return {"id": "u1", "url": url, "text": "своё", "provenance": "user", "read_status": "supplied", "authority": "unclassified"}

    def test_user_source_with_other_url_gets_direct_copy(self):
        reader = FakeReader()
        m = self.material(origin=A, sources=[self.user_source(B)])
        out = self.research(reader).before_prepare(self.store, m, NoSearchModel())
        self.assertEqual(reader.calls, [A, B])
        self.assertEqual(out["sources"][0], m["sources"][0])
        self.assertEqual([(s["provenance"], s["url"]) for s in out["sources"]],
                         [("user", B), ("direct", A), ("direct", B)])

    def test_user_source_with_origin_url_gives_one_direct_copy(self):
        reader = FakeReader()
        m = self.material(origin=A, sources=[self.user_source(A)])
        out = self.research(reader).before_prepare(self.store, m, NoSearchModel())
        self.assertEqual(reader.calls, [A])
        self.assertEqual([s["provenance"] for s in out["sources"]], ["user", "direct"])

    def test_cap_note_when_sources_full(self):
        full = [dict(self.user_source("https://example.org/f%d" % i), id="f%d" % i) for i in range(6)]
        m = self.material(origin=A, sources=full)
        reader = FakeReader()
        out = self.research(reader).before_prepare(self.store, m, NoSearchModel())
        self.assertEqual(reader.calls, [])
        self.assertIn("Достигнут предел источников, новые не читались.", out["notes"])

    def test_search_choice_outside_results_is_ignored(self):
        reader = FakeReader()
        model = FakeModel(hits(B, C), picks=[B, "https://evil.example/x", "https://example.org/zzz"])
        out = self.research(reader).before_prepare(self.store, self.material(), model)
        self.assertEqual(reader.calls, [A, B])
        self.assertEqual([s["found_by"] for s in out["sources"]], ["reader", "search"])
        self.assertIn("Ищем первоисточники в интернете", self.messages)
        self.assertIn("Читаем найденные источники", self.messages)
        self.assertIn("support_urls", model.completes[0][1]["properties"])
        self.assertTrue(model.searches[0][0].endswith(BODY))

    def test_unreadable_page_goes_to_notes(self):
        reader = FakeReader(fail=[B])
        out = self.research(reader).before_prepare(self.store, self.material(), FakeModel(hits(B), picks=[B]))
        self.assertEqual(len(out["sources"]), 1)
        self.assertIn("Не прочитан источник: " + B, out["notes"])

    def test_packet_over_limit_drops_search_sources(self):
        reader = FakeReader({B: "я" * 9000, C: "ю" * 9000})
        m = self.material(body="Слово. " * 8400)
        out = self.research(reader).before_prepare(self.store, m, FakeModel(hits(B, C), picks=[B, C]))
        self.assertLessEqual(len(model_packet(out)), 64000)
        self.assertEqual([s["found_by"] for s in out["sources"]], ["reader"])

    def test_packet_is_fitted_with_room_for_translations_and_claims(self):
        reader = FakeReader({A: "я" * 7000, B: "ю" * 7000, C: "э" * 7000})
        big = [{"id": "u%d" % i, "title": "u", "text": "ы" * 12000, "provenance": "user", "read_status": "supplied",
                "authority": "unclassified"} for i in range(2)]
        body = "Слово. " * 930  # about 6 500 characters
        m = self.material(body=body, sources=big)
        out = self.research(reader).before_prepare(self.store, m, FakeModel(hits(B, C), picks=[B, C]))
        limit = 64000 - int(2.3 * len(body)) - 4000
        self.assertLessEqual(len(model_packet(out)), limit)
        self.assertLess(len(out["sources"]), 5)
        self.assertEqual(out["sources"][0]["id"], "u0")

    def test_find_more_refuses_a_stale_revision(self):
        base = {"id": "s0", "url": A, "text": "x", "provenance": "user", "read_status": "supplied", "authority": "unclassified"}
        m = self.claim_material([base])
        with self.assertRaises(Conflict):
            self.research(FakeReader()).find_more(self.store, m, FakeModel(hits(B)), "claim:c1", m["revision"] - 1)

    def test_search_failure_is_noted_and_prepare_continues(self):
        class Boom(FakeModel):
            def search(self, *a, **k):
                raise RuntimeError("SECRET provider body")
        out = self.research(FakeReader()).before_prepare(self.store, self.material(), Boom())
        self.assertIn("Поиск в интернете не удался, черновик готовится по прочитанным источникам.", out["notes"])
        self.assertNotIn("SECRET", out["notes"])
        self.assertEqual([s["found_by"] for s in out["sources"]], ["reader"])
        class BoomPick(FakeModel):
            def complete(self, *a, **k):
                raise RuntimeError("SECRET")
        m = self.material(origin=B)
        out = self.research(FakeReader()).before_prepare(self.store, m, BoomPick(hits(C)))
        self.assertIn("Поиск в интернете не удался", out["notes"])
        self.assertEqual(len(out["sources"]), 1)

    def test_no_search_capability_notes_it(self):
        out = self.research(FakeReader()).before_prepare(self.store, self.material(), NoSearchModel())
        self.assertIn("Поиск в интернете недоступен для этой модели.", out["notes"])
        self.assertEqual(len(out["sources"]), 1)

    def claim_material(self, sources):
        m = self.material(sources=sources)
        claim = {"id": "c1", "text": "Закон принят в 2024 году", "kind": "fact", "central": False, "evidence": [], "verdict": "unchecked"}
        other = {"id": "c2", "text": "Другое", "kind": "fact", "central": False, "evidence": [], "verdict": "unchecked"}
        return self.store.revise(m["id"], m["revision"], {"claims": [claim, other]})

    def test_find_more_links_valid_quote_only(self):
        reader = FakeReader({B: "Закон принят в 2024 году и вступил в силу."})
        base = {"id": "s0", "url": A, "text": "x", "provenance": "user", "read_status": "supplied", "authority": "unclassified"}
        m = self.claim_material([base])
        links = [{"claim_id": "c1", "source_id": "id-b", "quote": "принят в 2024 году"},
                 {"claim_id": "c1", "source_id": "id-b", "quote": "выдуманная цитата"},
                 {"claim_id": "c2", "source_id": "id-b", "quote": "вступил в силу"}]
        out = self.research(reader).find_more(self.store, m, FakeModel(hits(B), links=links), "claim:c1")
        by = {c["id"]: c for c in out["claims"]}
        self.assertEqual(by["c1"]["evidence"], [{"source_id": "id-b", "quote": "принят в 2024 году", "role": "support"}])
        self.assertEqual(by["c2"]["evidence"], [])
        self.assertEqual(len(out["sources"]), 2)
        self.assertEqual(self.store.get(m["id"])["revision"], out["revision"])
        with self.assertRaises(ValueError):
            self.research(reader).find_more(self.store, out, FakeModel(hits(C)), "claim:nope")

    def test_search_role_model_searches_and_picks_instead_of_the_writer(self):
        searcher = FakeModel(hits(B), picks=[B])
        research = LibraryResearch(FakeReader(), lambda s: "sig-" + s["id"], None, searcher=searcher)
        out = research.before_prepare(self.store, self.material(), NoSearchModel())
        self.assertEqual((len(searcher.searches), len(searcher.completes)), (1, 1))
        self.assertIn(B, [s["url"] for s in out["sources"]])

    def test_find_more_uses_the_search_role_model(self):
        reader = FakeReader({B: "Закон принят в 2024 году и вступил в силу."})
        m = self.claim_material([])
        searcher = FakeModel(hits(B), links=[{"claim_id": "c1", "source_id": "id-b", "quote": "принят в 2024 году"}])
        research = LibraryResearch(reader, lambda s: "sig-" + s["id"], None, searcher=searcher)
        out = research.find_more(self.store, m, NoSearchModel(), "claim:c1")
        self.assertEqual((len(searcher.searches), len(searcher.completes)), (1, 1))
        self.assertEqual({c["id"]: c for c in out["claims"]}["c1"]["evidence"][0]["source_id"], "id-b")

    def project(self, sources=None):
        return self.material(body="", origin=A, sources=sources)

    def test_gather_searches_each_question_and_reads_picked(self):
        reader = FakeReader()
        model = QuestionModel(["q1", "q2", "q3"], {"q1": hits(B), "q2": hits(C), "q3": hits(D)}, picks=[B, D])
        out, research, _ = self.research(reader).gather(self.store, self.project(), model, BRIEF)
        self.assertEqual([s[0].split("\n")[0] for s in model.searches], ["q1", "q2", "q3"])
        self.assertTrue(all(BRIEF in s[0] for s in model.searches))
        self.assertEqual([(s["url"], s["found_by"]) for s in out["sources"]], [(B, "search"), (D, "search")])
        self.assertEqual([r["question"] for r in research], ["q1", "q2", "q3"])
        self.assertEqual(reader.calls, [B, D])

    def test_gather_ignores_off_list_urls(self):
        reader = FakeReader()
        model = QuestionModel(["q1"], {"q1": hits(B)}, picks=["https://evil.example.org/x", B])
        out, _, _ = self.research(reader).gather(self.store, self.project(), model, BRIEF)
        self.assertEqual(reader.calls, [B])
        self.assertEqual([s["url"] for s in out["sources"]], [B])

    def test_gather_falls_back_to_brief_and_first_results(self):
        reader = FakeReader()
        model = QuestionModel([], {BRIEF: hits(B, C)}, picks=[])
        out, _, _ = self.research(reader).gather(self.store, self.project(), model, BRIEF)
        self.assertEqual(len(model.searches), 1)
        self.assertEqual([s["url"] for s in out["sources"]], [B])

    def test_gather_notes_one_failed_search_and_continues(self):
        model = QuestionModel(["q1", "q2"], {"q1": hits(B)}, picks=[B], fail=["q2"])
        out, research, missed = self.research(FakeReader()).gather(self.store, self.project(), model, BRIEF)
        self.assertEqual(missed, ["Поиск по вопросу не удался: q2"])
        self.assertNotIn("не удался", out["notes"])
        self.assertEqual([s["url"] for s in out["sources"]], [B])
        self.assertEqual(len(research), 1)

    def test_gather_caps_sources_at_eight(self):
        own = [{"id": "u%d" % i, "url": "https://example.org/u%d" % i, "text": "t", "provenance": "user",
                "read_status": "supplied", "authority": "unclassified"} for i in range(7)]
        model = QuestionModel(["q1"], {"q1": hits(B, C)}, picks=[B, C])
        out, _, _ = self.research(FakeReader()).gather(self.store, self.project(own), model, BRIEF)
        self.assertEqual(len(out["sources"]), 8)
        self.assertEqual(out["sources"][-1]["url"], B)

    def test_find_more_remark_skips_link_call(self):
        reader = FakeReader()
        m = self.claim_material([])
        model = FakeModel(hits(B))
        m = self.store.save_result(m["id"], m["revision"], {}, {"status": "blocked", "findings": [], "remarks": [
            {"id": "r1", "type": "fact", "language": "ru", "phrase": "принят", "problem": "p", "suggestion": [], "replaceable": False, "resolved": None}]})
        self.research(reader).find_more(self.store, m, model, "remark:r1")
        self.assertEqual(model.completes, [])

    def test_find_more_evicts_unused_search_source_at_cap(self):
        def src(i, found_by=None):
            s = {"id": "s%d" % i, "url": "https://example.org/s%d" % i, "text": "t%d" % i, "provenance": "direct",
                 "read_status": "read", "authority": "unclassified"}
            if found_by:
                s["found_by"] = found_by
            return s
        sources = [src(1), src(2), src(3), src(4, "search"), src(5, "search"), src(6, "search")]
        m = self.claim_material(sources)
        claims = m["claims"]
        claims[0]["evidence"] = [{"source_id": "s4", "quote": "t4", "role": "support"}]
        m = self.store.revise(m["id"], m["revision"], {"claims": claims})
        out = self.research(FakeReader()).find_more(self.store, m, FakeModel(hits(B, C)), "claim:c2")
        ids = [s["id"] for s in out["sources"]]
        self.assertLessEqual(len(ids), 6)
        self.assertIn("s4", ids)
        self.assertNotIn("s6", ids)
        self.assertNotIn("s5", ids)
        self.assertIn("id-b", ids)

    def test_find_more_raises_when_nothing_can_be_evicted(self):
        sources = [{"id": "s%d" % i, "url": "https://example.org/s%d" % i, "text": "t", "provenance": "direct",
                    "read_status": "read", "authority": "unclassified"} for i in range(6)]
        m = self.claim_material(sources)
        with self.assertRaisesRegex(ValueError, "Достигнут предел источников"):
            self.research(FakeReader()).find_more(self.store, m, FakeModel(hits(B)), "claim:c1")


if __name__ == "__main__":
    unittest.main()

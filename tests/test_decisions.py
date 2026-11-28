import copy
import tempfile
import unittest
from pathlib import Path

from studio import decisions
from studio.store import Store


def material(**extra):
    m = {"body": "Мы считаем, что налог высокий. Курс 500 тенге.", "kk_body": "Қазақша мәтін", "en_body": "English text",
         "review_base": None, "sources": [], "claims": [], "report": {"method": "m", "review_notes": "n", "remarks": [], "findings": []}}
    m.update(extra)
    return m


def remark(**extra):
    r = {"id": "r1", "type": "fact", "language": "ru", "phrase": "Курс 500 тенге", "problem": "p",
         "suggestion": [{"language": "ru", "from": "500", "to": "510"}], "replaceable": True, "resolved": None}
    r.update(extra)
    return r


def ok_claim(cid="c1", **extra):
    c = {"id": cid, "text": "t", "kind": "fact", "central": False, "verdict": "supported",
         "evidence": [{"source_id": "s1", "quote": "десять дней", "role": "support"}]}
    c.update(extra)
    return c


class DecisionsTests(unittest.TestCase):
    def test_prepare_remarks_marks_ambiguous_phrase_not_replaceable(self):
        m = material(body="Курс высок. Курс высок.")
        out = decisions.prepare_remarks([{"type": "fact", "language": "ru", "phrase": "Курс высок", "problem": "p",
                                          "suggestion": [{"language": "ru", "from": "высок", "to": "ниже"}]}], m)
        self.assertEqual(len(out), 1)
        self.assertFalse(out[0]["replaceable"])
        self.assertEqual(out[0]["id"], "r1")
        self.assertIsNone(out[0]["resolved"])

    def test_prepare_remarks_drops_suggestion_with_missing_from(self):
        m = material()
        out = decisions.prepare_remarks([
            {"type": "fact", "language": "ru", "phrase": "Курс 500 тенге", "problem": "p",
             "suggestion": [{"language": "ru", "from": "нет такого", "to": "x"}, {"language": "kk", "from": "мәтін", "to": "жазба"}]},
            {"type": "bogus", "language": "ru", "phrase": "x", "problem": "p", "suggestion": []},
            "junk"], m)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["suggestion"], [])
        self.assertFalse(out[0]["replaceable"])
        out = decisions.prepare_remarks([{"type": "risk", "language": "ru", "phrase": "налог высокий", "problem": "p",
                                          "suggestion": [{"language": "ru", "from": "нет", "to": "x"}]}], m)
        self.assertEqual(out[0]["suggestion"], [])
        self.assertFalse(out[0]["replaceable"])

    def test_translation_remark_keeps_only_its_language_and_never_changes_body(self):
        m = material()
        out = decisions.prepare_remarks([{"type": "translation", "language": "kk", "phrase": "Қазақша мәтін", "problem": "p",
                                          "suggestion": [{"language": "ru", "from": "500", "to": "999"},
                                                         {"language": "kk", "from": "мәтін", "to": "жазба"},
                                                         {"language": "en", "from": "English", "to": "Plain"}]}], m)
        self.assertEqual(out[0]["suggestion"], [{"language": "kk", "from": "мәтін", "to": "жазба"}])
        m["report"]["remarks"] = out
        body = m["body"]
        decisions.apply_resolution(m, "remark:r1", "replace")
        self.assertEqual(m["body"], body)
        self.assertEqual(m["kk_body"], "Қазақша жазба")
        only_ru = decisions.prepare_remarks([{"type": "translation", "language": "en", "phrase": "English text", "problem": "p",
                                              "suggestion": [{"language": "ru", "from": "500", "to": "999"}]}], m)
        self.assertEqual(only_ru[0]["suggestion"], [])
        self.assertFalse(only_ru[0]["replaceable"])

    def test_ru_remark_needs_ru_entry_inside_phrase(self):
        m = material()
        en_only = decisions.prepare_remarks([{"type": "fact", "language": "ru", "phrase": "Курс 500 тенге", "problem": "p",
                                              "suggestion": [{"language": "en", "from": "English", "to": "Plain"}]}], m)
        self.assertEqual(en_only[0]["suggestion"], [])
        self.assertFalse(en_only[0]["replaceable"])
        outside = decisions.prepare_remarks([{"type": "fact", "language": "ru", "phrase": "Курс 500 тенге", "problem": "p",
                                              "suggestion": [{"language": "ru", "from": "налог", "to": "сбор"}]}], m)
        self.assertEqual(outside[0]["suggestion"], [])
        self.assertFalse(outside[0]["replaceable"])
        three = decisions.prepare_remarks([{"type": "fact", "language": "ru", "phrase": "Курс 500 тенге", "problem": "p",
                                            "suggestion": [{"language": "ru", "from": "500", "to": "510"},
                                                           {"language": "kk", "from": "мәтін", "to": "жазба"},
                                                           {"language": "en", "from": "English", "to": "Plain"}]}], m)
        self.assertEqual(len(three[0]["suggestion"]), 3)
        self.assertTrue(three[0]["replaceable"])

    def test_duplicate_language_entries_drop_the_suggestion(self):
        m = material()
        out = decisions.prepare_remarks([{"type": "fact", "language": "ru", "phrase": "Курс 500 тенге", "problem": "p",
                                          "suggestion": [{"language": "ru", "from": "500", "to": "510"},
                                                         {"language": "ru", "from": "Курс", "to": "Цена"}]}], m)
        self.assertEqual(out[0]["suggestion"], [])
        self.assertFalse(out[0]["replaceable"])

    def test_apply_refuses_stored_suggestion_not_tied_to_remark(self):
        m = material(report={"method": "m", "findings": [], "remarks": [remark(
            type="translation", language="kk", phrase="Қазақша мәтін", suggestion=[{"language": "ru", "from": "500", "to": "1"}])]})
        before = copy.deepcopy(m)
        with self.assertRaises(ValueError):
            decisions.apply_resolution(m, "remark:r1", "replace")
        self.assertEqual(m, before)

    def test_russian_replacement_must_be_accepted(self):
        m = material(report={"method": "m", "findings": [], "remarks": [remark()]})
        self.assertNotIn("russian", [i["id"] for i in decisions.open_items(m)])
        decisions.apply_resolution(m, "remark:r1", "replace")
        item = next(i for i in decisions.open_items(m) if i["id"] == "russian")
        self.assertEqual((item["kind"], item["actions"], item["blocking"]),
                         ("russian", ["accept"], True))
        self.assertEqual(item["text"], "Проверьте замену в русском тексте и примите её.")
        decisions.apply_resolution(m, "russian", "accept")
        self.assertIsNone(m["review_base"])
        self.assertNotIn("russian", [i["id"] for i in decisions.open_items(m)])

    def test_model_written_body_is_not_a_russian_replacement(self):
        m = material(review_base={"body": ""})
        self.assertNotIn("russian", [i["id"] for i in decisions.open_items(m)])

    def test_russian_accept_keeps_other_review_base_fields(self):
        m = material(review_base={"body": "старый", "kk_body": "старый kk"})
        decisions.apply_resolution(m, "russian", "accept")
        self.assertEqual(m["review_base"], {"kk_body": "старый kk"})

    def test_prepare_remarks_truncates_and_limits(self):
        m = material()
        raw = [{"type": "risk", "language": "ru", "phrase": "Курс", "problem": "я" * 400, "suggestion": [{"language": "ru", "from": "Курс", "to": "z" * 700}]}] * 15
        out = decisions.prepare_remarks(raw, m)
        self.assertEqual(len(out), 12)
        self.assertEqual(out[11]["id"], "r12")
        self.assertEqual(len(out[0]["problem"]), 300)
        self.assertEqual(len(out[0]["suggestion"][0]["to"]), 600)

    def test_replace_changes_only_named_fields_and_records_review_base(self):
        m = material(report={"method": "m", "review_notes": "", "findings": [], "remarks": [remark(
            suggestion=[{"language": "ru", "from": "500", "to": "510"}, {"language": "en", "from": "English", "to": "Plain"}])]})
        decisions.apply_resolution(m, "remark:r1", "replace")
        self.assertEqual(m["body"], "Мы считаем, что налог высокий. Курс 510 тенге.")
        self.assertEqual(m["en_body"], "Plain text")
        self.assertEqual(m["kk_body"], "Қазақша мәтін")
        self.assertEqual(m["review_base"], {"body": "Мы считаем, что налог высокий. Курс 500 тенге.", "en_body": "English text"})
        self.assertEqual(m["report"]["remarks"][0]["resolved"], "replaced")

    def test_replace_refused_when_not_replaceable(self):
        m = material(report={"method": "m", "findings": [], "remarks": [remark(replaceable=False)]})
        before = copy.deepcopy(m)
        with self.assertRaises(ValueError):
            decisions.apply_resolution(m, "remark:r1", "replace")
        self.assertEqual(m, before)
        with self.assertRaises(ValueError):
            decisions.apply_resolution(m, "remark:r9", "keep")

    def test_responsibility_converts_claim(self):
        m = material(claims=[ok_claim(verdict="unchecked")])
        decisions.apply_resolution(m, "claim:c1", "responsibility")
        c = m["claims"][0]
        self.assertEqual((c["kind"], c["author_responsibility"], c["verdict"]), ("opinion", True, "human_confirmed"))
        with self.assertRaises(ValueError):
            decisions.apply_resolution(material(claims=[ok_claim()]), "claim:c1", "opinion")

    def test_risk_does_not_block_status(self):
        m = EvidenceMaterial.base()
        m["report"]["remarks"] = [remark(type="risk")]
        self.assertEqual(decisions.material_status(m)[0], "ready_for_review")
        m["report"]["remarks"] = [remark(type="fact")]
        self.assertEqual(decisions.material_status(m)[0], "blocked")
        items = decisions.open_items(m)
        self.assertEqual([i["id"] for i in items], ["remark:r1"])
        m["report"]["remarks"] = [remark(type="risk")]
        item = decisions.open_items(m)[0]
        self.assertFalse(item["blocking"])
        self.assertEqual(item["actions"], ["keep", "replace"])

    def test_accept_translations_clears_kk_en_base(self):
        m = material(review_base={"kk_body": "старое", "en_body": "old"})
        self.assertEqual([(i["id"], i["blocking"]) for i in decisions.open_items(m) if i["id"] == "translations"], [("translations", True)])
        decisions.apply_resolution(m, "translations", "accept")
        self.assertIsNone(m["review_base"])
        m = material(review_base={"body": "b", "kk_body": "x"})
        decisions.apply_resolution(m, "translations", "accept")
        self.assertEqual(m["review_base"], {"body": "b"})

    def test_model_written_text_is_accepted_with_one_button(self):
        m = material(review_base={"body": "", "kk_body": "", "en_body": ""})
        items = [i for i in decisions.open_items(m) if i["id"] in ("translations", "russian")]
        self.assertEqual([(i["id"], i["kind"], i["blocking"]) for i in items], [("translations", "model_text", True)])
        decisions.apply_resolution(m, "translations", "accept")
        self.assertIsNone(m["review_base"])

    def test_all_opinions_bulk(self):
        m = material(claims=[ok_claim("o1", kind="opinion", verdict="unchecked", evidence=[]), ok_claim("c2", verdict="unchecked")],
                     report={"method": "m", "findings": [], "remarks": [remark(id="r1", type="opinion"), remark(id="r2", type="fact")]})
        self.assertEqual(decisions.apply_resolution(m, "all_opinions", "opinion"),
                         [{"type": "opinion", "language": "ru", "phrase": "Курс 500 тенге", "action": "opinion"},
                          {"type": "fact", "language": "ru", "phrase": "Курс 500 тенге", "action": "opinion"}])
        self.assertEqual(m["claims"][0]["verdict"], "human_confirmed")
        self.assertEqual(m["claims"][1]["verdict"], "unchecked")
        self.assertEqual([r["resolved"] for r in m["report"]["remarks"]], ["opinion", "opinion"])

    def test_all_opinions_leaves_risk_and_translation_remarks(self):
        m = material(report={"method": "m", "findings": [], "remarks": [remark(id="r1", type="risk"), remark(id="r2", type="translation", language="kk")]})
        self.assertEqual(decisions.apply_resolution(m, "all_opinions", "opinion"), [])
        self.assertEqual([r["resolved"] for r in m["report"]["remarks"]], [None, None])

    def test_prepare_remarks_keeps_only_translation_remarks_for_kk_en(self):
        m = material(kk_body="Бағам 500 теңге.", en_body="Rate 500 tenge.")
        raw = [{"type": "risk", "language": "en", "phrase": "Rate 500 tenge", "problem": "p", "suggestion": []},
               {"type": "fact", "language": "kk", "phrase": "Бағам 500 теңге", "problem": "p", "suggestion": []},
               {"type": "translation", "language": "kk", "phrase": "Бағам 500 теңге", "problem": "p", "suggestion": []}]
        self.assertEqual([(r["type"], r["language"]) for r in decisions.prepare_remarks(raw, m)], [("translation", "kk")])

    def test_legacy_omissions_report_lists_finding_item_without_actions(self):
        m = material(report={"status": "blocked", "findings": [{"code": "omissions", "message": "Пропуски", "severity": "error"}]})
        items = decisions.open_items(m)
        item = [i for i in items if i["kind"] == "finding" and i["text"] == "Пропуски"]
        self.assertEqual(len(item), 1)
        self.assertEqual(item[0]["actions"], [])
        self.assertTrue(item[0]["blocking"])

    def test_apply_decisions_matches_type_language_phrase(self):
        rs = [remark(id="r1"), remark(id="r2", language="kk"), remark(id="r3", type="opinion"), remark(id="r4", phrase="другое")]
        decisions.apply_decisions(rs, [{"type": "fact", "language": "ru", "phrase": "Курс 500 тенге", "action": "keep"}])
        self.assertEqual([r["resolved"] for r in rs], ["keep", None, None, None])

    def test_prepare_remarks_skips_non_string_type_and_language(self):
        raw = [{"type": ["x"], "language": "ru", "phrase": "Курс", "problem": "p", "suggestion": []},
               {"type": "fact", "language": {"a": 1}, "phrase": "Курс", "problem": "p", "suggestion": []},
               {"type": "fact", "language": "ru", "phrase": "Курс", "problem": "p", "suggestion": []}]
        self.assertEqual(len(decisions.prepare_remarks(raw, material())), 1)

    def test_apply_decisions_skips_non_string_rows(self):
        rs = [remark()]
        decisions.apply_decisions(rs, [{"type": ["x"], "language": {"a": 1}, "phrase": "Курс 500 тенге", "action": "keep"}, "junk"])
        self.assertIsNone(rs[0]["resolved"])

    def test_carried_findings_ignores_non_dict_rows(self):
        self.assertEqual(decisions.carried_findings({"findings": ["x", None, {"code": "omissions", "message": "m"}]}),
                         [{"code": "omissions", "message": "m"}])

    def test_open_items_lists_finding_of_unknown_claim_as_plain_item(self):
        m = material(claims=[ok_claim("c1")], report={"findings": ["junk", {"code": "verdict", "claim_id": "gone", "message": "Сирота", "severity": "error"}]})
        item = [i for i in decisions.open_items(m) if i["text"] == "Сирота"]
        self.assertEqual(len(item), 1)
        self.assertEqual((item[0]["kind"], item[0]["actions"], item[0]["blocking"]), ("finding", [], True))


class EvidenceMaterial:
    @staticmethod
    def base():
        return {"body": "Курс 500 тенге", "kk_body": "к", "en_body": "e", "review_base": None,
                "sources": [{"id": "s1", "text": "Прежняя норма: десять дней.", "read_status": "read", "authority": "primary", "provenance": "direct"}],
                "claims": [ok_claim(central=True)], "report": {"method": "m", "findings": [], "remarks": []}}


class StoreResolveTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Store(Path(temp.name) / "studio.db")
        m = self.db.create("Тема", "technology", "Мы считаем, что налог высокий.")
        self.id = m["id"]
        m = self.db.revise(self.id, m["revision"], {
            "kk_body": "к", "en_body": "e",
            "sources": [{"id": "s1", "text": "Прежняя норма: десять дней.", "read_status": "read", "authority": "primary", "provenance": "direct"}],
            "claims": [ok_claim(central=True), ok_claim("o1", kind="opinion", verdict="unchecked", evidence=[]),
                       ok_claim("c2", verdict="unchecked")]})
        report = {"status": "blocked", "findings": [], "method": "M", "review_notes": "N",
                  "remarks": [remark(type="opinion", phrase="налог высокий", suggestion=[], replaceable=False)]}
        claims = copy.deepcopy(m["claims"])
        claims[0]["verdict"] = "supported"
        self.m = self.db.save_result(self.id, m["revision"], {"claims": claims}, report)

    def test_store_resolve_keeps_other_verdicts_and_writes_resolved_revision(self):
        out = self.db.resolve(self.id, self.m["revision"], "remark:r1", "opinion")
        self.assertEqual(out["author_decisions"], [{"type": "opinion", "language": "ru", "phrase": "налог высокий", "action": "opinion"}])
        self.assertEqual({c["id"]: c["verdict"] for c in out["claims"]}, {"c1": "supported", "o1": "unchecked", "c2": "unchecked"})
        self.assertEqual(out["report"]["method"], "M")
        self.assertEqual(out["report"]["review_notes"], "N")
        self.assertEqual(out["report"]["remarks"][0]["resolved"], "opinion")
        self.assertEqual(out["status"], "blocked")
        self.assertEqual(out["report"]["status"], "blocked")
        self.assertIsNone(out["approved_revision"])
        self.assertEqual(self.db.history(self.id)[-1]["action"], "resolved")
        out = self.db.resolve(self.id, out["revision"], "all_opinions", "opinion")
        self.assertEqual(out["claims"][1]["verdict"], "human_confirmed")

    def test_resolve_carries_legacy_omissions_finding(self):
        old = self.db.get(self.id)
        report = {**old["report"], "findings": [{"code": "omissions", "message": "Пропуски", "severity": "error"}],
                  "remarks": []}
        m = self.db.save_result(self.id, old["revision"], {"claims": [ok_claim(central=True)]}, report)
        out = self.db.resolve(self.id, m["revision"], "translations", "accept")
        self.assertEqual(out["status"], "blocked")
        self.assertIn("omissions", [f["code"] for f in out["report"]["findings"]])
        self.assertEqual([f["code"] for f in out["report"]["findings"]].count("omissions"), 1)

    def test_revise_keeps_opinion_confirmation(self):
        m = self.db.resolve(self.id, self.m["revision"], "claim:o1", "opinion")
        m = self.db.resolve(self.id, m["revision"], "remark:r1", "opinion")
        m = self.db.revise(self.id, m["revision"], {"notes": "правка"})
        self.assertEqual({c["id"]: c["verdict"] for c in m["claims"]}, {"c1": "unchecked", "o1": "human_confirmed", "c2": "unchecked"})
        self.assertEqual(len(m["author_decisions"]), 1)


if __name__ == "__main__":
    unittest.main()

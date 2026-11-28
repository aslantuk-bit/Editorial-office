import unittest
from studio import evidence
class EvidenceTests(unittest.TestCase):
    def setUp(self): self.assertTrue(hasattr(evidence,"check_evidence"),"Evidence gate missing")
    def material(self):
        return {"body":"Учебное утверждение","kk_body":"Оқу мысалы","en_body":"Training assertion","sources":[
            {"id":"s1","text":"Прежняя норма: десять дней.","read_status":"read","authority":"primary","provenance":"direct"},
            {"id":"s2","text":"Новая норма: двадцать дней.","read_status":"read","authority":"primary","provenance":"direct"}],
            "claims":[{"id":"c1","text":"Срок изменился","kind":"comparison","central":True,"verdict":"supported","evidence":[
                {"source_id":"s1","quote":"десять дней","role":"previous"},
                {"source_id":"s2","quote":"двадцать дней","role":"current"}]}]}
    def test_valid_comparison_can_enter_author_review(self):
        self.assertEqual(evidence.check_evidence(self.material())["status"],"ready_for_review")
    def test_comparison_without_previous_is_blocked(self):
        m=self.material();m["claims"][0]["evidence"].pop(0)
        self.assertEqual(evidence.check_evidence(m)["status"],"blocked")
    def test_quote_must_exist_in_source(self):
        m=self.material();m["claims"][0]["evidence"][0]["quote"]="несуществующая цитата"
        self.assertEqual(evidence.check_evidence(m)["status"],"blocked")
    def test_secondary_central_source_is_insufficient(self):
        m=self.material()
        for s in m["sources"]: s["authority"]="secondary"
        self.assertEqual(evidence.check_evidence(m)["status"],"blocked")
    def test_unread_source_is_insufficient(self):
        m=self.material();m["sources"][0]["read_status"]="unread"
        self.assertEqual(evidence.check_evidence(m)["status"],"blocked")
    def test_no_central_claim_cannot_bypass_primary_source_requirement(self):
        m=self.material()
        for c in m['claims']:c['central']=False
        self.assertEqual(evidence.check_evidence(m)['status'],'blocked')
    def test_unchecked_claim_and_missing_translation_block_readiness(self):
        m=self.material();m["claims"][0]["verdict"]="unchecked";m["en_body"]=""
        self.assertEqual(evidence.check_evidence(m)["status"],"blocked")


class OpinionGateTests(unittest.TestCase):
    def material(self,verdict="unchecked",central=False):
        m=EvidenceTests.material(None)
        m["claims"].append({"id":"o1","text":"Это плохая идея","kind":"opinion","central":central,"verdict":verdict,"evidence":[]})
        return m
    def test_opinion_needs_only_author_confirmation(self):
        found=[f for f in evidence.check_evidence(self.material())["findings"] if f["claim_id"]=="o1"]
        self.assertEqual([f["code"] for f in found],["opinion_pending"])
        self.assertEqual(found[0]["message"],"Подтвердите, что это ваше мнение.")
        found=[f for f in evidence.check_evidence(self.material("human_confirmed"))["findings"] if f["claim_id"]=="o1"]
        self.assertEqual(found,[])
    def test_central_opinion_needs_no_primary(self):
        m=self.material("human_confirmed",True)
        m["claims"][0]["central"]=False
        self.assertEqual(evidence.check_evidence(m)["findings"],[])

import copy
import json
import unittest

from studio.evidence import check_evidence
from studio.project_verification import audit_project


CHECKS = {
    "jurisdiction": "Субъект и территория действия определены в решении.",
    "currentness": "Описано решение на день его принятия, без вывода о действующем праве.",
    "dates": "Дата решения во всех версиях совпадает с документом.",
    "contradictions": "В сообщении и решении указан один срок.",
    "omissions": "Заголовок и три версии содержат только учтённый срок.",
    "languages": "В RU, KK и EN одинаково указаны срок и его единица.",
}


class RecordedModel:
    def __init__(self, response):
        self.response = response

    def complete(self,messages,schema=None):
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


class ProjectVerificationTests(unittest.TestCase):
    def setUp(self):
        self.material = {
            "title": "Срок по решению суда", "body": "Суд установил десять дней.",
            "kk_body": "Сот он күн белгіледі.", "en_body": "The court set ten days.",
            "notes": "Записи автора.", "sources": [
                {"id": "s1", "text": "Решение суда от 1 марта. Суд установил десять дней.",
                 "authority": "unclassified", "read_status": "read", "provenance": "direct",
                 "receipt": "local-only", "is_excerpt": True},
                {"id": "s2", "text": "Газета сообщает о решении суда.",
                 "authority": "unclassified", "read_status": "read", "provenance": "direct"}
            ], "claims": [{"id": "c1", "text": "Суд установил десять дней.", "central": True,
                          "kind": "fact", "verdict": "supported", "evidence": [
                              {"source_id": "s1", "quote": "Суд установил десять дней.", "role": "support"}]}]
        }
        self.material["report"] = check_evidence(self.material)
        self.reply = {
            "sources": [
                {"id": "s2", "authority": "secondary", "document_type": "news", "identity_quote": "",
                 "reason": "Газета пересказывает решение."},
                {"id": "s1", "authority": "primary", "document_type": "court_decision",
                 "identity_quote": "Решение суда от 1 марта.", "reason": "Суд прямо указывает вид и дату документа."}
            ],
            "claims": [{"id": "c1", "verdict": "supported", "reason": "Решение прямо называет срок."}],
            "checks": {key: {"status": "pass", "reason": reason} for key, reason in CHECKS.items()},
        }

    def audit(self):
        return audit_project(self.material, RecordedModel(self.reply), "Угол автора: срок для участника.")

    def test_valid_audit_preserves_input_and_all_source_content_in_original_order(self):
        before = copy.deepcopy(self.material)
        changes, report, audit = self.audit()
        self.assertEqual(set(changes), {"sources", "claims"})
        expected_sources = copy.deepcopy(before["sources"])
        expected_sources[0]["authority"] = "primary"
        expected_sources[1]["authority"] = "secondary"
        self.assertEqual(changes["sources"], expected_sources)
        self.assertEqual(changes["claims"], before["claims"])
        self.assertEqual(self.material, before)
        self.assertEqual(report["status"], "ready_for_review")
        self.assertEqual(audit["status"], report["status"])
        self.assertEqual(audit["checks"]["languages"]["reason"], CHECKS["languages"])
        self.assertEqual(audit["claims"][0]["reason"], self.reply["claims"][0]["reason"])
        self.assertTrue(audit["limitations"])
        self.assertIn("той же моделью", report["method"])

    def test_invalid_primary_identification_blocks_even_if_previously_marked_primary(self):
        for field, value in (("identity_quote", "Постановление от 1 марта."),
                             ("identity_quote", "ение суда"), ("identity_quote", "Решение … марта."),
                             ("document_type", "news")):
            with self.subTest(field=field, value=value):
                self.setUp()
                self.material["sources"][0]["authority"] = "primary"
                self.reply["sources"][1][field] = value
                changes, report, _ = self.audit()
                self.assertEqual(report["status"], "blocked")
                self.assertNotEqual(changes["sources"][0]["authority"], "primary")

    def test_malformed_audit_cannot_delete_replace_or_bypass_items(self):
        for list_name in ("sources", "claims"):
            for operation in ("delete", "duplicate", "foreign"):
                with self.subTest(list_name=list_name, operation=operation):
                    self.setUp()
                    items = self.reply[list_name]
                    if operation == "delete":
                        items.pop()
                    elif operation == "duplicate":
                        items.append(items[-1])
                    else:
                        items[-1]["id"] = "injected"
                    before = copy.deepcopy(self.material)
                    changes, report, audit = self.audit()
                    self.assertEqual(changes["sources"], before["sources"])
                    self.assertEqual(report["status"], "blocked")
                    self.assertIn("audit_format", {f["code"] for f in report["findings"]})
                    self.assertEqual(audit["status"], "blocked")

    def test_each_dimension_must_be_checked_and_clear(self):
        for field in CHECKS:
            for failure in ("missing", "issue", "uncertain", "empty_reason", "wrong_status"):
                with self.subTest(field=field, failure=failure):
                    self.setUp()
                    if failure == "missing":
                        del self.reply["checks"][field]
                    elif failure == "empty_reason":
                        self.reply["checks"][field]["reason"] = "  "
                    else:
                        self.reply["checks"][field]["status"] = failure
                    _, report, audit = self.audit()
                    self.assertEqual(report["status"], "blocked")
                    self.assertTrue(report["findings"])
                    self.assertEqual(audit["status"], "blocked")

    def test_invalid_claim_passage_blocks_supported_model_verdict(self):
        self.material["claims"][0]["evidence"][0]["quote"] = "двадцать дней"
        _, report, _ = self.audit()
        self.assertIn("quote", {f["code"] for f in report["findings"]})
        self.assertEqual(report["status"], "blocked")

    def test_prior_review_findings_survive_and_resolved_primary_finding_clears(self):
        for code in ("omissions", "review_uncertainty"):
            with self.subTest(code=code):
                self.setUp()
                self.material["report"]["findings"].append({"code": code, "message": "Не указан срок.", "severity": "error"})
                self.material["report"]["review_notes"] = "Предыдущая проверка описала срок."
                _, report, _ = self.audit()
                self.assertEqual([f["code"] for f in report["findings"]], [code])
                self.assertEqual(report["status"], "blocked")
                self.assertIn("Предыдущая проверка", report["review_notes"])

    def test_conflicting_claim_verdicts_between_passes_block(self):
        self.material["claims"][0]["verdict"] = "uncertain"
        self.material["report"] = check_evidence(self.material)
        _, report, _ = self.audit()
        self.assertEqual(report["status"], "blocked")
        self.assertIn("c1", {f.get("claim_id") for f in report["findings"]})

    def test_remote_error_is_safe_for_display(self):
        self.reply = OSError("provider body / credential: secret")
        with self.assertRaisesRegex(RuntimeError, "провер") as caught:
            self.audit()
        self.assertNotIn("secret", str(caught.exception))

    def test_unsupported_claim_blocks_with_reason_and_keeps_bindings(self):
        self.reply["claims"][0].update(verdict="unsupported", reason="Цитата говорит только о ходатайстве.")
        changes, report, audit = self.audit()
        self.assertEqual(report["status"], "blocked")
        self.assertEqual(changes["claims"][0]["verdict"], "unsupported")
        self.assertEqual(changes["claims"][0]["evidence"], self.material["claims"][0]["evidence"])
        self.assertIn(audit["claims"][0]["reason"], [f["message"] for f in report["findings"]])

    def test_author_supplied_text_cannot_be_used_as_downloaded_evidence(self):
        self.material["sources"][0].update(read_status="supplied", provenance="user", authority="primary")
        changes, report, _ = self.audit()
        self.assertEqual(report["status"], "blocked")
        self.assertEqual(changes["sources"][0]["authority"], "unclassified")
        self.assertIn("project_source", {f["code"] for f in report["findings"]})

    def test_oversized_reason_and_extra_text_replacements_are_rejected(self):
        self.reply["checks"]["dates"]["reason"] = "ю" * 801
        _, report, audit = self.audit()
        self.assertEqual(report["status"], "blocked")
        self.assertNotIn("ю" * 801, json.dumps(audit, ensure_ascii=False))
        self.reply["checks"]["dates"]["reason"] = CHECKS["dates"]
        self.reply["body"] = "Заменить текст автора."
        changes, report, _ = self.audit()
        self.assertNotIn("body", changes)
        self.assertEqual(report["status"], "blocked")

    def test_previous_disagreement_retains_conservative_claim_verdict(self):
        self.material["claims"][0]["verdict"] = "unsupported"
        changes, report, audit = self.audit()
        self.assertEqual(report["status"], "blocked")
        self.assertEqual(changes["claims"][0]["verdict"], "unsupported")
        self.assertEqual(audit["claims"][0]["verdict"], "supported")

    def test_strict_pass_cannot_bypass_missing_first_review(self):
        self.material["claims"][0]["verdict"] = "unchecked"
        self.material["report"] = check_evidence(self.material)
        _, report, _ = self.audit()
        self.assertEqual(report["status"], "blocked")

    def test_pass_with_unresolved_review_text_blocks(self):
        self.reply["checks"]["currentness"]["reason"] = "Не удалось подтвердить действующую редакцию."
        _, report, audit = self.audit()
        self.assertEqual(report["status"], "blocked")
        self.assertEqual(audit["checks"]["currentness"]["status"], "uncertain")

    def test_audit_summary_has_a_displayable_reason_for_bad_response(self):
        self.reply = {}
        _, report, audit = self.audit()
        self.assertEqual(report["status"], "blocked")
        self.assertIn(report["findings"][-1]["message"], audit["limitations"])

    def test_explicit_uncertainty_in_claim_or_primary_reason_blocks(self):
        for rows, index in (("claims", 0), ("sources", 1)):
            with self.subTest(rows=rows):
                self.setUp()
                self.reply[rows][index]["reason"] = "Не удалось установить основание."
                _, report, _ = self.audit()
                self.assertEqual(report["status"], "blocked")

    def with_research(self, rows=None, count=1):
        warning = {"summary": "Обнаружен более поздний акт об отмене решения.",
                   "sources": [{"url": "https://example.org/new", "title": "Новый акт"}]}
        if rows is not None:
            self.reply["research_checks"] = rows
        return audit_project(self.material, RecordedModel(self.reply), "Авторский вопрос",
                             research_context=[warning] * count)

    def test_research_warning_blocks_even_when_all_general_checks_pass(self):
        _, report, audit = self.with_research([{"lead_id": 0, "status": "uncertain", "source_ids": [],
                                               "reason": "Текст более позднего акта отсутствует."}])
        self.assertEqual(report["status"], "blocked")
        self.assertIn("более позднего", report["findings"][-1]["message"])
        self.assertEqual(audit["research_checks"][0]["status"], "uncertain")

    def test_research_assessments_cannot_skip_a_lead_or_cite_unread_material(self):
        good = {"lead_id": 0, "status": "resolved", "source_ids": ["s1"], "reason": "Сверены даты решений."}
        self.material["sources"][1]["read_status"] = "unread"
        for rows in (None, [], [good, good], [{**good, "lead_id": True}], [{**good, "lead_id": 8}],
                     [{**good, "source_ids": []}], [{**good, "source_ids": ["s2"]}],
                     [{**good, "source_ids": ["invented"]}], [{**good, "status": "skip"}],
                     [{**good, "reason": ""}]):
            with self.subTest(rows=rows):
                _, report, _ = self.with_research(rows)
                self.assertEqual(report["status"], "blocked")
                self.assertIn("audit_format", {f["code"] for f in report["findings"]})

    def test_each_search_round_is_accounted_for_by_read_evidence_or_reasoned_irrelevance(self):
        rows = [{"lead_id": 1, "status": "not_relevant", "source_ids": [],
                 "reason": "Второй поиск касается решения другого суда."},
                {"lead_id": 0, "status": "resolved", "source_ids": ["s1"],
                 "reason": "В решении указан срок на дату события, статья описывает только тот период."}]
        _, report, audit = self.with_research(rows, count=2)
        self.assertEqual(report["status"], "ready_for_review")
        self.assertEqual([r["lead_id"] for r in audit["research_checks"]], [0, 1])

    def test_strict_pending_clears_without_dropping_earlier_semantic_findings(self):
        self.material["report"]["findings"].append({"code": "strict_pending", "message": "Ожидает", "severity": "error"})
        _, report, _ = self.audit()
        self.assertEqual(report["status"], "ready_for_review")
        self.material["report"]["findings"].append({"code": "omissions", "message": "Пропуск", "severity": "error"})
        _, report, _ = self.audit()
        self.assertEqual([f["code"] for f in report["findings"]], ["omissions"])

    def test_unverified_round_summary_and_search_links_are_in_the_requested_audit(self):
        context = [{"summary": "Проверьте отмену решения.", "sources": [
            {"url": "https://example.org/repeal", "title": "Об отмене"}],
            "irrelevant_metadata": "private test metadata"}]
        self.reply["research_checks"] = [{"lead_id": 0, "status": "uncertain", "source_ids": [],
                                          "reason": "Не получен документ об отмене."}]
        captured = []
        class Capture(RecordedModel):
            def complete(self,messages,schema=None):
                captured.append(json.loads(messages[-1]["content"]))
                return super().complete(messages)
        audit_project(self.material, Capture(self.reply), "Направление", research_context=context)
        self.assertEqual(captured[0]["unverified_research"], [
            {"lead_id": 0, "summary": "Проверьте отмену решения.", "sources": context[0]["sources"]}])
        self.assertNotIn("private test metadata", json.dumps(captured))

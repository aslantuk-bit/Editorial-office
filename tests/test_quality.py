import json
import tempfile
import unittest
from pathlib import Path

from studio.evidence import check_evidence
from studio.pipeline import Pipeline
from studio.quality import repair_generated_draft
from studio.store import Store
from tests import test_evidence as fixtures
from tests.test_pipeline import FakeModel


class EditorialQualityTests(unittest.TestCase):
    def material(self):
        return fixtures.EvidenceTests().material()

    def codes(self, material):
        return {finding["code"] for finding in check_evidence(material)["findings"]}

    def test_quote_requires_exact_case_internal_spacing_and_no_omissions(self):
        for quote, source in [
            ("Десять дней", "Срок: десять дней."),
            ("десять дней", "Срок: десять\nдней."),
            ("десять... дней", "Срок: десять... дней."),
            ("десять […] дней", "Срок: десять […] дней."),
            ("десять . . . дней", "Срок: десять . . . дней."),
        ]:
            with self.subTest(quote=quote):
                material = self.material()
                material["sources"][0]["text"] = source
                material["claims"][0]["evidence"][0]["quote"] = quote
                self.assertIn("quote", self.codes(material))

    def test_clipped_words_cannot_pass_or_be_repaired(self):
        for source, quote in [
            ("невозможно обновить запись.", "возможно обновить запись"),
            ("невозможно\nобновить запись.", "возможно обновить запись"),
            ("возможно обновить записи.", "возможно обновить запис"),
            ("возможно\nобновить записи.", "возможно обновить запис"),
            ("The agreement is non-binding today.", "binding today"),
        ]:
            with self.subTest(source=source, quote=quote):
                material = self.material()
                material["sources"][0]["text"] = source
                ref = material["claims"][0]["evidence"][0]
                ref["quote"] = quote
                repair_generated_draft(material)
                self.assertEqual(ref["quote"], quote)
                self.assertIn("quote", self.codes(material))

    def test_only_intact_occurrence_is_used_for_repair(self):
        material = self.material()
        material["sources"][0]["text"] = "невозможно обновить запись. Возможно иначе: возможно\nобновить запись."
        ref = material["claims"][0]["evidence"][0]
        ref["quote"] = "возможно обновить запись"
        repair_generated_draft(material)
        self.assertEqual(ref["quote"], "возможно\nобновить запись")
        self.assertNotIn("quote", self.codes(material))

    def test_unicode_omissions_block_both_repair_and_exact_evidence(self):
        for mark in ["[⋯]", "︙"]:
            for separator in [" ", "\n"]:
                with self.subTest(mark=mark, separator=separator):
                    material = self.material()
                    quote = f"десять {mark} дней"
                    material["sources"][0]["text"] = quote.replace(" ", separator)
                    ref = material["claims"][0]["evidence"][0]
                    ref["quote"] = quote
                    repair_generated_draft(material)
                    self.assertEqual(ref["quote"], quote)
                    self.assertIn("quote", self.codes(material))

    def test_obvious_untranslated_and_escaped_prose_blocks(self):
        material = self.material()
        material["kk_body"] = "Қорытындыда «серьез процедуралық қателік» деп көрсетілген."
        material["en_body"] = r"First paragraph.\n\nSecond paragraph."
        self.assertTrue({"language_kk", "paragraph_break"} <= self.codes(material))

    def test_legitimate_original_language_quote_and_code_are_allowed(self):
        material = self.material()
        material["kk_body"] = "Түпнұсқада «в соответствии с законом» делінген. Шартты оқыңыз."
        material["en_body"] = r'The notation `\n\n` represents a blank line.'
        self.assertFalse(self.codes(material))

    def test_copied_and_wrong_script_versions_are_visible(self):
        material = self.material()
        material["body"] = "Этот пример помогает разобраться в устройстве проверки учебного текста."
        material["kk_body"] = material["body"]
        self.assertIn("language_copy", self.codes(material))
        material["kk_body"] = "This English paragraph explains how a proposed rule might affect a local business and its customers."
        self.assertIn("language_script", self.codes(material))

    def test_same_model_review_is_named_only_for_known_preparer(self):
        from studio.pipeline import review_method
        first = FakeModel({})
        second = FakeModel({})
        first.config = second.config = {"model": "test-model", "base_url": "http://localhost/v1"}
        self.assertIn("Самопроверка", review_method(first, second))
        self.assertNotIn("Самопроверка", review_method(None, second))

    def test_source_coverage_caveat(self):
        material = self.material()
        for source in material["sources"]:
            source["is_excerpt"] = True
        material["en_body"] = "We reviewed the full text of the document."
        self.assertIn("excerpt_scope", self.codes(material))
        material["en_body"] = "We reviewed an excerpt of the document."
        self.assertFalse(self.codes(material))

    def test_generated_repairs_preserve_source_limits_and_reviewer_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "db")
            material = self.material()
            material["sources"][0].update(text="Прежняя норма: десять\nдней.", authority="unclassified")
            stored = store.create("Тема", "life")
            stored = store.revise(stored["id"], 1, {"sources": material["sources"]})
            store.set_setting("editorial_policy", {"instructions": "Короткие предложения."})
            generated = {
                "title": "Тема", "body": r"Первый абзац.\n\nВторой абзац.",
                "kk_body": material["kk_body"], "en_body": material["en_body"],
                "angle": "Угол", "notes": "", "claims": material["claims"],
            }

            class Reviewer:
                def complete(self,messages,schema=None):
                    self.prompt = messages
                    self.packet = json.loads(messages[-1]["content"].split("ПАКЕТ ДАННЫХ:\n")[-1])
                    raise ValueError("Тестовая остановка")

            reviewer = Reviewer()
            with self.assertRaisesRegex(ValueError, "Тестовая остановка"):
                Pipeline(store, FakeModel(generated), reviewer).run(stored["id"], stored["revision"], "prepare")
            saved = store.get(stored["id"])
            self.assertEqual(saved["body"], "Первый абзац.\n\nВторой абзац.")
            self.assertEqual(saved["claims"][0]["evidence"][0]["quote"], "десять\nдней")
            self.assertEqual(saved["sources"], material["sources"])
            self.assertEqual(saved["body"], reviewer.packet["body"])
            self.assertIn("Короткие предложения.", reviewer.prompt[0]["content"])
            self.assertNotIn("verdict", reviewer.packet["claims"][0])
            self.assertNotIn("report", reviewer.packet)
            self.assertEqual(saved["status"], "blocked")

    def test_check_only_preserves_author_text_and_flags_an_escaped_heading(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "db")
            material = self.material()
            material["body"] = r"Заголовок\n\nПервый абзац."
            stored = store.create("Тема", "life")
            stored = store.revise(stored["id"], 1, material)
            checked = Pipeline(store, None).run(stored["id"], stored["revision"], "human_check")
            self.assertEqual(checked["status"], "blocked")
            self.assertEqual(checked["body"], material["body"])
            self.assertIn("paragraph_break", {f["code"] for f in checked["report"]["findings"]})

    def test_ambiguous_or_invented_quote_never_repaired(self):
        material = self.material()
        material["sources"][0]["text"] = "десять\nдней или десять  дней, пять рабочих дней"
        for quote in ["десять дней", "пять ... дней", "пять сроков"]:
            with self.subTest(quote=quote):
                ref = material["claims"][0]["evidence"][0]
                ref["quote"] = quote
                repair_generated_draft(material)
                self.assertEqual(ref["quote"], quote)

    def test_reviewer_uncertainty_in_notes_blocks_despite_empty_omissions(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp) / "db")
            stored = store.create("Тема", "life")
            stored = store.revise(stored["id"], 1, self.material())
            reviewer = FakeModel({"verdicts": [{"id": "c1", "verdict": "supported"}],
                                  "notes": "Оценка материалов.\n  - Не удалось подтвердить причину остановки.", "omissions": []})
            result = Pipeline(store, reviewer).run(stored["id"], stored["revision"], "check")
            self.assertEqual(result["status"], "blocked")
            self.assertIn("review_uncertainty", {f["code"] for f in result["report"]["findings"]})

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from studio.distribution import STALE
from studio.server import Application
from studio.store import Store
from tests import test_evidence as evidence_fixtures
from tests.test_distribution import DUE, FixturePostiz


READY = {"status": "ready_for_review", "findings": []}
BODIES = {"body": "Русский текст", "kk_body": "Қазақша мәтін", "en_body": "English text"}
CLAIMS = [{"id": "c1", "verdict": "supported"}]
CLIENT = "review_client"


class ReviewBaseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Store(Path(temp.name) / "studio.db")
        self.material = self.db.create("Три языка", "technology", BODIES["body"])
        self.id = self.material["id"]

    def application(self):
        app = Application(self.db)
        self.addCleanup(app.projects.shutdown)
        self.addCleanup(app.research_executor.shutdown)
        self.addCleanup(app.executor.shutdown)
        return app

    def ready(self):
        material = self.db.revise(self.id, 1, BODIES)
        return self.db.save_result(self.id, material["revision"], {"claims": CLAIMS}, READY)

    def approved(self):
        material = self.ready()
        with patch("studio.store.now", return_value="2026-11-23T04:00:00+00:00"):
            return self.db.review(self.id, material["revision"], "approve", "Согласовано")

    def test_review_base_only_change_keeps_approval(self):
        approved = self.approved()
        updated = self.db.revise(
            self.id, approved["revision"],
            {"review_base": {"kk_body": BODIES["kk_body"]},
             "body": BODIES["body"], "title": approved["title"], "claims": CLAIMS},
        )
        self.assertEqual(updated["revision"], approved["revision"] + 1)
        for field in ("status", "report", "approved_revision", "claims", "review_note"):
            self.assertEqual(updated[field], approved[field])
        history = self.db.history(self.id)
        self.assertIsNone(history[-2]["snapshot"]["review_base"])
        self.assertEqual(history[-1]["action"], "review")
        self.assertEqual(history[-1]["snapshot"]["review_base"], {"kk_body": BODIES["kk_body"]})
        self.assertEqual(self.db.get(self.id), updated)

    def test_legacy_noop_revise_still_resets_approval(self):
        approved = self.approved()
        updated = self.db.revise(self.id, approved["revision"], {"body": approved["body"]})
        self.assertEqual(updated["status"], "draft")
        self.assertIsNone(updated["approved_revision"])
        self.assertEqual(self.db.history(self.id)[-1]["action"], "edited")

    def test_text_change_still_resets_approval(self):
        approved = self.approved()
        updated = self.db.revise(
            self.id, approved["revision"],
            {"body": approved["body"] + " ", "review_base": {"body": approved["body"]}},
        )
        self.assertEqual(updated["status"], "draft")
        self.assertIsNone(updated["report"])
        self.assertIsNone(updated["approved_revision"])
        self.assertEqual(updated["claims"], [{"id": "c1", "verdict": "unchecked"}])
        self.assertEqual(self.db.history(self.id)[-1]["action"], "edited")

    def test_source_value_type_change_still_resets_readiness(self):
        material = self.db.revise(self.id, 1, {"sources": [{"id": "s1", "priority": True}]})
        ready = self.db.save_result(self.id, material["revision"], {}, READY)
        updated = self.db.revise(self.id, ready["revision"], {
            "sources": [{"id": "s1", "priority": 1}], "review_base": None,
        })
        self.assertEqual(updated["status"], "draft")
        self.assertIs(type(updated["sources"][0]["priority"]), int)

    def test_approve_blocked_with_pending_changes(self):
        ready = self.db.save_result(self.id, 1, {"kk_body": BODIES["kk_body"]}, READY)
        with self.assertRaisesRegex(ValueError, "^Примите или отклоните правки: казахский$"):
            self.db.review(self.id, ready["revision"], "approve")
        self.assertEqual(self.db.get(self.id)["revision"], ready["revision"])

    def test_approve_lists_all_pending_languages_in_display_order(self):
        ready = self.db.save_result(
            self.id, 1, {"en_body": "New", "kk_body": "Жаңа", "body": "Новый"}, READY,
        )
        with self.assertRaisesRegex(
            ValueError, "^Примите или отклоните правки: русский, казахский, английский$",
        ):
            self.db.review(self.id, ready["revision"], "approve")

    def test_approve_allowed_when_base_equals_text(self):
        ready = self.db.save_result(self.id, 1, BODIES, READY)
        accepted = self.db.revise(self.id, ready["revision"], {"review_base": BODIES})
        approved = self.db.review(self.id, accepted["revision"], "approve")
        self.assertEqual(approved["status"], "approved")
        self.assertEqual(approved["approved_revision"], accepted["revision"])

    def test_approval_endpoint_requires_review_even_with_valid_evidence(self):
        app = self.application()
        fixture = evidence_fixtures.EvidenceTests().material()
        material = self.db.revise(self.id, 1, fixture)
        changed_body = fixture["kk_body"] + "."
        ready = self.db.save_result(
            self.id, material["revision"], {"kk_body": changed_body, "claims": fixture["claims"]}, READY,
        )
        path = f"/api/materials/{self.id}"
        status, error = app.dispatch("POST", path + "/review", {"revision": ready["revision"], "action": "approve"})
        self.assertEqual((status, error), (422, {"error": "Примите или отклоните правки: казахский"}))
        status, accepted = app.dispatch("PATCH", path, {
            "revision": ready["revision"], "changes": {"review_base": {"kk_body": changed_body}},
        })
        self.assertEqual(status, 200, accepted)
        status, approved = app.dispatch("POST", path + "/review", {"revision": accepted["revision"], "action": "approve"})
        self.assertEqual(status, 200, approved)
        self.assertEqual(approved["status"], "approved")

    def test_save_result_sets_base_once(self):
        ready = self.db.save_result(
            self.id, 1, {"body": BODIES["body"], "kk_body": "Жаңа", "title": "Проверено"}, READY,
        )
        self.assertEqual(ready["review_base"], {"kk_body": ""})
        updated = self.db.save_result(
            self.id, ready["revision"], {"kk_body": "Тағы жаңа", "en_body": "New"}, READY,
        )
        self.assertEqual(updated["review_base"], {"kk_body": "", "en_body": ""})
        self.assertEqual(updated["kk_body"], "Тағы жаңа")
        self.assertEqual(updated["en_body"], "New")

    def test_second_model_run_adds_missing_language_to_base(self):
        first = self.db.save_result(self.id, 1, {"body": "Новый русский"}, READY)
        self.assertEqual(first["review_base"], {"body": BODIES["body"]})
        prepared = self.db.revise(self.id, first["revision"], {"kk_body": "ескі"})
        prepared = self.db.save_result(self.id, prepared["revision"], {}, READY)
        second = self.db.save_result(self.id, prepared["revision"], {"kk_body": "жаңа"}, READY)
        self.assertEqual(second["review_base"]["kk_body"], "ескі")
        self.assertEqual(second["review_base"]["body"], BODIES["body"])
        with self.assertRaisesRegex(ValueError, "казахский"):
            self.db.review(self.id, second["revision"], "approve")

    def test_second_model_run_keeps_existing_base_language(self):
        first = self.db.save_result(self.id, 1, {"body": "Первая правка"}, READY)
        second = self.db.save_result(self.id, first["revision"], {"body": "Вторая правка"}, READY)
        self.assertEqual(second["review_base"], {"body": BODIES["body"]})

    def test_save_result_fills_explicit_empty_base_for_changed_language(self):
        material = self.db.revise(self.id, 1, {"review_base": {}})
        updated = self.db.save_result(
            self.id, material["revision"], {"kk_body": "Жаңа", "review_base": None}, READY,
        )
        self.assertEqual(updated["review_base"], {"kk_body": ""})

    def test_save_result_captures_prior_text_even_when_given_another_base(self):
        ready = self.db.save_result(
            self.id, 1, {"kk_body": "Жаңа", "review_base": {"kk_body": "Жаңа"}}, READY,
        )
        self.assertEqual(ready["review_base"], {"kk_body": ""})

    def test_save_result_without_body_delta_leaves_base_unset(self):
        ready = self.db.save_result(self.id, 1, {"body": BODIES["body"], "claims": CLAIMS}, READY)
        self.assertIsNone(ready["review_base"])

    def test_invalid_review_base_rejected(self):
        for bad in ("", True, [], {"title": "Текст"}, {"body": None}, {"kk_body": 1}, {42: "Текст"}):
            with self.subTest(base=bad):
                changes = {"review_base": bad}
                for mutate in (
                    lambda: self.db.revise(self.id, 1, changes),
                    lambda: self.db.save_result(self.id, 1, changes, READY),
                    lambda: self.db.put_draft(self.id, 1, changes, CLIENT),
                ):
                    with self.assertRaisesRegex(ValueError, "^Неверная основа правок$"):
                        mutate()
        self.assertEqual(self.db.get(self.id)["revision"], 1)
        self.assertIsNone(self.db.get_draft(self.id))

    def test_draft_accepts_review_base_object(self):
        app = self.application()
        path = f"/api/materials/{self.id}/draft"
        for base in ({"body": "Русский", "kk_body": "Қазақша", "en_body": ""}, {}, None):
            with self.subTest(base=base):
                data = {"body": "Текст", "review_base": base}
                status, draft = app.dispatch(
                    "PUT", path, {"base_revision": 1, "data": data, "client_id": CLIENT},
                )
                self.assertEqual(status, 200, draft)
                self.assertEqual(app.dispatch("GET", path, {})[1]["data"], data)

    def test_legacy_rows_hydrate_without_rewrite(self):
        with self.db.connect() as con:
            for table in ("materials", "revisions"):
                con.execute(f"UPDATE {table} SET data=json_remove(data,'$.review_base')")
        reopened = Store(self.db.path)
        self.assertIsNone(reopened.get(self.id)["review_base"])
        self.assertIsNone(reopened.history(self.id)[0]["snapshot"]["review_base"])
        with reopened.connect() as con:
            for table in ("materials", "revisions"):
                data = json.loads(con.execute(f"SELECT data FROM {table}").fetchone()[0])
                self.assertNotIn("review_base", data)

    def test_review_only_revisions_keep_variant_and_queued_delivery_current(self):
        app = self.application()
        connection = FixturePostiz()
        app.distribution.connection = connection
        material = self.approved()
        path = f"/api/materials/{self.id}"
        status, variant = app.dispatch("POST", path + "/variants", {"language": "kk", "platform": "telegram"})
        self.assertEqual(status, 201, variant)
        variant = app.distribution.approve_variant(variant["id"], variant["revision"])
        queued = app.distribution.schedule(variant["id"], variant["revision"], "account", DUE, "connection-1", True)
        for base in ({"kk_body": BODIES["kk_body"]}, None):
            status, material = app.dispatch(
                "PATCH", path, {"revision": material["revision"], "changes": {"review_base": base}},
            )
            self.assertEqual(status, 200, material)
        status, same = app.dispatch("POST", path + "/variants", {"language": "kk", "platform": "telegram"})
        self.assertEqual(status, 201, same)
        self.assertEqual(same["id"], variant["id"])
        self.assertTrue(app.dispatch("GET", path + "/variants", {})[1][0]["source_current"])
        status, displayed = app.dispatch("GET", f"/api/variants/{variant['id']}", {})
        self.assertEqual(status, 200, displayed)
        self.assertTrue(displayed["source_current"])
        self.assertEqual(displayed["status"], "approved")
        sent, = app.distribution.process_due(DUE)
        self.assertEqual((sent["id"], sent["status"]), (queued["id"], "submitted"))
        self.assertEqual(connection.posts, [("account", "telegram", BODIES["kk_body"])])

    def test_review_only_revision_does_not_renew_publication_approval(self):
        app = self.application()
        connection = FixturePostiz()
        app.distribution.connection = connection
        material = self.approved()
        variant = app.distribution.create_variant(self.id, "kk", "telegram")
        variant = app.distribution.approve_variant(variant["id"], variant["revision"])
        app.distribution.schedule(variant["id"], variant["revision"], "account", DUE, "connection-1", True)
        with patch("studio.store.now", return_value="2026-11-30T04:00:00+00:00"):
            self.db.revise(self.id, material["revision"], {"review_base": None})
        delivery, = app.distribution.process_due("2026-12-01T04:00:00Z")
        self.assertEqual(delivery["status"], "blocked")
        self.assertIn("более 7 дней", delivery["error"])
        self.assertEqual(connection.posts, [])

    def test_source_edit_makes_old_variant_stale_even_after_reapproval_and_metadata_edit(self):
        app = self.application()
        material = self.approved()
        old = app.distribution.create_variant(self.id, "kk", "telegram")
        edited = self.db.revise(
            self.id, material["revision"], {"sources": [{"id": "changed"}], "review_base": None},
        )
        ready = self.db.save_result(self.id, edited["revision"], {}, READY)
        approved = self.db.review(self.id, ready["revision"], "approve")
        self.db.revise(self.id, approved["revision"], {"review_base": None})
        self.assertFalse(app.distribution.get_variant(old["id"])["source_current"])
        with self.assertRaisesRegex(ValueError, STALE):
            app.distribution.approve_variant(old["id"], old["revision"])
        self.assertNotEqual(app.distribution.create_variant(self.id, "kk", "telegram")["id"], old["id"])

    def test_missing_review_history_makes_variant_stale(self):
        app = self.application()
        material = self.approved()
        variant = app.distribution.create_variant(self.id, "kk", "telegram")
        first = self.db.revise(self.id, material["revision"], {"review_base": {}})
        self.db.revise(self.id, first["revision"], {"review_base": None})
        with self.db.connect() as con:
            con.execute("DELETE FROM revisions WHERE material_id=? AND revision=?", (self.id, first["revision"]))
        self.assertFalse(app.distribution.get_variant(variant["id"])["source_current"])
        with self.assertRaisesRegex(ValueError, STALE):
            app.distribution.approve_variant(variant["id"], variant["revision"])

    def ready_project(self, app):
        project = {"status": "ready_for_review", "audit": {"example": True}}
        with self.db.connect() as con:
            con.execute("INSERT INTO publication_projects VALUES(?,?,?)",
                        (self.id, "https://example.org/source", json.dumps(project)))
        ready = self.db.save_result(self.id, 1, BODIES, READY, project_audit=True)
        app.projects._update(self.id, verified_revision=ready["revision"])
        return ready

    def test_project_status_follows_the_material(self):
        app = self.application()
        ready = self.ready_project(app)
        accepted = self.db.revise(self.id, ready["revision"], {"review_base": BODIES})
        current = app.projects.get(self.id)
        self.assertNotIn("audit", current)
        # No claims yet: one decision is left, so the project is prepared, not ready.
        self.assertEqual((current["status"], current["decisions_left"]), ("prepared", 1))
        approved = self.db.review(self.id, accepted["revision"], "approve")
        self.assertEqual(app.projects.get(self.id)["status"], "approved")
        self.db.revise(self.id, approved["revision"], {"body": "Новый текст"})
        self.assertEqual(app.projects.get(self.id)["status"], "prepared")

    def test_variant_requires_real_approval_anchor(self):
        app = self.application()
        approved = self.approved()
        with self.db.connect() as con:
            con.execute("UPDATE revisions SET action='review' WHERE material_id=? AND revision=?", (self.id, approved['revision']))
        with self.assertRaisesRegex(ValueError, STALE):
            app.distribution.create_variant(self.id, 'kk', 'telegram')

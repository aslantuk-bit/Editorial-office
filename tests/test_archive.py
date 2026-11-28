import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from studio import editorial, server
from studio.distribution import Distribution
from studio.store import Conflict, Store

DUE = "2026-11-23T09:30:00+05:00"
VOLATILE = {"revision", "updated_at", "archived_at"}


class Connection:
    revision = "connection-1"

    def public(self):
        return {"revision": self.revision, "configured": True, "key_present": True, "base_url": "http://127.0.0.1:5000"}

    def client(self, expected_revision=None):
        return self


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Store(Path(tmp.name) / "studio.db")
        self.service = Distribution(self.db, Connection())
        m = self.db.create("Материал", "technology", "Оригинал")
        m = self.db.revise(m["id"], m["revision"], {"kk_body": "Қазақша мәтін.", "en_body": "English copy"})
        m = self.db.save_result(m["id"], m["revision"], {}, {"status": "ready_for_review", "findings": []})
        with patch("studio.store.now", return_value="2026-11-23T04:00:00+00:00"):
            m = self.db.review(m["id"], m["revision"], "approve")
        self.material = m

    def archive(self, m=None):
        m = m or self.db.get(self.material["id"])
        return self.db.archive(m["id"], m["revision"], True)

    def test_old_records_hydrate_without_archive_stamp(self):
        self.assertIsNone(self.db.get(self.material["id"])["archived_at"])

    def test_archive_writes_one_revision_and_keeps_content(self):
        before = self.db.get(self.material["id"])
        after = self.archive(before)
        self.assertEqual(after["revision"], before["revision"] + 1)
        self.assertTrue(after["archived_at"])
        for key in before:
            if key not in VOLATILE:
                self.assertEqual(json.dumps(after[key], sort_keys=True), json.dumps(before[key], sort_keys=True), key)
        history = self.db.history(before["id"])
        self.assertEqual(history[-1]["action"], "archived")
        self.assertEqual(len(history), before["revision"] + 1)

    def test_restore_round_trip_equals_original(self):
        before = self.db.get(self.material["id"])
        archived = self.archive(before)
        restored = self.db.archive(before["id"], archived["revision"], False)
        self.assertEqual(self.db.history(before["id"])[-1]["action"], "restored")
        self.assertIsNone(restored["archived_at"])
        self.assertEqual({k: v for k, v in restored.items() if k not in VOLATILE},
                         {k: v for k, v in before.items() if k not in VOLATILE})
        self.assertEqual(restored["revision"], before["revision"] + 2)

    def test_wrong_revision_conflicts(self):
        with self.assertRaises(Conflict):
            self.db.archive(self.material["id"], self.material["revision"] - 1, True)
        self.assertIsNone(self.db.get(self.material["id"])["archived_at"])

    def test_archive_flag_must_be_boolean_and_state_must_change(self):
        with self.assertRaises(ValueError):
            self.db.archive(self.material["id"], self.material["revision"], "yes")
        with self.assertRaises(ValueError):
            self.db.archive(self.material["id"], self.material["revision"], False)
        archived = self.archive()
        with self.assertRaises(ValueError):
            self.db.archive(archived["id"], archived["revision"], True)

    def test_archived_material_refuses_edits(self):
        archived = self.archive()
        for call in (
            lambda: self.db.revise(archived["id"], archived["revision"], {"body": "Новое"}),
            lambda: self.db.save_result(archived["id"], archived["revision"], {}, {"status": "ready_for_review", "findings": []}),
            lambda: self.db.review(archived["id"], archived["revision"], "defer"),
        ):
            with self.assertRaises(ValueError) as caught:
                call()
            self.assertEqual(str(caught.exception), "Материал в архиве")
        self.assertEqual(self.db.get(archived["id"])["revision"], archived["revision"])

    def test_archived_material_refuses_variant_and_schedule(self):
        draft = self.service.create_variant(self.material["id"], "kk", "telegram")
        variant = self.service.approve_variant(draft["id"], draft["revision"])
        self.archive()
        with self.assertRaises(ValueError) as caught:
            self.service.create_variant(self.material["id"], "ru", "telegram")
        self.assertEqual(str(caught.exception), "Материал в архиве")
        with self.assertRaises(ValueError) as caught:
            self.service.schedule(variant["id"], variant["revision"], "account", DUE, "connection-1", armed=True)
        self.assertEqual(str(caught.exception), "Материал в архиве")

    def test_archive_refused_with_scheduled_or_inflight_delivery(self):
        draft = self.service.create_variant(self.material["id"], "kk", "telegram")
        variant = self.service.approve_variant(draft["id"], draft["revision"])
        delivery = self.service.schedule(variant["id"], variant["revision"], "account", DUE, "connection-1", armed=True)
        current = self.db.get(self.material["id"])
        for status in ("queued", "processing", "dispatching"):
            with self.db.connect() as con:
                con.execute("UPDATE publication_deliveries SET status=? WHERE id=?", (status, delivery["id"]))
            with self.assertRaises(ValueError) as caught:
                self.db.archive(current["id"], current["revision"], True)
            self.assertEqual(str(caught.exception), "Сначала отмените запланированную публикацию")
        self.assertIsNone(self.db.get(current["id"])["archived_at"])
        for status in ("submitted", "published", "unknown", "cancelled"):
            with self.db.connect() as con:
                con.execute("UPDATE publication_deliveries SET status=? WHERE id=?", (status, delivery["id"]))
            self.assertTrue(self.db.archive(current["id"], current["revision"], True)["archived_at"], status)
            archived = self.db.get(current["id"])
            self.db.archive(archived["id"], archived["revision"], False)
            current = self.db.get(current["id"])
        self.assertTrue(self.db.archive(current["id"], current["revision"], True)["archived_at"])

    def test_archive_refused_while_model_job_runs(self):
        for status in ("queued", "running"):
            self.db.job("j1", {"id": "j1", "material_id": self.material["id"], "status": status})
            with self.assertRaises(ValueError) as caught:
                self.archive()
            self.assertEqual(str(caught.exception), "Дождитесь окончания работы модели")
        self.db.job("j1", {"id": "j1", "material_id": self.material["id"], "status": "done"})
        self.assertTrue(self.archive()["archived_at"])

    def test_project_prepare_refused_for_archived_material(self):
        from studio.projects import Projects
        app = server.Application(self.db)
        archived = self.archive()
        with self.assertRaises(ValueError) as caught:
            app.projects.prepare(archived["id"], {})
        self.assertEqual(str(caught.exception), "Материал в архиве")
        self.assertEqual(self.db.get(archived["id"])["revision"], archived["revision"])

    def test_server_draft_stays_untouched(self):
        self.db.put_draft(self.material["id"], self.material["revision"], {"body": "Черновик"}, "client-12345")
        archived = self.archive()
        draft = self.db.get_draft(archived["id"])
        self.assertEqual(draft["data"], {"body": "Черновик"})
        self.db.archive(archived["id"], archived["revision"], False)
        self.assertEqual(self.db.get_draft(archived["id"])["data"], {"body": "Черновик"})

    def test_overview_excludes_archived_but_list_and_dedupe_keep_them(self):
        topic = self.db.create("Тема", "life", origin_url="https://example.com/a")
        self.archive(topic)
        self.assertEqual(editorial.dashboard(self.db)["total"], 1)
        self.assertNotIn(topic["id"], [x["id"] for x in editorial.dashboard(self.db)["recent"]])
        self.assertIn(topic["id"], [m["id"] for m in self.db.list()])
        self.assertEqual(self.db.create("Тема снова", "life", origin_url="https://example.com/a")["id"], topic["id"])

    def test_archive_and_restore_keep_approval_and_variant_current(self):
        from studio.store import approved_review_since, review_only_since
        draft = self.service.create_variant(self.material["id"], "kk", "telegram")
        variant = self.service.approve_variant(draft["id"], draft["revision"])
        archived = self.archive()
        restored = self.db.archive(archived["id"], archived["revision"], False)
        self.assertEqual(restored["status"], "approved")
        self.assertEqual(restored["approved_revision"], self.material["approved_revision"])
        with self.db.connect() as con:
            self.assertTrue(approved_review_since(con, restored["id"], restored["approved_revision"], restored["revision"]))
            self.assertTrue(review_only_since(con, restored["id"], restored["approved_revision"] + 1, restored["revision"]))
        shown = {v["id"]: v for v in self.service.variants()}[variant["id"]]
        self.assertTrue(shown["source_current"])
        self.assertEqual(shown["status"], "approved")
        self.assertTrue(self.service.variant_export(variant["id"]))
        self.service.create_variant(self.material["id"], "ru", "telegram")
        self.service.schedule(variant["id"], variant["revision"], "account", DUE, "connection-1", armed=True)

    def test_variant_listing_survives_archived_material(self):
        draft = self.service.create_variant(self.material["id"], "kk", "telegram")
        variant = self.service.approve_variant(draft["id"], draft["revision"])
        self.archive()
        shown = {v["id"]: v for v in self.service.variants()}[variant["id"]]
        self.assertFalse(shown["source_current"])
        self.assertEqual(shown["status"], "stale")
        with self.assertRaises(Conflict) as caught:
            self.service.variant_export(variant["id"])
        self.assertEqual(str(caught.exception), "Материал в архиве")
        app = server.Application(self.db)
        status, _ = app.dispatch("GET", "/api/variants", None)
        self.assertEqual(status, 200)

    def test_daily_reports_archived_match(self):
        from studio import daily
        import copy
        item = {"title": "Право", "url": "https://example.com/story", "published_at": "2026-11-23T10:00:00+00:00", "freshness": "in_window"}
        source = {"id": "s", "url": item["url"], "title": "Право", "text": "Текст.", "read_status": "read", "provenance": "direct"}
        self.db.set_setting("feeds", ["https://example.com/rss"])

        def reader(url):
            # the same story appears (and is archived) while the run reads sources
            m = self.db.create("Право", "technology", origin_url=daily.canonical_url(item["url"]))
            self.archive(m)
            return copy.deepcopy(source)
        model = type("M", (), {"complete": lambda self, messages, schema=None: {"selected_url": item["url"], "category": "technology", "angle": "а", "reason": "п", "support_urls": []}})()
        svc = daily.DailyDraft(self.db, model, discoverer=lambda f: {"candidates": [item], "coverage": [], "checked_at": "2026-11-23T10:00:00+00:00"}, reader=reader)
        result = svc.run("2026-11-23", "run1")
        self.assertEqual(result["outcome"], "existing")
        self.assertIn("в архиве", result["message"])

    def test_overview_keeps_published_count_for_archived_material(self):
        stamp = editorial.datetime.now(editorial.timezone.utc).isoformat()
        with self.db.connect() as con:
            con.execute("INSERT INTO publication_deliveries(id,variant_id,variant_revision,material_id,source_revision,platform,language,content,content_hash,target_id,scheduled_at,connection_revision,armed,status,created_at,updated_at) VALUES ('d','v',1,?,1,'telegram','ru','x','h','t',?,'c',1,'published',?,?)", (self.material["id"], stamp, stamp, stamp))
        self.archive()
        balance = editorial.balance(self.db)
        self.assertEqual(sum(balance["published"].values()), 1)
        self.assertEqual(sum(balance["approved"].values()), 0)
        self.assertEqual(editorial.dashboard(self.db)["total"], 0)

    def test_routes_archive_and_refuse_jobs(self):
        app = server.Application(self.db)
        m = self.db.get(self.material["id"])
        status, result = app.dispatch("POST", "/api/materials/" + m["id"] + "/archive", {"revision": m["revision"], "archived": True})
        self.assertEqual(status, 200)
        self.assertTrue(result["archived_at"])
        status, result = app.dispatch("POST", "/api/materials/" + m["id"] + "/jobs", {"revision": result["revision"], "task": "check"})
        self.assertEqual((status, result["error"]), (422, "Материал в архиве"))
        status, _ = app.dispatch("POST", "/api/materials/" + m["id"] + "/archive", {"revision": 1, "archived": False})
        self.assertEqual(status, 409)


if __name__ == "__main__":
    unittest.main()

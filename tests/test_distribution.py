import concurrent.futures
import tempfile
import threading
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from studio.postiz import DeliveryRejected

from studio.store import Conflict, Store
from studio.distribution import Distribution


DUE = "2026-11-23T09:30:00+05:00"
LATER = "2026-11-23T10:00:00+05:00"


class FixturePostiz:
    def __init__(self):
        self.revision = "connection-1"
        self.posts = []
        self.reply = {"post_id": "p-1", "integration_id": "account"}
        self.before_post = None

    def public(self):
        return {"revision": self.revision, "configured": True, "key_present": True,
                "base_url": "http://127.0.0.1:5000"}

    def client(self, expected_revision=None):
        if self.revision != expected_revision:
            raise Conflict("profile changed")
        return self

    def create_post(self, target, platform, content, text_format='plain'):
        if self.before_post:
            self.before_post()
        self.posts.append((target, platform, content))
        if isinstance(self.reply, BaseException):
            raise self.reply
        return self.reply


class DistributionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Store(Path(tmp.name) / "studio.db")
        self.connection = FixturePostiz()
        self.service = Distribution(self.db, self.connection)
        self.material = self.db.create("Материал", "technology", "Оригинал")
        self.material = self.db.revise(
            self.material["id"], self.material["revision"],
            {"kk_body": "Қазақша\n\nМәтін.\n", "en_body": "English copy"},
        )
        self.material = self.db.save_result(
            self.material["id"], self.material["revision"], {},
            {"status": "ready_for_review", "findings": []})
        with patch("studio.store.now", return_value="2026-11-23T04:00:00+00:00"):
            self.material = self.db.review(self.material["id"], self.material["revision"], "approve")

    def variant(self, language="kk", platform="telegram"):
        return self.service.create_variant(self.material["id"], language, platform)

    def approved(self):
        draft = self.variant()
        return self.service.approve_variant(draft["id"], draft["revision"])

    def schedule(self, variant, **overrides):
        params = dict(target_id="account", scheduled_at=DUE, connection_revision="connection-1", armed=True)
        params.update(overrides)
        return self.service.schedule(variant["id"], variant["revision"], **params)

    def test_variant_saves_exact_language_and_preserves_approval_revision(self):
        variant = self.variant()
        self.assertEqual(variant["source_revision"], self.material["revision"])
        self.assertEqual(variant["content"], "Қазақша\n\nМәтін.\n")
        self.assertEqual(self.variant()["id"], variant["id"])
        self.assertEqual(self.variant("en", "linkedin")["content"], "English copy")
        edited = self.service.edit_variant(variant["id"], variant["revision"], "  <&>\nҚазақша\n")
        with self.assertRaises(Conflict):
            self.service.approve_variant(variant["id"], variant["revision"])
        with self.assertRaises(ValueError):
            self.service.variant_export(variant["id"])
        approved = self.service.approve_variant(edited["id"], edited["revision"])
        self.assertEqual(approved["approved_revision"], approved["revision"])
        self.assertEqual(self.service.variant_export(approved["id"])["text"], "  <&>\nҚазақша\n")
        self.assertEqual(len(self.service.variants(self.material["id"])), 2)
        self.assertEqual(self.service.variants("unknown"), [])

    def test_export_of_markdown_variant_is_plain(self):
        from studio.formatting import markdown_to_plain
        content = "**Жирный** текст\n\n## Заголовок"
        draft = self.variant()
        self.assertEqual(draft["format"], "markdown")
        edited = self.service.edit_variant(draft["id"], draft["revision"], content)
        approved = self.service.approve_variant(edited["id"], edited["revision"])
        text = self.service.variant_export(approved["id"])["text"]
        self.assertEqual(text, markdown_to_plain(content))
        self.assertNotIn("**", text)
        self.assertNotIn("##", text)
        plain = self.variant("en", "linkedin")
        self.assertEqual(plain["format"], "plain")
        edited = self.service.edit_variant(plain["id"], plain["revision"], "**x** ## y")
        approved = self.service.approve_variant(edited["id"], edited["revision"])
        self.assertEqual(self.service.variant_export(approved["id"])["text"], "**x** ## y")

    def test_unapproved_or_unsupported_material_cannot_enter_publication(self):
        draft = self.db.create("Другой", "life", "Текст")
        with self.assertRaises(ValueError):
            self.service.create_variant(draft["id"], "ru", "facebook")
        for lang, platform in [("fr", "linkedin"), ("kk", "other")]:
            with self.assertRaises(ValueError):
                self.variant(lang, platform)
        with self.assertRaises(ValueError):
            self.schedule(self.variant())

    def test_edited_variant_revokes_consent_without_changing_delivery_snapshot(self):
        approved = self.approved()
        queued = self.schedule(approved)
        edited = self.service.edit_variant(approved["id"], approved["revision"], "Өзгеріс")
        self.assertEqual(edited["status"], "draft")
        row = self.service.process_due(DUE)[0]
        self.assertEqual((row["id"], row["status"], row["content"]),
                         (queued["id"], "blocked", "Қазақша\n\nМәтін.\n"))
        self.assertEqual(self.connection.posts, [])
        with self.assertRaises(ValueError):
            self.schedule(edited)

    def test_updated_material_blocks_even_after_base_reapproval(self):
        approved = self.approved()
        queued = self.schedule(approved)
        changed = self.db.revise(self.material["id"], self.material["revision"], {"notes": "правка"})
        ready = self.db.save_result(changed["id"], changed["revision"], {},
                                    {"status": "ready_for_review", "findings": []})
        self.db.review(ready["id"], ready["revision"], "approve")
        self.assertEqual(self.service.process_due(DUE)[0]["status"], "blocked")
        with self.assertRaises(ValueError):
            self.service.variant_export(approved["id"])
        self.assertEqual(self.schedule(approved)["status"], "blocked")
        with self.assertRaises(ValueError):
            self.schedule(approved, scheduled_at=LATER)
        self.assertEqual(self.service.get_variant(approved["id"])["status"], "stale")
        self.assertEqual(self.service.variants(self.material["id"])[0]["status"], "stale")
        self.assertNotEqual(self.variant()["source_revision"], queued["source_revision"])
        self.assertEqual(self.connection.posts, [])

    def test_local_plan_requires_new_consent_and_new_time_after_cancel(self):
        approved = self.approved()
        self.service = Distribution(self.db)
        plan = self.schedule(approved, connection_revision="", armed=False)
        self.assertEqual(plan["status"], "planned")
        self.assertEqual(self.service.process_due(DUE), [])
        with self.assertRaises(ValueError):
            self.schedule(approved)
        self.service = Distribution(self.db, self.connection)
        with self.assertRaises(ValueError):
            self.schedule(approved)
        self.assertEqual(self.service.cancel_delivery(plan["id"])["status"], "cancelled")
        self.assertEqual(self.schedule(approved, connection_revision="", armed=False)["status"], "cancelled")
        next_row = self.schedule(approved, scheduled_at=LATER)
        self.assertNotEqual(plan["id"], next_row["id"])
        self.assertEqual(self.service.process_due(DUE), [])
        self.assertEqual(self.service.process_due(LATER)[0]["status"], "submitted")

    def test_aware_time_strict_arming_and_current_profile(self):
        approved = self.approved()
        for params in [{"scheduled_at": "2026-11-23T09:30"}, {"armed": "false"}, {"armed": 1},
                       {"target_id": " "}, {"connection_revision": "connection-0"}]:
            with self.subTest(params=params), self.assertRaises(ValueError):
                self.schedule(approved, **params)
        row = self.schedule(approved)
        self.connection.revision = "connection-2"
        self.assertEqual(self.service.process_due(DUE)[0]["status"], "blocked")
        self.assertEqual(self.service.get_delivery(row["id"])["connection_revision"], "connection-1")
        self.assertEqual(self.connection.posts, [])

    def test_concurrent_schedule_then_dispatch_happens_once_at_absolute_due_time(self):
        approved = self.approved()
        def submit(_):
            return self.schedule(approved)["id"]
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            ids = set(pool.map(submit, range(8)))
            self.assertEqual(len(ids), 1)
            self.assertEqual(self.service.process_due("2026-11-23T04:29:59Z"), [])
            results = list(pool.map(lambda _: self.service.process_due("2026-11-23T04:30:00Z"), range(8)))
        self.assertEqual(sum(map(len, results)), 1)
        result, = self.service.deliveries()
        self.assertEqual((result["status"], result["receipt"]), ("submitted", self.connection.reply))
        self.assertEqual(self.connection.posts, [("account", "telegram", "Қазақша\n\nМәтін.\n")])
        self.assertEqual(self.schedule(approved)["id"], result["id"])
        with self.assertRaises(ValueError):
            self.service.cancel_delivery(result["id"])

    def test_restart_mid_send_freezes_claim_and_concurrent_edit_does_not_wait_for_http(self):
        approved = self.approved()
        row = self.schedule(approved)
        entered, end = threading.Event(), threading.Event()
        def pause():
            entered.set()
            if not end.wait(4):
                raise TimeoutError()
        self.connection.before_post = pause
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            request = pool.submit(self.service.process_due, DUE)
            try:
                self.assertTrue(entered.wait(2))
                recovered = Distribution(self.db, self.connection)
                recovered.recover()
                self.assertEqual(recovered.get_delivery(row["id"])["status"], "unknown")
                edited = self.service.edit_variant(approved["id"], approved["revision"], "Обновление")
                changed = self.service.approve_variant(edited["id"], edited["revision"])
                with self.assertRaises(ValueError):
                    self.schedule(changed)
            finally:
                end.set()
            request.result(timeout=2)
        self.assertEqual(recovered.process_due(LATER), [])
        self.assertEqual(recovered.get_delivery(row["id"])["status"], "unknown")

    def test_bad_acknowledgement_freezes_item_and_redacts_diagnostics(self):
        approved = self.approved()
        row = self.schedule(approved)
        self.connection.reply = {"post_id": "p-1", "integration_id": "wrong-account"}
        changed, = self.service.process_due(DUE)
        self.assertEqual(changed["status"], "unknown")
        self.assertIsNone(changed["receipt"])
        self.assertEqual(self.service.process_due(LATER), [])
        self.assertEqual(self.schedule(approved)["id"], row["id"])

    def test_unexpected_transport_exception_never_retried_or_exposed(self):
        approved = self.approved()
        self.schedule(approved)
        self.connection.reply = RuntimeError("PRIVATE_PROVIDER_BODY")
        row, = self.service.process_due(DUE)
        self.assertEqual(row["status"], "unknown")
        self.assertNotIn("PRIVATE_PROVIDER_BODY", str(row))
        self.assertEqual(self.service.process_due(LATER), [])

    def test_overdue_worker_checks_freshness_on_dispatch_day(self):
        approved = self.approved()
        self.schedule(approved)
        row, = self.service.process_due("2026-12-01T04:00:00Z")
        self.assertEqual(row["status"], "blocked")
        self.assertIn("7", row["error"])
        self.assertEqual(self.connection.posts, [])

    def test_explicit_refusal_never_retries_or_leaks_provider_details(self):
        approved = self.approved()
        self.schedule(approved)
        self.connection.reply = DeliveryRejected("PRIVATE_PROVIDER_BODY")
        row, = self.service.process_due(DUE)
        self.assertEqual(row["status"], "failed")
        self.assertNotIn("PRIVATE_PROVIDER_BODY", str(row))
        self.assertEqual(self.service.process_due(LATER), [])

    def test_revision_is_required_and_true_is_not_a_revision(self):
        draft = self.variant()
        for revision in (True, None):
            with self.assertRaises(Conflict):
                self.service.approve_variant(draft["id"], revision)
        approved = self.approved()
        with self.assertRaises(Conflict):
            self.schedule({**approved, "revision": None})

    def test_later_claim_samples_wall_clock_after_previous_post(self):
        class Clock(datetime):
            current = "2026-11-30T03:59:59+00:00"

            @classmethod
            def now(cls, tz=None):
                return cls.fromisoformat(cls.current).astimezone(tz)

        first = self.approved()
        second = self.variant("en", "linkedin")
        second = self.service.approve_variant(second["id"], second["revision"])
        self.schedule(first)
        self.schedule(second, scheduled_at=LATER)
        self.connection.before_post = lambda: setattr(Clock, "current", "2026-11-30T04:00:01+00:00")
        with patch("studio.distribution.datetime", Clock):
            rows = self.service.process_due()
        self.assertEqual([row["status"] for row in rows], ["submitted", "blocked"])
        self.assertEqual(len(self.connection.posts), 1)

    def test_exact_replay_after_variant_edit_and_connection_removal_returns_submitted(self):
        version = self.approved()
        original = self.schedule(version)
        self.service.process_due(DUE)
        self.service.edit_variant(version["id"], version["revision"], "Новое")
        with patch.object(self.connection, "public", side_effect=RuntimeError("unavailable keychain")):
            replay = self.schedule(version)
        self.assertEqual((original["id"], "submitted"), (replay["id"], replay["status"]))
        with self.assertRaises(Conflict):
            self.schedule(version, scheduled_at=LATER)

    def test_planned_manual_confirmation_restarts_idempotently_and_does_not_publish(self):
        version = self.approved()
        plan = self.schedule(version, armed=False, connection_revision="")
        url = "https://t.me/example/12?view=1"
        confirmed = self.service.confirm_published(plan["id"], url, "Проверено вручную")
        self.assertEqual(confirmed["status"], "published")
        evidence = confirmed["confirmation"]
        self.assertEqual((evidence["url"], evidence["note"], evidence["previous_status"]),
                         (url, "Проверено вручную", "planned"))
        self.assertTrue(datetime.fromisoformat(evidence["confirmed_at"]).utcoffset() is not None)
        self.service = Distribution(self.db)
        self.assertEqual(self.service.confirm_published(plan["id"], url, "Проверено вручную"), confirmed)
        self.assertEqual(self.service.deliveries(), [confirmed])
        self.assertEqual(self.schedule(version, armed=False, connection_revision=""), confirmed)
        with self.assertRaises(Conflict):
            self.service.confirm_published(plan["id"], "https://t.me/example/13")
        self.assertEqual(self.service.process_due(DUE), [])
        self.assertEqual(self.connection.posts, [])

    def test_unknown_can_be_reconciled_locally_with_delivery_history(self):
        version = self.approved()
        self.schedule(version)
        self.connection.reply = TimeoutError()
        unknown, = self.service.process_due(DUE)
        confirmed = self.service.confirm_published(unknown["id"], "https://t.me/example/14")
        self.assertEqual(confirmed["status"], "published")
        self.assertEqual(confirmed["confirmation"]["previous_status"], "unknown")
        self.assertEqual(confirmed["confirmation"]["previous_error"], unknown["error"])
        self.assertIsNone(confirmed["error"])
        self.assertIsNone(confirmed["receipt"])
        with self.assertRaises(Conflict):
            self.schedule(version, scheduled_at=LATER)
        self.assertEqual(self.service.process_due(LATER), [])
        self.assertEqual(len(self.connection.posts), 1)

    def test_submitted_receipt_survives_confirmation_and_queued_cannot_be_marked_published(self):
        version = self.approved()
        queued = self.schedule(version)
        with self.assertRaises(Conflict):
            self.service.confirm_published(queued["id"], "https://t.me/example/12")
        self.service.process_due(DUE)
        for invalid in ["javascript:void(0)", "https://", "https://name:pass@example.org/post",
                        "https://example.org/\npost", "https://example.org:99999/post"]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.service.confirm_published(queued["id"], invalid)
        confirmed = self.service.confirm_published(queued["id"], "https://t.me/example/12")
        self.assertEqual(confirmed["receipt"], self.connection.reply)
        self.assertEqual(confirmed["confirmation"]["previous_status"], "submitted")
        self.assertEqual(len(self.connection.posts), 1)

    def test_confirmation_prevents_an_already_queued_identical_revised_copy_reaching_postiz(self):
        version = self.approved()
        manual = self.schedule(version, armed=False, connection_revision="")
        revision = self.service.edit_variant(version["id"], version["revision"], version["content"])
        revision = self.service.approve_variant(revision["id"], revision["revision"])
        self.schedule(revision)
        self.service.confirm_published(manual["id"], "https://t.me/example/12")
        row, = self.service.process_due(DUE)
        self.assertEqual(row["status"], "blocked")
        self.assertEqual(self.connection.posts, [])

    def test_reconnected_same_remote_channel_cannot_repeat_unknown_delivery(self):
        accounts=[{'id':'account','platform':'telegram','target':'-100123456','verified':True,'key_present':True}]
        self.connection.public=lambda:{'revision':'connection-1','configured':True,'accounts':accounts}
        approved=self.approved();first=self.schedule(approved)
        self.connection.reply=TimeoutError('unknown')
        self.assertEqual(self.service.process_due(DUE)[0]['status'],'unknown')
        accounts[:]=[{'id':'new-account','platform':'telegram','target':'-100123456','verified':True,'key_present':True}]
        with self.assertRaises(Conflict):self.schedule(approved,target_id='new-account',scheduled_at=LATER)

    def test_equivalent_api_origin_retains_duplicate_destination(self):
        accounts=[{'id':'account','platform':'api','target':'https://Publisher.Example.org:443','verified':True,'key_present':True}]
        self.connection.public=lambda:{'revision':'connection-1','configured':True,'accounts':accounts}
        draft=self.variant('kk','api');v=self.service.approve_variant(draft['id'],draft['revision']);self.schedule(v)
        self.connection.reply=TimeoutError('unknown');self.assertEqual(self.service.process_due(DUE)[0]['status'],'unknown')
        accounts[:]=[{'id':'new','platform':'api','target':'https://publisher.example.org/','verified':True,'key_present':True}]
        with self.assertRaises(Conflict):self.schedule(v,target_id='new',scheduled_at=LATER)

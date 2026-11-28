import http.client
import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

from studio import server
from studio.store import Store

DRAFT_KEYS = {"material_id", "base_revision", "data", "client_id", "updated_at"}
READY_REPORT = {"status": "ready_for_review", "findings": []}
CLIENT_A = "aaaaaaaa"
CLIENT_B = "bbbbbbbb"


class DraftStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / "db"
        self.store = Store(self.db)
        self.m = self.store.create("Тема", "life")
        self.id = self.m["id"]

    def test_put_get_roundtrip_unicode(self):
        body = "🙂 Қазақстан\r\n"
        data = {"body": body, "title": "Заголовок"}
        saved = self.store.put_draft(self.id, 1, data, CLIENT_A)
        self.assertEqual(saved["data"]["body"], body)
        got = self.store.get_draft(self.id)
        self.assertEqual(set(got), DRAFT_KEYS)
        self.assertEqual(got["material_id"], self.id)
        self.assertEqual(got["base_revision"], 1)
        self.assertEqual(got["client_id"], CLIENT_A)
        self.assertEqual(got["data"], data)
        self.assertEqual(got["data"]["body"], body)
        self.assertIsInstance(got["updated_at"], str)
        self.assertTrue(got["updated_at"])

    def test_put_returns_stored_draft_plus_flag(self):
        saved = self.store.put_draft(self.id, 1, {"body": "x"}, CLIENT_A)
        self.assertEqual(set(saved), DRAFT_KEYS | {"overwritten_other"})
        self.assertNotIn("overwritten_other", self.store.get_draft(self.id))

    def test_get_missing_draft_is_none(self):
        self.assertIsNone(self.store.get_draft(self.id))

    def test_accepts_all_allowed_keys_and_null_review_base(self):
        data = {"title": "T", "angle": "A", "category": "life", "body": "B",
                "kk_body": "K", "en_body": "E", "review_base": None}
        self.store.put_draft(self.id, 1, data, CLIENT_A)
        self.assertEqual(self.store.get_draft(self.id)["data"], data)

    def test_accepts_empty_data(self):
        self.store.put_draft(self.id, 1, {}, CLIENT_A)
        self.assertEqual(self.store.get_draft(self.id)["data"], {})

    def test_put_does_not_touch_material(self):
        before = self.store.get(self.id)
        history_len = len(self.store.history(self.id))
        self.store.put_draft(self.id, 1, {"body": "черновик", "title": "Новый"}, CLIENT_A)
        after = self.store.get(self.id)
        self.assertEqual(after["revision"], before["revision"])
        self.assertEqual(after["status"], before["status"])
        self.assertEqual(after["approved_revision"], before["approved_revision"])
        self.assertEqual(after["body"], before["body"])
        self.assertEqual(after["title"], before["title"])
        self.assertEqual(len(self.store.history(self.id)), history_len)

    def test_revise_deletes_draft(self):
        other = self.store.create("Другая", "life")
        self.store.put_draft(self.id, 1, {"body": "x"}, CLIENT_A)
        self.store.put_draft(other["id"], 1, {"body": "y"}, CLIENT_A)
        self.store.revise(self.id, 1, {"body": "сохранено"})
        self.assertIsNone(self.store.get_draft(self.id))
        self.assertIsNotNone(self.store.get_draft(other["id"]))

    def test_background_revise_preserves_draft_explicit_clears(self):
        self.store.put_draft(self.id, 1, {"body": "оригинал"}, CLIENT_A)
        self.store.revise(self.id, 1, {"notes": "фон"}, preserve_draft=True)
        self.store.revise(self.id, 2, {"sources": [{"id": "s"}]}, preserve_draft=True)
        got = self.store.get_draft(self.id)
        self.assertEqual(got["data"], {"body": "оригинал"})
        self.assertEqual(got["base_revision"], 1)
        self.store.revise(self.id, 3, {"body": "автор"})
        self.assertIsNone(self.store.get_draft(self.id))

    def test_failed_revise_keeps_draft(self):
        self.store.put_draft(self.id, 1, {"body": "x"}, CLIENT_A)
        with self.assertRaises(Exception):
            self.store.revise(self.id, 99, {"body": "stale"})
        self.assertIsNotNone(self.store.get_draft(self.id))

    def test_save_result_keeps_draft(self):
        self.store.put_draft(self.id, 1, {"body": "черновик"}, CLIENT_A)
        self.store.save_result(self.id, 1, {}, dict(READY_REPORT))
        got = self.store.get_draft(self.id)
        self.assertIsNotNone(got)
        self.assertEqual(got["data"], {"body": "черновик"})
        self.assertEqual(got["base_revision"], 1)

    def test_stale_base_accepted_future_rejected(self):
        self.store.revise(self.id, 1, {"body": "v2"})
        current = self.store.get(self.id)["revision"]
        self.store.put_draft(self.id, current - 1, {"body": "old base"}, CLIENT_A)
        self.assertEqual(self.store.get_draft(self.id)["base_revision"], current - 1)
        self.store.put_draft(self.id, current, {"body": "cur"}, CLIENT_A)
        self.assertEqual(self.store.get_draft(self.id)["base_revision"], current)
        with self.assertRaises(ValueError):
            self.store.put_draft(self.id, current + 1, {"body": "future"}, CLIENT_A)
        self.assertEqual(self.store.get_draft(self.id)["base_revision"], current)

    def test_rejects_bool_and_non_int_base_revision(self):
        for bad in (True, False, 1.0, "1", None, [1], {"a": 1}):
            with self.subTest(base=bad):
                with self.assertRaises(ValueError):
                    self.store.put_draft(self.id, bad, {"body": "x"}, CLIENT_A)
        self.assertIsNone(self.store.get_draft(self.id))

    def test_rejects_unknown_key(self):
        for key in ("notes", "sources", "status", "revision", "unknown", ""):
            with self.subTest(key=key):
                with self.assertRaises(ValueError):
                    self.store.put_draft(self.id, 1, {key: "x"}, CLIENT_A)
        with self.assertRaises(ValueError):
            self.store.put_draft(self.id, 1, {1: "x"}, CLIENT_A)
        self.assertIsNone(self.store.get_draft(self.id))

    def test_rejects_non_string(self):
        for key in ("title", "angle", "category", "body", "kk_body", "en_body"):
            for bad in (1, None, ["x"], {"a": "b"}, True, 1.5):
                with self.subTest(key=key, bad=bad):
                    with self.assertRaises(ValueError):
                        self.store.put_draft(self.id, 1, {key: bad}, CLIENT_A)
        self.assertIsNone(self.store.get_draft(self.id))

    def test_rejects_non_json_types(self):
        for bad in (object(), {1, 2}, b"bytes", float("nan")):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    self.store.put_draft(self.id, 1, {"body": bad}, CLIENT_A)
        self.assertIsNone(self.store.get_draft(self.id))

    def test_rejects_non_dict_data(self):
        for bad in (None, [], ["body"], "body", 1, True):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    self.store.put_draft(self.id, 1, bad, CLIENT_A)

    def test_review_base_rejects_invalid_values(self):
        for bad in ({"a": "b"}, "x", 1, [], False):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    self.store.put_draft(self.id, 1, {"review_base": bad}, CLIENT_A)
        self.assertIsNone(self.store.get_draft(self.id))

    def test_rejects_invalid_category(self):
        for bad in ("bad", "LIFE", "life ", "nonexistent-category"):
            with self.subTest(category=bad):
                with self.assertRaises(ValueError):
                    self.store.put_draft(self.id, 1, {"category": bad}, CLIENT_A)
        self.store.put_draft(self.id, 1, {"category": "life"}, CLIENT_A)
        self.assertEqual(self.store.get_draft(self.id)["data"], {"category": "life"})

    def test_rejects_invalid_client_id(self):
        bad_ids = ("abcdefg", "a" * 65, "", "bad id!!", "кириллица1", "aaaaaaaa\n",
                   "aaaa.aaaa", "aaaa/aaaa", 12345678, None, b"aaaaaaaa", ["aaaaaaaa"])
        for bad in bad_ids:
            with self.subTest(client_id=bad):
                with self.assertRaises(ValueError):
                    self.store.put_draft(self.id, 1, {"body": "x"}, bad)
        self.assertIsNone(self.store.get_draft(self.id))

    def test_accepts_boundary_client_ids(self):
        for good in ("abcdefgh", "A" * 64, "a-b_C-1234"):
            with self.subTest(client_id=good):
                self.store.put_draft(self.id, 1, {"body": "x"}, good)
                self.assertEqual(self.store.get_draft(self.id)["client_id"], good)

    def test_rejects_oversize(self):
        self.store.put_draft(self.id, 1, {"body": "остаётся"}, CLIENT_A)
        with self.assertRaises(ValueError):
            self.store.put_draft(self.id, 1, {"body": "a" * 2_000_001}, CLIENT_A)
        self.assertEqual(self.store.get_draft(self.id)["data"], {"body": "остаётся"})

    def test_rejects_oversize_multibyte(self):
        # 1 000 001 Cyrillic chars are > 2 000 000 bytes when UTF-8 encoded.
        with self.assertRaises(ValueError):
            self.store.put_draft(self.id, 1, {"body": "ж" * 1_000_001}, CLIENT_A)
        self.assertIsNone(self.store.get_draft(self.id))

    def test_accepts_large_draft_under_limit(self):
        body = "a" * 1_500_000
        self.store.put_draft(self.id, 1, {"body": body}, CLIENT_A)
        self.assertEqual(self.store.get_draft(self.id)["data"]["body"], body)

    def test_unknown_material_keyerror(self):
        with self.assertRaises(KeyError):
            self.store.put_draft("missing-id", 1, {"body": "x"}, CLIENT_A)

    def test_overwritten_other_flag(self):
        first = self.store.put_draft(self.id, 1, {"body": "1"}, CLIENT_A)
        self.assertIs(first["overwritten_other"], False)
        again_a = self.store.put_draft(self.id, 1, {"body": "1b"}, CLIENT_A)
        self.assertIs(again_a["overwritten_other"], False)
        second = self.store.put_draft(self.id, 1, {"body": "2"}, CLIENT_B)
        self.assertIs(second["overwritten_other"], True)
        repeat = self.store.put_draft(self.id, 1, {"body": "3"}, CLIENT_B)
        self.assertIs(repeat["overwritten_other"], False)
        self.assertEqual(self.store.get_draft(self.id)["client_id"], CLIENT_B)

    def test_put_replaces_single_draft(self):
        self.store.put_draft(self.id, 1, {"body": "1", "title": "t"}, CLIENT_A)
        self.store.put_draft(self.id, 1, {"body": "2"}, CLIENT_A)
        self.assertEqual(self.store.get_draft(self.id)["data"], {"body": "2"})

    def test_delete_draft(self):
        self.store.put_draft(self.id, 1, {"body": "x"}, CLIENT_A)
        self.assertEqual(self.store.delete_draft(self.id), {"deleted": True})
        self.assertIsNone(self.store.get_draft(self.id))
        self.assertEqual(self.store.delete_draft(self.id), {"deleted": True})

    def test_delete_draft_keeps_other_windows_draft(self):
        saved = self.store.put_draft(self.id, 1, {"body": "x"}, CLIENT_A)
        other = {"client_id": CLIENT_B, "updated_at": saved["updated_at"]}
        self.assertEqual(self.store.delete_draft(self.id, seen=other), {"deleted": False, "kept_other": True})
        self.assertIsNotNone(self.store.get_draft(self.id))
        stale = {"client_id": CLIENT_A, "updated_at": "1999-01-01T00:00:00+00:00"}
        self.assertEqual(self.store.delete_draft(self.id, seen=stale), {"deleted": False, "kept_other": True})
        self.assertIsNotNone(self.store.get_draft(self.id))
        mine = {"client_id": CLIENT_A, "updated_at": saved["updated_at"]}
        self.assertEqual(self.store.delete_draft(self.id, seen=mine), {"deleted": True})
        self.assertIsNone(self.store.get_draft(self.id))
        self.store.put_draft(self.id, 1, {"body": "y"}, CLIENT_A)
        self.assertEqual(self.store.delete_draft(self.id), {"deleted": True})
        self.assertIsNone(self.store.get_draft(self.id))

    def test_delete_draft_rejects_bad_seen(self):
        self.store.put_draft(self.id, 1, {"body": "x"}, CLIENT_A)
        for bad in ("x", {"client_id": "a"}, {"client_id": 1, "updated_at": "t"},
                    {"client_id": "a", "updated_at": "t", "extra": "z"}):
            with self.assertRaises(ValueError):
                self.store.delete_draft(self.id, seen=bad)
        self.assertIsNotNone(self.store.get_draft(self.id))

    def test_draft_survives_store_reopen(self):
        data = {"body": "🙂 Қазақстан\r\n", "title": "Заголовок"}
        self.store.put_draft(self.id, 1, data, CLIENT_A)
        reopened = Store(self.db)
        got = reopened.get_draft(self.id)
        self.assertIsNotNone(got)
        self.assertEqual(got["data"], data)
        self.assertEqual(got["client_id"], CLIENT_A)
        self.assertEqual(got["base_revision"], 1)

    def test_drafts_table_schema(self):
        with self.store.connect() as con:
            cols = {r[1]: (r[2].upper(), r[3], r[5]) for r in con.execute("PRAGMA table_info(drafts)")}
        self.assertEqual(set(cols), {"material_id", "base_revision", "data", "client_id", "updated_at"})
        self.assertEqual(cols["material_id"][0], "TEXT")
        self.assertEqual(cols["material_id"][2], 1)
        self.assertEqual(cols["base_revision"][0], "INTEGER")
        for name in ("base_revision", "data", "client_id", "updated_at"):
            self.assertEqual(cols[name][1], 1, name)


class DraftApiDispatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / "db")
        self.app = server.Application(self.store)
        self.m = self.store.create("Тема", "life")
        self.path = "/api/materials/" + self.m["id"] + "/draft"

    def put(self, **over):
        body = {"base_revision": 1, "data": {"body": "🙂 Қазақстан\r\n"}, "client_id": CLIENT_A}
        body.update(over)
        return self.app.dispatch("PUT", self.path, body)

    def test_api_draft_put_get_delete(self):
        status, result = self.app.dispatch("GET", self.path, {})
        self.assertEqual(status, 404)
        self.assertEqual(result, {"error": "Черновика нет"})

        status, result = self.put()
        self.assertEqual(status, 200)
        self.assertEqual(result["data"]["body"], "🙂 Қазақстан\r\n")
        self.assertIs(result["overwritten_other"], False)

        status, result = self.app.dispatch("GET", self.path, {})
        self.assertEqual(status, 200)
        self.assertEqual(set(result), DRAFT_KEYS)
        self.assertEqual(result["material_id"], self.m["id"])
        self.assertEqual(result["data"], {"body": "🙂 Қазақстан\r\n"})
        self.assertEqual(self.store.get(self.m["id"])["revision"], 1)

        status, result = self.app.dispatch("DELETE", self.path, {})
        self.assertEqual(status, 200)
        self.assertEqual(result, {"deleted": True})
        self.assertEqual(self.app.dispatch("GET", self.path, {})[0], 404)

    def test_api_delete_with_other_seen_keeps_draft(self):
        saved = self.put()[1]
        status, result = self.app.dispatch(
            "DELETE", self.path,
            {"seen": {"client_id": CLIENT_B, "updated_at": saved["updated_at"]}})
        self.assertEqual((status, result), (200, {"deleted": False, "kept_other": True}))
        self.assertEqual(self.app.dispatch("GET", self.path, {})[0], 200)
        status, result = self.app.dispatch(
            "DELETE", self.path,
            {"seen": {"client_id": CLIENT_A, "updated_at": saved["updated_at"]}})
        self.assertEqual((status, result), (200, {"deleted": True}))

    def test_api_overwritten_other_flag(self):
        self.put(client_id=CLIENT_A)
        _, result = self.put(client_id=CLIENT_B)
        self.assertIs(result["overwritten_other"], True)
        _, result = self.put(client_id=CLIENT_B)
        self.assertIs(result["overwritten_other"], False)

    def test_api_put_invalid_input_is_422(self):
        cases = (
            {"base_revision": True},
            {"base_revision": 99},
            {"base_revision": "1"},
            {"base_revision": None},
            {"data": [1]},
            {"data": None},
            {"data": {"unknown": "x"}},
            {"data": {"body": 5}},
            {"data": {"category": "bad"}},
            {"client_id": "short"},
            {"client_id": 12345678},
            {"client_id": None},
            {"data": {"body": "a" * 2_000_001}},
        )
        for over in cases:
            with self.subTest(over={k: (v if not isinstance(v, dict) else list(v)) for k, v in over.items()}):
                self.assertEqual(self.put(**over)[0], 422)
        self.assertEqual(self.app.dispatch("GET", self.path, {})[0], 404)

    def test_api_put_missing_fields_is_422(self):
        full = {"base_revision": 1, "data": {"body": "x"}, "client_id": CLIENT_A}
        for missing in full:
            body = {k: v for k, v in full.items() if k != missing}
            with self.subTest(missing=missing):
                self.assertEqual(self.app.dispatch("PUT", self.path, body)[0], 422)

    def test_api_put_unknown_material_is_404(self):
        status, _ = self.app.dispatch("PUT", "/api/materials/missing-id/draft",
                                      {"base_revision": 1, "data": {}, "client_id": CLIENT_A})
        self.assertEqual(status, 404)

    def test_api_get_unknown_material_draft_is_404(self):
        status, _ = self.app.dispatch("GET", "/api/materials/missing-id/draft", {})
        self.assertEqual(status, 404)

    def test_api_patch_clears_draft(self):
        self.put()
        status, _ = self.app.dispatch("PATCH", "/api/materials/" + self.m["id"],
                                      {"revision": 1, "changes": {"body": "сохранено"}})
        self.assertEqual(status, 200)
        self.assertEqual(self.app.dispatch("GET", self.path, {})[0], 404)


class DraftHttpTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name).resolve() / "db")
        self.app = server.Application(self.store)
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(self.app))
        self.httpd.daemon_threads = True
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self._stop)
        self.port = self.httpd.server_port
        self.origin = "http://127.0.0.1:%d" % self.port
        self.m = self.store.create("Тема", "life")
        self.path = "/api/materials/" + self.m["id"] + "/draft"

    def _stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)

    def request(self, method, path, body=None, *, token=True, origin=True, headers=None):
        hdrs = {}
        if token:
            hdrs["X-Editorial-Session"] = self.app.auth_token
        if origin:
            hdrs["Origin"] = self.origin
        raw = None
        if method != "GET":
            raw = json.dumps({} if body is None else body, ensure_ascii=False).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        hdrs.update(headers or {})
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        try:
            conn.request(method, path, body=raw, headers=hdrs)
            resp = conn.getresponse()
            payload = resp.read()
            try:
                parsed = json.loads(payload)
            except ValueError:
                parsed = None
            return resp.status, parsed
        finally:
            conn.close()

    def draft_body(self, **over):
        body = {"base_revision": 1, "data": {"body": "🙂 Қазақстан\r\n"}, "client_id": CLIENT_A}
        body.update(over)
        return body

    def test_http_put_get_delete_with_token(self):
        status, result = self.request("GET", self.path)
        self.assertEqual(status, 404)
        self.assertEqual(result, {"error": "Черновика нет"})

        status, result = self.request("PUT", self.path, self.draft_body())
        self.assertEqual(status, 200)
        self.assertEqual(result["data"]["body"], "🙂 Қазақстан\r\n")

        status, result = self.request("GET", self.path)
        self.assertEqual(status, 200)
        self.assertEqual(result["data"]["body"], "🙂 Қазақстан\r\n")
        self.assertEqual(result["client_id"], CLIENT_A)

        status, result = self.request("DELETE", self.path, {})
        self.assertEqual(status, 200)
        self.assertEqual(result, {"deleted": True})
        self.assertEqual(self.request("GET", self.path)[0], 404)

    def test_http_put_without_origin_header_but_with_token_is_allowed(self):
        status, _ = self.request("PUT", self.path, self.draft_body(), origin=False)
        self.assertEqual(status, 200)

    def test_api_put_rejects_cross_site(self):
        status, _ = self.request("PUT", self.path, self.draft_body(),
                                 headers={"Origin": "https://evil.example"})
        self.assertEqual(status, 403)
        status, _ = self.request("PUT", self.path, self.draft_body(),
                                 headers={"Sec-Fetch-Site": "cross-site"})
        self.assertEqual(status, 403)
        self.assertIsNone(self.store.get_draft(self.m["id"]))

    def test_api_delete_rejects_cross_site(self):
        self.store.put_draft(self.m["id"], 1, {"body": "x"}, CLIENT_A)
        status, _ = self.request("DELETE", self.path, {},
                                 headers={"Origin": "https://evil.example"})
        self.assertEqual(status, 403)
        self.assertIsNotNone(self.store.get_draft(self.m["id"]))

    def test_http_put_requires_token(self):
        status, _ = self.request("PUT", self.path, self.draft_body(), token=False)
        self.assertEqual(status, 401)
        status, _ = self.request("PUT", self.path, self.draft_body(), token=False,
                                 headers={"X-Editorial-Session": "wrong-token"})
        self.assertEqual(status, 401)
        self.assertIsNone(self.store.get_draft(self.m["id"]))

    def test_http_get_and_delete_require_token(self):
        self.store.put_draft(self.m["id"], 1, {"body": "x"}, CLIENT_A)
        self.assertEqual(self.request("GET", self.path, token=False)[0], 401)
        self.assertEqual(self.request("DELETE", self.path, {}, token=False)[0], 401)
        self.assertIsNotNone(self.store.get_draft(self.m["id"]))

    def test_http_put_requires_json_content_type(self):
        status, _ = self.request("PUT", self.path, self.draft_body(),
                                 headers={"Content-Type": "text/plain"})
        self.assertEqual(status, 415)
        self.assertIsNone(self.store.get_draft(self.m["id"]))

    def test_http_put_invalid_json_is_400(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request("PUT", self.path, body=b"{broken", headers={
                "X-Editorial-Session": self.app.auth_token,
                "Origin": self.origin,
                "Content-Type": "application/json"})
            self.assertEqual(conn.getresponse().status, 400)
        finally:
            conn.close()

    def test_http_put_allows_envelope_above_default_limit(self):
        # Larger than the 1M default request cap but within the 2M data limit.
        body = "a" * 1_500_000
        status, _ = self.request("PUT", self.path, self.draft_body(data={"body": body}))
        self.assertEqual(status, 200)
        status, result = self.request("GET", self.path)
        self.assertEqual(status, 200)
        self.assertEqual(result["data"]["body"], body)

    def test_http_put_oversize_data_is_rejected_without_losing_old_draft(self):
        self.store.put_draft(self.m["id"], 1, {"body": "остаётся"}, CLIENT_A)
        status, _ = self.request("PUT", self.path,
                                 self.draft_body(data={"body": "a" * 2_000_001}))
        self.assertEqual(status, 422)
        self.assertEqual(self.store.get_draft(self.m["id"])["data"], {"body": "остаётся"})

    def test_http_put_invalid_input_is_422(self):
        for over in ({"base_revision": True}, {"base_revision": 99},
                     {"client_id": "short"}, {"data": {"category": "bad"}},
                     {"data": {"body": 1}}):
            with self.subTest(over=over):
                status, _ = self.request("PUT", self.path, self.draft_body(**over))
                self.assertEqual(status, 422)

    def test_other_endpoints_keep_default_request_limit(self):
        self.assertFalse(server.valid_length("1100000"))
        for method, path in (("POST", "/api/materials"),
                             ("PATCH", "/api/materials/" + self.m["id"])):
            with self.subTest(method=method):
                conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
                try:
                    conn.putrequest(method, path)
                    conn.putheader("X-Editorial-Session", self.app.auth_token)
                    conn.putheader("Origin", self.origin)
                    conn.putheader("Content-Type", "application/json")
                    conn.putheader("Content-Length", "1100000")
                    conn.endheaders()
                    self.assertEqual(conn.getresponse().status, 413)
                finally:
                    conn.close()


if __name__ == "__main__":
    unittest.main()

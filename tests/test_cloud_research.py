import io
import json
import unittest
from datetime import datetime
from unittest.mock import patch

from studio import cloud_research

CONFIG = {"allow_external": True, "base_url": "https://api.example.org/v1/", "model": "research"}
KEY = "secret-fixture-token"


def message(text, annotations=()):
    return {"type": "message", "role": "assistant", "status": "completed", "content": [
        {"type": "output_text", "text": text, "annotations": list(annotations)}
    ]}


def search_call(sources=(), **action):
    return {"type": "web_search_call", "status": "completed",
            "action": {"type": "search", "sources": list(sources), **action}}


def response(*items, status="completed"):
    return {"status": status, "output": list(items), "usage": {"output_tokens": 42}}


class CloudResearchTests(unittest.TestCase):
    def setUp(self):
        self.model = cloud_research.ResearchModel(CONFIG, lambda: KEY)
        self.connection_factory = self.enter_patch("studio.cloud_research.http.client.HTTPSConnection")
        self.connection = self.connection_factory.return_value
        self.http_response = self.connection.getresponse.return_value
        self.http_response.status = 200
        self.enter_patch("studio.cloud_research.tls_context")

    def enter_patch(self, target):
        patched = patch(target)
        self.addCleanup(patched.stop)
        return patched.start()

    def reply(self, document):
        self.http_response.read.side_effect = io.BytesIO(json.dumps(document).encode()).read

    def search(self):
        return self.model.search("проверьте поправку", "закон", "https://law.example.org/original",
                                 gaps=["дата вступления в силу"])

    def payload(self):
        return json.loads(self.connection.request.call_args.kwargs["body"])

    def test_generation_uses_responses_json_mode_and_keeps_model_metadata(self):
        self.reply(response(message('{"headline":"Проверено"}')))
        messages = [{"role": "system", "content": "Верни JSON"}, {"role": "user", "content": "Исходник"}]
        self.assertEqual(self.model.complete(messages), {"headline": "Проверено"})
        self.assertEqual(self.connection.request.call_args.args, ("POST", "/v1/responses"))
        self.assertEqual(self.connection.request.call_args.kwargs["headers"]["Authorization"], "Bearer " + KEY)
        self.assertEqual(self.payload()["input"], messages)
        self.assertEqual(self.payload()["model"], "research")
        self.assertIs(self.payload()["store"], False)
        self.assertEqual(self.payload()["text"]["format"], {"type": "json_object"})
        self.assertEqual(self.payload()["max_output_tokens"], 8192)
        self.assertNotIn("tools", self.payload())
        self.assertEqual(self.model.last_usage, {"output_tokens": 42})
        self.assertEqual(self.model.call_count, 1)
        self.assertGreaterEqual(self.connection_factory.call_args.kwargs["timeout"], 180)

    def test_search_requires_hosted_tool_and_uses_only_documented_source_fields(self):
        self.reply(response(search_call([
            {"type": "url", "url": "https://NEWS.example.org/law#p2"},
            {"type": "url", "url": "https://law.example.org/update", "title": " Поправки "},
            {"type": "url", "url": "https://127.0.0.1/test"},
            {"type": "url", "url": "http://user:pass@news.example.org"},
            {"type": "url", "url": ["invalid"]},
        ], queries=["  опубликован закон ", "редакция закона"], query="редакция закона"),
            message("Текст с неподтверждённой ссылкой https://invented.example.org/fake", [
                {"type": "url_citation", "url": "https://news.example.org/law#p1", "title": "Закон"},
                {"type": "file_citation", "url": "https://invented.example.org/another"},
            ])))
        result = self.search()
        self.assertEqual(result["sources"], [
            {"url": "https://news.example.org/law", "title": "Закон"},
            {"url": "https://law.example.org/update", "title": "Поправки"},
        ])
        self.assertEqual(result["queries"], ["опубликован закон", "редакция закона"])
        self.assertTrue(result["summary"].startswith("Текст"))
        self.assertIsNotNone(datetime.fromisoformat(result["searched_at"]).tzinfo)
        payload = self.payload()
        self.assertEqual(payload["tools"][0]["type"], "web_search")
        self.assertEqual(payload["tool_choice"], "required")
        self.assertIn("web_search_call.action.sources", payload["include"])
        self.assertLessEqual(payload["max_tool_calls"], 4)
        self.assertIs(payload["store"], False)
        context = json.dumps(payload["input"], ensure_ascii=False)
        for value in ("проверьте поправку", "закон", "https://law.example.org/original", "дата вступления в силу"):
            self.assertIn(value, context)

    def test_reasoning_progress_is_excluded_from_final_output(self):
        progress = message("Собираю сведения") | {"phase": "commentary"}
        self.reply(response(progress, message('{"done":true}') | {"phase": "final_answer"}))
        self.assertEqual(self.model.complete([]), {"done": True})
        self.reply(response(search_call([{"url": "https://example.org/law"}]), progress))
        with self.assertRaisesRegex(ValueError, "поиск"):
            self.search()

    def test_does_not_upgrade_an_unexecuted_search_or_unconfirmed_urls(self):
        cited = message("Отчёт", [{"type": "url_citation", "url": "https://example.org/actual"}])
        for items in ((cited,), (search_call() | {"status": "failed"}, cited),
                      (search_call(), message("https://example.org/text-only")),
                      (search_call([{"url": "file:///tmp/path"}]), message("Отчёт")),
                      (search_call([{"url": "https://example.org"}]), message("   "))):
            with self.subTest(items=items):
                self.reply(response(*items))
                with self.assertRaisesRegex(ValueError, "поиск|Поиск|источник"):
                    self.search()

    def test_more_than_64_sources_prioritizes_citation_and_limits_summary(self):
        urls = [{"url": f"https://example.org/{i}"} for i in range(80)]
        self.reply(response(search_call(urls), message("a" * 25000, [
            {"type": "url_citation", "url": "https://cited.example.org/important"}])))
        result = self.search()
        self.assertEqual(len(result["sources"]), 64)
        self.assertEqual(result["sources"][0]["url"], "https://cited.example.org/important")
        self.assertEqual(len(result["summary"]), 24000)

    def test_incomplete_refused_and_nonobject_generation_cannot_pass(self):
        refused = message("{}")
        refused["content"].append({"type": "refusal", "refusal": KEY})
        for data in (response(message("{}"), status="incomplete"), response(refused),
                     response(message("{}") | {"status": "incomplete"}),
                     response(message('{"key":')), response(message("[]")), response(message("null")),
                     response(message('{"score": NaN}'))):
            with self.subTest(data=data):
                self.reply(data)
                with self.assertRaises(ValueError) as err:
                    self.model.complete([])
                self.assertNotIn(KEY, str(err.exception))

    def test_provider_failures_do_not_leak_or_follow_redirects(self):
        for status in (301, 401, 429, 500):
            with self.subTest(status=status):
                self.http_response.status = status
                self.http_response.read.side_effect = AssertionError("error body must stay unread")
                self.connection.request.reset_mock()
                with self.assertRaisesRegex(ValueError, str(status)) as err:
                    self.model.complete([])
                self.assertEqual(self.connection.request.call_count, 1)
                self.assertNotIn(KEY, str(err.exception))
        self.connection.request.side_effect = OSError(KEY)
        with self.assertRaises(ValueError) as err:
            self.model.complete([])
        self.assertNotIn(KEY, str(err.exception))

    def test_malformed_or_oversized_response_has_safe_error(self):
        for raw in (b'{broken-' + KEY.encode(), b'[]', b'a' * 2_000_001):
            self.http_response.read.side_effect = io.BytesIO(raw).read
            with self.assertRaises(ValueError) as err:
                self.model.complete([])
            self.assertNotIn(KEY, str(err.exception))
            limit = self.http_response.read.call_args.args[0]
            self.assertIn(limit, range(1, 2_000_002))

    def test_explicit_external_https_profile_required_before_key_use(self):
        for changes in ({"allow_external": False}, {"model": "  "}, {"base_url": "https://localhost/v1"},
                        {"base_url": "https://127.1/v1"}, {"base_url": "https://[::1]/v1"},
                        {"base_url": "https://user:pass@example.org/v1"}, {"base_url": "http://api.example.org"},
                        {"base_url": "https://news.example.org:65536"}, {"base_url": "https://example.org/?secret"}):
            with self.subTest(changes=changes):
                with self.assertRaises(ValueError):
                    cloud_research.ResearchModel(CONFIG | changes, lambda: self.fail("key read before validation"))

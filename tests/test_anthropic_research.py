import io
import json
import unittest
from datetime import datetime
from unittest.mock import Mock, patch

from studio.anthropic_research import AnthropicResearchModel
from studio.model import ModelError

CONFIG = {"base_url": "https://api.anthropic.com/v1", "model": "configured-alias", "allow_external": True}
KEY = "fixture-key-for-anthropic"
MESSAGES = [{"role": "system", "content": "Проверяй факты."},
            {"role": "user", "content": "Составь план."}]


def message(*blocks, stop="end_turn"):
    return {"type": "message", "role": "assistant", "model": "claude-sonnet-5-5", "id": "msg_test",
            "content": list(blocks), "stop_reason": stop, "usage": {"output_tokens": 30}}


def words(text, **extras):
    return {"type": "text", "text": text, **extras}


def call(n=1):
    return {"type": "server_tool_use", "name": "web_search", "id": f"srvtoolu_{n}",
            "input": {"query": f"вопрос {n}"}}


def result(n=1, content=None):
    if content is None:
        content = [{"type": "web_search_result", "url": "https://example.org/doc", "title": "Документ",
                    "encrypted_content": "opaque-tool-state"}]
    return {"type": "web_search_tool_result", "tool_use_id": f"srvtoolu_{n}", "content": content}


class AnthropicResearchTests(unittest.TestCase):
    def setUp(self):
        self.model = AnthropicResearchModel(CONFIG, lambda: KEY)
        self.https = self.patch("studio.anthropic_research.http.client.HTTPSConnection")
        self.connection = self.https.return_value
        self.patch("studio.anthropic_research.tls_context")

    def patch(self, path):
        target = patch(path)
        self.addCleanup(target.stop)
        return target.start()

    def reply(self, *messages, code=200):
        responses = []
        for data in messages:
            raw = data if isinstance(data, bytes) else json.dumps(data).encode()
            responses.append(Mock(status=code, read=Mock(side_effect=io.BytesIO(raw).read)))
        self.connection.getresponse.side_effect = responses
        return responses

    def requests(self):
        return [json.loads(call.kwargs["body"]) for call in self.connection.request.call_args_list]

    def search(self):
        return self.model.search("Авторская тема", "Заголовок", "https://example.org/original", gaps=["дата"])

    def test_uses_native_messages_wire_extracts_served_model_and_json(self):
        self.reply(message({"type": "thinking", "thinking": "private"}, words('{"ответ":'), words("true}")))
        self.assertEqual(self.model.complete(MESSAGES), {"ответ": True})
        self.assertEqual(self.connection.request.call_args.args, ("POST", "/v1/messages"))
        headers = self.connection.request.call_args.kwargs["headers"]
        self.assertEqual(headers["x-api-key"], KEY)
        self.assertEqual(headers["anthropic-version"], "2023-06-01")
        self.assertNotIn("Authorization", headers)
        body = self.requests()[0]
        self.assertIn("Проверяй факты.", body["system"])
        self.assertIn("JSON", body["system"])
        self.assertEqual(body["messages"], MESSAGES[1:])
        self.assertEqual(body["model"], "configured-alias")
        self.assertEqual(body["max_tokens"], 20000)
        self.assertEqual(body["output_config"], {"effort": "medium"})
        self.assertNotIn("temperature", body)
        self.assertNotIn("tools", body)
        self.assertEqual(self.model.last_usage, {"output_tokens": 30})
        self.assertEqual(self.model.served_model, "claude-sonnet-5-5")
        self.assertEqual(self.model.last_model, "claude-sonnet-5-5")
        self.assertEqual(self.model.call_count, 1)

    def test_key_bound_to_explicitly_enabled_official_origin_and_path(self):
        for url in ("http://api.anthropic.com/v1", "https://api.anthropic.com.example.org/v1",
                    "https://user@api.anthropic.com/v1", "https://api.anthropic.com:444/v1",
                    "https://api.anthropic.com/v1?key=xxx", "https://api.anthropic.com/other"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                AnthropicResearchModel(CONFIG | {"base_url": url}, lambda: self.fail("read key"))
        with self.assertRaises(ValueError):
            AnthropicResearchModel(CONFIG | {"allow_external": False})
        with self.assertRaises(ValueError):
            AnthropicResearchModel(CONFIG | {"model": " "})
        self.assertEqual(self.https.call_count, 0)

    def test_search_returns_normalized_verified_tool_sources_and_queries(self):
        citation = {"type": "web_search_result_location", "url": "https://cited.example.org/law#p", "title": "Акт"}
        hits = result()["content"] + [{"type": "web_search_result", "url": "https://127.0.0.1/doc"},
                                      {"type": "text", "url": "https://fabricated.example.org/other"}]
        self.reply(message(call(), result(content=hits), words("Итог https://invented.example.org", citations=[citation])))
        checked = self.search()
        self.assertEqual(checked["sources"], [{"url": "https://cited.example.org/law", "title": "Акт"},
                                              {"url": "https://example.org/doc", "title": "Документ"}])
        self.assertEqual(checked["queries"], ["вопрос 1"])
        self.assertIn("Итог", checked["summary"])
        self.assertIsNotNone(datetime.fromisoformat(checked["searched_at"]).tzinfo)
        body = self.requests()[0]
        self.assertEqual(body["tools"], [{"type": "web_search_20250305", "name": "web_search", "max_uses": 4}])
        data = json.loads(body["messages"][0]["content"])
        self.assertEqual(data["brief"], "Авторская тема")
        self.assertEqual(data["gaps"], ["дата"])

    def test_paused_search_sends_opaque_blocks_unchanged_and_combines_results(self):
        partial = message(call(), result(), call(2), stop="pause_turn")
        self.reply(partial, message(result(2), words("Проверено")))
        checked = self.search()
        a, b = self.requests()
        self.assertEqual(b["messages"], a["messages"] + [{"role": "assistant", "content": partial["content"]}])
        self.assertEqual(a["tools"], b["tools"])
        self.assertEqual(checked["queries"], ["вопрос 1", "вопрос 2"])
        self.assertEqual(checked["summary"], "Проверено")

    def test_pause_without_server_tool_state_does_not_trigger_blind_retry(self):
        for paused in (message(stop="pause_turn"), message(words("Поищу"), stop="pause_turn")):
            with self.subTest(paused=paused):
                self.reply(paused, message(call(), result(), words("Версия")))
                self.connection.request.reset_mock()
                with self.assertRaises(ValueError):
                    self.search()
                self.assertEqual(len(self.requests()), 1)

    def test_pauses_and_tool_calls_cannot_exceed_total_budget(self):
        self.reply(message(call(), stop="pause_turn"), message(result(), stop="pause_turn"))
        with self.assertRaises(ValueError):
            self.search()
        self.assertEqual(len(self.requests()), 2)
        fifth_call = [block for n in range(5) for block in (call(n), result(n))]
        self.reply(message(*fifth_call, words("Ок")))
        with self.assertRaises(ValueError):
            self.search()

    def test_no_search_no_results_unpaired_tools_and_tool_errors_fail_closed(self):
        summary = words("Итог", citations=[{"type":"web_search_result_location","url":"https://example.org/x"}])
        tool_error = {"type": "web_search_tool_result_error", "error_code": "unavailable"}
        for doc in (message(summary), message(call(), summary), message(call(), result(2), summary),
                    message(call(), result(content=[]), summary), message(call(), result(), words(" ")),
                    message(call(), result(content=tool_error), summary, stop="pause_turn")):
            with self.subTest(doc=doc):
                self.reply(doc)
                with self.assertRaisesRegex(ValueError, "поиск|Поиск|источник"):
                    self.search()

    def test_rejects_refusal_truncation_non_json_objects_and_transport_failures(self):
        for doc in (message(words("{}"), stop="max_tokens"), message(words("{}"), stop="refusal"),
                    message(words("{}"), stop="tool_use"), message(words("[]")), message(words('{"x": NaN}')),
                    message(words('{"x":')), message(words("{}"), {"type": "refusal", "text": KEY}),
                    b'bad' + KEY.encode(), b'x' * 2_000_001):
            with self.subTest(case=str(type(doc))):
                self.reply(doc)
                with self.assertRaises(ValueError) as err:
                    self.model.complete(MESSAGES)
                self.assertNotIn(KEY, str(err.exception))
        for status in (301, 401, 429, 529):
            responses = self.reply(KEY.encode(), code=status)
            with self.assertRaisesRegex(ValueError, str(status)) as err:
                self.model.complete(MESSAGES)
            self.assertNotIn(KEY, str(err.exception))
            self.assertEqual(responses[0].read.call_count, 0)
        self.connection.request.side_effect = OSError(KEY)
        with self.assertRaises(ValueError) as err:
            self.model.complete(MESSAGES)
        self.assertNotIn(KEY, str(err.exception))


class ClaudeAnswerTests(AnthropicResearchTests.__bases__[0]):
    setUp = AnthropicResearchTests.setUp
    patch = AnthropicResearchTests.patch
    reply = AnthropicResearchTests.reply
    requests = AnthropicResearchTests.requests

    SCHEMA = {"type": "object", "properties": {"a": {"type": "string"}}, "required": ["a"],
              "additionalProperties": False}

    def answer(self, text):
        self.reply(message(words(text)))
        return self.model.complete(MESSAGES)

    def test_schema_is_sent_as_output_config_format(self):
        self.reply(message(words('{"a": "x"}')))
        self.model.complete(MESSAGES, schema=self.SCHEMA)
        self.assertEqual(self.requests()[0]["output_config"],
                         {"effort": "medium", "format": {"type": "json_schema", "schema": self.SCHEMA}})

    def test_no_schema_means_effort_only(self):
        self.reply(message(words('{"a": "x"}')))
        self.model.complete(MESSAGES)
        body = self.requests()[0]
        self.assertEqual(body["output_config"], {"effort": "medium"})
        self.assertEqual(body["max_tokens"], 20000)

    def test_search_request_keeps_old_limits(self):
        self.reply(message(call(), result(), words("Итог")))
        self.model.search("Тема", "Заголовок", "https://example.org/original")
        body = self.requests()[0]
        self.assertEqual(body["max_tokens"], 8192)
        self.assertNotIn("output_config", body)

    def test_stop_reasons_have_specific_messages(self):
        cases = {"max_tokens": "Ответ Claude обрезан по лимиту длины. Ваш текст сохранён; сузьте материал до нужных фрагментов и повторите.",
                 "refusal": "Claude отказался выполнить это задание. Ваш текст сохранён; уточните задание или выберите другую модель.",
                 "pause_turn": "Claude не завершил ответ. Уточните задание и повторите запрос."}
        for stop, text in cases.items():
            with self.subTest(stop=stop):
                self.reply(message(words("{}"), stop=stop))
                with self.assertRaises(ModelError) as err:
                    self.model.complete(MESSAGES)
                self.assertEqual(str(err.exception), text)

    def test_tolerant_forms_parse_to_the_same_object(self):
        want = {"a": "x", "b": [1, 2]}
        obj = '{"a": "x", "b": [1, 2]}'
        for text in (obj, "```json\n" + obj + "\n```", "```\n" + obj + "\n```",
                     "Вот мой выбор:\n" + obj, obj + "\nГотово."):
            with self.subTest(text=text):
                self.assertEqual(self.answer(text), want)

    def test_raw_newline_inside_string_is_accepted(self):
        self.assertEqual(self.answer('{"a": "строка\nвторая"}'), {"a": "строка\nвторая"})

    def test_unusable_answers_still_fail_with_existing_messages(self):
        bad = ('{"a": 1} {"b": 2}', '[{"a": 1}', 'Вот: [{"a": 1}]', '{"a": "обрезано', "", "просто слова")
        for text in bad:
            with self.subTest(text=text), self.assertRaisesRegex(ModelError, "некорректный JSON"):
                self.answer(text)
        with self.assertRaisesRegex(ModelError, "ожидался объект"):
            self.answer("[1, 2]")

    def test_model_output_kept_capped_and_not_in_message(self):
        text = "секрет-" + "я" * 9000
        with self.assertRaises(ModelError) as caught:
            self.answer(text)
        out = caught.exception.model_output
        self.assertEqual(out, text[:8000])
        self.assertNotIn("секрет", str(caught.exception))
        self.assertNotIn(KEY, out)

